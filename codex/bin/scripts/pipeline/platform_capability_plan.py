"""Discover source capabilities and validate their selected HarmonyOS implementations."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
import sys
from urllib.parse import urlsplit

from marker_contract import CANONICAL_STAGE_PATHS, read_marker, validate_marker


PLAN_PATH = Path("spec/baseline/plans/platform-capabilities.json")
INVENTORY_PATH = Path("spec/.i2h/resources-inventory.json")
TARGET_INPUT_PATH = Path("spec/.i2h/target-input.json")
REQUIREMENTS_PATH = Path("spec/.i2h/requirements-index.json")
MODES = {
    "camera_ocr": ("live_text", "still_photo"),
    "live_activity": ("live_form", "completion_notification"),
    "widget": ("service_card", "shared_snapshot"),
    "shortcut": ("system_shortcut", "shared_route"),
    "home_screen_quick_actions": ("launcher_shortcut", "shared_route"),
    "system_control": ("service_card", "shared_route", "lock_screen_card"),
    "locked_camera": ("foreground_camera_picker",),
    "ipad_menu_bar": ("in_app_command_menu",),
    "intent_snippet": ("shared_route", "intent_ui_extension"),
    "independent_scene": ("multiton_scene", "shared_route"),
}
_NATIVE_SUFFIXES = {".swift", ".m", ".mm", ".h"}
_SHA256 = re.compile(r"[a-f0-9]{64}")
_SYMBOL = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_URI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[A-Za-z0-9][A-Za-z0-9.-]*(?:/[A-Za-z0-9._~/-]*)?")
_NONCODE = re.compile(r'''//[^\n]*|/\*|(?P<raw>\#*)(?P<quote>"""|"|')''')
_COMMENT = re.compile(r"/\*|\*/")
_INTERPOLATION = re.compile(_NONCODE.pattern + r"|[()]")
_CAMERA = re.compile(r"\b(?:AVCapturePhotoOutput|VNDocumentCameraViewController)\b|"
                     r"\bUIImagePickerController\b[\s\S]*?\.\s*camera\b")
_TEXT_OCR = re.compile(r"\b(?:VNRecognizeTextRequest|RecognizeTextRequest)\b")
_LIVE_CAMERA = re.compile(r"\bDataScannerViewController\b")
_LIVE_RESULT = re.compile(r"\bcase\s+\.text\b")
_DATA_TYPES = re.compile(r"\brecognizedDataTypes\s*:\s*\[")
_BRACKET = re.compile(r"[\[\]]")
_DETECTORS = {
    "live_activity": re.compile(r"\b(?:ActivityAttributes|ActivityConfiguration)\b|\bActivity\s*(?:<|\.\s*request\b)"),
    "widget": re.compile(r"\b(?:TimelineProvider|IntentTimelineProvider|AppIntentTimelineProvider|"
                         r"StaticConfiguration|IntentConfiguration|AppIntentConfiguration|WidgetCenter)\b"),
    "shortcut": re.compile(r"\bAppShortcutsProvider\b|\bAppShortcut\s*\("),
}


def _relative_file(root: Path, value: object) -> Path:
    if (not isinstance(value, str) or "\\" in value
            or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise ValueError(f"expected a project-relative file: {value!r}")
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"file escapes its project root: {value}")
    return path


def _object(root: Path, relative: Path) -> tuple[dict, str]:
    path = _relative_file(root, relative.as_posix())
    try:
        raw = path.read_bytes()
        payload = json.loads(raw)
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"invalid or missing {relative}: {exc}") from exc
    if not isinstance(payload, dict) or type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
        raise ValueError(f"expected a schema-1 JSON object: {relative}")
    return payload, hashlib.sha256(raw).hexdigest()


def _digest(value: object) -> str:
    if isinstance(value, str) and _SHA256.fullmatch(value := value.removeprefix("sha256:")):
        return value
    raise ValueError("expected a SHA-256 digest")


def _marker(root: Path, stage: str, target_hash: str, *, verify_artifacts: bool) -> dict:
    path = _relative_file(root, CANONICAL_STAGE_PATHS[stage][0])
    payload = read_marker(path)
    source_ready = (payload.get("mode") == "source-authoritative"
                    or payload.get("status") == "SOURCE_READY_RUNTIME_PENDING")
    report = validate_marker(path, stage, target_hash, allow_legacy=False,
                             root=root if verify_artifacts or source_ready else None)
    if not report["valid"]:
        raise ValueError(f"{stage} marker invalid: {', '.join(report['errors'])}")
    return read_marker(path)


def _binding(marker: dict, relative: Path, digest: str) -> None:
    matches = [artifact for artifact in marker["artifacts"] if isinstance(artifact, dict)
               and artifact.get("path") == relative.as_posix()]
    if len(matches) != 1 or _digest(matches[0].get("sha256")) != digest:
        raise ValueError(f"{relative} is not bound to its current bytes by the {marker['stage']} marker")


def _interpolation_end(text: str, offset: int) -> int:
    depth = 1
    while token := _INTERPOLATION.search(text, offset):
        if token[0] == "(":
            depth += 1
        elif token[0] == ")":
            depth -= 1
            if not depth:
                return token.end()
        else:
            offset = _noncode_end(text, token)
            continue
        offset = token.end()
    return len(text)


def _noncode_end(text: str, match: re.Match) -> int:
    offset = match.end()
    if match[0].startswith("//"):
        return offset
    if match[0] == "/*":
        depth = 1
        while boundary := _COMMENT.search(text, offset):
            offset = boundary.end()
            depth += 1 if boundary[0] == "/*" else -1
            if not depth:
                return offset
        return len(text)
    raw, quote = match["raw"], match["quote"]
    delimiter = quote + raw
    escape = "\\" + raw
    closing = re.compile(re.escape(escape) + r"[\s\S]|" + re.escape(delimiter))
    while token := closing.search(text, offset):
        offset = token.end()
        if token[0] == delimiter:
            return offset
        if token[0] == escape + "(" and quote != "'":
            offset = _interpolation_end(text, offset)
    return len(text)


def _native_code(text: str) -> str:
    """Skip comments and strings so sample code and documentation do not select a capability."""
    chunks = []
    offset = 0
    while match := _NONCODE.search(text, offset):
        chunks.append(text[offset:match.start()])
        offset = _noncode_end(text, match)
        chunks.append(" ")
    chunks.append(text[offset:])
    return "".join(chunks)


def _scanner_data_types(code: str):
    for configuration in _DATA_TYPES.finditer(code):
        depth = 1
        for bracket in _BRACKET.finditer(code, configuration.end()):
            depth += 1 if bracket[0] == "[" else -1
            if not depth:
                yield code[configuration.end():bracket.start()]
                break


def _system_surfaces(source: dict, version: int = 1) -> dict[str, list[str]]:
    """Find framework-backed source actions, without selecting any target adaptation."""
    results = {kind: [] for kind in ("system_control", "intent_snippet", "independent_scene")}
    if version == 2:
        results.update(locked_camera=[], ipad_menu_bar=[])
    sources = [code for file, (_, code) in source.items() if file.endswith(".swift")]
    declarations = "\n".join(sources)

    def conforms(code, framework, apis):
        has_import = re.search(rf"^\s*import\s+{framework}\b", code, re.M)
        for api in apis:
            shadowed = re.search(rf"\b(?:class|struct|protocol|enum|typealias)\s+{api}\b", declarations)
            name = rf"(?:{framework}\.)?{api}" if has_import and not shadowed else rf"{framework}\.{api}"
            if re.search(rf"\b(?:struct|class|enum|extension)\s+[\w.]+\s*:\s*"
                         rf"(?:[\w.]+\s*,\s*)*{name}\s*(?=[,{{]|where\b)", code):
                return True
        return False

    for file, (_, code) in sorted(source.items()):
        if file.endswith(".swift"):
            if conforms(code, "WidgetKit", ("ControlWidget",)):
                results["system_control"].append(file)
            if conforms(code, "AppIntents", ("SnippetIntent", "ShowsSnippetView", "ShowsSnippetIntent")):
                results["intent_snippet"].append(file)
            swiftui = re.search(r"^\s*import\s+SwiftUI\b", code, re.M)
            if version == 2:
                if (re.search(r"^\s*import\s+LockedCameraCapture\b", code, re.M)
                        and conforms(code, "LockedCameraCapture", ("LockedCameraCaptureExtension",))):
                    results["locked_camera"].append(file)
                swift_commands = swiftui and re.search(r"\.commands\s*\{", code) and re.search(
                    r"\b(?:CommandMenu|CommandGroup)\s*(?:\(|\{)", code,
                )
                ui_commands = re.search(r"\b(?:UIKit\.)?UIMenuSystem\s*\.\s*main\b|\bUIMainMenuSystem\b", code)
                if (conforms(code, "SwiftUI", ("Commands",)) or swift_commands
                        or (ui_commands and re.search(r"^\s*import\s+UIKit\b", code, re.M)
                            and re.search(r"\bbuildMenu\s*\(|\bsetBuildConfiguration\s*\(", code))):
                    results["ipad_menu_bar"].append(file)
            window_action = swiftui and any(
                re.search(rf"(?<![.\w])(?:self\.)?{re.escape(name)}\s*"
                          r"(?:\.callAsFunction\s*)?\(\s*(?:id|value)\s*:", code)
                for name in re.findall(r"@Environment\s*\(\s*\\\.openWindow\s*\)\s*"
                                       r"(?:(?:private|fileprivate|public|internal)\s+)?var\s+(\w+)", code)
            )
            ui_scene = re.search(
                r"\bUIKit\.UIApplication\.shared\.requestSceneSessionActivation\s*\(\s*nil\s*,", code
            ) or (re.search(r"^\s*import\s+UIKit\b", code, re.M)
                  and re.search(r"(?<![.\w])UIApplication\.shared\.requestSceneSessionActivation\s*\(\s*nil\s*,", code))
            if window_action or ui_scene:
                results["independent_scene"].append(file)
        elif (Path(file).suffix.lower() in {".m", ".mm"}
              and re.search(r"@import\s+UIKit\s*;|#\s*import\s*<UIKit/UIKit\.h>", code)
              and re.search(r"\[\s*(?:\[\s*UIApplication\s+sharedApplication\s*\]|"
                            r"UIApplication\.sharedApplication)\s+requestSceneSessionActivation\s*:\s*nil\b", code)):
            results["independent_scene"].append(file)
        if (version == 2 and Path(file).suffix.lower() in {".m", ".mm"}
                and re.search(r"@import\s+UIKit\s*;|#\s*import\s*<UIKit/UIKit\.h>", code)
                and re.search(r"\bbuildMenuWithBuilder\s*:\s*\([^)]*UIMenuBuilder\b", code)
                and re.search(r"\[\s*UIMenuSystem\s+mainSystem\b|\bUIMenuSystem\.mainSystem\b", code)):
            results["ipad_menu_bar"].append(file)
    return results


def _discovery(root: Path) -> tuple[dict, str]:
    inventory, inventory_digest = _object(root, INVENTORY_PATH)
    target_hash = _digest(inventory.get("target_input_sha256"))
    target_input = root / TARGET_INPUT_PATH
    if (target_input.exists() or target_input.is_symlink()) and (
        _digest(_object(root, TARGET_INPUT_PATH)[0].get("target_input_sha256")) != target_hash
    ):
        raise ValueError("source inventory belongs to a different target input")
    # Validate the Spec marker and the exact required resource record. Plan can
    # legitimately update other Spec artifacts, such as the feature index.
    spec = _marker(root, "i2h-spec", target_hash, verify_artifacts=False)
    _binding(spec, INVENTORY_PATH, inventory_digest)
    source_location = inventory.get("project_root")
    if not isinstance(source_location, str) or not Path(source_location).is_absolute():
        raise ValueError("the frozen native source root must be absolute")
    source_root = Path(source_location).resolve()
    resources = inventory.get("resources")
    records = resources.get("source_files") if isinstance(resources, dict) else None
    if not source_root.is_dir() or not isinstance(records, list):
        raise ValueError("the frozen native source inventory is unavailable")

    selection = resources.get("source_build_membership", {})
    projections = None
    if selection.get("schema_version") == 2:
        scripts = (root / ".agents/skills/i2h-spec/scripts", root / ".claude/skills/i2h-spec/scripts",
                   Path(__file__).resolve().parents[3] / "skills/i2h-spec/scripts")
        for directory in scripts:
            if (directory / "swift_build_views.py").is_file():
                if str(directory) not in sys.path:
                    sys.path.insert(0, str(directory))
                break
        from swift_build_views import selected_source

        projections = selection["swift_branch_projection"]
        if set(projections) != set(selection["swift_source_files"]):
            raise ValueError("native capability discovery compiler scope differs from its inputs")
    source = {}
    seen = set()
    for record in records:
        if not isinstance(record, dict) or not isinstance(relative := record.get("path"), str):
            raise ValueError("invalid frozen source record")
        if Path(relative).suffix.lower() not in _NATIVE_SUFFIXES:
            continue
        path = _relative_file(source_root, relative)
        if relative in seen or record.get("exists") is not True:
            raise ValueError(f"duplicate or missing frozen source: {relative}")
        seen.add(relative)
        try:
            raw = path.read_bytes()
            native = raw.decode("utf-8")
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"cannot read frozen source {relative}: {exc}") from exc
        digest = _digest(record.get("sha256"))
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f"frozen source changed: {relative}")
        if projections is not None and path.suffix == ".swift":
            if relative not in projections:
                continue
            native = selected_source(raw, projections[relative])
        source[relative] = (digest, _native_code(native))
    if projections is not None and not projections.keys() <= source.keys():
        raise ValueError("native capability discovery is missing selected Swift source records")
    if not source:
        raise ValueError("the frozen inventory contains no native source files")

    detected = {}

    def add(kind: str, matches: list[str], modes: tuple[str, ...]) -> None:
        if matches:
            detected[kind] = {
                "modes": list(modes),
                "source_evidence": [{"file": file, "sha256": source[file][0]} for file in matches],
            }

    def matches(pattern: re.Pattern) -> list[str]:
        return [file for file, (_, code) in sorted(source.items()) if pattern.search(code)]

    live = matches(_LIVE_CAMERA)
    configured = [data for file in live for data in _scanner_data_types(source[file][1])]
    reads_text = any(re.search(r"\.\s*text\s*\(", value) for value in configured) or any(
        _LIVE_RESULT.search(source[file][1]) for file in live
    )
    barcode_only = configured and all(re.search(r"\.\s*barcode\s*\(", value) for value in configured)
    if live and reads_text:
        add("camera_ocr", live, ("live_text",))
    elif live and not barcode_only:
        raise ValueError("DataScanner recognized data types unresolved in the frozen source")
    elif matches(_TEXT_OCR):
        add("camera_ocr", matches(_CAMERA), ("still_photo",))
    for kind, detector in _DETECTORS.items():
        add(kind, matches(detector), MODES[kind])
    if "system_surface_discovery" in resources:
        version = resources["system_surface_discovery"]
        if type(version) is not int or version not in {1, 2}:
            raise ValueError("unknown frozen system surface discovery version")
        for kind, files in _system_surfaces(source, version).items():
            add(kind, files, MODES[kind])
    if quick_actions := resources.get("home_screen_quick_actions"):
        if not isinstance(quick_actions, list) or any(not isinstance(row, dict) for row in quick_actions):
            raise ValueError("invalid frozen Home Screen quick actions")
        evidence = {}
        for row in quick_actions:
            file = row.get("file")
            path = _relative_file(source_root, file)
            digest = _digest(row.get("sha256"))
            if row.get("kind") not in {"static", "dynamic"} or file in evidence:
                raise ValueError("duplicate or unknown Home Screen quick-action source")
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"frozen Home Screen quick-action source changed: {file}")
            evidence[file] = digest
        detected["home_screen_quick_actions"] = {
            "modes": list(MODES["home_screen_quick_actions"]),
            "source_evidence": [{"file": file, "sha256": digest} for file, digest in sorted(evidence.items())],
        }
    widget = detected.get("widget")
    if widget and resources.get("system_surface_discovery") in {1, 2}:
        for row in widget["source_evidence"]:
            file = row["file"]
            code = source[file][1]
            if Path(file).suffix == ".swift" and re.search(r"^\s*import\s+WidgetKit\b", code, re.M) and re.search(
                    r"\.supportedFamilies\s*\(\s*\[[^\]]*\.(?:accessoryCircular|accessoryRectangular|accessoryInline)\b", code):
                widget.setdefault("lock_screen_files", []).append(file)
        if widget.get("lock_screen_files"):
            widget["modes"].append("lock_screen_card")
    return {"source_inventory_sha256": inventory_digest, "detected": detected}, target_hash


def discover(root: Path | str) -> dict:
    """Return capabilities detected in the current, frozen native files."""
    return _discovery(Path(root).expanduser().resolve())[0]


def _active_requirements(root: Path, plan_marker: dict) -> set[str]:
    index, digest = _object(root, REQUIREMENTS_PATH)
    _binding(plan_marker, REQUIREMENTS_PATH, digest)
    rows = index.get("requirements")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("requirement_id"), str) for row in rows
    ):
        raise ValueError("invalid requirement records")
    identifiers = {row["requirement_id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("duplicate IDs in the approved requirement index")
    return {row["requirement_id"] for row in rows if row.get("status") == "active"}


def _target_entry(root, entry, kind):
    if (not isinstance(entry, dict) or entry.keys() != {"file", "symbol"}
            or not isinstance(entry.get("symbol"), str) or not _SYMBOL.fullmatch(entry["symbol"])):
        raise ValueError(f"invalid target entry for {kind}")
    target = _relative_file(root, entry["file"]).relative_to(root)
    if target.parts[1:4] != ("src", "main", "ets") or target.suffix != ".ets" or len(target.parts) < 5:
        raise ValueError(f"expected a production ArkTS target entry for {kind}")
    return {"file": target.as_posix(), "symbol": entry["symbol"]}


def _row(root: Path, row: object, detected: dict, active: set[str]) -> dict:
    required = {"kind", "mode", "source_evidence", "requirement_ids", "entry"}
    if not isinstance(row, dict) or not required <= row.keys() or row.keys() - required - {"uri", "scene_launcher", "surface_adaptation", "form_name", "lock_screen_content", "intent"}:
        raise ValueError("invalid platform-capability row")
    kind, mode = row["kind"], row["mode"]
    if not isinstance(kind, str) or kind not in detected:
        raise ValueError(f"capability is not present in the frozen source: {kind!r}")
    if mode not in detected[kind]["modes"]:
        raise ValueError(f"mode is incompatible with frozen source for {kind}: {mode!r}")
    uri = row.get("uri")
    if "uri" in row and (mode != "shared_route" or not isinstance(uri, str) or not _URI.fullmatch(uri)
                         or any(part in {".", ".."} for part in uri.split("://", 1)[1].split("/"))
                         or "//" in uri.split("://", 1)[1]):
        raise ValueError(f"expected a literal shared-route URI for {kind}")
    entry = _target_entry(root, row["entry"], kind)
    launcher = {}
    if mode == "multiton_scene":
        launcher = {"scene_launcher": _target_entry(root, row.get("scene_launcher"), kind)}
        if launcher["scene_launcher"] == entry or not all(
                target["file"].startswith("entry/src/main/ets/") for target in (entry, launcher["scene_launcher"])):
            raise ValueError("independent scene needs distinct production entries in the entry module")
    elif "scene_launcher" in row:
        raise ValueError("scene_launcher is only valid for multiton_scene")
    alternatives = {
        ("system_control", "service_card"): "service_card_replacement",
        ("system_control", "lock_screen_card"): "lock_screen_card_replacement",
        ("widget", "lock_screen_card"): "lock_screen_card_replacement",
        ("intent_snippet", "intent_ui_extension"): "celia_window_replacement",
        ("system_control", "shared_route"): "in_app_replacement",
        ("locked_camera", "foreground_camera_picker"): "after_unlock_camera_replacement",
        ("ipad_menu_bar", "in_app_command_menu"): "in_app_menu_replacement",
        ("intent_snippet", "shared_route"): "in_app_replacement",
        ("independent_scene", "shared_route"): "single_window_replacement",
    }
    if (adaptation := alternatives.get((kind, mode))) is not None:
        if row.get("surface_adaptation") != adaptation:
            raise ValueError(f"expected explicit surface_adaptation {adaptation!r} for {kind}")
    elif "surface_adaptation" in row:
        raise ValueError(f"surface_adaptation is not valid for {kind} in mode {mode}")
    if mode == "lock_screen_card":
        if (not isinstance(form := row.get("form_name"), str) or not _SYMBOL.fullmatch(form)
                or row.get("lock_screen_content") != "approved_public_only"):
            raise ValueError("lock-screen Plan must name a form and approve public-only content")
    elif "form_name" in row or "lock_screen_content" in row:
        raise ValueError("lock-screen fields are limited to lock_screen_card")

    if mode == "intent_ui_extension":
        intent = row.get("intent")
        if (not isinstance(intent, dict) or intent.keys() != {"name", "domain", "version", "official_reference"}
                or not all(isinstance(intent[key], str) for key in intent)
                or not re.fullmatch(r"[A-Z][A-Za-z0-9]*", intent["name"])
                or not _SYMBOL.fullmatch(intent["domain"])
                or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", intent["version"])):
            raise ValueError("windowed intent needs an explicitly approved domain, name and version")
        reference = urlsplit(intent["official_reference"])
        if reference.scheme != "https" or reference.netloc != "developer.huawei.com" or not reference.path.startswith("/consumer/"):
            raise ValueError("windowed intent needs an official Huawei capability reference")
    elif "intent" in row:
        raise ValueError("intent field is limited to intent_ui_extension")
    requirements = row["requirement_ids"]
    if (not isinstance(requirements, list) or not requirements
            or any(not isinstance(item, str) or item not in active for item in requirements)
            or len(set(requirements)) != len(requirements)):
        raise ValueError(f"expected unique active requirement IDs for {kind}")
    references = row["source_evidence"]
    if not isinstance(references, list) or not references:
        raise ValueError(f"missing source evidence for {kind}")
    allowed = {item["file"]: item["sha256"] for item in detected[kind]["source_evidence"]}
    normalized = {}
    for reference in references:
        if (not isinstance(reference, dict) or reference.keys() != {"file", "sha256"}
                or not isinstance(file := reference["file"], str) or file in normalized
                or _digest(reference["sha256"]) != allowed.get(file)):
            raise ValueError(f"unknown, duplicate or stale source evidence for {kind}")
        normalized[file] = allowed[file]
    if kind == "widget" and mode == "lock_screen_card" and not normalized.keys() & set(detected[kind]["lock_screen_files"]):
        raise ValueError("widget lock-screen Plan must bind a source accessory-family declaration")
    return {
        **row, "entry": entry, **launcher,
        "source_evidence": [{"file": file, "sha256": digest} for file, digest in sorted(normalized.items())],
        "requirement_ids": sorted(requirements),
    }


def load(root: Path | str, *, require_approved: bool = True,
         active_requirement_ids: set[str] | None = None) -> dict:
    """Validate the draft or consume the Plan-marker-bound capability choices."""
    root = Path(root).expanduser().resolve()
    plan, plan_digest = _object(root, PLAN_PATH)
    source, target_hash = _discovery(root)
    if _digest(plan.get("source_inventory_sha256")) != source["source_inventory_sha256"]:
        raise ValueError("capability plan belongs to a different frozen source inventory")
    if plan.keys() != {"schema_version", "source_inventory_sha256", "capabilities"} or not isinstance(plan["capabilities"], list):
        raise ValueError("invalid platform-capability plan fields")
    if require_approved:
        marker = _marker(root, "i2h-plan", target_hash, verify_artifacts=True)
        _binding(marker, PLAN_PATH, plan_digest)
        active = _active_requirements(root, marker)
    else:
        active = active_requirement_ids if active_requirement_ids is not None else set()
    by_kind = {}
    for item in plan["capabilities"]:
        row = _row(root, item, source["detected"], active)
        kind = row["kind"]
        if kind in by_kind:
            raise ValueError(f"duplicate capability plan row: {kind}")
        by_kind[kind] = row
    missing = sorted(source["detected"].keys() - by_kind.keys())
    if missing:
        raise ValueError(f"capabilities missing from plan: {', '.join(missing)}")
    return {"sha256": plan_digest, "source_inventory_sha256": source["source_inventory_sha256"],
            "capabilities": [by_kind[kind] for kind in sorted(by_kind)]}
