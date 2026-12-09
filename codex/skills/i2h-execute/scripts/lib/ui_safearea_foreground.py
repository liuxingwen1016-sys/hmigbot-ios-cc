"""Static evidence for top system insets on mounted ArkUI foreground paths."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import re

from .ios_ui_delivery_gate import IDENTIFIER, _code, _component_bodies, _method
from .stage1_reachability import _resolve


_IMPORT = re.compile(r"""^\s*import\s*\{([^}]*)\}\s*from\s*['"]([^'"]+)['"]""", re.M)
_CALL = re.compile(rf"(?:(?<![\w$.])([A-Z][\w$]*|this\s*\.\s*{IDENTIFIER})\s*)?\(")
_MODIFIER = re.compile(r"\s*\.\s*([\w$]+)\s*\(")
_NESTED = {"(": ")", "[": "]", "{": "}"}
_ENTRY = re.compile(rf"@Entry(?:\([^)]*\))?\s*(?:@\w+\s*)+(?:export\s+)?struct\s+({IDENTIFIER})\b")
_LOAD = re.compile(r"""\.\s*loadContent\s*\(\s*(['"])([^'"]+)\1""")
_PADDING_TOP = re.compile(rf"({IDENTIFIER})\s*\.\s*({IDENTIFIER})")
_TOP_ASSIGNMENT = re.compile(
    rf"\b({IDENTIFIER})\s*\.\s*({IDENTIFIER})\s*=\s*"
    r"(?:[\w.]+\s*\(\s*)?\w+(?:\s*\.\s*\w+)*\s*\.\s*getWindowAvoidArea"
    r"\s*\([^()]*\bTYPE_SYSTEM\b[^()]*\)"
    r"\s*\.\s*topRect\s*\.\s*height\b"
)
_FRAMEWORK_WRAPPERS = {"ForEach", "LazyForEach", "Repeat"}


def closing_delimiter(code: str, start: int, opening: str, closing: str) -> int | None:
    depth = 1
    for index in range(start, len(code)):
        depth += (code[index] == opening) - (code[index] == closing)
        if depth == 0:
            return index
    return None


def local_imports(project: Path, path: Path, source: str) -> dict[str, tuple[Path, str]]:
    imports = {}
    for names, module in _IMPORT.findall(_code(source, keep_strings=True)):
        resolved = _resolve(project, path, module)
        if resolved is None or not resolved.is_relative_to(project):
            continue
        for name in names.split(","):
            parts = name.strip().split()
            if len(parts) == 1 or (len(parts) == 3 and parts[1] == "as"):
                imports[parts[-1]] = (resolved, parts[0])
    return imports


def _arguments(body: str, *, masked: str | None = None) -> Iterator[str]:
    code = body if masked is None else masked
    start = index = 0
    while index < len(code):
        token = code[index]
        if token in _NESTED:
            end = closing_delimiter(code, index + 1, token, _NESTED[token])
            if end is None:
                return
            index = end
        elif token == ",":
            yield body[start:index].strip()
            start = index + 1
        index += 1
    yield body[start:].strip()


def render_calls(code: str, *, source: str | None = None) -> Iterator[tuple[str, str, str, list[tuple[str, str]]]]:
    """Read UI calls in masked code with optional source text for the same spans."""
    source = code if source is None else source
    index = 0
    while call := _CALL.search(code, index):
        end = closing_delimiter(code, call.end(), "(", ")")
        if end is None:
            return
        index = end + 1
        if not call[1]:
            continue
        children = ""
        if block := re.match(r"\s*\{", code[index:]):
            start = index + block.end()
            close = closing_delimiter(code, start, "{", "}")
            if close is None:
                return
            children = source[start:close]
            index = close + 1
        modifiers = []
        while modifier := _MODIFIER.match(code, index):
            end_modifier = closing_delimiter(code, modifier.end(), "(", ")")
            if end_modifier is None:
                return
            modifiers.append((modifier[1], source[modifier.end():end_modifier].strip()))
            index = end_modifier + 1
        yield re.sub(r"\s+", "", call[1]), source[call.end():end], children, modifiers


def _covers_top(value: str) -> bool:
    if not value or "[" not in value:
        return not value or ("SYSTEM" in value and "BOTTOM" not in value)
    types, edges, *_ = list(_arguments(value)) + ["", ""]
    return ("SafeAreaType.SYSTEM" in types or not types) and ("SafeAreaEdge.TOP" in edges or not edges)


def _inset(value: str, states: set[tuple[Path, str, str]], path: Path, imports: dict, *, native: bool) -> bool:
    if value.startswith("{") and value.endswith("}"):
        for item in _arguments(value[1:-1]):
            edge, _, padding = item.partition(":")
            if edge.strip() == "top":
                value = padding.strip()
                break
        else:
            return False
    if native:
        if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
            return float(value) > 0
        return value not in {"", "false", "null", "undefined"}
    if match := _PADDING_TOP.fullmatch(value):
        owner, field = match.groups()
        return (*imports.get(owner, (path, owner)), field) in states
    return False


def _entry_components(root: Path, sources: dict[Path, str]) -> tuple[set[tuple[Path, str]], set[Path]]:
    entries = {(path, match[1]) for path, source in sources.items()
               for match in _ENTRY.finditer(_code(source))}
    loaded = set()
    abilities = set()
    for path, source in sources.items():
        if path.name != "EntryAbility.ets" and not re.search(r"\bextends\s+UIAbility\b", _code(source)):
            continue
        for _, route in _LOAD.findall(_code(source, keep_strings=True)):
            loaded.add(root / "entry/src/main/ets" / (route if route.endswith(".ets") else route + ".ets"))
            abilities.add(path)
    return {entry for entry in entries if not loaded or entry[0] in loaded}, abilities


def _published_top_state(masked, imports, entry_paths) -> set[tuple[Path, str, str]]:
    paths = set()
    pending = list(entry_paths)
    while pending:
        path = pending.pop()
        if path in paths or path not in masked:
            continue
        paths.add(path)
        pending.extend(imported for imported, _ in imports[path].values())
    return {(*imports[path].get(owner, (path, owner)), field)
            for path in paths for owner, field in _TOP_ASSIGNMENT.findall(masked[path])}


def _mounts(unit: dict) -> set[str]:
    integration = unit.get("integration")
    rows = integration if isinstance(integration, list) else [integration]
    return {row.get("mount", "") for row in rows if isinstance(row, dict)}


def foreground_findings(root: Path, units: list[dict], sources: dict[Path, str]) -> list[dict[str, str]]:
    required = {
        ((root / unit["output"]["file"]).resolve(), unit["output"]["symbol"]): unit
        for unit in units if unit.get("required", True) and unit.get("needs_immersive_safearea") is True
        and isinstance(unit.get("output"), dict)
        and isinstance(unit["output"].get("file"), str) and isinstance(unit["output"].get("symbol"), str)
    }
    if not required:
        return []
    masked = {path: _code(source) for path, source in sources.items()}
    components = {(path, symbol): body for path, source in masked.items()
                  for symbol, body in _component_bodies(source).items()}
    imports = {path: local_imports(root, path, source) for path, source in sources.items()}
    entries, abilities = _entry_components(root, sources)
    top_state = _published_top_state(masked, imports, abilities | {path for path, _ in entries})
    starts = entries or {key for key, unit in required.items()
                         if not unit.get("integration") and key in components}
    reached: set[tuple[tuple[Path, str], str, tuple[Path, str] | None, bool, bool, bool]] = set()
    mounted: set[tuple[Path, str]] = set()
    entered_covers: set[tuple[Path, str]] = set()
    uncovered: set[tuple[Path, str]] = set()

    def visit(key, builder, owner, edge, inset, cover, *, component_mount):
        body = components.get(key)
        scope = _method(body, builder) if body is not None else None
        if scope is None or (not component_mount and not re.search(
            rf"@Builder\s+(?:(?:private|protected|public)\s+)?{re.escape(builder)}\s*\(", body,
        )):
            return False
        if component_mount and key in required:
            owner = key
            mounted.add(key)
            if cover:
                entered_covers.add(key)
        claim = key, builder, owner, edge, inset, cover
        if claim not in reached:
            reached.add(claim)
            walk(scope, key, owner, edge, inset, cover)
        return True

    def callback(argument, key, owner, edge, inset, cover):
        if match := re.match(rf"this\s*\.\s*({IDENTIFIER})(?:\s*\(|\s*$)", argument):
            visit(key, match[1], owner, edge, inset, cover, component_mount=False)
        elif "=>" in argument:
            walk(argument.split("=>", 1)[1], key, owner, edge, inset, cover)

    def walk(scope, key, owner, edge, inset, cover):
        path, _ = key
        imported = imports[path]
        for name, args, children, modifiers in render_calls(scope):
            expanded = edge or any(m == "expandSafeArea" and _covers_top(arg) for m, arg in modifiers)
            protects = inset or any(
                m in {"padding", "safeAreaPadding"} and _inset(arg, top_state, path, imported, native=m == "safeAreaPadding")
                for m, arg in modifiers
            )
            if name.startswith("this."):
                visit(key, name[5:], owner, expanded, protects, cover, component_mount=False)
            else:
                child = imported.get(name, (path, name))
                child_builder = (required.get(child, {}).get("output") or {}).get("builder", "build")
                known = visit(child, child_builder, owner, expanded, protects, cover, component_mount=True)
                if owner and expanded and not protects and not children and not known and name not in {"Blank", "Stack"}:
                    uncovered.add(owner)
            walk(children, key, owner, expanded, protects, cover)
            if name in _FRAMEWORK_WRAPPERS:
                arguments = list(_arguments(args))
                if len(arguments) >= 2:
                    callback(arguments[1], key, owner, expanded, protects, cover)
            for modifier, payload in modifiers:
                if modifier not in {"bindContentCover", "bindSheet", "navDestination"}:
                    continue
                arguments = list(_arguments(payload))
                if modifier == "navDestination" and arguments:
                    callback(arguments[0], key, owner, expanded, protects, cover)
                elif len(arguments) >= 2:
                    independent = modifier == "bindContentCover"
                    callback(arguments[1], key, owner, independent, False, independent)

    for key in sorted(starts):
        builder = (required.get(key, {}).get("output") or {}).get("builder", "build")
        visit(key, builder, None, False, False, False, component_mount=True)
    for key, unit in required.items():
        if key not in components:
            continue
        mounts = _mounts(unit)
        if ("bindContentCover" in mounts and key not in entered_covers
                or entries and not mounts and key not in mounted):
            uncovered.add(key)
    return [{
        "code": "foreground_safearea_missing",
        "unit_id": str(required[key].get("unit_id", "")),
        "detail": f"{required[key]['output']['file']}: top system inset is unproven on a mounted foreground or full-screen path",
    } for key in sorted(uncovered)]
