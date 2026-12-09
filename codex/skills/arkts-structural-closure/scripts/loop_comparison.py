"""Validate and normalize fingerprint comparison inputs without changing detector evidence."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from uuid import uuid4

VERDICT_STATUS = {"CONVERGED": 0, "CONTINUE": 1, "STALLED": 2, "REGRESSED": 2, "EXHAUSTED": 2}


def _write(path, data):
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def incomplete_path(state_path):
    path = state_path.resolve()
    return path.with_name(path.name + ".incomplete.json")


def incomplete(reason, output=None, state_path=None):
    result = {"verdict": "INCOMPLETE", "reason": reason}
    print(f"INCOMPLETE: {reason}", file=sys.stderr)
    destinations = []
    if state_path:
        destinations.append(incomplete_path(state_path))
    if output:
        destinations.append(output)
    for path in destinations:
        try:
            _write(path, (json.dumps(result) + "\n").encode("utf-8"))
        except OSError as error:
            print(f"unable to record incomplete iteration: {error}", file=sys.stderr)
    return 3


def comparison_input(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("history"), list):
        raise ValueError("history: expected an array")
    value = deepcopy(payload)
    states = [(f"history[{i}]", state) for i, state in enumerate(value["history"])]
    if "current" in value:
        states.append(("current", value["current"]))
    for where, state in states:
        if not isinstance(state, dict) or not isinstance(state.get("fingerprint"), list):
            raise ValueError(f"{where}.fingerprint: expected an array")
        for index, row in enumerate(state["fingerprint"]):
            key = f"{where}.fingerprint[{index}]"
            if (not isinstance(row, list) or len(row) != 3
                    or not isinstance(row[0], str) or not row[0]
                    or not isinstance(row[2], str) or not row[2]):
                raise ValueError(f"{key}: expected [path, line, rule]")
            line = row[1]
            if isinstance(line, str) and re.fullmatch(r"[0-9]{1,12}", line):
                line = int(line)
            if type(line) is int and line >= 0:
                row[1] = f"line:{line}"
            elif (isinstance(line, str) and row[2].startswith("arkui:")
                    and re.fullmatch(re.escape(row[2][6:]) + r":[0-9a-f]{16}", line)):
                # ArkUI safety uses a stable finding ID instead of a line number.
                row[1] = f"id:{line}"
            else:
                raise ValueError(f"{key}[1]: expected a nonnegative line number or matching ArkUI finding ID")
    return value


def run_comparison(executable, arguments):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--output-json", type=Path)
    args, unknown = parser.parse_known_args(arguments)
    if any(arg in {"--help", "-h"} for arg in unknown) or args.state_file is None:
        return subprocess.run([executable, "loop_runner", *arguments], check=False).returncode
    if args.output_json and args.output_json.resolve() == args.state_file.resolve():
        return incomplete("output JSON cannot replace the comparison input")
    try:
        value = json.loads(args.state_file.read_bytes())
        if not isinstance(value, dict) or "current" not in value:
            raise ValueError("current: expected a comparison snapshot")
        normalized = comparison_input(value)
        with tempfile.TemporaryDirectory(prefix="arkts-loop-compare-") as temporary:
            path = Path(temporary) / "comparison.json"
            result = path.with_name("verdict.json")
            path.write_text(json.dumps(normalized, ensure_ascii=False), encoding="utf-8")
            command = [executable, "loop_runner", *unknown, "--state-file", str(path), "--output-json", str(result)]
            status = subprocess.run(command, check=False).returncode
            raw = result.read_bytes()
            verdict = json.loads(raw)
            if not isinstance(verdict, dict) or VERDICT_STATUS.get(verdict.get("verdict")) != status:
                raise ValueError("native loop runner did not produce a matching verdict")
            if args.output_json:
                _write(args.output_json, raw)
            else:
                sys.stdout.buffer.write(raw)
            return status
    except (OSError, ValueError) as error:
        return incomplete(f"invalid loop comparison input: {error}", args.output_json)


def run_native_iteration(executable, arguments):
    """Keep the unscoped native detector diagnostics when its comparator fails."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--output-json", type=Path)
    args, _ = parser.parse_known_args(arguments[1:])
    if args.state_file and args.output_json and args.output_json.resolve() == args.state_file.resolve():
        return incomplete("output JSON cannot replace the iteration history")
    proc = subprocess.run([executable, "structural_loop", *arguments], check=False, stderr=subprocess.PIPE)
    sys.stderr.buffer.write(proc.stderr)
    if proc.returncode != 0 and b" in _fp_key" in proc.stderr and b"TypeError:" in proc.stderr:
        return incomplete("native loop comparator rejected the fingerprint; retained detector JSON can be inspected",
                          args.output_json, args.state_file)
    if args.state_file and proc.returncode in (0, 1, 2):
        blocked = incomplete_path(args.state_file)
        if blocked.exists() and args.state_file.is_file() and args.state_file.stat().st_mtime_ns > blocked.stat().st_mtime_ns:
            last = json.loads(args.state_file.read_bytes()).get("last_verdict", {})
            if VERDICT_STATUS.get(last.get("verdict")) == proc.returncode:
                blocked.unlink()
    return proc.returncode
