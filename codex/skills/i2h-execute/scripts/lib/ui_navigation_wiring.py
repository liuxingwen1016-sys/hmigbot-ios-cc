"""Check statically resolved Navigation and approved overlay mount paths."""
from __future__ import annotations

from pathlib import Path
import re

from .ios_ui_delivery_gate import (
    IDENTIFIER, _code, _component_bodies, _method, _project_file, host_slots,
)
from .ui_safearea_foreground import _arguments, closing_delimiter, local_imports, render_calls


_BUILDER = re.compile(rf"@Builder\s+(?:(?:private|protected|public)\s+)?({IDENTIFIER})\s*\(")
_MEMBER = re.compile(rf"this\s*\.\s*({IDENTIFIER})")
_OVERLAY = re.compile(
    rf"\s*(?:\$\$\s*)?this\s*\.\s*({IDENTIFIER})\s*,\s*this\s*\.\s*({IDENTIFIER})\s*(?:\(|,|$)"
)
_CONTENT_BUILDER = re.compile(rf"\s*[^,]+,\s*this\s*\.\s*({IDENTIFIER})\s*(?:\(|,|$)")


def _sheet_reopens_cover(sheet: str, cover: str) -> bool:
    state = re.match(rf"\s*(?:\$\$\s*)?(this(?:\s*\.\s*{IDENTIFIER})+)\s*,", cover)
    callback = re.search(r"\bonDisappear\s*:\s*\(\s*\)\s*=>\s*\{", sheet)
    if not state or not callback:
        return False
    end = closing_delimiter(sheet, callback.end(), "{", "}")
    if end is None:
        return False
    name = r"\s*\.\s*".join(re.escape(part.strip()) for part in state[1].split("."))
    return bool(re.search(rf"\b{name}\s*=\s*true\s*(?=[;}}\n]|$)", sheet[callback.end():end]))


def _item_builder(arguments: str) -> str:
    parts = list(_arguments(arguments))
    if len(parts) < 2 or re.fullmatch(r"\[\s*\]", parts[0]):
        return ""
    item = parts[1]
    if _MEMBER.fullmatch(item):
        return item + "()"
    if item.startswith("("):
        end = closing_delimiter(item, 1, "(", ")")
        if end is None:
            return ""
        item = item[end + 1:]
    else:
        item = re.sub(rf"^{IDENTIFIER}\b", "", item, count=1)
    return item.split("=>", 1)[1] if re.match(r"^\s*(?::\s*void\s*)?=>", item) else ""


def _callback_builder(callback: str, component: str, builders: set[str]) -> str | None:
    """Resolve a declared local @Builder, never an ordinary event or method."""
    callback = callback.strip()
    reference = _MEMBER.fullmatch(callback)
    if reference is None:
        arrow = re.match(r"^\(\s*\)\s*(?::\s*void\s*)?=>\s*", callback)
        if arrow:
            callback = callback[arrow.end():].strip()
            if callback.startswith("{") and callback.endswith("}"):
                callback = callback[1:-1].strip().removesuffix(";").strip()
        invocation = re.match(rf"^this\s*\.\s*({IDENTIFIER})\s*\(", callback)
        if invocation is None:
            return None
        end = closing_delimiter(callback, invocation.end(), "(", ")")
        if end != len(callback) - 1:
            return None
        builder = invocation[1]
    else:
        builder = reference[1]
    if builder not in builders or not any(render_calls(_method(component, builder) or "")):
        return None
    return builder


def _modal_callback_builder(arguments: str, component: str, builders: set[str]) -> str | None:
    parts = list(_arguments(arguments))
    return _callback_builder(parts[1], component, builders) if len(parts) >= 2 else None


def _content_callback_builder(name, modifier, arguments, component, builders):
    parts = list(_arguments(arguments))
    if modifier in {"bindSheet", "bindContentCover"}:
        return _modal_callback_builder(arguments, component, builders)
    if modifier == "title" and name in {"Navigation", "NavDestination"}:
        index = 0
    elif modifier in {"bindMenu", "bindContextMenu"}:
        # The isShow overload adds a boolean/state argument before CustomBuilder.
        state = rf"(?:\$\$\s*)?this(?:\s*\.\s*{IDENTIFIER})+|true|false"
        index = 1 if len(parts) >= 2 and re.fullmatch(state, parts[0]) and not (
            (match := _MEMBER.fullmatch(parts[0])) and match[1] in builders
        ) else 0
    else:
        return None
    return _callback_builder(parts[index], component, builders) if len(parts) > index else None


def _group_content_builders(name, arguments, component, builders):
    if name != "ListItemGroup":
        return
    parts = list(_arguments(arguments))
    if len(parts) != 1 or not parts[0].startswith("{") or not parts[0].endswith("}"):
        return
    fields = {}
    for part in _arguments(parts[0][1:-1]):
        key, separator, value = part.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    for key in ("header", "footer"):
        # ComponentContent takes precedence over CustomBuilder in the real SDK.
        if key in fields and key + "Component" not in fields:
            builder = _callback_builder(fields[key], component, builders)
            if builder is not None:
                yield builder


def reachable_render_calls(component: str, entry: str = "build"):
    builders = set(_BUILDER.findall(component))
    visited = {entry}
    pending = list(render_calls(_method(component, entry) or ""))
    while pending:
        name, arguments, children, modifiers = pending.pop()
        yield name, arguments, modifiers
        pending.extend(render_calls(children))
        for builder in _group_content_builders(name, arguments, component, builders):
            pending.extend(render_calls(f"this.{builder}()"))
        for modifier, content_arguments in modifiers:
            builder = _content_callback_builder(name, modifier, content_arguments, component, builders)
            if builder is not None:
                pending.extend(render_calls(f"this.{builder}()"))
        if name in {"ForEach", "LazyForEach"}:
            pending.extend(render_calls(_item_builder(arguments)))
        if name.startswith("this."):
            builder = name.removeprefix("this.")
            if builder in builders and builder not in visited:
                visited.add(builder)
                pending.extend(render_calls(_method(component, builder) or ""))


def _root_destination(components, imports, key, builder="build", seen=frozenset()):
    """Return unknown when the root is dynamic or outside the checked files."""
    if (key, builder) in seen or key not in components:
        return None
    body = components[key]
    calls = list(render_calls(_method(body, builder) or ""))
    if len(calls) != 1:
        return None
    name, _, _, modifiers = calls[0]
    if name == "NavDestination":
        return True
    path, _ = key
    seen = seen | {(key, builder)}
    if name.startswith("this."):
        delegate = name.removeprefix("this.")
        if delegate not in _BUILDER.findall(body):
            return None
        return _root_destination(components, imports, key, delegate, seen)
    child = imports[path].get(name, (path, name))
    if child in components:
        if modifiers:
            return False
        return _root_destination(components, imports, child, seen=seen)
    if child != (path, name):
        return None
    if name in {"Column", "Row", "Stack", "Scroll", "List", "Text", "Flex", "RelativeContainer"}:
        return False
    return None


def navigation_findings(
    root: Path, units: list[dict], sources: dict[Path, str] | None = None, *, legacy: bool = False,
) -> list[dict[str, str]]:
    required = [unit for unit in units if unit.get("required", True)]
    if sources is None:
        sources = {}
        paths = set((root / "entry/src/main/ets").rglob("*.ets"))
        for unit in required:
            declared = [unit.get("output"), *host_slots(unit)]
            for row in declared:
                if not isinstance(row, dict):
                    continue
                try:
                    paths.add(_project_file(root, row.get("file") or row.get("host_file")))
                except (TypeError, ValueError):
                    continue
        for path in sorted(paths):
            resolved = path.resolve()
            if resolved.is_relative_to(root):
                try:
                    sources[resolved] = resolved.read_text(encoding="utf-8")
                except (OSError, UnicodeError):
                    continue
    else:
        sources = {resolved: source for path, source in sources.items()
                   if (resolved := path.resolve()).is_relative_to(root)}
    components = {(path, symbol): body for path, text in sources.items()
                  for symbol, body in _component_bodies(_code(text)).items()}
    imports = {path: local_imports(root, path, source) for path, source in sources.items()}
    routes = {}
    overlays = {}
    for unit in required:
        output = unit.get("output")
        if unit.get("presentation_role") == "routed_page" and isinstance(output, dict):
            try:
                path = _project_file(root, output.get("file"))
                symbol = output.get("symbol")
                if isinstance(symbol, str):
                    routes[(path, symbol)] = unit
            except (TypeError, ValueError):
                pass
        for slot in host_slots(unit):
            if not isinstance(slot, dict) or slot.get("mount") not in {"bindSheet", "bindContentCover"}:
                continue
            try:
                path = _project_file(root, slot.get("host_file"))
            except (TypeError, ValueError):
                continue
            owner, _, builder = str(slot.get("host_builder", "")).rpartition(".")
            owner = owner or slot.get("host_symbol")
            if isinstance(owner, str) and builder:
                overlays[(path, owner, slot["mount"], builder)] = unit

    findings = {}
    for (path, owner), body in components.items():
        for name, _, modifiers in reachable_render_calls(body):
            hosted_modals = {}
            for modifier, args in modifiers:
                if modifier in {"bindSheet", "bindContentCover"} and (builder := _CONTENT_BUILDER.match(args)):
                    unit = overlays.get((path, owner, modifier, builder[1]))
                    if unit is not None:
                        hosted_modals[modifier] = (unit, builder[1], args)
                if name == "Navigation" and modifier == "navDestination":
                    mounted = _MEMBER.fullmatch(args)
                    if not mounted or mounted[1] not in _BUILDER.findall(body):
                        continue
                    for rendered, _, _, attrs in render_calls(_method(body, mounted[1]) or ""):
                        child = imports[path].get(rendered, (path, rendered))
                        unit = routes.get(child)
                        if unit is None and not (legacy and rendered.endswith("View") and child in components):
                            continue
                        if not attrs and _root_destination(components, imports, child) is not False:
                            continue
                        file = path.relative_to(root).as_posix()
                        findings[(file, owner, mounted[1], rendered)] = {
                            "code": "navigation_destination_host_missing",
                            "unit_id": unit["unit_id"] if unit is not None else "runtime.navigation",
                            "file": file,
                            "detail": f"{owner}.{mounted[1]} renders {rendered} without a valid NavDestination root",
                        }
                if modifier in {"bindSheet", "bindContentCover"} and (bound := _OVERLAY.match(args)):
                    field, builder = bound.groups()
                    unit = overlays.get((path, owner, modifier, builder))
                    if unit is None:
                        continue
                    declaration = rf"@(?:Local|State)\s+(?:private\s+)?{re.escape(field)}\s*(?::\s*boolean\s*)?=\s*false\s*(?=[;\n])"
                    references = rf"\bthis\s*\.\s*{re.escape(field)}(?![\w$])"
                    if re.search(declaration, body) and len(re.findall(references, body)) == 1:
                        file = path.relative_to(root).as_posix()
                        findings[(file, owner, modifier, builder)] = {
                            "code": "presentation_state_never_opened",
                            "unit_id": unit["unit_id"],
                            "file": file,
                            "detail": f"{owner}.{builder} binds {field}, which starts false and has no activation reference",
                        }
            if {"bindSheet", "bindContentCover"} <= hosted_modals.keys():
                cover, cover_builder, cover_args = hosted_modals["bindContentCover"]
                _, sheet_builder, sheet_args = hosted_modals["bindSheet"]
                if not _sheet_reopens_cover(sheet_args, cover_args):
                    continue
                file = path.relative_to(root).as_posix()
                findings[(file, owner, cover_builder, sheet_builder)] = {
                    "code": "presentation_shared_native_node",
                    "unit_id": cover["unit_id"],
                    "file": file,
                    "detail": (f"{owner} attaches {sheet_builder} and {cover_builder} to the same {name} node. "
                               "Mount the sheet and full-screen cover on separate stable nodes and replay both routes."),
                }
    return list(findings.values())
