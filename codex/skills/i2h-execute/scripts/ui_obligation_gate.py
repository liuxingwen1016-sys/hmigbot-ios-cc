"""Fail-closed static checks for source UI obligations.

The converter prompt carries source facts into each delivery unit, but a
prompt-only requirement can still be dropped during generation.  This gate
checks the generated ArkUI file against the small set of high-signal facts
that are cheap to verify without a device.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import hashlib
import json
import math
import re
from pathlib import Path, PurePosixPath
from typing import Any

from lib.ios_ui_delivery_gate import (
    COMPONENT, IDENTIFIER, _code, _component_bodies, _imports, _method, _project_file, _reachable, _renders,
    drawing_definition_key, verify_drawing_definition_digest,
)

from lib.ui_floating_tabbar import has_mounted_floating_bar
from lib.ui_navigation_wiring import navigation_findings
from lib.rdb_migration import clean_install_tables, database_evidence, migration_findings
from lib.stage1_contract import source_input_files
from lib.ui_safearea_foreground import closing_delimiter as _closing_delimiter, foreground_findings, local_imports, render_calls

_SYMBOL_SUBSTITUTES = frozenset("★☆✓→+−☼◔↗")
_SYMBOL_FIDELITY_MARKER = re.compile(r"symbol_fidelity\s*:\s*approved\b[^\n]*\basset\s*=", re.IGNORECASE)
_ARKTS_TRIVIA = re.compile(
    r"""(?P<comment>//[^\r\n]*|/\*.*?\*/)|(?P<literal>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)""",
    flags=re.DOTALL,
)
_GENERIC_COUNT = re.compile(r"\basync\s+count\s*\(([^)]*\btable\w*\b[^)]*)\)\s*(?::\s*[^{};]+)?\s*\{")
_ID_PROJECTION = re.compile(r"""\.query(?:Sync)?\s*\([^;]*?,\s*\[\s*(['"])id\1\s*\]\s*\)""")
_BIND_SHEET = re.compile(r"\.\s*bindSheet\s*\(")
_MODIFIER = re.compile(r"\s*\.\s*(\w+)\s*\(")
_ACTION_ID = re.compile(r"\.\s*id\s*\(")
_SHARED_ACTION_ID = re.compile(r"(?<![\w$])(?:actionID|actionId|identifier)\s*:")
_BUILDER_MEMBER = re.compile(rf"@Builder\s+(?:(?:private|protected|public)\s+)?({IDENTIFIER})\s*\(")
_BUILDER_REFERENCE = re.compile(rf"\bthis\s*\.\s*({IDENTIFIER})")
_EVENT_MODIFIER = re.compile(r"\.\s*on[A-Z]\w*\s*\(")
_DELIMITERS = {"(": ")", "[": "]", "{": "}"}
_BAR_FLOATING_SDK = 26
_PROFILE_TOKEN = re.compile(
    r"""(?P<literal>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
    r"|(?P<key>[A-Za-z_$][\w$]*)(?=\s*:)|(?P<trailing>,(?=\s*[}\]]))",
)
_PRESENTATION_FALLBACK_KEYS = (
    "owner",
    "state",
    "scrim",
    "corner",
    "detent",
    "dismissal",
    "safe_area",
)


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _scroll_body_ranges(source: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for match in re.finditer(r"\bScroll\s*\([^\n]*\)\s*\{", source):
        opening = source.find("{", match.start())
        depth = 0
        for index in range(opening, len(source)):
            if source[index] == "{":
                depth += 1
            elif source[index] == "}":
                depth -= 1
                if depth == 0:
                    ranges.append((opening, index + 1))
                    break
    return ranges


def _inside_ranges(index: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= index < end for start, end in ranges)


def _action_arguments(source: str, code: str, start: int, end: int) -> list[str]:
    arguments = []
    cursor = start
    while cursor < end:
        char = code[cursor]
        if char in _DELIMITERS:
            closing = _closing_delimiter(code, cursor + 1, char, _DELIMITERS[char])
            if closing is None:
                break
            cursor = closing
        elif char == ",":
            arguments.append(source[start:cursor].strip())
            start = cursor + 1
        cursor += 1
    arguments.append(source[start:end].strip())
    return arguments


def _action_literals(value: str, bindings: dict[str, set[str]], seen: frozenset[str] = frozenset()) -> set[str]:
    value = value.strip()
    if match := re.fullmatch(r"""(['"])([^'"]*)\1""", value):
        return {match[2]}
    code = _mask_arkts_trivia(value, keep_literals=False)
    if value.startswith("[") and value.endswith("]"):
        return set().union(*(_action_literals(arg, bindings, seen)
                             for arg in _action_arguments(value, code, 1, len(value) - 1)))
    if match := re.fullmatch(rf"((?:this\.)?{IDENTIFIER})(?:\[[^\[\]]+\])?", value):
        name = match[1]
        if name in seen:
            return set()
        return set().union(*(_action_literals(item, bindings, seen | {name}) for item in bindings.get(name, ())))
    if match := re.fullmatch(r"[^?:]+\?([^:]*):(.*)", code, re.S):
        return (_action_literals(value[slice(*match.span(1))], bindings, seen)
                | _action_literals(value[slice(*match.span(2))], bindings, seen))
    return set()


def _has_id(source: str, code: str, value: str, *, runner: bool, legacy: bool,
            bindings: dict[str, set[str]] | None = None) -> bool:
    prefix, interpolation, _ = value.partition("\\(") if not runner else (value, "", "")
    if not prefix:
        return False
    literal_text = rf"(['\"]){re.escape(prefix)}\1"
    bindings = bindings or {}
    for modifier in _ACTION_ID.finditer(code):
        end = _closing_delimiter(code, modifier.end(), "(", ")")
        if end is None:
            continue
        operand = source[modifier.end():end].strip()
        if runner:
            if re.fullmatch(literal_text, operand):
                return True
        elif prefix in _action_literals(operand, bindings):
            return True
        elif interpolation:
            if re.match(literal_text + r"\s*\+", operand) or operand.startswith(f"`{prefix}${{"):
                return True
            if match := re.match(r"`\$\{(this\.[\w$]+)\}\$\{", operand):
                if prefix in _action_literals(match[1], bindings):
                    return True
    if runner:
        return False
    return (
        any(re.match(r"\s*" + literal_text + r"\s*(?=[,}]|$)", source[match.end():])
            for match in _SHARED_ACTION_ID.finditer(code))
        or legacy and bool(re.search(literal_text, source))
    )


def _action_render_scopes(source: str, code: str, output: dict) -> list[tuple[str, str, dict[str, set[str]]]]:
    symbol = output.get("symbol")
    if not symbol:
        return [(source, code, {})]
    owner = next((match for match in COMPONENT.finditer(code) if match[1] == symbol), None)
    if owner is None or (end := _closing_delimiter(code, owner.end(), "{", "}")) is None:
        return []
    component = code[owner.end():end]
    component_source = source[owner.end():end]
    entry = output.get("builder") or "build"
    builders = {match[1]: match.end() for match in _BUILDER_MEMBER.finditer(component)}
    if entry not in builders:
        declaration = re.search(rf"(?<![\w.$]){re.escape(entry)}\s*\(", component)
        if declaration is None:
            return []
        builders[entry] = declaration.end()
    constants = {}
    for name_prefix, region, offset, keyword in (
        ("this.", component, owner.end(), "readonly"),
        ("", code[:owner.start()], 0, "const"),
    ):
        initializer = rf"\b{keyword}\s+({IDENTIFIER})\s*(?::\s*string(?:\[\])?)?\s*=([^;\n]+)"
        for match in re.finditer(initializer, region):
            start, end = match.span(2)
            constants[name_prefix + match[1]] = {source[offset + start:offset + end].strip()}
    pending = [entry]
    seen = set(pending)
    rendered_builders = {}
    parameters = {}
    calls = []
    while pending:
        name = pending.pop()
        signature_end = _closing_delimiter(component, builders[name], "(", ")")
        if signature_end is None:
            continue
        parameters[name] = _action_arguments(component, component, builders[name], signature_end)
        opening = re.match(r"\s*(?::\s*[\w.<>,\[\] |]+)?\s*\{", component[signature_end + 1:])
        if opening is None:
            continue
        start = signature_end + 1 + opening.end()
        body_end = _closing_delimiter(component, start, "{", "}")
        if body_end is None:
            continue
        body = component[start:body_end]
        # An input/event callback can call a method, but it cannot mount its UI.
        # Keep declarative callbacks such as ForEach, bindSheet and navDestination.
        parts = []
        cursor = 0
        for event in _EVENT_MODIFIER.finditer(body):
            if event.start() < cursor:
                continue
            event_end = _closing_delimiter(body, event.end(), "(", ")")
            if event_end is not None:
                parts.extend((body[cursor:event.end()], " " * (event_end - event.end())))
                cursor = event_end
        parts.append(body[cursor:])
        rendered = "".join(parts)
        rendered_source = component_source[start:body_end]
        rendered_builders[name] = (rendered_source, rendered)
        for reference in _BUILDER_REFERENCE.finditer(rendered):
            builder = reference[1]
            if builder not in builders:
                continue
            if builder not in seen:
                seen.add(builder)
                pending.append(builder)
            if opening := re.match(r"\s*\(", rendered[reference.end():]):
                argument_start = reference.end() + opening.end()
                argument_end = _closing_delimiter(rendered, argument_start, "(", ")")
                if argument_end is not None:
                    calls.append((builder, _action_arguments(rendered_source, rendered, argument_start, argument_end)))
    builder_bindings = {}
    for callee, arguments in calls:
        for parameter, argument in zip(parameters.get(callee, ()), arguments):
            if match := re.match(rf"({IDENTIFIER})\s*:", parameter):
                builder_bindings.setdefault(callee, {}).setdefault(match[1], set()).add(argument)
    return [(body, masked, constants | builder_bindings.get(name, {}))
            for name, (body, masked) in rendered_builders.items()]


def _row_value(row: Any, key: str) -> Any:
    """Read obligation rows emitted by both old and current spec writers.

    Early i2h-spec reports represented picker labels as plain strings.  The
    richer schema uses objects so it can carry a source anchor and control
    identifier alongside the label.  The execute gate must accept both forms
    because old approved inventories remain valid inputs.
    """
    if isinstance(row, dict):
        return row.get(key)
    if key == "label" and isinstance(row, str):
        return row
    return None


def _picker_calls(source: str, code: str | None = None):
    code = _mask_arkts_trivia(source, keep_literals=False) if code is None else code
    for name, arguments, children, modifiers in render_calls(code, source=source):
        yield name, arguments, children, dict(modifiers)
        if children:
            yield from _picker_calls(children)


def _picker_arguments(value: str) -> list[str]:
    return _action_arguments(value, _mask_arkts_trivia(value, keep_literals=False), 0, len(value))


def _picker_properties(value: str) -> dict[str, str]:
    if not (value.startswith("{") and value.endswith("}")):
        return {}
    properties = {}
    for item in _picker_arguments(value[1:-1]):
        key, separator, expression = item.partition(":")
        key = key.strip()
        if not separator or not re.fullmatch(IDENTIFIER, key) or key in properties:
            return {}
        properties[key] = expression.strip()
    return properties


def _picker_action(value: str, component: str, bindings: dict[str, set[str]]) -> bool:
    code = _mask_arkts_trivia(value, keep_literals=False).strip()
    code = re.sub(r"^(?:async\s+)?(?:\([^)]*\)|\w+)\s*=>\s*", "", code)
    body = code.strip("{};").strip()
    if call := re.fullmatch(rf"this\s*\.\s*({IDENTIFIER})(?:\s*\([^;]*\))?", body):
        key = f"this.{call[1]}"
        if key in bindings:
            callbacks = bindings[key]
            return len(callbacks) == 1 and any(_picker_action(callback, "", {}) for callback in callbacks)
        body = _method(component, call[1]) or ""
    return bool(re.search(rf"\b{IDENTIFIER}\s*\(|(?<![=<>!])=(?!=|>)", body))


def _picker_enum_array(value, imports):
    """Resolve a simple imported const array without evaluating ArkTS."""
    if value not in imports:
        return False
    path, name = imports[value]
    source = path.read_text(encoding="utf-8")
    clean = _mask_arkts_trivia(source, keep_literals=True)
    code = _mask_arkts_trivia(source, keep_literals=False)
    declarations = list(re.finditer(
        rf"\bexport\s+const\s+{re.escape(name)}\s*:\s*({IDENTIFIER})\s*\[\s*\]\s*=\s*\[", code))
    if len(declarations) != 1:
        return False
    declaration = declarations[0]
    enum = declaration[1]
    end = _closing_delimiter(code, declaration.end(), "[", "]")
    if end is None or not re.match(r"[ \t]*(?:;|\n|$)", code[end + 1:]):
        return False
    members = list(re.finditer(rf"\b(?:export\s+)?enum\s+{re.escape(enum)}\s*\{{", code))
    if len(members) != 1:
        return False
    limit = _closing_delimiter(code, members[0].end(), "{", "}")
    if limit is None:
        return False
    enum_items = _action_arguments(clean, code, members[0].end(), limit)
    enum_names = {match[1] for item in enum_items
                  if (match := re.fullmatch(rf"""({IDENTIFIER})\s*=\s*(['"])[^'"]+\2""", item))}
    values = _action_arguments(clean, code, declaration.end(), end)
    return bool(values) and all(re.fullmatch(rf"{re.escape(enum)}\.({IDENTIFIER})", entry)
                                and entry.split(".", 1)[1] in enum_names for entry in values)


def _picker_choice_action(value, component, bindings, selected_field):
    if selected_field is None:
        return _picker_action(value, component, bindings)
    code = _mask_arkts_trivia(value, keep_literals=False)
    return (re.search(r"\bif\s*\(\s*false\s*\)", code) is None
            and re.search(rf"\bthis\s*\.\s*{re.escape(selected_field)}\s*=(?!=|>)\s*[^\s;}}]", code) is not None)


def _picker_menu_items(body: str, component: str, bindings: dict[str, set[str]], imports, selected_field) -> bool:
    for name, args, _, modifiers in _picker_calls(body):
        if name == "MenuItem" and _picker_properties(args).get("content", "") not in {"", "''", '""'}:
            if any(_picker_choice_action(modifiers.get(event, ""), component, bindings, selected_field)
                   for event in ("onChange", "onClick")):
                return True
        if name == "ForEach":
            parts = _picker_arguments(args)
            if len(parts) >= 2 and (_action_literals(parts[0], bindings)
                                    or (parts[0] not in bindings and _picker_enum_array(parts[0], imports))):
                if callback := re.fullmatch(r"\([^)]*\)\s*=>\s*\{(.*)\}", parts[1], re.S):
                    if _picker_menu_items(callback[1], component, bindings, imports, selected_field):
                        return True
    return False


def _picker_menu_bound(arguments: str, component: str, source: str, code: str, symbol: str,
                       bindings: dict[str, set[str]], imports, selected_field=None) -> bool:
    first = _picker_arguments(arguments)[0]
    if first.startswith("[") and first.endswith("]"):
        return any(option.get("value", "") not in {"", "''", '""'}
                   and _picker_choice_action(option.get("action", ""), component, bindings, selected_field)
                   for entry in _picker_arguments(first[1:-1]) if (option := _picker_properties(entry)))
    callback = re.fullmatch(rf"this\s*\.\s*({IDENTIFIER})(?:\s*\(\s*\))?", first)
    if callback is None or callback[1] not in {builder[1] for builder in _BUILDER_MEMBER.finditer(component)}:
        return False
    menu_scopes = _action_render_scopes(source, code, {"symbol": symbol, "builder": callback[1]})
    return any(name == "Menu" and _picker_menu_items(children, component, constants | bindings, imports, selected_field)
               for body, masked, constants in menu_scopes
               for name, _, children, _ in _picker_calls(body, masked))


def _native_picker_labels(root: Path, path: Path, source: str, output: dict,
                          bindings: dict[str, set[str]], seen: frozenset = frozenset()):
    symbol = output.get("symbol")
    key = (path, symbol)
    source = _mask_arkts_trivia(source, keep_literals=True)
    code = _mask_arkts_trivia(source, keep_literals=False)
    components = _component_bodies(code)
    if symbol not in components or key in seen:
        return
    component = components[symbol]
    imports = local_imports(root, path, source)
    for body, masked, constants in _action_render_scopes(source, code, output):
        resolved = constants | bindings
        for name, args, children, modifiers in _picker_calls(body, masked):
            if name == "Button" and "bindMenu" in modifiers and modifiers.get("enabled") != "false":
                name_expression = modifiers.get("accessibilityText", "")
                labels = _action_literals(args, resolved) | _action_literals(name_expression, resolved)
                template = re.fullmatch(rf"`([^`,$\n]+),\s*\$\{{this\.({IDENTIFIER})\}}`", name_expression)
                for child, child_args, _, _ in _picker_calls(children):
                    if child == "Text" and not child_args.endswith("]"):
                        labels.update(_action_literals(child_args, resolved))
                if labels and _picker_menu_bound(modifiers["bindMenu"], component, source, code, symbol, resolved, imports):
                    yield labels
                elif (template and re.search(r"\bif\s*\(\s*false\s*\)", masked) is None
                      and _picker_menu_bound(modifiers["bindMenu"], component, source, code, symbol, resolved, imports,
                                             selected_field=template[2])):
                    yield {template[1].strip()}
            if name not in imports and name not in components:
                continue
            child_path, child_symbol = imports.get(name, (path, name))
            child_source = source if child_path == path else child_path.read_text(encoding="utf-8")
            child_bindings = {}
            for field, expression in _picker_properties(args).items():
                literals = _action_literals(expression, resolved)
                child_bindings[f"this.{field}"] = ({json.dumps(label, ensure_ascii=False) for label in literals}
                                                   if literals else {expression})
            yield from _native_picker_labels(root, child_path, child_source, {"symbol": child_symbol},
                                             child_bindings, seen | {key})


def _contains_numeric_literal(source: str, expected: Any) -> bool:
    """Match numeric source literals by value, allowing ``120``/``120.0``."""
    try:
        expected_value = float(expected)
    except (TypeError, ValueError):
        return False
    for match in re.finditer(r"(?<![\w.])[-+]?(?:\d+(?:\.\d+)?)(?![\w.])", source):
        try:
            if math.isclose(float(match.group(0)), expected_value, rel_tol=0.0, abs_tol=1e-9):
                return True
        except ValueError:
            continue
    return False


def _presentation_rows(unit: dict[str, Any]) -> list[dict[str, Any]]:
    """Return source modifiers owned by this generated host unit.

    A destination unit sourced from ``.sheet { DestinationView() }`` is not
    itself the owner of the modal binding.  The host declaration's
    ``source_obligations.presentations`` rows are therefore the authoritative
    rows for this gate.
    """
    obligations = unit.get("source_obligations") or {}
    rows = obligations.get("presentations", []) if isinstance(obligations, dict) else []
    return [row for row in rows if isinstance(row, dict)]


def _has_presentation_fallback(source: str) -> bool:
    """Check the explicit, reviewable custom-overlay contract.

    Native ``bindSheet``/``bindContentCover`` is preferred.  A custom overlay
    is accepted only when one bounded marker declares the owner, state,
    scrim, corner/detent geometry, dismissal path and safe-area responsibility.
    This prevents an arbitrary ``pageKey`` overlay from silently replacing a
    source presentation while keeping valid API-compatible fallbacks possible.
    """
    marker = re.search(r"presentation_fallback\s*[:=]", source, flags=re.IGNORECASE)
    if not marker:
        return False
    window = source[marker.start(): marker.start() + 1200]
    return all(re.search(rf"\b{re.escape(key)}\s*[:=]", window, flags=re.IGNORECASE) for key in _PRESENTATION_FALLBACK_KEYS)


def _check_presentation_fidelity(
    source: str,
    unit: dict[str, Any],
    relative: str,
    generated_sources=None,
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    unit_id = str(unit.get("unit_id", ""))
    for row in _presentation_rows(unit):
        kind = str(row.get("kind", ""))
        if kind not in {"sheet", "full_screen_cover"}:
            continue
        binding = "bindSheet" if kind == "sheet" else "bindContentCover"
        if re.search(rf"\b{binding}\s*(?:<|\(|=)", source):
            continue
        if _has_presentation_fallback(source):
            continue
        # A routed root often delegates modal ownership to Index/RootHost
        # instead of the page file named by the source declaration.  Accept a
        # single centralized binding or complete fallback marker in the
        # generated surface, while still failing when the project has no
        # implementation for the declared presentation kind.
        if generated_sources and any(
            re.search(rf"\b{binding}\s*(?:<|\(|=)", candidate)
            or _has_presentation_fallback(candidate)
            for candidate in generated_sources
        ):
            continue
        errors.append({
            "code": "presentation_binding_missing",
            "unit_id": unit_id,
            "detail": f"{relative}: expected {binding} or a complete presentation_fallback marker",
        })
    return errors


def _check_presentation_lifecycle(
    source: str,
    unit: dict[str, Any],
    relative: str,
    generated_sources=None,
) -> list[dict[str, str]]:
    """Reject eager sheet-to-cover transitions that ArkUI can drop."""
    rows = _presentation_rows(unit)
    kinds = {str(row.get("kind", "")) for row in rows}
    if not {"sheet", "full_screen_cover"}.issubset(kinds):
        return []
    combined = "\n".join([source, *(generated_sources or [])])
    if not re.search(r"\bonDisappear\s*[:=(]|\bonDismiss\b", combined):
        return [{
            "code": "presentation_transition_dismissal_missing",
            "unit_id": str(unit.get("unit_id", "")),
            "detail": f"{relative}: sheet→full-screen transition requires an explicit post-dismiss callback",
        }]
    eager = re.search(
        r"(?:close(?:Recipe|Sheet|Modal)|dismiss(?:Recipe|Sheet|Modal))\s*\([^)]*\)\s*(?::\s*[\w<>,\[\] |]+)?\s*\{(?P<body>.*?)\}",
        combined,
        flags=re.DOTALL,
    )
    if eager and re.search(r"\b(?:showBrew|showCover|showContentCover|fullScreen)\s*=\s*true\b", eager.group("body")):
        return [{
            "code": "presentation_transition_eager",
            "unit_id": str(unit.get("unit_id", "")),
            "detail": f"{relative}: close handler opens full-screen content before sheet dismissal; move it to the host onDisappear callback",
        }]
    return []


def _check_foreground_safearea(
    source: str,
    unit: dict[str, Any],
    relative: str,
) -> list[dict[str, str]]:
    """Preserve local checks for inventories without a declared output symbol."""
    if (unit.get("output") or {}).get("symbol") or not re.search(r"\.\s*expandSafeArea\s*\(", _code(source)):
        return []
    top_bar_labels = ("偏好设置", "添加咖啡豆", "豆档案", "风味手记", "冲煮台")
    visible_source = _code(source, keep_strings=True)
    if not any(label in visible_source for label in top_bar_labels):
        return []
    code = _code(source)
    if re.search(r"\.\s*safeAreaPadding\s*\(|\.\s*windowTopPadding\b|\bImmersiveScaffold\s*\(", code):
        return []
    return [{
        "code": "foreground_safearea_missing",
        "unit_id": str(unit.get("unit_id", "")),
        "detail": f"{relative}: root expands into system bars but this interactive top bar has no page-level safe-area inset",
    }]


def _check_style_fidelity(root: Path, units: list[dict], source_files: dict[Path, str],
                          runtime: dict) -> list[dict[str, str]]:
    """Keep high-signal iOS geometry and floating chrome from degrading silently."""
    receipt_path = root / "spec/.i2h/target-input.json"
    receipt = _read(receipt_path) if receipt_path.is_file() else {}
    expected = receipt.get("style_triggers_sha256")
    path = root / "spec/ref/ios-style-triggers.json"
    try:
        content = path.read_bytes()
        data = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        if not expected:
            return []
        return [{"code": "style_trigger_evidence_missing", "unit_id": "style.evidence",
                 "detail": "the standard source scan recorded style evidence, but it cannot be read"}]
    if expected and (
        not isinstance(data, dict)
        or hashlib.sha256(content).hexdigest() != expected
        or data.get("target_input_sha256") != receipt.get("target_input_sha256")
    ):
        return [{"code": "style_trigger_evidence_mismatch", "unit_id": "style.evidence",
                 "detail": "style evidence no longer matches the standard source scan; rerun the scan"}]
    triggers = data.get("triggers", []) if isinstance(data, dict) else []
    trigger_ids = {item.get("trigger_id") for item in triggers if isinstance(item, dict)}
    errors: list[dict[str, str]] = []
    if isinstance(data, dict) and data.get("schema_version") == "i2h-ios-style-triggers/2":
        from lib.ios_alignment import active_plan

        try:
            alignment = active_plan(root)
        except (OSError, TypeError, KeyError, ValueError) as exc:
            return [{"code": "style_approval_invalid", "unit_id": "style.evidence", "detail": str(exc)}]
        floating_checks = []
        for task in alignment[1]["tasks"] if alignment else ():
            if task["kind"] != "tab_surface":
                continue
            owner = [unit for unit in units if unit.get("unit_id") == task["owner_unit"]
                     and unit.get("output") == task["output"]]
            floating_checks.append((owner, [{}], True))
    else:
        historical = [row for row in triggers if isinstance(row, dict) and row.get("trigger_id") == "floating_tabbar"]
        floating_checks = [(units, historical, False)] if historical else []
    needs_compatible_bar = any(
        type(level) is int and level < _BAR_FLOATING_SDK for level in
        (runtime.get("minimum_compatible_sdk"), runtime.get("runtime_api_version"))
    )
    for owners, tab_triggers, require_owner in floating_checks:
        if not owners or not has_mounted_floating_bar(
            root, owners, source_files, tab_triggers, needs_compatible_bar=needs_compatible_bar,
            require_owner=require_owner,
        ):
            errors.append({
                "code": "floating_tabbar_native_only",
                "unit_id": "style.floating_tabbar",
                "detail": (
                    "the approved floating tab surface requires mounted native floating Tabs or a sized, rounded, "
                    "bottom-positioned capsule with reachable selectable controls"
                    + ("; an API-compatible capsule is required for the declared or observed runtime" if needs_compatible_bar else "")
                ),
            })
    if "custom_shape_geometry" in trigger_ids:
        code = [_mask_arkts_trivia(source, keep_literals=False) for source in source_files.values()]
        bag_hosts = [source for source in code if re.search(r"\b(?:BeanBag|BagShape|bagWidth|bagHeight)\b", source)]
        if bag_hosts and not any(re.search(r"\b(?:Path|Canvas|Shape|drawPath|bezier)\s*\(", source) for source in bag_hosts):
            errors.append({
                "code": "custom_shape_geometry_missing",
                "unit_id": "style.custom_shape_geometry",
                "detail": "source custom Shape/Path must remain a target Path/Canvas/Shape, not a rounded rectangle placeholder",
            })
    return errors


def _mask_arkts_trivia(source: str, keep_literals: bool) -> str:
    return _ARKTS_TRIVIA.sub(
        lambda match: match[0] if keep_literals and match.lastgroup == "literal"
        else re.sub(r"[^\r\n]", " ", match[0]),
        source,
    )


def _runtime_build_profile(root: Path) -> dict[str, Any]:
    """Read the build profile's JSON5 comment, quote and trailing comma syntax."""
    def json_token(match: re.Match[str]) -> str:
        if match["key"]:
            return json.dumps(match[0])
        if match["trailing"]:
            return ""
        return json.dumps(ast.literal_eval(match[0])) if match[0].startswith("'") else match[0]

    try:
        text = (root / "build-profile.json5").read_text(encoding="utf-8")
        value = json.loads(_PROFILE_TOKEN.sub(json_token, _mask_arkts_trivia(text, keep_literals=True)))
    except (OSError, ValueError, SyntaxError):
        return {}
    return value if isinstance(value, dict) else {}


def _compatible_api(value: Any) -> int | None:
    if type(value) is int:
        return value if value > 0 else None
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"[1-9][0-9]{0,2}", value):
        return int(value)
    if match := re.fullmatch(r"([1-9][0-9]{0,2})\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]?)(?:\s*\(([1-9][0-9]{0,2})\))?", value):
        major, api = int(match[1]), int(match[2]) if match[2] else None
        if major >= 26:
            return major if api is None or api == major else None
        return api
    return None


def _static_tabs_sources(root: Path, profile: dict[str, Any]) -> dict[Path, str]:
    candidates = set(root.glob("*/src/main/ets"))
    modules = profile.get("modules")
    if isinstance(modules, list):
        for module in modules:
            if isinstance(module, dict) and isinstance(module.get("srcPath"), str):
                candidates.add(Path(module["srcPath"]) / "src/main/ets")
    files: dict[Path, str] = {}
    for ets_root in sorted(candidates):
        directory = (root / ets_root).resolve()
        if not directory.is_relative_to(root):
            continue
        for path in sorted(directory.rglob("*.ets")):
            path = path.resolve()
            if not path.is_relative_to(root) or path in files:
                continue
            try:
                files[path] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
    return files


def _bar_floating_calls(code: str) -> list[int]:
    """Find standard Tabs modifier chains without attributing HdsTabs methods to API 26."""
    calls = {m.start() for m in re.finditer(r"(?<![\w.$])Tabs\s*\.\s*barFloatingStyle\s*\(", code)}
    for tabs in re.finditer(r"(?<![\w.$])Tabs\s*\(", code):
        end = _closing_delimiter(code, tabs.end(), "(", ")")
        if end is not None and (block := re.match(r"\s*\{", code[end + 1:])):
            end = _closing_delimiter(code, end + 1 + block.end(), "{", "}")
        while end is not None and (modifier := _MODIFIER.match(code, end + 1)):
            if modifier[1] == "barFloatingStyle":
                calls.add(modifier.start(1))
            end = _closing_delimiter(code, modifier.end(), "(", ")")
    return sorted(calls)


def _direct_api_guards(source: str, code: str) -> list[tuple[int, int]]:
    """Only the true block of Huawei's direct literal if is a version guard."""
    visible = _mask_arkts_trivia(source, keep_literals=True)
    imports = re.finditer(
        r"""\bimport\s*(?:\{[^{}]*\bdeviceInfo\b\s*(?=[,}])[^{}]*\}\s*from\s*(['"])@kit\.BasicServicesKit\1"""
        r"""|\s+deviceInfo\s+from\s*(['"])@ohos\.deviceInfo\2)""",
        visible,
    )
    if not any(code[match.start():match.start() + len("import")] == "import" for match in imports):
        return []
    if re.search(r"\b(?:const|let|var|function)\s+deviceInfo\b|[,(]\s*deviceInfo\s*:", code):
        return []
    guards = []
    for conditional in re.finditer(r"(?<![.\w$])if\s*\(", code):
        end = _closing_delimiter(code, conditional.end(), "(", ")")
        if end is None:
            continue
        version = re.fullmatch(
            r"""\s*deviceInfo\s*\.\s*apiAvailable\s*\(\s*(['"])([1-9][0-9]{1,2}\.(?:0|[1-9][0-9]?)\.(?:0|[1-9][0-9]?))\1\s*\)\s*""",
            visible[conditional.end():end],
        )
        if not version or (_compatible_api(version[2]) or 0) < _BAR_FLOATING_SDK:
            continue
        if block := re.match(r"\s*\{", code[end + 1:]):
            start = end + 1 + block.end()
            close = _closing_delimiter(code, start, "{", "}")
            if close is not None:
                guards.append((start, close))
    return guards


def check_bar_floating_runtime(
    root: Path | str, source_files: dict[Path, str] | None = None, *,
    runtime_api_version: int | None = None,
) -> dict[str, Any]:
    """Check the declared floor independently from build SDK and observed device API."""
    root = Path(root).resolve()
    profile = _runtime_build_profile(root)
    app = profile.get("app")
    products = app.get("products") if isinstance(app, dict) else None
    levels = ([_compatible_api(p.get("compatibleSdkVersion")) if isinstance(p, dict) else None for p in products]
              if isinstance(products, list) else [])
    compatible = min(level for level in levels if level is not None) if levels and None not in levels else None
    observed = runtime_api_version if type(runtime_api_version) is int and runtime_api_version > 0 else None
    errors = []
    if compatible is None or compatible < _BAR_FLOATING_SDK or (observed is not None and observed < _BAR_FLOATING_SDK):
        files = _static_tabs_sources(root, profile)
        if source_files is not None:
            files.update(
                (path, source) for candidate, source in source_files.items()
                if (path := (root / candidate).resolve()).is_relative_to(root)
            )
        for path, source in sorted(files.items()):
            if "barFloatingStyle" not in source:
                continue
            code = _mask_arkts_trivia(source, keep_literals=False)
            calls = _bar_floating_calls(code)
            if not calls:
                continue
            guards = _direct_api_guards(source, code)
            for index in calls:
                if _inside_ranges(index, guards):
                    continue
                line = source.count("\n", 0, index) + 1
                relative = path.relative_to(root).as_posix()
                runtime = f"; observed device API {observed}" if observed is not None else ""
                errors.append({
                    "code": "api26_bar_floating_style_unguarded",
                    "unit_id": "runtime.compatibility",
                    "file": relative,
                    "detail": (
                        f"{relative}:{line}: standard Tabs.barFloatingStyle requires API 26.0.0 "
                        f"(declared minimum: {compatible if compatible is not None else 'unknown'}{runtime}); "
                        "place the call in the true block of if (deviceInfo.apiAvailable('26.0.0')) "
                        "and implement a compatible tab bar for older runtimes"
                    ),
                })
    return {"status": "FAIL" if errors else "PASS", "minimum_compatible_sdk": compatible,
            "runtime_api_version": observed, "errors": errors}


def _has_duplicate_sheet_binding(source: str) -> bool:
    if source.count("bindSheet") < 2:
        return False
    code = _mask_arkts_trivia(source, keep_literals=False)
    for binding in _BIND_SHEET.finditer(code):
        end = _closing_delimiter(code, binding.end(), "(", ")")
        while end is not None:
            modifier = _MODIFIER.match(code, end + 1)
            if not modifier:
                break
            if modifier[1] == "bindSheet":
                return True
            end = _closing_delimiter(code, modifier.end(), "(", ")")
    return False


def _count_assumes_id(source: str, code: str) -> bool:
    for method in _GENERIC_COUNT.finditer(code):
        end = _closing_delimiter(code, method.end(), "{", "}")
        if end is None:
            continue
        body = source[method.end():end]
        if _ID_PROJECTION.search(body):
            return True
        parameters = source[method.start(1):method.end(1)]
        default_id = re.search(r"""\b(\w+)\s*(?::\s*string)?\s*=\s*(['"])id\2""", parameters)
        if default_id and re.search(
            rf"\.query(?:Sync)?\s*\([^;]*?,\s*\[\s*{re.escape(default_id[1])}\s*\]\s*\)", body
        ):
            return True
    return False


def _unobserved_editor_fields(sources: list[str], model_name: str, fields: str) -> set[str]:
    model_name = re.escape(model_name)
    definition = re.compile(rf"(?P<observed>@ObservedV2\s*)?(?:export\s+)?class\s+{model_name}\s*\{{")
    model = next(((source, match) for source in sources if (match := definition.search(source))), None)
    if model is None:
        return set()
    source, match = model
    end = _closing_delimiter(source, match.end(), "{", "}")
    traced = set()
    if match["observed"] and end is not None:
        traced = set(re.findall(rf"@Trace\s+({fields})\b", source[match.end():end]))
    unobserved: set[str] = set()
    for source in sources:
        for owner in re.findall(rf"@Local\s+(?:private\s+)?(\w+)\s*:\s*{model_name}\b", source):
            mutation = rf"\bthis\.{re.escape(owner)}\.({fields})\s*(?:\+\+|--|[+\-*/]=|=(?!=))"
            unobserved.update(set(re.findall(mutation, source)) - traced)
    return unobserved


def _check_editor_mutation(generated_sources: list[str]) -> list[dict[str, str]]:
    sources = [_mask_arkts_trivia(source, keep_literals=False) for source in generated_sources
               if "RecipeValues" in source or "TastingValues" in source]
    issues = []
    for editor, model_name, fields in (
        ("recipe", "RecipeValues", "dose|ratio|temperature"),
        ("tasting", "TastingValues", "rating|acidity|sweetness|body|tags|note"),
    ):
        unobserved = _unobserved_editor_fields(sources, model_name, fields)
        if unobserved:
            issues.append({
                "code": f"unobserved_{editor}_value_mutation", "unit_id": f"runtime.{editor}",
                "detail": f"@Local {editor} values mutate untracked fields {', '.join(sorted(unobserved))}; replace the value or observe those fields",
            })
    return issues


def _check_packaged_image_input(generated_sources: list[str]) -> list[dict[str, str]]:
    for source in generated_sources:
        if "getRawFd" not in source or "createImageSource" not in source:
            continue
        code = _mask_arkts_trivia(source, keep_literals=False)
        descriptors = re.findall(r"\b(\w+)\s*(?::[^=;\n]+)?\s*=\s*(?:await\s+)?(?:[\w.]+\.)?getRawFd\s*\(", code)
        if any(re.search(rf"\bcreateImageSource\s*\(\s*{re.escape(name)}\s*\.\s*fd\b", code)
               for name in descriptors):
            return [{
                "code": "rawfile_image_descriptor_loses_offset", "unit_id": "runtime.image",
                "detail": "pass the complete RawFileDescriptor or exact rawfile bytes to createImageSource",
            }]
    return []


def _check_source_rawfiles(root: Path, sources: dict[Path, str]) -> list[dict[str, str]]:
    """Detect statically named source assets absent from the migrated package inputs."""
    inventory = root / "spec/.i2h/resources-inventory.json"
    if not inventory.is_file():
        return []
    data = _read(inventory)
    assets: dict[str, set[str]] = {}
    for asset in data.get("resources", {}).get("standalone_assets", []):
        if not isinstance(asset, dict) or asset.get("exists") is not True:
            continue
        source = asset.get("path")
        if isinstance(source, str) and re.fullmatch(r"[0-9a-f]{64}", str(asset.get("sha256", ""))):
            assets.setdefault(PurePosixPath(source).name, set()).add(source)
    if not assets:
        return []
    raw_roots = {}
    for path in sources:
        if not path.is_relative_to(root):
            continue
        parts = path.relative_to(root).parts
        for index in range(len(parts) - 2):
            if parts[index:index + 3] == ("src", "main", "ets"):
                raw_roots[path] = root.joinpath(*parts[:index], "src", "main", "resources", "rawfile")
                break
    known_raw_roots = set(raw_roots.values())
    literal = r"""(['"])([^'"\\\r\n]+)\1"""
    constant = re.compile(r"^[ \t]*(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*(?::\s*string)?\s*=", re.M)
    call = re.compile(r"\.\s*getRaw(?:FileContent|Fd)(?:Sync)?\s*\(")
    variable_arg = re.compile(r"\s*([A-Za-z_$][\w$]*)\s*[,)]")
    issues = []
    for path, source in sources.items():
        if path not in raw_roots or "getRaw" not in source:
            continue
        code = _mask_arkts_trivia(source, keep_literals=False)
        reads = [(source[match.end():], variable_arg.match(code, match.end())) for match in call.finditer(code)]
        name_counts = Counter(match[1] for _, match in reads if match)
        values = {}
        for declaration in constant.finditer(code):
            name = declaration[1]
            match = re.match(rf"\s*{literal}\s*(?=[;\r\n]|$)", source[declaration.end():])
            if match and name_counts[name] and len(re.findall(rf"\b{re.escape(name)}\b", code)) == name_counts[name] + 1:
                values[name] = match[2]
        for snippet, variable in reads:
            direct = re.match(rf"\s*{literal}\s*[,)]", snippet)
            name = direct[2] if direct else values.get(variable[1]) if variable else None
            if not name:
                continue
            key = PurePosixPath(name)
            if key.is_absolute() or ".." in key.parts or ":" in name or not key.name:
                continue
            matches = assets.get(key.name, set())
            if len(matches) != 1 or any((raw / name).is_file() for raw in known_raw_roots):
                continue
            expected = raw_roots[path] / name
            source_asset = next(iter(matches))
            issues.append({
                "code": "source_rawfile_missing",
                "unit_id": "runtime.resources",
                "detail": (f"{path.relative_to(root).as_posix()}: {source_asset} is read as {name!r}, "
                           f"but {expected.relative_to(root).as_posix()} is absent"),
            })
    return issues


def _traced_router_flags(root: Path, path: Path, source: str, host: str) -> set[str]:
    router = re.search(
        rf"@(?:Local|Param)\s+(?:(?:private|protected|public|readonly)\s+)*router\s*:\s*({IDENTIFIER})"
        r"(?=\s*[=;]|[ \t]*(?:\r?\n|$))", host,
    )
    imported = local_imports(root, path, source).get(router[1]) if router else None
    if imported is None:
        return set()
    model_path, symbol = imported
    try:
        model = _code(model_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return set()
    declaration = re.search(rf"@ObservedV2\s+(?:export\s+)?class\s+{re.escape(symbol)}(?![\w$])[^{{;]*\{{", model)
    if not declaration:
        return set()
    end = _closing_delimiter(model, declaration.end(), "{", "}")
    if end is None:
        return set()
    body = model[declaration.end():end]
    return set(re.findall(
        rf"@Trace\s+(?:(?:private|protected|public|readonly)\s+)*({IDENTIFIER})\s*:\s*boolean"
        r"(?=\s*[=;]|[ \t]*(?:\r?\n|$))", body,
    ))


def _check_state_and_persistence_contract(root: Path, sources: dict[Path, str], *,
                                          database_sources=None, clean_install=()) -> list[dict[str, str]]:
    """Catch high-signal cross-platform runtime traps before a HAP is accepted."""
    errors: list[dict[str, str]] = []
    root_hosts = ((path, source) for path, source in sources.items() if re.search(r"\b(?:struct|class)\s+RootView\b", source))
    for path, source in root_hosts:
        if re.search(r"\bprivate\s+(?:readonly\s+)?router\s*:\s*\w+", source) and not re.search(
            r"@(?:Local|State|ObjectLink|Provide|Consume)\s+router\b", source
        ):
            errors.append({
                "code": "observable_state_owner_missing",
                "unit_id": "runtime.RootView",
                "detail": "RootView router state must use an ArkUI observation decorator so route changes invalidate the host",
            })
        host = _component_bodies(_code(source)).get("RootView", "")
        bindings = re.findall(r"\.\s*bind(?:Sheet|ContentCover)\s*\(\s*(this\s*\.\s*router\s*\.[^,)]*)", host)
        flags = _traced_router_flags(root, path, source, host) if bindings else set()
        for expression in bindings:
            expression = expression.strip()
            direct = re.fullmatch(rf"this\s*\.\s*router\s*\.\s*({IDENTIFIER})", expression)
            if direct and direct[1] in flags:
                continue
            errors.append({
                "code": "presentation_state_derived_binding",
                "unit_id": "runtime.RootView",
                "detail": f"modal binding uses derived or unproven router state {expression!r}; bind an observable boolean instead",
            })
    for source in sources.values():
        if _has_duplicate_sheet_binding(source):
            errors.append({
                "code": "multiple_sheets_on_same_host",
                "unit_id": "runtime.presentation",
                "detail": "a component modifier chain contains multiple bindSheet calls; mount each sheet on a distinct host",
            })
        if "deliveryTime" in source and "notificationManager" in source:
            code = _mask_arkts_trivia(source, keep_literals=False)
            if (re.search(r"\bnotificationManager\s*\.\s*publish\s*\(", code)
                and re.search(r"\bdeliveryTime\s*:\s*[\w.\s]*\b(?:plannedEndAt|scheduledAt|triggerAt|dueAt)\b", code)):
                errors.append({
                    "code": "notification_deadline_not_scheduled",
                    "unit_id": "runtime.notification",
                    "detail": "NotificationRequest.deliveryTime is generated by the system; use a scheduled reminder for a future deadline",
                })
    database_sources = sources if database_sources is None else database_sources
    for source in database_sources.values():
        if "relationalStore" not in source:
            continue
        source = _mask_arkts_trivia(source, keep_literals=True)
        if not re.search(r"\bCREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\b", source, flags=re.IGNORECASE):
            continue
        code = _mask_arkts_trivia(source, keep_literals=False)
        if _count_assumes_id(source, code):
            errors.append({
                "code": "database_count_assumes_id",
                "unit_id": "runtime.database",
                "detail": "generic table count queries a hard-coded id column; metadata tables may use key or another primary key",
            })
    errors.extend(migration_findings(root, database_sources, clean_install))
    return errors


def _check_symbol_fidelity(source: str, unit: dict[str, Any], relative: str) -> list[dict[str, str]]:
    """Reject isolated Unicode/emoji glyphs used as visual icon substitutes."""
    if _SYMBOL_FIDELITY_MARKER.search(source):
        return []
    errors: list[dict[str, str]] = []
    unit_id = str(unit.get("unit_id", ""))
    # Restrict detection to string literals.  This avoids treating arithmetic
    # plus/minus or operators in normal ArkTS expressions as visual glyphs.
    for match in re.finditer(r"(['\"])(?P<value>(?:\\.|(?!\1).)*)\1", source, flags=re.DOTALL):
        value = match.group("value")
        hits = [symbol for symbol in _SYMBOL_SUBSTITUTES if symbol in value]
        # '+' and '−' are common in ordinary copy, so only reject them when
        # they are the whole literal.  The other glyphs are icon-shaped and
        # are rejected whenever they appear in a literal.
        hits = [symbol for symbol in hits if symbol not in {"+", "−"} or value.strip() == symbol]
        if not hits:
            continue
        for symbol in sorted(set(hits)):
            errors.append({
                "code": "unicode_symbol_substitute",
                "unit_id": unit_id,
                "detail": f"{relative}: literal {symbol!r} requires a mapped asset/SF Symbol or symbol_fidelity approval",
            })
    return errors



def _modifiers_after(code: str, start: int) -> dict[str, str]:
    values = {}
    while match := _MODIFIER.match(code, start):
        end = _closing_delimiter(code, match.end(), "(", ")")
        if end is None:
            break
        values[match[1]] = code[match.end():end].strip()
        start = end + 1
    return values


def _sheet_close_enabled(options: str) -> bool:
    # Inspect only literal, top-level properties. A spread or computed key
    # can override showClose at runtime.
    properties = options[1:-1] + ","
    start = index = 0
    values = []
    delimiters = {"(": ")", "{": "}", "[": "]"}
    while index < len(properties):
        char = properties[index]
        if char in delimiters:
            end = _closing_delimiter(properties, index + 1, char, delimiters[char])
            if end is None:
                return False
            index = end
        elif char == ",":
            property_text = properties[start:index].strip()
            start = index + 1
            if property_text:
                match = re.fullmatch(r"(\w+)\s*:\s*(.*)", property_text, re.S)
                if not match:
                    return False
                if match[1] == "showClose":
                    values.append(match[2])
        index += 1
    return values in ([], ["true"])


def _native_close_sheet_contents(source: str) -> list[tuple[str, set[str]]]:
    code = _mask_arkts_trivia(source, keep_literals=False)
    sheets = []
    for owner, component in _component_bodies(code).items():
        for method in _reachable(component, "build").values():
            for binding in _BIND_SHEET.finditer(method):
                end = _closing_delimiter(method, binding.end(), "(", ")")
                if end is None:
                    continue
                arguments = re.fullmatch(
                    r"\s*this\.\w+\s*,\s*this\.(\w+)\s*\(\s*\)\s*(?:,\s*(\{.*\}))?\s*",
                    method[binding.end():end], re.S,
                )
                if not arguments:
                    continue
                builder, options = arguments.groups()
                if options and not _sheet_close_enabled(options):
                    continue
                contents = "\n".join(_reachable(component, builder).values())
                calls = set(re.findall(r"(?<![\w.$])([A-Z_$][\w$]*)\s*\(", contents))
                if calls and (f"{owner}.{builder}", calls) not in sheets:
                    sheets.append((f"{owner}.{builder}", calls))
    return sheets


def _has_page_close_action(source: str, symbol: str, builder: str) -> bool:
    component = _component_bodies(_mask_arkts_trivia(source, keep_literals=True)).get(symbol, "")
    for method in _reachable(component, builder).values():
        code = _mask_arkts_trivia(method, keep_literals=False)
        controls = re.finditer(
            r"(?<![\w.$])(?:Text|Button)\s*\(\s*(['\"])(?:关闭|取消|Close|Cancel)\1\s*\)",
            method,
        )
        for control in controls:
            if code[control.start()].isspace():
                continue
            action = _modifiers_after(code, control.end()).get("onClick", "")
            if re.fullmatch(
                r"\(\s*\)\s*=>\s*(?:\{\s*)?this\.(?:onClose|onDismiss|closeAll|dismiss)\s*\(\s*\)\s*;?\s*\}?",
                action,
            ):
                return True
    return False


def _check_sheet_close_actions(root: Path, units: list[dict], sources: dict[Path, str]) -> list[dict[str, str]]:
    sheets = [(path, slot, calls) for path, source in sources.items() if "bindSheet" in source
              for slot, calls in _native_close_sheet_contents(source)]
    if not sheets:
        return []
    errors = []
    for unit in units:
        output = unit.get("output") or {}
        symbol, relative = output.get("symbol"), output.get("file")
        if not isinstance(symbol, str) or not isinstance(relative, str):
            continue
        path = root / relative
        source = sources.get(path, "")
        if not _has_page_close_action(source, symbol, output.get("builder") or "build"):
            continue
        for host, slot, calls in sheets:
            names = {symbol} if host == path else _imports(root, sources[host], host, path.resolve(), symbol)
            if calls & names:
                errors.append({
                    "code": "duplicate_sheet_close_action",
                    "unit_id": unit.get("unit_id", ""),
                    "detail": f"{host.relative_to(root)}:{slot} enables the native close button while {symbol} renders its own close action",
                })
    return errors


def _literal_number(value: str, code: str) -> float | None:
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        return float(value)
    if not re.fullmatch(r"[A-Za-z_]\w*", value):
        return None
    matches = re.findall(
        rf"\bconst\s+{re.escape(value)}(?:\s*:\s*number)?\s*=\s*(\d+(?:\.\d+)?)\s*;",
        code,
    )
    return float(matches[0]) if len(matches) == 1 else None


def _has_rating_symbol_contract(source: str, row: dict) -> bool:
    code = _mask_arkts_trivia(source, keep_literals=False)
    filled, empty = map(re.escape, row["target_symbols"])
    branches = re.compile(
        rf"""\s*[\w.]+\s*>=\s*[\w.]+\s*\?\s*\$r\(\s*(['"])sys\.symbol\.{filled}\1\s*\)
             \s*:\s*\$r\(\s*(['"])sys\.symbol\.{empty}\2\s*\)\s*""",
        re.VERBOSE,
    )
    width, height = row["minimum_button_pt"]
    for button in re.finditer(r"\bButton\s*\(", code):
        options = _closing_delimiter(code, button.end(), "(", ")")
        if options is None or not (block := re.match(r"\s*\{", code[options + 1:])):
            continue
        start = options + 1 + block.end()
        end = _closing_delimiter(code, start, "{", "}")
        if end is None:
            continue
        glyph = re.match(r"\s*SymbolGlyph\s*\(", code[start:end])
        if glyph is None:
            continue
        glyph_args = start + glyph.end()
        glyph_end = _closing_delimiter(code, glyph_args, "(", ")")
        if glyph_end is None or glyph_end >= end or not branches.fullmatch(source[glyph_args:glyph_end]):
            continue
        size = _literal_number(_modifiers_after(code, glyph_end + 1).get("fontSize", ""), code)
        button_modifiers = _modifiers_after(code, end + 1)
        w = _literal_number(button_modifiers.get("width", ""), code)
        h = _literal_number(button_modifiers.get("height", ""), code)
        if size == row["symbol_font_pt"] and w is not None and h is not None and w >= width and h >= height:
            return True
    return False


def _symbol_resolves(row: dict, generated_sources: list[str]) -> bool:
    target = re.escape(row["target_symbol"])
    direct = rf"""\$r\(\s*['"]sys\.symbol\.{target}['"]\s*\)"""
    sf_name = re.escape(row["source_symbol"])
    for candidate in generated_sources:
        candidate_code = _mask_arkts_trivia(candidate, keep_literals=False)
        resolver = re.search(r"\bfunction\s+symbolOf\s*\([^)]*\)[^{]*\{", candidate_code)
        if resolver is None:
            continue
        end = _closing_delimiter(candidate_code, resolver.end(), "{", "}")
        if end is None:
            continue
        body = _mask_arkts_trivia(candidate[resolver.end():end], keep_literals=True)
        if re.search(rf"""\bcase\s+['"]{sf_name}['"]\s*:\s*return\s+{direct}""", body):
            return True
    return False


def _has_tab_symbol_contract(source: str, row: dict, generated_sources: list[str]) -> bool:
    code = _mask_arkts_trivia(source, keep_literals=False)
    label = re.escape(row["label"])
    literal = rf"""(?:'{label}'|"{label}")"""
    target = re.escape(row["target_symbol"])
    direct = rf"""\$r\(\s*['"]sys\.symbol\.{target}['"]\s*\)"""
    sf_name = re.escape(row["source_symbol"])
    mapped = _symbol_resolves(row, generated_sources)
    symbol = rf"(?:{direct}|['\"]{sf_name}['\"])" if mapped else direct
    pair = rf"(?:{literal}\s*,\s*{symbol}|\btext\s*:\s*{literal}\s*,\s*icon\s*:\s*{symbol})"
    visible = _mask_arkts_trivia(source, keep_literals=True)
    for call in re.finditer(r"\b(floatingTabItem|tabBar)\s*\(", code):
        end = _closing_delimiter(code, call.end(), "(", ")")
        leading_index = r"(?:[A-Za-z0-9_]+\s*,\s*)?" if call[1] == "floatingTabItem" else ""
        if end is not None and re.match(rf"\s*\{{?\s*{leading_index}{pair}\s*(?:,|\}}|$)", visible[call.end():end]):
            return True
    return False


def _has_primary_button_symbol_contract(source: str, row: dict, sources: list[str]) -> bool:
    if not _symbol_resolves(row, sources):
        return False
    defaults = []
    for candidate in sources:
        code = _mask_arkts_trivia(candidate, keep_literals=False)
        declaration = re.search(r"\bstruct\s+PrimaryButton\s*\{", code)
        if declaration is None:
            continue
        end = _closing_delimiter(code, declaration.end(), "{", "}")
        if end is None:
            continue
        body_code = code[declaration.end():end]
        if not re.search(r"\bSymbolGlyph\s*\(\s*symbolOf\s*\(\s*this\.trailingSymbol\s*\)\s*\)", body_code):
            continue
        body = _mask_arkts_trivia(candidate[declaration.end():end], keep_literals=True)
        match = re.search(r"""@Param\s+trailingSymbol\s*:\s*string\s*=\s*(['"])([\w.-]+)\1""", body)
        defaults.append(match[2] if match else None)
    if len(defaults) != 1:
        return False

    label = re.escape(row["label"])
    expected = row["source_symbol"]
    code = _mask_arkts_trivia(source, keep_literals=False)
    visible = _mask_arkts_trivia(source, keep_literals=True)
    found = []
    for call in re.finditer(r"\bPrimaryButton\s*\(\s*\{", code):
        end = _closing_delimiter(code, call.end(), "{", "}")
        if end is None:
            continue
        props = visible[call.end():end]
        if not re.match(rf"""\s*title\s*:\s*(?:'{label}'|"{label}")\s*(?=,|$)""", props):
            continue
        override = re.match(r"""\s*title\s*:\s*(['"]).*?\1\s*,\s*trailingSymbol\s*:\s*(['"])([\w.-]+)\2\s*(?=,|$)""", props)
        if override:
            found.append(override[3])
        elif re.search(r"\btrailingSymbol\s*:", props):
            return False
        else:
            found.append(defaults[0])
    return bool(found) and all(symbol == expected for symbol in found)


def _symbol_rows(obligations: Any) -> list[dict]:
    if not isinstance(obligations, dict):
        return []
    return obligations.get("system_symbol_fidelity") or []


def _has_label_symbol_pair(source: str, row: dict) -> bool:
    code = _mask_arkts_trivia(source, keep_literals=False)
    label = re.escape(row["label"])
    target = re.escape(row["target_symbol"])
    expected = {
        "Text": re.compile(rf"""\s*(['"]){label}\1\s*"""),
        "SymbolGlyph": re.compile(rf"""\s*\$r\(\s*(['"])sys\.symbol\.{target}\1\s*\)\s*"""),
    }
    for layout in re.finditer(r"(?<![\w.])(?:Row|Column|Flex|Stack|Button)\s*\(", code):
        end = _closing_delimiter(code, layout.end(), "(", ")")
        if end is None or not (block := re.match(r"\s*\{", code[end + 1:])):
            continue
        start = end + 1 + block.end()
        end = _closing_delimiter(code, start, "{", "}")
        if end is None:
            continue
        found = set()
        depth = 0
        for token in re.compile(r"(?<![\w.])(Text|SymbolGlyph)\s*(?=\()|[(){}\[\]]").finditer(code, start, end):
            if name := token[1]:
                if depth == 0:
                    args_start = token.end() + 1
                    args_end = _closing_delimiter(code, args_start, "(", ")")
                    if args_end is not None and args_end < end and expected[name].fullmatch(source[args_start:args_end]):
                        found.add(name)
            else:
                depth += 1 if token[0] in "({[" else -1
        if found == expected.keys():
            return True
    return False


def check_label_symbols(source: str, unit: dict) -> list[dict[str, str]]:
    rows = [row for row in _symbol_rows(unit.get("source_obligations"))
            if row["role"] == "label" and row.get("target_symbol")]
    if not rows:
        return []
    output = unit.get("output", {})
    components = _component_bodies(_code(source, keep_strings=True))
    if symbol := output.get("symbol"):
        components = {symbol: components.get(symbol, "")}
    builders = [body for component in components.values()
                for body in _reachable(component, output.get("builder", "build")).values()]
    return [
        {"code": "mapped_system_symbol_mismatch", "unit_id": unit["unit_id"],
         "detail": f'Swift line {row["line"]}: {row["label"]} must share a rendered layout with SDK symbol {row["target_symbol"]}'}
        for row in rows if not any(_has_label_symbol_pair(body, row) for body in builders)
    ]


def _icon_render_code(source: str, literals: dict[str, str]) -> str:
    # Keep literal values alongside safe tokens so the renderer parser cannot
    # mistake a parenthesis, brace or apparent Image call inside a string for UI.
    prefix = '$i2hIconLiteral'
    while prefix in source:
        prefix += '_'
    def token(match):
        if match.lastgroup == 'comment':
            return re.sub(r'[^\r\n]', ' ', match[0])
        name = f'{prefix}{len(literals)}'
        literals[name] = match[0]
        return name

    return _ARKTS_TRIVIA.sub(token, source)


def _icon_visible_scope(code: str) -> str:
    blocked = []
    branch = re.compile(r'\bif\s*\(\s*(true|false)\s*\)\s*\{')
    for branch_match in branch.finditer(code):
        end = _closing_delimiter(code, branch_match.end(), '{', '}')
        if end is None:
            continue
        if branch_match[1] == 'false':
            blocked.append((branch_match.end(), end))
        elif alternate := re.match(r'\s*else\s*\{', code[end + 1:]):
            start = end + 1 + alternate.end()
            close = _closing_delimiter(code, start, '{', '}')
            if close is not None:
                blocked.append((start, close))
    # Declaration and return expressions are not declarative ArkUI statements.
    for statement in re.finditer(r'(?:^|(?<=;))[ \t]*(?:const|let|var|function|return|throw)\b', code, re.M):
        end = statement.end()
        while end < len(code) and code[end] not in ';\r\n':
            opening = code[end]
            if opening in _DELIMITERS:
                close = _closing_delimiter(code, end + 1, opening, _DELIMITERS[opening])
                if close is None:
                    break
                end = close
            end += 1
        blocked.append((statement.start(), end))
    for start, end in blocked:
        code = code[:start] + ' ' * (end - start) + code[end:]
    return code


def _rendered_asset_icons(root: Path, source: str, output: dict, *, geometry=None) -> dict[str, list[str | None]]:
    try:
        path = _project_file(root, output.get('file'))
    except ValueError:
        return {}
    literals: dict[str, str] = {}
    files: dict[Path, tuple[dict[str, str], dict[str, tuple[Path, str]], set[str]]] = {}
    file_sources = {}
    rendered = {}
    media_root = _icon_media_dirs(root, output)[:1]

    def load(path: Path, text: str | None = None):
        if path not in files:
            try:
                data = text if text is not None else path.read_text(encoding='utf-8')
            except (OSError, UnicodeError):
                data = ''
            encoded = _icon_render_code(data, literals)
            file_sources[path] = data
            exports = set(re.findall(rf'\bexport\s+struct\s+({IDENTIFIER})\b', encoded))
            files[path] = _component_bodies(encoded), local_imports(root, path, data), exports
        return files[path]

    load(path, source)

    def value(expr: str, bindings: dict[str, str]) -> str:
        expression = expr.strip()
        return bindings.get(expression, expression)

    def literal(expr: str, bindings: dict[str, str]) -> str:
        return literals.get(value(expr, bindings), '')

    def visit(owner, name, arguments, bindings, active, inherited_geometry=()):
        file, symbol = owner
        code = load(file)[0].get(symbol, '')
        builders = {match[1]: match.end() for match in _BUILDER_MEMBER.finditer(code)}
        if name not in builders:
            return
        start = builders[name]
        end = _closing_delimiter(code, start, '(', ')')
        if end is None:
            return
        parameters = _action_arguments(code, code, start, end)
        resolved = {}
        for parameter, argument in zip(parameters, arguments):
            if declaration := re.match(rf'({IDENTIFIER})\s*:', parameter):
                resolved[declaration[1]] = value(argument, bindings)
        member = owner, name
        if member not in active:
            walk(owner, _method(code, name) or '', resolved, active | {member}, inherited_geometry)

    def callback(owner, expression, bindings, active, inherited_geometry=()):
        if member := re.fullmatch(rf'this\s*\.\s*({IDENTIFIER})(?:\s*\((.*)\))?', expression, re.S):
            arguments = member[2] or ''
            visit(owner, member[1], _action_arguments(arguments, arguments, 0, len(arguments)), bindings, active,
                  inherited_geometry)
        elif '=>' in expression:
            body = expression.split('=>', 1)[1].strip()
            walk(owner, body[1:-1] if body.startswith('{') and body.endswith('}') else body, bindings, active,
                 inherited_geometry)

    def mount_component(owner, name, arguments, bindings, active, inherited_geometry=()):
        file, _ = owner
        components, imports, exports = load(file)
        path, symbol = imports.get(name, (file, name))
        child = path, symbol
        member = child, 'build'
        if member in active:
            return
        if path != file:
            if _icon_media_dirs(root, {'file': str(path)})[:1] != media_root:
                return
            components, _, exports = load(path)
            if symbol not in exports:
                return
        if symbol not in components:
            return
        code = components[symbol]
        parameters = set(re.findall(
            rf'@(?:Param|Prop)\b\s+(?:(?:public|private|readonly)\s+)*({IDENTIFIER})\s*:', code,
        ))
        properties = {}
        arguments = arguments.strip()
        if arguments:
            if not arguments.startswith('{') or not arguments.endswith('}'):
                return
            for argument in _action_arguments(arguments, arguments, 1, len(arguments) - 1):
                if not argument:
                    continue
                property_binding = re.fullmatch(rf'({IDENTIFIER})\s*:\s*(.+)', argument, re.S)
                if not property_binding:
                    return
                key, expression = property_binding.groups()
                if key in parameters:
                    if 'this.' + key in properties:
                        return
                    properties['this.' + key] = value(expression, bindings)
        walk(child, _method(code, 'build') or '', properties, active | {member}, inherited_geometry)

    def walk(owner, scope, bindings, active, inherited_geometry=()):
        local, imported, _ = load(owner[0])
        for name, arguments, children, modifiers in render_calls(_icon_visible_scope(scope)):
            attrs = dict(modifiers)
            transforms = tuple(key for key in ('scale', 'transform', 'aspectRatio', 'rotate') if key in attrs)
            current_geometry = (*inherited_geometry, *transforms)
            if (re.fullmatch(r'Visibility\s*\.\s*(?:None|Hidden)', attrs.get('visibility', ''))
                    or any(re.fullmatch(r'0(?:\.0+)?', value(attrs.get(key, ''), bindings))
                           for key in ('width', 'height', 'opacity'))):
                continue
            if name == 'Image' and name not in local and name not in imported:
                identifier = literal(attrs.get('id', ''), bindings).strip("\"'")
                if re.fullmatch(r'i2h-icon-[0-9a-f]{12}', identifier):
                    resource = re.fullmatch(r'\$r\s*\(\s*([\w$]+)\s*\)', value(arguments, bindings))
                    media = re.fullmatch(r"""(['"])app\.media\.([a-z][a-z0-9_]*)\1""",
                                         literals.get(resource[1], '') if resource else '')
                    rendered.setdefault(identifier, []).append(media[2] if media else None)
                    if geometry is not None:
                        geometry.setdefault(identifier, []).append({
                            **{axis: _literal_number(value(attrs.get(axis, ''), bindings), file_sources[owner[0]])
                               for axis in ('width', 'height')},
                            'geometry_modifiers': current_geometry,
                        })
            parts = _action_arguments(arguments, arguments, 0, len(arguments))
            if name.startswith('this.'):
                visit(owner, name[5:], parts, bindings, active, current_geometry)
            elif name in {'ForEach', 'LazyForEach', 'Repeat'} and len(parts) > 1:
                callback(owner, parts[1], bindings, active, current_geometry)
            else:
                mount_component(owner, name, arguments, bindings, active, current_geometry)
            walk(owner, children, bindings, active, current_geometry)
            for modifier, payload in modifiers:
                if modifier not in {'bindContentCover', 'bindSheet', 'navDestination'}:
                    continue
                parts = _action_arguments(payload, payload, 0, len(payload))
                index = 0 if modifier == 'navDestination' else 1
                if len(parts) > index:
                    callback(owner, parts[index], bindings, active, current_geometry)

    entry = output.get('builder') or 'build'
    owner = path, output.get('symbol')
    if not isinstance(owner[1], str) or not isinstance(entry, str):
        return {}
    walk(owner, _method(load(path)[0].get(owner[1], ''), entry) or '', {}, {(owner, entry)})
    return rendered


def _icon_media_dirs(root: Path, output: dict) -> tuple[Path, ...]:
    try:
        path = _project_file(root, output.get('file')).relative_to(root)
    except ValueError:
        return ()
    for index in range(len(path.parts) - 2):
        if path.parts[index:index + 3] == ('src', 'main', 'ets'):
            return (root.joinpath(*path.parts[:index], 'src/main/resources/base/media'),
                    root / 'AppScope/resources/base/media')
    return ()


def check_asset_icons(
    root: Path, source: str, unit: dict, *, check_media: bool = True,
) -> list[dict[str, str]]:
    obligations = unit.get('source_obligations') or {}
    if not isinstance(obligations, dict) or 'asset_icon_fidelity' not in obligations:
        return []
    rows = obligations['asset_icon_fidelity']
    unit_id = str(unit.get('unit_id', ''))
    if not isinstance(rows, list):
        return [{'code': 'asset_icon_obligation_invalid', 'unit_id': unit_id,
                 'detail': 'asset_icon_fidelity must list source icon occurrences'}]
    if not rows:
        return []
    output = unit.get('output') or {}
    rendered = _rendered_asset_icons(root, source, output)
    media_dirs = _icon_media_dirs(root, output) if check_media else ()
    errors = []
    seen = set()
    for row in rows:
        identifier = row.get('icon_id') if isinstance(row, dict) else None
        media = row.get('target_media') if isinstance(row, dict) else None
        if (not isinstance(identifier, str) or not re.fullmatch(r'i2h-icon-[0-9a-f]{12}', identifier)
                or not isinstance(media, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', media)
                or identifier in seen):
            errors.append({'code': 'asset_icon_obligation_invalid', 'unit_id': unit_id,
                           'detail': f'invalid or repeated icon occurrence {identifier!r}'})
            continue
        seen.add(identifier)
        actual = rendered.get(identifier, [])
        label = f'Swift line {row.get("line")}: {row.get("source_asset")} ({identifier})'
        if not actual:
            errors.append({'code': 'asset_icon_missing', 'unit_id': unit_id,
                           'detail': f'{label} requires a reachable Image with this ID'})
        elif len(actual) != 1:
            errors.append({'code': 'asset_icon_binding_duplicate', 'unit_id': unit_id,
                           'detail': f'{label} matches {len(actual)} reachable Image nodes'})
        elif actual[0] != media:
            errors.append({'code': 'asset_icon_media_mismatch', 'unit_id': unit_id,
                           'detail': f'{label} requires app.media.{media}, found {actual[0]!r}'})
        if check_media and not any(
            file.stem == media and file.is_file() and file.resolve().is_relative_to(root)
            for folder in media_dirs for file in folder.glob(f'{media}.*')
        ):
            errors.append({'code': 'asset_icon_media_missing', 'unit_id': unit_id,
                           'detail': f'{label} requires app.media.{media} in the output module or AppScope base media'})
    return errors


def check_date_formats(source: str, unit: dict) -> list[dict[str, str]]:
    obligations = unit.get("source_obligations")
    rows = obligations.get("date_format_calls") if isinstance(obligations, dict) else None
    if not rows:
        return []
    output = unit.get("output") or {}
    code = _mask_arkts_trivia(source, keep_literals=False)
    component = _component_bodies(code).get(output.get("symbol"), "")
    builders = _reachable(component, output.get("builder") or "build")
    errors = []
    for row in rows:
        # Match the same value in the rendered slot. Renamed fields, wrapper
        # formatters and explicit locale options still require runtime review.
        value = r"\s*\.\s*".join(re.escape(part) for part in row["value_path"].split("."))
        unqualified = rf"new\s+Date\s*\(\s*{value}\s*\)\s*\.\s*toLocaleString\s*\(\s*\)"
        if row["slot"] == "text":
            pattern = rf"(?<![\w.])Text\s*\(\s*{unqualified}\s*\)"
        else:
            pattern = rf"(?<![\w.])SectionHeading\s*\(\s*\{{[^{{}}]*\bsubtitle\s*:\s*{unqualified}\s*(?=[,}}])"
        if any(re.search(pattern, body) for body in builders.values()):
            errors.append({
                "code": "date_format_unqualified_locale",
                "unit_id": unit["unit_id"],
                "detail": (f'Swift line {row["line"]}: {row["value_path"]} specifies date .{row["date_style"]} '
                           f'and time .{row["time_style"]}; the rendered slot uses toLocaleString() defaults'),
            })
    return errors


def _local_clipboard_only(action: str, component: str) -> bool:
    """Recognize closed local handlers. Leave unknown helpers for runtime review."""
    handlers = [action]
    resolved = set()
    allowed_calls = {"catch", "if", "pasteboard.createData", "promptAction.showToast",
                     "hilog.info", "hilog.warn", "hilog.error"}
    clipboard_write = re.compile(
        r"(?<![\w.$])pasteboard\s*\.\s*getSystemPasteboard\s*\(\s*\)\s*\.\s*setData\s*\("
    )
    found_write = False
    while handlers:
        body = handlers.pop()
        body, writes = clipboard_write.subn("=", body)
        found_write |= bool(writes)
        for match in re.finditer(r"(?<![\w$])([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*\(", body):
            name = re.sub(r"\s+", "", match[1])
            if name in allowed_calls or name.endswith(".join"):
                continue
            if not name.startswith("this.") or name.count(".") != 1:
                return False
            method = name.removeprefix("this.")
            if method not in resolved:
                target = _method(component, method)
                if target is None:
                    return False
                handlers.append(target)
                resolved.add(method)
    return found_write


def check_share_links(source: str, unit: dict) -> list[dict[str, str]]:
    obligations = unit.get("source_obligations")
    rows = obligations.get("share_link_calls") if isinstance(obligations, dict) else None
    if not rows:
        return []
    output = unit.get("output") or {}
    symbol = output.get("symbol")
    component = _component_bodies(_mask_arkts_trivia(source, keep_literals=True)).get(symbol, "")
    code = _mask_arkts_trivia(component, keep_literals=False)
    errors = []
    for row in rows:
        if not (label := row.get("label")):
            continue
        quoted = rf"(['\"]){re.escape(label)}\1"
        for builder in _reachable(component, output.get("builder") or "build").values():
            masked = _mask_arkts_trivia(builder, keep_literals=False)
            for button in re.finditer(r"(?<![\w.])Button\s*\(", masked):
                end = _closing_delimiter(masked, button.end(), "(", ")")
                if end is None:
                    continue
                has_label = re.match(rf"\s*{quoted}\s*(?=,|$)", builder[button.end():end])
                if content := re.match(r"\s*\{", masked[end + 1:]):
                    start = end + 1 + content.end()
                    end = _closing_delimiter(masked, start, "{", "}")
                    if end is None:
                        continue
                    labels = re.finditer(rf"(?<![\w.])Text\s*\(\s*{quoted}\s*\)", builder[start:end])
                    has_label = any(not masked[start + match.start()].isspace() for match in labels)
                action = _modifiers_after(masked, end + 1).get("onClick", "")
                if has_label and _local_clipboard_only(action, code):
                    errors.append({
                        "code": "share_link_clipboard_only", "unit_id": unit["unit_id"],
                        "detail": f'Swift line {row["line"]}: {label} is wired only to a local clipboard handler',
                    })
    return errors


def _check_mapped_symbols(source: str, obligations: dict, unit_id: str, sources: list[str]) -> list[dict[str, str]]:
    errors = []
    for row in _symbol_rows(obligations):
        if row["role"] == "tab":
            matched = _has_tab_symbol_contract(source, row, sources)
            detail = f'{row["label"]}: expected SDK symbol {row["target_symbol"]} at the tab call'
        elif row["role"] == "rating":
            matched = _has_rating_symbol_contract(source, row)
            detail = (f'expected filled/empty branches {row["target_symbols"]}, glyph size {row["symbol_font_pt"]}, '
                      f'and an independent button minimum {row["minimum_button_pt"]}')
        elif row["role"] == "primary_button" and row.get("target_symbol"):
            matched = _has_primary_button_symbol_contract(source, row, sources)
            detail = (f'{row["label"]}: expected PrimaryButton trailing symbol '
                      f'{row["source_symbol"]} resolved to {row["target_symbol"]}')
        else:
            continue
        if not matched:
            errors.append({"code": "mapped_system_symbol_mismatch", "unit_id": unit_id,
                           "detail": f'Swift line {row["line"]}: {detail}'})
    return errors

def _check_unit(root: Path, unit: dict[str, Any], generated_sources=None) -> list[dict[str, str]]:
    output = unit.get("output") or {}
    relative = output.get("file")
    obligations = unit.get("source_obligations") or {}
    if not isinstance(relative, str):
        return []
    if not isinstance(obligations, dict):
        obligations = {}
    path = root / relative
    if not path.is_file():
        return [{"code": "output_missing", "unit_id": unit.get("unit_id", ""), "detail": relative}]
    source = path.read_text(encoding="utf-8")
    errors: list[dict[str, str]] = []
    unit_id = str(unit.get("unit_id", ""))

    ids = [str(row.get("value")) for row in obligations.get("accessibility_identifiers", []) if row.get("value")]
    ids.extend(str(value) for value in obligations.get("primary_action_ids", []) if value)
    runner_ids = obligations.get("runner_action_ids", [])
    if not isinstance(runner_ids, list) or any(not isinstance(value, str) or not value for value in runner_ids):
        errors.append({"code": "runner_action_ids_invalid", "unit_id": unit_id,
                       "detail": "runner_action_ids must list stable target control IDs"})
        runner_ids = []
    if ids or runner_ids:
        clean = _mask_arkts_trivia(source, keep_literals=True)
        code = _mask_arkts_trivia(source, keep_literals=False)
        scopes = _action_render_scopes(clean, code, output)
        for values, prefix, runner in ((ids, "action_id", False), (runner_ids, "runner_action_id", True)):
            legacy = not output.get("symbol")
            for value in dict.fromkeys(values):
                if any(_has_id(body, masked, value, runner=runner, legacy=legacy, bindings=bindings)
                       for body, masked, bindings in scopes):
                    continue
                reason = "unreachable" if _has_id(clean, code, value, runner=runner, legacy=legacy) else "missing"
                errors.append({"code": f"{prefix}_{reason}", "unit_id": unit_id, "detail": value})

    if obligations.get("fixed_bottom_action_required"):
        ranges = _scroll_body_ranges(source)
        for value in obligations.get("primary_action_ids", []):
            match = re.search(
                rf"(?:\.id\(\s*['\"]{re.escape(str(value))}['\"]|actionID\s*:\s*['\"]{re.escape(str(value))}['\"])",
                source,
            )
            if match and _inside_ranges(match.start(), ranges):
                errors.append({"code": "fixed_action_inside_scroll", "unit_id": unit_id, "detail": str(value)})
        if not re.search(r"\b(?:PrimaryButton|Button)\s*\(", source):
            errors.append({"code": "fixed_action_control_missing", "unit_id": unit_id, "detail": relative})

    if obligations.get("compact_picker_rows_required"):
        labels = [
            str(label)
            for row in obligations.get("form_picker_labels", [])
            if (label := _row_value(row, "label"))
        ]
        clean = _mask_arkts_trivia(source, keep_literals=True)
        code = _mask_arkts_trivia(source, keep_literals=False)
        picker_count = sum(name == "Select"
                           for body, masked, _ in _action_render_scopes(clean, code, output)
                           for name, _, _, _ in _picker_calls(body, masked))
        required = set(labels)
        menu_fields = Counter()
        if picker_count < len(labels):
            for rendered in _native_picker_labels(root, path, clean, output, {}):
                if len(covered := rendered & required) == 1:
                    menu_fields.update(covered)
        native_fields = {label for label, count in menu_fields.items() if count == 1}
        if picker_count + len(native_fields) < len(labels):
            errors.append({"code": "compact_picker_missing", "unit_id": unit_id,
                           "detail": f"expected {len(labels)} reachable Select or labeled native menu controls"})
        for label in labels:
            if label not in clean and label not in native_fields:
                errors.append({"code": "picker_label_missing", "unit_id": unit_id, "detail": label})
        if labels and "TagPill" in source:
            errors.append({"code": "picker_chip_substitution", "unit_id": unit_id, "detail": relative})

    if obligations.get("searchable") and obligations.get("searchable_placement") == "toolbar":
        if re.search(r"\bTextInput\s*\(", source):
            errors.append({"code": "toolbar_search_inline_input", "unit_id": unit_id, "detail": relative})
        # ArkUI Search is still an inline control unless the generated page
        # gives it an explicit toolbar host or an expansion/focus state.  A
        # prompt-only rule previously let a permanent Search() push the first
        # screen down even though the iOS searchable modifier was toolbar
        # collapsed on initial render.
        if re.search(r"\bSearch\s*\(", source) and not re.search(
            r"\b(?:Toolbar|toolbar)\b|\b(?:searchExpanded|showSearch|searchVisible|isSearchExpanded)\b",
            source,
        ):
            errors.append({"code": "toolbar_search_inline_input", "unit_id": unit_id, "detail": relative})
        if not re.search(r"search|Search|toolbar|Toolbar", source):
            errors.append({"code": "toolbar_search_missing", "unit_id": unit_id, "detail": relative})

    chart = obligations.get("chart")
    if isinstance(chart, dict) and chart:
        has_line = re.search(r"\b(?:Line|line|drawLine)\b", source)
        has_point = re.search(r"\b(?:Point|point|drawCircle)\b", source)
        if not (has_line and has_point):
            errors.append({"code": "chart_line_points_missing", "unit_id": unit_id, "detail": relative})
        if chart.get("height") is not None and not _contains_numeric_literal(source, chart["height"]):
            errors.append({"code": "chart_height_missing", "unit_id": unit_id, "detail": str(chart["height"])})
    errors.extend(_check_presentation_fidelity(source, unit, relative, generated_sources))
    errors.extend(_check_presentation_lifecycle(source, unit, relative, generated_sources))
    errors.extend(_check_foreground_safearea(source, unit, relative))
    errors.extend(_check_symbol_fidelity(source, unit, relative))
    errors.extend(_check_mapped_symbols(source, obligations, unit_id, generated_sources or [source]))
    errors.extend(check_label_symbols(source, unit))
    errors.extend(check_asset_icons(root, source, unit))
    errors.extend(check_date_formats(source, unit))
    errors.extend(check_share_links(source, unit))
    return errors


def _configured_sdk_catalog(root: Path) -> Path | None:
    try:
        config = _read(root / ".migbot/config.json")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    hdc = config.get("hdc") if isinstance(config, dict) else None
    if not isinstance(hdc, str) or not Path(hdc).is_absolute():
        return None
    catalog = Path(hdc).resolve().with_name("id_defined.json")
    return catalog if catalog.is_file() else None


def _check_sdk_symbols(sources: list[str], catalog: Path | None) -> dict[str, Any]:
    if catalog is None:
        return {"status": "NOT_CHECKED", "unresolved": []}
    rows = _read(catalog).get("record", [])
    symbols = {row.get("name") for row in rows if isinstance(row, dict) and row.get("type") == "symbol"}
    if not symbols:
        raise ValueError(f"no SDK symbols in {catalog}")
    required = set()
    pattern = re.compile(r"\s*(['\"])sys\.symbol\.([\w]+)\1\s*\)")
    for source in sources:
        if "sys.symbol." not in source:
            continue
        code = _mask_arkts_trivia(source, keep_literals=False)
        for call in re.finditer(r"\$r\s*\(", code):
            match = pattern.match(source, call.end())
            if match:
                required.add(match[2])
    missing = sorted(required - symbols)
    return {"status": "FAIL" if missing else "PASS", "catalog": str(catalog), "unresolved": missing}


def _check_drawing_bindings(root: Path, units: list[dict], bindings: Any,
                            source_root: str | Path | None) -> list[dict[str, str]]:
    """Verify approved, explicitly mapped drawing components from each page build path."""
    errors = []
    if not isinstance(bindings, list):
        return [{"code": "drawing_binding_invalid", "unit_id": "",
                 "detail": "drawing_component_bindings must be an array"}]
    seen = set()
    for binding in bindings:
        try:
            definition = binding["definition"]
            key = drawing_definition_key(definition)
            output = binding["output"]
            target = _project_file(root, output["file"])
            symbol = output["symbol"]
            if (key is None or key in seen or target.suffix != ".ets"
                    or not re.fullmatch(r"[A-Za-z_$][\w$]*", symbol)):
                raise ValueError("expected one target ArkUI symbol and file per source definition")
            verify_drawing_definition_digest(definition, source_root)
            seen.add(key)
        except (KeyError, TypeError, ValueError) as exc:
            errors.append({"code": "drawing_binding_invalid", "unit_id": "", "detail": str(exc)})
            continue
        consumers = []
        for unit in units:
            obligations = unit.get("source_obligations")
            if not unit.get("required", True) or not isinstance(obligations, dict):
                continue
            if any(isinstance(row, dict) and drawing_definition_key(row.get("definition")) == key
                   for row in obligations.get("drawing_component_calls") or []):
                consumers.append(unit)
        if not consumers:
            errors.append({"code": "drawing_binding_unused", "unit_id": "", "detail": f"{key[0]}:{key[1]}"})
            continue
        try:
            target_text = _code(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            target_text = ""
        target_body = _component_bodies(target_text).get(symbol, "")
        if not re.search(rf"\bexport\s+struct\s+{re.escape(symbol)}\b", target_text) or not _renders(target_body, "build"):
            errors.append({"code": "drawing_implementation_missing", "unit_id": "",
                           "detail": f"{output['file']} must export a rendering {symbol}"})
            continue
        for unit in consumers:
            try:
                host = _project_file(root, unit["output"]["file"])
                source = host.read_text(encoding="utf-8")
                names = {symbol} if host == target else _imports(root, source, host, target, symbol)
                body = _component_bodies(_code(source)).get(unit["output"]["symbol"], "")
                methods = _reachable(body, unit["output"].get("builder", "build"))
                if any(re.search(rf"(?<![\w.$]){re.escape(name)}\s*\(", method)
                       for name in names for method in methods.values()):
                    continue
            except (KeyError, OSError, TypeError, ValueError):
                pass
            errors.append({"code": "shared_drawing_not_rendered", "unit_id": unit.get("unit_id", ""),
                           "detail": f"{key[0]}:{key[1]} requires a reachable call to {output['file']}:{symbol}"})
    return errors


def evaluate(
    root: Path | str, inventory: Path | str, *, sdk_symbol_catalog: Path | None = None,
    runtime_api_version: int | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    inventory_path = Path(inventory)
    if not inventory_path.is_absolute():
        inventory_path = root / inventory_path
    return _evaluate(root, inventory_path, _read(inventory_path),
                     sdk_symbol_catalog=sdk_symbol_catalog, runtime_api_version=runtime_api_version)


def _evaluate(
    root: Path, inventory_path: Path, data: dict, *, sdk_symbol_catalog: Path | None,
    runtime_api_version: int | None,
) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    units = [unit for unit in data.get("units", []) if isinstance(unit, dict)]
    source_files: dict[Path, str] = {}
    for unit in units:
        relative = (unit.get("output") or {}).get("file")
        if isinstance(relative, str):
            path = root / relative
            if path.is_file():
                source_files[path] = path.read_text(encoding="utf-8")
    # The delivery inventory normally lists page outputs, while modal
    # ownership may live in an unlisted entry/root host.  Include generated
    # ArkTS files under the app source tree so centralized bindings are still
    # verified without requiring an inventory rewrite.
    for path in sorted((root / "entry/src/main/ets").rglob("*.ets")):
        if path in source_files:
            continue
        try:
            source_files[path] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    generated_sources = list(source_files.values())
    for unit in units:
        if isinstance(unit, dict):
            errors.extend(_check_unit(root, unit, generated_sources))
    errors.extend(foreground_findings(root, units, source_files))
    errors.extend(_check_drawing_bindings(root, units, data.get("drawing_component_bindings", []),
                                          data.get("source_project_root")))
    errors.extend(_check_sheet_close_actions(root, units, source_files))
    runtime = check_bar_floating_runtime(root, source_files, runtime_api_version=runtime_api_version)
    errors.extend(_check_style_fidelity(root, units, source_files, runtime))
    database_sources = dict(source_files)
    for path in source_input_files(root):
        if path not in database_sources and path.suffix in {".ets", ".ts"}:
            try:
                database_sources[path] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
    errors.extend(_check_state_and_persistence_contract(
        root, source_files, database_sources=database_sources, clean_install=clean_install_tables(data)))
    database_status = database_evidence(root, data)
    errors.extend(navigation_findings(root, units, source_files, legacy=data.get("schema_version") != 2))
    errors.extend(_check_editor_mutation(generated_sources))
    errors.extend(_check_packaged_image_input(generated_sources))
    errors.extend(_check_source_rawfiles(root, source_files))
    errors.extend(runtime.pop("errors"))
    sdk_symbols = _check_sdk_symbols(generated_sources, sdk_symbol_catalog or _configured_sdk_catalog(root))
    if sdk_symbols["status"] == "FAIL":
        errors.append({
            "code": "sdk_symbols_unresolved", "unit_id": "runtime.symbols",
            "detail": "symbols absent from the target SDK catalog: " + ", ".join(sdk_symbols["unresolved"]),
        })
    return {
        "schema_version": 1,
        "gate": "i2h-execute.ui-obligations",
        "status": "PASS" if not errors else "FAIL",
        "inventory": str(inventory_path),
        "checked_units": len(data.get("units", [])),
        "sdk_symbols": sdk_symbols,
        "runtime_compatibility": runtime,
        **({"database_evidence": database_status} if database_status is not None else {}),
        "symbol_review_required": [
            {"unit_id": unit.get("unit_id"), "line": row["line"],
             "label": row["label"], "source_symbol": row["source_symbol"]}
            for unit in units
            for row in _symbol_rows(unit.get("source_obligations"))
            if row["role"] in {"primary_button", "label"} and not row.get("target_symbol")
        ],
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--inventory", help="explicit approved inventory, overriding the active index")
    parser.add_argument("--output-json")
    parser.add_argument("--sdk-symbol-catalog", type=Path)
    parser.add_argument("--runtime-api-version", type=int, help="API level observed on the selected device or image")
    args = parser.parse_args(argv)
    if args.runtime_api_version is not None and args.runtime_api_version <= 0:
        parser.error("--runtime-api-version must be greater than zero")
    from lib.ios_stage1_scope import load_inventory_bytes

    root = Path(args.project_root).expanduser().resolve()
    try:
        path, data, raw = load_inventory_bytes(root, args.inventory)
        result = _evaluate(root, path, data, sdk_symbol_catalog=args.sdk_symbol_catalog,
                           runtime_api_version=args.runtime_api_version)
        current, _, current_raw = load_inventory_bytes(root, args.inventory)
        if current != path or current_raw != raw:
            raise ValueError("approved inventory changed during UI obligation validation")
        result["inventory_sha256"] = hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError) as exc:
        result = {"schema_version": 1, "gate": "i2h-execute.ui-obligations", "status": "BLOCKED",
                  "errors": [{"code": "inventory_authority_invalid", "detail": str(exc)}]}
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output_json:
        Path(args.output_json).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
