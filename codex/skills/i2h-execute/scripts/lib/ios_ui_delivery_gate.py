"""Static validation of approved iOS UI delivery outputs and their receipts."""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path, PureWindowsPath

from .stage1_reachability import _resolve
from .stage1_wiring_checks import check_requirements


IDENTIFIER = r"[A-Za-z_$][\w$]*"
TRIVIA = re.compile(r"(?P<comment>//[^\r\n]*|/\*[\s\S]*?\*/)|(?P<string>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)")
COMPONENT = re.compile(rf"\b(?:struct|class)\s+({IDENTIFIER})\s*[^{{;]*\{{")
CONTAINERS = frozenset({
    "Blank", "Column", "Flex", "ForEach", "Grid", "GridItem", "LazyForEach", "List",
    "ListItem", "Navigation", "NavDestination", "RelativeContainer", "Repeat",
    "Row", "Scroll", "Stack", "Swiper", "TabContent", "Tabs", "WaterFlow",
})


def _masked_code(text: str) -> str:
    """Mask literals while retaining executed template expressions and offsets."""
    output = list(text)
    length = len(text)

    def hide(start, end):
        for index in range(start, end):
            if text[index] not in "\r\n":
                output[index] = " "

    def quoted(start, quote):
        index = start + 1
        while index < length:
            if text[index] == "\\":
                index += 2
            elif text[index] == quote:
                hide(start, index + 1)
                return index + 1, True
            else:
                index += 1
        hide(start, length)
        return length, False

    def template(start, level):
        if level > 64:
            hide(start, length)
            return length, False
        hide(start, start + 1)
        index = start + 1
        while index < length:
            if text[index] == "\\":
                end = min(length, index + 2)
                hide(index, end)
                index = end
            elif text[index] == "`":
                hide(index, index + 1)
                return index + 1, True
            elif text.startswith("${", index):
                hide(index, index + 2)
                index, complete = scan(index + 2, closing=True, level=level)
                if not complete:
                    hide(start, index)
                    return index, False
            else:
                hide(index, index + 1)
                index += 1
        # An incomplete template is not proof that any inner reference executes.
        hide(start, length)
        return length, False

    def regex_literal(start):
        index, in_class = start + 1, False
        while index < length and text[index] not in "\r\n":
            token = text[index]
            if token == "\\":
                index += 2
                continue
            if token == "[":
                in_class = True
            elif token == "]":
                in_class = False
            elif token == "/" and not in_class:
                index += 1
                while index < length and text[index].isalpha():
                    index += 1
                hide(start, index)
                return index, True
            index += 1
        hide(start, index)
        return index, False

    def scan(index, *, closing=False, level=0):
        braces, operand, control_head = 0, True, False
        parens = []
        while index < length:
            token = text[index]
            if token.isspace():
                index += 1
                continue
            if text.startswith("//", index):
                end = text.find("\n", index + 2)
                end = length if end < 0 else end
                hide(index, end)
                index = end
                continue
            if text.startswith("/*", index):
                end = text.find("*/", index + 2)
                end = length if end < 0 else end + 2
                hide(index, end)
                index = end
                continue
            if token in "\"'`":
                index, complete = template(index, level + 1) if token == "`" else quoted(index, token)
                if not complete and closing:
                    return index, False
                operand = False
                continue
            if token == "/" and operand:
                index, complete = regex_literal(index)
                if not complete and closing:
                    return index, False
                operand = False
                continue
            if token.isalpha() or token in "_$":
                end = index + 1
                while end < length and (text[end].isalnum() or text[end] in "_$"):
                    end += 1
                word = text[index:end]
                operand = word in {"return", "throw", "case", "typeof", "void", "delete", "yield", "await", "in", "instanceof"}
                previous = index - 1
                while previous >= 0 and text[previous].isspace():
                    previous -= 1
                control_head = word in {"if", "while", "for", "switch", "catch", "with"} and (
                    previous < 0 or text[previous] != "."
                )
                index = end
                continue
            if token == "(":
                parens.append(control_head)
                control_head = False
                operand = True
            elif token == ")":
                operand = parens.pop() if parens else False
            elif token == "{":
                braces += 1
                operand = True
            elif token == "}":
                if closing and braces == 0:
                    hide(index, index + 1)
                    return index + 1, True
                braces -= 1
                operand = False
            elif token == "]" or token.isdigit() or token == ".":
                operand = False
            elif token in "([,;:=!?&|+*-/%^~<>":
                operand = True
            index += 1
        return length, not closing

    scan(0)
    return "".join(output)



def _code(text: str, *, keep_strings: bool = False) -> str:
    if not keep_strings:
        return _masked_code(text)
    return TRIVIA.sub(
        lambda match: match[0] if keep_strings and match.lastgroup == "string"
        else re.sub(r"[^\r\n]", " ", match[0]),
        text,
    )


def _block(text: str, start: int) -> str | None:
    depth = 1
    for index in range(start, len(text)):
        depth += (text[index] == "{") - (text[index] == "}")
        if depth == 0:
            return text[start:index]
    return None


def _method(text: str, name: str) -> str | None:
    declaration = re.search(
        rf"(?<![\w.$]){re.escape(name)}\s*\([^)]*\)\s*(?::\s*[\w.<>,\[\] |]+)?\s*\{{",
        text,
    )
    return _block(text, declaration.end()) if declaration else None


def _component_bodies(text: str) -> dict[str, str]:
    return {
        match[1]: body for match in COMPONENT.finditer(text)
        if (body := _block(text, match.end())) is not None
    }


def _calls(body: str, *, methods: bool = False) -> set[str]:
    if methods:
        return set(re.findall(rf"\bthis\s*\.\s*({IDENTIFIER})(?![\w$])", body))
    return set(re.findall(r"(?<![\w.])([A-Z][\w$]*)\s*\(", body))


def _reachable(component: str, entry: str) -> dict[str, str]:
    pending = [entry]
    visited = {}
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        body = _method(component, name)
        if body is not None:
            visited[name] = body
            pending.extend(_calls(body, methods=True) - visited.keys())
    return visited


def _renders(component: str, builder: str) -> bool:
    return any(_calls(body) - CONTAINERS for body in _reachable(component, builder).values())


def _computed_state_declared(owner: str, name: str) -> bool:
    declarations = re.finditer(
        rf"(?m)(?:^|[;}}])\s*@Computed\s+"
        rf"(?:(?:private|protected|public|readonly)\s+)*get\s+{re.escape(name)}"
        rf"\s*\(\s*\)\s*:\s*[\w.<>,\[\] |]+\s*\{{", owner,
    )
    for declaration in declarations:
        prefix = owner[:declaration.start() + 1]
        if prefix.count("{") != prefix.count("}"):
            continue
        body = (_block(owner, declaration.end()) or "").strip()
        if body and not re.fullmatch(r"return\s*;?", body):
            return True
    return False


def _native_exit_index(body: str) -> int | None:
    for match in re.finditer(r"(?:^|[;}\n])\s*(?:return|throw)\b", body):
        prefix = body[:match.start() + 1]
        if prefix.count("{") == prefix.count("}"):
            return match.start()
    return None


def _native_live_body(body: str) -> str:
    """Conservatively prune deferred declarations and literal exits, native proof only."""
    from .ui_safearea_foreground import closing_delimiter

    def mask(start, stop):
        nonlocal body
        body = body[:start] + re.sub(r"[^\r\n]", " ", body[start:stop]) + body[stop:]

    # A locally stored callback/object is not a registered UI event. Aliases and
    # IIFEs remain unresolved; do not follow their bodies as immediate execution.
    declaration = re.compile(rf"\b(?:const|let|var)\s+{IDENTIFIER}\s*(?::[^=;\n]+)?=\s*")
    for match in reversed(list(declaration.finditer(body))):
        stop = match.end()
        while stop < len(body) and body[stop] not in ";\n":
            if body[stop] in "({[":
                end = closing_delimiter(body, stop + 1, body[stop], {"(": ")", "{": "}", "[": "]"}[body[stop]])
                if end is None:
                    break
                stop = end
            stop += 1
        value = body[match.end():stop]
        if "=>" in value or re.search(r"\bfunction\b|\([^)]*\)\s*(?::[^{};]+)?\{", value):
            mask(match.end(), stop)
    local_definition = re.compile(rf"\b(?:function\s+{IDENTIFIER}\s*\([^)]*\)\s*(?::[^{{;]+)?|class\s+{IDENTIFIER}[^{{;]*)\{{")
    for match in reversed(list(local_definition.finditer(body))):
        end = closing_delimiter(body, match.end(), "{", "}")
        if end is not None:
            mask(match.start(), end + 1)
    pattern = re.compile(r"\b(if|while)\s*\(\s*(false|true)\s*\)\s*\{")
    for match in reversed(list(pattern.finditer(body))):
        end = closing_delimiter(body, match.end(), "{", "}")
        if end is None:
            continue
        if match[2] == "false":
            start, stop = match.start(), end + 1
        elif _native_exit_index(body[match.end():end]) is not None:
            # A literal-true block with an explicit direct exit cannot fall through.
            mask(end + 1, len(body))
            continue
        elif match[1] == "if" and (other := re.match(r"\s*else\s*\{", body[end + 1:])):
            start = end + 1
            stop = closing_delimiter(body, start + other.end(), "{", "}")
            if stop is None:
                continue
            stop += 1
        else:
            continue
        mask(start, stop)
    index = 0
    while (start := body.find("{", index)) >= 0:
        end = closing_delimiter(body, start + 1, "{", "}")
        if end is None:
            break
        body = body[:start + 1] + _native_live_body(body[start + 1:end]) + body[end:]
        index = end + 1
    if (exit_at := _native_exit_index(body)) is not None:
        mask(exit_at, len(body))
    return body


def _native_without_callbacks(body: str) -> str:
    """Keep immediate expressions; deferred callbacks need a proved UI binding."""
    from .ui_safearea_foreground import closing_delimiter

    def mask(start, stop):
        nonlocal body
        body = body[:start] + re.sub(r"[^\r\n]", " ", body[start:stop]) + body[stop:]

    for match in reversed(list(re.finditer(r"=>\s*", body))):
        start = match.end()
        stop = start
        if stop < len(body) and body[stop] == "{":
            end = closing_delimiter(body, stop + 1, "{", "}")
            stop = len(body) if end is None else end + 1
        else:
            while stop < len(body) and body[stop] not in ",;)\n}":
                if body[stop] in "({[":
                    end = closing_delimiter(body, stop + 1, body[stop], {"(": ")", "{": "}", "[": "]"}[body[stop]])
                    if end is None:
                        stop = len(body)
                        break
                    stop = end
                stop += 1
        mask(start, stop)
    for match in reversed(list(re.finditer(rf"\bfunction(?:\s+{IDENTIFIER})?\s*\([^)]*\)\s*(?::[^{{;]+)?\{{", body))):
        end = closing_delimiter(body, match.end(), "{", "}")
        mask(match.start(), len(body) if end is None else end + 1)
    return body


def _component_source(text: str, symbol: str | None, expected: str) -> str | None:
    """Use original strings only after exact owner/body binding in masked code."""
    if not symbol:
        return None
    masked = _code(text)
    matches = [match for match in COMPONENT.finditer(masked)
               if match[1] == symbol and _block(masked, match.end()) == expected]
    if len(matches) != 1:
        return None
    start = matches[0].end()
    return text[start:start + len(expected)]

def _local_component_source(root, unit, component):
    try:
        path = _project_file(root, unit["output"]["file"])
        return _component_source(path.read_text(encoding="utf-8"), unit["output"].get("symbol"), component)
    except (OSError, ValueError):
        return None

def _method_source(component: str, source: str | None, name: str) -> str | None:
    if source is None or len(source) != len(component):
        return None
    declaration = re.search(
        rf"(?<![\w.$]){re.escape(name)}\s*\([^)]*\)\s*(?::\s*[\w.<>,\[\] |]+)?\s*\{{", component,
    )
    if declaration is None:
        return None
    body = _block(component, declaration.end())
    return source[declaration.end():declaration.end() + len(body)] if body is not None else None

def _plain_state_declared(owner: str, name: str, source: str | None = None) -> bool:
    declarations = re.finditer(
        rf"(?m)(?:^|[;}}])\s*(?:(?:private|protected|public|readonly)\s+)*"
        rf"get\s+{re.escape(name)}\s*\(\s*\)\s*:\s*[\w.<>,\[\] |]+\s*\{{", owner,
    )
    for declaration in declarations:
        prefix = owner[:declaration.start() + 1]
        if prefix.count("{") != prefix.count("}"):
            continue
        body = _block(owner, declaration.end())
        if body is None:
            continue
        if source is not None and len(source) == len(owner):
            body = _code(source[declaration.end():declaration.end() + len(body)], keep_strings=True)
        body = body.strip()
        if body and not re.fullmatch(r"return\s*;?", body):
            return True
    return False

def _toast_message_present(masked: str, source: str | None) -> bool:
    # Interpolation is code, but its expression must not accidentally become
    # proof of a plain message property; retain TB006's bounded message scope.
    if source is None:
        return False  # Template expressions can mask to an apparent property.
    original = _code(source, keep_strings=True).strip()
    if original.startswith("`") and "${" in original:
        return False
    value = masked.strip()
    if re.fullmatch(rf"this(?:\s*\.\s*{IDENTIFIER})+", value):
        return True
    if re.fullmatch(r"\$r\s*\([\s\S]*\)", value):
        return True
    if source is None:
        return False
    value = _code(source, keep_strings=True).strip()
    if value.startswith("`") and value.endswith("`"):
        inner = value[1:-1]
        return bool(inner.strip()) and "${" not in inner and "\\" not in inner
    try:
        literal = ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return False
    return isinstance(literal, str) and bool(literal.strip())


def _native_event_source(component, live_component, source_component, callback):
    """Restore only a unique callback span in the already bound component."""
    if source_component is None or not callback.strip():
        return None
    if len(live_component) != len(component) or _code(source_component) != component:
        return None
    matches = list(re.finditer(re.escape(callback), live_component))
    if len(matches) != 1:
        return None
    start = matches[0].start()
    return source_component[start:start + len(callback)]


def _native_surface_symbols(component: str, entry: str, source_component: str | None = None) -> set[str]:
    """Bound direct SDK UIContext presentations; not arbitrary business methods."""
    from .ui_safearea_foreground import _arguments, closing_delimiter
    from .ui_navigation_wiring import reachable_render_calls

    if _method(component, "getUIContext") is not None:
        return set()  # A page-defined shadow is not proof of the built-in SDK owner.
    if source_component is not None and _code(source_component) != component:
        source_component = None
    api = re.compile(r"\bthis\s*\.\s*getUIContext\s*\(\s*\)\s*\.\s*"
                     r"(?:(showActionSheet|showAlertDialog)\s*\(|getPromptAction\s*\(\s*\)\s*\.\s*(showToast)\s*\()")
    if not api.search(component):
        return set()
    pending, visited, surfaces, event_bodies = [entry], set(), set(), []
    events = {"onClick", "onChange", "onSelect", "onTouch", "onLongPress", "onSubmit"}
    # Seed only explicit handlers on rendered UI nodes. Unknown business APIs,
    # aliases and lifecycle hooks do not confer event reachability.
    live_component = _native_live_body(component)
    for node, _, modifiers in reachable_render_calls(live_component, entry):
        if node.startswith("this."):
            continue
        for modifier, arguments in modifiers:
            if modifier not in events:
                continue
            parts = list(_arguments(arguments))
            arrow = re.match(r"^\(\s*\)\s*(?::\s*void\s*)?=>\s*", parts[0]) if len(parts) == 1 else None
            if arrow is None:
                continue
            callback = parts[0][arrow.end():].strip()
            if callback.startswith("{"):
                end = closing_delimiter(callback, 1, "{", "}")
                if end != len(callback) - 1:
                    continue
                callback = callback[1:-1]
            event_bodies.append((callback, _native_event_source(component, live_component, source_component, callback)))
    while pending or event_bodies:
        if event_bodies:
            name = entry
            body, raw_body = event_bodies.pop()
        else:
            name = pending.pop()
            if name in visited:
                continue
            visited.add(name)
            body = _method(component, name) or ""
            raw_body = _method_source(component, source_component, name)
        body = _native_without_callbacks(_native_live_body(body))
        pending.extend(re.findall(rf"\bthis\s*\.\s*({IDENTIFIER})\s*\(", body))
        for match in api.finditer(body):
            end = closing_delimiter(body, match.end(), "(", ")")
            if end is None:
                continue
            args = list(_arguments(body[match.end():end]))
            if len(args) != 1 or not args[0].startswith("{") or not args[0].endswith("}"):
                continue
            options = args[0]
            fields = {}
            for part in _arguments(options[1:-1]):
                key, separator, value = part.partition(":")
                if separator:
                    fields[key.strip()] = value.strip()
            method = match[1] or match[2]
            if method == "showToast":
                raw_fields = {}
                if raw_body is not None and len(raw_body) == len(body):
                    code_args = body[match.end():end]
                    raw_args = raw_body[match.end():end]
                    raw_parts = list(_arguments(raw_args, masked=code_args))
                    if len(raw_parts) == 1:
                        for part in _arguments(raw_parts[0][1:-1], masked=options[1:-1]):
                            key, separator, value = part.partition(":")
                            if separator:
                                raw_fields[key.strip()] = value.strip()
                if "message" in fields and _toast_message_present(fields["message"], raw_fields.get("message")):
                    surfaces.add(name)
                continue
            callback = re.search(r"\b(?:action|cancel)\s*:", options)
            if match[1] == "showActionSheet":
                visible = {"title", "message", "sheets"} <= fields.keys() and (
                    not re.fullmatch(r"\[\s*\]", fields["sheets"]) or "confirm" in fields
                )
            else:
                visible = "message" in fields and bool({"confirm", "buttons", "primaryButton", "secondaryButton"} & fields.keys())
            if visible and callback:
                surfaces.add(name)
    return surfaces


def _page_implementation_gaps(root, unit, component, reachable, *, check_external):
    """Verify structural consumption after generation. Runtime effects are checked by Verify."""
    from .ui_navigation_wiring import reachable_render_calls

    plan = unit["page_ui_contract"]
    rendered = "\n".join(reachable.values())
    local = unit["unit_id"]
    rendered_symbols = {name.removeprefix("this.") for name, *_ in reachable_render_calls(component, unit["output"]["builder"])}
    local_source = _local_component_source(root, unit, component)
    native_symbols = _native_surface_symbols(component, unit["output"]["builder"], local_source)
    for node in plan["nodes"]:
        symbol = node["component"]
        if symbol not in rendered_symbols and symbol not in native_symbols:
            yield f"{node['id']}: {symbol} is missing from the reachable implementation"
    from .ios_native_controls import implementation_gaps
    yield from implementation_gaps(root, unit)
    for group, member, label in (("states", "property", "state"), ("interactions", "method", "interaction")):
        for row in plan[group]:
            name = row[member]
            producer = row["producer"]
            entry = row.get("entry", "build")
            usage = rendered if entry == "build" else "\n".join(_reachable(component, entry).values())
            direct_entry = group == "interactions" and entry != "build" and name == entry
            if not direct_entry and not re.search(rf"\bthis\.\s*{re.escape(name)}(?![\w$])", usage):
                yield f"{row['id']}: {label} {name} is not consumed by the page"
            if producer["unit_id"] == local:
                owner = component
                owner_source = local_source
            elif check_external:
                text = _project_file(root, producer["file"]).read_text(encoding="utf-8")
                owner = _component_bodies(_code(text)).get(producer["symbol"], "")
                owner_source = _component_source(text, producer["symbol"], owner)
            else:
                continue
            if group == "states":
                declarations = re.finditer(rf"(?m)(?:^|[;}}])\s*(?:@\w+\s+)*(?:(?:private|protected|public|readonly)\s+)*"
                                           rf"{re.escape(name)}\s*(?::|=(?!=))", owner)
                defined = any(owner[:match.start() + 1].count("{") == owner[:match.start() + 1].count("}")
                              for match in declarations)
                defined = defined or _computed_state_declared(owner, name)
                defined = defined or _plain_state_declared(owner, name, owner_source)
            else:
                defined = (_method(owner, name) or "").strip()
            if not defined:
                yield f"{row['id']}: {label} {name} has no implementation on its declared owner"


def _project_file(root: Path, value: object) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("a project file path is required")
    path = (root / value).resolve()
    if not path.is_relative_to(root) or (PureWindowsPath(value).is_absolute() and not Path(value).is_absolute()):
        raise ValueError(f"file escapes project root: {value}")
    return path


def drawing_definition_key(definition: object) -> tuple[str, int] | None:
    if not isinstance(definition, dict):
        return None
    file, line = definition.get("file"), definition.get("line")
    if not isinstance(file, str) or not file.strip() or type(line) is not int or line < 1:
        return None
    return file, line


def verify_drawing_definition_digest(definition: dict, source_root: str | Path | None) -> None:
    if "sha256" not in definition:
        return
    expected = definition["sha256"]
    if not isinstance(expected, str) or not re.fullmatch(r"(?:sha256:)?[0-9a-fA-F]{64}", expected):
        raise ValueError("drawing definition SHA-256 is invalid")
    if not source_root or not isinstance(source_root, (str, Path)):
        raise ValueError("drawing definition SHA-256 requires the approved source_project_root")
    source = _project_file(Path(source_root).expanduser().resolve(), definition.get("file"))
    try:
        actual = hashlib.sha256(source.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError(f"drawing definition source cannot be read: {definition.get('file')}") from exc
    if actual != expected.removeprefix("sha256:").lower():
        raise ValueError(f"drawing definition SHA-256 mismatch: {definition.get('file')}")


def _read_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("JSON must contain an object")
    return value


def _states(rows: object) -> set[str]:
    if not isinstance(rows, list) or not rows:
        raise ValueError("required_states must contain at least one state")
    names = set()
    for row in rows:
        name = row.get("state_id") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("each required state needs a unique state_id")
        names.add(name)
    return names


def _imports(root: Path, source: str, host: Path, output: Path, symbol: str) -> set[str]:
    names = set()
    pattern = r"^\s*import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]"
    for group, module in re.findall(pattern, _code(source, keep_strings=True), re.M):
        if _resolve(root, host, module) != output:
            continue
        for item in group.split(","):
            parts = item.strip().split()
            if parts and parts[0] == symbol:
                names.add(parts[-1])
    return names


def _host_is_bound(root: Path, output: Path, integration: dict, child: str) -> bool:
    if 'host_chain' in integration:
        from .ui_host_chain import inspect_chain
        return inspect_chain(root,integration,{'file':output.relative_to(root).as_posix(),
                                               'symbol':child,'builder':'build'})['status']=='BOUND'
    from .ui_navigation_wiring import reachable_render_calls

    host_file = _project_file(root, integration.get("host_file"))
    slot = integration.get("host_builder")
    if not isinstance(slot, str) or integration.get("child_symbol") != child:
        return False
    owner, _, builder = slot.rpartition(".")
    owner = owner or integration.get("host_symbol")
    source = host_file.read_text(encoding="utf-8")
    bindings = {child} if host_file == output else _imports(root, source, host_file, output, child)
    components = _component_bodies(_code(source))
    scopes = [components.get(owner, "")] if owner else components.values()
    matches = []
    for component in scopes:
        reachable = _reachable(component, "build")
        body = reachable.get(builder)
        if body is not None:
            mount = integration.get("mount")
            if mount in {"bindSheet", "bindContentCover"}:
                binding = rf"\.{mount}\s*\([^,]+,\s*this\s*\.\s*{re.escape(builder)}\b"
                if not any(re.search(binding, method) for method in reachable.values()):
                    continue
            matches.append(any(name in bindings for name, _, _ in reachable_render_calls(component, builder)))
    return matches == [True]


def host_slots(unit: dict) -> list:
    value = unit.get("integration")
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _add(errors: list[dict], code: str, detail: str, *, root_cause: str = "product_defect", **fields) -> None:
    errors.append({"code": code, "detail": detail, "root_cause": root_cause, **fields})


def _read_packets(root: Path, inventory_path: Path, index: str | None, errors: list[dict]) -> dict:
    if not index:
        return {}
    try:
        path = _project_file(root, index)
        data = _read_object(path)
        if data.get("schema_version") != 2:
            raise ValueError("frozen inputs index must use schema_version 2")
        source = data.get("inventory_source")
        actual = hashlib.sha256(inventory_path.read_bytes()).hexdigest()
        if not isinstance(source, dict) or str(source.get("sha256")).removeprefix("sha256:") != actual:
            raise ValueError("inputs index is not bound to the approved inventory SHA-256")
        packets = data.get("packets")
        if not isinstance(packets, list) or not packets:
            raise ValueError("inputs index must contain at least one packet")
        result = {}
        for row in packets:
            name = row.get("unit_id") if isinstance(row, dict) else None
            if not isinstance(name, str) or not name or name in result:
                raise ValueError("inputs index contains a missing or duplicate unit_id")
            result[name] = row
        return result
    except FileNotFoundError:
        _add(errors, "inputs_index_missing", "frozen inputs index does not exist", root_cause="information_gap", path=index)
    except (OSError, ValueError, UnicodeError) as exc:
        _add(errors, "inputs_index_invalid", str(exc), root_cause="information_gap", path=index)
    return {}


def _check_report(root: Path, unit_id: str, states: set[str], packet: dict | None,
                  fields: dict, errors: list[dict], warnings: list[dict]) -> None:
    path = _project_file(root, f"spec/execution/conversion-reports/{unit_id}.json")
    try:
        report = _read_object(path)
    except FileNotFoundError:
        _add(errors, "conversion_report_missing", "required conversion report is absent",
             state_ids=sorted(states), **fields)
        return
    except (OSError, ValueError, UnicodeError) as exc:
        _add(errors, "conversion_report_invalid", str(exc), **fields)
        return
    if report.get("unit_id") != unit_id:
        _add(errors, "conversion_report_unit_mismatch", "conversion report names a different unit", **fields)
        return
    dispatch = report.get("dispatch_id")
    packet_hash = report.get("packet_sha256")
    if not isinstance(dispatch, str) or not dispatch.strip() or not isinstance(packet_hash, str) or not re.fullmatch(
        r"(?:sha256:)?[0-9a-fA-F]{64}", packet_hash
    ):
        _add(errors, "conversion_report_unbound", "conversion report requires dispatch_id and packet_sha256", **fields)
    if packet is not None:
        for key in ("dispatch_id", "packet_sha256"):
            expected = packet.get(key)
            received = report.get(key)
            if key == "packet_sha256" and isinstance(expected, str) and isinstance(received, str):
                expected, received = (value.removeprefix("sha256:").lower() for value in (expected, received))
            if expected and received != expected:
                _add(errors, "conversion_report_stale", f"conversion report does not match the frozen {key}", **fields)
        if "required_states" in packet and _states(packet["required_states"]) != states:
            _add(errors, "inputs_packet_state_mismatch", "frozen packet states differ from the approved unit",
                 root_cause="information_gap", **fields)
        def input_ids(rows):
            if not isinstance(rows, list):
                raise ValueError("input declarations must be arrays")
            return {item["input_id"] for item in rows
                    if isinstance(item, dict) and isinstance(item.get("input_id"), str)}

        required = input_ids(packet.get("required_inputs", []))
        applied = input_ids(report.get("input_applications", []))
        for name in sorted(required - applied):
            _add(errors, "required_input_missing", "conversion report omitted a required input", input_id=name, **fields)
    rows = report.get("state_implementations")
    if not isinstance(rows, list):
        rows = []
    by_id = {}
    for row in rows:
        name = row.get("state_id") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name or name in by_id:
            _add(errors, "state_implementation_invalid", "state implementation has a missing or duplicate state_id", **fields)
            continue
        by_id[name] = row
    for name in sorted(states):
        if name not in by_id:
            _add(errors, "required_state_missing", "conversion report omitted a required state", state_id=name, **fields)
        elif not isinstance(by_id[name].get("symbol"), str) or not by_id[name]["symbol"].strip():
            warnings.append({"code": "diagnostic_state_symbol", "state_id": name, **fields})


def _check_unit(root: Path, unit: dict, packet: dict | None, errors: list[dict], warnings: list[dict], *, check_host: bool = True) -> None:
    unit_id = unit["unit_id"]
    output = unit.get("output")
    fields = {"unit_id": unit_id, "page_id": unit.get("page_id")}
    try:
        states = _states(unit.get("required_states"))
    except ValueError as exc:
        _add(errors, "required_states_invalid", str(exc), **fields)
        states = set()
    if not isinstance(output, dict):
        _add(errors, "output_missing", "unit has no declared output", **fields)
        return
    file = output.get("file")
    fields["file"] = file
    try:
        path = _project_file(root, file)
        source = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        _add(errors, "output_missing", "declared output file is absent", **fields)
        return
    except (OSError, ValueError, UnicodeError) as exc:
        _add(errors, "output_invalid", str(exc), **fields)
        return
    symbol, builder = output.get("symbol"), output.get("builder")
    if not isinstance(symbol, str) or not re.fullmatch(IDENTIFIER, symbol):
        _add(errors, "output_symbol_missing", "output must declare a valid component symbol", **fields)
        return
    component = _component_bodies(_code(source)).get(symbol)
    if component is None:
        _add(errors, "output_symbol_missing", "declared component is not defined in the output file", symbol=symbol, **fields)
        return
    role = unit.get("presentation_role")
    builders = unit.get("required_builders") or []
    if not isinstance(builders, list) or any(not isinstance(name, str) for name in builders):
        _add(errors, "required_builders_invalid", "required_builders must be an array of names", **fields)
        builders = []
    if role != "headless":
        reachable = _reachable(component, builder) if isinstance(builder, str) else {}
        for name in [builder, *builders]:
            if not isinstance(name, str) or name not in reachable or not _renders(component, name):
                _add(errors, "required_builder_empty", "declared builder is unreachable or does not render UI", builder=name, **fields)
        if "page_ui_contract" in unit:
            try:
                bound = unit["page_ui_contract"]["spec"]
                spec = _project_file(root, bound["path"]).read_bytes()
                if hashlib.sha256(spec).hexdigest() != bound["sha256"]:
                    raise ValueError("page Spec changed since approval")
                for detail in _page_implementation_gaps(root, unit, component, reachable, check_external=check_host):
                    _add(errors, "page_ui_contract_unbound", detail, **fields)
                forms = unit["page_ui_contract"].get("form_layout_states", {})
                areas = unit["page_ui_contract"].get("safe_area_states", {})
                if forms or areas:
                    from .ui_floating_tabbar import mounted_text_styles

                    required = {row['id']: row['role'] for state in forms.values() for row in state['frames']}
                    local_layers = {state['foreground']['id'] for state in areas.values()}
                    local_layers.update(state['background']['id'] for state in areas.values()
                                        if state['background_target']['unit_id'] == unit_id)
                    parent_links = {(link['id'], link['parent']) for state in forms.values()
                                    for link in state.get('layout_links', ())}
                    missing_links = []
                    mounted = mounted_text_styles(root, unit['output'], set(required) | local_layers,
                                                  parent_links=sorted(parent_links), missing_links=missing_links)
                    for ident in sorted(local_layers - mounted.keys()):
                        _add(errors, "safe_area_layer_unmounted", f"safe area layer {ident} is not mounted", **fields)
                    for ident, form_role in required.items():
                        nodes = mounted.get(ident, [])
                        if not nodes or (form_role == 'form' and not any(
                                node.name in {'I2HFormSurface', 'List', 'Scroll'} for node in nodes)):
                            _add(errors, "form_layout_unmounted", f"Form {form_role} {ident} is not mounted", **fields)
                    for child, parent in missing_links:
                        if child in mounted and parent in mounted:
                            _add(errors, "form_layout_parent_unbound",
                                 f"Form node {child} is not rendered below its approved parent {parent}", **fields)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                _add(errors, "page_ui_contract_invalid", str(exc), **fields)
    if role == "embedded" and re.search(r"\bNavDestination\s*\(", component):
        _add(errors, "embedded_navigation_wrapper", "embedded content cannot own a NavDestination", **fields)
    integrations = host_slots(unit) if check_host else []
    if check_host and not integrations and role in {"embedded", "hosted_destination"}:
        _add(errors, "required_host_slot_missing", "approved unit does not declare a host file and builder", **fields)
    for integration in integrations:
        try:
            bound = isinstance(integration, dict) and _host_is_bound(root, path, integration, symbol)
        except (OSError, ValueError, UnicodeError):
            bound = False
        if not bound:
            _add(errors, "required_host_slot_unbound", "required host slot does not mount this output from build",
                 host_file=integration.get("host_file") if isinstance(integration, dict) else None,
                 host_builder=integration.get("host_builder") if isinstance(integration, dict) else None, **fields)
    try:
        _check_report(root, unit_id, states, packet, fields, errors, warnings)
    except ValueError as exc:
        _add(errors, "conversion_report_invalid", str(exc), **fields)


def inspect_delivery(root: Path, inventory_path: Path, inventory: dict,
                     inputs_index: str | None, wiring_contract: str | None) -> dict:
    errors, warnings = [], []
    required, wired = [], []
    packets = _read_packets(root, inventory_path, inputs_index, errors)
    units = inventory.get("units")
    seen = set()
    if not isinstance(units, list) or not units:
        _add(errors, "no_selected_page_bindings", "approved inventory has no delivery units", root_cause="information_gap")
        units = []
    for unit in units:
        name = unit.get("unit_id") if isinstance(unit, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r"[\w.-]+", name) or name in {".", ".."} or name in seen:
            _add(errors, "delivery_unit_invalid", "unit has a missing, unsafe or duplicate unit_id",
                 root_cause="information_gap", unit_id=name)
            continue
        seen.add(name)
        if unit.get("required") is False:
            continue
        required.append(name)
        before = len(errors)
        packet = packets.get(name)
        if inputs_index and packets and packet is None:
            _add(errors, "inputs_packet_missing", "frozen inputs index omits this required unit",
                 root_cause="information_gap", unit_id=name)
        _check_unit(root, unit, packet, errors, warnings)
        if len(errors) == before:
            wired.append(name)
    if units and not required and not errors:
        _add(errors, "no_selected_page_bindings", "approved inventory has no required delivery units", root_cause="information_gap")
    if wiring_contract:
        try:
            contract_path = _project_file(root, wiring_contract)
            if not contract_path.is_file():
                raise ValueError("wiring contract is missing")
            for error in check_requirements(root, contract_path)["errors"]:
                _add(errors, "required_wiring_unresolved", error["reason"], wiring_id=error["id"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, UnicodeError) as exc:
            _add(errors, "wiring_contract_invalid", str(exc), root_cause="information_gap")
    # The obligation gate also checks this after Base/Slices may have
    # rewritten shared roots. Here G1 stops the incompatible app before
    # the Stage 1 build and device operations.
    from ui_obligation_gate import check_bar_floating_runtime
    from .ui_navigation_wiring import navigation_findings

    runtime = check_bar_floating_runtime(root)
    for finding in runtime.pop("errors"):
        _add(errors, finding["code"], finding["detail"], unit_id=finding["unit_id"], file=finding["file"])
    known_units = [unit for unit in units if isinstance(unit, dict) and unit.get("unit_id") in required]
    for finding in navigation_findings(root, known_units):
        _add(errors, finding["code"], finding["detail"], unit_id=finding["unit_id"], file=finding["file"])
        if finding["unit_id"] in wired:
            wired.remove(finding["unit_id"])
    return {
        "schema_version": 2, "gate": "stage1_ui", "status": "BLOCKED" if errors else "PASS",
        "scope": inventory.get("scope"), "result_scope": "STRUCTURAL_ONLY", "stage1_complete": False,
        "visual_verified": False, "arrival_verified": False, "inventory": inventory_path.relative_to(root).as_posix(),
        "required_units": len(required), "delivered_units": len(wired), "wired_units": wired,
        "runtime_compatibility": runtime,
        "errors": errors, "warnings": warnings, "failure_findings": errors, "policy_gate": "execute.stage1-g1",
    }
