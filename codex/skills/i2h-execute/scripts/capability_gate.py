#!/usr/bin/env python3
"""Deterministic platform-capability gate for iOS-to-Harmony execute output."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from lib.ios_stage1_scope import has_inventory_authority, load_inventory
from lib.ios_ui_delivery_gate import (
    COMPONENT, CONTAINERS, _block, _calls, _code, _component_bodies, _imports, _method, _reachable,
)
from lib.stage1_reachability import _IMPORT_RE, _resolve
from lib.ui_safearea_foreground import _arguments, closing_delimiter


ETS_ROOT = Path("entry/src/main/ets")
SCAN_PAGE = ETS_ROOT / "pages/ScanView.ets"
LIVE_VIEW = ETS_ROOT / "pages/LiveScannerView.ets"
LIVE_SOURCE_API = re.compile(r"\bDataScannerViewController\b")
DISABLED_LIVE_SCAN = re.compile(
    r"\bconst\s+(?:LIVE|REALTIME)_(?:SCAN|SCANNER|CAMERA)_(?:SUPPORTED|ENABLED)"
    r"\s*(?::\s*boolean)?\s*=\s*false\s*(?:;|$)", re.M
)


def _json5(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    # Only strip full-line comments.  A URI such as ``cuike://last-recipe``
    # is a valid JSON string and must not be mistaken for a comment.
    text = re.sub(r"(?m)^\s*//[^\n]*$", "", text)
    text = re.sub(r",\s*([}\]])", r"\1", text)
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain an object")
    return value


def _metadata(ability: dict[str, Any], name: str) -> bool:
    return any(isinstance(item, dict) and item.get("name") == name for item in ability.get("metadata", []))


def _extension(module: dict[str, Any], extension_type: str) -> dict[str, Any] | None:
    for item in module.get("extensionAbilities", []):
        if isinstance(item, dict) and item.get("type") == extension_type:
            return item
    return None


def _entry_path(root: Path, src_entry: str) -> Path:
    value = Path(src_entry)
    if value.is_absolute():
        return value
    return root / "entry/src/main" / value


def _source_camera_mode(root: Path) -> tuple[str, list[dict], list[tuple[Path, str]]]:
    """Read the source files bound by the approved UI inventory, including their frozen hashes."""
    if not has_inventory_authority(root):
        return "legacy_still_photo", [], []
    _, inventory = load_inventory(root, None)
    source_root = inventory.get("source_project_root")
    if not isinstance(source_root, str) or not Path(source_root).is_absolute() or not Path(source_root).is_dir():
        raise ValueError("the approved iOS source root is unavailable")
    source_root = Path(source_root).resolve()
    units = inventory.get("units")
    if not isinstance(units, list) or any(not isinstance(unit, dict) for unit in units):
        raise ValueError("invalid approved camera source units")
    verified = {}
    evidence = {}
    targets = set()
    for unit in units:
        if unit.get("required") is False:
            continue
        refs = unit.get("source_refs", [])
        if not isinstance(refs, list):
            raise ValueError("invalid approved source anchors")
        for ref in refs:
            if not isinstance(ref, dict) or not isinstance(ref.get("file"), str):
                raise ValueError("invalid approved source anchor")
            relative = Path(ref["file"])
            if relative.suffix.lower() not in {".swift", ".m", ".mm"}:
                continue
            source = (source_root / relative).resolve()
            if relative.is_absolute() or not source.is_relative_to(source_root):
                raise ValueError(f"source anchor escapes the approved root: {relative}")
            if source not in verified:
                raw = source.read_bytes()
                verified[source] = (hashlib.sha256(raw).hexdigest(),
                                    bool(LIVE_SOURCE_API.search(_code(raw.decode("utf-8")))))
            digest, live = verified[source]
            expected = str(ref.get("sha256", "")).removeprefix("sha256:")
            if not re.fullmatch(r"[a-f0-9]{64}", expected):
                raise ValueError(f"source anchor lacks a frozen SHA-256: {relative}")
            if expected != digest:
                raise ValueError(f"source anchor changed since approval: {relative}")
            if live:
                output = unit.get("output")
                if not isinstance(output, dict) or not all(isinstance(output.get(key), str) and output[key]
                                                           for key in ("file", "symbol")):
                    raise ValueError(f"approved live scanner output is missing: {relative}")
                target = (root / output["file"]).resolve()
                if not target.is_relative_to(root / ETS_ROOT) or target.suffix != ".ets":
                    raise ValueError(f"approved live scanner output escapes the ArkTS source tree: {output['file']}")
                targets.add((target, output["symbol"]))
                evidence[relative.as_posix()] = {"file": relative.as_posix(), "sha256": digest,
                                                "api": "DataScannerViewController"}
    if not verified:
        raise ValueError("the approved inventory contains no native source anchors")
    return ("live_text" if targets else "still_photo", list(evidence.values()), sorted(targets))


def _vision_sources(root: Path, entry: Path) -> dict[Path, str]:
    """Limit static camera evidence to production files imported by the scanner entry."""
    queue = [entry]
    sources = {}
    while queue:
        path = queue.pop().resolve()
        if path in sources or not path.is_relative_to(root) or path.suffix != ".ets" or not path.is_file():
            continue
        if path.relative_to(root).parts[1:4] != ("src", "main", "ets"):
            continue
        source = path.read_text(encoding="utf-8")
        sources[path] = source
        for name in _IMPORT_RE.findall(_code(source, keep_strings=True)):
            resolved = _resolve(root, path, name)
            if resolved is not None:
                queue.append(resolved)
    return sources


def _mounted_components(root: Path, sources: dict[Path, str], entry: Path,
                        symbol: str, *, invoked_only=False) -> list[tuple[Path, str, str]]:
    components = {path: _component_bodies(_code(source)) for path, source in sources.items()}
    pending = [(entry, symbol)]
    visited = set()
    mounted = []
    while pending:
        path, name = pending.pop()
        if (path, name) in visited:
            continue
        visited.add((path, name))
        body = components.get(path, {}).get(name)
        if body is None:
            continue
        methods = _invoked_platform_methods(body, "build") if invoked_only else _reachable(body, "build")
        rendered = "\n".join(methods.values())
        mounted.append((path, rendered, body))
        calls = _calls(rendered)
        for imported_path, declarations in components.items():
            for child in declarations:
                bindings = {child} if imported_path == path else _imports(
                    root, sources[path], path, imported_path, child
                )
                if calls & bindings:
                    pending.append((imported_path, child))
    return mounted


def _live_camera_checks(root: Path, sources: dict[Path, str], entry: Path, symbol: str) -> dict[str, bool]:
    scanners = [
        (path, body) for path, rendered, body in _mounted_components(root, sources, entry, symbol)
        if re.search(r"\bXComponent\s*\(", rendered)
        and re.search(r"\b(?:getXComponentSurfaceId|onSurfaceCreated)\s*\(", body)
    ]
    scanner_sources = {path: source for scanner, _ in scanners
                       for path, source in _vision_sources(root, scanner).items()}
    frame_sources = [code for source in scanner_sources.values()
                     if re.search(r"\.\s*(?:readLatestImage|readNextImage)\s*\(", code := _code(source))]
    receiver_releases = []
    for code in frame_sources:
        receivers = re.findall(r"\b([A-Za-z_$][\w$]*)\s*(?::\s*[\w.]+)?\s*=\s*[\w.]*createImageReceiver\s*\(", code)
        receiver_releases.extend(re.search(rf"\b{re.escape(name)}\s*\??\.\s*release\s*\(", code) is not None
                                 for name in receivers if re.search(r"\.\s*stop\s*\(", code))
    return {
        "live_scanner_mounted": bool(scanners),
        "preview_surface": bool(scanners),
        "preview_frame_stream": any(all(re.search(rf"\.\s*{name}\s*\(", code) for name in (
            "createCameraInput", "createPreviewOutput", "createImageReceiver", "getReceivingSurfaceId", "start"
        )) for code in frame_sources),
        "frame_ocr": any(re.search(r"\.\s*(?:recognizeFrame|recognizePixelMap|recognizeText)\s*\(", code)
                         for code in frame_sources),
        "preview_cleanup": any(re.search(r"\baboutToDisappear\s*\(", body) for _, body in scanners)
                           and any(receiver_releases),
        "live_scan_enabled": not any(DISABLED_LIVE_SCAN.search(_code(source)) for source in sources.values()),
    }


def _runtime_permission_reachable(root: Path, sources: dict[Path, str], entry: Path, symbol: str) -> bool:
    permission = re.compile(r"\.\s*requestPermissionsFromUser\s*\(")
    classes = re.compile(r"\bclass\s+([\w$]+)\b[^{};]*\{")
    constructors = re.compile(r"\b([\w$]+)\s*(?::\s*[\w.]+)?\s*=\s*new\s+([\w$]+)\s*\(")
    calls = re.compile(r"(?<![\w.])(?:this\s*\.\s*)?([\w$]+)\s*\.\s*([\w$]+)\s*\(")
    declarations = {}
    for path, source in sources.items():
        code = _code(source)
        declarations[path] = {match[1]: body for match in classes.finditer(code)
                              if (body := _block(code, match.end())) is not None}
    for path, _, component in _mounted_components(root, sources, entry, symbol):
        pending = [(path, component, "build")]
        visited = set()
        while pending:
            owner, body, method = pending.pop()
            if (owner, body, method) in visited:
                continue
            visited.add((owner, body, method))
            reachable = "\n".join(_reachable(body, method).values())
            if permission.search(reachable):
                return True
            instances = dict(constructors.findall(body))
            for receiver, called in calls.findall(reachable):
                binding = instances.get(receiver, receiver)
                for other, types in declarations.items():
                    for name, target in types.items():
                        names = {name} if owner == other else _imports(
                            root, sources[owner], owner, other, name
                        )
                        if binding in names:
                            pending.append((other, target, called))
    return False


def _camera_finding(root: Path, permissions: list, planned: dict | None = None) -> dict:
    try:
        if planned is None:
            mode, evidence, targets = _source_camera_mode(root)
        else:
            mode = planned["mode"]
            evidence = planned["source_evidence"]
            targets = [(root / planned["entry"]["file"], planned["entry"]["symbol"])]
    except (OSError, UnicodeError, ValueError) as exc:
        return {"capability": "F101_CAMERA_OCR", "status": "BLOCKED", "code": "SOURCE_CAMERA_EVIDENCE_INVALID",
                "detail": str(exc), "result_scope": "STRUCTURAL_ONLY", "behavior_verified": False,
                "checks": {"source_camera_mode": "unresolved"}}
    if not targets:
        targets = [(root / (SCAN_PAGE if (root / SCAN_PAGE).is_file() else LIVE_VIEW), "ScanView")]
    all_sources = {}
    live_checks = []
    required_checks = []
    for entry, symbol in targets:
        sources = _vision_sources(root, entry)
        all_sources.update(sources)
        code = "\n".join(_code(source) for source in sources.values())
        checks = {
            "camera_permission": any(isinstance(item, dict) and item.get("name") == "ohos.permission.CAMERA"
                                     for item in permissions),
            "live_scanner_source": bool(re.search(r"\b(?:createCameraInput|cameraPicker\s*\.\s*pick)\s*\(", code)),
            "ocr_source": bool(re.search(r"\.\s*recognizeText\s*\(", code)),
            "runtime_camera_permission": _runtime_permission_reachable(root, sources, entry, symbol),
            "photo_view_picker_api": bool(re.search(r"\bPhotoViewPicker\s*\(", code)),
            "recognize_text_api": bool(re.search(r"\brecognizeText\s*\(", code)),
            "fixture_free": not bool(re.search(r"\bsampleText\s*\(\s*\)|\bsample_text\b", code)),
        }
        camera_picker = bool(re.search(r"\bcameraPicker\s*\.\s*pick\s*\(", code))
        live = _live_camera_checks(root, sources, entry, symbol)
        live_checks.append(live)
        required_checks.append({**checks, "required_camera_api": all(live.values()) if mode == "live_text" else camera_picker,
                                "camera_picker_api": camera_picker})
    checks = {key: all(row[key] for row in required_checks) for key in required_checks[0]}
    live = {key: all(row[key] for row in live_checks) for key in live_checks[0]}
    checks["sample_image_asset"] = any(
        path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
        and any(token in path.stem.lower() for token in ("sample", "bean"))
        for path in (root / "entry/src/main/resources").rglob("*")
    )
    missing = [key for key, value in checks.items() if not value and key != "camera_picker_api"]
    if mode == "live_text":
        missing.extend(key for key, value in live.items() if not value)
    return {"capability": "F101_CAMERA_OCR", "status": "BLOCKED" if missing else "PASS",
            "result_scope": "STRUCTURAL_ONLY", "behavior_verified": False, "source_evidence": evidence,
            "missing_checks": missing, "checks": {**checks, **live, "live_camera_api": all(live.values()),
                "source_camera_mode": mode, "source_files": sorted(path.relative_to(root).as_posix() for path in all_sources)}}


def _service_card_finding(root: Path, module: dict) -> dict:
    form = _extension(module, "form")
    source = _entry_path(root, str(form["srcEntry"])) if form and form.get("srcEntry") else None
    profile = root / "entry/src/main/resources/base/profile/form_config.json"
    checks = {
        "extension": bool(form), "source": bool(source and source.is_file()), "profile": profile.is_file(),
        "metadata": bool(form and _metadata(form, "ohos.extension.form")),
    }
    return {"capability": "F103_SERVICE_CARD", "status": "PASS" if all(checks.values()) else "BLOCKED", "checks": checks}


def _live_form_finding(root: Path, module: dict) -> dict:
    live = _extension(module, "liveForm")
    source = _entry_path(root, str(live["srcEntry"])) if live and live.get("srcEntry") else None
    notification = root / "entry/src/main/ets/services/SystemServices.ets"
    checks = {
        "extension": bool(live), "source": bool(source and source.is_file()),
        "notification_fallback": notification.is_file() and "NotificationKit" in notification.read_text(encoding="utf-8"),
    }
    return {"capability": "F102_LIVE_FORM", "status": "PASS" if all(checks.values()) else "PARTIAL", "checks": checks}


def _shortcut_finding(root: Path, ability: dict) -> dict:
    profile = root / "entry/src/main/resources/base/profile/shortcuts.json"
    exists = profile.is_file()
    metadata = _metadata(ability, "ohos.ability.shortcuts")
    try:
        count = len(_json5(profile).get("shortcuts", [])) if exists else 0
    except (OSError, ValueError, TypeError):
        return {"capability": "F104_SHORTCUT", "status": "BLOCKED", "checks": {"profile_invalid": True}}
    status = "PASS" if metadata and count > 0 else "PARTIAL" if exists else "BLOCKED"
    return {"capability": "F104_SHORTCUT", "status": status, "checks": {
        "metadata": metadata, "profile": exists, "count": count,
    }}


def _launcher_shortcut_finding(root: Path, row: dict, module: dict, ability: dict) -> dict:
    metadata = [entry.get("resource") for entry in ability.get("metadata", [])
                if isinstance(entry, dict) and entry.get("name") == "ohos.ability.shortcuts"]
    match = (re.fullmatch(r"\$profile:([A-Za-z0-9_]+)", metadata[0])
             if len(metadata) == 1 and isinstance(metadata[0], str) else None)
    profile_root = (root / "entry/src/main/resources/base/profile").resolve()
    checks = {"registered_profile": False, "valid_launcher_actions": False, "cold_want_route": False,
              "warm_want_route": False}
    path = (profile_root / f"{match[1]}.json").resolve() if match else None
    if path and profile_root.is_relative_to(root) and path.is_relative_to(profile_root) and path.is_file():
        try:
            app = _json5(root / "AppScope/app.json5")["app"]
            items = _json5(path)["shortcuts"]
            checks["registered_profile"] = True
            ids = set()
            for item in items:
                ident = item["shortcutId"]
                want, = item["wants"]
                parameters = want["parameters"]
                if (not isinstance(ident, str) or not ident or len(ident.encode()) > 63 or ident in ids
                        or want["bundleName"] != app["bundleName"] or want["abilityName"] != ability["name"]
                        or want.get("moduleName", module["name"]) != module["name"]
                        or not isinstance(parameters, dict) or not parameters
                        or any(not isinstance(value, str) or not value for value in parameters.values())):
                    raise ValueError("invalid Home Screen quick-action route")
                ids.add(ident)
            checks["valid_launcher_actions"] = len(ids) > 0
        except (OSError, KeyError, TypeError, ValueError):
            pass
    target = row["entry"]
    if (ability.get("name") == target["symbol"]
            and _production_entry(root, ability.get("srcEntry")) == (root / target["file"]).resolve()):
        for check, method in (("cold_want_route", "onCreate"), ("warm_want_route", "onNewWant")):
            code = "\n".join(_reachable_platform_fragments(root, target, (method,), invoked_only=True).values())
            checks[check] = bool(re.search(r"\.\s*parameters\b", code) and _ROUTE_CALL.search(code))
    missing = [name for name, passed in checks.items() if not passed]
    return {"status": "BLOCKED" if missing else "PASS", "checks": checks, "missing_checks": missing}


def _legacy_findings(root: Path, module: dict, entry: dict) -> list[dict]:
    return [
        _camera_finding(root, module.get("requestPermissions", [])),
        _service_card_finding(root, module),
        _live_form_finding(root, module),
        _shortcut_finding(root, entry),
    ]


def _capability_plan(root: Path) -> dict | None:
    plan_path = root / "spec/baseline/plans/platform-capabilities.json"
    if not plan_path.exists() and not plan_path.is_symlink():
        return None
    runtime = Path(__file__).resolve().parents[3]
    for helpers in (runtime / "bin/scripts/pipeline", runtime.parent / ".migbot/bin/scripts/pipeline"):
        if (helpers / "platform_capability_plan.py").is_file():
            sys.path.insert(0, str(helpers))
            from platform_capability_plan import load

            return load(root, require_approved=True)
    raise ValueError("installed platform capability plan loader is missing")


_METHOD_CALL = re.compile(r"\b(?:this\s*\.\s*)?([A-Za-z_$][\w$]*)\s*\.\s*([A-Za-z_$][\w$]*)\s*\(")
_RECEIVER_TYPE = re.compile(
    r"\b([A-Za-z_$][\w$]*)\s*(?::\s*([A-Z][\w$]*)"
    r"(?:\s*[=;\n]|$)|=\s*new\s+([A-Z][\w$]*)\s*\()",
)
_ROUTE_CALL = re.compile(r"\.\s*(?:pushPathByName|pushPath|pushUrl|replaceUrl|request(?:\w*Route\w*|\w*Recipe\w*)?|openURL)\s*\(")


def _without_literal_false_blocks(source: str) -> str:
    """Mask braced branches whose condition is the literal false, preserving offsets."""
    code = _code(source)
    fragments = []
    cursor = 0
    for match in re.finditer(r"\bif\s*\(\s*false\s*\)\s*\{", code):
        if match.start() < cursor:
            continue
        end = closing_delimiter(code, match.end(), "{", "}")
        if end is not None:
            fragments.extend((source[cursor:match.end()], re.sub(r"[^\r\n]", " ", source[match.end():end])))
            cursor = end
    return "".join((*fragments, source[cursor:]))


def _invoked_platform_methods(component: str, entry: str) -> dict[str, str]:
    pending = [entry]
    visited = {}
    while pending:
        name = pending.pop()
        if name in visited or (method := _method(component, name)) is None:
            continue
        body = visited[name] = _without_literal_false_blocks(method)
        pending.extend(re.findall(r"\bthis\s*\.\s*([A-Za-z_$][\w$]*)\s*(?:\?\.\s*)?\(", body))
    return visited


def _reachable_platform_methods(root: Path, entry: dict, methods: tuple[str, ...], *,
                                literals=False, invoked_only=False) -> dict:
    """Follow calls on declared types and imports from the planned target entry."""
    entry_file = (root / entry["file"]).resolve()
    sources = _vision_sources(root, entry_file)
    declarations = {source: _component_bodies(_code(text)) for source, text in sources.items()}
    pending = [(entry_file, entry["symbol"], method) for method in methods]
    visited = set()
    fragments = {}
    while pending:
        file, symbol, method = pending.pop()
        key = file, symbol, method
        if key in visited:
            continue
        visited.add(key)
        owner = declarations.get(file, {}).get(symbol)
        if not owner:
            continue
        methods_reached = (_invoked_platform_methods(owner, method) if invoked_only else _reachable(owner, method))
        if not methods_reached:
            continue
        calls = "\n".join(methods_reached.values())
        parts = _method_literals(sources[file], symbol, methods_reached) if literals else methods_reached.values()
        fragments.setdefault(file, []).extend(parts)
        receiver_types = {name: declared or constructed
                          for name, declared, constructed in _RECEIVER_TYPE.findall(owner)}
        for receiver, member in _METHOD_CALL.findall(calls):
            target = receiver_types.get(receiver, receiver)
            for component_file, components in declarations.items():
                for component in components:
                    bindings = {component} if component_file == file else _imports(
                        root, sources[file], file, component_file, component,
                    )
                    if target in bindings:
                        pending.append((component_file, component, member))
    return fragments


def _reachable_platform_fragments(root: Path, entry: dict, methods: tuple[str, ...], *,
                                  invoked_only=False) -> dict[Path, str]:
    fragments = _reachable_platform_methods(root, entry, methods, invoked_only=invoked_only)
    return {file: "\n".join(parts) for file, parts in fragments.items()}


def _reachable_platform_code(root: Path, entry: dict, methods: tuple[str, ...]) -> str:
    return "\n".join(_reachable_platform_fragments(root, entry, methods).values())


def _method_literals(source: str, symbol: str, methods: dict[str, str]) -> list[tuple[str, str]]:
    """Retain actual string literals after locating method bodies in masked code."""
    code = _code(source)
    declaration = next((item for item in COMPONENT.finditer(code) if item[1] == symbol), None)
    if declaration is None:
        return []
    offset = declaration.end()
    component = _block(code, offset) or ""
    literal = _code(source, keep_strings=True)
    fragments = []
    for name, body in methods.items():
        method = re.search(rf"(?<![\w.$]){re.escape(name)}\s*\([^)]*\)\s*(?::\s*[\w.<>,\[\] |]+)?\s*\{{", component)
        if method is not None:
            start = offset + method.end()
            fragments.append((literal[offset + method.start():start],
                              _without_literal_false_blocks(literal[start:start + len(body)])))
    return fragments


def _call_present(code: str, name: str) -> bool:
    return re.search(rf"\.\s*{re.escape(name)}\s*\(", code) is not None


def _sdk_bindings(source: str, name: str, module: str, kit="FormKit") -> set[str]:
    code = _code(source, keep_strings=True)
    bindings = set()
    for items in re.findall(rf"^\s*import\s*\{{([^}}]*)\}}\s*from\s*['\"]@kit\.{kit}['\"]", code, re.M):
        for item in items.split(","):
            imported = item.strip().split()
            if imported and imported[0] == name:
                bindings.add(imported[-1])
    if default := re.search(
            rf"^\s*import\s+(\w+)(?:\s*,\s*\{{[^}}]*\}})?\s+from\s*['\"]{re.escape(module)}['\"]", code, re.M):
        bindings.add(default[1])
    return bindings


def _sdk_calls(fragments: dict[Path, str], receiver: str, module: str, method: str) -> bool:
    for path, code in fragments.items():
        for binding in _sdk_bindings(path.read_text(encoding="utf-8"), receiver, module):
            if re.search(rf"(?<![\w.$]){re.escape(binding)}\s*\.\s*{method}\s*\(", code):
                return True
    return False


def _profile(root: Path, reference: object) -> dict:
    if not isinstance(reference, str) or not (name := re.fullmatch(r"\$profile:([\w.-]+)", reference)):
        return {}
    directory = root / "entry/src/main/resources/base/profile"
    path = (directory / (name[1] + ".json")).resolve()
    if not path.is_relative_to(directory):
        return {}
    try:
        return _json5(path)
    except (OSError, ValueError):
        return {}


def _production_entry(root: Path, source: object) -> Path | None:
    if not isinstance(source, str) or not source:
        return None
    path = _entry_path(root, source).resolve()
    return path if path.is_relative_to(root / ETS_ROOT) and path.suffix == ".ets" and path.is_file() else None


def _profile_rows(value: dict, key: str) -> list:
    rows = value.get(key)
    return rows if isinstance(rows, list) else []


def _extension_provider(root: Path, extension: dict, klass: str, row: dict, *,
                        sdk_kit="FormKit", sdk_module=None) -> dict | None:
    path = _production_entry(root, extension.get("srcEntry"))
    if path is None:
        return None
    source = path.read_text(encoding="utf-8")
    classes = _code(source)
    for native in _sdk_bindings(source, klass, sdk_module or f"@ohos.app.form.{klass}", sdk_kit):
        candidate = re.search(rf"\bexport\s+default\s+class\s+(\w+)\s+extends\s+{re.escape(native)}\b", classes)
        if candidate is None:
            named = re.search(r"\bexport\s+default\s+(\w+)\b", classes)
            if named and re.search(rf"\bclass\s+{named[1]}\s+extends\s+{re.escape(native)}\b", classes):
                candidate = named
        if candidate is None:
            continue
        entry = {"file": path.relative_to(root).as_posix(), "symbol": candidate[1]}
        requested = (root / row["entry"]["file"]).resolve()
        if requested == path and row["entry"]["symbol"] != entry["symbol"]:
            return None
        return entry
    return None


def _page_components(path: Path | None, route=None) -> list[tuple[str, str]]:
    if path is None:
        return []
    source = path.read_text(encoding="utf-8")
    literals = _code(source, keep_strings=True)
    code = _code(source)
    components = _component_bodies(code)
    entries = []
    for entry in re.finditer(r"@Entry\b\s*", code):
        cursor = entry.end()
        settings = ""
        if code[cursor:cursor + 1] == "(":
            end = closing_delimiter(code, cursor + 1, "(", ")")
            if end is None:
                continue
            settings, cursor = literals[cursor + 1:end], end + 1
        while annotation := re.match(r"\s*@\w+\s*", code[cursor:]):
            cursor += annotation.end()
            if code[cursor:cursor + 1] == "(":
                end = closing_delimiter(code, cursor + 1, "(", ")")
                cursor = end + 1 if end is not None else len(code)
        declaration = re.match(r"\s*(?:export\s+)?struct\s+(\w+)", code[cursor:])
        if declaration is None or (route is not None and not re.search(
                rf"\brouteName\s*:\s*['\"]{re.escape(route)}['\"]", settings)):
            continue
        symbol = declaration[1]
        if symbol in components and any(_calls(body) - CONTAINERS
                                        for body in _invoked_platform_methods(components[symbol], "build").values()):
            entries.append((symbol, components[symbol]))
    return entries


def _registered_pages(root: Path, module: dict, method: str, name: str) -> list[tuple[Path, str, str]]:
    paths = _profile_rows(_profile(root, module.get("pages")), "src")
    if method == "loadContent":
        candidates = [f"ets/{name}.ets"] if name in paths else []
    else:
        candidates = [f"ets/{item}.ets" for item in paths if isinstance(item, str)]
    pages = []
    for candidate in candidates:
        path = _production_entry(root, candidate)
        for symbol, component in _page_components(path, route=name if method == "loadContentByName" else None):
            pages.append((path, symbol, component))
    return pages


def _extension_pages(root: Path, module: dict, entry: dict, hooks: tuple[str, ...], *,
                     native_session=False, window_stage=False) -> list[tuple[Path, str, str]]:
    """Resolve SDK content calls to actual page declarations in this module."""
    pages = []
    fragments = _reachable_platform_methods(root, entry, hooks, literals=True, invoked_only=True)
    for path, methods in fragments.items():
        text = path.read_text(encoding="utf-8")
        source = _code(text, keep_strings=True)
        constants = dict(re.findall(r"\bconst\s+(\w+)\s*(?::\s*string)?\s*=\s*['\"]([^'\"]+)['\"]", source))
        session_types = _sdk_bindings(text, "UIExtensionContentSession",
                                     "@ohos.app.ability.UIExtensionContentSession", "AbilityKit")
        if window_stage:
            bindings = _sdk_bindings(text, "window", "@ohos.window", "ArkUI")
            session_types = {binding + ".WindowStage" for binding in bindings}
        for signature, body in methods:
            receivers = {receiver for kind in session_types
                         for receiver in re.findall(rf"\b(\w+)\s*:\s*{re.escape(kind)}\b", _code(signature))}
            code = _code(body)
            for call in re.finditer(r"(?<![\w.$])(\w+)\s*\.\s*(loadContentByName|loadContent)\s*\(\s*(?:['\"]([^'\"]+)['\"]|(\w+))\s*[,)]", body):
                if code[call.start():call.end(1)] != call[1] or ((native_session or window_stage) and call[1] not in receivers):
                    continue
                name = call[3] or constants.get(call[4])
                if name is not None:
                    pages.extend(_registered_pages(root, module, call[2], name))
    return pages


def _app_form_updates(root: Path, module: dict, ability: dict) -> bool:
    source = _production_entry(root, ability.get("srcEntry"))
    name = ability.get("name")
    if source is None or not isinstance(name, str):
        return False
    entry = {"file": source.relative_to(root).as_posix(), "symbol": name}
    lifecycle = ("onCreate", "onNewWant", "onWindowStageCreate", "onForeground")
    hooks = ("build", "aboutToAppear", "onPageShow")
    if _sdk_calls(_reachable_platform_fragments(root, entry, lifecycle, invoked_only=True), "formProvider",
                  "@ohos.app.form.formProvider", "updateForm"):
        return True
    for page, symbol, _ in _extension_pages(root, module, entry, lifecycle):
        sources = _vision_sources(root, page)
        for path, _, body in _mounted_components(root, sources, page, symbol, invoked_only=True):
            for mounted, component in _component_bodies(_code(sources[path])).items():
                if component != body:
                    continue
                component_entry = {"file": path.relative_to(root).as_posix(), "symbol": mounted}
                fragments = _reachable_platform_fragments(root, component_entry, hooks, invoked_only=True)
                if _sdk_calls(fragments, "formProvider", "@ohos.app.form.formProvider", "updateForm"):
                    return True
    return False


def _planned_service_card(root: Path, row: dict, module: dict, ability: dict) -> dict:
    lock_screen = row["mode"] == "lock_screen_card"
    required = ("native_provider_registered", "card_profile_render_page",
                "add_form_binding_reachable", "native_form_refresh_reachable")
    if lock_screen:
        required += ("approved_lock_screen_form_configuration",)
        if row["kind"] == "system_control":
            required += ("selected_card_action_reachable",)
    candidates = []
    for extension in _profile_rows(module, "extensionAbilities"):
        if not isinstance(extension, dict) or extension.get("type") != "form":
            continue
        entry = _extension_provider(root, extension, "FormExtensionAbility", row)
        metadata = [item for item in _profile_rows(extension, "metadata") if isinstance(item, dict)
                    and item.get("name") == "ohos.extension.form"]
        forms = _profile_rows(_profile(root, metadata[0].get("resource")), "forms") if len(metadata) == 1 else []
        if lock_screen:
            if entry != row["entry"]:
                continue
            forms = [form for form in forms if isinstance(form, dict) and form.get("name") == row["form_name"]]
        pages = [(_production_entry(root, form.get("src")), form.get("name")) for form in forms
                 if isinstance(form, dict) and form.get("uiSyntax", "arkts") == "arkts"]
        checks = {
            "native_provider_registered": entry is not None,
            "card_profile_render_page": bool(pages) and all(isinstance(name, str) and name and _page_components(path)
                                                          for path, name in pages),
            "add_form_binding_reachable": False,
            "native_form_refresh_reachable": False,
        }
        if lock_screen:
            checks["approved_lock_screen_form_configuration"] = len(forms) == 1 and _lock_screen_form(forms[0])
            if row["kind"] == "system_control":
                checks["selected_card_action_reachable"] = any(
                    re.search(r"(?<![\w.$])postCardAction\s*\(\s*this\s*,", body)
                    for path, _ in pages
                    for _, component in _page_components(path)
                    for body in _invoked_platform_methods(component, "build").values()
                )
        if entry is not None:
            create = _reachable_platform_fragments(root, entry, ("onAddForm",), invoked_only=True)
            checks["add_form_binding_reachable"] = _sdk_calls(create, "formBindingData",
                "@ohos.app.form.formBindingData", "createFormBindingData")
            refresh = _reachable_platform_fragments(
                root, entry, ("onUpdateForm", "onFormEvent", "onChangeFormVisibility"), invoked_only=True,
            )
            checks["native_form_refresh_reachable"] = _sdk_calls(refresh, "formProvider",
                "@ohos.app.form.formProvider", "updateForm") or _app_form_updates(root, module, ability)
        candidates.append(checks)
    return _lifecycle_result(candidates, required)


def _lock_screen_form(form: dict) -> bool:
    sizes = form.get("supportDimensions")
    return (form.get("renderingMode") in ("autoColor", "singleColor")
            and isinstance(sizes, list) and any(item in ("1*1", "1*2") for item in sizes)
            and form.get("defaultDimension") in sizes)


def _intent_ui_checks(root: Path, row: dict, module: dict) -> dict:
    definition = row["intent"]
    entries = [item for item in _profile_rows(_profile(root, "$profile:insight_intent"), "insightIntents")
               if isinstance(item, dict) and item.get("intentName") == definition["name"]]
    intent = entries[0] if len(entries) == 1 else {}
    profile_exact = (intent.get("domain") == definition["domain"] and intent.get("intentVersion") == definition["version"]
                     and _production_entry(root, intent.get("srcEntry")) == root / row["entry"]["file"])
    executor = _extension_provider(root, intent, "InsightIntentExecutor", row,
                                  sdk_kit="AbilityKit", sdk_module="@ohos.app.ability.InsightIntentExecutor")
    ext_ref = intent.get("uiExtension", {})
    ext_name = ext_ref.get("ability") if isinstance(ext_ref, dict) else None
    extensions = [item for item in _profile_rows(module, "extensionAbilities")
                  if isinstance(item, dict) and item.get("name") == ext_name]
    provider = None
    if isinstance(ext_name, str) and len(extensions) == 1 and extensions[0].get("type") == "insightIntentUI":
        provider = _extension_provider(root, extensions[0], "InsightIntentUIExtensionAbility", row,
                                      sdk_kit="IntentsKit", sdk_module="@hms.ai.insightIntent.InsightIntentUIExtensionAbility")
    lifecycle = bool(executor and _reachable_platform_fragments(
        root, executor, ("onExecuteInUIExtensionAbility",), invoked_only=True,
    ))
    page = bool(executor and _extension_pages(root, module, executor, ("onExecuteInUIExtensionAbility",),
                                             native_session=True)
                or provider and _extension_pages(root, module, provider, ("onSessionCreate",), native_session=True))
    return {"approved_intent_registration": profile_exact, "native_intent_executor": executor == row["entry"],
            "native_insight_ui_extension_registered": provider is not None,
            "windowed_executor_callback": lifecycle, "registered_extension_render_page": page}


def _planned_live_form(root: Path, row: dict, module: dict) -> dict:
    candidates = []
    for extension in _profile_rows(module, "extensionAbilities"):
        if not isinstance(extension, dict) or extension.get("type") != "liveForm":
            continue
        entry = _extension_provider(root, extension, "LiveFormExtensionAbility", row)
        pages = (_extension_pages(root, module, entry, ("onLiveFormCreate",), native_session=True)
                 if entry is not None else [])
        candidates.append({
            "native_provider_registered": entry is not None,
            "live_form_content_rendered_from_create": bool(pages),
        })
    return _lifecycle_result(candidates, ("native_provider_registered", "live_form_content_rendered_from_create"))


def _lifecycle_result(candidates: list[dict], default: tuple[str, ...]) -> dict:
    checks = max(candidates, key=lambda item: sum(item.values()), default=dict.fromkeys(default, False))
    missing = [check for check, passed in checks.items() if not passed]
    return {"status": "BLOCKED" if missing else "PASS", "checks": checks, "missing_checks": missing}


def _uri_registered(ability: dict, uri: str) -> bool:
    parsed = urlsplit(uri)
    for skill in ability.get("skills", []):
        if not isinstance(skill, dict) or "ohos.want.action.viewData" not in skill.get("actions", []):
            continue
        for item in skill.get("uris", []):
            if not isinstance(item, dict) or (item.get("scheme"), item.get("host")) != (parsed.scheme, parsed.hostname):
                continue
            path = item.get("path", "")
            prefix = item.get("pathStartWith", "")
            if not isinstance(path, str) or not isinstance(prefix, str) or "pathRegex" in item:
                continue
            if path and path.strip("/") != parsed.path.strip("/"):
                continue
            if prefix and not parsed.path.strip("/").startswith(prefix.strip("/")):
                continue
            return True
    return False


def _is_sdk_ability(root: Path, entry: dict) -> bool:
    file = root / entry["file"]
    if not file.is_file() or not file.resolve().is_relative_to(root / ETS_ROOT):
        return False
    source = file.read_text(encoding="utf-8")
    return any(re.search(
        rf"\bexport\s+default\s+class\s+{re.escape(entry['symbol'])}\s+extends\s+{re.escape(binding)}\b",
        _code(source)
    ) for binding in _sdk_bindings(source, "UIAbility", "@ohos.app.ability.UIAbility", "AbilityKit"))


def _scene_launches(root: Path, launcher: dict, bundle: str, module_name: str, ability_name: str) -> bool:
    fragments = _reachable_platform_methods(
        root, launcher, ("build", "onCreate", "onNewWant"), literals=True, invoked_only=True,
    )
    for file, methods in fragments.items():
        source = file.read_text(encoding="utf-8")
        context_types = _sdk_bindings(source, "UIAbilityContext", "@ohos.app.ability.UIAbilityContext", "AbilityKit")
        context_types.update(binding + ".UIAbilityContext" for binding in
                             _sdk_bindings(source, "common", "@ohos.app.ability.common", "AbilityKit"))
        for signature, body in methods:
            code = _code(body)
            types = "|".join(map(re.escape, sorted(context_types))) or r"(?!)"
            receivers = set(re.findall(rf"\b(\w+)\s*:\s*(?:{types})(?![.\w])", _code(signature) + code))
            receivers.update(re.findall(
                rf"\b(?:const|let)\s+(\w+)\s*=\s*[^;\n]+\s+as\s+(?:{types})(?![.\w])", code))
            if file == root / launcher["file"] and _is_sdk_ability(root, launcher):
                receivers.add("this.context")
            for match in re.finditer(r"(?<![\w.$])((?:this\.context|\w+))\.startAbility\s*\(\s*\{", code):
                if match[1] not in receivers:
                    continue
                end = closing_delimiter(code, match.end(), "{", "}")
                if end is None:
                    continue
                target = body[match.end():end]
                fields = {}
                for field in _arguments(target, masked=code[match.end():end]):
                    if not field:
                        continue
                    if not (property_value := re.fullmatch(r"(\w+)\s*:\s*([\s\S]+)", field)) or property_value[1] in fields:
                        break
                    fields[property_value[1]] = property_value[2]
                else:
                    addresses = {"bundleName": bundle, "moduleName": module_name, "abilityName": ability_name}
                    if "parameters" in fields and all(
                            re.fullmatch(rf"(['\"]){re.escape(value)}\1", fields.get(key, ""))
                            for key, value in addresses.items()):
                        return True
    return False


def _multiton_checks(root: Path, row: dict, module: dict) -> dict:
    entry = row["entry"]
    name = entry["symbol"]
    registrations = [item for item in _profile_rows(module, "abilities") if isinstance(item, dict)
                     and item.get("name") == name]
    registered = len(registrations) == 1 and _production_entry(root, registrations[0].get("srcEntry")) == root / entry["file"]
    try:
        bundle = _json5(root / "AppScope/app.json5").get("app", {}).get("bundleName")
    except (OSError, ValueError, AttributeError):
        bundle = None
    module_name = module.get("name")
    inputs = _reachable_platform_methods(root, entry, ("onCreate",), literals=True, invoked_only=True)
    receives_payload = any(
        re.search(rf"\b{re.escape(receiver)}\s*\.\s*parameters\b", _code(body))
        for path, methods in inputs.items()
        for binding in _sdk_bindings(path.read_text(encoding="utf-8"), "Want", "@ohos.app.ability.Want", "AbilityKit")
        for signature, body in methods
        for receiver in re.findall(rf"\b(\w+)\s*:\s*{re.escape(binding)}\b", _code(signature))
    )
    return {
        "unique_multiton_ability_registered": registered and registrations[0].get("launchType") == "multiton",
        "target_extends_sdk_ability": _is_sdk_ability(root, entry),
        "scene_payload_read_on_create": receives_payload,
        "registered_scene_content": bool(_extension_pages(root, module, entry, ("onWindowStageCreate",), window_stage=True)),
        "bound_launcher_routes_to_own_scene": isinstance(bundle, str) and isinstance(module_name, str)
            and _scene_launches(root, row["scene_launcher"], bundle, module_name, name),
    }


def _surface_page_checks(root: Path, row: dict, module: dict, ability: dict) -> dict[str, bool]:
    """Verify the approved target action from a foreground application page."""
    hooks = ("onWindowStageCreate",)
    ability_file = _production_entry(root, ability.get("srcEntry"))
    name = ability.get("name")
    if ability_file is None or not isinstance(name, str):
        return {"registered_uiability_page": False}
    launcher = {"file": ability_file.relative_to(root).as_posix(), "symbol": name}
    entry = row["entry"]
    path = root / entry["file"]
    page = next((component for file, symbol, component in _extension_pages(root, module, launcher, hooks, window_stage=True)
                 if file == path and symbol == entry["symbol"]), None)
    checks = {"registered_uiability_page": _is_sdk_ability(root, launcher) and page is not None}
    if page is None:
        return checks

    def callback_code(root_method, pattern):
        for body in _invoked_platform_methods(page, root_method).values():
            for match in re.finditer(pattern, body):
                end = closing_delimiter(body, match.end(), "(", ")")
                if end is None:
                    continue
                callback = body[match.end():end]
                for handler in re.findall(r"\bthis\s*\.\s*(\w+)\s*\(", callback):
                    callback += "\n" + "\n".join(_invoked_platform_methods(page, handler).values())
                yield callback

    if row["mode"] == "foreground_camera_picker":
        bindings = _sdk_bindings(path.read_text(encoding="utf-8"), "cameraPicker",
                                 "@ohos.multimedia.cameraPicker", "CameraKit")
        callbacks = list(callback_code("build", r"\.\s*onClick\s*\("))
        checks["camera_picker_from_user_action"] = any(
            re.search(rf"(?<![\w.$]){re.escape(binding)}\s*\.\s*pick\s*\(", callback)
            for binding in bindings for callback in callbacks
        )
    else:
        callbacks = list(callback_code("build", r"\.\s*bindMenu\s*\("))
        action_pattern = r"\baction\s*:\s*\([^)]*\)\s*=>\s*(?:\{\s*)?this\s*\.\s*(\w+)\s*\("
        declared = sum(len(re.findall(r"\baction\s*:", callback)) for callback in callbacks)
        handlers = [name for callback in callbacks for name in re.findall(action_pattern, callback)]
        checks["menu_command_action_reachable"] = bool(handlers) and declared == len(handlers) and all(
            (_method(page, name) or "").strip() for name in handlers
        )
    return checks


def _fallback_checks(root: Path, row: dict, module: dict, ability: dict) -> dict[str, bool]:
    mode = row["mode"]
    entry = row["entry"]
    if mode in {"foreground_camera_picker", "in_app_command_menu"}:
        return _surface_page_checks(root, row, module, ability)
    if mode == "shared_route" and (uri := row.get("uri")):
        cold = _reachable_platform_code(root, entry, ("onCreate",))
        warm = _reachable_platform_code(root, entry, ("onNewWant",))
        ability_file = _entry_path(root, str(ability.get("srcEntry", ""))).resolve()
        return {
            "entry_is_registered_ability": root / entry["file"] == ability_file and entry["symbol"] == ability.get("name"),
            "uri_skill_registered": _uri_registered(ability, uri),
            "cold_want_route": bool(re.search(r"\.\s*uri\b", cold) and _ROUTE_CALL.search(cold)),
            "warm_want_route": bool(re.search(r"\.\s*uri\b", warm) and _ROUTE_CALL.search(warm)),
        }
    code = _reachable_platform_code(root, entry, ("build", "aboutToAppear", "onCreate"))
    if mode == "multiton_scene":
        return _multiton_checks(root, row, module)
    if mode == "intent_ui_extension":
        return _intent_ui_checks(root, row, module)
    if mode == "completion_notification":
        permissions = module.get("requestPermissions", [])
        return {
            "reminder_permission": any(isinstance(permission, dict)
                and permission.get("name") == "ohos.permission.PUBLISH_AGENT_REMINDER" for permission in permissions),
            "authorization_preflight_reachable": _call_present(code, "isNotificationEnabled"),
            "native_scheduling_reachable": _call_present(code, "publishReminder"),
            "scoped_cancel_reachable": _call_present(code, "cancelReminder"),
        }
    if mode == "shared_snapshot":
        return {
            "persistent_write_reachable": (_call_present(code, "put") and _call_present(code, "flush"))
                or (_call_present(code, "writeSync") and _call_present(code, "renameSync")),
            "persistent_clear_reachable": (_call_present(code, "delete") and _call_present(code, "flush"))
                or _call_present(code, "unlinkSync"),
        }
    if mode == "shared_route":
        return {"route_action_reachable": _call_present(code, "onClick") and bool(_ROUTE_CALL.search(code))}
    raise ValueError(f"unsupported fallback mode: {mode}")


def _planned_findings(root: Path, plan: dict, module: dict, entry: dict) -> list[dict]:
    findings = []
    for row in plan["capabilities"]:
        mode = row["mode"]
        if row["kind"] == "camera_ocr":
            result = _camera_finding(root, module.get("requestPermissions", []), row)
        elif mode == "live_form":
            result = _planned_live_form(root, row, module)
        elif mode in {"service_card", "lock_screen_card"}:
            result = _planned_service_card(root, row, module, entry)
        elif mode == "system_shortcut":
            result = _shortcut_finding(root, entry)
        elif mode == "launcher_shortcut":
            result = _launcher_shortcut_finding(root, row, module, entry)
        else:
            checks = _fallback_checks(root, row, module, entry)
            missing = [name for name, passed in checks.items() if not passed]
            result = {"status": "BLOCKED" if missing else "PASS", "checks": checks, "missing_checks": missing}
        findings.append({
            **result, "capability": row["kind"], "mode": mode, "source_evidence": row["source_evidence"],
            "requirement_ids": row["requirement_ids"], "entry": row["entry"],
            "result_scope": "STRUCTURAL_ONLY", "behavior_verified": False,
            **({"surface_adaptation": row["surface_adaptation"]} if "surface_adaptation" in row else {}),
            **({"scene_launcher": row["scene_launcher"]} if mode == "multiton_scene" else {}),
            **({"form_name": row["form_name"], "minimum_api": 18,
                "entitlement_verified": False, "requires": ["manual_profile", "lock_screen_device_replay"]}
               if mode == "lock_screen_card" else {}),
            **({"intent": row["intent"], "minimum_api": 12,
                "host_eligibility_verified": False, "requires": ["published_domain_access", "celia_device_replay"]}
               if mode == "intent_ui_extension" else {}),
            **({"minimum_api": 11, "requires": ["unlocked_foreground_device_replay"]}
               if mode == "foreground_camera_picker" else {}),
        })
    return findings


def evaluate(root: Path | str) -> dict[str, Any]:
    root = Path(root).expanduser().resolve()
    try:
        plan = _capability_plan(root)
    except (OSError, ValueError, ImportError) as exc:
        return {"schema_version": 1, "status": "BLOCKED", "findings": [
            {"code": "CAPABILITY_PLAN_INVALID", "detail": str(exc)},
        ]}
    result = {"schema_version": 1, "project_root": str(root)}
    if plan is not None:
        result["capability_plan_sha256"] = plan["sha256"]
        if not plan["capabilities"]:
            return {**result, "status": "NOT_REQUIRED", "findings": []}
    module_path = root / "entry/src/main/module.json5"
    try:
        module = _json5(module_path).get("module", {})
        if not isinstance(module, dict):
            raise ValueError("module profile must contain an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        code = "MODULE_INVALID" if module_path.is_file() else "MODULE_MISSING"
        return {**result, "status": "BLOCKED", "findings": [{"code": code, "detail": str(exc)}]}
    abilities = [item for item in module.get("abilities", []) if isinstance(item, dict)]
    ability = next((item for item in abilities if item.get("name") == module.get("mainElement", "EntryAbility")), {})
    findings = (_legacy_findings(root, module, ability) if plan is None
                else _planned_findings(root, plan, module, ability))
    statuses = {item["status"] for item in findings}
    overall = "PASS" if statuses == {"PASS"} else "PARTIAL" if "PASS" in statuses else "BLOCKED"
    return {**result, "status": overall, "findings": findings}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--output-json", required=True)
    args = parser.parse_args(argv)
    result = evaluate(args.project_root)
    Path(args.output_json).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": args.output_json, "status": result["status"]}, ensure_ascii=False))
    return 0 if result["status"] in {"PASS", "NOT_REQUIRED"} or (
        result["status"] == "PARTIAL" and "capability_plan_sha256" not in result
    ) else 2


if __name__ == "__main__":
    raise SystemExit(main())
