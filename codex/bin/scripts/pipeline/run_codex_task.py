#!/usr/bin/env python3
"""Run one non-interactive Codex task with a project-local cumulative ledger."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from typing import Callable
from uuid import UUID

try:
    import fcntl
except ImportError:
    fcntl = None


POLICY_PATH = Path(__file__).with_name("execution-policy.json")
LIMITS = ("max_attempts", "max_tokens", "timeout_seconds")
TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")


def positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def private_path(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError(f"task ledger path must not be a symbolic link: {path.name}")
    return path


def save(path: Path, data: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def totals(ledger: dict) -> dict:
    rows = ledger["attempts"]
    return {
        "attempts": len(rows),
        "elapsed_ms": sum(row.get("elapsed_ms", 0) for row in rows),
        "known_tokens": sum(
            usage["input_tokens"] + usage["output_tokens"]
            for row in rows if (usage := row.get("usage")) is not None
        ),
        "usage_complete": all(row.get("usage_complete") is True for row in rows),
    }


def read_ledger(path: Path, project: Path, task_id: str, limits: dict | None = None) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if limits is None:
            raise
        return {"schema_version": 2, "project": str(project), "task_id": task_id,
                "limits": limits, "attempts": []}
    if (data["schema_version"], data["project"], data["task_id"]) != (2, str(project), task_id):
        raise ValueError("task ledger identity mismatch")
    if limits is not None:
        data["limits"] = {key: min(data["limits"][key], limits[key]) for key in LIMITS}
    return data


def remaining(ledger: dict) -> tuple[dict, str | None]:
    usage, limits = totals(ledger), ledger["limits"]
    left = {
        "attempts": limits["max_attempts"] - usage["attempts"],
        "tokens": limits["max_tokens"] - usage["known_tokens"],
        "elapsed_ms": limits["timeout_seconds"] * 1000 - usage["elapsed_ms"],
    }
    if not usage["usage_complete"]:
        reason = "earlier_attempt_usage_unknown"
    else:
        reason = next((f"{key}_exhausted" for key, value in left.items() if value <= 0), None)
    return {key: max(0, value) for key, value in left.items()}, reason


def thread_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(UUID(value))
    except ValueError:
        return None


def inspect_events(path: Path, resumed_thread: str | None) -> tuple[str | None, dict | None, bool]:
    session, usage, terminal, uncertain = None, None, None, False
    with path.open("rb") as stream:
        for line in stream:
            try:
                event = json.loads(line)
                kind = event["type"]
            except (ValueError, KeyError, TypeError):
                uncertain = True
                continue
            if kind == "thread.started":
                found = thread_id(event.get("thread_id"))
                if found is None or (session is not None and session != found):
                    uncertain = True
                else:
                    session = found
            if kind not in ("turn.completed", "turn.failed"):
                continue
            if terminal is not None and event != terminal:
                uncertain = True
                continue
            terminal = event
            reported = event.get("usage")
            if kind != "turn.completed" or not isinstance(reported, dict):
                continue
            if not all(type(reported.get(field)) is int and reported[field] >= 0 for field in TOKEN_FIELDS[:3]):
                continue
            optional = reported.get("reasoning_output_tokens")
            if (reported["cached_input_tokens"] <= reported["input_tokens"]
                    and (optional is None or type(optional) is int and 0 <= optional <= reported["output_tokens"])):
                usage = {key: reported[key] for key in TOKEN_FIELDS if reported.get(key) is not None}
    complete = bool(session and usage is not None and not uncertain and resumed_thread in (None, session))
    return session, usage, complete


def usage_delta(current: dict | None, previous: dict | None) -> dict | None:
    """When resuming, account for the increase in the native thread's counters."""
    if current is None or previous is None:
        return current
    delta = {key: current[key] - previous[key] for key in TOKEN_FIELDS if key in current and key in previous}
    if (any(value < 0 for value in delta.values())
            or delta["cached_input_tokens"] > delta["input_tokens"]
            or delta.get("reasoning_output_tokens", 0) > delta["output_tokens"]):
        return None
    return delta


def codex_command(route: dict, project: Path, resumed: str | None) -> list[str]:
    command = [
        "codex", "-a", "never", "--sandbox", route["sandbox"], "exec",
        "-c", 'model_provider="openai"',
        "-c", f'model_reasoning_effort="{route["effort"]}"',
        "--disable", "multi_agent", "--disable", "multi_agent_v2",
    ]
    if resumed:
        command += ["resume"]
    command += ["--skip-git-repo-check", "--json", "--model", route["model"]]
    if resumed:
        command += [resumed]
    else:
        command += ["--cd", str(project)]
    return [*command, "-"]


def stop_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=0.4)
    except subprocess.TimeoutExpired:
        pass
    # The leader may have exited while another member still holds the group.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


@contextmanager
def capture_interrupt():
    received = []
    previous = {sig: signal.signal(sig, lambda signum, _: received.append(signum))
                for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield received
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


class WaitStopped(Exception):
    def __init__(self, signum: int):
        self.signum = signum


def wait_for_exit(process: subprocess.Popen, deadline: float, received: list[int]) -> int:
    """Block in the OS until the child exits, a signal arrives, or time expires."""
    def stop(signum, _):
        raise WaitStopped(signum)

    signals = (signal.SIGALRM, signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    previous = {}
    try:
        for sig in signals:
            previous[sig] = signal.signal(sig, stop)
        if received:
            raise WaitStopped(received[0])
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0:
            raise WaitStopped(signal.SIGALRM)
        signal.setitimer(signal.ITIMER_REAL, remaining_seconds)
        return process.wait()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def execute(command: list[str], project: Path, prompt: bytes, directory: Path,
            row: dict, time_budget: float, resumed: str | None, previous_usage: dict | None) -> int:
    events_path = directory / row["events"]
    stderr_path = directory / row["stderr"]
    started = time.monotonic()
    deadline = started + time_budget
    process, stop_reason, returncode = None, None, 1
    with capture_interrupt() as received, tempfile.TemporaryFile() as stdin:
        stdin.write(prompt)
        stdin.seek(0)
        try:
            with events_path.open("xb") as events, stderr_path.open("xb") as stderr:
                process = subprocess.Popen(command, cwd=project, stdin=stdin, stdout=events,
                                           stderr=stderr, start_new_session=True)
                observed = wait_for_exit(process, deadline, received)
                returncode = observed if observed >= 0 else 128 - observed
        except WaitStopped as exc:
            if exc.signum == signal.SIGALRM:
                stop_reason, returncode = "timed_out", 124
            else:
                stop_reason, returncode = "interrupted", 128 + exc.signum
        except OSError:
            stop_reason, returncode = "launch_error", 127
        finally:
            if process is not None:
                stop_group(process)

    session, reported_usage, complete = (
        inspect_events(events_path, resumed) if events_path.is_file() else (None, None, False)
    )
    usage = usage_delta(reported_usage, previous_usage) if resumed in (None, session) else None
    complete = complete and usage is not None and stop_reason is None
    if stop_reason:
        status = stop_reason
    elif not complete:
        status = "usage_unknown"
        returncode = returncode or 65
    else:
        status = "finished" if returncode == 0 else "cli_failed"
    row.update(status=status, thread_id=session, reported_usage=reported_usage, usage=usage, usage_complete=complete,
               elapsed_ms=math.ceil((time.monotonic() - started) * 1000), exit_code=returncode)
    return returncode


def output(data: dict) -> None:
    print(json.dumps(data, ensure_ascii=False))


def admission(ledger: dict, route: dict, resume: bool) -> tuple[dict, str | None, str | None]:
    left, denial = remaining(ledger)
    rows = ledger["attempts"]
    if rows and rows[0]["sandbox"] == "read-only" and route["sandbox"] != "read-only":
        denial = denial or "sandbox_scope_expansion"
    resumed = thread_id(rows[-1].get("thread_id")) if resume and rows else None
    if resume and not resumed:
        denial = denial or "no_ledger_thread"
    return left, denial, resumed


def launch_background(ledger_path: Path, ledger: dict, row: dict, run: Callable[[], int]) -> int:
    """Hand the locked attempt to one detached guard and release the caller."""
    save(ledger_path, ledger)
    try:
        guard_pid = os.fork()
    except OSError:
        row.update(status="launch_error", exit_code=127, elapsed_ms=0, usage_complete=True)
        save(ledger_path, ledger)
        output({"status": "launch_error", "ledger": str(ledger_path)})
        return 127
    if guard_pid:
        output({"status": "queued", "guard_pid": guard_pid, "attempt": len(ledger["attempts"]),
                "ledger": str(ledger_path)})
        return 0

    # The child keeps the inherited lock until it has written the terminal row.
    code = 2
    try:
        os.setsid()
        notice = ledger_path.parent / f"attempt-{len(ledger['attempts'])}.guard"
        with open(os.devnull, "rb") as stdin, notice.open("xb") as log:
            os.dup2(stdin.fileno(), sys.stdin.fileno())
            os.dup2(log.fileno(), sys.stdout.fileno())
            os.dup2(log.fileno(), sys.stderr.fileno())
        code = run()
        sys.stdout.flush()
        sys.stderr.flush()
    except BaseException:
        # Retain unknown accounting after an unexpected guard failure.
        row.update(status="guard_error", usage_complete=False, exit_code=2)
        try:
            save(ledger_path, ledger)
        finally:
            os._exit(2)
    os._exit(code)


def start(args: argparse.Namespace, route: dict, limits: dict, project: Path, directory: Path) -> int:
    ledger_path = private_path(directory / "ledger.json")
    if args.status:
        try:
            ledger = read_ledger(ledger_path, project, args.task_id)
        except FileNotFoundError:
            output({"status": "missing", "ledger": str(ledger_path)})
            return 2
        left, denial = remaining(ledger)
        if args.summary:
            last = ledger["attempts"][-1] if ledger["attempts"] else {}
            phase = last.get("status", "ready")
            output({"status": phase, "attempts": len(ledger["attempts"]),
                    "known_tokens": totals(ledger)["known_tokens"], "remaining": left,
                    "next_denial": None if phase in {"queued", "running"} else denial,
                    "ledger": str(ledger_path)})
            return 0
        output({**ledger, "totals": totals(ledger), "remaining": left, "next_denial": denial})
        return 0
    if args.dry_run:
        ledger = read_ledger(ledger_path, project, args.task_id, limits)
        left, denial, resumed = admission(ledger, route, args.resume)
        output({"dry_run": True, "route": route, "limits": ledger["limits"],
                "remaining": left, "next_denial": denial, "ledger": str(ledger_path),
                "background": args.background,
                "resume_requested": args.resume, "command": codex_command(route, project, resumed) if not denial else None})
        return 0
    if fcntl is None:
        raise ValueError("Codex task runner requires POSIX file locks and process groups")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    with private_path(directory / "task.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            output({"status": "blocked", "reason": "task_locked", "ledger": str(ledger_path)})
            return 75
        ledger = read_ledger(ledger_path, project, args.task_id, limits)
        left, denial, resumed = admission(ledger, route, args.resume)
        if denial:
            ledger["last_denial"] = denial
            save(ledger_path, ledger)
            output({"status": "blocked", "reason": denial, "next_denial": denial,
                    "remaining": left, "ledger": str(ledger_path)})
            return 75

        previous_usage = ledger["attempts"][-1]["reported_usage"] if resumed else None
        prompt = args.prompt_file.read_bytes()
        if args.repair_claim:
            execute_scripts = project / ".agents/skills/i2h-execute/scripts"
            sys.path.insert(0, str(execute_scripts))
            from lib.root_repair import start_claim
            claim = start_claim(project, args.repair_claim, args.task_id)
            if claim["status"] != "PASS":
                output({**claim, "status": "blocked"})
                return 75
        index = len(ledger["attempts"]) + 1
        row = {**route, "stage": args.stage, "status": "queued", "queued_at": time.time(),
               "prompt_sha256": sha256(prompt).hexdigest(), "resumed_thread": resumed,
               "events": f"attempt-{index}.jsonl", "stderr": f"attempt-{index}.stderr"}
        ledger["attempts"].append(row)
        if args.repair_claim:
            row["repair_attempt_id"] = args.repair_claim
        ledger.pop("last_denial", None)

        def run() -> int:
            row.update(status="running", started_at=time.time(), guard_pid=os.getpid())
            save(ledger_path, ledger)
            code = execute(codex_command(route, project, resumed), project, prompt, directory,
                           row, left["elapsed_ms"] / 1000, resumed, previous_usage)
            save(ledger_path, ledger)
            remaining_budget, next_denial = remaining(ledger)
            output({**row, "ledger": str(ledger_path), "totals": totals(ledger),
                    "remaining": remaining_budget, "next_denial": next_denial})
            return code

        return launch_background(ledger_path, ledger, row, run) if args.background else run()


def main() -> int:
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    profiles = policy["profiles"]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--task-id", required=True, help="stable identifier for this feature or root cause")
    parser.add_argument("--stage", default="i2h", help="receipt label")
    parser.add_argument("--prompt-file", type=Path, help="path to the bounded task prompt")
    parser.add_argument("--profile", choices=profiles, default=policy["default_profile"])
    parser.add_argument("--effort", choices=("low", "medium", "high", "xhigh"))
    parser.add_argument("--sandbox", choices=("read-only", "workspace-write"), default="read-only")
    parser.add_argument("--max-attempts", type=positive_int)
    parser.add_argument("--max-tokens", type=positive_int)
    parser.add_argument("--timeout-seconds", type=positive_int)
    parser.add_argument("--resume", action="store_true", help="resume the most recent thread in this task's ledger")
    parser.add_argument("--repair-claim", help="single dispatch token issued by the shared project root repair gate")
    parser.add_argument("--background", action="store_true", help="return after dispatch and let a detached guard record the result")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--status", action="store_true")
    parser.add_argument("--summary", action="store_true", help="return a short status receipt for a stage handoff")
    args = parser.parse_args()
    if args.repair_claim and (args.resume or args.status or args.dry_run
                              or not re.fullmatch(r"[a-f0-9]{64}", args.repair_claim)):
        parser.error("--repair-claim requires a new dispatch and the recorded SHA-256 token")
    if args.status and args.background:
        parser.error("--status reads the ledger without running a background task")
    if args.summary and not args.status:
        parser.error("--summary requires --status")
    if not 0 < len(args.task_id) <= 256 or not args.task_id.isprintable() or not args.task_id.strip():
        parser.error("--task-id must be printable and between 1 and 256 characters")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", args.stage):
        parser.error("--stage must be a valid receipt label")
    preset = profiles[args.profile]
    if preset["read_only"] and args.sandbox != "read-only":
        parser.error(f"the {args.profile} profile requires a read-only filesystem sandbox")
    if not args.status and (not args.prompt_file or not args.prompt_file.is_file()):
        parser.error("--prompt-file must identify a file")
    project = args.project_root.resolve(strict=True)
    if not project.is_dir():
        parser.error("--project-root must be a directory")
    defaults = {**preset, "max_attempts": policy["max_attempts"]}
    limits = {key: min(defaults[key], getattr(args, key) or defaults[key]) for key in LIMITS}
    route = {"profile": args.profile, "model": preset["model"], "effort": args.effort or preset["effort"],
             "sandbox": args.sandbox}
    runtime = private_path(project / ".migbot")
    directory = private_path(private_path(runtime / "execution-ledger") / sha256(args.task_id.encode()).hexdigest())
    return start(args, route, limits, project, directory)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, TypeError, KeyError) as exc:
        output({"status": "blocked", "reason": f"invalid_task_runtime:{type(exc).__name__}"})
        raise SystemExit(2) from None
