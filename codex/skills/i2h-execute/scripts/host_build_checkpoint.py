"""Run a host build between Execute batches and produce a source-bound diagnostic."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext
from hashlib import sha256
import json
import math
from pathlib import Path
from zipfile import BadZipFile
import re
import subprocess
from tempfile import TemporaryDirectory, gettempdir
import time

from lib.host_verify_handoff import HANDOFF, InstallFailure, bind_verify_report, hap_stamp, publish, validate
from lib.ios_ui_delivery_gate import _project_file
from lib.ios_ui_dispatch import atomic_write, checked_artifact, json_bytes, locked
from lib.stage1_contract import digest, source_digest


ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\\u001b\[[0-?]*[ -/]*[@-~]")
COMPILE_RESULT = re.compile(r"COMPILE RESULT:FAIL\s*\{ERROR:(\d+)\s+WARN:(\d+)\}")
ARKTS_ERROR = re.compile(
    r"^\d+ ERROR:\s+(\d+) ArkTS Compiler Error\nError Message:\s*([^\n]+)", re.MULTILINE
)
BUILD_SUCCESS = re.compile(r"^.*\bhvigor\b.*\bBUILD SUCCESSFUL\b", re.MULTILINE)
FAILED_TASK = re.compile(r"\bFailed\s+:(\S+)\.\.\.")
ARKTS_LOCATION = re.compile(r"\bAt File:[ \t]+(.+?\.ets):(\d+):(\d+)[ \t]*$", re.MULTILINE)
API_COMPATIBILITY = re.compile(
    r"^.*?ArkTS:WARN File:[ \t]+(.+?\.ets):(\d+):(\d+)[ \t]*\n"
    r"[ \t]*The '([^'\n]+)' API is supported since SDK version ([\d.]+)\. "
    r"However, the current compatible SDK version is ([^\n]+?)\.?[ \t]*$",
    re.MULTILINE,
)
HOST_DENIAL = re.compile(r"\b(?:EPERM|EACCES|E403|ENOTFOUND)\b|operation not permitted|sandbox violation", re.I)


def diagnose(log: str, exit_code: int | None) -> dict:
    log = ANSI.sub("", log).replace("\r\n", "\n")
    errors = Counter()
    for code, message in ARKTS_ERROR.findall(log):
        headline = message.split(" At File:", 1)[0].strip()
        errors[(code, headline)] += 1
    counts = COMPILE_RESULT.findall(log)
    tasks = FAILED_TASK.findall(log)
    report = {
        "failed_task": tasks[-1] if tasks else None,
        "compiler_errors": int(counts[-1][0]) if counts else sum(errors.values()),
        "compiler_warnings": int(counts[-1][1]) if counts else None,
        "diagnostics": [
            {"code": code, "message": message, "count": count}
            for (code, message), count in errors.most_common()
        ],
    }
    if counts or errors:
        reason, status = "arkts_compile_failed", "FAIL"
    elif exit_code == 0 and BUILD_SUCCESS.search(log):
        reason, status = "build_succeeded", "PASS"
    elif HOST_DENIAL.search(log):
        reason, status = "host_access_or_dependency_denied", "BLOCKED"
    elif tasks and tasks[-1].endswith("@SignHap"):
        reason, status = "signing_failed", "FAIL"
    else:
        reason, status = "build_result_unconfirmed", "BLOCKED"
    return {**report, "status": status, "reason": reason}


def _compiler_location(root: Path, filename: str, line: str, column: str) -> dict | None:
    try:
        path = _project_file(root, filename)
    except ValueError:
        return None
    if not path.is_file():
        return None
    return {"path": path.relative_to(root).as_posix(), "line": int(line), "column": int(column)}


def compiler_feedback(root: Path, log: str) -> dict:
    raw = ANSI.sub("", log).replace("\r\n", "\n")
    locations = [
        location for args in ARKTS_LOCATION.findall(raw)
        if (location := _compiler_location(root, *args)) is not None
    ]
    compatibility = [
        {**location, "api": api, "introduced_sdk": introduced, "compatible_sdk": compatible}
        for filename, line, column, api, introduced, compatible in API_COMPATIBILITY.findall(raw)
        if (location := _compiler_location(root, filename, line, column)) is not None
    ]
    return {"compiler_locations": locations, "api_compatibility_warnings": compatibility}


def checkpoint(root: Path, log: Path, command: list[str], timeout: float) -> dict:
    before = source_digest(root)
    started = time.monotonic()
    exit_code = None
    execution_problem = None
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as output:
        try:
            exit_code = subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT,
                                       timeout=timeout, check=False).returncode
        except subprocess.TimeoutExpired:
            execution_problem = "build_timeout"
        except OSError as exc:
            output.write(f"{exc}\n".encode("utf-8"))
            execution_problem = "host_command_unavailable"
    raw = log.read_bytes()
    after = source_digest(root)
    result = diagnose(raw.decode("utf-8", errors="replace"), exit_code)
    if execution_problem or before != after:
        result.update(status="BLOCKED", reason=execution_problem or "build_inputs_changed")
    return {
        "schema_version": 1,
        "kind": "execute-host-build-checkpoint",
        "source_sha256": before,
        "source_after_sha256": after,
        "command": command,
        "exit_code": exit_code,
        "wall_seconds": round(time.monotonic() - started, 3),
        "log": {"path": str(log), "sha256": digest(raw)},
        **compiler_feedback(root, raw.decode("utf-8", errors="replace")),
        **result,
    }


def replay_build(root: Path, path: Path) -> dict:
    record = json.loads(_project_file(root, str(path)).read_bytes())
    if record.get("schema_version") != 1 or record.get("kind") != "execute-host-build-checkpoint":
        raise ValueError("unsupported host build checkpoint")
    source = source_digest(root)
    if (record.get("source_sha256"), record.get("source_after_sha256")) != (source, source):
        raise ValueError("host build checkpoint is stale for current source")

    log = record["log"]
    path = _project_file(root, log["path"])
    raw = checked_artifact(path, log["sha256"]).decode("utf-8", errors="replace")
    exit_code = record.get("exit_code")
    if exit_code is not None and type(exit_code) is not int:
        raise ValueError("invalid build exit code")
    result = diagnose(raw, exit_code)
    if exit_code is None and record.get("reason") in {"build_timeout", "host_command_unavailable"}:
        result.update(status="BLOCKED", reason=record["reason"])
    feedback = compiler_feedback(root, raw)
    if (any(value != record.get(key) for key, value in result.items())
            or any(key in record and record[key] != value for key, value in feedback.items())):
        raise ValueError("host build checkpoint disagrees with its original log")
    return {"source_sha256": source, "log": path.relative_to(root).as_posix(), **feedback, **result}


def signed_checkpoint(root, log, command, args):
    """Make one targeted signing retry for a warm Hvigor output."""
    hap = _project_file(root, str(args.signed_hap))
    scope = _project_file(root, str(args.scope))
    stamp = hap_stamp(hap)
    result = checkpoint(root, log, command, args.timeout)
    relative = hap.relative_to(root)
    if (result["status"] != "PASS" or stamp is None or hap_stamp(hap) != stamp
            or hap.suffix != ".hap" or "build" not in relative.parts[:-1]):
        return result, stamp
    if json.loads(scope.read_bytes()).get("source_sha256") != result["source_sha256"]:
        raise ValueError("visual scope is bound to different source")
    evidence = _project_file(root, "spec/execution")
    evidence.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".previous-hap-", dir=evidence) as scratch:
        previous = Path(scratch) / hap.name
        hap.replace(previous)
        keep_new = False
        try:
            result = checkpoint(root, log, command, args.timeout)
            keep_new = result["status"] == "PASS" and hap.is_file() and hap.stat().st_size > 0
        finally:
            if not keep_new:
                hap.parent.mkdir(parents=True, exist_ok=True)
                previous.replace(hap)
    return result, stamp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--out", type=Path)
    replay = parser.add_mutually_exclusive_group()
    replay.add_argument("--check-build", type=Path, metavar="RECEIPT", help="replay a source-bound compiler checkpoint")
    replay.add_argument("--check-installation", action="store_true", help="replay the recorded host installation")
    replay.add_argument("--bind-verify-report", type=Path, metavar="REPORT",
                        help="validate and bind the recorded installation to an existing Verify report")
    replay.add_argument("--request-build", action="store_true", help="request and wait for a host compiler checkpoint")
    replay.add_argument("--serve-builds", action="store_true", help="serve requests with the host-selected build command")
    parser.add_argument("--once", action="store_true", help="serve one request and exit")
    parser.add_argument("--scope", type=Path)
    parser.add_argument("--signed-hap", type=Path)
    parser.add_argument("--java")
    parser.add_argument("--sign-tool")
    parser.add_argument("--hdc")
    parser.add_argument("--device")
    parser.add_argument("--bundle")
    parser.add_argument("--timeout", type=float, default=900)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="build command after --")
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    root = args.project_root.resolve()
    options = (args.scope, args.signed_hap, args.java, args.sign_tool, args.hdc, args.device, args.bundle)
    if args.once and not args.serve_builds:
        parser.error("--once requires --serve-builds")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and positive")
    if args.request_build or args.serve_builds:
        if not root.is_dir() or any(options) or args.log or args.out:
            parser.error("build exchange requires a project and uses its own log and receipt paths")
        if args.serve_builds != bool(command):
            parser.error("only the host server takes a build command after --")
        from lib.host_build_exchange import request_build, serve_builds

        try:
            if args.serve_builds:
                serve_builds(root, command, args.timeout, once=args.once)
                return 0
            result = request_build(root, args.timeout)
            print(json.dumps(result, ensure_ascii=False))
            return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[result["status"]]
        except KeyboardInterrupt:
            return 130
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            parser.exit(2, f"host build exchange: {exc}\n")
    if args.check_build:
        if command or any(options) or args.log or args.out:
            parser.error("--check-build only reads the checkpoint and its original build log")
        try:
            result = replay_build(root, args.check_build)
            print(json.dumps(result, ensure_ascii=False))
            return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[result["status"]]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            parser.exit(2, f"host build replay: {exc}\n")
    if args.check_installation or args.bind_verify_report:
        if command or any(options) or args.log or args.out:
            parser.error("host installation replay and report binding use the project's recorded handoff")
        try:
            record = _project_file(root, HANDOFF)
            if args.bind_verify_report:
                result = bind_verify_report(root, args.bind_verify_report)
            else:
                result = validate(root, json.loads(record.read_bytes()))
            print(json.dumps(result))
            return 0
        except (OSError, ValueError, KeyError, TypeError, AttributeError, BadZipFile) as exc:
            parser.exit(2, f"host Verify handoff: {exc}\n")
    if any(options) and not all(options):
        parser.error("host installation requires scope, signed-hap, java, sign-tool, hdc, device and bundle")
    if not args.log or not args.out:
        parser.error("build log and output are required")
    if not command:
        parser.error("a build command is required")
    root, log, out = (path.resolve() for path in (args.project_root, args.log, args.out))
    if not root.is_dir() or log == out:
        parser.error("project directory, log and a separate report are required")
    project_evidence = root / "spec/execution"
    if any(path.is_relative_to(root) and not path.is_relative_to(project_evidence) for path in (log, out)):
        parser.error("project-local output must be inside spec/execution")
    try:
        lock = Path(gettempdir()) / "i2h-harmony-signed-builds" / sha256(str(root).encode()).hexdigest()
        with locked(lock) if args.signed_hap else nullcontext():
            result, initial_stamp = (signed_checkpoint(root, log, command, args) if args.signed_hap else
                                     (checkpoint(root, log, command, args.timeout), None))
            atomic_write(out, json_bytes(result))
            if args.signed_hap and result["status"] == "PASS":
                publish(root, args, result, initial_stamp)
    except InstallFailure as exc:
        print(json.dumps({"build_status": result["status"], "install_failure": exc.receipt,
                          **exc.diagnostic}, ensure_ascii=False))
        return 2
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired, BadZipFile) as exc:
        parser.exit(2, f"host build checkpoint: {exc}\n")
    print(json.dumps({key: result[key] for key in ("status", "reason", "compiler_errors")}))
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
