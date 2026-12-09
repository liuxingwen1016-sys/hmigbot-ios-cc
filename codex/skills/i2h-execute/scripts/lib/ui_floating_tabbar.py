"""Mounted structure required by an approved floating tab-bar source trigger."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
import re

from .ios_ui_delivery_gate import TRIVIA, _code, _component_bodies, _method, _project_file
from .stage1_contract import source_input_files
from .ui_safearea_foreground import _arguments, _entry_components, closing_delimiter, local_imports, render_calls


BOTTOM = re.compile(r"\bAlignment\s*\.\s*Bottom(?:Start|End)?\b")
LITERAL_IF = re.compile(r"(?<![\w.$])if\s*\(\s*(false|true)\s*\)\s*\{")
LITERAL_LENGTH = re.compile(r"""(['"])(?:\d+(?:\.\d+)?(?:%|vp|px|fp)?|auto)\1""")
API_IF = re.compile(
    r"""(?<![\w.$])if\s*\(\s*deviceInfo\s*\.\s*apiAvailable\s*\(\s*(['"])([1-9]\d{1,2})\.\d+\.\d+\1\s*\)\s*\)\s*\{"""
)
DEVICE_INFO_IMPORT = re.compile(
    r"""\bimport\s*(?:\{[^{}]*\bdeviceInfo\b\s*(?=[,}])[^{}]*\}\s*from\s*(['"])@kit\.BasicServicesKit\1"""
    r"""|\s+deviceInfo\s+from\s*(['"])@ohos\.deviceInfo\2)"""
)
LITERAL_ID = re.compile(r"""(['"])([\w.-]+)\1""")
ID_MODIFIER = re.compile(r"\.\s*id\s*\(([^()]*)\)")
BUILDER_PARAM = re.compile(r"@BuilderParam\s+(?:(?:private|protected|public)\s+)?([A-Za-z_$][\w$]*)\s*:")
COLOR_RESOURCE_MODIFIER = re.compile(
    r"\.\s*(?:backgroundColor|fontColor|placeholderColor)\s*\(\s*\$r\s*\(([^()]*)\)\s*\)"
)
LITERAL_COLOR_RESOURCE = re.compile(r"""(['"])app\.color\.[a-z][a-z0-9_]*\1""")
COLOR_LITERAL_MODIFIER = re.compile(r"\.\s*(?:backgroundColor|fontColor|placeholderColor)\s*\(([^()]*)\)")
LITERAL_COLOR = re.compile(r"""(['"])\#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\1""")


@dataclass
class Node:
    name: str
    arguments: str
    modifiers: dict[str, str]
    children: list[Node] = field(default_factory=list)
    component: tuple[Path, str] | None = None
    # Declaration identity, independent of rendered content and mount site.
    declaration: tuple[Path, str, str, tuple[int | str, ...]] | None = None


def _render_code(source: str, *, compatible_path: bool, literal_ids: bool = False) -> str:
    # Preserve literal length and percentage values. Other string contents
    # are inert and must not introduce UI calls or unbalanced delimiters.
    code = TRIVIA.sub(
        lambda match: match[0] if match.lastgroup == "string" and LITERAL_LENGTH.fullmatch(match[0])
        else re.sub(r"[^\r\n]", " ", match[0]),
        source,
    )

    if compatible_path:
        visible = _code(source, keep_strings=True)
        imports = DEVICE_INFO_IMPORT.finditer(visible)
        device_info = any(code[match.start():match.start() + len("import")] == "import" for match in imports)
        if device_info and not re.search(r"\b(?:const|let|var|function)\s+deviceInfo\b|[,(]\s*deviceInfo\s*:", code):
            for match in API_IF.finditer(visible):
                if int(match[2]) < 26 or code[match.start():match.start() + 2] != "if":
                    continue
                start = match.end()
                if (end := closing_delimiter(code, start, "{", "}")) is not None:
                    code = code[:start] + re.sub(r"[^\r\n]", " ", code[start:end]) + code[end:]

    if literal_ids:
        slices: list[str] = []
        start = 0
        matches = [(ID_MODIFIER, LITERAL_ID), (COLOR_RESOURCE_MODIFIER, LITERAL_COLOR_RESOURCE),
                   (COLOR_LITERAL_MODIFIER, LITERAL_COLOR)]
        spans = sorted((match.span(1), validator) for pattern, validator in matches for match in pattern.finditer(code))
        for (left, right), validator in spans:
            if validator.fullmatch(source[left:right].strip()):
                slices.extend((code[start:left], source[left:right]))
                start = right
        slices.append(code[start:])
        code = "".join(slices)

    for match in list(LITERAL_IF.finditer(code)):
        if not LITERAL_IF.match(code, match.start()):
            continue
        start = match.end()
        end = closing_delimiter(code, start, "{", "}")
        if end is None:
            continue
        if match[1] == "true":
            other = re.match(r"\s*else\s*\{", code[end + 1:])
            if not other:
                continue
            start = end + 1 + other.end()
            end = closing_delimiter(code, start, "{", "}")
            if end is None:
                continue
        code = code[:start] + re.sub(r"[^\r\n]", " ", code[start:end]) + code[end:]
    return code


def _flatten(nodes: list[Node]):
    for node in nodes:
        yield node
        yield from _flatten(node.children)


def _shared_render_nodes(nodes: list[Node]):
    for node in nodes:
        yield node
        if node.name not in {"Tabs", "TabContent"}:
            yield from _shared_render_nodes(node.children)


def _explicit_zero(value: str) -> bool:
    return re.fullmatch(r"['\"]?0(?:\.0+)?(?:vp|px|fp|%)?['\"]?", value) is not None


def _length(value: str | None, *, lateral: bool = False) -> bool:
    if value is None or not value or _explicit_zero(value) or value in {"null", "undefined", "false", "'auto'", '"auto"'}:
        return False
    if lateral and (percentage := re.fullmatch(r"""['"](\d+(?:\.\d+)?)%['"]""", value)):
        return float(percentage[1]) < 100
    if re.fullmatch(r"-\s*\d+(?:\.\d+)?", value):
        return False
    return True


def _has_fixed_width(node: Node) -> bool:
    modifiers = node.modifiers
    constraint = re.search(r"\bmaxWidth\s*:\s*([^,}]+)", modifiers.get("constraintSize", ""))
    size = re.search(r"\bwidth\s*:\s*([^,}]+)", modifiers.get("size", ""))
    if constraint and _length(constraint[1].strip(), lateral=True):
        return True
    if size and _length(size[1].strip(), lateral=True):
        return True
    return _length(modifiers.get("width"), lateral=True)


def _selected_control(node: Node) -> bool:
    state = node.modifiers.get("accessibilitySelected")
    return (node.name in {"Button", "Row", "Column", "Image", "Text", "Stack"}
            and "onClick" in node.modifiers and bool(state) and node.modifiers.get("enabled") != "false"
            and state not in {"true", "false", "null", "undefined"})


def _selected_paint(node: Node) -> bool:
    for child in _flatten([node]):
        modifiers = child.modifiers
        paint = modifiers.get("backgroundColor", "")
        if _selected_control(child) and "?" in paint:
            return True
        if not paint or not _length(modifiers.get("borderRadius")):
            continue
        if modifiers.get("hitTestBehavior") != "HitTestMode.None" and "animation" not in modifiers:
            continue
        movements = (re.search(r"\b(?:x|left)\s*:\s*([^,}]+)", modifiers.get(prop, ""))
                     for prop in ("translate", "offset", "position"))
        if any(move and re.search(r"[A-Za-z_$]", move[1]) for move in movements):
            return True
    return False


def _surface_paint(modifiers: dict[str, str]) -> bool:
    color = modifiers.get("backgroundColor", "").strip().strip("\"'")
    if color and color not in {"transparent", "Color.Transparent", "null", "undefined", "false", "#00000000"}:
        return True
    return any(
        value not in {"", "null", "undefined", "false", "BlurStyle.NONE", "BlurStyle.None"}
        for prop in ("backgroundBlurStyle", "backgroundEffect", "systemMaterial")
        if (value := modifiers.get(prop, "").strip())
    )


def _capsule(node: Node) -> bool:
    modifiers = node.modifiers
    height = modifiers.get("height")
    if height is None and (size := re.search(r"\bheight\s*:\s*([^,}]+)", modifiers.get("size", ""))):
        height = size[1].strip()
    if (node.name not in {"Row", "Column", "Stack", "Flex", "RelativeContainer"}
            or not _length(height) or not _length(modifiers.get("borderRadius"))):
        return False
    child_surface = node.name == "Stack" and modifiers.get("clip") == "true" and any(
        child.name in {"Blank", "Stack", "Row", "Column"}
        and child.modifiers.get("width", "").strip("\"'") == "100%"
        and child.modifiers.get("height", "").strip("\"'") == "100%"
        and child.modifiers.get("hitTestBehavior") == "HitTestMode.None"
        and not child.modifiers.keys() & {"offset", "position", "translate"}
        and _surface_paint(child.modifiers)
        for child in _layout_children(node.children)
    )
    if not (_surface_paint(modifiers) or child_surface):
        return False
    descendants = list(_flatten(node.children))
    controls = [child for child in descendants if _selected_control(child)]
    repeated_control = any(
        child.name in {"ForEach", "LazyForEach", "Repeat"}
        and any(_selected_control(option) for option in _flatten(child.children))
        for child in descendants
    )
    measured_width = _has_fixed_width(node) or (
        "width" not in modifiers and len(controls) >= 2 and all(_has_fixed_width(item) for item in controls)
    )
    return bool((len(controls) >= 2 or repeated_control) and measured_width and _selected_paint(node))


def _native_bar(node: Node) -> bool:
    style = node.modifiers.get("barFloatingStyle")
    position = node.modifiers.get("barPosition", node.arguments)
    return (node.name == "Tabs" and bool(style) and style not in {"null", "false", "undefined"}
            and node.modifiers.get("vertical") != "true"
            and "BarPosition.Start" not in position.replace(" ", "")
            and not _explicit_zero(node.modifiers.get("barHeight", ""))
            and any(child.name == "TabContent" for child in _flatten(node.children)))


def _layout_children(nodes: list[Node]):
    """Builders and imported component mounts are transparent layout edges."""
    for node in nodes:
        if node.component or node.name.startswith("this."):
            placement = {key: value for key, value in node.modifiers.items()
                         if key in {"align", "offset", "position"}}
            for child in _layout_children(node.children):
                yield replace(child, modifiers={**child.modifiers, **placement}) if placement else child
        else:
            yield node


def _is_positioned(node: Node) -> bool:
    modifiers = node.modifiers
    if BOTTOM.search(modifiers.get("align", "")):
        return True
    return any(re.search(r"\b(?:bottom|y)\s*:\s*[^\s,}]", modifiers.get(name, ""))
               for name in ("position", "offset"))


def _custom_bars(node: Node) -> Iterator[Node]:
    if node.name != "Stack":
        return
    bottom_aligned = BOTTOM.search(node.arguments) or BOTTOM.search(node.modifiers.get("alignContent", ""))
    children = list(_layout_children(node.children))
    for candidate in children:
        if not (bottom_aligned or _is_positioned(candidate)) or not _capsule(candidate):
            continue
        content = [item for item in children if item is not candidate]
        tabs = [item for item in _flatten(content) if item.name == "Tabs"]
        if tabs:
            hidden = any(_explicit_zero(item.modifiers.get("barHeight", "")) for item in tabs)
            if hidden and all(_explicit_zero(item.modifiers.get("barHeight", ""))
                              or _native_bar(item) for item in tabs):
                yield candidate
        elif any(item.name not in {"Blank", "Divider"} for item in content):
            yield candidate


def _custom_bar(node: Node) -> bool:
    return next(_custom_bars(node), None) is not None


class _MountedViews:
    def __init__(self, root: Path, sources: dict[Path, str], *, compatible_path: bool, literal_ids: bool = False,
                 native_menus: bool = False):
        self.code = {path: _render_code(source, compatible_path=compatible_path, literal_ids=literal_ids)
                     for path, source in sources.items()}
        self.components = {path: _component_bodies(text) for path, text in self.code.items()}
        self.imports = {path: local_imports(root, path, source) for path, source in sources.items()}
        self.native_menus = native_menus
        self._menu_associations: list[tuple[Node, Node]] = []

    def component(self, path: Path, symbol: str, builder: str, ancestors=frozenset(), slots=None) -> Node | None:
        component = self.components.get(path, {}).get(symbol)
        key = (path, symbol, builder)
        if component is None or key in ancestors:
            return None
        body = _method(component, builder)
        if body is None:
            return None
        return Node(symbol, "", {}, self.walk(path, symbol, body, ancestors | {key}, slots,
                                             declaration_builder=builder), (path, symbol))

    def walk(self, path: Path, owner: str, scope: str, ancestors=frozenset(), slots=None, *,
             declaration_builder: str | None = None, declaration_path: tuple[int | str, ...] = ()) -> list[Node]:
        nodes = []
        for ordinal, (name, args, children, pairs) in enumerate(render_calls(scope)):
            nested = (*declaration_path, ordinal)
            origin = (path, owner, declaration_builder, nested) if declaration_builder is not None else None
            modifiers = dict(pairs)
            if modifiers.get("visibility", "") in {"Visibility.None", "Visibility.Hidden"} or (
                _explicit_zero(modifiers.get("opacity", ""))
            ):
                continue
            child_nodes = self.walk(path, owner, children, ancestors, slots,
                                    declaration_builder=declaration_builder, declaration_path=(*nested, "children"))
            def append_node(node):
                nodes.append(node)
                if self.native_menus and "bindMenu" in modifiers:
                    from .ui_navigation_wiring import _BUILDER, _content_callback_builder

                    declaration = self.components.get(path, {}).get(owner, "")
                    builder = _content_callback_builder(name, "bindMenu", modifiers["bindMenu"], declaration,
                                                        set(_BUILDER.findall(declaration)))
                    if builder and (surface := self.component(path, owner, builder, ancestors, slots)):
                        # Defer eligibility until the host survives slot resolution.
                        self._menu_associations.append((node, surface))
            if name in {"ForEach", "LazyForEach", "Repeat"}:
                if callback := list(_arguments(args))[1:2]:
                    if "=>" in callback[0]:
                        child_nodes.extend(self.walk(path, owner, callback[0].split("=>", 1)[1], ancestors, slots,
                                                     declaration_builder=declaration_builder,
                                                     declaration_path=(*nested, "callback")))
                each = modifiers.get("each", "")
                if "=>" in each:
                    child_nodes.extend(self.walk(path, owner, each.split("=>", 1)[1], ancestors, slots,
                                                 declaration_builder=declaration_builder,
                                                 declaration_path=(*nested, "each")))
            if name.startswith("this."):
                builder = name[5:]
                if slots and builder in slots:
                    append_node(Node(name, args, modifiers, slots[builder], declaration=origin))
                    continue
                component = self.components[path].get(owner, "")
                marker = rf"@Builder\s+(?:(?:private|protected|public)\s+)?{re.escape(builder)}\s*\("
                if not re.search(marker, component):
                    continue
                if mounted := self.component(path, owner, builder, ancestors, slots):
                    # The builder mount retains the actual component but
                    # only its caller may supply this declaration's layout.
                    append_node(Node(name, args, modifiers, mounted.children, declaration=origin))
                continue
            child_path, symbol = self.imports[path].get(name, (path, name))
            # ArkUI trailing lambda binds the only BuilderParam. Count the supplied UI
            # only if the callee renders that parameter on its reachable build path.
            declaration = self.components.get(child_path, {}).get(symbol, "")
            params = BUILDER_PARAM.findall(declaration) if children.strip() else []
            bindings = {params[0]: child_nodes} if len(params) == 1 else None
            if mounted := self.component(child_path, symbol, "build", ancestors, bindings):
                append_node(Node(name, args, modifiers, mounted.children, mounted.component, origin))
            else:
                append_node(Node(name, args, modifiers, child_nodes, declaration=origin))
        return nodes


def _mounted_sources(root):
    sources = {}
    for path in source_input_files(root):
        parts = path.relative_to(root).parts
        if path.suffix != ".ets" or not any(
            parts[index:index + 3] == ("src", "main", "ets") for index in range(len(parts) - 3)
        ):
            continue
        if path.is_symlink():
            continue
        sources[path] = path.read_text(encoding="utf-8", errors="replace")
    return sources


def mounted_floating_tab_ids(root: Path) -> tuple[str, ...]:
    """Identify literal IDs on custom bottom bars reachable from app entries."""
    root = root.resolve()
    sources = _mounted_sources(root)
    views = _MountedViews(root, sources, compatible_path=False, literal_ids=True)
    entries, _ = _entry_components(root, sources)
    mounted = [node for path, symbol in sorted(entries) if (node := views.component(path, symbol, "build"))]
    return tuple(sorted({
        match[2]
        for host in _flatten(mounted)
        for bar in _custom_bars(host)
        if (match := LITERAL_ID.fullmatch(bar.modifiers.get("id", "")))
    }))


def has_mounted_tab_tint(root, output, tint):
    """Recognize the tint between the blur and foreground on the capsule actually mounted by its owner."""
    root = root.resolve()
    sources = _mounted_sources(root)
    views = _MountedViews(root, sources, compatible_path=False, literal_ids=True)
    path = _project_file(root, output['file'])
    owner = views.component(path, output['symbol'], output.get('builder', 'build'))
    if owner is None:
        return False
    resource = re.compile(rf"""\$r\s*\(\s*(['"])app\.color\.{re.escape(tint['resource'])}\1\s*\)""")
    supported_blur = {'systemMaterial', 'backgroundBlurStyle', 'backgroundEffect', 'backdropBlur'}
    for host in _shared_render_nodes([owner]):
        for capsule in _custom_bars(host):
            if (capsule.name != 'Stack' or capsule.modifiers.get('clip') != 'true'
                    or capsule.modifiers.get('opacity', '1') not in {'1', '1.0'}):
                continue
            layers = list(_layout_children(capsule.children))
            matches = [(index, node) for index, node in enumerate(layers)
                       if node.modifiers.get('id', '').strip("'\"") == tint['node_id']]
            if len(matches) != 1:
                continue
            index, layer = matches[0]
            attrs = layer.modifiers
            if (layer.children or not resource.fullmatch(attrs.get('backgroundColor', ''))
                    or any(attrs.get(key, '').strip("'\"") != '100%' for key in ('width', 'height'))
                    or attrs.get('hitTestBehavior') != 'HitTestMode.None'
                    or attrs.get('opacity', '1') not in {'1', '1.0'}
                    or attrs.keys() & {'offset', 'position', 'translate'}):
                continue
            backdrop = any(supported_blur & node.modifiers.keys() and _surface_paint(node.modifiers)
                           for node in [capsule, *layers[:index]])
            controls_before = any(_selected_control(node) for node in _flatten(layers[:index]))
            controls_after = any(_selected_control(node) for node in _flatten(layers[index + 1:]))
            extra_tint = any(node is not layer and node.modifiers.get('hitTestBehavior') == 'HitTestMode.None'
                             and not supported_blur & node.modifiers.keys()
                             and all(node.modifiers.get(key, '').strip("'\"") == '100%'
                                     for key in ('width', 'height'))
                             and _surface_paint({'backgroundColor': node.modifiers.get('backgroundColor', '')})
                             for node in layers)
            if backdrop and not controls_before and controls_after and not extra_tint:
                return True
    return False


def mounted_text_styles(root, output, identifiers, *, parent_links=(), missing_links=None):
    root = root.resolve()
    sources = _mounted_sources(root)
    views = _MountedViews(root, sources, compatible_path=False, literal_ids=True, native_menus=True)
    owner = views.component(_project_file(root, output['file']), output['symbol'], output.get('builder', 'build'))
    roots = [owner] if owner else []
    active = {id(node) for node in _flatten(roots)}
    pending = list(views._menu_associations)
    while pending:
        remaining = []
        for host, surface in pending:
            if id(host) in active:
                roots.append(surface)
                active.update(id(node) for node in _flatten([surface]))
            else:
                remaining.append((host, surface))
        if len(remaining) == len(pending):
            break
        pending = remaining
    matches = {}
    for node in _flatten(roots):
        ident = node.modifiers.get('id', '').strip("'\"")
        if ident in identifiers:
            matches.setdefault(ident, []).append(node)
    if missing_links is not None:
        for child, parent in parent_links:
            if not any(node.modifiers.get('id', '').strip("'\"") == child
                       for anchor in matches.get(parent, ()) for node in _flatten(anchor.children)):
                missing_links.append((child, parent))
    return matches


def has_mounted_floating_bar(root: Path, units: list[dict], sources: dict[Path, str],
                             triggers: list[dict], *, needs_compatible_bar: bool, require_owner: bool = False) -> bool:
    """Resolve the approved output and check native or compatible render paths."""
    views = _MountedViews(root, sources, compatible_path=needs_compatible_bar)
    entries, _ = _entry_components(root, sources)
    mounted = [node for path, symbol in sorted(entries) if (node := views.component(path, symbol, "build"))]
    outputs = []
    legacy = []
    for unit in units:
        if unit.get("required") is False:
            continue
        output = unit.get("output") or {}
        try:
            path = _project_file(root, output.get("file"))
        except ValueError:
            continue
        if path not in sources:
            continue
        symbol = output.get("symbol")
        builder = output.get("builder", "build")
        if isinstance(symbol, str) and isinstance(builder, str):
            outputs.append((path, symbol, builder, unit.get("source_refs") or []))
        elif not views.components.get(path):
            legacy.extend(views.walk(path, "", views.code[path]))

    for trigger in triggers:
        anchor = trigger.get("source_anchor") or {}
        source_file = anchor.get("path") if isinstance(anchor, dict) else None
        owners = [(path, symbol, builder) for path, symbol, builder, refs in outputs
                  if require_owner or (source_file and any(
                      isinstance(ref, dict) and ref.get("file") == source_file for ref in refs))]
        if owners:
            owner_symbols = {(path, symbol) for path, symbol, _ in owners}
            candidates = ([node for node in _shared_render_nodes(mounted) if node.component in owner_symbols] if entries else
                          [node for path, symbol, builder in owners
                           if (node := views.component(path, symbol, builder))])
        elif require_owner:
            return False
        else:
            candidates = mounted if entries else [
                node for path, symbol, builder, _ in outputs if (node := views.component(path, symbol, builder))
            ] + legacy
        if not any((not needs_compatible_bar and _native_bar(node))
                   or _custom_bar(node) for node in _shared_render_nodes(candidates)):
            return False
    return True
