#!/usr/bin/env python3
"""Content-addressed static index for an iOS source tree.

The index is deliberately deterministic.  模型 workers can consume a page
or feature slice from this file instead of reopening every Swift file.  The
index is also safe to keep in ``spec/.i2h/cache`` because its key includes the
source tree, tool implementation, and prompt/template inputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable

try:
    from ios_objc_ui import input_paths as objc_input_paths, scan as scan_objc_ui
    from ios_declaration_scope import PARSER_PATH, SwiftSource, view_kind
    from ios_persistence import collect as persistence_facts, model_input_files
    from ios_color_values import colorset, swift_color
    from ui_obligations import declaration_slice, parse_ui_obligations
except ImportError:  # pragma: no cover - package/installed-tree fallback
    from .ios_objc_ui import input_paths as objc_input_paths, scan as scan_objc_ui
    from .ios_declaration_scope import PARSER_PATH, SwiftSource, view_kind  # type: ignore
    from .ios_persistence import collect as persistence_facts, model_input_files  # type: ignore
    from .ios_color_values import colorset, swift_color  # type: ignore
    from .ui_obligations import declaration_slice, parse_ui_obligations  # type: ignore


TOOL_VERSION = "i2h-source-index/2.5"
SCHEMA_VERSION = 1
DEFAULT_TEMPLATE_GLOBS = ("templates/**/*.md", "references/**/*.md")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_hash(root: Path, files: Iterable[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted({item.resolve() for item in files if item.is_file()}, key=lambda item: item.as_posix()):
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = path.as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def template_hash(skill_root: Path | None = None, template_paths: Iterable[Path] = ()) -> str:
    """Hash reference/template files without depending on their absolute path."""
    files = [Path(path) for path in template_paths]
    if skill_root and skill_root.is_dir():
        for pattern in DEFAULT_TEMPLATE_GLOBS:
            files.extend(skill_root.glob(pattern))
    digest = hashlib.sha256()
    for path in sorted({item.resolve() for item in files if item.is_file()}, key=lambda item: item.as_posix()):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _relative(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _properties(text: str) -> list[dict[str, Any]]:
    pattern = re.compile(
        r"@(?P<wrapper>StateObject|ObservedObject|EnvironmentObject|Environment|Binding|"
        r"State|AppStorage|SceneStorage|FocusState|Published)"
        r"(?:\([^\n)]*\))?\s+(?:(?:private|internal|public|fileprivate)\s+)?"
        r"var\s+(?P<name>[A-Za-z_]\w*)\s*:\s*(?P<type>[^=\n{]+?)"
        r"(?:\s*=\s*(?P<default>[^\n]+))?(?=\n|$)"
    )
    rows = []
    for match in pattern.finditer(text):
        row: dict[str, Any] = {
            "name": match.group("name"),
            "wrapper": "@" + match.group("wrapper"),
            "type": match.group("type").strip(),
            "line": _line(text, match.start()),
        }
        if match.group("default"):
            row["default_value"] = match.group("default").strip()
        rows.append(row)
    return rows


def _declarations(text: str) -> list[dict[str, Any]]:
    pattern = re.compile(
        r"\b(?P<kind>struct|class|enum|protocol|actor|extension)\s+"
        r"(?P<name>[A-Za-z_]\w*)\s*(?::\s*(?P<bases>[^\{\n]+))?"
    )
    return [
        {
            "kind": match.group("kind"),
            "name": match.group("name"),
            "bases": [part.strip() for part in (match.group("bases") or "").split(",") if part.strip()],
            "line": _line(text, match.start()),
            "start_offset": match.start(),
        }
        for match in pattern.finditer(text)
    ]


def _methods(text: str) -> list[dict[str, Any]]:
    pattern = re.compile(r"\b(?:static\s+|class\s+|private\s+|internal\s+|public\s+|mutating\s+|override\s+)*func\s+([A-Za-z_]\w*)\s*\(([^)]*)\)")
    result = []
    for match in pattern.finditer(text):
        result.append({"name": match.group(1), "signature": match.group(0).strip(), "line": _line(text, match.start())})
    return result


def _imports(text: str) -> list[str]:
    return sorted(set(re.findall(r"^\s*import\s+([A-Za-z_][\w.]*)", text, re.MULTILINE)))


def _routes(text: str) -> list[dict[str, Any]]:
    patterns = (
        ("NavigationLink", r"\bNavigationLink\b(?:\s*\([^\n]*?destination:\s*([A-Za-z_]\w*))?"),
        ("navigationDestination", r"\.navigationDestination\s*\([^\n]*?for:\s*([^,\)]+)"),
        ("sheet", r"\.(?:sheet|fullScreenCover)\s*\([^\n]*?"),
        ("route", r"\b(?:case|enum)\s+([A-Za-z_]\w*)")
    )
    result: list[dict[str, Any]] = []
    for kind, pattern in patterns:
        for match in re.finditer(pattern, text):
            destination = next((group.strip() for group in match.groups() if group and group.strip()), None)
            result.append({"kind": kind, "destination": destination, "line": _line(text, match.start())})
    return result


_SYMBOL_LITERAL = r'"([A-Za-z0-9][A-Za-z0-9._-]*)"'
_SYMBOL_CALL = re.compile(
    r'\b(?:Image|UIImage)\s*\(\s*systemName\s*:\s*'
    r'|\bLabel\s*\(\s*"(?P<label>(?:[^"\\]|\\.)*)"\s*,\s*systemImage\s*:\s*'
)
_SYMBOL_CONDITION = re.compile(
    r'\s*([A-Za-z_][\w.]*\s*(?:>=|<=|==|!=|>|<)\s*(?:[A-Za-z_][\w.]*|\d+))'
    r'\s*\?\s*' + _SYMBOL_LITERAL + r'\s*:\s*' + _SYMBOL_LITERAL + r'\s*\)'
)
_SYMBOL_DIRECT = re.compile(_SYMBOL_LITERAL + r'\s*(?=[,)])')
_INLINE_MODIFIER = re.compile(r'\s*\.([A-Za-z_]\w*)\s*\(')
_NUMBER = r'([0-9]+(?:\.[0-9]+)?)'
_MODIFIER_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]')


def _direct_modifiers(text: str, offset: int) -> Iterable[tuple[str, str]]:
    """Walk only modifiers attached to the same literal SwiftUI expression."""
    while match := _INLINE_MODIFIER.match(text, offset):
        depth = 1
        start = match.end()
        for token in _MODIFIER_TOKEN.finditer(text, start):
            if token[0] == '(':
                depth += 1
            elif token[0] == ')':
                depth -= 1
            if depth == 0:
                yield match[1], text[start:token.start()]
                offset = token.end()
                break
        else:
            return


def swift_system_symbol_facts(text: str) -> list[dict[str, Any]]:
    """Extract literal SF Symbols and scoped literal modifiers without guessing dynamic values."""
    hidden = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/', re.S)
    excluded = iter(hidden.finditer(text))
    current = next(excluded, None)
    result: list[dict[str, Any]] = []
    for call in _SYMBOL_CALL.finditer(text):
        while current is not None and current.end() <= call.start():
            current = next(excluded, None)
        if current is not None and current.start() <= call.start():
            continue
        literal = _SYMBOL_DIRECT.match(text, call.end())
        conditional = _SYMBOL_CONDITION.match(text, call.end()) if literal is None else None
        bound = literal or conditional
        if bound is None:
            continue
        facts: dict[str, Any] = {'kind': 'system_symbol', 'line': _line(text, call.start())}
        if (label := call["label"]) and "\\" not in label:
            is_tab = re.search(r"\.tabItem\s*\{\s*$", text[max(0, call.start() - 160):call.start()])
            facts.update(role="tab" if is_tab else "label", label=label)
        modifier_start = bound.end() + 1 if literal else bound.end()
        for name, args in _direct_modifiers(text, modifier_start):
            if name == 'font' and (size := re.match(r'\s*\.system\s*\(\s*size\s*:\s*' + _NUMBER + r'(?=\s*[,)]|\s*$)', args)):
                facts['symbol_font_pt'] = float(size[1])
            elif name == 'frame':
                frame: dict[str, float] = {}
                for field in ('width', 'height', 'minWidth', 'minHeight'):
                    if dimension := re.search(r'(?:^|,)\s*' + field + r'\s*:\s*' + _NUMBER + r'\s*(?=,|$)', args):
                        frame[field] = float(dimension[1])
                if frame:
                    facts['frame_pt'] = frame
            elif name in ('foregroundStyle', 'foregroundColor') and re.fullmatch(r'\s*\.?[A-Za-z_][\w.]*\s*', args):
                facts['foreground_expression'] = args.strip()
        if literal is not None:
            result.append({**facts, 'name': literal[1]})
        else:
            condition, enabled, other = conditional.groups()
            result.append({**facts, 'name': enabled, 'condition': condition, 'when': True})
            result.append({**facts, 'name': other, 'condition': condition, 'when': False})
    return result



_PRIMARY_BUTTON_TARGETS = {
    "arrow.right": "arrow_right",
    "play.fill": "play_fill",
    "timer": "timer",
    "pencil.line": "pencil_line",
    "checkmark": "checkmark",
}
_LABEL_SYMBOL_TARGETS = {"photo": "picture"}
_SWIFT_TRIVIA = re.compile(r'(?P<comment>//[^\r\n]*|/\*)|(?P<fence>#{0,})(?P<quote>"""|")')
_SWIFT_INTERPOLATION = re.compile(_SWIFT_TRIVIA.pattern + r"|(?P<paren>[()])")
_SWIFT_BLOCK_DELIMITER = re.compile(r"/\*|\*/")
_PRIMARY_BUTTON = re.compile(r"\bstruct\s+PrimaryButton\s*:\s*View\s*\{")
_SYMBOL_DEFAULT = re.compile(r'\bvar\s+symbol\s*:\s*String\s*=\s*' + _SYMBOL_LITERAL + r"(?=[ \t]*(?:[;\r\n}]|$))")
_PRIMARY_BUTTON_CALL = re.compile(r"(?<![\w.])PrimaryButton\s*\(\s*title\s*:")
_PRIMARY_BUTTON_ARGUMENTS = re.compile(
    r'\s*"(?P<label>[^"\\\r\n]+)"\s*(?:,\s*symbol\s*:\s*'
    + _SYMBOL_LITERAL + r'\s*)?\)'
)


def _swift_interpolation_end(text: str, start: int) -> int:
    depth = 1
    while (token := _SWIFT_INTERPOLATION.search(text, start)) is not None:
        if token["paren"]:
            depth += 1 if token["paren"] == "(" else -1
            if depth == 0:
                return token.end()
            start = token.end()
        else:
            start = _swift_trivia_end(text, token)
    return len(text)


def _swift_trivia_end(text: str, start: re.Match) -> int:
    if start["comment"]:
        if start[0] != "/*":
            return start.end()
        depth = 1
        for token in _SWIFT_BLOCK_DELIMITER.finditer(text, start.end()):
            depth += 1 if token[0] == "/*" else -1
            if depth == 0:
                return token.end()
        return len(text)
    closing = start["quote"] + start["fence"]
    escape = "\\" + start["fence"]
    terminators = re.compile(re.escape(closing) + "|" + re.escape(escape))
    cursor = start.end()
    while (token := terminators.search(text, cursor)) is not None:
        if token[0] == closing:
            return token.end()
        cursor = (_swift_interpolation_end(text, token.end() + 1)
                  if text[token.end():token.end() + 1] == "(" else token.end() + 1)
    return len(text)


def _mask_swift(text: str, keep_literals: bool) -> str:
    pieces = []
    cursor = 0
    while (match := _SWIFT_TRIVIA.search(text, cursor)) is not None:
        end = _swift_trivia_end(text, match)
        pieces.append(text[cursor:match.start()])
        original = text[match.start():end]
        pieces.append(original if keep_literals and not match["comment"] else re.sub(r"[^\r\n]", " ", original))
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def _share_link_facts(text: str, line_offset: int) -> list[dict[str, Any]]:
    code = _mask_swift(text, keep_literals=False)
    literals = _mask_swift(text, keep_literals=True)
    facts = []
    for call in re.finditer(r"(?<![\w.])(?:SwiftUI\.)?ShareLink\s*\(\s*(items?)\s*:", code):
        row = {"line": _line(text, call.start()) + line_offset, "payload_argument": call[1]}
        depth = 1
        for token in _MODIFIER_TOKEN.finditer(code, call.end()):
            depth += (token[0] == "(") - (token[0] == ")")
            if depth == 0:
                label = re.match(r'\s*\{\s*(?:Label|Text)\s*\(\s*"([^"\\\r\n]+)"\s*(?=[,)])',
                                 literals[token.end():])
                if label:
                    row["label"] = label[1]
                facts.append(row)
                break
    return facts


def _text_style(modifiers, named_colors):
    colors = [args for name, args in modifiers if name in {'foregroundColor', 'foregroundStyle'}]
    fonts = [args for name, args in modifiers if name == 'font']
    result = {'color': {'basis': 'platform_or_inherited'}, 'size': {'basis': 'platform_or_inherited'}}
    if len(colors) == 1:
        expression = colors[0].strip()
        if value := swift_color(expression):
            result['color'] = {'basis': 'swift_srgb', 'values': {'light': value, 'dark': value}}
        elif name := re.fullmatch(r'(?:SwiftUI\.)?Color\(\s*"([^"\\]+)"\s*\)', expression):
            result['color'] = named_colors.get(name[1], {'basis': 'unresolved_source', 'expression': expression})
        else:
            result['color'] = {'basis': 'unresolved_source', 'expression': expression}
    if len(fonts) == 1:
        expression = fonts[0].strip()
        font = re.match(r'(?:Font)?\.system\s*\(\s*size\s*:\s*' + _NUMBER + r'\s*(?=[,)])', expression)
        if font and float(font[1]) > 0:
            result['size'] = {'basis': 'swift_fixed_size', 'value_pt': float(font[1])}
        else:
            result['size'] = {'basis': 'unresolved_source', 'expression': expression}
    return result


def _text_style_facts(text, path, named_colors):
    masked = _mask_swift(text, keep_literals=False)
    literals = _mask_swift(text, keep_literals=True)
    facts, prompt_offsets = [], set()
    for call in re.finditer(r'(?<![\w.])(?:SwiftUI\.)?(TextField|SecureField|Text)\s*\(', masked):
        if call.start() in prompt_offsets:
            continue
        depth = 1
        for token in _MODIFIER_TOKEN.finditer(masked, call.end()):
            depth += (token[0] == '(') - (token[0] == ')')
            if depth == 0:
                break
        else:
            continue
        end = token.end()
        control = call[1]
        modifiers = list(_direct_modifiers(literals, end))
        style = _text_style(modifiers, named_colors)
        if control == 'Text' and not any(name in {'font', 'foregroundColor', 'foregroundStyle'} for name, _ in modifiers):
            continue
        label = re.match(r'\s*"([^"\\]*)"', literals[call.end():end])
        display = label[1] if label else None
        prompt = None
        if control != 'Text':
            prompt_call = re.search(r'\bprompt\s*:\s*((?:SwiftUI\.)?Text)\s*\(', masked[call.end():end])
            if prompt_call is not None:
                prompt_offsets.add(call.end() + prompt_call.start(1))
                prompt_start = call.end() + prompt_call.end()
                if prompt_text := re.match(r'\s*"([^"\\]*)"\s*\)', literals[prompt_start:end]):
                    prompt_end = prompt_start + prompt_text.end()
                    prompt = {'text': prompt_text[1],
                              **_text_style(list(_direct_modifiers(literals[:end - 1], prompt_end)), named_colors)}
            elif display and not re.search(r'\bprompt\s*:', masked[call.end():end]):
                prompt = {'text': display, **_text_style([], named_colors)}
        if (prompt is None or not prompt['text']) and not any(
                row['basis'] != 'platform_or_inherited' for row in style.values()):
            continue
        line = _line(text, call.start())
        identifier = _sha256_bytes(f'{path}:{line}:{call.start()}'.encode())[:12]
        facts.append({
            'id': f'i2h-text-style-{identifier}', 'line': line, 'control': control, 'label': display, 'text': style,
            **({'placeholder': prompt} if prompt and prompt['text'] else {}),
        })
    return facts


_TOOLBAR_BUTTONS = re.compile(r"\bToolbarItem(?:Group)?\s*\(\s*placement\s*:\s*\.([A-Za-z_]\w*)\s*\)\s*\{")
_BUTTON_SURFACE = re.compile(r"(?<![\w.])(?:SwiftUI\.)?Button\s*([({])")
_BUTTON_GROUP = re.compile(r"\b(?:VStack|HStack|ZStack|Group|Section|Form|NavigationStack|List|Grid|ScrollView|LazyVStack|LazyHStack)\s*([({])")


def _button_surface_facts(text, path, named_colors):
    lex = SwiftSource(text).lex
    code, literals, pairs = lex.code, lex.uncommented, lex.pairs
    toolbars = [(call.end(), pairs[call.end() - 1]) for call in re.finditer(r"\.toolbar\s*\{", code)
                if call.end() - 1 in pairs]
    placements = []
    for item in _TOOLBAR_BUTTONS.finditer(code):
        end = pairs.get(item.end() - 1)
        if end is None or not any(start <= item.start() < end < stop for start, stop in toolbars):
            continue
        settings = dict(_direct_modifiers(literals, end + 1))
        if settings.get('sharedBackgroundVisibility', '').strip() != '.hidden':
            placements.append((item.end(), end, item[1]))
    groups = []
    for group in _BUTTON_GROUP.finditer(code):
        opening = group.end() - 1
        if group[1] == '(':
            after = pairs.get(opening, -1) + 1
            if not after or not (block := re.match(r"\s*\{", code[after:])):
                continue
            opening = after + block.end() - 1
        stop = pairs.get(opening)
        if stop is not None and (style := dict(_direct_modifiers(literals, stop + 1)).get('buttonStyle')):
            groups.append((opening, stop, style.strip()))
    facts = []
    for call in _BUTTON_SURFACE.finditer(code):
        end = pairs.get(call.end() - 1, -1) + 1
        if not end:
            continue
        placement = next((role for start, stop, role in placements
                          if start <= call.start() < stop and not code[start:call.start()].strip()), None)
        label = re.match(r'\s*"([^"\\\r\n]+)"\s*(?=[,)])', literals[call.end():end]) if call[1] == '(' else None
        if call[1] == '(' and (closure := re.match(r"\s*\{", code[end:])):
            end = pairs.get(end + closure.end() - 1, end - 1) + 1
        if label_body := re.match(r"\s*label\s*:\s*\{", code[end:]):
            start = end + label_body.end()
            end = pairs.get(start - 1, end - 1) + 1
            label = re.match(r'\s*(?:Label|Text)\s*\(\s*"([^"\\\r\n]+)"', literals[start:end])
        modifiers = dict(_direct_modifiers(literals, end))
        inherited = next((style for left, right, style in reversed(groups) if left < call.start() < right), '.automatic')
        style = modifiers.get('buttonStyle', inherited).strip()
        glass = modifiers.get('glassEffect')
        if re.fullmatch(r'(?:\.glass|(?:SwiftUI\.)?GlassButtonStyle)\s*\(\s*\.identity\s*\)', style):
            style = '.plain'
        if glass is not None and re.match(r'\s*\.identity\b', glass):
            glass = None
        if style == '.glassProminent' or re.fullmatch(r'(?:SwiftUI\.)?GlassProminentButtonStyle\s*\(\s*\)', style):
            variant, basis = 'prominent', 'explicit_button_style'
        elif style == '.glass' or re.fullmatch(r'(?:\.glass|(?:SwiftUI\.)?GlassButtonStyle)\s*\(.*\)', style, re.S):
            variant, basis = 'regular', 'explicit_button_style'
        elif glass is not None:
            variant, basis = 'custom_surface', 'explicit_glass_effect'
        elif placement and style == '.automatic':
            variant, basis = 'system_toolbar', 'native_toolbar_context'
        else:
            continue
        line = _line(text, call.start())
        row = {
            'id': 'i2h-button-surface-' + _sha256_bytes(f'{path}:{line}:{call.start()}'.encode())[:12],
            'line': line, 'variant': variant, 'basis': basis, 'label': label[1] if label else None,
            **({'placement': placement} if placement else {}),
        }
        if basis == 'explicit_button_style':
            row['style_expression'] = style
            row['style_scope'] = 'button' if 'buttonStyle' in modifiers else 'container'
        for name in ('buttonBorderShape', 'controlSize', 'disabled', 'glassEffect'):
            if name in modifiers:
                row[name] = modifiers[name].strip()
        if tint := modifiers.get('tint'):
            row['tint'] = _text_style([('foregroundStyle', tint)], named_colors)['color']
        facts.append(row)
    return facts


def _named_colors(root, paths):
    groups = {}
    for path in paths:
        groups.setdefault(path.parent.stem, []).append(path)
    values = {}
    for name, matches in groups.items():
        if len(matches) != 1:
            continue
        path, = matches
        try:
            palette = colorset(path)
        except (OSError, KeyError, TypeError, ValueError):
            continue
        values[name] = {'basis': 'asset_srgb', 'values': palette,
                        'source': {'file': _relative(path, root), 'line': 1, 'sha256': _sha256_file(path)}}
    return values


def _drawing_components(texts: dict[Path, str], root: Path) -> dict[str, dict[str, Any]]:
    """Index unambiguous top-level views with a direct Canvas or local Shape call."""
    definitions = {}
    for path, text in texts.items():
        code = _mask_swift(text, keep_literals=False)
        depth, previous = 0, 0
        for row in _declarations(code):
            start = row["start_offset"]
            prefix = code[previous:start]
            depth += prefix.count("{") - prefix.count("}")
            previous = start
            if depth == 0 and row["kind"] != "extension":
                definitions.setdefault(row["name"], []).append((path, code, row))
    unique = {name: group[0] for name, group in definitions.items() if len(group) == 1}
    shapes = {name: (path, row) for name, (path, _, row) in unique.items() if "Shape" in row["bases"]}
    if shapes:
        shape_call = re.compile(r"(?<![\w.])(" + "|".join(map(re.escape, shapes)) + r")\s*\(")
    components = {}
    for name, (path, code, row) in unique.items():
        if "View" not in row["bases"]:
            continue
        body = declaration_slice(code, row["start_offset"])
        used = sorted({match[1] for match in shape_call.finditer(body)}) if shapes else []
        # Same-file Shape resolution is deterministic for common fileprivate
        # drawing helpers. Cross-file or qualified type lookup needs review.
        used = [shape for shape in used if shapes[shape][0] == path]
        if not used and not re.search(r"\bCanvas\s*(?:\(|\{)", body):
            continue
        file = _relative(path, root)
        components[name] = {
            "component": name, "definition": {"file": file, "line": row["line"]},
            "shape_definitions": [{"name": shape, "file": file, "line": shapes[shape][1]["line"]}
                                  for shape in used],
        }
    return components


def _drawing_calls(text: str, offset: int, components: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    if not components:
        return []
    names = "|".join(map(re.escape, components))
    calls = re.compile(r"(?<![\w.])(" + names + r")\s*\(")
    code = _mask_swift(text, keep_literals=False)
    literals = _mask_swift(text, keep_literals=True)
    facts = []
    for call in calls.finditer(code):
        depth = 1
        for token in re.finditer(r"[()]", code[call.end():]):
            depth += 1 if token[0] == "(" else -1
            if depth == 0:
                end = call.end() + token.start()
                break
        else:
            continue
        info = {**components[call[1]], "line": offset + _line(text, call.start())}
        arguments = literals[call.end():end].strip()
        if len(arguments) <= 240:
            info["arguments"] = arguments
        for modifier, value in _direct_modifiers(literals, end + 1):
            if modifier != "frame":
                continue
            size = re.fullmatch(r"\s*width:\s*" + _NUMBER + r"\s*,\s*height:\s*" + _NUMBER + r"\s*", value)
            if size:
                info["frame_pt"] = {"width": float(size[1]), "height": float(size[2])}
            break
        facts.append(info)
    return facts


def _primary_button_definition(texts: dict[Path, str], root: Path) -> dict[str, Any] | None:
    definitions = []
    for path, text in texts.items():
        if "PrimaryButton" not in text:
            continue
        code = _mask_swift(text, keep_literals=False)
        for declaration in _PRIMARY_BUTTON.finditer(code):
            body = declaration_slice(code, declaration.start())
            if not re.search(r"\bImage\s*\(\s*systemName\s*:\s*symbol\s*\)", body):
                continue
            literal_body = _mask_swift(text[declaration.start():declaration.start() + len(body)], keep_literals=True)
            if default := _SYMBOL_DEFAULT.search(literal_body):
                definitions.append({
                    "file": _relative(path, root),
                    "line": _line(text, declaration.start() + default.start()),
                    "default_symbol": default[1],
                })
    return definitions[0] if len(definitions) == 1 else None


def _primary_button_facts(text: str, line_offset: int, definition: dict[str, Any]) -> list[dict[str, Any]]:
    code = _mask_swift(text, keep_literals=False)
    literals = _mask_swift(text, keep_literals=True)
    result = []
    for call in _PRIMARY_BUTTON_CALL.finditer(code):
        if args := _PRIMARY_BUTTON_ARGUMENTS.match(literals, call.end()):
            source_symbol = args[2] or definition["default_symbol"]
            target = _PRIMARY_BUTTON_TARGETS.get(source_symbol)
            result.append({
                "role": "primary_button", "line": line_offset + _line(text, call.start()),
                "label": args["label"], "source_symbol": source_symbol,
                "origin": "explicit" if args[2] else "component_default",
                "component_definition": definition,
                **({"target_symbol": target} if target else {}),
            })
    return result


def _flat_matches(pattern, code: str) -> Iterable[re.Match]:
    """Find declaration-level tokens, with literals and comments already masked."""
    delimiters = iter(re.finditer(r"[(){}\[\]]", code))
    token = next(delimiters, None)
    depth = 0
    for match in re.finditer(pattern, code):
        while token is not None and token.start() < match.start():
            depth += 1 if token[0] in "({[" else -1
            token = next(delimiters, None)
        if depth == 0:
            yield match


def _conditional_positions(code: str) -> list[tuple[int, int]]:
    """Leave compiler-selected definitions and uses unresolved."""
    regions = []
    starts = []
    for directive in re.finditer(r"(?m)^[ \t]*#(if|endif)\b", code):
        if directive[1] == "if":
            starts.append(directive.start())
        elif starts:
            regions.append((starts.pop(), directive.end()))
    regions.extend((start, len(code)) for start in starts)
    return regions


def _asset_icon_catalog(root: Path) -> tuple[dict[str, dict], str]:
    """Index unnamespaced source images with a unique, usable target name."""
    excluded = {".git", ".i2h", ".migbot", "spec", "build", "DerivedData", "Tests"}
    names: dict[str, list[dict]] = {}
    digest_rows = []
    for asset in sorted(root.rglob("*.imageset")):
        if excluded.intersection(asset.relative_to(root).parts) or not asset.resolve().is_relative_to(root):
            continue
        ancestors = [folder for folder in asset.parents if folder != root and folder.is_relative_to(root)]
        if not any(folder.suffix == ".xcassets" for folder in ancestors):
            continue
        namespaced = False
        for folder in ancestors:
            try:
                metadata = json.loads((folder / "Contents.json").read_bytes())
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                namespaced = True
                break
            properties = metadata.get("properties", {}) if isinstance(metadata, dict) else None
            if not isinstance(properties, dict) or properties.get("provides-namespace") is True:
                namespaced = True
                break
        if namespaced:
            continue
        contents = asset / "Contents.json"
        name = asset.stem
        target = name.lower().replace("-", "_")
        valid = False
        manifest_hash = None
        try:
            if not contents.resolve().is_relative_to(asset.resolve()):
                continue
            raw = contents.read_bytes()
            manifest_hash = _sha256_bytes(raw)
            manifest = json.loads(raw)
            variants = [item.get("filename") for item in manifest.get("images", [])
                        if isinstance(item, dict) and "filename" in item]
            valid = bool(variants) and all(
                isinstance(filename, str) and Path(filename).name == filename
                and (asset / filename).resolve().is_relative_to(asset.resolve())
                and (asset / filename).is_file() for filename in variants
            )
        except (OSError, TypeError, ValueError, AttributeError):
            pass
        ref = {"file": contents.relative_to(root).as_posix(), "line": 1}
        digest_rows.append((ref["file"], manifest_hash, valid))
        if re.fullmatch(r"[a-z][a-z0-9_]*", target):
            names.setdefault(target, []).append({"source_asset": name, "target_media": target,
                                                 "asset_definition": ref, "valid": valid})
    catalog = {entries[0]["source_asset"]: {k: v for k, v in entries[0].items() if k != "valid"}
               for entries in names.values() if len(entries) == 1 and entries[0]["valid"]}
    return catalog, _sha256_bytes(json.dumps(digest_rows, ensure_ascii=False).encode("utf-8"))


def _switch_value(expression: str, raw_value: str) -> str | None:
    literal = re.fullmatch(r'"([A-Za-z][A-Za-z0-9_-]*)"', expression)
    if literal:
        return literal[1]
    if re.fullmatch(r"(?:self\s*\.\s*)?rawValue", expression):
        return raw_value
    template = re.fullmatch(r'"([A-Za-z0-9_-]*)\\\(\s*(?:self\s*\.\s*)?rawValue\s*\)([A-Za-z0-9_-]*)"', expression)
    return template[1] + raw_value + template[2] if template else None


def _enum_icon_assets(text: str, property_name: str) -> dict[str, str]:
    code = _mask_swift(text, keep_literals=False)
    literals = _mask_swift(text, keep_literals=True)
    if re.search(r"(?m)^\s*#(?:if|elseif|else|endif)\b", code):
        return {}
    cases = {}
    for declaration in _flat_matches(r"\bcase\b[^;\r\n{}]*", code):
        row = literals[declaration.start():declaration.end()][4:].strip()
        for item in row.split(","):
            case = re.fullmatch(r'\s*([A-Za-z_]\w*)(?:\s*=\s*"([A-Za-z0-9_-]+)")?\s*', item)
            if case is not None:
                if case[1] in cases:
                    return {}
                cases[case[1]] = case[2] if case[2] is not None else case[1]
    accessors = list(_flat_matches(rf"\bvar\s+{re.escape(property_name)}\s*:\s*String\s*\{{", code))
    if len(accessors) != 1:
        return {}
    start = accessors[0].end() - 1
    block = declaration_slice(code, start)
    accessor = literals[start + 1:start + len(block) - 1].strip()
    dispatch = re.match(r"switch\s+self\s*\{", accessor)
    if dispatch is None:
        expression = re.sub(r"^return\s+", "", accessor).rstrip(";").strip()
        return {key: asset for key, raw in cases.items() if (asset := _switch_value(expression, raw)) is not None}
    block = declaration_slice(_mask_swift(accessor, keep_literals=False), dispatch.end() - 1)
    switch = accessor[dispatch.end():dispatch.end() + len(block) - 2]
    if accessor[dispatch.end() + len(switch) + 1:].strip():
        return {}
    labels = list(_flat_matches(r"\b(?:case\s+[^:\r\n]+|default)\s*:", _mask_swift(switch, keep_literals=False)))
    overrides = {}
    default = None
    for index, label in enumerate(labels):
        stop = labels[index + 1].start() if index + 1 < len(labels) else len(switch)
        expression = re.sub(r"^return\s+", "", switch[label.end():stop].strip()).rstrip(";").strip()
        name = label[0][:-1].strip()
        if name == "default":
            if default is not None:
                return {}
            default = expression
            continue
        members = name.removeprefix("case").strip()
        if not re.fullmatch(r"\.\w+(?:\s*,\s*\.\w+)*", members):
            # A conditional or destructured pattern may override any member.
            return {}
        for member in re.findall(r"\.(\w+)", members):
            if member in overrides:
                return {}
            overrides[member] = expression
    return {key: asset for key, raw in cases.items()
            if (asset := _switch_value(overrides.get(key, default) or "", raw)) is not None}


def _asset_icon_definitions(texts: dict[Path, str], root: Path) -> dict[str, dict]:
    declarations: dict[str, list[tuple]] = {}
    for path, text in texts.items():
        code = _mask_swift(text, keep_literals=False)
        conditional = _conditional_positions(code)
        flats = {match.start() for match in _flat_matches(r"\b(?:struct|class|enum|protocol|actor|extension)\s+\w+", code)}
        for row in _declarations(code):
            if row["start_offset"] in flats:
                span = declaration_slice(code, row["start_offset"])
                body_start = span.find("{")
                if body_start < 0 or not span.endswith("}"):
                    continue
                body_offset = row["start_offset"] + body_start + 1
                declaration = {**row, "body": text[body_offset:row["start_offset"] + len(span) - 1],
                               "conditional": any(start <= row["start_offset"] < stop for start, stop in conditional)}
                declarations.setdefault(row["name"], []).append((path, declaration))
    wrappers = {}
    for name, candidates in declarations.items():
        definitions = [(path, row) for path, row in candidates if row["kind"] != "extension"]
        found = []
        for path, row in definitions:
            if row["kind"] != "struct" or not ({"View", "SwiftUI.View"} & set(row["bases"])):
                continue
            code = _mask_swift(row["body"], keep_literals=False)
            view = next(_flat_matches(r"\bvar\s+body\s*:\s*some\s+(?:SwiftUI\.)?View\s*\{", code), None)
            if view is None:
                continue
            rendering = declaration_slice(code, view.end() - 1)
            image = re.match(r"\{\s*(?:SwiftUI\.)?Image\s*\(\s*(?:self\s*\.\s*)?(\w+)\s*\.\s*(\w+)\s*\)", rendering)
            if image is None or not any(modifier == "renderingMode" and value.strip() == ".template"
                                        for modifier, value in _direct_modifiers(rendering, image.end())):
                continue
            field, accessor = image.groups()
            fields = list(_flat_matches(rf"\blet\s+{re.escape(field)}\s*:\s*(\w+)\s*(?=[;\r\n}}])", code))
            enum = fields[0][1] if len(fields) == 1 else None
            enum_defs = [item for _, item in declarations.get(enum, []) if item["kind"] != "extension"]
            values = {}
            if (len(enum_defs) == 1 and enum_defs[0]["kind"] == "enum" and "String" in enum_defs[0]["bases"]
                    and not row["conditional"] and not enum_defs[0]["conditional"]
                    and len(candidates) == 1 and not re.search(r"(?<![.\w])init\s*\(", code)
                    and not re.search(r"(?m)^\s*#(?:if|elseif|else|endif)\b", code)):
                values = _enum_icon_assets(enum_defs[0]["body"], accessor)
            found.append({"field": field, "enum": enum, "values": values,
                          "component_definition": {"file": _relative(path, root), "line": row["line"]}})
        if found:
            wrappers[name] = found[0] if len(found) == 1 else {
                "field": found[0]["field"], "enum": None, "values": {},
                "component_candidates": [item["component_definition"] for item in found],
            }
    return wrappers


def _asset_icon_calls(text: str, file: str, wrappers: dict[str, dict], catalog: dict[str, dict]) -> list[dict]:
    if not wrappers:
        return []
    code = _mask_swift(text, keep_literals=False)
    conditional = _conditional_positions(code)
    literals = _mask_swift(text, keep_literals=True)
    group = "|".join(map(re.escape, sorted(wrappers)))
    rows = []
    for call in re.finditer(rf"(?<![\w.])({group})\s*\(", code):
        depth = 1
        field_start = call.end()
        arguments = []
        for token in re.compile(r"[(){}\[\],]").finditer(code, call.end()):
            if depth == 1 and token[0] in ",)":
                arguments.append(literals[field_start:token.start()].strip())
                field_start = token.end()
            depth += (token[0] in "({[") - (token[0] in ")}]")
            if depth == 0:
                break
        else:
            continue
        wrapper = wrappers[call[1]]
        field = wrapper["field"]
        expression = next((item.partition(":")[2].strip() for item in arguments
                           if item.partition(":")[0].strip() == field), "")
        enum = wrapper["enum"]
        selected = re.fullmatch(rf"(?:(?:{re.escape(enum)})\s*)?\.\s*([A-Za-z_]\w*)", expression) if enum else None
        line = _line(text, call.start())
        column = call.start() - text.rfind("\n", 0, call.start())
        icon_id = "i2h-icon-" + _sha256_bytes(f"{file}:{line}:{column}".encode("utf-8"))[:12]
        row = {"icon_id": icon_id, "line": line, "_offset": call.start()}
        for key in ("component_definition", "component_candidates"):
            if key in wrapper:
                row[key] = wrapper[key]
        asset = wrapper["values"].get(selected[1]) if selected else None
        in_conditional = any(start <= call.start() < stop for start, stop in conditional)
        if asset in catalog and not in_conditional:
            row.update(catalog[asset])
        else:
            row.update(expression=(expression or "(no explicit icon argument)")[:240],
                       reason="source_asset_missing_or_ambiguous" if asset else "source_icon_expression_unresolved")
            if "component_candidates" in wrapper:
                row["reason"] = "source_icon_component_ambiguous"
            elif in_conditional:
                row["reason"] = "source_icon_conditional_compilation"
            if asset:
                row["source_asset"] = asset
        rows.append(row)
    return rows


_MIGRATION_PATTERNS = {
    "navigation": r"@Environment\s*\(\s*\\\.(?:dismiss|presentationMode)\s*\)|\.navigationDestination\s*\(",
    "state": r"@(?:State|StateObject|ObservedObject|Binding|EnvironmentObject|Observable|Published)\b",
    "layout": r"\b(?:HStack|VStack|ZStack|Spacer)\s*\(|\.(?:frame|layoutPriority|fixedSize|alignmentGuide)\s*\(",
    "list": r"\b(?:List|LazyVStack|LazyHStack|LazyVGrid|LazyHGrid|ForEach|UITableView|UICollectionView)\b",
    "composition": r"@ViewBuilder\b|\.contentShape\s*\(",
    "lifecycle": r"\.task\s*\(\s*id\s*:|\bfunc\s+view(?:DidLoad|WillAppear|DidDisappear)\b",
    "data": r"\b(?:Int64|UInt64|Decimal|URLSessionDelegate|URLSessionTaskDelegate|decodeIfPresent)\b",
}
_LAYOUT_MODIFIER = re.compile(r"\.(frame|padding|background|overlay|clipShape|contentShape|onTapGesture)\s*\(")


def _migration_review_facts(text: str, line_offset: int) -> dict[str, Any]:
    """Record source syntax for scoped review without inferring platform equivalence."""
    code = _mask_swift(text, keep_literals=False)
    findings = {}
    for kind, pattern in _MIGRATION_PATTERNS.items():
        anchors = []
        for match in re.finditer(pattern, code):
            line = _line(code, match.start()) + line_offset
            syntax = re.sub(r"\s+", " ", match[0].strip())
            if kind == "layout":
                arguments = re.match(r"[ \t\r\n]*([^(){}\[\]]{0,120})\)", code[match.end():])
                if arguments:
                    syntax += re.sub(r"\s+", " ", arguments[1].strip()) + ")"
            anchors.append({"line": line, "syntax": syntax})
        if anchors:
            findings[kind] = anchors

    chains = []
    modifiers = []
    previous_end = 0
    for match in _LAYOUT_MODIFIER.finditer(code):
        if match.start() < previous_end:
            continue
        if code[previous_end:match.start()].strip():
            if len(modifiers) > 1:
                chains.append(modifiers)
            modifiers = []
        depth = 1
        for token in _MODIFIER_TOKEN.finditer(code, match.end()):
            depth += (token[0] == "(") - (token[0] == ")")
            if depth == 0:
                modifiers.append({"line": _line(code, match.start()) + line_offset, "syntax": match[1]})
                previous_end = token.end()
                break
    if len(modifiers) > 1:
        chains.append(modifiers)
    if chains:
        findings["modifier_chains"] = chains
    return findings


def view_ui_obligations(
    text: str, line_offset: int, primary_button: dict[str, Any] | None = None,
) -> dict[str, Any]:
    obligations = parse_ui_obligations(text, line_offset=line_offset)
    if review := _migration_review_facts(text, line_offset):
        obligations["migration_review"] = review
    facts = swift_system_symbol_facts(text)
    fidelity = []
    for fact in facts:
        source_line = fact["line"] + line_offset
        if fact.get("role") == "tab" and fact["name"] == "square.stack.3d.up":
            fidelity.append({
                "role": "tab", "line": source_line, "label": fact["label"],
                "source_symbol": fact["name"], "target_symbol": "square_stack_3d_fill",
            })
        if fact.get("role") == "label" and "condition" not in fact:
            label = {"role": "label", "line": source_line, "label": fact["label"], "source_symbol": fact["name"]}
            if target := _LABEL_SYMBOL_TARGETS.get(fact["name"]):
                label["target_symbol"] = target
            fidelity.append(label)
        if fact["name"] != "star.fill" or fact.get("when") is not True:
            continue
        alternate = any(
            row["name"] == "star" and row["line"] == fact["line"]
            and row.get("condition") == fact["condition"] and row.get("when") is False
            for row in facts
        )
        frame = fact.get("frame_pt", {})
        size = fact.get("symbol_font_pt")
        button_label = re.search(r"\bButton\s*\{[^{}]*\}\s*label:\s*\{\s*$",
                                 "\n".join(text.splitlines()[:fact["line"] - 1]))
        if (alternate and ">=" in fact["condition"] and button_label and size
                and frame.get("minWidth") and frame.get("minHeight")):
            fidelity.append({
                "role": "rating", "line": source_line, "condition": fact["condition"],
                "source_symbols": ["star.fill", "star"], "target_symbols": ["star_fill", "star"],
                "symbol_font_pt": size, "minimum_button_pt": [frame["minWidth"], frame["minHeight"]],
            })
    if primary_button and "PrimaryButton" in text:
        fidelity.extend(_primary_button_facts(text, line_offset, primary_button))
    if fidelity:
        obligations["system_symbol_fidelity"] = fidelity
    date_formats = [
        {"line": _line(text, match.start()) + line_offset,
         "value_path": re.sub(r"\s+", "", match["value"]),
         "slot": "text" if match["text"] else "subtitle",
         "date_style": match["date"], "time_style": match["time"]}
        for match in re.finditer(
            r"(?<![\w.])(?:(?P<text>Text)\s*\(\s*|SectionHeading\s*\(\s*title\s*:\s*,\s*subtitle\s*:\s*)"
            r"(?P<value>[A-Za-z_]\w*(?:\s*\.\s*\w+)*)\s*\.\s*formatted\s*\(\s*"
            r"date\s*:\s*\.(?P<date>omitted|numeric|abbreviated|long|complete)\s*,\s*"
            r"time\s*:\s*\.(?P<time>omitted|shortened|standard|complete)\s*\)\s*(?=[,)])",
            _mask_swift(text, keep_literals=False),
        )
    ]
    if date_formats:
        obligations["date_format_calls"] = date_formats
    if share_links := _share_link_facts(text, line_offset):
        obligations["share_link_calls"] = share_links
    return obligations

def _resources(text: str) -> list[dict[str, Any]]:
    patterns = {
        "image": r"\bImage\s*\(\s*\"([^\"]+)\"|\bUIImage\s*\(named:\s*\"([^\"]+)\"",
        "color": r"\bColor\s*\(\s*\"([^\"]+)\"",
        "localization": r"\bNSLocalizedString\s*\(\s*\"([^\"]+)\"",
    }
    result: list[dict[str, Any]] = []
    for kind, pattern in patterns.items():
        for match in re.finditer(pattern, text):
            name = next((group for group in match.groups() if group), None)
            if name:
                result.append({"kind": kind, "name": name, "line": _line(text, match.start())})
    result.extend(swift_system_symbol_facts(text))
    return result


def classify_view_surface(name: str, bases: Iterable[str], relative_path: str, text: str) -> str:
    """Separate navigable screens from reusable SwiftUI view components."""
    base_text = " ".join(bases)
    if any(token in base_text for token in ("UIViewRepresentable", "NSViewRepresentable", "ViewModifier")):
        return "shared_component"
    if name.endswith(("Row", "Cell", "Card", "Button", "Pill", "Badge", "Header", "Footer")):
        return "shared_component"
    path_parts = {part.lower() for part in Path(relative_path).parts}
    screen_path = bool(path_parts & {"views", "screens", "pages", "viewcontrollers"})
    component_path = bool(path_parts & {"components", "design", "services", "widgets"})
    if name == "RootView":
        return "screen"
    if name.endswith("ViewController"):
        return "screen"
    if "UIViewController" in base_text:
        return "shared_component"
    if screen_path and not component_path and "View" in base_text:
        return "screen"
    if name.endswith("View") and any(token in text for token in ("NavigationStack", "TabView", "navigationDestination")):
        return "screen"
    return "shared_component"


def scoped_view_declarations(source: SwiftSource):
    for row in source.declarations:
        if row["kind"] in {"struct", "class"}:
            bases = source.bases_for(row)
            if kind := view_kind(bases):
                yield row, bases, kind


def _read_swift_files(root: Path) -> list[Path]:
    return [
        path for path in sorted(root.rglob("*.swift"))
        if "Tests" not in path.parts and not path.name.endswith("Tests.swift") and ".git" not in path.parts
    ]


def _uikit_bridges(root: Path, sources: dict[Path, SwiftSource]) -> dict[str, dict]:
    bridges: dict[str, list[dict]] = {}
    declarations: dict[str, int] = {}
    for path, source in sources.items():
        for declaration in source.declarations:
            if declaration["kind"] == "extension":
                continue
            name = declaration["name"]
            declarations[name] = declarations.get(name, 0) + 1
            candidates = {base.removeprefix("SwiftUI.") for base in source.bases_for(declaration)}
            kinds = candidates & {"UIViewRepresentable", "UIViewControllerRepresentable"}
            if len(kinds) != 1:
                continue
            kind, = kinds
            stem = kind.removesuffix("Representable")
            roles = {f"make{stem}": "create", f"update{stem}": "update",
                     f"dismantle{stem}": "teardown", "makeCoordinator": "coordinator",
                     "sizeThatFits": "size_proposal"}
            code = source.owned_text(declaration, code=True)
            methods = [
                {"method": match[1], "role": roles[match[1]], "line": code.count("\n", 0, match.start()) + 1}
                for match in re.finditer(r"\bfunc\s+(\w+)\s*\(", code)
                if match[1] in roles and source.is_direct_member(match.start(), declaration)
            ]
            bridges.setdefault(name, []).append({
                "file": _relative(path, root), "line": declaration["line"], "sha256": _sha256_file(path),
                "qualified_name": declaration["qualified_name"], "kind": kind, "observed_methods": methods,
            })
    return {name: rows[0] for name, rows in bridges.items()
            if declarations[name] == 1 and rows[0]["qualified_name"] == name}


def build_index(
    project_root: str | Path,
    output: str | Path | None = None,
    *,
    source_tree_hash: str | None = None,
    skill_root: str | Path | None = None,
    template_paths: Iterable[str | Path] = (),
    force: bool = False,
    swift_sources: dict[str, str] | None = None,
    compiler_selection: dict | None = None,
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve()
    files = _read_swift_files(root) if swift_sources is None else [root / file for file in sorted(swift_sources)]
    persistence_files = model_input_files(root)
    persistence_input_hash = _tree_hash(root, [*files, *persistence_files])
    objc_inputs = objc_input_paths(root)
    objc_hash = _tree_hash(root, [*objc_inputs, Path(__file__).with_name("ios_objc_ui.py")]) if objc_inputs else ""
    source_hash = source_tree_hash or (_tree_hash(root, [*files, *persistence_files, *objc_inputs])
                                       if objc_inputs else persistence_input_hash)
    asset_catalog, asset_catalog_hash = _asset_icon_catalog(root)
    color_files = [path for path in root.rglob('*.colorset/Contents.json')
                   if path.is_file() and path.resolve().is_relative_to(root)]
    color_hash = _tree_hash(root, [*color_files, Path(__file__).with_name('ios_color_values.py')])
    templates_hash = template_hash(Path(skill_root).resolve() if skill_root else None, [Path(path) for path in template_paths])
    parser_hash = _sha256_file(PARSER_PATH)
    persistence_parser_hash = _sha256_file(Path(__file__).with_name("ios_persistence.py"))
    key = _sha256_bytes("\0".join((source_hash, asset_catalog_hash, TOOL_VERSION, templates_hash, parser_hash,
                                  persistence_input_hash, persistence_parser_hash, color_hash, objc_hash,
                                  json.dumps(compiler_selection, sort_keys=True))).encode("utf-8"))
    output_path = Path(output).expanduser().resolve() if output else root / "spec/.i2h/cache/source-index.json"
    if not force and output_path.is_file():
        try:
            cached = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            cached = None
        if isinstance(cached, dict) and cached.get("cache_key") == key:
            cached["cache_hit"] = True
            # Keep the on-disk receipt aligned with the value returned to the
            # caller so downstream reports can inspect the cache hit without
            # depending on in-process state.
            output_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = output_path.with_name(output_path.name + ".tmp")
            temporary.write_text(json.dumps(cached, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(output_path)
            return cached

    declarations_by_name: dict[str, str] = {}
    texts: dict[Path, str] = {}
    parsed: dict[Path, SwiftSource] = {}
    for path in files:
        try:
            texts[path] = path.read_text(encoding="utf-8") if swift_sources is None else swift_sources[_relative(path, root)]
        except (OSError, UnicodeDecodeError):
            continue
        parsed[path] = SwiftSource(texts[path])
        for declaration in parsed[path].declarations:
            declarations_by_name.setdefault(declaration["name"], _relative(path, root))

    primary_button = _primary_button_definition(texts, root)
    drawing_components = _drawing_components(texts, root)
    asset_icon_definitions = _asset_icon_definitions(texts, root)
    named_colors = _named_colors(root, color_files)
    native_bridges = _uikit_bridges(root, parsed)

    entries: list[dict[str, Any]] = []
    pages: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []
    for path in files:
        text = texts.get(path)
        if text is None:
            continue
        rel = _relative(path, root)
        source = parsed[path]
        declarations = [
            {key: row[key] for key in ("kind", "name", "qualified_name", "bases", "line", "start_offset")}
            for row in source.declarations
        ]
        declared_names = {row["name"] for row in declarations}
        identifiers = set(re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", text))
        dependencies = sorted(
            name for name in identifiers
            if name in declarations_by_name and name not in declared_names
        )
        asset_icons = _asset_icon_calls(text, rel, asset_icon_definitions, asset_catalog)
        resources = _resources(text)
        resources.extend({"kind": "image", "name": call["source_asset"], "line": call["line"],
                          "origin": "swiftui_asset_icon", "icon_id": call["icon_id"]}
                         for call in asset_icons if "target_media" in call)
        entry = {
            "path": rel,
            "sha256": _sha256_file(path),
            "line_count": len(text.splitlines()),
            "imports": _imports(text),
            "declarations": declarations,
            "properties": _properties(text),
            "methods": _methods(text),
            "dependencies": [{"name": name, "file": declarations_by_name[name]} for name in dependencies],
            "routes": _routes(text),
            "resources": resources,
        }
        entries.append(entry)
        for declaration, bases, _ in scoped_view_declarations(source):
            owned_code = source.owned_text(declaration, code=True)
            owned_source = source.owned_text(declaration)
            surface = classify_view_surface(declaration["name"], bases, rel, owned_code)
            view = {
                "page_id": f"page_{len(pages) + 1:04d}_{declaration['name']}",
                "view_name": declaration["name"],
                "qualified_name": declaration["qualified_name"],
                "file_path": rel,
                "declaration_line": declaration["line"],
                "dependencies": dependencies,
                "surface": surface,
                "ui_obligations": view_ui_obligations(
                    owned_source,
                    line_offset=0,
                    primary_button=primary_button,
                ),
            }
            calls = _drawing_calls(owned_source, 0, drawing_components)
            if calls:
                view["ui_obligations"]["drawing_component_calls"] = calls
            if styles := _text_style_facts(owned_source, rel, named_colors):
                view["ui_obligations"]["text_style_fidelity"] = styles
            if buttons := _button_surface_facts(owned_source, rel, named_colors):
                view["ui_obligations"]["button_surface_fidelity"] = buttons
            used_bridges = []
            for name, bridge in native_bridges.items():
                for match in re.finditer(rf"(?<![\w.]){re.escape(name)}\s*\(", owned_code):
                    used_bridges.append({**bridge, "call_line": owned_code.count("\n", 0, match.start()) + 1})
            if used_bridges:
                view["ui_obligations"]["uikit_bridges"] = used_bridges
            for icon_call in asset_icons:
                if not owned_code[icon_call["_offset"]].isspace():
                    field = "asset_icon_fidelity" if "target_media" in icon_call else "asset_icon_unresolved"
                    view["ui_obligations"].setdefault(field, []).append(
                        {key: value for key, value in icon_call.items() if key != "_offset"})
            if surface == "screen":
                pages.append(view)
            else:
                view["component_id"] = f"component_{len(components) + 1:04d}_{declaration['name']}"
                view.pop("page_id", None)
                components.append(view)

    objc_entries, objc_views = scan_objc_ui(root, objc_inputs)
    for native in objc_views:
        scoped = {key: native[key] for key in ("view_name", "qualified_name", "file_path", "declaration_line",
                                               "surface", "ui_obligations")}
        if native["surface"] == "screen":
            pages.append({**scoped, "page_id": f"page_{len(pages) + 1:04d}_{native['view_name']}"})
        else:
            components.append({**scoped, "component_id": f"component_{len(components) + 1:04d}_{native['view_name']}"})
    index: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "project_root": str(root),
        "source_tree_sha256": source_hash,
        "template_sha256": templates_hash,
        "cache_key": key,
        "cache_hit": False,
        "persistence_input_sha256": persistence_input_hash,
        "persistence": persistence_facts(root, parsed, persistence_files),
        "swift_files": entries,
        **({"objc_files": objc_entries, "uikit_views": objc_views} if objc_inputs else {}),
        "pages": pages,
        "components": components,
        "summary": {
            "swift_file_count": len(entries),
            "page_count": len(pages),
            "component_count": len(components),
            "declaration_count": sum(len(row["declarations"]) for row in entries),
            "method_count": sum(len(row["methods"]) for row in entries),
        },
    }
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = output_path.with_name(output_path.name + ".tmp")
        temporary.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(output_path)
    return index


def slice_index(index: dict[str, Any], *, page_ids: Iterable[str] = (), paths: Iterable[str] = ()) -> dict[str, Any]:
    """Return a small immutable worker context from the full index."""
    wanted_pages = set(page_ids)
    wanted_paths = set(paths)
    pages = [page for page in index.get("pages", []) if page.get("page_id") in wanted_pages or page.get("file_path") in wanted_paths]
    wanted_paths.update(page.get("file_path") for page in pages if page.get("file_path"))
    for page in pages:
        for evidence in page.get("ui_obligations", {}).get("uikit_source", {}).get("supporting_sources", []):
            wanted_paths.add(evidence["path"])
    files = [row for row in index.get("swift_files", []) if row.get("path") in wanted_paths]
    objc = [row for row in index.get("objc_files", []) if row.get("path") in wanted_paths]
    return {
        "schema_version": index.get("schema_version"),
        "cache_key": index.get("cache_key"),
        "source_tree_sha256": index.get("source_tree_sha256"),
        "pages": pages,
        "swift_files": files,
        **({"objc_files": objc} if objc else {}),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_root")
    parser.add_argument("--output", default=None)
    parser.add_argument("--skill-root")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    result = build_index(args.project_root, args.output, skill_root=args.skill_root, force=args.force)
    print(json.dumps({"output": args.output or "spec/.i2h/cache/source-index.json", "cache_key": result["cache_key"], "cache_hit": result["cache_hit"], "summary": result["summary"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
