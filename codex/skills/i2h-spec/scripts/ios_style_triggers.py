#!/usr/bin/env python3
"""Discover iOS style candidates in the existing Swift declaration scope."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

try:
    from ios_objc_ui import input_paths as objc_input_paths, scan as scan_objc_ui
    from ios_declaration_scope import SwiftSource, view_kind
except ImportError:  # pragma: no cover - package loading
    from .ios_objc_ui import input_paths as objc_input_paths, scan as scan_objc_ui
    from .ios_declaration_scope import SwiftSource, view_kind

SCHEMA = "i2h-ios-style-triggers/2"
NATIVE_LOOKALIKE = re.compile(
    r"\b(?:struct|class|enum|typealias|func|let|var)\s+"
    r"(Form|Section|GroupBox|DisclosureGroup|OutlineGroup|Stepper|UIStepper|Gauge|ColorPicker|"
    r"UIColorWell|UIColorPickerViewController|UIEditMenuInteraction|UIActivityViewController|"
    r"HKActivityRingView|Menu|Picker|UIButton|UISplitViewController|NavigationSplitView|UIPageControl|UITextView)\b"
)
FORM_CALL = re.compile(r"(?<![\w.])(?:(SwiftUI)\.)?Form\s*(?=[({])")
FORM_NODE = re.compile(r"(?<![\w.])(?:(SwiftUI)\.)?(Section|Picker|Toggle|DatePicker|TextField|SecureField|TextEditor|Stepper|Slider|Button)\s*(?=[({])")
FORM_MODIFIER = re.compile(r"\.(?:formStyle|listStyle|listRowInsets|listRowSeparator|listSectionSpacing|defaultMinListRowHeight|defaultMinListHeaderHeight|contentMargins|scrollContentBackground|background|clipShape|cornerRadius|padding)\b")
FORM_BRANCH = re.compile(r"\b(?:if|else|switch)\b[^{}\n]*\{")

# Each rule records the observed syntax independently of the suggested target.
RULES = {
    "custom_shape_geometry": (
        r"\b(?:struct|enum|class)\s+\w+\s*:\s*(?:InsettableShape|Shape)\b|\b(?:Path|Canvas)\s*[(\{]|\.path\s*\(",
        ["Path", "Canvas", "Shape"], "custom_shape_path_with_source_geometry",
    ),
    "tab_view": (r"\bTabView\s*[(\{]|\bUITabBar\s*\(|\bUITabBarController\s*(?=\(|\{)", ["Tabs"], "custom_tab_bar_with_explicit_selection_state"),
    "toolbar": (r"\bToolbar(?:Item(?:Group)?|Spacer)\s*[(\{]|\.toolbar\s*[(\{]|\bUIBarButtonItem\s*\(",
                ["Navigation.toolbar"], "custom_toolbar_background_and_button_group"),
    "search_presentation": (r"\.(?:searchable|searchToolbarBehavior)\s*\(|\bUISearchController\s*\(",
                            ["Search"], "toolbar_search_with_explicit_focus_and_cancel_state"),
    "sheet_presentation": (r"\.(?:sheet|fullScreenCover)\s*\(", ["bindSheet", "bindContentCover"],
                           "root_host_overlay_with_explicit_close_and_scrim"),
    "detent_sheet": (r"\.presentationDetents\s*\(|\.detents\s*=\s*\[", ["bindSheet"], "approved_detent_and_close_behavior"),
    "slider": (r"\b(?:Slider|UISlider)\s*\(", ["Slider"], "native_slider_with_source_value_and_enabled_state"),
    "lazy_grid": (r"\bLazy[HV]Grid\s*\(", ["Grid", "GridItem"], "native_grid_with_source_columns_spacing_and_adaptive_minimum"),
    "toggle": (r"\b(?:Toggle|UISwitch)\s*\(", ["Toggle"], "native_switch_with_source_state_and_enabled_state"),
    "large_title": (r"\.(?:navigationBarTitleDisplayMode|toolbarTitleDisplayMode)\s*\(\s*\.large\b"
                    r"|\.prefersLargeTitles\s*=\s*true\b|\.largeTitleDisplayMode\s*=\s*\.always\b",
                    ["Navigation.titleMode"], "explicit_title_mode_and_scroll_state"),
    "inline_title": (r"\.(?:navigationBarTitleDisplayMode|toolbarTitleDisplayMode)\s*\(\s*\.inline\b",
                     ["Navigation.titleMode"], "fixed_title_in_existing_navigation_host"),
    "anchored_popover": (r"\.popover\s*\(|\bmodalPresentationStyle\s*=\s*\.popover\b",
                         ["bindPopup"], "anchored_custom_overlay_with_dismiss_region"),
    "context_menu": (r"\.contextMenu\s*\(|\bUIContextMenuInteraction\s*\(",
                     ["bindContextMenu"], "long_press_menu_with_preview_state"),
    "segmented_control": (r"\.pickerStyle\s*\(\s*\.segmented\b|\bUISegmentedControl\s*\(",
                          ["CapsuleSegmentButtonV2"], "custom_single_selection_segment_row"),
    "background_extension": (r"\.backgroundExtensionEffect\s*\(", [], "mirrored_background_asset_with_blur_and_clip"),
    "scroll_edge": (r"\.scrollEdgeEffectStyle\s*\(", ["Navigation.scrollEffectOptions"],
                    "non_interactive_edge_readability_overlay"),
    "glass_morph": (r"\bGlassEffectContainer\b|\bglassEffect(?:ID|Union)\b", ["geometryTransition"],
                    "explicit_transition_without_material_equivalence_claim"),
    "native_list": (r"\b(?:List|UITableView|UICollectionView)\s*[(\{]", ["List", "Grid"],
                    "preserve_order_selection_and_scroll_tail"),
    "native_scroll": (r"\b(?:ScrollView|UIScrollView)\s*[(\{]", ["Scroll", "List"],
                      "preserve_axis_regions_and_scroll_restore"),
    "native_navigation": (r"\b(?:NavigationStack|NavigationSplitView|UINavigationController)\s*[(\{]",
                          ["Navigation", "NavPathStack", "NavDestination"], "preserve_host_and_navigation_state"),
    "native_text_entry": (r"\b(?:TextField|SecureField|TextEditor|UITextField|UITextView)\s*[(\{]",
                          ["TextInput", "TextArea"], "preserve_input_role_placeholder_focus_and_submission"),
    "native_date_picker": (r"\b(?:DatePicker|UIDatePicker)\s*[(\{]", ["DatePicker", "TimePicker"],
                           "preserve_calendar_range_initial_value_and_commit"),
    "native_menu": (r"\b(?:Menu|UIMenu)\s*[(\{]", ["bindMenu"],
                     "preserve_anchor_order_enabled_state_and_dismissal"),
    "native_alert": (r"\.(?:alert|confirmationDialog)\s*[(\{]|\bUIAlertController\s*\(",
                     ["AlertDialog", "bindPopup"], "preserve_roles_cancel_and_return_state"),
    "native_progress": (r"\b(?:ProgressView|UIProgressView|UIActivityIndicatorView)\s*[(\{]",
                        ["Progress", "LoadingProgress"], "preserve_indeterminate_or_real_progress_and_completion"),
}

QUALIFIED_COMPONENTS = {
    "native_group_box": ("SwiftUI", "GroupBox", ["Column"], "preserve_label_content_and_surface_provenance"),
    "native_disclosure": ("SwiftUI", "DisclosureGroup", ["Button", "Column"],
                          "preserve_expansion_state_and_accessible_trigger"),
    "native_outline": ("SwiftUI", "OutlineGroup", ["List", "Column"],
                       "preserve_stable_hierarchy_branch_state_and_nested_actions"),
    "native_stepper": ("SwiftUI", "Stepper", ["Counter", "Button"],
                       "preserve_direction_range_enablement_and_edit_callbacks"),
    "uikit_stepper": ("UIKit", "UIStepper", ["Counter", "Button"],
                      "preserve_step_wrapping_continuous_changes_and_autorepeat"),
}

VALUE_AND_MENU_COMPONENTS = {
    "native_split_navigation": ("SwiftUI", "NavigationSplitView", ["Navigation", "NavDestination"],
                                "retain_sidebar_roles_compact_stack_and_selection"),
    "uikit_split_navigation": ("UIKit", "UISplitViewController", ["Navigation", "NavDestination"],
                               "retain_sidebar_columns_collapse_expand_and_selection"),
    "uikit_page_control": ("UIKit", "UIPageControl", ["Swiper", "Button"],
                           "retain_page_count_selection_interactive_tracking_and_accessibility"),
    "native_gauge": ("SwiftUI", "Gauge", ["Gauge", "Progress"],
                     "preserve_value_range_labels_axis_and_source_style"),
    "native_color_picker": ("SwiftUI", "ColorPicker", ["Slider", "bindSheet"],
                            "preserve_color_space_alpha_and_binding_delivery"),
    "uikit_color_well": ("UIKit", "UIColorWell", ["Slider", "bindSheet"],
                         "preserve_color_space_alpha_and_color_change_events"),
    "uikit_color_picker": ("UIKit", "UIColorPickerViewController", ["Slider", "bindSheet"],
                           "preserve_color_space_alpha_and_delegate_finish"),
    "uikit_edit_menu": ("UIKit", "UIEditMenuInteraction", ["editMenuOptions"],
                        "preserve_system_edit_actions_selection_range_and_custom_handlers"),
    "native_command_menu": ("SwiftUI", "Menu", ["bindMenu", "MenuItem"],
                            "preserve_action_roles_submenus_enablement_and_anchor"),
    "uikit_activity_view": ("UIKit", "UIActivityViewController", ["systemShare.ShareController"],
                            "preserve_item_types_presenter_dismissal_and_receiver_evidence"),
    "native_activity_rings": ("HealthKitUI", "HKActivityRingView", ["Progress", "healthService.workout"],
                              "preserve_authorized_axis_units_goals_and_missing_data"),
}

CHOICE_AND_ACTION_MENU = {
    "native_choice_menu": (["Select", "MenuItem"], "preserve_single_bound_selection_and_cancel"),
    "uikit_choice_menu": (["Select", "MenuItem"], "preserve_single_bound_selection_and_cancel"),
    "uikit_command_menu": (["bindMenu", "MenuItem"], "preserve_action_roles_submenus_enablement_and_anchor"),
}


def _framework_pattern(module, name, imports, shadowed):
    qualified = rf'(?:{module}\.)'
    return qualified + '?' if module in imports and name not in shadowed else qualified


def _menu_evidence(code, pairs, imports, shadowed):
    evidence = {identifier: [] for identifier in CHOICE_AND_ACTION_MENU}

    def add(identifier, match):
        evidence[identifier].append((code.count('\n', 0, match.start()) + 1, match[0].strip()))

    picker = _framework_pattern('SwiftUI', 'Picker', imports, shadowed)
    for match in re.finditer(rf'(?<![\w.]){picker}Picker\s*\(', code):
        opening = match.end() - 1
        if opening not in pairs or not re.search(r'\bselection\s*:', code[opening:pairs[opening]]):
            continue
        end = pairs[opening] + 1
        while (closure := re.match(r'\s*(?:\w+\s*:\s*)?\{', code[end:])):
            body = end + closure.end() - 1
            if body not in pairs:
                break
            end = pairs[body] + 1
        while (modifier := re.match(r'\s*\.(\w+)\s*\(', code[end:])):
            arguments = end + modifier.end() - 1
            if arguments not in pairs:
                break
            end = pairs[arguments] + 1
            if modifier[1] == 'pickerStyle':
                if code[arguments + 1:end - 1].strip() in {'.menu', 'MenuPickerStyle()', 'SwiftUI.MenuPickerStyle()'}:
                    add('native_choice_menu', match)
                break

    button = _framework_pattern('UIKit', 'UIButton', imports, shadowed)
    typed_button = re.compile(rf'\s*(?::\s*{button}UIButton\b|=\s*{button}UIButton\s*\()')
    bindings = [(match[1], match.start(), typed_button.match(code, match.end()) is not None)
                for match in re.finditer(r'\b(?:let|var)\s+(\w+)\s*(?=[:=])', code)]
    if not any(typed for _, _, typed in bindings):
        return evidence
    blocks = [(opening, closing) for opening, closing in pairs.items()
              if opening < closing and code[opening:opening + 1] == '{']

    def block_at(offset):
        return max(((start, end) for start, end in blocks if start < offset < end), default=(-1, len(code)))

    bindings = [(name, offset, block_at(offset), typed) for name, offset, typed in bindings]
    settings = re.compile(r'(?<![.\w])(?:self\.)?(\w+)\.(menu|showsMenuAsPrimaryAction|'
                          r'changesSelectionAsPrimaryAction)\s*=(?!=)[ \t]*([^;\n}]*)')
    groups = {}
    for match in settings.finditer(code):
        receiver, key, value = match.groups()
        offset = match.start()
        candidates = [(block, bind_at, typed) for name, bind_at, block, typed in bindings
                      if name == receiver and block[0] < offset < block[1] and bind_at < offset]
        if candidates and max(candidates)[2]:
            groups.setdefault((block_at(offset), receiver), {}).setdefault(key, []).append((match, value.strip()))
    for row in groups.values():
        if len(row.get('menu', [])) != 1 or [v for _, v in row.get('showsMenuAsPrimaryAction', [])] != ['true']:
            continue
        menu, expression = row['menu'][0]
        if not expression or expression == 'nil':
            continue
        selection = [v for _, v in row.get('changesSelectionAsPrimaryAction', [])]
        if selection == ['true']:
            add('uikit_choice_menu', menu)
        elif selection in ([], ['false']):
            add('uikit_command_menu', menu)
    return evidence


def _multiline_edit_menu_evidence(code, imports, shadowed):
    view = _framework_pattern("UIKit", "UITextView", imports, shadowed)
    callback = re.compile(rf"\bfunc\s+textView\s*\(\s*(?:_\s+)?\w+\s*:\s*{view}UITextView"
                          r"\s*,\s*(editMenuForTextIn(?:Ranges)?)\b[^)]*\bsuggestedActions\s*:")
    return [(code.count("\n", 0, item.start()) + 1, item[1]) for item in callback.finditer(code)]


def _color_picker_spaces(code, pairs, matches):
    """Only use explicit Color initializers of the actual selection binding as space evidence."""
    observations = []
    for match in matches:
        start = match.end() - 1
        arguments = code[start:pairs[start]] if start in pairs and code[start] == '(' else ''
        bound = re.search(r'\bselection\s*:\s*\$(?:self\.)?(\w+)\s*(?=,|$)', arguments)
        basis = 'unresolved'
        spaces = set()
        if bound:
            name = re.escape(bound[1])
            spaces = set(re.findall(rf'\bvar\s+{name}\b[^=\n]*=\s*(?:SwiftUI\.)?Color\s*\(\s*\.(\w+)', code))
            if spaces & {'displayP3', 'sRGBLinear'}:
                basis = 'specialized'
            elif spaces == {'sRGB'}:
                basis = 'explicit_srgb_initializer'
        observations.append({'line': code.count('\n', 0, match.start()) + 1,
                             'selection': bound[1] if bound else None, 'space_evidence': basis,
                             **({'source_color_spaces': sorted(spaces)} if spaces else {})})
    return observations


def _split_columns(identifier, code, pairs, matches):
    """Read explicit constructor choices. A type annotation or legacy init leaves columns unknown."""
    facts = []
    for match in matches:
        after_name = match.end() if identifier == 'uikit_split_navigation' else match.end() - 1
        opening = after_name + len(code[after_name:]) - len(code[after_name:].lstrip())
        end = pairs.get(opening)
        columns = None
        if identifier == 'uikit_split_navigation' and end is not None and code[opening] == '(':
            if style := re.fullmatch(r'\s*style\s*:\s*\.(doubleColumn|tripleColumn)\s*',
                                     code[opening + 1:end]):
                columns = 2 if style[1] == 'doubleColumn' else 3
        elif identifier == 'native_split_navigation' and end is not None:
            if code[opening] == '(':
                opening = end + 1
                opening += len(code[opening:]) - len(code[opening:].lstrip())
                end = pairs.get(opening)
            if end is not None and code[opening] == '{':
                if re.match(r'\s*content\s*:\s*\{', code[end + 1:]):
                    columns = 3
                elif re.match(r'\s*detail\s*:\s*\{', code[end + 1:]):
                    columns = 2
        facts.append({'line': code.count('\n', 0, match.start()) + 1, 'columns': columns,
                      'basis': 'explicit_constructor' if columns else 'unresolved'})
    return facts


def _form_facts(source, code, shadowed):
    def line(offset):
        return code.count("\n", 0, offset) + 1

    branches = [(match.end()-1, end, line(match.start()))
                for match in FORM_BRANCH.finditer(code) if (end := source.lex.pairs.get(match.end()-1)) is not None]
    forms = []
    for match in FORM_CALL.finditer(code):
        if "Form" in shadowed and not match[1]:
            continue
        start = match.end()
        if code[start] == "(" and start in source.lex.pairs:
            start = source.lex.pairs[start] + 1
            while start < len(code) and code[start].isspace():
                start += 1
        if code[start:start+1] != "{" or start not in source.lex.pairs:
            continue
        end = source.lex.pairs[start]
        rows = [{"role": node[2], "line": line(node.start()),
                 "condition_lines": [anchor for opening, closing, anchor in branches
                                     if opening < node.start() < closing]}
                for node in FORM_NODE.finditer(code, start+1, end)
                if node[2] != "Section" or "Section" not in shadowed or node[1]]
        suffix_end = end + 1
        style = None
        while modifier := re.match(r"\s*\.(\w+)\s*\(", code[suffix_end:]):
            opening = suffix_end + modifier.end() - 1
            end_modifier = source.lex.pairs.get(opening)
            if end_modifier is None:
                break
            if modifier[1] in {"formStyle", "listStyle"}:
                style = code[opening + 1:end_modifier].strip()
            suffix_end = end_modifier + 1
        modifiers = [{"modifier": row[0][1:], "line": line(row.start())}
                     for row in FORM_MODIFIER.finditer(code, start+1, suffix_end)]
        forms.append({"lines": [line(match.start()), line(end)], "rows": rows,
                      "style": "system_or_inherited" if style is None else
                      "explicit_grouped" if style in {".grouped", "GroupedFormStyle()"} else "explicit_custom",
                      "style_expression": style, "explicit_modifiers": modifiers})
    return forms


def _declaration_triggers(raw, source, relative: Path, shadowed) -> list[dict[str, Any]]:
    digest = hashlib.sha256(raw).hexdigest()
    imports = set(re.findall(r'^\s*import\s+(UIKit|SwiftUI|HealthKitUI)\b', source.lex.code, re.MULTILINE))
    triggers = []
    for owner in source.declarations:
        if owner["kind"] not in {"struct", "class", "enum"} or owner["end_offset"] is None:
            continue
        bases = source.bases_for(owner)
        is_view = view_kind(bases)
        is_shape = any(base.rsplit(".", 1)[-1] in {"Shape", "InsettableShape"} for base in bases)
        if not (is_view or is_shape):
            continue
        code = source.owned_text(owner, code=True)
        if is_view == "SwiftUI View" and (forms := _form_facts(source, code, shadowed)):
            triggers.append({
                "trigger_id": "native_form", "reference": "ios-native-form",
                "owner": {"symbol": owner["qualified_name"], "declaration_line": owner["line"]},
                "source_anchor": {"path": relative.as_posix(), "sha256": digest,
                                  "lines": [(item["lines"][0], "Form") for item in forms]},
                "forms": forms, "native_api_candidates": ["List", "Scroll", "TextInput", "Toggle", "DatePicker"],
                "fallback": "shared mounted form surface with measured groups and native row actions",
                "compatibility": {"mode": "probe_current_sdk_before_native_use", "native_api_is_optional": True},
                "conditional_compilation_unresolved": any(
                    item["code"] == "conditional-compilation-unresolved" for item in source.diagnostics),
            })
        callbacks = _multiline_edit_menu_evidence(code, imports, shadowed) if is_view else []
        if callbacks:
            triggers.append({
                "trigger_id": "uikit_multiline_edit_menu", "reference": "ios-uikit-multiline-edit-menu",
                "owner": {"symbol": owner["qualified_name"], "declaration_line": owner["line"]},
                "source_anchor": {"path": relative.as_posix(), "sha256": digest, "lines": callbacks},
                "selection_contract": [{"line": line, "source_range": "multiple" if name.endswith("Ranges") else "single"}
                                       for line, name in callbacks],
                "native_api_candidates": ["TextArea.editMenuOptions", "RichEditor.editMenuOptions"],
                "fallback": "keep_system_actions_and_bind_source_range_to_the_mounted_editor",
                "compatibility": {"mode": "probe_current_sdk_before_native_use", "native_api_is_optional": True},
                "conditional_compilation_unresolved": any(
                    item["code"] == "conditional-compilation-unresolved" for item in source.diagnostics),
            })
        rules = dict(RULES)
        for identifier, (module, name, native, fallback) in QUALIFIED_COMPONENTS.items():
            qualified = rf'(?:{module}\.)'
            prefix = qualified if name in shadowed else qualified + '?'
            rules[identifier] = (r'(?<![\w.])' + prefix + name + r'\s*[(\{]', native, fallback)
        for identifier, (module, name, native, fallback) in VALUE_AND_MENU_COMPONENTS.items():
            prefix = _framework_pattern(module, name, imports, shadowed)
            ending = (r'(?=\s*(?:[({:,]|$))' if identifier in {'uikit_split_navigation', 'uikit_page_control'}
                      else r'\s*[(\{]')
            rules[identifier] = (rf'(?<![\w.]){prefix}{name}\b{ending}', native, fallback)
        menus = _menu_evidence(code, source.lex.pairs, imports, shadowed) if is_view else {}
        for identifier, (native, fallback) in CHOICE_AND_ACTION_MENU.items():
            rules[identifier] = (None, native, fallback)
        for identifier, (pattern, native, fallback) in rules.items():
            if not is_view and identifier != "custom_shape_geometry":
                continue
            # Page-style tabs represent a pager, even with a selection binding.
            if (identifier == "tab_view" and len(re.findall(pattern, code)) == 1
                    and re.search(r"\.tabViewStyle\s*\(\s*(?:\.page\b|PageTabViewStyle\b)", code)):
                identifier, native, fallback = "paged_tab_view", ["Swiper"], "keep_paged_selection_and_indicator"
            # Separate matches on one line are distinct source signals.
            found = list(re.finditer(pattern, code)) if pattern else []
            matches = ([(code.count("\n", 0, match.start()) + 1, match[0].strip()) for match in found]
                       if pattern else menus.get(identifier, []))
            if matches:
                style_facts = {}
                if identifier in {'native_split_navigation', 'uikit_split_navigation'}:
                    style_facts['column_evidence'] = _split_columns(identifier, code, source.lex.pairs, found)
                elif identifier == 'native_color_picker':
                    style_facts['color_picker_inputs'] = _color_picker_spaces(code, source.lex.pairs, found)
                elif identifier in {'uikit_color_well', 'uikit_color_picker'}:
                    style_facts['color_picker_inputs'] = [{'line': line, 'selection': None, 'space_evidence': 'unresolved'}
                                                          for line, _ in matches]
                triggers.append({
                    "trigger_id": identifier, "reference": "ios-" + identifier.replace("_", "-"),
                    "owner": {"symbol": owner["qualified_name"], "declaration_line": owner["line"]},
                    "source_anchor": {"path": relative.as_posix(), "sha256": digest, "lines": matches},
                    "native_api_candidates": native, "fallback": fallback,
                    "compatibility": {"mode": "probe_current_sdk_before_native_use", "native_api_is_optional": True},
                    "conditional_compilation_unresolved": any(
                        item["code"] == "conditional-compilation-unresolved" for item in source.diagnostics),
                    **style_facts,
                })
    return triggers


def detect(root: str | Path, *, swift_files: list[str] | None = None, objc_views: list[dict] | None = None,
           swift_sources: dict[str, str] | None = None) -> dict[str, Any]:
    source = Path(root).expanduser().resolve()
    if not source.is_dir():
        raise FileNotFoundError(source)
    triggers, parsed, shadowed = [], [], set()
    files = source.rglob("*.swift") if swift_files is None else (source / name for name in swift_files)
    for path in sorted(set(files)):
        relative = path.resolve().relative_to(source)
        if any(part in {".git", "build", "DerivedData", "Test"} or part.endswith(("Tests", "Tests.swift"))
               for part in relative.parts):
            continue
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="replace") if swift_sources is None else swift_sources[relative.as_posix()]
        syntax = SwiftSource(text)
        shadowed.update(NATIVE_LOOKALIKE.findall(syntax.lex.code))
        parsed.append((raw, syntax, relative))
    for raw, syntax, relative in parsed:
        triggers.extend(_declaration_triggers(raw, syntax, relative, shadowed))
    if objc_views is None:
        _, objc_views = scan_objc_ui(source, objc_input_paths(source))
    triggers.extend(trigger for view in objc_views for trigger in view["ui_obligations"]["style_candidates"])
    return {
        "schema_version": SCHEMA, "source_root": str(source),
        "source_sha256": hashlib.sha256("".join(item["source_anchor"]["sha256"] for item in triggers).encode()).hexdigest(),
        "triggers": triggers, "trigger_count": len(triggers),
        "untriggered_styles": sorted((set(RULES) | set(QUALIFIED_COMPONENTS) | set(VALUE_AND_MENU_COMPONENTS)
                                      | set(CHOICE_AND_ACTION_MENU) | {"native_form", "uikit_multiline_edit_menu"})
                                     - {item["trigger_id"] for item in triggers}),
        "policy": "candidates_only; approved style obligations determine target requirements",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        value = detect(args.source_root)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 2
    print(json.dumps({"output": str(args.output), "trigger_count": value["trigger_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
