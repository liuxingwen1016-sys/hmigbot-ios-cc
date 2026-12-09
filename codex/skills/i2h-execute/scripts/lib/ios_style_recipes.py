"""Route source-backed iOS style candidates to the packaged implementation recipes."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path


SKILLS_ROOT = Path(__file__).resolve().parents[3]
STYLE_SKILLS = {
    'tab_view': 'arkts-floating-tabbar',
    'toolbar': 'ios-ui-glass-toolbar',
    'glass_button': 'ios-ui-glass-button',
    'detent_sheet': 'ios-ui-detent-sheet',
    'anchored_popover': 'ios-ui-anchored-popover',
    'context_menu': 'ios-ui-context-menu',
    'search_presentation': 'ios-ui-search-presentation',
    'scroll_edge': 'ios-ui-scroll-edge',
    'background_extension': 'ios-ui-background-extension',
    'glass_morph': 'ios-ui-glass-morph',
    'large_title': 'ios-ui-large-title',
    'segmented_control': 'ios-ui-segmented-control',
    'slider': 'ios-ui-glass-slider',
    'toggle': 'ios-ui-glass-switch',
    'custom_shape_geometry': 'arkts-ui-alignment',
    'inline_title': 'arkts-ui-alignment',
    'lazy_grid': 'arkts-ui-alignment',
    'paged_tab_view': 'arkts-ui-alignment',
    'native_form': 'ios-ui-native-form',
    'native_form_geometry': 'ios-ui-native-form-geometry',
    'native_list': 'ios-ui-native-controls',
    'native_scroll': 'ios-ui-native-controls',
    'native_split_navigation': 'ios-ui-native-split-navigation',
    'uikit_split_navigation': 'ios-ui-native-split-navigation',
    'uikit_page_control': 'ios-ui-native-page-control',
    'native_navigation': 'ios-ui-native-controls',
    'native_text_entry': 'ios-ui-native-controls',
    'native_date_picker': 'ios-ui-native-controls',
    'native_menu': 'ios-ui-native-controls',
    'native_alert': 'ios-ui-native-controls',
    'native_progress': 'ios-ui-native-controls',
    'native_group_box': 'ios-ui-native-grouped-controls',
    'native_disclosure': 'ios-ui-native-grouped-controls',
    'native_outline': 'ios-ui-native-grouped-controls',
    'native_stepper': 'ios-ui-native-grouped-controls',
    'uikit_stepper': 'ios-ui-native-grouped-controls',
    'native_gauge': 'ios-ui-native-value-controls',
    'native_color_picker': 'ios-ui-native-value-controls',
    'uikit_color_well': 'ios-ui-native-value-controls',
    'uikit_color_picker': 'ios-ui-native-value-controls',
    'uikit_multiline_edit_menu': 'ios-ui-native-text-selection-menu',
    'uikit_edit_menu': 'ios-ui-native-menus',
    'native_command_menu': 'ios-ui-native-menus',
    'native_choice_menu': 'ios-ui-native-menus',
    'uikit_choice_menu': 'ios-ui-native-menus',
    'uikit_command_menu': 'ios-ui-native-menus',
    'uikit_activity_view': 'ios-ui-native-sharing',
    'native_activity_rings': 'ios-ui-native-activity-rings',
    'native_display_p3_picker': 'ios-ui-native-wide-gamut',
}

DEDICATED_MENUS = {'native_command_menu', 'uikit_choice_menu', 'uikit_command_menu'}


def bind_recipes(obligations, *, page_contract=None):
    """Seal the guidance and optional samples for only the styles evidenced by a unit."""
    if not isinstance(obligations, dict):
        return []
    triggers = {row['trigger_id'] for row in obligations.get('style_candidates', ())}
    if any('displayP3' in item.get('source_color_spaces', ()) for row in obligations.get('style_candidates', ())
           for item in row.get('color_picker_inputs', ())):
        triggers.add('native_display_p3_picker')
    if page_contract and any(state.get('layout_links') for state in page_contract.get('form_layout_states', {}).values()):
        triggers.add('native_form_geometry')
    if triggers & DEDICATED_MENUS:
        triggers.discard('native_menu')
    if any(row.get('basis') in {'explicit_button_style', 'native_toolbar_context'}
           for row in obligations.get('button_surface_fidelity', ())):
        triggers.add('glass_button')
    grouped = defaultdict(list)
    for trigger in sorted(triggers):
        if skill := STYLE_SKILLS.get(trigger):
            grouped[skill].append(trigger)
    bindings = []
    for skill, names in sorted(grouped.items()):
        directory = SKILLS_ROOT / skill
        entry = directory / 'SKILL.md'
        files = [entry, *sorted((directory / 'references').glob('*.md')),
                 *sorted(path for path in (directory / 'assets').glob('*') if path.is_file())]
        bindings.append({
            'skill': skill, 'trigger_ids': names,
            'files': [{'path': file.relative_to(SKILLS_ROOT).as_posix(), 'sha256': sha256(file.read_bytes()).hexdigest()}
                      for file in files],
        })
    return bindings


def checked_recipes(unit):
    """Validate new plan bindings while leaving archived inventories on their original contract."""
    if 'native_style_recipes' not in unit and not any(
            state.get('layout_links') for state in unit.get('page_ui_contract', {}).get('form_layout_states', {}).values()):
        return []
    actual = unit.get('native_style_recipes')
    if actual != bind_recipes(unit.get('source_obligations', {}), page_contract=unit.get('page_ui_contract')):
        raise ValueError('native style recipes differ from the packaged recipes or this unit’s source triggers')
    return actual
