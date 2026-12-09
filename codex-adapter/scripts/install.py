#!/usr/bin/env python3
"""Install the generated iOS migration tool into a Codex project."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "migbot" / "scripts"))
from lib.ui_delivery_runtime import EXECUTE_SKILL, stage_execute_skill


SKILLS = Path(".agents/skills")
AGENTS = Path(".codex/agents")
RECORD = Path(".migbot/codex-install.json")
RUNTIME = Path(".migbot/bin")
MAPPINGS = Path(".migbot/mappings")
CONFIG = Path(".migbot/config.json")
RUNTIME_ENTRIES = ("i2h", "i2h-tool", "i2h-bootstrap")
SPEC_DIRS = [
    Path("spec/.i2h"), Path("spec/baseline/ui"),
    Path("spec/baseline/features"), Path("spec/baseline/plans"),
]


def exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def project_path(project: Path, relative: Path) -> Path:
    path = project / relative
    if not path.parent.resolve().is_relative_to(project):
        raise ValueError(f"project path resolves outside the project: {path}")
    return path


@contextmanager
def project_lock(project: Path):
    if os.name == "nt":
        import msvcrt

        path = project_path(project, Path(".migbot/codex-install.lock"))
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as handle:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            yield
    else:
        import fcntl

        descriptor = os.open(project, os.O_RDONLY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)


def load_owned_assets(project: Path) -> set[Path]:
    path = project_path(project, RECORD)
    if not exists(path):
        return set()
    if path.is_symlink():
        raise ValueError(f"install record must not be a symbolic link: {path}")
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("schema_version") != 1:
        raise ValueError(f"invalid install record: {path}")
    owned = set()
    for key, parent in (("skills", SKILLS), ("agents", AGENTS)):
        names = record.get(key)
        if not isinstance(names, list) or any(
            not isinstance(name, str) or name in {"", ".", ".."} or Path(name).name != name
            for name in names
        ):
            raise ValueError(f"invalid {key} list in {path}")
        owned.update(parent / name for name in names)
    # Older schema-1 records did not track runtime files. Keep their unknown
    # files, but track every new installation so subsequent upgrades can remove
    # retired entry points without deleting project extensions.
    runtime = record.get("runtime", [])
    if not isinstance(runtime, list) or len(set(map(str, runtime))) != len(runtime):
        raise ValueError(f"invalid runtime list in {path}")
    for name in runtime:
        if not isinstance(name, str) or "\\" in name:
            raise ValueError(f"invalid runtime path in {path}")
        relative = Path(name)
        if (relative.as_posix() != name or relative.is_absolute()
                or any(part in {".", ".."} for part in relative.parts)
                or not any(relative != parent and relative.is_relative_to(parent)
                           for parent in (RUNTIME, MAPPINGS))):
            raise ValueError(f"invalid runtime path in {path}")
        if project_path(project, relative).is_dir():
            raise ValueError(f"runtime record must identify files, not directories: {name}")
        owned.add(relative)
    return owned


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def copy_asset(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
    else:
        shutil.copy2(source, destination)


def runtime_files(codex: Path) -> dict[Path, Path]:
    sources = {}
    for directory, destination in ((codex / "bin", RUNTIME), (codex / "mappings", MAPPINGS)):
        for item in sorted(directory.rglob("*")):
            relative = item.relative_to(directory)
            if item.is_file() and "__pycache__" not in relative.parts and item.name != ".DS_Store":
                sources[destination / relative] = item
    if not all(RUNTIME / name in sources for name in RUNTIME_ENTRIES):
        raise ValueError("build is missing i2h runtime entry points")
    if MAPPINGS / "swiftui-to-arkui.json" not in sources:
        raise ValueError("build is missing iOS to ArkUI mappings")
    return sources


class InstallRecoveryError(OSError):
    """Keep the staging directory when any original asset cannot be restored."""

    def __init__(self, stage: Path, errors: list[str]):
        self.stage = stage
        super().__init__(f"installation rollback incomplete; retained backups and recovery journal at {stage}. "
                         + "; ".join(errors))


@contextmanager
def package_stage(project: Path):
    stage = Path(tempfile.mkdtemp(prefix=".i2h-codex-package-", dir=project))
    retain = False
    try:
        yield stage
    except InstallRecoveryError:
        retain = True
        raise
    finally:
        if not retain:
            shutil.rmtree(stage)


def identity(path: Path) -> list[int]:
    stat = path.lstat()
    return [stat.st_dev, stat.st_ino]


def publish(project: Path, stage: Path, changes: dict[Path, bool]) -> None:
    """Replace managed assets and restore previous copies if a rename fails."""
    installed = []
    try:
        for relative, deploy in changes.items():
            destination = project_path(project, relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            backup = stage / "previous" / relative
            had_previous = exists(destination)
            payload = stage / "payload" / relative
            entry = {"relative": relative.as_posix(), "deploy": deploy,
                     "previous_identity": identity(destination) if had_previous else None,
                     "payload_identity": identity(payload) if deploy else None}
            # Track intent before rename: a signal can arrive immediately after
            # the OS moved a file and before Python assigns a result.
            installed.append(entry)
            write_json(stage / "TRANSACTION.json", {
                "schema_version": 1, "status": "PUBLISHING", "project": str(project),
                "stage": str(stage), "assets": installed,
            })
            if had_previous:
                backup.parent.mkdir(parents=True, exist_ok=True)
                destination.replace(backup)
            if deploy:
                payload.replace(destination)
    except BaseException as original:
        errors = []
        for entry in reversed(installed):
            try:
                destination = project_path(project, Path(entry["relative"]))
                backup = stage / "previous" / entry["relative"]
                previous = entry["previous_identity"]
                if previous is not None and not exists(backup):
                    if not exists(destination) or identity(destination) != previous:
                        raise OSError("original asset not found at destination or backup")
                    entry["rollback"] = "ORIGINAL_ALREADY_PRESENT"
                    continue
                if previous is not None and identity(backup) != previous:
                    raise OSError("backup identity changed")
                if exists(destination):
                    if identity(destination) != entry["payload_identity"]:
                        raise OSError("unexpected asset at destination; not removed")
                    if destination.is_dir() and not destination.is_symlink():
                        shutil.rmtree(destination)
                    else:
                        destination.unlink()
                if previous is not None:
                    backup.replace(destination)
                entry["rollback"] = "RESTORED" if previous is not None else "NEW_ASSET_REMOVED"
            except BaseException as error:
                entry["rollback"] = "INCOMPLETE"
                entry["error"] = f"{type(error).__name__}: {error}"
                errors.append(entry["relative"] + ": " + entry["error"])
        if errors:
            journal = {"schema_version": 1, "status": "ROLLBACK_INCOMPLETE",
                       "project": str(project), "stage": str(stage),
                       "original_error": f"{type(original).__name__}: {original}",
                       "assets": installed, "errors": errors,
                       "recovery": "Keep this directory. Restore only INCOMPLETE originals from previous/ to their recorded project paths after verifying identities. Do not retry installation until recovery is reviewed."}
            try:
                write_json(stage / "RECOVERY.json", journal)
            except BaseException as error:
                errors.append(f"recovery journal write failed: {type(error).__name__}: {error}")
            raise InstallRecoveryError(stage, errors) from original
        raise


def install(project: Path, codex: Path, ios: str | None, language: str, adopt_existing: bool = False) -> None:
    pending = sorted(path for path in project.glob(".i2h-codex-package-*")
                     if path.is_dir() or path.is_symlink())
    if pending:
        raise ValueError(f"unfinished installation staging directory: {pending[0]}. "
                         "Review retained originals and recovery journal before retrying.")
    skills = {
        SKILLS / entry.name: entry
        for entry in sorted((codex / "skills").iterdir())
        if (entry / "SKILL.md").is_file()
    }
    agents = {AGENTS / entry.name: entry for entry in sorted((codex / "agents").glob("*.toml"))}
    required_skills = {"i2h-init", "i2h-run", "i2h-build", "i2h-spec", "i2h-plan", EXECUTE_SKILL,
                       "i2h-verify", "i2h-retrospect"}
    if not required_skills.issubset({path.name for path in skills}) or not agents:
        raise ValueError("build is missing i2h entry skills or Codex agents")

    owned = load_owned_assets(project)
    if not adopt_existing:
        conflicts = sorted(relative for relative in (skills | agents).keys() - owned
                           if exists(project_path(project, relative)))
        if conflicts:
            raise ValueError(
                f"existing project asset is not managed by this installer: {conflicts[0]}. "
                "Use --adopt-existing to replace matching skills and agents from a previous manual install."
            )

    runtime = runtime_files(codex)
    sources = skills | agents | runtime
    changes = {relative: True for relative in sources}
    changes.update({relative: False for relative in sorted(owned - sources.keys())})
    changes.update({relative: True for relative in SPEC_DIRS if not exists(project_path(project, relative))})
    if not exists(project_path(project, CONFIG)):
        changes[CONFIG] = True
    changes[RECORD] = True
    for relative in changes:
        project_path(project, relative)

    with package_stage(project) as stage:
        payload = stage / "payload"
        execute = SKILLS / EXECUTE_SKILL
        (payload / execute).parent.mkdir(parents=True)
        stage_execute_skill(sources.pop(execute), payload / execute)
        for relative, source in sources.items():
            destination = payload / relative
            copy_asset(source, destination)
            if relative.parent == RUNTIME and relative.name in RUNTIME_ENTRIES:
                destination.chmod(destination.stat().st_mode | 0o111)
        if CONFIG in changes:
            write_json(payload / CONFIG, {
                "version": "1.0.0", "language": language, "ios": ios or "../ios-app",
                "harmonyos": ".", "xcode": "", "xcrun": "", "simctl": "", "deveco": "",
                "hvigorw": "", "hdc": "", "app_name": "", "confirmed": False,
                "bundle_identity_policy": "source-ios-v1",
            })
        for relative in SPEC_DIRS:
            if relative in changes:
                (payload / relative).mkdir(parents=True)
        write_json(payload / RECORD, {
            "schema_version": 1, "skills": sorted(path.name for path in skills),
            "agents": sorted(path.name for path in agents),
            "runtime": sorted(path.as_posix() for path in runtime),
        })
        scope_probe = subprocess.run(
            [sys.executable, "-E", "-B", str(payload / SKILLS / "i2h-plan/scripts/acceptance_plan.py"),
             "--project-root", str(project), "scope-status"],
            capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        if scope_probe.returncode:
            scope_status = "INVALID"
            scope_detail = scope_probe.stderr.strip()
        else:
            scope = json.loads(scope_probe.stdout)
            scope_status = scope.get("status")
            if scope_status not in {"ACTIVE", "NOT_CONFIGURED"}:
                raise ValueError("invalid scope protection status from staged runtime")
            scope_detail = ""
        publish(project, stage, changes)
    print(f"Installed {len(skills)} skills, {len(agents)} agents and i2h runtime into {project}")
    print(f"scope_protection: {scope_status}" + (f" — {scope_detail}" if scope_detail else ""))
    if scope_status == "NOT_CONFIGURED":
        print("在明确的阶段升级断点，使用 .agents/skills/i2h-plan/scripts/acceptance_plan.py "
              "activate-protection 接入已批准的独立场景快照。")
    print("Open the project in Codex and invoke $i2h-init.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", "--target", type=Path, default=Path.cwd(),
                        help="Existing HarmonyOS project directory (default: current directory)")
    parser.add_argument("--ios", "--ios-path", type=Path, help="Source iOS directory, relative to the project if needed")
    parser.add_argument("--lang", choices=("zh", "en"), default="zh", help="Initial configuration language")
    parser.add_argument("--codex-dir", type=Path, default=REPO / "codex", help="Generated Codex distribution")
    parser.add_argument("--migration-host", help="Accepted legacy migration host option; installation is local")
    parser.add_argument("--scope", help="Accepted legacy install scope option; files are installed in the project")
    parser.add_argument("--adopt-existing", action="store_true",
                        help="Replace matching skills and agents from a previous manual installation")
    args = parser.parse_args()
    project = args.project.expanduser().resolve()
    ios = str(args.ios.expanduser()) if args.ios else None
    try:
        if not project.is_dir():
            raise ValueError(f"project directory does not exist: {project}")
        with project_lock(project):
            install(project, args.codex_dir.expanduser().resolve(), ios, args.lang, args.adopt_existing)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"package_error: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
