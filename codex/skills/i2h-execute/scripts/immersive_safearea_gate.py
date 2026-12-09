#!/usr/bin/env python3
"""Execute the source-driven immersive/safe-area closure gate.

The iOS delivery inventory carries ``needs_immersive_safearea`` for pages
whose SwiftUI source uses an immersive modifier or a full-screen destination.
This command runs the existing structural-closure checker and writes a
content-addressed, reviewable receipt for the i2h pipeline.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.ios_ui_delivery_gate import _code, _component_bodies, _method
from lib.ui_safearea_foreground import local_imports, render_calls
from ui_obligation_gate import _closing_delimiter, _runtime_build_profile, _static_tabs_sources


_PADDING_EDGE = re.compile(
    r"\s*(top|bottom|left|right)\s*:\s*"
    r"([A-Za-z_$][\w$]*)\s*\.\s*([A-Za-z_$][\w$]*)\s*"
)
_RAW_DIMENSION = re.compile(
    r"(?<![\w$.])(?P<owner>[A-Za-z_$][\w$]*)\s*\.\s*(?P<field>[A-Za-z_$][\w$]*)\s*=\s*"
    r"(?:(?:[A-Za-z_$][\w$]*\s*\.\s*)+getWindowAvoidArea\s*\([^()]*\)"
    r"|(?P<event>[A-Za-z_$][\w$]*)\s*\.\s*area)"
    r"\s*\.\s*(?:top|bottom|left|right)Rect\s*\.\s*(?:height|width)[ \t]*(?=;|\r?$|\})",
    re.M,
)
_AVOID_EVENT = re.compile(
    r"""\.\s*on\s*\(\s*(?P<quote>['"])avoidAreaChange(?P=quote)\s*,\s*"""
    r"\(\s*(?P<event>[A-Za-z_$][\w$]*)(?:\s*:[^()]+)?\s*\)\s*=>\s*\{"
)
def _padding_properties(body: str):
    """Match only simple direct properties of a padding object literal."""
    if not body.startswith("{") or not body.endswith("}"):
        return
    segment = 1
    index = segment
    while index < len(body):
        character = body[index]
        if character in "([{":
            closing = _closing_delimiter(body, index + 1, character, {"(": ")", "[": "]", "{": "}"}[character])
            if closing is None:
                return
            index = closing
        elif character in ",}":
            if property_match := _PADDING_EDGE.fullmatch(body[segment:index]):
                yield property_match.groups()
            segment = index + 1
        index += 1


def _render_insets(code: str, path: Path, imports: dict, ancestor=frozenset()):
    """Yield each direct child, its own padding and any actual enclosing padding."""
    for symbol, _, children, modifiers in render_calls(code):
        properties = (item for modifier, value in modifiers if modifier == "padding"
                      for item in _padding_properties(value))
        padding = frozenset((edge, *imports.get(owner, (path, owner)), field)
                            for edge, owner, field in properties)
        yield imports.get(symbol, (path, symbol)), padding, ancestor
        yield from _render_insets(children, path, imports, ancestor | padding)


def _safearea_findings(project: Path) -> list[dict[str, Any]]:
    sources = _static_tabs_sources(project, _runtime_build_profile(project))
    imports = {path: local_imports(project, path, source) for path, source in sources.items()}
    code = {path: _code(source) for path, source in sources.items()}
    render = {}
    applied = {}
    for path, source in code.items():
        for symbol, component in _component_bodies(source).items():
            build = _method(component, "build")
            if build:
                nodes = list(_render_insets(build, path, imports[path]))
                render[path, symbol] = nodes
                applied[path, symbol] = frozenset(key for _, padding, _ in nodes for key in padding)
    used_state = {key[1:] for padding in applied.values() for key in padding}

    errors: list[dict[str, Any]] = []
    for path, source in code.items():
        callbacks = []
        for event in _AVOID_EVENT.finditer(_code(sources[path], keep_strings=True)):
            if source[event.start()] != ".":
                continue
            close = _closing_delimiter(source, event.end(), "{", "}")
            if close is not None:
                callbacks.append((event["event"], event.end(), close))
        for raw in _RAW_DIMENSION.finditer(source):
            if raw["event"] and not any(name == raw["event"] and start <= raw.start() < end
                                        for name, start, end in callbacks):
                continue
            origin = (*imports[path].get(raw["owner"], (path, raw["owner"])), raw["field"])
            if origin not in used_state:
                continue
            errors.append({
                "code": "SAFEAREA_WINDOW_PIXELS_IN_LAYOUT_PADDING",
                "file": path.relative_to(project).as_posix(),
                "line": source.count("\n", 0, raw.start()) + 1,
                "state": f'{raw["owner"]}.{raw["field"]}',
                "message": "Convert window rectangle pixels to vp before publishing state used by numeric ArkUI padding.",
            })

    duplicates = set()
    for host, nodes in render.items():
        for child, own, ancestors in nodes:
            overlap = (ancestors & own) | ((ancestors | own) & applied.get(child, frozenset()))
            if overlap:
                duplicates.add((host, child, tuple(sorted({key[0] for key in overlap}))))
    for (host_file, host_symbol), (child_file, child_symbol), edges in sorted(duplicates):
        errors.append({
            "code": "SAFEAREA_DUPLICATE_FOREGROUND_PADDING",
            "file": host_file.relative_to(project).as_posix(),
            "host_component": host_symbol,
            "child_file": child_file.relative_to(project).as_posix(),
            "child_component": child_symbol,
            "edges": list(edges),
            "message": "Apply a shared system inset once along the mounted foreground path.",
        })
    return errors


def _inventory_path(root: Path) -> Path | None:
    for path in (
        root / "spec/baseline/ui-delivery-approved.json",
        root / "spec/baseline/plans/stage1-ui-delivery.json",
        root / "spec/baseline/plans/ui-delivery-approved.json",
    ):
        if path.is_file():
            return path
    return None


def _checker_path(root: Path, explicit: str | None = None) -> Path | None:
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.extend((
        root / ".agents/skills/arkts-structural-closure/scripts/check-fullscreen-immersive-safearea.sh",
        Path(__file__).resolve().parents[2] / "arkts-structural-closure/scripts/check-fullscreen-immersive-safearea.sh",
    ))
    return next((path for path in candidates if path.is_file()), None)


def _layers(stdout: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for layer in ("L1", "L2", "L3"):
        passed = len(re.findall(rf"✅\s*{layer}\b", stdout))
        failed = len(re.findall(rf"❌\s*{layer}\b", stdout))
        result[layer] = {"passed": passed, "failed": failed, "ok": failed == 0 and passed > 0}
    return result


def evaluate(root: Path | str, inventory: dict[str, Any] | None = None, checker: Path | str | None = None) -> dict[str, Any]:
    from lib.ios_stage1_scope import has_inventory_authority, load_inventory_bytes

    project = Path(root).expanduser().resolve()
    inventory_path, raw = None, None
    if inventory is not None:
        data = inventory
    elif has_inventory_authority(project):
        inventory_path, data, raw = load_inventory_bytes(project, None)
    else:
        inventory_path = _inventory_path(project)
        raw = inventory_path.read_bytes() if inventory_path else None
        data = json.loads(raw) if raw is not None else None
    units = data.get("units", []) if isinstance(data, dict) else []
    required_units = [
        str(unit.get("unit_id"))
        for unit in units
        if isinstance(unit, dict) and unit.get("needs_immersive_safearea") is True
    ]
    result: dict[str, Any] = {
        "schema_version": 1,
        "gate": "i2h-execute.immersive-safearea",
        "project_root": str(project),
        "required_units": required_units,
        "inventory": inventory_path.relative_to(project).as_posix() if inventory_path else None,
        "status": "PASS",
        "layers": {},
        "errors": [],
        "warnings": [],
    }
    if raw is not None:
        result["inventory_sha256"] = hashlib.sha256(raw).hexdigest()
    if not required_units:
        result["status"] = "NOT_REQUIRED"
        return result
    script = _checker_path(project, str(checker) if checker else None)
    if script is None:
        result["status"] = "FAIL"
        result["errors"].append({"code": "CHECKER_MISSING", "message": "fullscreen immersive checker not installed"})
        return result
    completed = subprocess.run(
        ["bash", str(script)],
        cwd=str(project),
        text=True,
        capture_output=True,
        check=False,
    )
    stdout = (completed.stdout or "") + (completed.stderr or "")
    result["checker"] = str(script)
    result["returncode"] = completed.returncode
    result["layers"] = _layers(stdout)
    result["output"] = stdout
    if completed.returncode != 0:
        result["status"] = "FAIL"
        result["errors"].append({"code": "CHECKER_FAILED", "returncode": completed.returncode})
    elif not all(layer.get("ok") for layer in result["layers"].values()):
        result["status"] = "FAIL"
        result["errors"].append({"code": "LAYER_EVIDENCE_INCOMPLETE", "message": "L1/L2/L3 evidence is incomplete"})
    compatibility = _safearea_findings(project)
    if compatibility:
        result["status"] = "FAIL"
        result["errors"].extend(compatibility)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--output-json", required=True)
    parser.add_argument("--checker")
    args = parser.parse_args(argv)
    try:
        result = evaluate(args.project_root, checker=args.checker)
    except (OSError, ValueError) as exc:
        result = {"schema_version": 1, "gate": "i2h-execute.immersive-safearea", "status": "BLOCKED",
                  "required_units": [], "errors": [{"code": "inventory_authority_invalid", "message": str(exc)}]}
    out = Path(args.output_json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(out), "status": result["status"], "required_units": len(result["required_units"])}, ensure_ascii=False))
    return 0 if result["status"] in {"PASS", "NOT_REQUIRED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
