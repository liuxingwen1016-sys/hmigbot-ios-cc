"""Exchange source-bound compiler results with an explicitly started host."""
from __future__ import annotations

from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time
from uuid import uuid4

from .ios_ui_dispatch import atomic_write, json_bytes
from .stage1_contract import digest, source_digest


EXCHANGE = Path("spec/execution/host-build-exchange")
RESULTS = EXCHANGE / "results"
REQUEST_ID = re.compile(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}")
SOURCE_ID = re.compile(r"sha256:[0-9a-f]{64}")
POLL_SECONDS = 0.1
CONTROL_FILES = {
    "build-profile.json5", "hvigorfile.ts", "hvigorfile.js", "hvigorfile.cjs",
    "hvigorfile.mjs", "oh-package.json5", "oh-package-lock.json5",
}
CONTROL_SKIP = {"build", "node_modules", "oh_modules", "spec"}


def _root(root: Path, timeout: float) -> Path:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("host build exchange requires a positive finite timeout")
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("host build exchange project root is not a directory")
    return root


def _directory(path: Path, *, create: bool = False) -> Path:
    if create:
        path.mkdir(exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise ValueError(f"host build exchange requires a real directory: {path}")
    return path


def _exchange(root: Path, *, create: bool = False) -> Path:
    path = root
    for name in EXCHANGE.parts:
        path = _directory(path / name, create=create)
    return path


def _exists_file(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"host build exchange requires a regular unlinked file: {path}")
    return True


def _read_json(path: Path, *, limit: int | None = None) -> dict:
    if not _exists_file(path):
        raise FileNotFoundError(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"host build exchange requires a regular unlinked file: {path}")
        if limit is None:
            value = json.load(stream)
        else:
            raw = stream.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("host build request is too large")
            value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"host build exchange requires a JSON object: {path}")
    return value


def _write_new(path: Path, data: bytes) -> None:
    if _exists_file(path):
        raise ValueError(f"host build exchange artifact already exists: {path}")
    atomic_write(path, data)


@contextmanager
def _server_lock(folder: Path):
    path = folder / ".server.lock"
    _exists_file(path)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags, 0o600), "r+b") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"invalid host build exchange lock: {path}")
        try:
            if os.name == "nt":
                import msvcrt

                if not info.st_size:
                    stream.write(b"\0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("a server is already handling this project's host build exchange") from exc
        yield


def _pin_command(root: Path, command: list[str]) -> tuple[list[str], set[Path]]:
    if not command or not all(isinstance(value, str) for value in command) or not command[0]:
        raise ValueError("host build command is required")
    executable = command[0]
    if os.path.dirname(executable):
        path = (root / executable).resolve(strict=True)
    else:
        selected = shutil.which(executable)
        if not selected:
            raise ValueError(f"host build executable was not found: {executable}")
        path = Path(selected).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"host build executable is not a file: {path}")
    # Project-local argv files can themselves be scripts or configuration.
    local = {path} if path.is_relative_to(root) else set()
    for argument in command[1:]:
        if not argument or argument.startswith("-"):
            continue
        operand = root / argument
        if operand.is_file() and operand.resolve().is_relative_to(root):
            local.add(operand)
    return [str(path), *command[1:]], local


def _controls(root: Path, operands: set[Path]) -> dict[str, str]:
    paths = set(operands)
    for directory, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name not in CONTROL_SKIP and not name.startswith(".")]
        parent = Path(directory)
        if "hvigor" in folders and (parent / "hvigor").is_symlink():
            raise ValueError("host build control directories must not be symlinks")
        in_hvigor = "hvigor" in parent.relative_to(root).parts
        paths.update(
            parent / name for name in files
            if in_hvigor or name in CONTROL_FILES or name == ".ohpmrc"
        )
    controls = {}
    for path in sorted(paths):
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f"host build control is missing or escapes the project: {path}")
        controls[path.relative_to(root).as_posix()] = digest(path)
    return controls


def _identity(request_id: str, source: str | None) -> dict:
    return {"schema_version": 1, "request_id": request_id, "source_sha256": source}


def _blocked(request_id: str, reason: str) -> dict:
    return {"status": "BLOCKED", "reason": reason, "request_id": request_id}


def _reply(root: Path, folder: Path, expected: dict) -> dict:
    from host_build_checkpoint import replay_build

    response = _read_json(folder / "response.json")
    if any(type(response.get(k)) is not type(v) or response[k] != v for k, v in expected.items()):
        raise ValueError("host build exchange response does not match the request")
    if response.get("status") == "BLOCKED" and response.get("reason") in {
        "host_build_request_source_changed",
        "host_build_request_invalid",
        "host_build_execution_unavailable",
        "host_build_controls_changed",
    }:
        result = _blocked(folder.name, response["reason"])
        if response["reason"] == "host_build_controls_changed":
            result["detail"] = "Review the changed build controls and restart the host build server."
        return result
    if source_digest(root) != expected["source_sha256"]:
        return _blocked(folder.name, "host_build_request_source_changed")
    if response.get("status") != "BUILT":
        raise ValueError("invalid host build exchange response status")
    receipt = _read_json(folder / "receipt.json")
    log = folder / "build.log"
    if not _exists_file(log) or receipt.get("log", {}).get("path") != log.relative_to(root).as_posix():
        raise ValueError("host build exchange receipt must bind its own original log")
    rebuilt = replay_build(root, folder / "receipt.json")
    return {**rebuilt, "request_id": folder.name}


def request_build(root: Path, timeout: float) -> dict:
    """Publish one request and replay its matching response for the current source."""
    root = _root(root, timeout)
    exchange = _exchange(root, create=True)
    folder = exchange / uuid4().hex
    folder.mkdir(mode=0o700)
    request = folder / "request.json"
    result = root / RESULTS / folder.name
    replied = False
    try:
        expected = _identity(folder.name, source_digest(root))
        _write_new(request, json_bytes(expected))
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                _exchange(root)
                _directory(result.parent)
                _directory(result)
            except FileNotFoundError:
                pass
            else:
                if _exists_file(result / "response.json"):
                    reply = _reply(root, result, expected)
                    replied = True
                    return reply
            time.sleep(min(POLL_SECONDS, remaining))
        return _blocked(folder.name, "host_build_response_timeout")
    finally:
        if not replied:
            try:
                _exchange(root)
                _directory(folder)
            except (FileNotFoundError, ValueError):
                pass
            else:
                request.unlink(missing_ok=True)
                folder.rmdir()


def _process(
    root: Path, folder: Path, result_folder: Path, command: list[str], timeout: float,
    operands: set[Path], pinned_controls: dict[str, str],
) -> bool:
    from host_build_checkpoint import checkpoint

    try:
        result_folder.lstat()
    except FileNotFoundError:
        pass
    else:
        return False
    request_path = folder / "request.json"
    if not _exists_file(request_path):
        return False

    try:
        request = _read_json(request_path, limit=4096)
    except FileNotFoundError:
        return False
    except (ValueError, OSError):
        request = {}
    source = request.get("source_sha256")
    expected = _identity(folder.name, source)
    try:
        result_folder.mkdir(mode=0o700)
    except FileExistsError:
        return False
    try:
        if (type(request.get("schema_version")) is not int or not isinstance(source, str)
                or not SOURCE_ID.fullmatch(source) or request != expected):
            result = _blocked(folder.name, "host_build_request_invalid")
        elif source_digest(root) != source:
            result = _blocked(folder.name, "host_build_request_source_changed")
        elif _controls(root, operands) != pinned_controls:
            result = _blocked(folder.name, "host_build_controls_changed")
        elif not _exists_file(request_path):
            return False
        else:
            with tempfile.TemporaryDirectory() as scratch:
                log = Path(scratch) / "build.log"
                record = checkpoint(root, log, command, timeout)
                raw = log.read_bytes()
            _exchange(root)
            _directory(result_folder.parent)
            _directory(result_folder)
            log = result_folder / "build.log"
            _write_new(log, raw)
            record["log"] = {"path": log.relative_to(root).as_posix(), "sha256": digest(raw)}
            _write_new(result_folder / "receipt.json", json_bytes(record))
            if _controls(root, operands) != pinned_controls:
                result = _blocked(folder.name, "host_build_controls_changed")
            elif (record.get("source_sha256"), record.get("source_after_sha256")) == (source, source):
                result = {"status": "BUILT"}
            else:
                result = _blocked(folder.name, "host_build_request_source_changed")
    except (OSError, ValueError) as exc:
        result = {**_blocked(folder.name, "host_build_execution_unavailable"), "detail": str(exc)}
    _exchange(root)
    _directory(result_folder.parent)
    _directory(result_folder)
    _write_new(result_folder / "response.json", json_bytes({**expected, **result}))
    return True


def serve_builds(root: Path, command: list[str], timeout: float, *, once: bool = False) -> None:
    """Run only the host-selected argv; the request provides only identity and source digest."""
    root = _root(root, timeout)
    command, operands = _pin_command(root, command)
    pinned_controls = _controls(root, operands)
    exchange = _exchange(root, create=True)
    results = _directory(root / RESULTS, create=True)
    deadline = time.monotonic() + timeout
    with _server_lock(results):
        while True:
            _exchange(root)
            _directory(results)
            for folder in sorted(exchange.iterdir()):
                if not REQUEST_ID.fullmatch(folder.name):
                    continue
                try:
                    _directory(folder)
                    if _process(root, folder, results / folder.name, command, timeout,
                                operands, pinned_controls) and once:
                        return
                except (FileNotFoundError, ValueError):
                    # A cancelled or malformed inbox entry must not stop subsequent requests.
                    continue
            if once and (remaining := deadline - time.monotonic()) <= 0:
                raise TimeoutError("no pending host build request before the server timeout")
            time.sleep(min(POLL_SECONDS, remaining) if once else POLL_SECONDS)
