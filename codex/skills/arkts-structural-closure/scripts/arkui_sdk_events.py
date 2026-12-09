"""Resolve a narrow ArkUI event finding against an explicitly pinned SDK."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


SDK_PATH = "I2H_ARKUI_SDK_COMMON"
SDK_DIGEST = "I2H_ARKUI_SDK_SHA256"
_METHODS = {"onTouch": "TouchEvent", "onKeyEvent": "KeyEvent"}
_TRIVIA = re.compile(r"/\*[\s\S]*?\*/|//[^\n]*|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`")
_CALLBACK = re.compile(
    r"\.(?P<method>onTouch|onKeyEvent)\s*\(\s*\(\s*(?P<receiver>[A-Za-z_$][\w$]*)"
    r"\s*:\s*(?P<type>TouchEvent|KeyEvent)\s*\)\s*=>\s*\{\s*"
    r"(?P<call>(?P=receiver)\s*\.\s*stopPropagation\s*\(\s*\))"
)


def _mask(source):
    return _TRIVIA.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), source)


def _sdk_members(path, expected):
    if not path or not expected or not re.fullmatch(r"[0-9a-f]{64}", expected):
        return None, set()
    try:
        declaration = Path(path).expanduser().resolve(strict=True)
        raw = declaration.read_bytes()
        source = _mask(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError):
        return None, set()
    if declaration.name != "common.d.ts" or sha256(raw).hexdigest() != expected:
        return None, set()
    supported = set()
    for event in _METHODS.values():
        matches = re.findall(rf"(?m)^\s*declare interface {event}\b[^{{]*\{{([^{{}}]*)\}}", source)
        if len(matches) == 1 and re.search(r"(?m)^\s*stopPropagation\s*:\s*\(\s*\)\s*=>\s*void\s*;", matches[0]):
            supported.add(event)
    return {"path": str(declaration), "sha256": expected}, supported


def event_dispositions(root, report, path=None, expected=None):
    """Return exactly the native finding IDs justified by the pinned declaration."""
    sdk, supported = _sdk_members(path or os.environ.get(SDK_PATH), expected or os.environ.get(SDK_DIGEST))
    if not sdk or not supported or report.get("errors"):
        return []
    findings = report.get("findings")
    files = report.get("scope_files")
    if not isinstance(findings, list) or not isinstance(files, list):
        return []
    results = []
    for finding in findings:
        if (not isinstance(finding, dict) or finding.get("rule_id") != "INVALID_MEMBER_CALL"
                or finding.get("severity") != "FAIL"
                or finding.get("reason") != "ClickEvent/TouchEvent does not expose stopPropagation in ArkTS."):
            continue
        ref, line, identity = (finding.get(key) for key in ("file", "line", "id"))
        if (not isinstance(ref, str) or ref not in files or type(line) is not int or line < 1
                or not isinstance(identity, str) or not re.fullmatch(r"INVALID_MEMBER_CALL:[0-9a-f]{16}", identity)):
            continue
        source_path = root / ref
        if Path(ref).is_absolute() or source_path.resolve() != source_path or source_path.suffix != ".ets":
            continue
        try:
            raw = source_path.read_bytes()
            source = _mask(raw.decode("utf-8-sig"))
        except (OSError, UnicodeError):
            continue
        # Apply a line-based result only when the relevant native call is unique on that line.
        matches = [match for match in _CALLBACK.finditer(source) if source.count("\n", 0, match.start("call")) + 1 == line]
        if len(matches) != 1 or source.splitlines()[line - 1].count("stopPropagation") != 1:
            continue
        match = matches[0]
        event = match["type"]
        if event not in supported or _METHODS[match["method"]] != event:
            continue
        if (re.search(rf"\b(?:interface|type|class|struct|enum)\s+{event}\b", source)
                or re.search(rf"\bimport\s+(?:\{{[^}}]*\b{event}\b[^}}]*\}}|{event}\b)", source)):
            continue
        results.append({"id": identity, "file": ref, "line": line, "event_type": event,
                        "source_sha256": sha256(raw).hexdigest(), "sdk": sdk})
    if len({row["id"] for row in results}) != len(results):
        return []
    return results


def run(executable, arguments):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--output-json", type=Path)
    args, unknown = parser.parse_known_args(arguments)
    if not args.project_root or unknown or not (os.environ.get(SDK_PATH) and os.environ.get(SDK_DIGEST)):
        return subprocess.run([executable, "verify_arkui_safety", *arguments], check=False).returncode
    with tempfile.TemporaryDirectory(prefix="arkui-sdk-events-") as directory:
        raw = Path(directory) / "safety.json"
        root = args.project_root.resolve()
        process = subprocess.run([executable, "verify_arkui_safety", "--project-root", str(root),
                                  "--output-json", str(raw)], check=False)
        if process.returncode not in (0, 1) or not raw.is_file():
            return process.returncode or 3
        report = json.loads(raw.read_bytes())
        proof = event_dispositions(root, report)
        proof_applied = bool(proof and report["summary"]["FAIL"] >= len(proof))
        if proof_applied:
            ids = {row["id"] for row in proof}
            report["findings"] = [row for row in report["findings"] if row["id"] not in ids]
            report["summary"]["FAIL"] -= len(proof)
            report["passed"] = report["summary"]["FAIL"] == 0
            report["sdk_event_dispositions"] = proof
            report["native_report_sha256"] = sha256(raw.read_bytes()).hexdigest()
            if args.output_json:
                from ios_fv_scope import write
                native = args.output_json.with_name(args.output_json.name + ".native.json")
                with tempfile.NamedTemporaryFile(dir=native.parent, delete=False) as temporary:
                    temporary.write(raw.read_bytes())
                Path(temporary.name).replace(native)
        if args.output_json:
            from ios_fv_scope import write
            write(args.output_json, report)
        else:
            if proof_applied:
                report["native_report"] = json.loads(raw.read_bytes())
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return (0 if report["passed"] else 1) if proof_applied else process.returncode
