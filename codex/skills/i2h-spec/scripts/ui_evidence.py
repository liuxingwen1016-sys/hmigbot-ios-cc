#!/usr/bin/env python3
"""Build deterministic iOS UI and resource evidence for the i2h pipeline.

The iOS pipeline cannot use Android's ``view.xml``/UIAutomator facts.  This
script is the static replacement: it records the source anchors, SwiftUI/UIKit
surface, asset variants, localization entries and code-to-resource references
that the LLM and downstream stages must consume.  It deliberately does not
invent runtime values.  A simulator capture, when available, is an additional
sidecar handled by :mod:`runtime_view`.

The script uses only the Python standard library so it remains executable from
Codex's copied ``.agents/skills`` tree on a clean machine.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable

try:
    from ios_declaration_scope import SwiftSource
    from ios_home_screen_shortcuts import source_quick_actions
    from ios_objc_ui import IB_SUFFIXES, input_paths as objc_input_paths
    from ios_fonts import scan_fonts
    from ios_localizations import scan_localizations
    from ios_persistence import model_input_files
    from ios_style_triggers import detect as detect_style_triggers
    from ios_theme import scan_themes
    from source_index import build_index, classify_view_surface, scoped_view_declarations, swift_system_symbol_facts, view_ui_obligations
except ImportError:  # pragma: no cover - package/installed-tree fallback
    from .ios_declaration_scope import SwiftSource  # type: ignore
    from .ios_home_screen_shortcuts import source_quick_actions
    from .ios_objc_ui import IB_SUFFIXES, input_paths as objc_input_paths
    from .ios_fonts import scan_fonts  # type: ignore
    from .ios_localizations import scan_localizations  # type: ignore
    from .ios_persistence import model_input_files  # type: ignore
    from .ios_style_triggers import detect as detect_style_triggers  # type: ignore
    from .ios_theme import scan_themes  # type: ignore
    from .source_index import build_index, classify_view_surface, scoped_view_declarations, swift_system_symbol_facts, view_ui_obligations  # type: ignore

try:
    from ui_obligations import parse_ui_obligations
except ImportError:  # pragma: no cover - package/installed-tree fallback
    from .ui_obligations import parse_ui_obligations  # type: ignore


TOOL_VERSION = "i2h-ui-evidence/1.10"
SCHEMA_VERSION = 1


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def source_digest(root: Path, files: Iterable[Path], *, resource_hashes: dict[Path, str] | None = None) -> str:
    """Hash path + content, making evidence invalid when an input changes."""
    digest = hashlib.sha256()
    remaining = {path.resolve(): checksum for path, checksum in (resource_hashes or {}).items()}
    for path in sorted({p.resolve() for p in files if p.is_file()}, key=lambda p: p.as_posix()):
        try:
            rel = relative(path, root)
        except ValueError:
            rel = path.as_posix()
        raw = path.read_bytes()
        expected = remaining.pop(path, None)
        if expected is not None and sha256_bytes(raw) != expected:
            raise ValueError(f"resource changed during evidence scan: {rel}")
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(raw)
        digest.update(b"\0")
    if remaining:
        raise ValueError(f"resource disappeared during evidence scan: {next(iter(remaining))}")
    return digest.hexdigest()


def line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def detect_views(path: Path, root: Path, selected_text: str | None = None) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    source_hash = sha256_bytes(text.encode("utf-8"))
    if selected_text is not None:
        text = selected_text
    source = SwiftSource(text)
    result = []
    known_components = (
        "VStack", "HStack", "ZStack", "List", "ScrollView", "LazyVStack", "LazyHStack",
        "NavigationStack", "NavigationView", "NavigationLink", "TabView", "Form", "Group",
        "Button", "TextField", "SecureField", "Picker", "Toggle", "DatePicker", "Image",
        "Sheet", "Alert", "UICollectionView", "UITableView", "UIScrollView", "UIButton",
        "UILabel", "UIImageView", "UITextField", "UIStackView",
    )
    for declaration, bases, kind in scoped_view_declarations(source):
        class_name = declaration["name"]
        owned_code = source.owned_text(declaration, code=True)
        components = [name for name in known_components if re.search(r"\b" + re.escape(name) + r"\b", owned_code)]
        interactions = []
        interaction_patterns = {
            "navigation": r"\bNavigation(Link|Stack|View)\b",
            "button": r"\bButton\b|\.onTapGesture\s*\(",
            "input": r"\b(TextField|SecureField|Picker|Toggle|DatePicker)\b",
            "sheet": r"\.(sheet|fullScreenCover)\s*\(",
            "alert": r"\.alert\s*\(",
            "list": r"\b(List|ForEach|UICollectionView|UITableView)\b",
        }
        for interaction, pattern in interaction_patterns.items():
            for match in re.finditer(pattern, owned_code):
                interactions.append({"type": interaction, "evidence": "source pattern",
                                     "line": line_number(text, match.start())})
        properties = [row for row in source.properties(declaration) if row["name"] is not None]
        start_line, end_line = declaration["line"], declaration["end_line"]
        depth, maximum_depth = 0, 0
        for brace in re.finditer(r"[{}]", owned_code):
            depth += 1 if brace[0] == "{" else -1
            maximum_depth = max(maximum_depth, depth)
        result.append({
            "view_name": class_name,
            "qualified_name": declaration["qualified_name"],
            "type": kind,
            "bases": bases,
            "file_path": relative(path, root),
            "line_count": end_line - start_line + 1 if end_line is not None else 0,
            "declaration_line": start_line,
            "declaration_end_line": end_line,
            "body_line": source.body_line(declaration),
            "properties": properties,
            "has_state": bool(properties),
            "state_count": len(properties),
            "ui_structure": {
                "key_components": components,
                "container": components[0] if components else None,
                "depth_estimate": maximum_depth,
            },
            "interactions": interactions,
            "ui_obligations": view_ui_obligations(source.owned_text(declaration), line_offset=0),
            "surface": classify_view_surface(class_name, bases, relative(path, root), owned_code),
            "confidence": "high" if end_line is not None else "low",
            "source_sha256": source_hash,
            "scoped_diagnostics": source.scope_diagnostics(declaration),
        })
    return result


def swift_code_references(file: str, text: str) -> list[dict[str, Any]]:
    patterns = {
        "image": r'\bImage\s*\(\s*"([^"]+)"|UIImage\s*\(named:\s*"([^"]+)"',
        "color": r'\bColor\s*\(\s*"([^"]+)"',
        "localization": r'\bNSLocalizedString\s*\(\s*"([^"]+)"',
    }
    results = [
        {"kind": kind, "name": next(filter(None, match.groups())), "file": file,
         "line": line_number(text, match.start())}
        for kind, pattern in patterns.items() for match in re.finditer(pattern, text)
    ]
    results.extend({**symbol, "file": file} for symbol in swift_system_symbol_facts(text))
    return results


def file_entry(path: Path, root: Path, **extra: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"path": relative(path, root), "exists": path.is_file()}
    if path.is_file():
        entry["size_bytes"] = path.stat().st_size
        entry["sha256"] = sha256_file(path)
    entry.update(extra)
    return entry


def parse_catalog(catalog: Path, root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"name": catalog.stem, "path": relative(catalog, root), "images": [], "colors": [], "app_icons": [], "data": [], "symbols": [], "warnings": []}
    for suffix, key in (("*.imageset", "images"), ("*.colorset", "colors"), ("*.appiconset", "app_icons"), ("*.dataset", "data"), ("*.symbolset", "symbols")):
        for asset in sorted(catalog.rglob(suffix)):
            contents = asset / "Contents.json"
            payload = read_json(contents)
            item: dict[str, Any] = {"name": asset.stem, "path": relative(asset, root), "contents_sha256": sha256_file(contents) if contents.is_file() else None}
            if not contents.is_file():
                result["warnings"].append({"type": "missing-contents", "path": item["path"]})
            if key in ("images", "app_icons"):
                item["variants"] = []
                for variant in payload.get("images", []):
                    if not isinstance(variant, dict):
                        continue
                    filename = variant.get("filename")
                    variant_row = {k: variant.get(k) for k in ("idiom", "scale", "size", "role", "subtype", "appearances") if k in variant}
                    if filename:
                        variant_path = asset / filename
                        variant_row.update(file_entry(variant_path, root, filename=filename))
                    item["variants"].append(variant_row)
                item["missing_variants"] = [v.get("filename") for v in item["variants"] if v.get("filename") and not v.get("exists")]
            elif key == "colors":
                item["variants"] = []
                for variant in payload.get("colors", []):
                    if not isinstance(variant, dict):
                        continue
                    color = variant.get("color", {}) if isinstance(variant.get("color", {}), dict) else {}
                    item["variants"].append({"idiom": variant.get("idiom", "universal"), "appearances": variant.get("appearances", []), "color_space": color.get("color-space", "srgb"), "components": color.get("components", {})})
            else:
                item["payload"] = payload
            result[key].append(item)
    return result


def scan_resources(root: Path) -> tuple[dict[str, Any], list[Path]]:
    excluded_parts = {".git", ".i2h", ".migbot", "spec", "build", "DerivedData"}
    def eligible(path: Path) -> bool:
        return excluded_parts.isdisjoint(path.relative_to(root).parts)

    catalogs = [parse_catalog(path, root) for path in sorted(root.rglob("*.xcassets")) if eligible(path)]
    source_files = sorted(
        path
        for pattern in ("*.swift", "*.m", "*.mm", "*.h")
        for path in root.rglob(pattern)
        if path.is_file() and eligible(path) and "Tests" not in path.parts and "Test" not in path.name
    )
    interface_builder = [path for path in objc_input_paths(root) if path.suffix in IB_SUFFIXES]
    input_files: list[Path] = [*source_files, *interface_builder]
    input_files += [p for p in root.rglob("*.json") if eligible(p)]
    input_files.extend(model_input_files(root))
    localization = scan_localizations(root, eligible)
    fonts = scan_fonts(root, eligible)
    swift_sources = {path for path in source_files if path.suffix == '.swift'}
    themes = scan_themes(root, swift_sources.__contains__)
    input_files.extend(root / row['file'] for row in localization['sources'])
    input_files.extend(root / row['path'] for row in fonts['fonts'])
    input_files.extend(path for path in root.rglob('Info.plist') if path.is_file() and eligible(path))
    references: list[dict[str, Any]] = []
    for path in root.rglob("*.swift"):
        if not eligible(path) or "Tests" in path.parts or "Test" in path.name:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if rows := swift_code_references(relative(path, root), text):
            input_files.append(path)
            references.extend(rows)
    all_assets = [p for p in root.rglob("*") if eligible(p) and p.is_file() and (p.suffix.lower() in {".png", ".jpg", ".jpeg", ".pdf", ".svg", ".gif", ".webp"})]
    input_files += all_assets
    inventory = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "project_root": str(root),
        "catalogs": catalogs,
        "source_files": [file_entry(path, root) for path in source_files],
        **({"interface_builder": [file_entry(path, root) for path in interface_builder]} if interface_builder else {}),
        "localizations": localization['localizations'],
        "localization_entries": localization['entries'],
        "localization_sources": localization['sources'],
        "fonts": fonts['fonts'],
        "font_registrations": fonts['registrations'],
        "themes": themes['themes'],
        "diagnostics": localization['diagnostics'],
        "code_references": references,
        "standalone_assets": [file_entry(path, root) for path in sorted(all_assets)],
        "summary": {
            "catalog_count": len(catalogs),
            "images": sum(len(c["images"]) for c in catalogs),
            "colors": sum(len(c["colors"]) for c in catalogs),
            "app_icons": sum(len(c["app_icons"]) for c in catalogs),
            "localization_languages": len(localization['localizations']),
            "localization_entry_count": len(localization['entries']),
            "localization_source_count": len(localization['sources']),
            "font_count": fonts['total_count'],
            "font_resolved_count": fonts['resolved_count'],
            "theme_file_count": themes['summary']['theme_file_count'],
            "theme_color_count": themes['summary']['color_count'],
            "theme_spacing_count": themes['summary']['spacing_count'],
            "theme_font_count": themes['summary']['font_count'],
            "code_reference_count": len(references),
            "source_file_count": len(source_files),
        },
    }
    return inventory, input_files


def build_res_index(inventory: dict[str, Any], views: list[dict[str, Any]], target_hash: str, runtime_required: bool = False) -> dict[str, dict[str, Any]]:
    metadata = {"schema_version": 1, "tool_version": TOOL_VERSION, "target_input_sha256": target_hash}
    values: list[dict[str, Any]] = []
    drawables: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    tokens: list[dict[str, Any]] = []
    refs = inventory.get("code_references", [])
    page_by_file = {view["file_path"]: "page_%04d_%s" % (index, view["view_name"]) for index, view in enumerate(views, 1) if view.get("surface") == "screen"}
    refs_by_name: dict[str, list[dict[str, Any]]] = {}
    for ref in refs:
        refs_by_name.setdefault(ref["name"], []).append(ref)
    for catalog in inventory.get("catalogs", []):
        for color in catalog.get("colors", []):
            resource_id = "color/" + color["name"]
            values.append({"key": color["name"], "resource_id": resource_id, "type": "color", "name": color["name"], "config": {"variants": color.get("variants", [])}, "source": {"file": color["path"], "sha256": color.get("contents_sha256")}, "tier": "T1"})
            token_refs = refs_by_name.get(color["name"], [])
            tokens.append({"token_id": "ios-color-" + color["name"], "resource_id": resource_id, "role": "color", "value": {"variants": color.get("variants", [])}, "status": "resolved", "pages": sorted({page_by_file.get(ref["file"]) for ref in token_refs if page_by_file.get(ref["file"])}), "source": {"file": color["path"]}})
        for image in catalog.get("images", []) + catalog.get("app_icons", []):
            resource_id = "drawable/" + image["name"]
            drawables[resource_id] = {"kind": "image", "name": image["name"], "variants": image.get("variants", []), "source": {"file": image["path"], "sha256": image.get("contents_sha256")}}
    localization_sources = {row['file']: row['sha256'] for row in inventory.get('localization_sources', [])}
    for language, files in inventory.get("localizations", {}).items():
        for file_path, entries in files.items():
            for key, value in entries.items():
                source = {"file": file_path}
                if file_path in localization_sources:
                    source['sha256'] = localization_sources[file_path]
                values.append({"key": key, "resource_id": "string/" + key, "type": "string", "name": key, "config": {"locale": language, "value": value}, "source": source, "tier": "T1"})
    scoped_strings = {}
    for entry in inventory.get('localization_entries', []):
        scoped_strings.setdefault((entry['locale'], entry['key']), set()).add(entry['source']['file'])
    ambiguous_strings = {}
    for (_, key), sources in scoped_strings.items():
        if len(sources) > 1:
            ambiguous_strings.setdefault(key, set()).update(sources)
    resolved_names = {row['name'] for row in drawables.values()} | {row['name'] for row in values}
    for name, rows in refs_by_name.items():
        ambiguous = name in ambiguous_strings and any(row['kind'] == 'localization' for row in rows)
        resolved = name in resolved_names and not ambiguous
        usage[name] = {'references': rows, 'resolved': resolved, 'disposition': 'resolved' if resolved else 'unresolved'}
        if ambiguous:
            usage[name].update(reason='ambiguous_localization_source', candidate_sources=sorted(ambiguous_strings[name]))
    usage_payload = {**metadata, "resources": usage}
    resource_facts = {key: inventory.get(key, []) for key in ('localization_entries', 'localization_sources',
                    'fonts', 'font_registrations')}
    return {"values": {**metadata, "resources": values, **resource_facts},
            "drawables": {**metadata, "resources": drawables}, "usage": usage_payload,
            "design-tokens": {**metadata, "tokens": tokens, "themes": inventory.get('themes', [])},
            "handoff": {**metadata, "source": "ios-static-evidence", "runtime_required": runtime_required,
                        "unresolved": [name for name, row in usage.items() if row["disposition"] == "unresolved"]}}


def run(
    project_root: str,
    output: str,
    res_index: str | None = None,
    runtime_required: bool = False,
    source_index_output: str | None = None,
    source_index_force: bool = False,
    compiled_file_list: str | None = None,
    compiled_build_log: str | None = None,
    compiled_source_root: str | None = None,
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"iOS project directory not found: {project_root}")
    if compiled_source_root and (not compiled_file_list or not compiled_build_log):
        raise ValueError("--compiled-source-root requires --compiled-file-list and --compiled-build-log")
    inventory, inputs = scan_resources(root)
    inventory["system_surface_discovery"] = 2
    if quick_actions := source_quick_actions(root, inputs):
        inventory["home_screen_quick_actions"] = quick_actions
    resource_hashes = {root / row[field]: row['sha256'] for key, field in (
        ('localization_sources', 'file'), ('fonts', 'path'), ('font_registrations', 'source'), ('themes', 'path'))
        for row in inventory[key]}
    target_hash = source_digest(root, inputs, resource_hashes=resource_hashes)
    membership, swift_sources = None, None
    if compiled_file_list or compiled_build_log:
        if not compiled_file_list or not compiled_build_log:
            raise ValueError("compiler membership needs both the file list and the successful build log")
        from source_build_membership import collect
        from swift_build_views import projections, selected_source

        membership = collect(root, Path(compiled_file_list).expanduser(),
                             Path(compiled_build_log).expanduser(), target_hash,
                             compiled_source_root=Path(compiled_source_root).expanduser() if compiled_source_root else None)
        membership["swift_branch_projection"] = projections(root, membership)
        swift_sources = {
            file: selected_source((root / file).read_bytes(), projection)
            for file, projection in membership["swift_branch_projection"].items()
        }
        membership["unselected_swift_files"] = sorted({
            relative(path, root) for path in sorted(root.rglob("*.swift"))
            if path.resolve().is_relative_to(root) and not {".git", ".i2h", ".migbot", "spec", "Tests"}.intersection(path.relative_to(root).parts)
        }.difference(swift_sources))
        inventory["source_build_membership"] = membership
        inventory["code_references"] = [reference for file, text in swift_sources.items()
                                        for reference in swift_code_references(file, text)]
    from component_choices import discover as discover_replacements
    selected_members = (set(membership["swift_source_files"]) | set(membership["clang_source_files"])) if membership else None
    if replacements := discover_replacements(root, inventory["source_files"],
                                             swift_sources=swift_sources, members=selected_members):
        inventory["replacement_components"] = replacements
    views = []
    if swift_sources is None:
        for swift in sorted(root.rglob("*.swift")):
            if "Tests" not in swift.parts and "Test" not in swift.name:
                views.extend(detect_views(swift, root))
    else:
        for file, text in swift_sources.items():
            views.extend(detect_views(root / file, root, text))
    output_path = Path(output).expanduser().resolve()
    index_path = Path(source_index_output).expanduser().resolve() if source_index_output else output_path.parent / "cache/source-index.json"
    source_index = build_index(
        root,
        index_path,
        source_tree_hash=target_hash,
        skill_root=Path(__file__).resolve().parents[1],
        force=source_index_force,
        swift_sources=swift_sources,
        compiler_selection=membership,
    )
    objc_views = source_index.get("uikit_views", [])
    views.extend(objc_views)
    unbound_scenes = [item["interface_builder"] for item in source_index.get("objc_files", [])
                      if "interface_builder" in item]
    if unbound_scenes:
        inventory["unresolved_interface_builder"] = unbound_scenes
    pages = [view for view in views if view.get("surface") == "screen"]
    components = [view for view in views if view.get("surface") != "screen"]
    inventory["code_references"].extend(
        {**reference, "file": entry["path"]}
        for entry in source_index["swift_files"] for reference in entry["resources"]
        if reference.get("origin") == "swiftui_asset_icon"
    )
    inventory["summary"]["code_reference_count"] = len(inventory["code_references"])
    indexed_obligations = {
        (row["file_path"], row["qualified_name"], row["declaration_line"]): row["ui_obligations"]
        for row in (*source_index["pages"], *source_index["components"])
    }
    style = detect_style_triggers(root, swift_files=[entry["path"] for entry in source_index["swift_files"]],
                                 objc_views=objc_views, swift_sources=swift_sources)
    style["target_input_sha256"] = target_hash
    members = set(membership["swift_source_files"]) | set(membership["clang_source_files"]) if membership else set()
    style_by_owner = {}
    for item in style["triggers"]:
        anchor = item["source_anchor"]
        identity = (anchor["path"], item["owner"]["symbol"], item["owner"]["declaration_line"])
        style_by_owner.setdefault(identity, []).append(item)
    for view in views:
        key = (view["file_path"], view["qualified_name"], view["declaration_line"])
        if key in indexed_obligations:
            view["ui_obligations"] = dict(indexed_obligations[key])
        if candidates := style_by_owner.get(key):
            view["ui_obligations"]["style_candidates"] = candidates
        if membership is not None:
            file = view["file_path"]
            view.setdefault("ui_obligations", {})["compiler_membership"] = {
                "status": "COMPILED_INPUT" if file in members else "UNCONFIRMED",
                "target": membership["target"], "architecture": membership["architecture"],
                "configuration_destination": membership["configuration_destination"],
                "build_sha256": membership["build_log"]["sha256"],
            }
            if branch := membership["swift_branch_projection"].get(file):
                view["ui_obligations"]["compiler_membership"]["swift_branches"] = branch
    inventory["target_input_sha256"] = target_hash
    inventory["source_index"] = {
        "path": str(index_path),
        "cache_key": source_index.get("cache_key"),
        "cache_hit": source_index.get("cache_hit", False),
        "source_tree_sha256": source_index.get("source_tree_sha256"),
    }
    inventory["views"] = views
    inventory["pages"] = pages
    inventory["components"] = components
    inventory["summary"]["view_count"] = len(views)
    inventory["summary"]["page_count"] = len(pages)
    inventory["summary"]["component_count"] = len(components)
    payload = {"schema_version": SCHEMA_VERSION, "tool_version": TOOL_VERSION, "target_input_sha256": target_hash, "project_root": str(root), "runtime_required": runtime_required, "views": views, "pages": pages, "components": components, "resources": inventory}
    payload["persistence"] = source_index["persistence"]
    atomic_json(output_path, payload)
    # Stable handoff consumed by execute/resource-facts.  Keep it separate
    # from the human-facing inventory so downstream scripts can verify the
    # exact source snapshot without parsing the large evidence document.
    receipt = {
        "schema_version": 1,
        "target_input_sha256": target_hash,
        "source": "ios-static-evidence",
        "runtime_required": runtime_required,
        "inventory": str(output_path),
    }
    spec_dir = output_path.parent.parent
    if output_path.parent.name == ".i2h" and spec_dir.name == "spec":
        style_path = spec_dir / "ref/ios-style-triggers.json"
        atomic_json(style_path, style)
        receipt["style_triggers_sha256"] = sha256_file(style_path)
    atomic_json(output_path.parent / "target-input.json", receipt)
    if res_index:
        index = build_res_index(inventory, pages, target_hash, runtime_required)
        destination = Path(res_index)
        for name, value in index.items():
            atomic_json(destination / (name + ".json"), value)
    return payload


def build_skeleton(payload: dict[str, Any]) -> dict[str, Any]:
    """Project skeleton consumed by the semantic Phase-A steps."""
    views = payload.get("pages") or [view for view in payload.get("views", []) if view.get("surface") == "screen"]
    components = payload.get("components") or [view for view in payload.get("views", []) if view.get("surface") != "screen"]
    resources = payload.get("resources", {})
    source_files = resources.get("source_files", [])
    swift_files = sorted(
        {
            row["path"]
            for row in source_files
            if isinstance(row, dict) and isinstance(row.get("path"), str) and Path(row["path"]).suffix == ".swift"
        }
    )
    if not swift_files:
        # Keep compatibility with evidence files produced by older installers.
        swift_files = sorted({view.get("file_path") for view in views if view.get("file_path")})
    swiftui_views = [
        {
            "class_name": view["view_name"],
            "file_path": view["file_path"],
            "line_count": view.get("line_count", 0),
            "has_state": view.get("has_state", False),
            "state_count": view.get("state_count", 0),
        }
        for view in views if view.get("type") == "SwiftUI View"
    ]
    uikit_viewcontrollers = [
        {
            "class_name": view["view_name"],
            "file_path": view["file_path"],
            "line_count": view.get("line_count", 0),
        }
        for view in views if view.get("type") != "SwiftUI View"
    ]
    catalogs = resources.get("catalogs", [])
    assets = [catalog.get("path") for catalog in catalogs if catalog.get("path")]
    root = Path(payload.get("project_root", ""))
    info_plists = sorted(
        path.relative_to(root).as_posix() for path in root.rglob("Info.plist") if path.is_file()
    ) if root.is_dir() else []
    return {
        "schema_version": 1,
        "project_name": Path(payload.get("project_root", "")).name,
        "target_input_sha256": payload.get("target_input_sha256"),
        "swift_files": swift_files,
        "swiftui_views": swiftui_views,
        "shared_components": [
            {
                "class_name": view["view_name"],
                "file_path": view["file_path"],
                "line_count": view.get("line_count", 0),
            }
            for view in components
        ],
        "uikit_viewcontrollers": uikit_viewcontrollers,
        "info_plist": info_plists[0] if info_plists else None,
        "assets": assets,
        "resource_sources": {
            key: [row[field] for row in resources.get(key, [])]
            for key, field in (('localization_sources', 'file'), ('fonts', 'path'),
                               ('font_registrations', 'source'), ('themes', 'path'))
        },
        "source_file_count": len(swift_files),
    }


RESOURCE_SECTIONS = ("catalogs", "source_files", "localizations", "localization_entries", "localization_sources",
                     "fonts", "font_registrations", "themes", "code_references", "standalone_assets")


def inventory_view(path: Path, view_name: str | None, section: str | None) -> dict[str, Any]:
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported UI evidence schema")
    resources = payload["resources"]
    views = payload["views"]
    result = {
        "inventory_sha256": sha256_bytes(raw),
        "target_input_sha256": payload["target_input_sha256"],
    }
    if section:
        result[section] = resources.get(section, {} if section == 'localizations' else [])
    elif view_name:
        matches = [view for view in views if view["view_name"] == view_name]
        if not matches:
            raise ValueError(f"view not found: {view_name}")
        result["views"] = matches
    else:
        result["summary"] = resources["summary"]
        result["resource_counts"] = {key: len(resources.get(key, [])) for key in RESOURCE_SECTIONS}
        fields = ("view_name", "file_path", "declaration_line", "surface")
        result["views"] = [{key: view[key] for key in fields if key in view} for view in views]
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_root", nargs="?", help="iOS project root to scan")
    parser.add_argument("--inventory-view", type=Path, help="print a read-only summary of an existing evidence JSON")
    selectors = parser.add_mutually_exclusive_group()
    selectors.add_argument("--view-name", help="expand exact view name matches from --inventory-view")
    selectors.add_argument("--resource-section", choices=RESOURCE_SECTIONS, help="expand a section from --inventory-view")
    parser.add_argument("--output", help="evidence JSON output (default: spec/.i2h/ui-evidence.json)")
    parser.add_argument("--resources-output", help="alias for --output, retained for pipeline compatibility")
    parser.add_argument("--res-index", help="optional spec/baseline/res-index directory")
    parser.add_argument("--skeleton-output", help="optional Phase-A project skeleton JSON")
    parser.add_argument("--runtime-required", action="store_true", help="require audited iOS runtime evidence downstream")
    parser.add_argument("--source-index-output", help="content-addressed Swift source index output")
    parser.add_argument("--source-index-force", action="store_true", help="rebuild source index even when cache key matches")
    parser.add_argument("--compiled-file-list", help="Xcode target .SwiftFileList from a successful build")
    parser.add_argument("--compiled-build-log", help="successful log from the same selected Xcode build")
    parser.add_argument("--compiled-source-root", help="explicit source-copy root used by the native build; source files must match the scan root byte for byte")
    args = parser.parse_args(argv)
    if args.inventory_view is not None:
        if any((args.project_root, args.output, args.resources_output, args.res_index, args.skeleton_output,
                args.runtime_required, args.source_index_output, args.source_index_force,
                args.compiled_file_list, args.compiled_build_log, args.compiled_source_root)):
            parser.error("--inventory-view cannot be combined with scan arguments")
        try:
            result = inventory_view(args.inventory_view, args.view_name, args.resource_section)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"ERROR: {args.inventory_view}: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    if args.project_root is None or args.view_name or args.resource_section:
        parser.error("supply an iOS project root to scan, or --inventory-view to query")
    output = args.resources_output or args.output or "spec/.i2h/ui-evidence.json"
    try:
        payload = run(
            args.project_root,
            output,
            args.res_index,
            args.runtime_required,
            args.source_index_output,
            args.source_index_force,
            args.compiled_file_list,
            args.compiled_build_log,
            args.compiled_source_root,
        )
        if args.skeleton_output:
            atomic_json(Path(args.skeleton_output), build_skeleton(payload))
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    summary = payload["resources"]["summary"]
    print(json.dumps({"output": output, "target_input_sha256": payload["target_input_sha256"], "summary": summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
