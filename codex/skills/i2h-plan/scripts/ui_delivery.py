#!/usr/bin/env python3
"""Create and validate the schema-2 iOS Stage-1 UI delivery inventory.

This is intentionally a small, source-driven implementation.  It supplies
the contract consumed by i2h-execute and leaves semantic choices (states,
ownership and formal routes) visible for Codex review instead of
silently fabricating runtime evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path, PurePosixPath
from typing import Any

_SPEC_SCRIPTS = Path(__file__).resolve().parents[2] / "i2h-spec/scripts"
_EXECUTE_SCRIPTS = Path(__file__).resolve().parents[2] / "i2h-execute/scripts"

TOOL_VERSION = "i2h-ui-delivery/1.1"

_HOSTED_ROLES = ("hosted_destination", "embedded")
_PRESENTATION_ROLES = ("routed_page", *_HOSTED_ROLES)
_PLACEHOLDER_VALUES = {"", "unresolved", "todo", "placeholder", "tbd", "fixme", "unknown",
                       "none", "null", "undefined", '""'}
_ARKTS_SYMBOL = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*")
HOST_SLOT_INCOMPLETE_CODES = frozenset({
    "INTEGRATION_REQUIRED", "INTEGRATION_INVALID", "INTEGRATION_SLOT_INVALID", "HOST_FIELD_REQUIRED",
    "HOST_OUTPUT_SYMBOL_REQUIRED", "HOST_FILE_PLACEHOLDER", "HOST_BUILDER_PLACEHOLDER",
    "CHILD_SYMBOL_PLACEHOLDER", "CHILD_SYMBOL_MISMATCH",
})


@lru_cache(maxsize=1)
def _style_recipes():
    path = _EXECUTE_SCRIPTS / "lib/ios_style_recipes.py"
    spec = spec_from_file_location("_i2h_plan_style_recipes", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Native style recipes are unavailable: {path}")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_IMMERSIVE_SOURCE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("ignoresSafeArea", r"\.ignoresSafeArea\s*\("),
    ("safeAreaInset", r"\.safeAreaInset\s*\("),
    ("statusBar", r"\.statusBar\s*\("),
    ("fullScreenCover", r"\.fullScreenCover\s*\("),
)
_TAB_VIEW = re.compile(r"(?<![\w.])TabView\s*(?:\([^(){}]*\)\s*)?\{")
_SWIFT_TYPE = r"[A-Z]\w*(?:\.[A-Z]\w*)*"
_LABELED_TAB = re.compile(
    r"(?<![\w.])(?:Navigation(?:Stack|View)\s*\{\s*)?"
    rf"(?P<child>{_SWIFT_TYPE})\s*\([^(){{}}]*\)\s*(?:\}}\s*)?\.tabItem\s*\{{"
)
_MODERN_TAB = re.compile(
    r"(?<![\w.])Tab\s*\([^(){}]*\)\s*\{\s*"
    r"(?:(?P<wrapper>Navigation(?:Stack|View))\s*\{\s*)?"
    rf"(?P<child>{_SWIFT_TYPE})\s*\([^(){{}}]*\)\s*\}}(?(wrapper)\s*\}})"
)
_MODAL_MOUNTS = {"sheet": "bindSheet", "fullScreenCover": "bindContentCover"}
_MODAL_MODIFIER = re.compile(r"\.(sheet|fullScreenCover)\s*\(")
_DELIMITER = re.compile(r"[{}()\[\]]")
_VIEW_GROUPS = {
    "AnyView", "Form", "Group", "HStack", "LazyHStack", "LazyVStack", "List", "NavigationStack",
    "NavigationView", "ScrollView", "VStack", "ZStack",
}
_BUILDER_TERM = re.compile(
    r"(?P<control>\b(?:if|else)\b[^;{}\n]*)(?=\{)"
    rf"|(?<![\w.])(?:SwiftUI\.)?(?P<view>{_SWIFT_TYPE})\s*(?=[({{])"
    r"|[({\[]"
)
_CLOSURE_INPUT = re.compile(r"\s*(?:[A-Za-z_]\w*|\([^()]*\))\s+in\s+")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def read(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"expected JSON object: {path}")
    return data


def write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def evidence_path(root: Path) -> Path:
    return root / "spec/.i2h/resources-inventory.json"


def source_ref(root: Path, rel: str) -> dict[str, Any]:
    path = (root / rel).resolve()
    ref: dict[str, Any] = {"file": rel, "line": 1}
    if path.is_file():
        ref["sha256"] = digest(path.read_bytes())
    return ref


def _objc_source_refs(source_root: Path, view: dict) -> list[dict]:
    file = view["file_path"]
    primary = (source_root / file).resolve()
    if (Path(file).is_absolute() or not primary.is_relative_to(source_root)
            or digest(primary.read_text(encoding="utf-8").encode()) != view["source_sha256"]):
        raise ValueError(f"UIKit source changed since Spec: {file}")
    refs = [{**source_ref(source_root, file), "line": view["declaration_line"]}]
    native = view["ui_obligations"]["uikit_source"]
    for anchor in native["supporting_sources"]:
        file = anchor["path"]
        path = (source_root / file).resolve()
        if Path(file).is_absolute() or not path.is_relative_to(source_root) or digest(path.read_bytes()) != anchor["sha256"]:
            raise ValueError(f"UIKit supporting source changed since Spec: {file}")
        ref = {"file": file, "line": anchor["lines"][0], "sha256": anchor["sha256"]}
        if ref not in refs:
            refs.append(ref)
    return refs


def _is_icon_asset_manifest(path: Path) -> bool:
    return path.name == "Contents.json" and path.parent.suffix == ".imageset"


def _asset_icon_anchors(obligations: Any) -> list[tuple[str, int]]:
    """Return one source anchor per definition while retaining per-use rows."""
    if not isinstance(obligations, dict):
        return []
    anchors: dict[tuple[str, int], None] = {}
    icon_ids: set[str] = set()
    for key in ("asset_icon_fidelity", "asset_icon_unresolved"):
        rows = obligations.get(key, [])
        if not isinstance(rows, list):
            raise ValueError(f"{key} must contain per-use rows")
        for row in rows:
            icon_id = row.get("icon_id") if isinstance(row, dict) else None
            if (not isinstance(icon_id, str) or not re.fullmatch(r"i2h-icon-[a-f0-9]{12}", icon_id)
                    or icon_id in icon_ids or type(row.get("line")) is not int or row["line"] < 1):
                raise ValueError(f"{key} has an invalid or duplicate icon use")
            icon_ids.add(icon_id)
            fields = ("component_definition",)
            if key == "asset_icon_fidelity":
                source_asset, target_media = row.get("source_asset"), row.get("target_media")
                if (not isinstance(source_asset, str) or not source_asset.strip()
                        or not isinstance(target_media, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", target_media)):
                    raise ValueError(f"{icon_id} has invalid asset names")
                fields += ("asset_definition",)
            elif not all(isinstance(row.get(field), str) and row[field].strip()
                         for field in ("expression", "reason")):
                raise ValueError(f"{icon_id} must retain the unresolved expression and reason")
            for field in fields:
                anchor = row.get(field, {})
                file = anchor.get("file") if isinstance(anchor, dict) else None
                line = anchor.get("line") if isinstance(anchor, dict) else None
                if not isinstance(file, str) or not file or type(line) is not int or line < 1:
                    raise ValueError(f"{icon_id} has an invalid {field}")
                if field == "asset_definition" and (line != 1 or not _is_icon_asset_manifest(Path(file))):
                    raise ValueError(f"{icon_id} must anchor the source imageset manifest at line 1")
                if field == "component_definition" and Path(file).suffix.lower() != ".swift":
                    raise ValueError(f"{icon_id} must anchor the Swift icon component")
                anchors[file, line] = None
    return list(anchors)


def _is_shared_component(view: dict[str, Any]) -> bool:
    """Keep reusable SwiftUI declarations out of the route graph.

    Older ``resources-inventory.json`` files predate the ``surface`` field.
    The fallback deliberately uses the same conservative naming/path rules as
    the source index so cached evidence remains usable.
    """
    if view.get("surface") == "shared_component":
        return True
    name = str(view.get("view_name", ""))
    bases = " ".join(str(item) for item in view.get("bases", []))
    if any(token in bases for token in ("UIViewRepresentable", "UIViewControllerRepresentable", "UIViewController")):
        return True
    path = Path(str(view.get("file_path", "")))
    if name.endswith(("Row", "Cell", "Card", "Button", "Pill", "Badge", "Header", "Footer")):
        return True
    if any(part.lower() in {"components", "design", "widgets"} for part in path.parts):
        return True
    return name in {"Coordinator", "ScannerHost"}


def _view_types(views):
    """Keep legacy unique component IDs and qualify collided short names."""
    counts = Counter(view["view_name"] for view in views)
    types = {}
    keys = {}
    for view in views:
        leaf = view["view_name"]
        qualified = view.get("qualified_name") or leaf
        key = qualified if counts[leaf] > 1 else leaf
        if key in keys or qualified in types:
            previous = keys[key] if key in keys else types[qualified][1]
            raise ValueError(f"ambiguous native view identity: {_type_location(previous)}, {_type_location(view)}")
        if counts[leaf] > 1 and (qualified.rsplit(".", 1)[-1] != leaf
                                 or type(view.get("declaration_line")) is not int):
            raise ValueError(f"missing qualified Swift declaration anchor: {leaf} in {view['file_path']}")
        types[qualified] = (key, view)
        keys[key] = view
    return types


def _type_location(view):
    qualified = view.get("qualified_name") or view["view_name"]
    return f"{qualified} ({view['file_path']}:{view.get('declaration_line', '?')})"


def _rendered_type(types, owner, name):
    if "." in name:
        return types.get(name)
    scope = owner
    while scope:
        if match := types.get(f"{scope}.{name}"):
            return match
        scope = scope.rpartition(".")[0]
    if match := types.get(name):
        return match
    candidates = [row for qualified, row in types.items() if qualified.rsplit(".", 1)[-1] == name]
    if len(candidates) > 1:
        locations = ", ".join(_type_location(view) for _, view in candidates)
        raise ValueError(f"ambiguous SwiftUI constructor {name} in {owner}; candidates: {locations}")
    return candidates[0] if candidates else None


def _swift_delimiters(text: str) -> dict[int, int]:
    closing = {"{": "}", "(": ")", "[": "]"}
    stack: list[tuple[str, int]] = []
    pairs: dict[int, int] = {}
    for token in _DELIMITER.finditer(text):
        char = token[0]
        if char in closing:
            stack.append((closing[char], token.start()))
        elif not stack or stack[-1][0] != char:
            return {}
        else:
            _, opening = stack.pop()
            pairs[opening] = token.start()
    return pairs if not stack else {}


def _modal_content(text: str, opening: int, pairs: dict[int, int]) -> int | None:
    """Locate a trailing or explicitly labeled content closure."""
    if opening not in pairs:
        return None
    end = pairs[opening]
    if trailing := re.match(r"\s*\{", text[end + 1:]):
        start = end + trailing.end()
        close = pairs.get(start)
        if close is not None:
            if labeled := re.match(r"\s*content\s*:\s*\{", text[close + 1:]):
                return close + labeled.end()
            return start
    start = opening + 1
    while start < end:
        if labeled := re.match(r"\s*content\s*:\s*\{", text[start:end]):
            return start + labeled.end() - 1
        comma = re.search(r"[,({\[]", text[start:end])
        if comma is None:
            break
        offset = start + comma.start()
        start = pairs.get(offset, offset) + 1
    return None


def _direct_modal_children(text: str, opening: int, pairs: dict[int, int]) -> set[str]:
    """Follow only complete result-builder branches and standard view groups."""
    end = pairs.get(opening)
    if end is None:
        return set()
    start = opening + 1
    if inputs := _CLOSURE_INPUT.match(text, start, end):
        start = inputs.end()
    cursor = start
    found: set[str] = set()
    for term in _BUILDER_TERM.finditer(text, start, end):
        if term.start() < cursor:
            continue
        if term.lastgroup is None:
            cursor = pairs.get(term.start(), term.start()) + 1
            continue
        # A declaration, function argument, or callback can mention a View
        # without rendering it as the content of this modal.
        boundary = max(cursor, text.rfind("\n", cursor, term.start()) + 1)
        head = text[boundary:term.start()]
        rendered = bool(re.fullmatch(r"\s*(?:return\s+)?", head))
        if term["view"] is not None and rendered:
            found.add(term["view"])
        position = term.end()
        if text[position] == "(":
            position = pairs.get(position, position) + 1
            if body := re.match(r"\s*\{", text[position:end]):
                position += body.end() - 1
        if text[position] == "{" and position < end:
            if rendered and (term["control"] is not None or term["view"] in _VIEW_GROUPS):
                found.update(_direct_modal_children(text, position, pairs))
            position = pairs.get(position, position) + 1
        cursor = position
    return found


def _build_selection(evidence: dict) -> dict | None:
    selection = evidence.get("resources", {}).get("source_build_membership", {})
    return selection if selection.get("schema_version") == 2 else None


def _selected_swift_sources(source_root: Path, selection: dict | None) -> dict[str, str] | None:
    if selection is None:
        return None
    if str(_SPEC_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SPEC_SCRIPTS))
    from swift_build_views import selected_source

    rows = selection["swift_branch_projection"]
    if set(rows) != set(selection["swift_source_files"]) or len(rows) != len(selection["swift_source_files"]):
        raise ValueError("Swift branch coverage differs from the selected compiler inputs")
    sources = {}
    for file, row in rows.items():
        path = (source_root / file).resolve()
        if Path(file).is_absolute() or path.suffix != ".swift" or not path.is_relative_to(source_root):
            raise ValueError("selected Swift input leaves the Spec source directory")
        sources[file] = selected_source(path.read_bytes(), row)
    return sources


def swiftui_modal_hosts(source_root: Path, views: list[dict[str, Any]],
                        selected: dict[str, str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Find explicit SwiftUI modal children and the declaration that presents each one."""
    types = _view_types(views)
    if not types or not source_root.is_dir():
        return {}
    if str(_SPEC_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SPEC_SCRIPTS))
    from source_index import SwiftSource, _read_swift_files

    hosts: dict[str, list[dict[str, Any]]] = {}
    paths = _read_swift_files(source_root) if selected is None else [source_root / file for file in selected]
    for path in paths:
        if not path.resolve().is_relative_to(source_root):
            continue
        try:
            raw = path.read_bytes()
            if b".sheet" not in raw and b".fullScreenCover" not in raw:
                continue
            file = path.relative_to(source_root).as_posix()
            source = SwiftSource(raw.decode("utf-8-sig") if selected is None else selected[file])
            text = source.lex.code
        except (OSError, UnicodeDecodeError):
            continue
        pairs = _swift_delimiters(text)
        if not pairs:
            continue
        file = path.relative_to(source_root).as_posix()
        spans = [(row["opening_offset"], row["end_offset"], row) for row in source.declarations
                 if row["end_offset"] is not None]
        file_sha256 = digest(raw)
        for modifier in _MODAL_MODIFIER.finditer(text):
            owner = next((row for start, end, row in reversed(spans) if start < modifier.start() < end), None)
            if owner is None:
                continue
            qualified = owner["qualified_name"]
            host_entry = types.get(qualified)
            app_host = any(base in {"App", "SwiftUI.App"} for base in owner["bases"])
            if not app_host and (not host_entry or host_entry[1]["file_path"] != file
                                 or host_entry[1].get("declaration_line", owner["line"]) != owner["line"]):
                continue
            host = host_entry[0] if host_entry else qualified
            content = _modal_content(text, modifier.end() - 1, pairs)
            if content is None:
                continue
            ref = {"file": file, "line": text.count("\n", 0, modifier.start()) + 1, "sha256": file_sha256}
            for name in sorted(_direct_modal_children(text, content, pairs)):
                child = _rendered_type(types, qualified, name)
                if child and child[0] != host and not _is_shared_component(child[1]):
                    hosts.setdefault(child[0], []).append({"host": host, "mount": _MODAL_MOUNTS[modifier[1]], "source_ref": ref})
    return hosts


def _presentation_hints(source_root: Path, views: list[dict[str, Any]],
                        selected: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    modal_hosts = swiftui_modal_hosts(source_root, views, selected)
    hints: dict[str, dict[str, Any]] = {}
    for name, view in _view_types(views).values():
        if _is_shared_component(view) and not view.get("ui_obligations", {}).get("uikit_source"):
            hints[name] = {
                "presentation_role": "embedded",
                "source": "shared_component",
                "harmony_mapping": "embedded_builder",
            }
            continue
        if anchors := modal_hosts.get(name):
            anchor = anchors[0]
            selected = {
                "presentation_role": "hosted_destination",
                "source": ".sheet" if anchor["mount"] == "bindSheet" else ".fullScreenCover",
                "harmony_mapping": anchor["mount"],
                "host_source": anchor["source_ref"]["file"],
                "source_line": anchor["source_ref"]["line"],
                "swiftui_modal_hosts": anchors,
            }
        else:
            selected = {
                "presentation_role": "routed_page",
                "source": "navigation_or_tab",
                "harmony_mapping": "NavDestination",
            }
        hints[name] = selected
    return hints


def _immersive_hint(source_root: Path, view: dict[str, Any], presentation: dict[str, Any],
                    selected: dict[str, str] | None = None) -> dict[str, Any]:
    """Derive a reviewable safe-area requirement from SwiftUI source.

    i2h has no Android ``meta.json`` to reuse for iOS projects.  Keep the
    decision conservative and source-backed so full-screen backgrounds,
    safe-area modifiers and full-screen destinations cannot silently lose
    their foreground inset contract during conversion.  A page with no
    matching source evidence is explicitly marked ``false`` and remains
    eligible for the normal routed-page shell.
    """
    if view.get("ui_obligations", {}).get("uikit_source"):
        # UIKit safeAreaLayoutGuide constrains foreground layout. The author
        # must identify actual edge extension before choosing immersive mode.
        return {"required": False, "evidence": [], "policy": "source-backed-ios-safearea-v1"}
    source_file = str(view.get("file_path", ""))
    path = (source_root / source_file).resolve()
    try:
        if selected is not None:
            from ios_declaration_scope import lex_swift
            text = lex_swift(selected.get(source_file, "")).code
        else:
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
    except (OSError, UnicodeDecodeError):
        text = ""
    evidence: list[dict[str, Any]] = []
    for kind, pattern in _IMMERSIVE_SOURCE_PATTERNS:
        match = re.search(pattern, text)
        if match:
            evidence.append({
                "kind": kind,
                "file": source_file,
                "line": text.count("\n", 0, match.start()) + 1,
            })
    for anchor in presentation.get("swiftui_modal_hosts", []):
        if anchor["mount"] == "bindContentCover":
            evidence.append({"kind": "hosted_fullScreenCover", "file": anchor["source_ref"]["file"],
                             "line": anchor["source_ref"]["line"]})
    required = bool(evidence)
    return {
        "required": required,
        "evidence": evidence,
        "policy": "source-backed-ios-safearea-v1",
    }


def views_from_evidence(root: Path) -> list[dict[str, Any]]:
    path = evidence_path(root)
    if path.is_file():
        payload = read(path)
        # Delivery units represent navigable screens. Shared SwiftUI
        # declarations are inputs to those screens and must not become page
        # owners or duplicate content states.
        views = payload.get("pages")
        if not isinstance(views, list) or not views:
            views = [item for item in payload.get("views", []) if isinstance(item, dict) and not _is_shared_component(item)]
        if isinstance(views, list):
            return [item for item in views if isinstance(item, dict) and item.get("view_name") and item.get("file_path")]
    # Fallback for a hand-created baseline: retain Codex compatibility
    # without pretending that a missing static scan is complete.
    result = []
    for meta in sorted((root / "spec/baseline/ui-snapshots").glob("*/meta.json")):
        try:
            item = read(meta)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        name = item.get("view_name") or item.get("class_name") or meta.parent.name.rsplit("_", 1)[-1]
        file_path = item.get("file_path") or item.get("source_file")
        if name and file_path:
            result.append({"view_name": name, "file_path": file_path, "type": item.get("type", "SwiftUI View"), "line_count": item.get("line_count", 0)})
    return result


def evidence_source_root(root: Path) -> Path:
    evidence = evidence_path(root)
    if evidence.is_file():
        try:
            value = read(evidence).get("project_root")
            if value:
                source_root = Path(str(value)).expanduser().resolve()
                if source_root.is_dir():
                    return source_root
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return root


def swiftui_tab_roots(source_root: Path, views: list[dict[str, Any]],
                     selected: dict[str, str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Find explicit tab children with known source declarations."""
    if not views:
        return {}
    if str(_SPEC_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SPEC_SCRIPTS))
    from source_index import SwiftSource
    from ui_obligations import declaration_slice

    types = _view_types(views)
    tabs: dict[str, list[dict[str, Any]]] = {}
    for qualified, (host, view) in types.items():
        file = str(view["file_path"])
        path = (source_root / file).resolve()
        if source_root not in path.parents or path.suffix != ".swift" or not path.is_file():
            continue
        raw = path.read_bytes()
        if b"TabView" not in raw:
            continue
        source = SwiftSource(raw.decode("utf-8-sig") if selected is None else selected.get(file, ""))
        text = source.lex.code
        declarations = [row for row in source.declarations if row["qualified_name"] == qualified
                        and row["kind"] == "struct" and row["end_offset"] is not None
                        and view.get("declaration_line", row["line"]) == row["line"]]
        if len(declarations) != 1:
            continue
        declaration = declarations[0]
        start = declaration["start_offset"]
        body = source.owned_text(declaration, code=True)[start:declaration["end_offset"]]
        for tab_view in _TAB_VIEW.finditer(body):
            content = declaration_slice(body, tab_view.start())
            matches = [match for pattern in (_LABELED_TAB, _MODERN_TAB) for match in pattern.finditer(content)]
            for match in sorted(matches, key=lambda item: item.start("child")):
                prefix = content[:match.start()]
                if prefix.count("{") - prefix.count("}") != 1 or prefix.count("(") != prefix.count(")"):
                    continue
                child = _rendered_type(types, qualified, match["child"])
                if child is None or child[0] == host:
                    continue
                offset = start + tab_view.start() + match.start("child")
                ref = {"file": file, "line": text.count("\n", 0, offset) + 1, "sha256": digest(raw)}
                tabs.setdefault(child[0], []).append({"host": host, "source_ref": ref})
    return tabs


def _source_contract_tools():
    if str(_EXECUTE_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_EXECUTE_SCRIPTS))
    from lib import ios_inventory_resolution
    return ios_inventory_resolution


def _bind_source_authoritative_states(root, inventory, report):
    if not report.get("source_authoritative_handoff"):
        return
    from source_authoritative_handoff import bind_inventory
    from source_surface_applicability import ui_contracts
    tools = _source_contract_tools()
    bind_inventory(report, inventory)
    author = read(root / "spec/.i2h/spec-authoring.json")
    pages = {page["id"]: page for page in author["pages"]}
    contracts = ui_contracts(report) if "source_surface" in report else report["page_contracts"]
    for unit in inventory["units"]:
        page = unit["page_id"]
        unit["required_states"] = tools.source_authoritative_states(contracts[page], pages[page], unit)
    for unit in inventory["units"]:
        unit["input_alternatives"] = [
            tools.reviewed_page_contract_proof(root, inventory, unit, state["state_id"], report=report)
            for state in unit["required_states"] if state["arrival_mode"] == "source_only"]
    inventory.update(conversion_scope="SOURCE_ONLY_RUNTIME_PENDING", visual_status="BLOCKED")


def _validate_source_authoritative_delivery(root, inventory, report, owners):
    """Replay source ownership; retain runtime context checks as explicit pending."""
    tools = _source_contract_tools()
    from source_surface_applicability import ui_contracts
    contracts = ui_contracts(report) if "source_surface" in report else report["page_contracts"]
    pages = {page["id"]: page for page in read(root / "spec/.i2h/spec-authoring.json")["pages"]}
    pending = []
    for page, unit in owners.items():
        expected = tools.source_authoritative_states(contracts[page], pages[page], unit)
        if tools._contract_digest(unit.get("required_states")) != tools._contract_digest(expected):
            raise ValueError(f"{page}: source-authoritative states lost or changed their current source/observation scope")
        alternatives = unit.get("input_alternatives")
        expected_proofs = [tools.reviewed_page_contract_proof(root, inventory, unit, row["state_id"], report=report)
                           for row in expected if row["arrival_mode"] == "source_only"]
        if tools._contract_digest(alternatives) != tools._contract_digest(expected_proofs):
            raise ValueError(f"{page}: source-only page-contract proof differs from the current reviewed source")
        for state in expected:
            if state["arrival_mode"] == "source_only":
                pending.append({"page_id": page, "state_id": state["state_id"],
                                "code": "SOURCE_STATE_RUNTIME_PENDING", "visual_status": "BLOCKED"})
        for name, area in unit["page_ui_contract"].get("safe_area_states", {}).items():
            selected = [state for state in expected if state["state_id"] == name]
            if (len(selected) != 1 or selected[0]["arrival_mode"] != "formal"
                    or selected[0].get("region_px") is not None
                    or not area.get("ios_originals")):
                raise ValueError(f"{page}/{name}: observed source state must retain its full native originals")
            # Source window authority and restore layer remain exactly as reviewed.
            # Different Root/legacy windows and nested modal restores are not merged.
            pending.append({"page_id": page, "state_id": name,
                            "code": "SOURCE_SAFE_AREA_CONTEXT_RUNTIME_PENDING",
                            "window_owner": area["window_owner"], "layer": area["layer"],
                            "restore_to": area.get("restore_to"),
                            "first_package": area["first_package"], "visual_status": "BLOCKED"})
        for name, layout in unit["page_ui_contract"].get("form_layout_states", {}).items():
            selected = [state for state in expected if state["state_id"] == name]
            if (len(selected) != 1 or selected[0]["arrival_mode"] != "formal"
                    or not layout.get("ios_originals")):
                raise ValueError(f"{page}/{name}: native Form must retain its current same-state originals")
            pending.append({"page_id": page, "state_id": name,
                            "code": "SOURCE_FORM_CONTEXT_RUNTIME_PENDING", "visual_status": "BLOCKED"})
    return pending

def draft(project_root: str | Path, out: str | Path) -> dict[str, Any]:
    bind_recipes = _style_recipes().bind_recipes

    root = Path(project_root).expanduser().resolve()
    views = views_from_evidence(root)
    evidence = read(evidence_path(root)) if evidence_path(root).is_file() else {}
    shared_components = evidence.get("components", []) if isinstance(evidence, dict) else []
    source_root = evidence_source_root(root)
    selection = _build_selection(evidence)
    selected = _selected_swift_sources(source_root, selection)
    presentation_hints = _presentation_hints(source_root, views, selected)
    tab_roots = swiftui_tab_roots(source_root, views, selected)
    sys.path.insert(0, str(_SPEC_SCRIPTS))
    from spec_authoring import MANIFEST, page_actions
    from source_authoritative_handoff import conversion_check, HANDOFF
    from ios_page_contract import plan_binding, plan_page_owners

    active_handoff = root / HANDOFF
    report = conversion_check(root, root / MANIFEST) if (
        (root / MANIFEST).is_file() or active_handoff.exists() or active_handoff.is_symlink()) else None
    shared_actions = page_actions(root, report)
    source_only_ids = {row["page_id"] for row in report.get("source_surface", {}).get("subjects", [])
                       if row["mode"] in {"shared_source", "no_product_surface"}} if report else set()
    units = []
    for index, (name, view) in enumerate(_view_types(views).values(), 1):
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-") or f"view-{index:04d}"
        page_id = view.get('page_id') or f"page_{index:04d}_{name}"
        if page_id in source_only_ids:
            continue
        source_file = str(view["file_path"])
        symbol = name.replace(".", "_")
        if "." in name:
            symbol += "_" + digest(name.encode())[:8]
        component = f"ios.{name}"
        hint = presentation_hints.get(name, {
            "presentation_role": "routed_page",
            "source": "navigation_or_tab",
            "harmony_mapping": "NavDestination",
        })
        source_obligations = view.get("ui_obligations", {})
        if not isinstance(source_obligations, dict):
            source_obligations = {}
        if actions := shared_actions.get(page_id):
            source_obligations = {**source_obligations, "shared_actions": actions}
        recipes = bind_recipes(source_obligations)
        source_refs = [source_ref(source_root, source_file)]
        if source_obligations.get("uikit_source"):
            source_refs = _objc_source_refs(source_root, view)
        elif name != view["view_name"]:
            source_refs[0]["line"] = view["declaration_line"]
        for bridge in source_obligations.get("uikit_bridges", []):
            ref = {field: bridge[field] for field in ("file", "line", "sha256")}
            if ref not in source_refs:
                source_refs.append(ref)
        for symbol_fact in source_obligations.get("system_symbol_fidelity", []):
            definition = symbol_fact.get("component_definition")
            if definition:
                component_file = definition["file"]
                if not (source_root / component_file).resolve().is_relative_to(source_root):
                    raise ValueError(f"symbol component definition outside source root: {component_file}")
                ref = {**source_ref(source_root, component_file), "line": definition["line"]}
                if ref not in source_refs:
                    source_refs.append(ref)
        for icon_file, icon_line in _asset_icon_anchors(source_obligations):
            relative = Path(icon_file)
            if relative.is_absolute() or not (source_root / relative).resolve().is_relative_to(source_root):
                raise ValueError(f"asset icon definition outside source root: {icon_file}")
            ref = {**source_ref(source_root, icon_file), "line": icon_line}
            if ref not in source_refs:
                source_refs.append(ref)
        style_colors = [style.get(role, {}).get("color", {})
                        for style in source_obligations.get("text_style_fidelity", [])
                        for role in ("text", "placeholder")]
        style_colors.extend(style.get("tint", {}) for style in source_obligations.get("button_surface_fidelity", []))
        for style in style_colors:
            if color := style.get("source"):
                path = source_root / color["file"]
                if not path.resolve().is_relative_to(source_root):
                    raise ValueError("source style color resource is outside source root")
                if source_ref(source_root, color["file"]) != color:
                    raise ValueError("source style color resource changed since Spec")
                if color not in source_refs:
                    source_refs.append(color)
        drawing_files = {row["definition"]["file"]
                         for row in source_obligations.get("drawing_component_calls", [])}
        for file in sorted(drawing_files - {ref["file"] for ref in source_refs}):
            if not (source_root / file).resolve().is_relative_to(source_root):
                raise ValueError(f"drawing component definition outside source root: {file}")
            source_refs.append(source_ref(source_root, file))
        source_presentations = source_obligations.get("presentations", [])
        presentation_contract = {
            "source": hint["source"],
            "harmony_mapping": hint["harmony_mapping"],
            **({"host_source": hint["host_source"], "source_line": hint["source_line"]} if hint.get("host_source") else {}),
        }
        if source_presentations:
            # Keep the modifier facts next to the presentation mapping.  The
            # same rows remain in source_obligations for compatibility, while
            # this field lets execute gates validate the host file without
            # reconstructing SwiftUI syntax from a prompt.
            presentation_contract["source_obligations"] = source_presentations
        if name in tab_roots:
            presentation_contract["swiftui_tab_roots"] = tab_roots[name]
        if hint.get("swiftui_modal_hosts"):
            presentation_contract["swiftui_modal_hosts"] = hint["swiftui_modal_hosts"]
        immersive = _immersive_hint(source_root, view, hint, selected)
        units.append({
            "unit_id": f"ios.{index:04d}.{slug}",
            "page_id": page_id,
            "component": component,
            "presentation_role": hint["presentation_role"],
            "presentation": presentation_contract,
            "needs_immersive_safearea": immersive["required"],
            "immersive_safearea": immersive,
            "required": True,
            "required_states": [{"state_id": "default", "arrival_mode": "preview", "responsibility": "content", "source_refs": [dict(source_refs[0])]}],
            "source_refs": source_refs,
            # Static source obligations are a deterministic checklist for the
            # converter. They never replace runtime evidence for viewport or
            # geometry decisions.
            "source_obligations": source_obligations,
            **({"native_style_recipes": recipes} if recipes else {}),
            "generation_owner": "i2h-view-converter",
            "integration_owner": "closer",
            "owned_ui_roles": ["content", "behavior"],
            "output": {"file": f"entry/src/main/ets/pages/{symbol}.ets", "symbol": symbol, "builder": "build"},
            "integration": None,
            "input_alternatives": {},
        })
    if report and "source_surface" in report:
        from source_surface_applicability import bind_hosted_units
        bind_hosted_units(report, units)
    contracts = report["page_contracts"] if report else {}
    if report and "source_surface" in report:
        from source_surface_applicability import ui_contracts
        contracts = ui_contracts(report)
    if contracts:
        owners = plan_page_owners(units)
        for page_id, contract in contracts.items():
            if page_id not in owners:
                raise ValueError(f"page contract has no current delivery unit: {page_id}")
            unit = owners[page_id]
            unit["page_ui_contract"] = plan_binding(unit, owners, contract)
            if recipes := bind_recipes(unit.get("source_obligations", {}), page_contract=unit["page_ui_contract"]):
                unit["native_style_recipes"] = recipes
            if areas := unit["page_ui_contract"].get("safe_area_states"):
                fullscreen = any(area["mode"] == "window_fullscreen" for area in areas.values())
                unit["needs_immersive_safearea"] = fullscreen
                unit["immersive_safearea"].update(required=fullscreen, policy="approved-page-safe-area-v1")
            snapshots = (unit["page_ui_contract"].get("safe_area_states")
                         or unit["page_ui_contract"].get("form_layout_states"))
            if snapshots:
                unit["required_states"] = [
                    {"state_id": state, "evidence_state_id": area.get("observation_state") or state,
                     **({"evidence_page_id": area["evidence_page_id"]} if "evidence_page_id" in area else {}),
                     "arrival_mode": "formal", "responsibility": "content",
                     "source_refs": [dict(unit["source_refs"][0])]}
                    for state, area in snapshots.items()
                ]
    target_hash = None
    evidence_file = evidence_path(root)
    if evidence_file.is_file():
        target_hash = evidence.get("target_input_sha256")
    result = {
        "schema_version": 2,
        "tool_version": TOOL_VERSION,
        "project_root": str(root),
        "source_project_root": str(source_root),
        "scope": "full_ui",
        **({"page_ui_contract_version": 2} if contracts else {}),
        "status": "draft",
        "target_input_sha256": target_hash,
        "units": units,
        "verification_states": [],
        "component_exclusions": [
            {
                "view_name": item.get("view_name"),
                "file_path": item.get("file_path"),
                "reason": "shared_component_embedded_in_screen",
            }
            for item in shared_components
            if isinstance(item, dict) and item.get("view_name")
        ],
        "presentation": {"source": "pending-review", "runtime_required": True},
        "toolchain": {"sdk_definitions": None, "product": None},
        "warnings": [] if units else ["no static iOS views found; run i2h-spec Phase A"],
    }
    if selection is not None:
        result["swift_build_scope"] = _build_scope(selection)
    if unbound := evidence.get("resources", {}).get("unresolved_interface_builder"):
        result["unresolved_interface_builder"] = unbound
    if report and "source_surface" in report:
        from source_surface_applicability import bind_plan
        result["source_resolution"] = bind_plan(report, units)
    if report:
        _bind_source_authoritative_states(root, result, report)
    from component_choices import bind as bind_component_choices
    bind_component_choices(root, result)
    from ios_bundle_identity import bind as bind_identity
    bind_identity(root, result)
    write(Path(out), result)
    return result


def visual_binding_gaps(units: list, verification: list) -> dict[str, list]:
    owners = {
        (unit.get("unit_id"), unit.get("page_id"), state.get("state_id")): state.get("arrival_mode", "preview")
        for unit in units if isinstance(unit, dict) and unit.get("required") is not False
        for state in (unit["required_states"] if isinstance(unit.get("required_states"), list) else [])
        if isinstance(state, dict)
        if all(isinstance(value, str) and value
               for value in (unit.get("unit_id"), unit.get("page_id"), state.get("state_id")))
    }
    seen_ids = set()
    covered = set()
    unbound = []
    arrival_mismatches = []
    for index, row in enumerate(verification):
        values = [row.get(key) for key in ("verification_id", "owner", "page_id", "state_id")] if isinstance(row, dict) else []
        if not values or not all(isinstance(value, str) and value for value in values):
            unbound.append(index)
            continue
        pair_id, owner, page, state = values
        if pair_id in seen_ids or (owner, page, state) not in owners:
            unbound.append(index)
            continue
        seen_ids.add(pair_id)
        declared = owners[(owner, page, state)]
        if row.get("arrival_mode", declared) != declared:
            arrival_mismatches.append({"verification_id": pair_id, "expected": declared,
                                       "actual": row.get("arrival_mode")})
            continue
        covered.add((page, state))
    return {
        "unbound_verification_rows": unbound,
        "missing_visual_states": [{"page_id": page, "state_id": state}
                                  for page, state in sorted({(p, s) for _, p, s in owners} - covered)],
        "visual_arrival_mode_mismatches": arrival_mismatches,
    }


def _validate_drawing_bindings(root: Path, units: list, bindings: Any) -> tuple[list[dict], list[dict]]:
    def identity(row):
        definition = row.get("definition") if isinstance(row, dict) else None
        if not isinstance(definition, dict):
            return None
        file, line = definition.get("file"), definition.get("line")
        if not isinstance(file, str) or not file or type(line) is not int or line < 1:
            return None
        return file, line

    consumers = {}
    for unit in units:
        if not isinstance(unit, dict) or not unit.get("required", True):
            continue
        obligations = unit.get("source_obligations")
        if not isinstance(obligations, dict) or not isinstance(obligations.get("drawing_component_calls"), list):
            continue
        for row in obligations["drawing_component_calls"]:
            if key := identity(row):
                consumers.setdefault(key, set()).add(str(unit.get("unit_id", "")))
    if not isinstance(bindings, list):
        return [{"code": "DRAWING_BINDINGS_INVALID", "message": "drawing_component_bindings must be an array"}], []
    errors, bound = [], set()
    for index, row in enumerate(bindings):
        key = identity(row)
        output = row.get("output") if isinstance(row, dict) else None
        file = output.get("file") if isinstance(output, dict) else None
        symbol = output.get("symbol") if isinstance(output, dict) else None
        if (key not in consumers or key in bound or not isinstance(file, str) or not file.endswith(".ets")
                or Path(file).is_absolute() or not (root / file).resolve().is_relative_to(root)
                or not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z_$][\w$]*", symbol)):
            errors.append({"code": "DRAWING_BINDING_INVALID", "index": index,
                           "message": "expected a unique used definition and a project-relative ArkUI output"})
            continue
        bound.add(key)
    warnings = [{"code": "SHARED_DRAWING_BINDING_UNSPECIFIED",
                 "definition": {"file": file, "line": line}, "unit_ids": sorted(ids)}
                for (file, line), ids in sorted(consumers.items()) if len(ids) > 1 and (file, line) not in bound]
    return errors, warnings


def _validate_integration_host(unit: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    role = unit.get("presentation_role")
    required = unit.get("required") is not False
    needs_host = required and role in _HOSTED_ROLES

    def issue(code: str, **fields: Any) -> None:
        findings.append({"code": code, "unit_id": unit.get("unit_id"), "role": role, **fields})

    if required and role not in _PRESENTATION_ROLES:
        issue("PRESENTATION_ROLE_UNKNOWN")

    integration = unit.get("integration")
    if integration is not None and not isinstance(integration, (list, dict)):
        issue("INTEGRATION_INVALID")
        return findings
    slots = integration if isinstance(integration, list) else [integration] if integration else []
    if needs_host and not slots:
        issue("INTEGRATION_REQUIRED")

    output = unit.get("output")
    child = output.get("symbol") if isinstance(output, dict) else None
    if needs_host and (not isinstance(child, str) or not child.strip()):
        issue("HOST_OUTPUT_SYMBOL_REQUIRED")
    for index, slot in enumerate(slots):
        if not isinstance(slot, dict) or not slot:
            issue("INTEGRATION_SLOT_INVALID", integration_index=index)
            continue
        if 'host_chain' in slot:
            try:
                if str(_EXECUTE_SCRIPTS) not in sys.path:
                    sys.path.insert(0,str(_EXECUTE_SCRIPTS))
                from lib.ui_host_chain import validate_chain
                validate_chain(slot,output or {})
            except (ValueError,KeyError,TypeError) as exc:
                issue('HOST_CHAIN_INVALID',integration_index=index,message=str(exc))
        for field in ("host_file", "host_builder", "child_symbol"):
            value = slot.get(field)
            location = {"integration_index": index, "field": field}
            if value is None:
                if needs_host:
                    issue("HOST_FIELD_REQUIRED", **location)
                continue
            prefix = field.upper()
            if not isinstance(value, str) or value.strip().lower() in _PLACEHOLDER_VALUES:
                issue(f"{prefix}_PLACEHOLDER", **location)
            elif field == "host_file":
                path = PurePosixPath(value)
                if path.is_absolute() or (len(value) >= 2 and value[1] == ":"):
                    issue("HOST_FILE_ABSOLUTE_PATH", **location)
                elif "\\" in value:
                    issue("HOST_FILE_BACKSLASH_PATH", **location)
                elif ".." in path.parts:
                    issue("HOST_FILE_PATH_TRAVERSAL", **location)
                elif any(ord(character) < 32 for character in value):
                    issue("HOST_FILE_INVALID_PATH", **location)
                elif path.suffix != ".ets":
                    issue("HOST_FILE_NOT_ETS", **location)
            elif not _ARKTS_SYMBOL.fullmatch(value):
                issue(f"{prefix}_INVALID_IDENTIFIER", **location)
            elif field == "child_symbol" and child is not None and value != child:
                issue("CHILD_SYMBOL_MISMATCH", expected_symbol=child, **location)

    return findings


def _validate_modal_host_builders(unit: dict[str, Any]) -> list[dict[str, Any]]:
    if unit.get("required") is False:
        return []
    integration = unit.get("integration")
    slots = integration if isinstance(integration, list) else [integration]
    errors = []
    for index, slot in enumerate(slots):
        if not isinstance(slot, dict) or slot.get("mount") not in ("bindSheet", "bindContentCover"):
            continue
        builder = slot.get("host_builder")
        if isinstance(builder, str) and builder.rpartition(".")[2] == "build":
            errors.append({
                "code": "MODAL_HOST_BUILDER_IS_BUILD",
                "unit_id": unit.get("unit_id"),
                "integration_index": index,
                "host_file": slot.get("host_file"),
                "host_builder": builder,
                "mount": slot["mount"],
                "message": "Set integration.host_builder to the @Builder passed to "
                           f'{slot["mount"]} that renders {slot.get("child_symbol") or "the child"}. '
                           "The host component's build entry creates the binding.",
            })
    return errors


def _build_scope(selection: dict) -> dict:
    return {
        "selection_sha256": digest(json.dumps(selection, sort_keys=True).encode()),
        "project": selection["project"], "target": selection["target"],
        "architecture": selection["architecture"], "configuration": selection["configuration_destination"],
        "unresolved_swift": {file: item["unresolved_lines"]
                             for file, item in selection["swift_branch_projection"].items() if item["unresolved_lines"]},
    }


def validate(project_root: str | Path, inventory: dict[str, Any], *, require_runtime_plan: bool = False,
             existing_approval: bool = False) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve()
    source_root = Path(str(inventory.get("source_project_root", root))).expanduser().resolve()
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if inventory.get("schema_version") != 2:
        errors.append({"code": "SCHEMA_VERSION", "message": "schema_version must be 2"})
    units = inventory.get("units")
    if not isinstance(units, list) or not units:
        errors.append({"code": "UNITS_EMPTY", "message": "units must contain at least one UI unit"})
        units = []
    sys.path.insert(0, str(_SPEC_SCRIPTS))
    from spec_authoring import MANIFEST
    from source_authoritative_handoff import conversion_check, validate_inventory
    from ios_page_contract import plan_binding, plan_page_owners

    manifest = root / MANIFEST
    source_context_pending = []
    try:
        from component_choices import validate_binding as validate_component_choices
        validate_component_choices(root, inventory)
        from ios_bundle_identity import validate_binding as validate_identity
        validate_identity(root, inventory)
        validate_inventory(root, inventory)
        marked = "page_ui_contract_version" in inventory or any(
            "page_ui_contract" in unit for unit in units if isinstance(unit, dict))
        if marked or (inventory.get("status") != "approved" and manifest.is_file()
                      and read(manifest).get("schema_version") == 2):
            if inventory.get("page_ui_contract_version") != 2:
                raise ValueError("current page contracts require a schema-2 delivery binding")
            report = conversion_check(root, manifest)
            contracts = report["page_contracts"]
            if "source_surface" in report or "source_resolution" in inventory:
                from source_surface_applicability import ui_contracts, validate_plan
                from spec_authoring import page_actions
                validate_plan(report, inventory, page_actions(root, report))
                contracts = ui_contracts(report)
            owners = plan_page_owners(units)
            if not contracts or set(contracts) != {page for page, unit in owners.items() if "page_ui_contract" in unit}:
                raise ValueError("delivery bindings do not cover the current page contracts")
            for page, contract in contracts.items():
                expected_binding = plan_binding(owners[page], owners, contract)
                differs = owners[page]["page_ui_contract"] != expected_binding
                if report.get("source_authoritative_handoff"):
                    differs = (_source_contract_tools()._contract_digest(owners[page]["page_ui_contract"])
                               != _source_contract_tools()._contract_digest(expected_binding))
                if differs:
                    raise ValueError(f"{page}: delivery binding differs from its Spec and approved output")
            if report.get("source_authoritative_handoff"):
                source_context_pending = _validate_source_authoritative_delivery(root, inventory, report, owners)
            else:
                _validate_safe_area_delivery(owners, inventory.get("verification_states", []))
                _validate_form_layout_delivery(owners, inventory.get("verification_states", []))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        errors.append({"code": "PAGE_UI_CONTRACT_INVALID", "message": str(exc)})
    drawing_errors, drawing_warnings = _validate_drawing_bindings(root, units, inventory.get("drawing_component_bindings", []))
    errors.extend(drawing_errors)
    warnings.extend(drawing_warnings)
    verification = inventory.get("verification_states")
    if verification is not None and not isinstance(verification, list):
        errors.append({"code": "verification_states_invalid", "message": "verification_states must be a list or null"})
    if require_runtime_plan:
        if not isinstance(verification, list) or not verification:
            errors.append({"code": "runtime_verification_states_missing"})
        else:
            for code, rows in visual_binding_gaps(units, verification).items():
                if rows:
                    errors.append({"code": code, "rows": rows})
    seen_ids: set[str] = set()
    seen_outputs: set[str] = set()
    native_hashes: dict[Path, str | None] = {}
    # State ids are scoped to the page/component that owns them.  A source
    # inventory legitimately contains ``default/content`` for every page and
    # shared component.  Keep the fallback scope for hand-authored units that
    # omit page_id so duplicate ownership still fails closed there.
    objc_owners, swift_owners = {}, {}
    selection = None
    expects_objc = any(isinstance(unit, dict) and isinstance(obligations := unit.get("source_obligations"), dict)
                       and "uikit_source" in obligations for unit in units)
    if expects_objc or evidence_path(root).is_file():
        try:
            discovered_views = views_from_evidence(root)
            if evidence_path(root).is_file():
                selection = _build_selection(read(evidence_path(root)))
            if "swift_build_scope" in inventory or (selection and inventory.get("status") != "approved"):
                if selection is None or inventory.get("swift_build_scope") != _build_scope(selection):
                    raise ValueError("delivery compiler scope differs from its Spec build")
                _selected_swift_sources(source_root, selection)
                swift_owners = {f"ios.{name}": view["ui_obligations"]["compiler_membership"]
                                for name, view in _view_types(discovered_views).values()
                                if view["file_path"].endswith(".swift")}
            native_views = [view for view in discovered_views if isinstance(view.get("ui_obligations"), dict)
                            and view["ui_obligations"].get("uikit_source")]
            if native_views:
                objc_owners = {f"ios.{name}": view for name, view in _view_types(discovered_views).values()
                               if view in native_views}
        except (OSError, KeyError, TypeError, ValueError) as exc:
            # Legacy approvals may carry a non-inventory Spec artifact here.
            # Require a usable inventory when a unit actually claims ObjC evidence.
            if expects_objc:
                errors.append({"code": "NATIVE_UI_INVENTORY_INVALID", "message": str(exc)})
            if "swift_build_scope" in inventory or selection:
                errors.append({"code": "SWIFT_BUILD_SCOPE_INVALID", "message": str(exc)})
    seen_roles: dict[tuple[str, str, str], str] = {}
    for unit in units:
        if not isinstance(unit, dict):
            errors.append({"code": "UNIT_INVALID", "message": "unit must be an object"})
            continue
        errors.extend(_validate_integration_host(unit))
        modal_findings = _validate_modal_host_builders(unit)
        if existing_approval and inventory.get("status") == "approved":
            warnings.extend(modal_findings)
        else:
            errors.extend(modal_findings)
        unit_id = unit.get("unit_id")
        if "native_style_recipes" in unit or any(
                state.get("layout_links")
                for state in unit.get("page_ui_contract", {}).get("form_layout_states", {}).values()):
            try:
                _style_recipes().checked_recipes(unit)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                errors.append({"code": "NATIVE_STYLE_RECIPE_INVALID", "unit_id": unit_id, "message": str(exc)})
        page_scope = str(unit.get("page_id") or "__global__")
        if not unit_id or unit_id in seen_ids:
            errors.append({"code": "UNIT_ID_DUPLICATE", "unit_id": unit_id})
        seen_ids.add(str(unit_id))
        output = unit.get("output", {})
        output_file = output.get("file") if isinstance(output, dict) else None
        if not output_file or output_file in seen_outputs:
            errors.append({"code": "OUTPUT_DUPLICATE", "unit_id": unit_id, "file": output_file})
        seen_outputs.add(str(output_file))
        presentation = unit.get("presentation")
        role = unit.get("presentation_role")
        if presentation is not None:
            if not isinstance(presentation, dict):
                errors.append({"code": "PRESENTATION_INVALID", "unit_id": unit_id})
            else:
                source = str(presentation.get("source", ""))
                mapping = presentation.get("harmony_mapping")
                expected = {
                    "hosted_destination": {"bindSheet", "bindContentCover"},
                    "embedded": {"embedded_builder"},
                    "routed_page": {"NavDestination"},
                }.get(str(role))
                if expected is not None and mapping not in expected:
                    errors.append({
                        "code": "PRESENTATION_MAPPING_MISMATCH",
                        "unit_id": unit_id,
                        "presentation_role": role,
                        "harmony_mapping": mapping,
                    })
                if source == ".sheet" and mapping != "bindSheet":
                    errors.append({"code": "SHEET_MAPPING_MISMATCH", "unit_id": unit_id})
                if source == ".fullScreenCover" and mapping != "bindContentCover":
                    errors.append({"code": "FULLSCREEN_MAPPING_MISMATCH", "unit_id": unit_id})
                if source == "shared_component" and mapping != "embedded_builder":
                    errors.append({"code": "EMBEDDED_MAPPING_MISMATCH", "unit_id": unit_id})
                modifier_rows = presentation.get("source_obligations", [])
                if modifier_rows is not None and not isinstance(modifier_rows, list):
                    errors.append({"code": "PRESENTATION_OBLIGATIONS_INVALID", "unit_id": unit_id})
                for row in modifier_rows if isinstance(modifier_rows, list) else []:
                    if not isinstance(row, dict):
                        errors.append({"code": "PRESENTATION_OBLIGATION_INVALID", "unit_id": unit_id})
                        continue
                    kind = str(row.get("kind", ""))
                    if kind not in {"sheet", "full_screen_cover", "alert", "confirmation_dialog", "popover", "context_menu"}:
                        errors.append({"code": "PRESENTATION_KIND_INVALID", "unit_id": unit_id, "kind": kind})
        refs = unit.get("source_refs", [])
        if not isinstance(refs, list):
            errors.append({"code": "SOURCE_REF_INVALID", "unit_id": unit_id})
            refs = []
        for ref in refs:
            if not isinstance(ref, dict) or not isinstance(ref.get("file"), str) or not ref["file"]:
                errors.append({"code": "SOURCE_REF_INVALID", "unit_id": unit_id})
                continue
            if not (source_root / ref["file"]).is_file() and not (root / ref["file"]).is_file() and not (root / "spec" / ref["file"]).is_file():
                warnings.append({"code": "SOURCE_REF_MISSING", "unit_id": unit_id, "file": ref["file"]})
        obligations = unit.get("source_obligations")
        if "swift_build_scope" in inventory:
            expected_swift = swift_owners.get(unit.get("component"))
            actual_swift = obligations.get("compiler_membership") if isinstance(obligations, dict) else None
            has_swift = any(isinstance(ref, dict) and str(ref.get("file", "")).endswith(".swift") for ref in refs)
            if (expected_swift or has_swift) and (not expected_swift or actual_swift != expected_swift):
                errors.append({"code": "SWIFT_BUILD_OWNER_INVALID", "unit_id": unit_id})
        objc = obligations.get("uikit_source") if isinstance(obligations, dict) else None
        if objc or (inventory.get("status") != "approved" and unit.get("component") in objc_owners):
            try:
                view = objc_owners.get(unit.get("component"))
                if (view is None or objc != view["ui_obligations"]["uikit_source"]
                        or any(ref not in refs for ref in _objc_source_refs(source_root, view))):
                    raise ValueError("Objective-C facts and source references must match the owning Spec page")
            except (OSError, KeyError, TypeError, ValueError) as exc:
                errors.append({"code": "OBJECTIVE_C_SOURCE_INVALID", "unit_id": unit_id, "message": str(exc)})
        icon_refs: list[dict[str, Any]] = []
        asset_manifests: set[str] = set()
        try:
            icon_anchors = set(_asset_icon_anchors(obligations))
        except ValueError as exc:
            errors.append({"code": "ASSET_ICON_OBLIGATION_INVALID", "unit_id": unit_id, "message": str(exc)})
        else:
            if icon_anchors:
                icon_refs = [ref for ref in refs if isinstance(ref, dict)
                             and isinstance(ref.get("file"), str) and type(ref.get("line")) is int
                             and (ref["file"], ref["line"]) in icon_anchors]
                for file, line in sorted(icon_anchors - {(ref["file"], ref["line"]) for ref in icon_refs}):
                    errors.append({"code": "ASSET_ICON_SOURCE_REF_MISSING", "unit_id": unit_id,
                                   "file": file, "line": line})
                asset_manifests = {file for file, _ in icon_anchors if _is_icon_asset_manifest(Path(file))}
                warnings.extend({"code": "ASSET_ICON_SOURCE_UNRESOLVED", "unit_id": unit_id,
                                 **{key: row[key] for key in ("icon_id", "line", "expression", "reason")}}
                                for row in obligations.get("asset_icon_unresolved", []))
        errors.extend(_validate_native_refs(source_root, refs if require_runtime_plan or inventory.get("source_authoritative_handoff") else icon_refs,
                                            unit_id, native_hashes, asset_manifests=asset_manifests))
        states = unit.get("required_states")
        if not isinstance(states, list) or not states:
            errors.append({"code": "STATES_EMPTY", "unit_id": unit_id})
            continue
        roles = set(unit.get("owned_ui_roles", []))
        for state in states:
            if not isinstance(state, dict) or not state.get("state_id"):
                errors.append({"code": "STATE_INVALID", "unit_id": unit_id})
                continue
            if require_runtime_plan:
                errors.extend(_validate_native_refs(source_root, state.get("source_refs", []), unit_id,
                                                    native_hashes, state_id=state["state_id"]))
            responsibility = state.get("responsibility", "content")
            if responsibility not in {"shell", "content", "overlay", "behavior"}:
                errors.append({"code": "RESPONSIBILITY_INVALID", "unit_id": unit_id, "state_id": state.get("state_id")})
            if responsibility not in roles:
                errors.append({"code": "ROLE_UNDECLARED", "unit_id": unit_id, "role": responsibility})
            key = (page_scope, str(state.get("state_id")), responsibility)
            previous = seen_roles.get(key)
            if previous and responsibility == "content":
                errors.append({"code": "DUPLICATE_CONTENT_OWNERSHIP", "state_id": key[0], "owners": [previous, unit_id]})
            else:
                seen_roles[key] = str(unit_id)
    try:
        modal_findings = validate_modal_integrations(root, source_root, units)
    except ValueError as exc:
        errors.append({"code": "SWIFTUI_TYPE_AMBIGUOUS", "message": str(exc)})
        modal_findings = []
    if existing_approval and inventory.get("status") == "approved":
        warnings.extend(modal_findings)
    else:
        errors.extend(modal_findings)
    result = dict(inventory)
    validation = {"errors": errors, "warnings": warnings}
    if inventory.get("source_authoritative_handoff"):
        validation["source_context_pending"] = source_context_pending
        result.update(conversion_scope="SOURCE_ONLY_RUNTIME_PENDING", visual_status="BLOCKED")
    try:
        retained = _configured_formal_scope(root, inventory)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        errors.append({"code": "PRIOR_UI_APPROVAL_INVALID", "message": str(exc)})
    else:
        if retained is not None:
            validation["retained_formal_scope"] = retained
            if retained["status"] != "PASS":
                errors.append({"code": "APPROVED_FORMAL_SCOPE_REDUCED", "rows": retained["missing"]})
    result["status"] = "validated" if not errors else "invalid"
    result["validation"] = validation
    return result


def _validate_safe_area_delivery(owners, verification):
    state_rows = {(page, name): (unit, state)
                  for page, unit in owners.items() if unit.get("required") is not False
                  for name, state in unit.get("page_ui_contract", {}).get("safe_area_states", {}).items()}
    if not state_rows:
        return
    selected = {(row.get("page_id"), row.get("state_id")): row for row in verification if isinstance(row, dict)}
    windows = {row["window_target"]["unit_id"] for _, row in state_rows.values()}
    if len(windows) != 1:
        raise ValueError("safe area states must share one window authority")
    window, = windows
    required = set()
    represented = set()
    for key, (unit, row) in state_rows.items():
        page, state = key
        fullscreen = any(area['mode'] == 'window_fullscreen' for area in unit['page_ui_contract']['safe_area_states'].values())
        if (unit.get('needs_immersive_safearea') is not fullscreen
                or unit.get('immersive_safearea', {}).get('required') is not fullscreen):
            raise ValueError(f'{page}/{state} has a window mode that differs from its approved source contract')
        match = selected.get(key)
        if (not match or match.get("owner") != unit["unit_id"] or match.get("arrival_mode") != "formal"
                or not isinstance(match.get("target_observation"), dict)):
            raise ValueError(f"{page}/{state} requires its approved native visual state")
        planned = [item for item in unit["required_states"] if item["state_id"] == state]
        if (len(planned) != 1 or planned[0].get("region_px") is not None
                or (planned[0].get("evidence_state_id") or state) != (row.get("observation_state") or state)):
            raise ValueError(f"{page}/{state} requires the original full viewport of its Spec state")
        if row['mode'] == 'hosted_slot' and planned[0].get('evidence_page_id') != row['evidence_page_id']:
            raise ValueError(f'{page}/{state} must retain the original carrier identity')
        restore = row.get("restore_to")
        if restore:
            restored = state_rows.get((restore["page_id"], restore["state_id"]))
            if not restored or restored[1]["layer"] != "page" or restored[1]["theme"] != row["theme"]:
                raise ValueError(f"{page}/{state} must restore to a same-theme approved page state")
        categories = {("theme", row["theme"]), ("layer", row["layer"]), ("mode", row["mode"]),
                      ("owner", "window" if unit["unit_id"] == window else "consumer"),
                      ("tab", row["tab"]["visibility"])}
        required.update(categories)
        if row["first_package"]:
            represented.update(categories)
    if missing := required - represented:
        raise ValueError(f"safe area first-package coverage is missing {sorted(missing)}")


def _validate_form_layout_delivery(owners, verification):
    approved = {(row.get("page_id"), row.get("state_id"), row.get("owner")) for row in verification
                if isinstance(row, dict) and row.get("arrival_mode") == "formal"
                and row.get("target_observation")}
    for page, unit in owners.items():
        layouts = unit.get("page_ui_contract", {}).get("form_layout_states")
        if not layouts or unit.get("required") is False:
            continue
        states = {row["state_id"]: row for row in unit["required_states"]}
        if states.keys() != layouts.keys():
            raise ValueError(f"{page}: Form must account for every selected native state")
        for state, layout in layouts.items():
            if layout.get("layer", "active") not in ("active", "background"):
                raise ValueError(f"{page}/{state}: invalid approved Form layer")
            if ((page, state, unit["unit_id"]) not in approved or states[state].get("region_px") is not None
                    or (states[state].get("evidence_state_id") or state) != (layout.get("observation_state") or state)):
                raise ValueError(f"{page}/{state}: Form requires its approved same-state full viewport")


def _validate_native_refs(source_root: Path, refs: Any, unit_id: Any, cache: dict[Path, str | None],
                          *, state_id: Any = None, asset_manifests: set[str] | None = None) -> list[dict[str, Any]]:
    location = {"unit_id": unit_id}
    if state_id is not None:
        location["state_id"] = state_id
    if not isinstance(refs, list):
        return [{"code": "SOURCE_REF_INVALID", **location}]
    errors = []
    for ref in refs:
        if not isinstance(ref, dict) or not isinstance(ref.get("file"), str):
            continue
        file = Path(ref["file"])
        if (file.suffix.lower() not in {".swift", ".m", ".mm", ".h", ".hpp", ".storyboard", ".xib"}
                and ref["file"] not in (asset_manifests or ())):
            continue
        path = (source_root / file).resolve()
        expected = str(ref.get("sha256", "")).removeprefix("sha256:")
        if file.is_absolute() or not path.is_relative_to(source_root):
            code = "NATIVE_SOURCE_REF_OUTSIDE_ROOT"
        elif not re.fullmatch(r"[a-f0-9]{64}", expected):
            code = "NATIVE_SOURCE_REF_DIGEST_MISSING"
        else:
            if path not in cache:
                try:
                    cache[path] = digest(path.read_bytes())
                except OSError:
                    cache[path] = None
            if cache[path] is None:
                code = "NATIVE_SOURCE_REF_UNREADABLE"
            elif cache[path] != expected:
                code = "NATIVE_SOURCE_REF_DIGEST_MISMATCH"
            else:
                continue
        errors.append({"code": code, "file": file.as_posix(), **location})
    return errors


def validate_tab_integrations(root: Path, inventory: dict[str, Any]) -> list[dict[str, Any]]:
    source_root = evidence_source_root(root)
    try:
        evidence = read(evidence_path(root)) if evidence_path(root).is_file() else {}
        selected = _selected_swift_sources(source_root, _build_selection(evidence))
        tabs = swiftui_tab_roots(source_root, views_from_evidence(root), selected)
    except ValueError as exc:
        return [{"code": "SWIFTUI_TYPE_AMBIGUOUS", "message": str(exc)}]
    by_component: dict[str, list[dict[str, Any]]] = {}
    for unit in inventory["units"]:
        component = unit.get("component")
        if unit.get("required", True) and isinstance(component, str):
            by_component.setdefault(component, []).append(unit)
    errors = []
    for child, anchors in tabs.items():
        matching = by_component.get(f"ios.{child}", [])
        if not matching and inventory.get("scope") != "full_ui":
            continue
        for anchor in anchors:
            hosts = by_component.get(f'ios.{anchor["host"]}', [])
            host_outputs = {unit["output"]["file"]: unit["output"].get("symbol") for unit in hosts}
            if not any(tab_slot_matches(unit, anchor["source_ref"], host_outputs) for unit in matching):
                errors.append({"code": "SWIFTUI_TAB_HOST_SLOT_MISSING", "child": child, **anchor})
    return errors


def tab_slot_matches(unit: dict, source: dict, host_outputs: dict) -> bool:
    integration = unit.get("integration")
    slots = integration if isinstance(integration, list) else [integration]
    for slot in slots:
        if (not isinstance(slot, dict) or slot.get("source_ref") != source or slot.get("mount")
                or slot.get("child_symbol") != unit["output"].get("symbol")):
            continue
        host_file, builder = slot.get("host_file"), slot.get("host_builder")
        if not isinstance(host_file, str) or not isinstance(builder, str):
            continue
        owner, _, name = builder.rpartition(".")
        if name and host_outputs.get(host_file) and (owner or slot.get("host_symbol")) == host_outputs[host_file]:
            return True
    return False


def validate_modal_integrations(root: Path, source_root: Path, units: list) -> list[dict[str, Any]]:
    by_component: dict[str, list[dict]] = {}
    for unit in units:
        if not isinstance(unit, dict) or not unit.get("required", True):
            continue
        component = unit.get("component")
        if isinstance(component, str) and component.startswith("ios."):
            by_component.setdefault(component.removeprefix("ios."), []).append(unit)
    if not by_component:
        return []

    views = views_from_evidence(root)
    indexed = {key: view for key, view in _view_types(views).values()}
    errors = []
    for key, view in indexed.items():
        if key == view["view_name"]:
            continue
        expected = {"file": view["file_path"], "line": view["declaration_line"]}
        entries = by_component.get(key, [])
        if entries and any(
            isinstance(ref, dict) and all(ref.get(field) == value for field, value in expected.items())
            for unit in entries if isinstance(unit.get("source_refs"), list) for ref in unit["source_refs"]
        ):
            continue
        if entries or view["view_name"] in by_component:
            raise ValueError(f"SwiftUI component {key} requires its declaration anchor {expected}")
    for component, entries in by_component.items():
        if component in indexed:
            continue
        candidates = set()
        for unit in entries:
            refs = unit.get("source_refs")
            if not isinstance(refs, list):
                continue
            file = next((ref["file"] for ref in refs if isinstance(ref, dict)
                         and isinstance(ref.get("file"), str) and ref["file"].endswith(".swift")), None)
            if file:
                candidates.add(file)
        if len(candidates) == 1:
            views.append({"view_name": component, "file_path": candidates.pop()})
    evidence = read(evidence_path(root)) if evidence_path(root).is_file() else {}
    selected = _selected_swift_sources(source_root, _build_selection(evidence))
    for child, anchors in swiftui_modal_hosts(source_root, views, selected).items():
        for anchor in anchors:
            outputs = []
            for host in by_component.get(anchor["host"], []):
                output = host.get("output")
                if isinstance(output, dict) and output.get("file") and output.get("symbol"):
                    outputs.append((output["file"], output["symbol"]))
            if not outputs:
                # A SwiftUI App or a custom shared host can be resolved in
                # source without a separately declared Harmony delivery unit.
                continue
            matching = by_component.get(child, [])
            if matching and not any(_modal_slot_matches(unit, anchor, outputs) for unit in matching):
                errors.append({
                    "code": "SWIFTUI_MODAL_HOST_SLOT_MISSING",
                    "unit_id": matching[0].get("unit_id"),
                    "child": child,
                    **anchor,
                    "host_outputs": [{"file": file, "symbol": symbol} for file, symbol in outputs],
                    "message": f"Bind {child} to the {anchor['mount']} content builder on "
                               f"{anchor['host']} using the exact SwiftUI modifier source_ref.",
                })
    return errors


def _modal_slot_matches(unit: dict, anchor: dict, outputs: list[tuple[str, str]]) -> bool:
    configured = unit.get("integration")
    slots = configured if isinstance(configured, list) else [configured]
    output = unit.get("output")
    child = output.get("symbol") if isinstance(output, dict) else None
    for slot in slots:
        if (not isinstance(slot, dict) or not child or slot.get("child_symbol") != child
                or slot.get("mount") != anchor["mount"] or slot.get("source_ref") != anchor["source_ref"]):
            continue
        builder = slot.get("host_builder")
        if isinstance(builder, str):
            owner, _, name = builder.rpartition(".")
            if name and (slot.get("host_file"), owner or slot.get("host_symbol")) in outputs:
                return True
    return False


def approve(project_root: str | Path, inventory: dict[str, Any], confirmation_ref: str, *,
            require_runtime_plan: bool = False) -> dict[str, Any]:
    result = validate(project_root, inventory, require_runtime_plan=require_runtime_plan)
    if result["validation"]["errors"]:
        raise ValueError("cannot approve invalid UI delivery inventory: " +
                         json.dumps(result["validation"]["errors"], ensure_ascii=False))
    tab_errors = validate_tab_integrations(Path(project_root).resolve(), inventory)
    if tab_errors:
        raise ValueError(json.dumps(tab_errors, ensure_ascii=False))
    if not confirmation_ref or not confirmation_ref.strip():
        raise ValueError("confirmation_ref is required for approval")
    result["status"] = "approved"
    result["approval"] = {"confirmation_ref": confirmation_ref, "scope": result.get("scope", "full_ui")}
    return result


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    left = {u.get("unit_id"): u for u in before.get("units", []) if isinstance(u, dict)}
    right = {u.get("unit_id"): u for u in after.get("units", []) if isinstance(u, dict)}
    return {"schema_version": 1, "added": sorted(set(right) - set(left)), "removed": sorted(set(left) - set(right)), "changed": sorted(k for k in set(left) & set(right) if left[k] != right[k])}


def _formal_scope(inventory: dict[str, Any]) -> dict[tuple[str, str], str]:
    """Read formal bindings using the source component identity across plans."""
    if inventory.get("schema_version") != 2:
        raise ValueError("formal scope comparison requires schema-2 inventories")
    owners = {}
    for unit in inventory["units"]:
        if not unit.get("required", True):
            continue
        for state in unit["required_states"]:
            if state.get("arrival_mode") != "formal":
                continue
            owners[(unit["unit_id"], unit["page_id"], state["state_id"])] = unit.get("component")
    scope = {}
    seen_ids = set()
    for row in inventory["verification_states"]:
        binding = (row.get("owner"), row.get("page_id"), row.get("state_id"))
        if binding not in owners or row.get("arrival_mode", "formal") != "formal":
            continue
        component = owners[binding]
        pair_id = row.get("verification_id")
        if not isinstance(pair_id, str) or not pair_id or pair_id in seen_ids:
            raise ValueError(f"missing or ambiguous formal verification ID: {pair_id}")
        seen_ids.add(pair_id)
        if not isinstance(component, str) or not component:
            raise ValueError(f"formal state lacks a source component: {binding[1:]}")
        state = (component, binding[2])
        if state in scope:
            raise ValueError(f"ambiguous formal scope binding: {component}/{state[1]}")
        scope[state] = binding[1]
    return scope


def compare_formal_scope(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    if before.get("status") != "approved" or not before.get("approval"):
        raise ValueError("formal scope comparison requires the previous approved inventory")
    previous = _formal_scope(before)
    if not previous:
        raise ValueError("previous approval does not contain formal verification states")
    current = _formal_scope(after)
    missing = sorted(previous.keys() - current.keys())
    return {
        "schema_version": 1, "status": "INCOMPLETE" if missing else "PASS",
        "approved_count": len(previous), "retained_count": len(previous.keys() & current.keys()),
        "missing": [{"component": component, "state_id": state, "previous_page_id": previous[(component, state)]}
                    for component, state in missing],
        "additional": [{"component": component, "state_id": state, "page_id": current[(component, state)]}
                       for component, state in sorted(current.keys() - previous.keys())],
    }


def _configured_formal_scope(root: Path, inventory: dict[str, Any]) -> dict[str, Any] | None:
    config = root / ".migbot/config.json"
    if not config.is_file():
        return None
    approval = read(config).get("prior_ui_approval")
    if approval is None:
        return None
    if not isinstance(approval, dict) or not isinstance(approval.get("path"), str):
        raise ValueError("prior_ui_approval requires a project-relative path and SHA-256")
    relative = Path(approval["path"])
    source = (root / relative).resolve()
    if relative.is_absolute() or not source.is_relative_to(root):
        raise ValueError("prior_ui_approval must stay inside the project")
    raw = source.read_bytes()
    fingerprint = digest(raw)
    if fingerprint != approval.get("sha256"):
        raise ValueError("prior_ui_approval SHA-256 changed")
    return {**compare_formal_scope(json.loads(raw), inventory),
            "before_path": relative.as_posix(), "before_sha256": fingerprint}


def add_visual_pairs(inventory: dict) -> dict:
    """Fill missing page/state pairs in a draft without changing declared journeys."""
    if inventory.get("schema_version") != 2 or inventory.get("status") != "draft":
        raise ValueError("visual pair generation requires a schema-2 draft")
    rows = inventory.get("verification_states", [])
    units = inventory.get("units")
    if not isinstance(rows, list) or not isinstance(units, list):
        raise ValueError("expected units and verification_states arrays")
    journeys = inventory.get("behavior_journeys", [])
    if not isinstance(journeys, list):
        raise ValueError("expected behavior_journeys array")
    journeys = list(journeys)
    pairs = []
    ids, covered = set(), set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid verification state")
        keys = [row.get(k) for k in ("verification_id", "owner", "page_id", "state_id")]
        if not any(keys[:2]) and all(isinstance(value, str) and value for value in keys[2:]) and (
                row.get("source_test") or row.get("description")):
            if row not in journeys:
                journeys.append(row)
            continue
        if not all(isinstance(value, str) and value for value in keys) or keys[0] in ids:
            raise ValueError("invalid or duplicate visual pair")
        ids.add(keys[0])
        covered.add((keys[2], keys[3]))
        pairs.append(row)
    candidates = {}
    for unit in units:
        if not isinstance(unit, dict):
            raise ValueError("invalid delivery unit")
        if unit.get("required") is False:
            continue
        page, owner = unit.get("page_id"), unit.get("unit_id")
        states = unit.get("required_states")
        if not isinstance(states, list) or not states:
            raise ValueError("required unit must declare states")
        for state in states:
            if not isinstance(state, dict):
                raise ValueError("invalid required state")
            state_id = state.get("state_id")
            if not all(isinstance(value, str) and value for value in (owner, page, state_id)):
                raise ValueError("visual pair requires stable unit, page and state IDs")
            candidates.setdefault((page, state_id), []).append((owner, state))
    for row in pairs:
        key = (row["page_id"], row["state_id"])
        if not any(owner == row["owner"] for owner, _ in candidates.get(key, [])):
            raise ValueError(f"visual pair does not bind a required owner: {row['verification_id']}")
    for page, state_id in sorted(candidates.keys() - covered):
        choices = candidates[(page, state_id)]
        if len(choices) != 1:
            raise ValueError(f"explicit visual owner required for {page}/{state_id}")
        owner, state = choices[0]
        pair_id = "visual-" + digest(json.dumps([page, state_id]).encode())[:16]
        if pair_id in ids:
            raise ValueError(f"visual pair ID already exists: {pair_id}")
        ids.add(pair_id)
        pairs.append({"verification_id": pair_id, "owner": owner, "page_id": page, "state_id": state_id,
                      "arrival_mode": state.get("arrival_mode", "preview")})
    result = {**inventory, "verification_states": pairs}
    if journeys:
        result["behavior_journeys"] = journeys
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("draft", "pair-states", "validate", "approve", "diff",
                                            "compare-formal-scope"))
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--inventory")
    parser.add_argument("--confirmation-ref")
    parser.add_argument("--require-runtime-plan", action="store_true")
    parser.add_argument("--receipt-only", action="store_true", help="validate writes a digest-bound receipt without inventory units")
    parser.add_argument("--validation-receipt", help="approve checks the receipt for this exact candidate before revalidation")
    parser.add_argument("--before")
    parser.add_argument("--after")
    args = parser.parse_args(argv)
    if args.receipt_only and args.command != "validate":
        parser.error("--receipt-only requires validate")
    if args.validation_receipt and args.command != "approve":
        parser.error("--validation-receipt requires approve")
    try:
        if args.command == "draft":
            result = draft(args.project_root, args.out)
        elif args.command == "pair-states":
            if not args.inventory:
                raise ValueError("--inventory is required")
            root = Path(args.project_root).resolve()
            candidate, output = (Path(value).resolve() for value in (args.inventory, args.out))
            if any(root not in path.parents for path in (candidate, output)):
                raise ValueError("draft and paired output must stay inside the project")
            if output.is_file() and read(output).get("status") == "approved":
                raise ValueError("pair-states cannot overwrite an approved inventory")
            result = add_visual_pairs(read(candidate))
            write(output, result)
        elif args.command in {"validate", "approve"}:
            if not args.inventory:
                raise ValueError("--inventory is required")
            candidate = Path(args.inventory)
            output = Path(args.out)
            in_place = output.resolve() == candidate.resolve()
            if args.receipt_only and in_place:
                raise ValueError("validation receipt must use a separate output file")
            raw = candidate.read_bytes()
            inventory = json.loads(raw)
            if not isinstance(inventory, dict):
                raise ValueError(f"expected JSON object: {args.inventory}")
            if args.command == "validate":
                result = validate(args.project_root, inventory, require_runtime_plan=args.require_runtime_plan,
                                  existing_approval=args.receipt_only)
                if args.receipt_only:
                    if not result["validation"]["errors"]:
                        result["validation"]["errors"].extend(validate_tab_integrations(
                            Path(args.project_root).resolve(), inventory))
                        if result["validation"]["errors"]:
                            result["status"] = "invalid"
                    result = {"schema_version": 1, "kind": "ui-delivery-validation", "status": result["status"],
                              "inventory_sha256": digest(raw), "validation": result["validation"]}
            else:
                raw_receipt = None
                if args.validation_receipt:
                    receipt_path = Path(args.validation_receipt)
                    if receipt_path.resolve() == output.resolve():
                        raise ValueError("approval output cannot overwrite its validation receipt")
                    raw_receipt = receipt_path.read_bytes()
                    receipt = json.loads(raw_receipt)
                    if not isinstance(receipt, dict) or (receipt.get("schema_version"), receipt.get("kind"), receipt.get("status"),
                            receipt.get("inventory_sha256")) != (1, "ui-delivery-validation", "validated", digest(raw)):
                        raise ValueError("validation receipt does not cover the current UI delivery inventory")
                result = approve(args.project_root, inventory, args.confirmation_ref or "",
                                 require_runtime_plan=args.require_runtime_plan)
                if in_place and raw_receipt is not None:
                    result["approval"]["candidate_sha256"] = digest(raw)
                    result["approval"]["validation_receipt_sha256"] = digest(raw_receipt)
            write(output, result)
        else:
            if not args.before or not args.after:
                raise ValueError("--before and --after are required")
            before, after = (Path(value) for value in (args.before, args.after))
            if args.command == "compare-formal-scope":
                if Path(args.out).resolve() in {before.resolve(), after.resolve()}:
                    raise ValueError("formal scope comparison output must be separate from the inventories")
                before_raw, after_raw = before.read_bytes(), after.read_bytes()
                result = compare_formal_scope(json.loads(before_raw), json.loads(after_raw))
                result.update(before_sha256=digest(before_raw), after_sha256=digest(after_raw))
            else:
                result = diff(read(before), read(after))
            write(Path(args.out), result)
    except (OSError, ValueError, ImportError, KeyError, TypeError, AttributeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.command == "draft":
        print(json.dumps({"output": args.out, "units": len(result.get("units", [])), "status": result.get("status")}, ensure_ascii=False))
    else:
        print(json.dumps({"output": args.out, "status": result.get("status")}, ensure_ascii=False))
    if args.command == "validate" and (args.receipt_only or args.require_runtime_plan) and result["status"] != "validated":
        return 2
    if args.command == "compare-formal-scope" and result["status"] != "PASS":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
