"""Compare semantics and geometry in XCUITest and HarmonyOS UI test dumps."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from itertools import combinations
import json
import math
from pathlib import Path
import re
import struct
import sys
import unicodedata

from .ios_ui_delivery_gate import _project_file, _read_object
from .ios_ui_dispatch import atomic_write, checked_artifact, json_bytes, sha256
from .ios_rendered_text import CONTRACT as RENDERED_TEXT_CONTRACT, checked_image, corresponding_boxes
from .ios_spacing_observations import CONTRACT as GAP_MEASUREMENT_CONTRACT, FLOW_AND_INK_V1, SpacingObservations
from .ios_visible_row_gap import (
    CONTRACT as LEGACY_ROW_GAP, NAVIGATION_ACTION_GAP, SINGLE_IDEOGRAPH_CONTRACT, apply as apply_alignment,
)
from .stage1_visual_acceptance import _frame


SHORT_IDEOGRAPH_INK_CONTRACT = 'single-line-ink-cjk-v2'
PREFIX_ICON_INK_CONTRACT = 'single-line-ink-prefix-icon-v3'


XCUI_NODE = re.compile(
    r"^(?P<indent>\s*)(?P<role>[\w ]+?(?: \(Main\))?), 0x[0-9a-fA-F]+, "
    r"\{\{([^,]+), ([^}]+)\}, \{([^,]+), ([^}]+)\}\}(?P<rest>.*)$"
)
XCUI_LABEL = re.compile(r"(?:^|, )label: '((?:\\.|[^'\\])*)'")
XCUI_IDENTIFIER = re.compile(r"(?:^|, )identifier: '((?:\\.|[^'\\])*)'")
XCUI_SWITCH_VALUE = re.compile(r'(?:^|, )value: ([01])(?:,|$)')
HDC_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
ROLE = {
    'StaticText': 'text', 'Text': 'text', 'TextClock': 'text', 'text': 'text',
    'Button': 'button', 'button': 'button', 'Link': 'button', 'MenuItem': 'button',
    'Switch': 'toggle', 'Toggle': 'toggle', 'CheckBox': 'toggle',
    'Slider': 'slider', 'TextField': 'input', 'SecureTextField': 'input',
    'TextInput': 'input', 'TextArea': 'input', 'TextView': 'input',
    'SearchField': 'input', 'Search': 'input', 'Image': 'image',
    'ScrollView': 'scroll', 'Scroll': 'scroll', 'List': 'list', 'CollectionView': 'list',
    'Cell': 'row', 'ListItem': 'row', 'NavigationBar': 'navigation',
    'TabBar': 'tabs', 'Tab': 'button', 'Menu': 'menu', 'Alert': 'dialog',
}
ANCHORS = {'text', 'button', 'toggle', 'slider', 'input', 'image'}
CONTROLS = {'button', 'toggle', 'slider', 'input'}
SYSTEM = {'StatusBar', 'Keyboard', 'WindowScene'}
NATIVE_PRESENTATIONS = {'SheetPage', 'ModalPage'}
GEOMETRY_TOLERANCE = 4.0
CONTROL_CLIPPING_TOLERANCE = 1.0
RELATIONSHIP_SCHEMA = 2
LEGACY_TOGGLE_ROW_LABEL_CONTRACT = 'same-row-text-v1'
TOGGLE_ROW_LABEL_CONTRACT = 'same-row-text-v2'
TAB_GAP_COVERAGE_CONTRACT = 'visible-intermediate-tab-v1'
TAB_CONTEXT_CONTRACT = 'approved-tab-container-v1'
NATIVE_SYMBOL_CONTRACT = 'approved-native-symbol-v1'
PICKER_CHILD_LABEL_CONTRACT = 'native-picker-row-text-v1'


@dataclass(frozen=True)
class Node:
    role: str
    label: str
    box: tuple[float, float, float, float]
    context: tuple[tuple[str, str], ...]
    presentation: tuple[int, ...] = ()
    original_box: tuple[float, float, float, float] | None = None
    tree_path: tuple[int, ...] = ()
    shares_source_cell_frame: bool = False
    composed_parts: tuple[str, ...] = ()
    drawing_identifier: str = ''
    label_from_row: bool = False

    @property
    def key(self):
        return self.role, normalize(self.label)


def normalize(text):
    return ''.join(unicodedata.normalize('NFKC', text).casefold().split()) if isinstance(text, str) else ''


def rect(frame):
    if not frame or not all(math.isfinite(value) for value in frame):
        return None
    x, y, width, height = frame
    return (x, y, x + width, y + height) if width > 0 and height > 0 else None


def hdc_rect(value):
    match = HDC_BOUNDS.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    left, top, right, bottom = map(int, match.groups())
    return rect((left, top, right - left, bottom - top))


def center(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def semantic_context(ancestors):
    return tuple((role, normalize(label)) for role, label in ancestors if role)


def _ios_navigation_records(description):
    stack, matches, ends, main_windows = [], [], {}, []
    lines = description.splitlines()
    active = False
    end = len(lines)
    for index, line in enumerate(lines):
        if line.strip() == 'Element subtree:':
            active = True
        if line.strip() in {'Path to element:', 'Query chain:'} and active:
            end = index
            break
        node = XCUI_NODE.match(line) if active else None
        if node is None:
            continue
        depth = len(node['indent'])
        while stack and stack[-1][0] >= depth:
            _, start, _ = stack.pop()
            ends[start] = index
        if node['role'] == 'Window (Main)':
            main_windows.append(index)
        if node['role'] == 'NavigationBar' and stack:
            named = XCUI_IDENTIFIER.search(node['rest'])
            window = next((item for item in reversed(stack) if item[2] in {'Window', 'Window (Main)'}), None)
            matches.append((named[1] if named else None, stack[-1][1], window[1] if window else None))
        stack.append((depth, index, node['role']))
    return lines, matches, ends, main_windows, end


def ios_navigation_subtree(description, identifier):
    """Find the named XCUI navigation container in the captured main window."""
    lines, records, ends, main_windows, end = _ios_navigation_records(description)
    matches = [(start, window) for name, start, window in records if name == identifier]
    if len(matches) != 1:
        raise ValueError('expected one iOS navigation bar with the requested identifier')
    start, window = matches[0]
    if main_windows != [window]:
        raise ValueError('requested navigation bar is not in the unique captured iOS main window')
    if XCUI_NODE.match(lines[start])['role'].startswith('Window'):
        raise ValueError('iOS navigation bar is not inside a dedicated container')
    return range(start, ends.get(start, end))


def _shared_navigation_controls(lines, window, selected, state, observed):
    """Bind source scope to stable, approved identifiers on both native trees."""
    native_window = XCUI_NODE.match(lines[window.start])
    source_viewport = rect(tuple(float(native_window[k]) for k in range(3, 7)))
    target = {}
    for selector, attrs in zip(state['present'], observed['matched']):
        name = selector.get('id')
        if not name:
            continue
        role = ROLE.get(attrs.get('type'))
        if role not in ANCHORS or attrs.get('id') != name:
            continue
        if name in target and target[name] != attrs:
            raise ValueError('approved target control identifier is ambiguous')
        target[name] = attrs

    source = defaultdict(list)
    for index in window:
        node = XCUI_NODE.match(lines[index])
        match = XCUI_IDENTIFIER.search(node['rest']) if node is not None else None
        if match and match[1] in target:
            source[match[1]].append((index, node))

    controls = []
    for name, matches in source.items():
        if len(matches) != 1 or matches[0][0] not in selected:
            raise ValueError('shared control identifier must resolve once in the last iOS navigation branch')
        index, node = matches[0]
        attrs = target[name]
        role = ROLE.get(attrs['type'])
        source_box = rect(tuple(float(node[k]) for k in range(3, 7)))
        if (ROLE.get(node['role']) != role or not source_viewport or not source_box
                or not contains_box(source_viewport, source_box) or not hdc_rect(attrs.get('bounds'))):
            raise ValueError('shared control identifier does not have a matching visible role')
        controls.append({'identifier': name, 'role': role, 'source_line': index,
                         'target_attributes_sha256': sha256(json_bytes(attrs))})
    return sorted(controls, key=lambda control: control['identifier'])


def _approved_source_navigation(source, target, state, *, allow_observed_modal_title=False):
    description = source.get('debug_description')
    if state is None or not isinstance(description, str):
        raise ValueError('source navigation binding requires an approved target predicate and XCUI source')
    observation = _window_contract().observe_state(target, state, include_active_layer=True)
    layer = observation['active_layer']
    if not layer or not any(layer.get(key) for key in ('id', 'key', 'accessibilityId')):
        raise ValueError('source navigation binding requires an identifiable active target modal')
    lines, records, ends, windows, end = _ios_navigation_records(description)
    navigation = [(name, start) for name, start, window in records if windows == [window]]
    if len(navigation) < 2:
        raise ValueError('source navigation binding requires independent earlier and later main-window navigation')
    prior, current = navigation[-2:]
    identifier, start = current
    labels = {selector.get('text') for selector in state['present']}
    if not identifier or ends.get(prior[1], end) > start:
        raise ValueError('later independent iOS navigation does not match an approved active target title')
    selected = ios_navigation_subtree(description, identifier)
    binding = {'contract': 'approved-ios-navigation-v1', 'identifier': identifier,
               'source_node_range': [selected.start, selected.stop], 'target_active_layer': layer,
               'target_predicate_sha256': observation['predicate_sha256']}
    if identifier not in labels:
        if allow_observed_modal_title:
            active = _window_contract().active_layout_attributes(target, state['bundle'])
            title = [attrs for attrs in active if attrs.get('type') == 'Text' and attrs.get('text') == identifier]
            if len(title) == 1 and (box := hdc_rect(title[0].get('bounds'))) and box == hdc_rect(title[0].get('origBounds')):
                return {**binding, 'contract': 'approved-ios-navigation-observed-title-v1',
                        'target_title_sha256': sha256(json_bytes(title[0]))}
        main_window, = windows
        controls = _shared_navigation_controls(lines, range(main_window, ends.get(main_window, end)),
                                               selected, state, observation)
        if not controls:
            raise ValueError('independent iOS navigation needs an approved active target title or a shared control identifier')
        binding.update(contract='approved-ios-navigation-control-v1', shared_controls=controls)
    return binding


def _ios_confirmation_layers(description):
    lines, _, ends, windows, end = _ios_navigation_records(description)
    if len(windows) != 1:
        return None
    window = windows[0]
    layers = [(index, match) for index in range(window + 1, ends.get(window, end))
              if (match := XCUI_NODE.match(lines[index])) and match['role'] in {'Popover', 'Sheet', 'Alert', 'Dialog'}]
    if len(layers) != 2 or [match['role'] for _, match in layers] != ['Popover', 'Sheet']:
        return None
    (popover, popover_node), (sheet, sheet_node) = layers
    stop = ends.get(sheet, end)
    if stop > ends.get(popover, end):
        return None
    title = XCUI_LABEL.search(sheet_node['rest'])
    if not title:
        return None
    return lines, (window, popover, sheet, stop), popover_node, title[1]


def _native_confirmation_scope(description, nodes, target, predicate):
    """Resolve an XCUI confirmation in the same foreground scope as an approved ArkUI Popup."""
    if not predicate or not isinstance(description, str):
        return None
    layers = _ios_confirmation_layers(description)
    if layers is None:
        return None
    _, (_, popover, sheet, stop), _, title = layers
    scoped = [node for node in nodes if node.tree_path and sheet < node.tree_path[0] < stop]
    if sum(node.role == 'text' and node.label == title for node in scoped) != 1:
        return None
    actions = Counter(node.label for node in scoped if node.role == 'button')
    if not actions:
        return None
    observed = _window_contract().observe_state(target, predicate, include_active_layer=True)
    layer = observed['active_layer']
    if not layer or layer['type'] != 'Popup':
        return None
    approved_action = next((attrs for attrs in observed['matched'] if attrs.get('type') == 'Button'
                            and actions[attrs.get('text')] == 1
                            and str(attrs.get('enabled')).lower() == 'true'
                            and str(attrs.get('clickable')).lower() == 'true'), None)
    if approved_action is None:
        return None
    return scoped, {
        'contract': 'native-confirmation-active-layer-v1', 'ios_popover_line': popover,
        'ios_sheet_range': [sheet, stop], 'ios_sheet_title': title,
        'approved_action': approved_action['text'],
        'target_active_layer': layer, 'target_predicate_sha256': observed['predicate_sha256'],
        'backdrop_anchors_outside_relationship_scope': len(nodes) - len(scoped),
    }


def confirmation_background_rows(root, pair):
    """Derive numeric fixture rows visible behind an approved full-screen comparison."""
    if (pair.get('arrival_mode') != 'formal' or not pair.get('target_observation')
            or not any(frame.get('ios_region_px') is None for frame in pair['comparisons'])):
        return {}
    baseline = pair.get('baseline', {})
    if baseline.get('evidence_kind') != 'ios-accessibility-json':
        return {}
    raw = checked_artifact(_project_file(root, baseline['ui_json_path']), baseline['ui_json_sha256'])
    data = json.loads(raw)
    description = data.get('debug_description')
    layers = _ios_confirmation_layers(description) if isinstance(description, str) else None
    if layers is None:
        return {}
    lines, (window, popover, sheet, stop), popup, _ = layers
    view, nodes = collect_ios(data)
    actions = {node.label for node in nodes if node.role == 'button' and node.tree_path
               and sheet < node.tree_path[0] < stop}
    if not any(selector.get('text') in actions for selector in pair['target_observation']['present']):
        return {}
    panel = rect(tuple(float(popup[key]) for key in range(3, 7)))
    text = {node.tree_path[0]: node for node in nodes if node.role == 'text' and node.tree_path
            and window < node.tree_path[0] < popover and contains_box(view, node.box)
            and not (overlap(panel, node.box, 0) > 0 and overlap(panel, node.box, 1) > 0)}
    labels = Counter(node.label for node in text.values())
    parents = []
    rows = {}
    for index in range(window + 1, popover):
        entry = XCUI_NODE.match(lines[index])
        if entry is None:
            continue
        depth = len(entry['indent'])
        while parents and parents[-1][0] >= depth:
            parents.pop()
        if parents and any(role == 'Cell' for _, role in parents):
            children = list(_xcui_direct_children(lines, index))
            if len(children) == 2 and all(child in text for child, _ in children):
                label, value = (text[child] for child, _ in children)
                if (labels[label.label] == 1 and any(char.isalpha() for char in label.label)
                        and re.fullmatch(r'[0-9]{1,9}', value.label) and label.box[2] <= value.box[0]
                        and overlap(label.box, value.box, 1) > GEOMETRY_TOLERANCE):
                    rows[label.label] = value.label
        parents.append((depth, entry['role']))
    return rows


def collect_ios(data, *, navigation_identifier=None, native_tab_buttons=None):
    description = data.get('debug_description')
    selected = None
    if navigation_identifier is not None:
        if not isinstance(description, str):
            raise ValueError('iOS navigation scoping requires an XCUI debug description')
        selected = ios_navigation_subtree(description, navigation_identifier)
    if isinstance(description, str):
        viewport, nodes, ancestors = None, [], []
        main_window_line = None
        in_subtree = False
        for index, line in enumerate(description.splitlines()):
            if line.strip() == 'Element subtree:':
                in_subtree = True
            if in_subtree and line.strip() in {'Path to element:', 'Query chain:'}:
                break
            match = XCUI_NODE.match(line) if in_subtree else None
            if match is None:
                continue
            raw_role = match['role']
            indent = len(match['indent'])
            while ancestors and ancestors[-1][0] >= indent:
                ancestors.pop()
            if raw_role == 'Window (Main)' and viewport is None:
                viewport = rect(tuple(float(match[index]) for index in range(3, 7)))
                if viewport is not None:
                    main_window_line = index
            found = XCUI_LABEL.search(match['rest'])
            label = found[1].replace("\\'", "'") if found else ''
            role = ROLE.get(raw_role, '')
            excluded = raw_role in SYSTEM or (ancestors and ancestors[-1][3])
            if role in ANCHORS and normalize(label) and not excluded and (selected is None or index in selected):
                box = rect(tuple(float(match[index]) for index in range(3, 7)))
                if box and not any(parent_role == 'button' and normalize(parent_label) == normalize(label)
                                   for _, parent_role, parent_label, _, _, _, _ in ancestors):
                    context = semantic_context((r, text) for _, r, text, _, _, _, _ in ancestors)
                    window_line = next((line for _, _, _, _, parent, line, _ in reversed(ancestors)
                                        if parent in {'Window', 'Window (Main)'}), None)
                    tree_path = (index,) if window_line is not None and window_line == main_window_line else ()
                    row_frame = next((frame for _, _, _, _, parent, _, frame in reversed(ancestors)
                                      if parent == 'Cell'), None)
                    shares_frame = raw_role == 'StaticText' and row_frame == match.group(3, 4, 5, 6)
                    nodes.append(Node(role, label, box, context, tree_path=tree_path,
                                      shares_source_cell_frame=shares_frame))
                    if (native_tab_buttons is not None and tree_path and raw_role in {'Button', 'Tab'}
                            and viewport and contains_box(viewport, box)
                            and any(r == 'tabs' for r, _ in context)):
                        native_tab_buttons.append((index, box))
            cell_frame = match.group(3, 4, 5, 6) if raw_role == 'Cell' else None
            ancestors.append((indent, role, label, bool(excluded), raw_role, index, cell_frame))
        return viewport, nodes

    viewport = rect(_frame(data.get('viewport')))
    nodes = []

    def visit(item, context=()):
        role = ROLE.get(item.get('role', item.get('type')), '')
        label = item.get('label') or ''
        box = rect(_frame(item.get('frame')))
        if role in ANCHORS and normalize(label) and box:
            nodes.append(Node(role, label, box, context))
        next_context = (*context, (role, normalize(label))) if role else context
        for child in item.get('children', []):
            visit(child, next_context)

    for item in data.get('nodes', []):
        visit(item)
    return viewport, nodes


def _xcui_direct_children(lines, index):
    parent_depth = len(XCUI_NODE.match(lines[index])['indent'])
    child_depth = None
    for position in range(index + 1, len(lines)):
        node = XCUI_NODE.match(lines[position])
        if node is None or len(node['indent']) <= parent_depth:
            break
        if child_depth is None:
            child_depth = len(node['indent'])
        if len(node['indent']) == child_depth:
            yield position, node


def _source_toggle_frames(data, viewport, nodes):
    """Pair a labeled XCUI row with the original frame of its unique inner switch."""
    description = data.get('debug_description')
    if not isinstance(description, str):
        return nodes, {}, set()
    lines = description.splitlines()
    updated, evidence, unresolved = [], {}, set()
    for node in nodes:
        updated.append(node)
        if node.role != 'toggle' or not node.tree_path:
            continue
        index, = node.tree_path
        parent = XCUI_NODE.match(lines[index])
        if parent['role'] != 'Switch':
            continue
        children = list(_xcui_direct_children(lines, index))
        switches = [(line, item) for line, item in children if item['role'] == 'Switch']
        labels = [item for _, item in children if item['role'] == 'StaticText']
        if not switches and not labels:
            continue
        unresolved.add(node.tree_path)
        if (len(switches) != 1 or len(labels) != 1
                or any(item['role'] not in {'StaticText', 'Switch', 'Image'} for _, item in children)):
            continue
        switch_line, switch = switches[0]
        label, = labels
        name = XCUI_LABEL.search(label['rest'])
        own_name = XCUI_LABEL.search(switch['rest'])
        row_value = XCUI_SWITCH_VALUE.search(parent['rest'])
        switch_value = XCUI_SWITCH_VALUE.search(switch['rest'])
        if (not name or normalize(name[1].replace("\\'", "'")) != node.key[1]
                or (own_name and normalize(own_name[1]))
                or not row_value or not switch_value or row_value[1] != switch_value[1]):
            continue
        switch_box, label_box = (rect(tuple(float(part) for part in item.group(3, 4, 5, 6)))
                                 for item in (switch, label))
        if (not viewport or not switch_box or not label_box or not contains_box(viewport, node.box)
                or not contains_box(node.box, switch_box) or not contains_box(node.box, label_box)
                or (switch_box[0], switch_box[2]) == (node.box[0], node.box[2])
                or overlap(switch_box, label_box, 0) > 0 or overlap(switch_box, label_box, 1) <= 0):
            continue
        updated[-1] = replace(node, box=switch_box)
        evidence[index] = {'label': node.label, 'source_row_line': index, 'source_switch_line': switch_line,
                           'source_row_bounds': node.box, 'source_switch_bounds': switch_box}
        unresolved.remove(node.tree_path)
    return updated, evidence, unresolved


TAB_OCCLUSION_CONTRACT = 'source-native-capsule-v2'


def _source_tab_capsule(data, viewport, buttons):
    """Find a unique native capsule wrapper around the captured main-window tabs."""
    if viewport is None or len(buttons) < 2:
        return None
    description = data.get('debug_description')
    if not isinstance(description, str):
        return None
    lines = description.splitlines()
    button_indices = {index for index, _ in buttons}

    def frame(node):
        return rect(tuple(float(node[index]) for index in range(3, 7)))

    capsules = []
    for index, line in enumerate(lines):
        parent = XCUI_NODE.match(line)
        if parent is None or parent['role'] != 'TabBar':
            continue
        tab_bar = frame(parent)
        if not tab_bar or not contains_box(viewport, tab_bar):
            continue
        for outer_index, outer in _xcui_direct_children(lines, index):
            box = frame(outer)
            if (outer['role'] != 'Other' or not box or not contains_box(tab_bar, box)
                    or not tab_bar[0] < box[0] < box[2] < tab_bar[2]
                    or not all(contains_box(box, button) and box != button for _, button in buttons)):
                continue
            for inner_index, inner in _xcui_direct_children(lines, outer_index):
                if inner['role'] != 'Other' or frame(inner) != box:
                    continue
                children = {position for position, row in _xcui_direct_children(lines, inner_index)
                            if row['role'] in {'Button', 'Tab'}}
                if children == button_indices:
                    capsules.append((index, box))
    return capsules[0] if len(capsules) == 1 else None


def _search_field_hint(search, search_box):
    """Read the placeholder of the one visible, empty editor in a native Search."""
    field = None
    pending = list(search.get('children', []))
    while pending:
        child = pending.pop()
        attrs = child.get('attributes', {})
        raw_role = attrs.get('type')
        if (attrs.get('visible') in ('false', False)
                or raw_role == 'Search' or raw_role in SYSTEM or raw_role in NATIVE_PRESENTATIONS):
            continue
        if raw_role != 'SearchField':
            pending.extend(child.get('children', []))
            continue
        if field is not None:
            return ''
        field = attrs
    if field is None or field.get('visible') not in ('true', True) or any(field.get(key) for key in (
        'text', 'originalText', 'value', 'description', 'accessibilityText', 'accessibilityDescription',
    )):
        return ''
    field_box = hdc_rect(field.get('bounds'))
    if not field_box or not contains_box(search_box, field_box):
        return ''
    field_original = field.get('origBounds')
    search_original = search['attributes'].get('origBounds')
    field_original_box = hdc_rect(field_original) if field_original else field_box
    search_original_box = hdc_rect(search_original) if search_original else search_box
    if not field_original_box or not search_original_box or not contains_box(search_original_box, field_original_box):
        return ''
    hint = field.get('hint')
    return hint if normalize(hint) else ''


@lru_cache(maxsize=1)
def _window_contract():
    path = Path(__file__).resolve().parents[3] / 'i2h-plan/scripts/native_scenario_evidence.py'
    spec = spec_from_file_location('_visual_native_scenario_evidence', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _has_window_metadata(node):
    attrs = node.get('attributes', {}) if isinstance(node, dict) else {}
    return isinstance(attrs, dict) and (
        attrs.get('type') == 'Window' or bool({'bundleName', 'pagePath'} & attrs.keys()))


def _harmony_scope(data, expected_bundle=None):
    children = data.get('children', [])
    if not isinstance(children, list):
        raise ValueError('native tree children must be an array')
    if any(map(_has_window_metadata, children)):
        window_tree = data
    elif _has_window_metadata(data):
        window_tree = {'children': [data]}
    else:
        if expected_bundle is not None:
            raise ValueError('a bound target bundle requires a native window tree')
        return data, ()
    contract = _window_contract()
    records = contract.focused_window_records(window_tree)
    if len(records) != 1:
        raise ValueError('expected the unique focused application window')
    record = records[0]
    bundle = contract.validate_bundle(record['bundle'] if expected_bundle is None else expected_bundle)
    app = contract.focused_window(window_tree, bundle)
    if app is data:
        return app, ()
    index = next(index for index, child in enumerate(children) if child is app)
    return app, (index,)


def _composed_text_node(item, label, box, context, path, presentation, descendants):
    if not 2 <= len(item.get('children', [])) == len(descendants) <= 6 or not box:
        return None
    if any(node.role != 'text' or node.tree_path != (*path, index)
           or node.original_box != node.box or not contains_box(box, node.box)
           for index, node in enumerate(descendants)):
        return None
    parts = tuple(node.label for node in descendants)
    if normalize(', '.join(parts)) != normalize(label):
        return None
    union = (*map(min, zip(*(node.box[:2] for node in descendants))),
             *map(max, zip(*(node.box[2:] for node in descendants))))
    return Node('text', label, union, context, presentation, tree_path=path, composed_parts=parts)


def _native_label(attrs):
    return (attrs.get('accessibilityText') or attrs.get('accessibilityDescription')
            or attrs.get('description') or attrs.get('text') or '')


def _toggle_label_in_row(row, children, excluded):
    """Bind a direct, unclipped field label to the sole toggle in an ordinary native row."""
    if (row.get('type') != 'Row' or row.get('visible') not in (True, 'true')
            or row.get('clickable') not in (False, 'false')):
        return None
    controls = {}
    for index, child in enumerate(children):
        attrs = child.get('attributes', {})
        if excluded(attrs) or attrs.get('visible') not in (True, 'true'):
            continue
        kind = attrs.get('type')
        if child.get('children') or kind not in {'Text', 'Toggle', 'Image', 'SymbolGlyph', 'Blank'}:
            return None
        if kind != 'Toggle' and attrs.get('clickable') not in (False, 'false'):
            return None
        if kind in {'Text', 'Toggle'}:
            if kind in controls:
                return None
            controls[kind] = index, attrs
    if controls.keys() != {'Text', 'Toggle'}:
        return None
    _, text = controls['Text']
    index, toggle = controls['Toggle']
    label = text.get('text')
    if (not normalize(label) or normalize(_native_label(toggle))
            or any(attrs.get('opacity', '1') not in ('1', '1.0', '1.000000', 1)
                   for attrs in (row, text, toggle))):
        return None
    row_box = hdc_rect(row.get('bounds'))
    left, right = (hdc_rect(attrs.get('bounds')) for attrs in (text, toggle))
    if (not row_box or not left or not right or hdc_rect(text.get('origBounds')) != left
            or hdc_rect(toggle.get('origBounds')) != right or not contains_box(row_box, left)
            or not contains_box(row_box, right) or overlap(left, right, 0) > 0
            or overlap(left, right, 1) <= 0):
        return None
    return index, label


def _picker_child_label(button, box, fields, excluded):
    """Read one approved field and its actually rendered value from the Button's only Row."""
    attrs = button['attributes']
    rows = button.get('children', [])
    if (attrs.get('visible') != 'true' or attrs.get('clickable') != 'true' or attrs.get('enabled') != 'true'
            or not box or hdc_rect(attrs.get('origBounds')) != box or len(rows) != 1):
        return ''
    row = rows[0]
    row_attrs = row.get('attributes', {})
    row_box = hdc_rect(row_attrs.get('bounds'))
    if (excluded(row_attrs) or row_attrs.get('type') != 'Row' or row_attrs.get('visible') != 'true'
            or row_attrs.get('clickable') != 'false' or not row_box or not contains_box(box, row_box)):
        return ''
    labels = []
    for child in row.get('children', []):
        child_attrs = child.get('attributes', {})
        kind = child_attrs.get('type')
        if excluded(child_attrs) or child_attrs.get('clickable') != 'false':
            return ''
        if kind == 'Text':
            child_box = hdc_rect(child_attrs.get('bounds'))
            label = child_attrs.get('text', '')
            if (child.get('children') or child_attrs.get('visible') != 'true' or not normalize(label)
                    or not child_box or hdc_rect(child_attrs.get('origBounds')) != child_box
                    or not contains_box(row_box, child_box)):
                return ''
            labels.append((label, child_box))
        elif kind == 'Column':
            if any(grandchild.get('children') or not _decorative_picker_child(grandchild.get('attributes', {}), excluded)
                   for grandchild in child.get('children', [])):
                return ''
        elif child.get('children') or not _decorative_picker_child(child_attrs, excluded):
            return ''
    if len(labels) == 2 and normalize(labels[0][0]) in fields and labels[0][1][2] <= labels[1][1][0]:
        return f'{labels[0][0]}, {labels[1][0]}'
    return ''


def _decorative_picker_child(attrs, excluded):
    return (not excluded(attrs) and attrs.get('type') in {'Blank', 'Image', 'SymbolGlyph'}
            and attrs.get('clickable') == 'false' and not normalize(_native_label(attrs)))


def collect_harmony(data, *, native_control_roles=False, surface_type=None, tab_bar_id=None,
                    custom_tab_bar_ids=(), native_search_hint=False, expected_bundle=None,
                    active_layer_only=False, native_composed_anchors=False, named_source_images=None,
                    observed_control_ids=None, native_toggle_row_labels=False, picker_fields=frozenset(),
                    mounted_tab_path=None, mounted_tab_icons=None, native_symbol_candidates=None):
    viewport = hdc_rect(data.get('attributes', {}).get('bounds'))
    scoped_tree, scoped_path = _harmony_scope(data, expected_bundle)
    tab_ids = frozenset(custom_tab_bar_ids)
    if tab_bar_id is not None:
        tab_ids |= {tab_bar_id}
    scoped_attrs = scoped_tree['attributes'] if _has_window_metadata(scoped_tree) else None
    if native_toggle_row_labels and not (native_control_roles and active_layer_only and expected_bundle and scoped_attrs):
        raise ValueError('toggle row labels require the approved focused application layer')

    def excluded(attrs):
        if attrs.get('type') in SYSTEM or attrs.get('visible') in ('false', False):
            return True
        if (surface_type is None and not active_layer_only) or scoped_attrs is None:
            return False
        bundle, host = scoped_attrs.get('bundleName'), scoped_attrs.get('hostWindowId')
        return (attrs.get('bundleName', bundle) != bundle or attrs.get('hostWindowId', host) != host
                or attrs.get('type') == 'UIExtensionComponent')

    def visit(item, context=(), path=(), presentation=(), row_label=''):
        attrs = item.get('attributes', {})
        raw_role = attrs.get('type')
        if excluded(attrs):
            return []
        if raw_role in NATIVE_PRESENTATIONS:
            presentation = path
        identifier = attrs.get('id')
        if observed_control_ids is not None and isinstance(identifier, str) and identifier in observed_control_ids:
            observed_control_ids[identifier].append((attrs, path, presentation))
        mounted_tab = mounted_tab_path is not None and path == mounted_tab_path
        role = 'tabs' if mounted_tab or (isinstance(identifier, str) and identifier in tab_ids) else ROLE.get(raw_role, '')
        clickable = attrs.get('clickable') == 'true'
        if clickable and (not role or (native_control_roles and role == 'text')):
            role = 'button'
        label = attrs.get('description') or attrs.get('text') or ''
        if native_control_roles:
            label = _native_label(attrs)
        if mounted_tab:
            label = 'Tab Bar'
        box = hdc_rect(attrs.get('bounds'))
        visible_surface = attrs.get('visible') in ('true', True) and attrs.get('clickable') in ('false', False)
        tab_symbol = (mounted_tab_icons or {}).get(identifier or '') if isinstance(identifier, str) else None
        tab_symbol = bool(tab_symbol and not label and raw_role in {'Image', 'SymbolGlyph'} and visible_surface
                          and ('tabs', 'tabbar') in context and context[-1] == ('button', tab_symbol[0])
                          and not item.get('children') and box and hdc_rect(attrs.get('origBounds')) == box)
        if tab_symbol:
            role, label = 'image', mounted_tab_icons[identifier][1]
        elif (native_symbol_candidates is not None and raw_role == 'SymbolGlyph' and visible_surface
              and isinstance(identifier, str) and identifier and not item.get('children')
              and not any(role == 'tabs' for role, _ in context)
              and box and hdc_rect(attrs.get('origBounds')) == box):
            native_symbol_candidates.append(Node('image', attrs.get('description') or '', box, context, presentation, box, path,
                                                 drawing_identifier=identifier))
        drawing = native_composed_anchors and raw_role == 'Canvas' and visible_surface and not item.get('children') and (
            isinstance(identifier, str) and bool(identifier.strip())
            and box is not None and hdc_rect(attrs.get('origBounds')) == box)
        if drawing:
            role = 'image'
            label = label or (named_source_images or {}).get(identifier, '')
        next_context = (*context, (role, normalize(label))) if role else context
        children = item.get('children', [])
        label_binding = _toggle_label_in_row(attrs, children, excluded) if native_toggle_row_labels else None
        descendants = [node for index, child in enumerate(children)
                       for node in visit(child, next_context, (*path, index), presentation,
                                         label_binding[1] if label_binding and index == label_binding[0] else '')]
        if native_composed_anchors and not role and visible_surface and raw_role in {'Column', 'Row'}:
            group = _composed_text_node(item, label, box, context, path, presentation, descendants)
            if group is not None:
                return [group, *descendants]
        if (native_search_hint and raw_role == 'Search' and role == 'input' and not label
                and not attrs.get('value') and not attrs.get('originalText')
                and attrs.get('visible') in ('true', True) and box):
            label = _search_field_hint(item, box)
        if role in {'button', 'toggle'} and not normalize(label):
            if picker_fields and raw_role == 'Button':
                label = _picker_child_label(item, box, picker_fields, excluded)
            if not label:
                labels = {node.key[1]: node.label for node in descendants if node.role == 'text'}
                if len(labels) == 1:
                    label = next(iter(labels.values()))
        inherited = bool(row_label and not normalize(label))
        if inherited:
            label = row_label
        if role in ANCHORS and normalize(label) and box:
            if role in {'button', 'toggle', 'input'}:
                descendants = [node for node in descendants if node.role != 'text' or node.key[1] != normalize(label)]
            original = hdc_rect(attrs.get('origBounds'))
            return [Node(role, label, box, context, presentation, original, path,
                         drawing_identifier=identifier if drawing or tab_symbol else '', label_from_row=inherited),
                    *descendants]
        return descendants

    if surface_type is None and not active_layer_only:
        return viewport, visit(scoped_tree, path=scoped_path)

    active_surface = None
    if scoped_attrs is not None:
        contract = _window_contract()
        if active_layer_only or surface_type in contract.MODAL_TYPES:
            records = contract._visible_window_records(scoped_tree, scoped_attrs['bundleName'],
                                                        scoped_attrs.get('hostWindowId'))
            active = contract._active_modal_index(records)
            if active is not None:
                active_surface = records[active]['attributes']
            if surface_type is not None and (active_surface is None or active_surface.get('type') != surface_type):
                raise ValueError('requested HarmonyOS surface is not the active native modal')

    if active_layer_only and active_surface is None:
        return viewport, visit(scoped_tree, path=scoped_path)

    def surfaces(item, path):
        attrs = item.get('attributes', {})
        if excluded(attrs):
            return
        matches = attrs is active_surface if active_surface is not None else attrs.get('type') == surface_type
        if matches and (active_layer_only or hdc_rect(attrs.get('bounds')) is not None):
            yield item, path
        for index, child in enumerate(item.get('children', [])):
            yield from surfaces(child, (*path, index))

    selected = list(surfaces(scoped_tree, scoped_path))
    if len(selected) != 1:
        raise ValueError('expected one visible HarmonyOS surface of the requested type')
    selected_tree, selected_path = selected[0]
    return viewport, visit(selected_tree, path=selected_path)


def project_box(box, viewport, width, height):
    left, top, right, bottom = viewport
    return tuple(
        (value - origin) * scale
        for value, origin, scale in zip(box, (left, top, left, top),
                                       (width / (right-left), height / (bottom-top)) * 2)
    )


def project_nodes(nodes, viewport, width, height):
    return [
        replace(node, box=project_box(node.box, viewport, width, height),
                original_box=project_box(node.original_box, viewport, width, height) if node.original_box else None)
        for node in nodes
    ]


def in_region(node, region):
    x, y = center(node.box)
    return region[0] <= x < region[2] and region[1] <= y < region[3]


def contained(node, region):
    left, top, right, bottom = node.box
    return region[0] <= left < right <= region[2] and region[1] <= top < bottom <= region[3]


def viewport_findings(source, target, region, tab_bars=(), *, audit_control_clipping=False,
                      tab_overlap_heights=None, record_required=None, record_clear=None):
    """Identify source anchors that are fully visible and unique in the selected region."""
    source_by_key, target_by_key = defaultdict(list), defaultdict(list)
    for node in source:
        if contained(node, region):
            source_by_key[node.key].append(node)
    for node in target:
        target_by_key[node.key].append(node)
    findings = []

    def required(finding, source_anchor, target_anchor):
        findings.append(finding)
        if record_required is not None:
            record_required(finding, source_anchor, target_anchor)

    for key, nodes in source_by_key.items():
        if len(nodes) != 1:
            continue
        candidates = target_by_key[key]
        label = nodes[0].label
        if not candidates:
            findings.append({'code': 'source_anchor_absent', 'role': key[0], 'label': label})
        elif len(candidates) == 1 and not contained(candidates[0], region):
            findings.append({'code': 'source_anchor_outside_target_viewport',
                             'role': key[0], 'label': label, 'target_box': candidates[0].box})
        elif len(candidates) == 1 and key[0] == 'text':
            source_height = nodes[0].box[3] - nodes[0].box[1]
            target_height = candidates[0].box[3] - candidates[0].box[1]
            if target_height < source_height / 2:
                findings.append({'code': 'target_text_frame_less_than_half_source_height',
                                 'role': key[0], 'label': label,
                                 'source_height': round(source_height, 3),
                                 'target_height': round(target_height, 3)})
        if len(candidates) == 1:
            candidate = candidates[0]
            if not any(role == 'tabs' for role, _ in candidate.context):
                original = candidate.original_box
                if (audit_control_clipping and candidate.role in CONTROLS and original
                        and contains_box(original, candidate.box)
                        and any(abs(actual - full) > CONTROL_CLIPPING_TOLERANCE
                                for actual, full in zip(candidate.box, original))):
                    required({'code': 'target_control_clipped', 'role': key[0], 'label': label,
                              'target_box': candidate.box, 'target_original_box': original}, nodes[0], candidate)
                elif (record_clear is not None and audit_control_clipping and candidate.role in CONTROLS
                      and original and contained(candidate, region) and contains_box(region, original)
                      and all(abs(a - b) <= CONTROL_CLIPPING_TOLERANCE for a, b in zip(candidate.box, original))):
                    record_clear({'code': 'target_control_clipped', 'role': key[0], 'label': label,
                                  'target_box': candidate.box, 'target_original_box': original}, candidate)
                overlaps = ([overlap(candidate.box, bar, 1) for bar in tab_bars
                             if overlap(candidate.box, bar, 0) > 0]
                            if tab_overlap_heights is None else tab_overlap_heights(nodes[0], candidate))
                if overlaps and max(overlaps) > 0:
                    required({'code': 'target_anchor_overlaps_tab_bar', 'role': key[0],
                              'label': label, 'overlap_height': round(max(overlaps), 3)}, nodes[0], candidate)
    return findings


def visible_target_tab_bars(node, tab_bar_id=None):
    scoped_tree, _ = _harmony_scope(node)
    for _, box in _visible_tab_surfaces(scoped_tree, tab_bar_id):
        yield box


def _visible_tab_surfaces(node, tab_bar_id, *, respect_presentation=False):
    def visit(item, path=()):
        attrs = item.get('attributes', {})
        if attrs.get('visible') in ('false', False) or attrs.get('type') in SYSTEM:
            return
        custom = tab_bar_id is not None and attrs.get('id') == tab_bar_id
        if (custom or attrs.get('type') == 'TabBar') and attrs.get('visible') in ('true', True):
            box = hdc_rect(attrs.get('bounds'))
            if custom and box is None:
                raise ValueError('custom tab bar has invalid bounds')
            if box:
                yield custom, box, path
        children = list(enumerate(item.get('children', [])))
        for index, child in reversed(children) if respect_presentation else children:
            yield from visit(child, (*path, index))

    surfaces = _viewport_layers(node, ())[1] if respect_presentation else ()
    for declared, box, path in visit(node):
        if not any((cover := _later_native_surface(path, surface, node)) and contains_box(cover[1], box)
                   for surface in surfaces):
            yield declared, box


def contains_box(outer, inner):
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def audit_navigation_status_bar(tree, control_ids=()):
    """Diagnose top-bar geometry using the active app and its system status bar."""
    roots = tree.get('children', [])
    apps = [item for item in roots if item.get('attributes', {}).get('focused') in ('true', True)]
    if len(apps) != 1 or not apps[0].get('attributes', {}).get('pagePath'):
        return {'status': 'UNAVAILABLE', 'reason': 'focused_app_surface_missing'}

    def visible_nodes(item, in_title_bar=False):
        attrs = item.get('attributes', {})
        if attrs.get('visible') in ('false', False):
            return
        in_title_bar = in_title_bar or attrs.get('type') == 'TitleBar'
        yield attrs, in_title_bar
        for child in item.get('children', []):
            yield from visible_nodes(child, in_title_bar)

    display_id = apps[0]['attributes'].get('displayId')
    status_bars = {hdc_rect(attrs.get('bounds')) for item in roots
                   if item.get('attributes', {}).get('bundleName') == 'com.ohos.sceneboard'
                   for attrs, _ in visible_nodes(item) if attrs.get('id') == 'StatusBarBox'
                   and attrs.get('visible') in ('true', True) and attrs.get('displayId') == display_id}
    if not display_id or len(status_bars) != 1 or None in status_bars:
        return {'status': 'UNAVAILABLE', 'reason': 'status_bar_bounds_missing_or_ambiguous'}
    bar, = status_bars
    controls = []
    for attrs, in_title_bar in visible_nodes(apps[0]):
        identifier = attrs.get('id')
        role = attrs.get('type')
        selected = identifier in control_ids or (in_title_bar and role in {'BackButton', 'Button', 'Text'})
        if not selected or attrs.get('visible') not in ('true', True):
            continue
        visible = hdc_rect(attrs.get('bounds'))
        original = hdc_rect(attrs.get('origBounds'))
        overlap = (min(original[3], bar[3]) - max(original[1], bar[1])
                   if original and min(original[2], bar[2]) > max(original[0], bar[0]) else 0)
        if not original or not visible:
            status = 'UNAVAILABLE'
        elif overlap > 0 and visible[1] >= bar[3] and original[1] < visible[1]:
            status = 'CLIPPED'
        elif overlap > 0:
            status = 'INTERSECTS'
        else:
            status = 'CLEAR'
        controls.append({'id': identifier, 'type': role, 'label': attrs.get('text') or attrs.get('description'),
                         'original_px': original, 'visible_px': visible, 'status': status})
    missing = sorted(set(control_ids) - {row['id'] for row in controls})
    statuses = {row['status'] for row in controls}
    status = next((value for value in ('CLIPPED', 'INTERSECTS') if value in statuses),
                  'CLEAR' if statuses == {'CLEAR'} and not missing else 'UNAVAILABLE')
    return {'status': status, 'status_bar_px': bar, 'controls': controls, 'missing_control_ids': missing}


def _presentation_surface_box(node):
    attrs = node.get('attributes', {})
    if attrs.get('visible') not in ('true', True):
        return None
    if attrs.get('type') in NATIVE_PRESENTATIONS:
        return hdc_rect(attrs.get('bounds'))
    if attrs.get('type') != 'SheetWrapper':
        return None
    for child in node.get('children', []):
        page = child.get('attributes', {})
        if (page.get('type') == 'SheetPage' and page.get('visible') in ('true', True)
                and hdc_rect(page.get('bounds'))):
            return hdc_rect(attrs.get('bounds'))
    return None


def _presentation_surfaces(node, path=()):
    """Locate native presentation and backdrop rectangles for opacity checks."""
    attrs = node.get('attributes', {})
    if attrs.get('visible') not in ('true', True):
        return
    if box := _presentation_surface_box(node):
        yield path, box, attrs
    if attrs.get('type') == 'SheetWrapper':
        for index, child in enumerate(node.get('children', [])):
            yield from _presentation_surfaces(child, (*path, index))


def _opaque_surface_box(tree, path, raw_box, surface):
    color = surface.get('backgroundColor')
    if not isinstance(color, str) or re.fullmatch(r'#[fF]{2}[0-9a-fA-F]{6}', color) is None:
        return None
    box = raw_box
    node = tree
    for depth in range(len(path) + 1):
        attrs = node.get('attributes', {})
        # dumpLayout's document root supplies display geometry and is not rendered.
        document = (depth == 0 and not attrs.get('type') and attrs.get('visible') is None
                    and attrs.get('opacity', '') == '' and not _has_window_metadata(node))
        if not document:
            try:
                opacity = float(attrs['opacity'])
            except (KeyError, TypeError, ValueError):
                return None
            clipped = attrs.get('clip')
            visible = attrs.get('visible')
            if ((visible != 'true' and visible is not True) or isinstance(attrs['opacity'], bool)
                    or opacity != 1 or (type(clipped) is not bool and clipped not in ('true', 'false'))):
                return None
            if clipped in ('true', True):
                bound = hdc_rect(attrs.get('bounds'))
                if not bound:
                    return None
                box = (max(box[0], bound[0]), max(box[1], bound[1]),
                       min(box[2], bound[2]), min(box[3], bound[3]))
                if box[0] >= box[2] or box[1] >= box[3]:
                    return None
        if depth < len(path):
            node = node['children'][path[depth]]
    return box


def _later_native_surface(earlier_path, surface_path, tree):
    """Resolve an opaque native presentation in a later sibling branch."""
    parent = tree
    for depth, (previous_index, next_index) in enumerate(zip(earlier_path, surface_path)):
        siblings = parent.get('children', [])
        if previous_index != next_index:
            break
        parent = siblings[previous_index]
    else:
        return None
    if next_index < previous_index:
        return None
    previous, following = siblings[previous_index], siblings[next_index]
    branch = surface_path[:depth + 1]
    previous_attrs = previous.get('attributes', {})
    following_attrs = following.get('attributes', {})
    try:
        prior_z = float(previous_attrs['zIndex'])
        next_z = float(following_attrs['zIndex'])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(prior_z) and math.isfinite(next_z) and next_z >= prior_z):
        return None
    for path, box, attrs in _presentation_surfaces(following, branch):
        if path == surface_path:
            effective = _opaque_surface_box(tree, path, box, attrs)
            return (branch, effective, attrs['type']) if effective is not None else None
    return None


def _native_cover(earlier, later, tree, viewport, width, height):
    if earlier.presentation == later.presentation:
        return None
    surface = _later_native_surface(earlier.tree_path, later.presentation, tree)
    if surface is None:
        return None
    branch, box, surface_type = surface
    projected = project_box(box, viewport, width, height)
    if not (contains_box(projected, earlier.box) and contains_box(projected, later.box)):
        return None
    return {
        'reason': 'earlier_anchor_fully_covered_by_later_native_presentation',
        'covered_anchor_path': earlier.tree_path,
        'covering_branch_path': branch,
        'covering_surface_path': later.presentation,
        'covering_surface_type': surface_type,
        'covering_surface_box': projected,
    }


def _viewport_layers(tree, custom_tab_bar_ids, expected_bundle=None):
    bars, surfaces = [], []

    def visit(node, path):
        attrs = node.get('attributes', {})
        role = attrs.get('type')
        if role in SYSTEM or attrs.get('visible') in ('false', False):
            return
        if attrs.get('visible') in ('true', True) and (box := hdc_rect(attrs.get('bounds'))):
            identifier = attrs.get('id')
            if role == 'TabBar' or (isinstance(identifier, str) and identifier in custom_tab_bar_ids):
                bars.append((path, box))
            if _presentation_surface_box(node):
                surfaces.append(path)
        for index, child in enumerate(node.get('children', [])):
            visit(child, (*path, index))

    visit(*_harmony_scope(tree, expected_bundle))
    return bars, surfaces


def _uncovered_boxes(box, covers):
    remaining = [box]
    for cover in covers:
        exposed = []
        for left, top, right, bottom in remaining:
            x1, y1 = max(left, cover[0]), max(top, cover[1])
            x2, y2 = min(right, cover[2]), min(bottom, cover[3])
            if x1 >= x2 or y1 >= y2:
                exposed.append((left, top, right, bottom))
                continue
            exposed.extend(piece for piece in (
                (left, top, right, y1), (left, y2, right, bottom),
                (left, y1, x1, y2), (x2, y1, right, y2),
            ) if piece[0] < piece[2] and piece[1] < piece[3])
        remaining = exposed
    return remaining


def _covered_fraction(boxes, covers, full_box):
    def area(box):
        return (box[2] - box[0]) * (box[3] - box[1])

    covered = sum(area(box) - sum(map(area, _uncovered_boxes(box, covers))) for box in boxes)
    return covered / area(full_box)


def _comparison_region(width, height, ios_region_px, source_image):
    if ios_region_px is None:
        return (0, 0, width, height)
    png = source_image or b''
    if len(png) < 24 or png[:8] != b'\x89PNG\r\n\x1a\n' or png[12:16] != b'IHDR':
        raise ValueError('iOS source PNG does not have an IHDR viewport')
    pixel_width, pixel_height = struct.unpack('>II', png[16:24])
    x, y, region_width, region_height = ios_region_px
    if not (0 <= x < x+region_width <= pixel_width and 0 <= y < y+region_height <= pixel_height):
        raise ValueError('iOS comparison region is outside the source screenshot')
    return project_box((x, y, x+region_width, y+region_height), (0, 0, pixel_width, pixel_height), width, height)


def _focused_window_bounds(tree):
    window, path = _harmony_scope(tree)
    return hdc_rect(window.get('attributes', {}).get('bounds')) if path or _has_window_metadata(window) else None


def _node_at_path(tree, path):
    for index in path:
        tree = tree['children'][index]
    return tree


def _attributes_at_path(tree, path):
    return _node_at_path(tree, path)['attributes']


def _viewport_nodes(data, *, native_control_roles, native_search_hint, expected_bundle,
                    native_toggle_row_labels, custom_tab_bar_ids=()):
    options = dict(native_control_roles=native_control_roles, custom_tab_bar_ids=custom_tab_bar_ids,
                   native_search_hint=native_search_hint, expected_bundle=expected_bundle)
    viewport, nodes = collect_harmony(data, **options)
    if native_toggle_row_labels:
        _, active_nodes = collect_harmony(data, **options, active_layer_only=True, native_toggle_row_labels=True)
        nodes.extend(node for node in active_nodes if node.label_from_row)
    return viewport, nodes


def formal_viewport_findings(source_data, target_data, *, ios_region_px=None, source_image=None,
                             custom_tab_bar_ids=(), repair_geometry=None, native_search_hint=False,
                             expected_bundle=None, native_toggle_row_labels=False, tab_occlusion_contract=None,
                             clear_controls=None):
    """Check definite geometry defects independently of submitted report options."""
    if tab_occlusion_contract not in (None, TAB_OCCLUSION_CONTRACT):
        raise ValueError('unsupported tab occlusion contract')
    tab_ids = frozenset(custom_tab_bar_ids)
    source_tab_buttons = []
    source_view, source_nodes = collect_ios(source_data, native_tab_buttons=source_tab_buttons)
    if native_toggle_row_labels in (True, TOGGLE_ROW_LABEL_CONTRACT):
        source_nodes, _, _ = _source_toggle_frames(source_data, source_view, source_nodes)
    target_view, raw_target_nodes = _viewport_nodes(
        target_data, native_control_roles=True, custom_tab_bar_ids=tab_ids, native_search_hint=native_search_hint,
        expected_bundle=expected_bundle, native_toggle_row_labels=native_toggle_row_labels,
    )
    if source_view is None or target_view is None:
        raise ValueError('both native dumps must provide a valid viewport')
    width, height = source_view[2]-source_view[0], source_view[3]-source_view[1]
    region = _comparison_region(width, height, ios_region_px, source_image)
    bars, surfaces = _viewport_layers(target_data, tab_ids, expected_bundle)

    def uncovered(path, box):
        covers = [_later_native_surface(path, surface, target_data) for surface in surfaces]
        return _uncovered_boxes(box, (project_box(proof[1], target_view, width, height)
                                      for proof in covers if proof is not None))

    visible_bars = [(path, box, uncovered(path, project_box(box, target_view, width, height)))
                    for path, box in bars]
    visible_bar_boxes = [piece for _, _, pieces in visible_bars for piece in pieces]
    source_capsule = None
    if tab_occlusion_contract and tab_ids:
        native_capsule = _source_tab_capsule(source_data, source_view, source_tab_buttons)
        if native_capsule:
            index, box = native_capsule
            source_capsule = (index, box, project_box(box, source_view, width, height))
    source_tab_buttons = [(index, project_box(box, source_view, width, height))
                          for index, box in source_tab_buttons]
    target_nodes = project_nodes(raw_target_nodes, target_view, width, height)
    exposed = {node.tree_path: uncovered(node.tree_path, node.box) for node in target_nodes}
    visible_target = [node for node in target_nodes if exposed[node.tree_path]]

    def tab_overlap_heights(source, target):
        target_pieces = exposed[target.tree_path]
        overlaps = [overlap(piece, bar, 1) for piece in target_pieces for bar in visible_bar_boxes
                    if overlap(piece, bar, 0) > 0 and overlap(piece, bar, 1) > 0]
        if overlaps and source_tab_buttons and source.tree_path:
            comparison = occlusion_comparison(source, target)
            source_fraction = comparison['source_covered_fraction']
            target_fraction = comparison['target_covered_fraction']
            if source_fraction and (target_fraction <= source_fraction or math.isclose(target_fraction, source_fraction)):
                return []
        return overlaps

    raw_targets = None
    repair_findings = []

    def occlusion_comparison(source, target):
        # These are recorded accessibility frames, not painted glyph bounds.
        # A later source tab is evidence even when it does not intersect the control.
        source_covers = [box for index, box in source_tab_buttons
                         if source.tree_path and index > source.tree_path[0]]
        capsule_used = False
        if source_capsule and source_covers and source_capsule[0] > source.tree_path[0]:
            covering_paths = {
                path for path, _, bars in visible_bars
                if any(overlap(piece, bar, 0) > 0 and overlap(piece, bar, 1) > 0
                       for piece in exposed[target.tree_path] for bar in bars)
            }
            # Only compare full envelopes when the covering target is an
            # actual mounted capsule. Native TabBar frames can include insets.
            if covering_paths and all(_attributes_at_path(target_data, path).get('id') in tab_ids
                                      for path in covering_paths):
                source_covers = [source_capsule[2]]
                capsule_used = True
        source_fraction = (_covered_fraction((source.box,), source_covers, source.box)
                           if source_covers else None)
        full_box = target.box
        if target.original_box and contains_box(target.original_box, full_box):
            full_box = target.original_box
        target_fraction = _covered_fraction(exposed[target.tree_path], visible_bar_boxes, full_box)
        return {
            'basis': 'recorded_accessibility_frame_area',
            'source_evidence': 'available' if source_covers else 'unavailable',
            'source_covered_fraction': source_fraction,
            'target_covered_fraction': target_fraction,
            'covered_fraction_increase': (target_fraction - source_fraction
                                          if source_fraction is not None else None),
            **({'source_surface': 'capsule', 'source_capsule_bounds': source_capsule[1]}
               if capsule_used else {}),
        }

    def record_geometry(finding, source, target):
        nonlocal raw_targets
        if raw_targets is None:
            raw_targets = {node.tree_path: node for node in raw_target_nodes}
        left, top = source_view[:2]
        raw_target = raw_targets[target.tree_path]
        details = {key: finding[key] for key in ('code', 'role', 'label')}
        details.update(source_anchor_bounds=tuple(value + shift for value, shift in
                                                  zip(source.box, (left, top, left, top))),
                       target_anchor_bounds=raw_target.box,
                       target_original_anchor_bounds=raw_target.original_box)
        if finding['code'] == 'target_anchor_overlaps_tab_bar':
            details['occlusion_comparison'] = occlusion_comparison(source, target)
            details['target_tab_bars'] = []
            for path, box, pieces in visible_bars:
                height_pt = max((overlap(piece, bar, 1) for piece in exposed[target.tree_path]
                                 for bar in pieces if overlap(piece, bar, 0) > 0), default=0)
                if height_pt > 0:
                    attrs = _attributes_at_path(target_data, path)
                    details['target_tab_bars'].append({
                        'id': attrs.get('id') or None, 'type': attrs.get('type'), 'bounds': box,
                        'intersection_height': round(height_pt * (target_view[3] - target_view[1]) / height, 3),
                    })
        repair_findings.append(details)

    def record_clear(reading, target):
        if exposed[target.tree_path] == [target.box]:
            clear_controls.append(reading)

    findings = viewport_findings(
        project_nodes(source_nodes, source_view, width, height), visible_target, region,
        audit_control_clipping=True, tab_overlap_heights=tab_overlap_heights,
        record_required=record_geometry if repair_geometry is not None else None,
        record_clear=record_clear if clear_controls is not None else None,
    )
    if repair_findings:
        repair_geometry.update(
            box_format='left_top_right_bottom',
            source={'unit': 'ios_logical_point', 'app_window_bounds': source_view},
            target={'unit': 'harmony_display_pixel', 'display_bounds': target_view,
                    'focused_app_window_bounds': _focused_window_bounds(target_data), 'safe_area_insets': None},
            normalization={'unit': 'normalized_ios_viewport_point', 'comparison_bounds': region,
                           'target_x_scale': width / (target_view[2] - target_view[0]),
                           'target_y_scale': height / (target_view[3] - target_view[1])},
            findings=repair_findings,
        )
    return [finding for finding in findings
            if finding['code'] in {'target_control_clipped', 'target_anchor_overlaps_tab_bar'}]


def match(source, target, *, native_presentation_matching=False, mounted_tab_path=None, unmatched=None):
    source_groups, target_groups = defaultdict(list), defaultdict(list)

    def key(node, *, target_side=False):
        layer = ''
        if mounted_tab_path is not None and any(role == 'tabs' for role, _ in node.context):
            layer = ('other-tab' if target_side and node.tree_path[:len(mounted_tab_path)] != mounted_tab_path
                     else 'tab')
        return node.key, layer

    for node in source:
        source_groups[key(node)].append(node)
    for node in target:
        target_groups[key(node, target_side=True)].append(node)
    pairs, unresolved = [], []
    for key, group in source_groups.items():
        candidates = target_groups[key]
        if len(group) == len(candidates) == 1:
            pairs.append((group[0], candidates[0]))
            continue
        ambiguity = {}
        if native_presentation_matching:
            presentations = sorted({candidate.presentation for candidate in candidates})
            # An iOS ancestor context can also match controls behind the active sheet.
            if len(presentations) > 1:
                ambiguity = {'reason': 'duplicate_across_native_presentations',
                             'target_presentation_paths': presentations}
        for node in group:
            equivalent = [candidate for candidate in candidates if candidate.context == node.context]
            if not ambiguity and len(equivalent) == 1 and sum(other.context == node.context for other in group) == 1:
                pairs.append((node, equivalent[0]))
            else:
                unresolved.append({'role': node.role, 'label': node.label, 'context': node.context,
                                   'candidate_count': len(candidates), **ambiguity})
                if unmatched is not None and not ambiguity:
                    unmatched.append((len(unresolved) - 1, node))
    return pairs, unresolved


def _unmatched_identifier_witnesses(description, tree, bundle, unmatched, targets, pairs, region,
                                    *, source_navigation):
    """Locate controls with independent native IDs for report-only repair triage."""
    if not unmatched or not isinstance(description, str):
        return {}
    lines, _, _, main_windows, end = _ios_navigation_records(description)
    if len(main_windows) != 1:
        return {}
    identifiers = {}
    for index in range(main_windows[0] + 1, end):
        row = XCUI_NODE.match(lines[index])
        identifier = XCUI_IDENTIFIER.search(row['rest']) if row else None
        if identifier and identifier[1].strip():
            identifiers[index] = identifier[1]
    source_counts = Counter(identifiers.values())

    app, _ = _harmony_scope(tree, bundle)
    attrs = app['attributes']
    records = _window_contract()._visible_window_records(app, bundle, attrs.get('hostWindowId'))
    target_counts = Counter(record['attributes'].get('id') for record in records
                            if isinstance(record['attributes'].get('id'), str))
    used = {target for _, target in pairs}
    by_id = {}
    for target in targets:
        if (target in used or target.role not in CONTROLS or not target.tree_path
                or target.original_box != target.box or not contained(target, region)
                or (target.presentation and not source_navigation)):
            continue
        raw = _attributes_at_path(tree, target.tree_path)
        identifier = raw.get('id')
        if (isinstance(identifier, str) and target_counts[identifier] == 1
                and ROLE.get(raw.get('type')) == target.role and raw.get('visible') in (True, 'true')):
            by_id[identifier] = target

    witnesses = {}
    for index, source in unmatched:
        if source.role not in CONTROLS or not source.tree_path or not contained(source, region):
            continue
        identifier = identifiers.get(source.tree_path[0])
        target = by_id.get(identifier)
        if (target is not None and source_counts[identifier] == 1
                and source.key == target.key and source.context == target.context):
            witnesses[index] = {'id': identifier, 'ios_tree_line': source.tree_path[0],
                                'harmony_tree_path': target.tree_path}
    return witnesses


def _mounted_tab_context(root, target, observation, tab_bar_id):
    from .ui_floating_tabbar import mounted_floating_tab_ids

    if tab_bar_id not in mounted_floating_tab_ids(root):
        raise ValueError('target tab bar is not mounted by current application source')
    contract = _window_contract()
    contract.observe_state(target, observation)
    scoped, _ = _harmony_scope(target, observation['bundle'])
    attrs = scoped['attributes']
    records = contract._visible_window_records(scoped, attrs['bundleName'], attrs['hostWindowId'])
    if (contract._active_modal_index(records) is not None
            or sum(row['attributes'].get('id') == tab_bar_id for row in records) != 1):
        raise ValueError('mounted tab context requires one visible application bar outside a native modal')
    bars, surfaces = _viewport_layers(target, (tab_bar_id,), observation['bundle'])
    declared = [(path, box) for path, box in bars if _attributes_at_path(target, path).get('id') == tab_bar_id]
    if len(declared) != 1:
        raise ValueError('mounted tab context requires one intact container')
    full_path, box = declared[0]
    mounted_attrs = _attributes_at_path(target, full_path)
    if not any(row['attributes'] is mounted_attrs for row in records):
        raise ValueError('mounted tab container is outside the focused application window')
    original = hdc_rect(mounted_attrs.get('origBounds'))
    if original != box:
        raise ValueError('mounted tab container bounds are clipped or missing')
    if any((cover := _later_native_surface(full_path, surface, target))
           and all(overlap(box, cover[1], axis) > 0 for axis in (0, 1)) for surface in surfaces):
        raise ValueError('mounted tab container is covered by a later native surface')
    return {'contract': TAB_CONTEXT_CONTRACT, 'id': tab_bar_id, 'target_tree_path': full_path,
            'target_bounds': box}


def _approved_picker_fields(root, scope, pair):
    from .ios_stage1_scope import load_inventory_bytes

    if pair not in scope.get('pairs', []):
        raise ValueError('form Picker comparison is outside the approved scope')
    inventory_path, inventory, raw = load_inventory_bytes(root, scope['inventory_path'])
    if sha256(raw) != scope['inventory_sha256']:
        raise ValueError('form Picker comparison requires the approved inventory digest')
    units = [unit for unit in inventory['units']
             if unit['unit_id'] == pair['unit_id'] and unit['page_id'] == pair['page_id']]
    if len(units) != 1:
        raise ValueError('form Picker comparison requires one approved implementation unit')
    obligations = units[0].get('source_obligations', {})
    approved_fields = obligations.get('form_picker_labels')
    fields = [row.get('label') if isinstance(row, dict) else row
              for row in approved_fields] if isinstance(approved_fields, list) else []
    if (obligations.get('compact_picker_rows_required') is not True
            or not fields
            or any(not isinstance(label, str) or not normalize(label) for label in fields)
            or len({normalize(label) for label in fields}) != len(fields)):
        raise ValueError('scope does not declare approved compact form Picker labels')
    return fields, {'inventory_path': inventory_path.relative_to(root).as_posix(),
                    'inventory_sha256': sha256(raw), 'unit_id': units[0]['unit_id'], 'fields': fields}


def _ios_picker_rows(nodes, description, scope, cells=None):
    anchors = {node.tree_path[0]: node for node in nodes if node.tree_path}
    rows = defaultdict(list)
    stack = []
    lines = description.splitlines()
    for index in range(*scope['source_node_range']):
        raw = XCUI_NODE.match(lines[index])
        if raw is None:
            continue
        depth, kind = len(raw['indent']), raw['role']
        while stack and stack[-1][0] >= depth:
            stack.pop()
        cell = next((line for _, line, role in reversed(stack) if role == 'Cell'), None)
        if cell is not None and index in anchors:
            rows[cell].append(anchors[index])
        stack.append((depth, index, kind))

    candidates = defaultdict(list)
    for line, row in rows.items():
        buttons = [node for node in row if node.role == 'button']
        if len(row) != 3 or len(buttons) != 1 or sum(node.role == 'text' for node in row) != 2:
            continue
        action = buttons[0]
        values = [node for node in row if node.context[-1:] == (action.key,)]
        if len(values) != 1:
            continue
        value = values[0]
        title, = [node for node in row if node not in (action, value)]
        if action.key[1] == normalize(f'{title.label}, {value.label}'):
            candidates[title.key[1]].append((title, action, value))
            if cells is not None:
                raw = XCUI_NODE.match(lines[line])
                if box := rect(tuple(float(raw[index]) for index in range(3, 7))):
                    cells[action] = (line, box)
    return candidates


def _harmony_picker_rows(nodes, tree):
    siblings = defaultdict(list)
    for node in nodes:
        if node.tree_path:
            siblings[node.tree_path[:-1]].append(node)
    candidates = defaultdict(list)
    for path, row in siblings.items():
        if len(row) != 2 or _attributes_at_path(tree, path).get('type') != 'Row':
            continue
        titles = [node for node in row if node.role == 'text'
                  and _attributes_at_path(tree, node.tree_path).get('type') == 'Text']
        if len(titles) != 1:
            continue
        title = titles[0]
        action, = [node for node in row if node != title]
        select = _node_at_path(tree, action.tree_path)
        attrs = select['attributes']
        if (action.role == 'button' and attrs.get('type') == 'Select' and attrs.get('clickable') == 'true'
                and attrs.get('enabled') != 'false' and normalize(attrs.get('text')) and not select.get('children')):
            candidates[title.key[1]].append((title, action, attrs))
    return candidates


def _harmony_picker_buttons(nodes, tree):
    """Find compound native buttons and the two Text anchors they actually own."""
    by_path = {node.tree_path: node for node in nodes}
    descendants = defaultdict(list)
    for node in nodes:
        for length in range(len(node.tree_path) - 1, 0, -1):
            path = node.tree_path[:length]
            if (parent := by_path.get(path)) and parent.role in CONTROLS:
                descendants[parent].append(node)
                break
    candidates = defaultdict(list)
    for action, children in descendants.items():
        attrs = _attributes_at_path(tree, action.tree_path)
        if (attrs.get('type') != 'Button' or attrs.get('clickable') != 'true'
                or attrs.get('enabled') == 'false' or len(children) != 2
                or any(child.role != 'text' or _attributes_at_path(tree, child.tree_path).get('type') != 'Text'
                       for child in children)):
            continue
        title, value = sorted(children, key=lambda node: node.tree_path)
        if action.key[1] == normalize(f'{title.label}, {value.label}'):
            candidates[title.key[1]].append((title, action, value))
    return candidates


def _form_picker_matches(root, scope, pair, source_data, target_data, source_nodes, target_nodes, source_navigation,
                         *, button_rows=False, cell_spacing_view=None, target_spacing_view=None, region=None):
    fields, proof = _approved_picker_fields(root, scope, pair)
    cells = {} if cell_spacing_view is not None else None
    source = _ios_picker_rows(source_nodes, source_data['debug_description'], source_navigation, cells)
    target = _harmony_picker_rows(target_nodes, target_data)
    buttons = _harmony_picker_buttons(target_nodes, target_data) if button_rows else {}
    pairs, unresolved, findings, bindings, vertical_gap_source = [], {}, [], [], {}
    vertical_gap_target = {}
    for label in fields:
        key = normalize(label)
        selects, full_rows = target[key], buttons.get(key, [])
        if len(source[key]) != 1 or len(selects) + len(full_rows) != 1:
            if button_rows:
                for _, action, value in source[key]:
                    for node in (action, value):
                        unresolved[node] = {
                            'role': node.role, 'label': node.label, 'context': node.context,
                            'candidate_count': len(selects) + len(full_rows), 'reason': 'picker_row_missing_or_ambiguous',
                        }
            continue
        _, source_action, source_value = source[key][0]
        target_title, target_action, selected = (selects or full_rows)[0]
        attrs = _attributes_at_path(target_data, target_action.tree_path)
        pairs.append((source_action, target_action))
        binding = {'label': label, 'source_action_line': source_action.tree_path[0],
                   'source_value_line': source_value.tree_path[0], 'source_value': source_value.label,
                   'target_row_path': target_title.tree_path[:-1], 'target_action_path': target_action.tree_path,
                   'target_attributes_sha256': sha256(json_bytes(attrs))}
        if full_rows:
            target_value = selected.label
            pairs.append((source_value, selected))
            binding.update(target_row_path=target_action.tree_path, target_value_path=selected.tree_path,
                           target_value_attributes_sha256=sha256(json_bytes(
                               _attributes_at_path(target_data, selected.tree_path))))
            if cells is not None and source_action in cells:
                line, cell = cells[source_action]
                left, top, right, bottom = cell_spacing_view
                box = project_box(cell, cell_spacing_view, right - left, bottom - top)
                if contains_box(region, box) and contains_box(box, source_action.box):
                    if target_spacing_view is None:
                        vertical_gap_source[source_action] = box
                        binding.update(source_cell_line=line, source_cell_bounds=box)
                    else:
                        row_path = target_action.tree_path[:-1]
                        row = _attributes_at_path(target_data, row_path)
                        row_box = hdc_rect(row.get('bounds'))
                        if (row.get('type') == 'Row' and row_box and hdc_rect(row.get('origBounds')) == row_box):
                            projected = project_box(row_box, target_spacing_view, right-left, bottom-top)
                            if contains_box(region, projected) and contains_box(projected, target_action.box):
                                vertical_gap_source[source_action] = box
                                vertical_gap_target[source_action] = projected
                                binding.update(source_cell_line=line, source_cell_bounds=box,
                                               target_cell_path=row_path, target_cell_bounds=projected)
        else:
            target_value = attrs['text']
            unresolved[source_value] = {'role': source_value.role, 'label': source_value.label,
                                        'context': source_value.context, 'candidate_count': 0,
                                        'reason': 'target_picker_value_has_no_independent_frame'}
        bindings.append({**binding, 'target_value': target_value})
        if normalize(source_value.label) != normalize(target_value):
            findings.append({'code': 'picker_selected_value_changed', 'labels': [label],
                             'source_value': source_value.label, 'target_value': target_value})
    if button_rows:
        proof['button_rows'] = True
    if cell_spacing_view is not None:
        proof['vertical_cell_spacing'] = True
    return pairs, unresolved, findings, {**proof, 'bindings': bindings}, vertical_gap_source, vertical_gap_target


def overlap(first, second, axis):
    return min(first[axis+2], second[axis+2]) - max(first[axis], second[axis])


def horizontal_delta(source, target, width, tolerance):
    source_left, _, source_right, _ = source.box
    target_left, _, target_right, _ = target.box
    if source.role != 'text':
        return max(abs(source_left - target_left), abs(source_right - target_right))
    # ArkUI may stretch a Text node to its parent width even when the rendered
    # glyphs occupy less space. Compare the source alignment, not the far edge.
    if abs(center(source.box)[0] - width / 2) <= tolerance:
        return abs(center(source.box)[0] - center(target.box)[0])
    if source_left > width - source_right:
        return abs(source_right - target_right)
    return abs(source_left - target_left)


def _occupied_tab_gap(first, last, pairs, tolerance):
    """Recognize a non-adjacent measurement in a tab strip through its matched middle tab."""
    source_left, target_left = first
    source_right, target_right = last

    def covers(middle, left, right):
        # Use the actual recorded bounds. The vertical tolerance only identifies the shared strip.
        return (middle.role == left.role == right.role == 'button'
                and left.context and left.context[-1][0] == 'tabs'
                and middle.context == left.context == right.context
                and center(left.box)[0] < center(middle.box)[0] < center(right.box)[0]
                and min(left.box[3], middle.box[3], right.box[3])
                    - max(left.box[1], middle.box[1], right.box[1]) > tolerance
                and middle.box[0] <= left.box[2] <= right.box[0] <= middle.box[2])

    return any(target_middle.tree_path[:-1] == target_left.tree_path[:-1] == target_right.tree_path[:-1]
               and covers(source_middle, source_left, source_right)
               and covers(target_middle, target_left, target_right)
               for source_middle, target_middle in pairs)


def geometry(pairs, width, tolerance, *, cross_presentation_overlaps=None, covered_overlap=None,
             horizontal_exclusions=frozenset(), vertical_gap_source=None, vertical_gap_target=None,
             occupied_tab_gaps=False, spacing=None):
    findings = []
    for source, target in pairs:
        if source not in horizontal_exclusions:
            edge_delta = horizontal_delta(source, target, width, tolerance)
            if edge_delta > tolerance:
                findings.append({'code': 'horizontal_edge_drift', 'labels': [source.label], 'delta': round(edge_delta, 3)})
        vertical_delta = abs(center(source.box)[1] - center(target.box)[1])
        if spacing is not None and source.shares_source_cell_frame:
            vertical_delta = spacing.measure_vertical((source, target), None, vertical_delta, tolerance)
        if vertical_delta > tolerance:
            findings.append({'code': 'vertical_position_drift', 'labels': [source.label], 'delta': round(vertical_delta, 3)})
    for (source, target), (other_source, other_target) in combinations(pairs, 2):
        if (source.role in CONTROLS and other_source.role in CONTROLS
                and not all(overlap(source.box, other_source.box, axis) > tolerance for axis in (0, 1))
                and all(overlap(target.box, other_target.box, axis) > tolerance for axis in (0, 1))):
            finding = {'code': 'new_overlap', 'labels': [source.label, other_source.label]}
            if cross_presentation_overlaps is not None and target.presentation != other_target.presentation:
                cross_presentation_overlaps.append({
                    **finding, 'target_presentation_paths': [target.presentation, other_target.presentation],
                    'target_boxes': [target.box, other_target.box],
                })
            if covered_overlap is None or not covered_overlap(finding, target, other_target):
                findings.append(finding)
    for axis in (0, 1):
        source_intervals = vertical_gap_source if axis == 1 and vertical_gap_source is not None else {}
        target_intervals = vertical_gap_target if axis == 1 and vertical_gap_target is not None else {}
        comparable = (pair for pair in pairs if axis == 1 or pair[0] not in horizontal_exclusions)
        ordered = sorted(comparable, key=lambda pair: center(pair[0].box)[axis])
        for index, (source, target) in enumerate(ordered):
            source_interval = source_intervals.get(source, source.box)
            neighbors = [(other_source, other_target) for other_source, other_target in ordered[index+1:]
                         if source_intervals.get(other_source, other_source.box)[axis] >= source_interval[axis+2]
                         and overlap(source.box, other_source.box, 1-axis) > tolerance]
            if not neighbors:
                continue
            def edge(pair):
                return source_intervals.get(pair[0], pair[0].box)[axis]

            first = (source, target)
            nearest = min(neighbors, key=edge)
            if spacing is not None and spacing.separate(first, nearest):
                # The old nearest endpoint was drawn by another layout flow; it
                # must not hide the next real neighbor in this one.
                old_gap = (target_intervals.get(nearest[1], nearest[1].box)[axis]
                           - target_intervals.get(target, target.box)[axis+2])
                spacing.omit(first, nearest, axis, old_gap - (edge(nearest)-source_interval[axis+2]))
                nearest = min((pair for pair in neighbors if not spacing.separate(first, pair)), key=edge, default=None)
                if nearest is None:
                    continue
            other_source, other_target = nearest
            source_gap = source_intervals.get(other_source, other_source.box)[axis] - source_interval[axis+2]
            target_gap = (target_intervals.get(other_source, other_target.box)[axis]
                          - target_intervals.get(source, target.box)[axis+2])
            if center(other_target.box)[axis] < center(target.box)[axis]:
                findings.append({'code': 'order_changed', 'axis': axis, 'labels': [source.label, other_source.label]})
                continue
            delta = target_gap - source_gap
            if spacing is not None and axis == 0:
                delta = spacing.measure(first, nearest, delta, tolerance)
            elif spacing is not None and (source.shares_source_cell_frame or other_source.shares_source_cell_frame):
                delta = spacing.measure_vertical(first, nearest, delta, tolerance)
            if (abs(delta) > tolerance and not (axis == 0 and occupied_tab_gaps
                                               and _occupied_tab_gap(first, nearest, pairs, tolerance))):
                findings.append({'code': 'gap_changed', 'axis': axis, 'labels': [source.label, other_source.label],
                                 'delta': round(delta, 3)})
    return findings


def _leading_source_images(lines, nodes):
    images = {node.tree_path[0]: node for node in nodes if node.role == 'image' and node.tree_path}
    prefixes = {}
    for text in nodes:
        if text.role != 'text' or not text.tree_path or ('row', '') not in text.context:
            continue
        index = text.tree_path[0]
        icon = images.get(index + 1)
        if icon is None or icon.context != text.context or not contains_box(text.box, icon.box):
            continue
        if sum(other.context == text.context and contains_box(text.box, other.box)
               for other in images.values()) != 1:
            continue
        text_row, image_row = XCUI_NODE.match(lines[index]), XCUI_NODE.match(lines[index + 1])
        if (text_row is not None and image_row is not None and text_row['role'] == 'StaticText'
                and image_row['role'] == 'Image' and text_row['indent'] == image_row['indent']
                and XCUI_IDENTIFIER.search(image_row['rest']) and icon.box[2] + 2 < center(text.box)[0]):
            prefixes[text] = icon
    return prefixes


def _rendered_text_pairs(unresolved, source_nodes, target_nodes, images, region, width, height,
                         *, allow_short_ideographs=False, source_prefixes=None):
    resolved, measurements = {}, []

    def isolated(node, candidates, frame):
        return (node.tree_path and contained(node, region)
                and sum(other.key == node.key for other in candidates) == 1
                and not any(other != node and all(overlap(frame, other.box, axis) > 1 for axis in (0, 1))
                            for other in candidates))

    for source, target in unresolved:
        label = source.key[1]
        eligible = 3 <= len(label) <= 40 or (
            allow_short_ideographs and re.fullmatch(r'[\u3400-\u4dbf\u4e00-\u9fff]{2}', label))
        icon = source_prefixes.get(source) if source_prefixes is not None else None
        source_frame = (icon.box[2] + 2, *source.box[1:]) if icon is not None else source.box
        if not (source.key == target.key and eligible and isolated(source, source_nodes, source_frame)
                and isolated(target, target_nodes, target.box)):
            continue
        if icon is not None and target.original_box != target.box:
            continue
        boxes = corresponding_boxes(*images, source_frame, target.box, width, height)
        if boxes is None:
            continue
        source_ink, target_ink, correlation = boxes
        resolved[source] = (replace(source, box=source_ink), replace(target, box=target_ink))
        measurements.append({'label': source.label, 'ios_tree_line': source.tree_path[0],
                             'harmony_tree_path': target.tree_path,
                             'source_accessibility_frame': source.box, 'target_accessibility_frame': target.box,
                             'source_ink_frame': source_ink, 'target_ink_frame': target_ink,
                             'ink_correlation': correlation})
        if icon is not None:
            measurements[-1].update(source_text_crop_frame=source_frame, ios_prefix_tree_line=icon.tree_path[0],
                                    source_prefix_frame=icon.box)
    return resolved, measurements


def _ios_composed_parts(lines, node):
    if node.role != 'text' or not node.tree_path or node.shares_source_cell_frame:
        return ()
    index = node.tree_path[0]
    parent = XCUI_NODE.match(lines[index])
    if parent is None or parent['role'] != 'StaticText':
        return ()
    parts, child_indent = [], None
    for line in lines[index + 1:]:
        child = XCUI_NODE.match(line)
        if child is None or len(child['indent']) <= len(parent['indent']):
            break
        level, label = len(child['indent']), XCUI_LABEL.search(child['rest'])
        if child_indent is None:
            child_indent = level
        if level != child_indent or child['role'] != 'StaticText' or label is None or len(parts) == 6:
            return ()
        child_box = rect(tuple(float(child[i]) for i in range(3, 7)))
        if not child_box or not contains_box(node.box, child_box):
            return ()
        parts.append(label[1].replace("\\'", "'"))
    return tuple(map(normalize, parts)) if len(parts) >= 2 and normalize(', '.join(parts)) == node.key[1] else ()


def _ios_image_labels(lines, nodes):
    named = defaultdict(list)
    labels = Counter(node.key[1] for node in nodes if node.role == 'image')
    for node in nodes:
        if node.role == 'image' and node.tree_path:
            line = XCUI_NODE.match(lines[node.tree_path[0]])
            identifier = XCUI_IDENTIFIER.search(line['rest']) if line is not None else None
            if identifier:
                named[identifier[1]].append(node.label)
    return {key: children[0] for key, children in named.items()
            if len(children) == 1 and labels[normalize(children[0])] == 1}


def _mounted_tab_icon_labels(description, nodes):
    if not isinstance(description, str):
        return {}
    icons = [node for node in nodes if node.role == 'image' and node.tree_path
             and ('tabs', 'tabbar') in node.context and node.context[-1][0] == 'button']
    parents = [node for node in nodes if node.role == 'button' and node.tree_path
               and ('tabs', 'tabbar') in node.context]
    attached = [icon for icon in icons if sum(
        normalize(parent.label) == icon.context[-1][1] and contains_box(parent.box, icon.box)
        for parent in parents) == 1]
    by_label = {node.label: node.context[-1][1] for node in attached}
    return {identifier: (by_label[label], label)
            for identifier, label in _ios_image_labels(description.splitlines(), attached).items()}


def _native_symbol_matches(description, unmatched, candidates, pairs, region):
    """Pair an explicit source identifier within the same already matched button, if any."""
    if not isinstance(description, str):
        return [], set()
    lines = description.splitlines()
    buttons = [(source, target) for source, target in pairs if source.role == 'button' and target.tree_path]
    sources, targets, identifiers_by_label = defaultdict(list), defaultdict(list), defaultdict(set)
    for index, node in unmatched:
        if (node.role != 'image' or not node.tree_path or not contained(node, region)
                or any(role == 'tabs' for role, _ in node.context)):
            continue
        row = XCUI_NODE.match(lines[node.tree_path[0]])
        identifier = XCUI_IDENTIFIER.search(row['rest']) if row else None
        if not identifier:
            continue
        names = [label for role, label in node.context if role == 'button']
        parents = [source.tree_path for source, _ in buttons if source.tree_path and names
                   and source.key[1] == names[-1] and contains_box(source.box, node.box)]
        if names and len(parents) != 1:
            continue
        parent = parents[0] if parents else ()
        sources[(identifier[1], parent)].append((index, node))
        identifiers_by_label[(node.key[1], parent)].add(identifier[1])
    for node in candidates:
        if not contained(node, region):
            continue
        parents = [source.tree_path for source, target in buttons if source.tree_path
                   and node.tree_path[:len(target.tree_path)] == target.tree_path
                   and contains_box(target.box, node.box)]
        if any(role == 'button' for role, _ in node.context) and len(parents) != 1:
            continue
        parent = parents[0] if parents else ()
        identifier = node.drawing_identifier
        if (identifier, parent) not in sources:
            aliases = identifiers_by_label[(node.key[1], parent)]
            if len(aliases) != 1:
                continue
            identifier, = aliases
        elif node.key[1] and identifier not in identifiers_by_label[(node.key[1], parent)]:
            continue
        targets[(identifier, parent)].append(node)

    matched, resolved = [], set()
    for key, source_items in sources.items():
        target_items = targets.get(key, ())
        if len(source_items) != len(target_items):
            continue
        if len(source_items) == 1:
            correspondences = target_items
        else:
            # A nearby unique candidate disambiguates repeated symbols. The 4 pt
            # acceptance measurement is still applied to the selected raw boxes.
            nearby = [[target for target in target_items if all(abs(a - b) <= 16
                       for a, b in zip(center(item.box), center(target.box)))] for _, item in source_items]
            if any(len(matches) != 1 for matches in nearby):
                continue
            correspondences = [matches[0] for matches in nearby]
            if len(set(correspondences)) != len(source_items):
                continue
        for (index, source), target in zip(source_items, correspondences):
            matched.append((source, replace(target, label=source.label)))
            resolved.add(index)
    return matched, resolved


def _source_button_ids(description, navigation, nodes):
    start, stop = navigation['source_node_range']
    lines = description.splitlines()
    identifiers = {}
    buttons = set()
    for index in range(start, stop):
        parsed = XCUI_NODE.match(lines[index])
        found = XCUI_IDENTIFIER.search(parsed['rest']) if parsed else None
        if found and found[1].strip():
            identifiers[index] = found[1]
            if parsed['role'] == 'Button':
                buttons.add(index)
    counts = Counter(identifiers.values())
    return {identifiers[node.tree_path[0]]: node for node in nodes
            if node.role == 'button' and node.tree_path and node.tree_path[0] in buttons
            and counts[identifiers[node.tree_path[0]]] == 1}


def _unlabeled_button_geometry(sources, observed, target_view, region, width, height):
    pairs = []
    measurements = []
    name_fields = ('accessibilityText', 'accessibilityDescription', 'accessibilityLabel',
                   'text', 'description', 'originalText', 'label', 'value')
    for identifier, source in sources.items():
        candidates = observed[identifier]
        if len(candidates) != 1 or not contains_box(region, source.box):
            continue
        attrs, path, presentation = candidates[0]
        if (attrs.get('type') != 'Button' or any(attrs.get(flag) != 'true' and attrs.get(flag) is not True
                                                 for flag in ('visible', 'enabled', 'clickable'))
                or any(attrs.get(field) not in (None, '') for field in name_fields)):
            continue
        box = hdc_rect(attrs.get('bounds'))
        if box is None or box != hdc_rect(attrs.get('origBounds')) or not contains_box(target_view, box):
            continue
        projected = project_box(box, target_view, width, height)
        if not contains_box(region, projected):
            continue
        target = Node('button', '', projected, (), presentation, projected, path)
        pairs.append((source, target))
        measurements.append({'identifier': identifier, 'ios_label': source.label,
                             'ios_tree_line': source.tree_path[0], 'harmony_tree_path': path,
                             'ios_box': source.box, 'harmony_box': projected,
                             'harmony_name_evidence': 'not_observed'})
    return {'contract': 'native-unlabeled-button-geometry-v1', 'measurements': measurements,
            'findings': geometry(pairs, width, GEOMETRY_TOLERANCE)}


def compare_relationships(root, pair, frame, target_path, target_sha256=None, *, audit_viewport=False,
                          native_control_roles=False, diagnostic_surface=None, tab_bar_id=None,
                          respect_presentation=False, audit_presentation_overlap=False,
                          audit_status_bar=False, navigation_control_ids=(), audit_control_clipping=None,
                          native_search_hint=None, native_presentation_matching=False,
                          schema_version=RELATIONSHIP_SCHEMA, approved_source_navigation=False,
                          approved_form_picker_scope=None, form_picker_button_rows=False,
                          form_picker_cell_spacing=False, harmony_rendered_image=None,
                          native_composed_anchors=False, unlabeled_button_geometry=False,
                          native_toggle_row_labels=False, occupied_tab_gaps=False, picker_child_labels=False,
                          rendered_text_contract=RENDERED_TEXT_CONTRACT, native_tab_context=False,
                          repair_diagnostics=None, native_symbol_anchors=False, alignment=None,
                          alignment_image=None, native_confirmation_scope=True,
                          row_gap_method=SINGLE_IDEOGRAPH_CONTRACT, gap_measurement=None, gap_image=None,
                          navigation_action_gap_method=None):
    if type(schema_version) is not int or schema_version not in (1, RELATIONSHIP_SCHEMA):
        raise ValueError('unsupported relationship report schema')
    if gap_measurement not in (None, FLOW_AND_INK_V1, GAP_MEASUREMENT_CONTRACT):
        raise ValueError('unsupported native gap measurement contract')
    if navigation_action_gap_method not in (None, NAVIGATION_ACTION_GAP):
        raise ValueError('unsupported visible navigation action gap contract')
    if navigation_action_gap_method and (alignment is None or not pair.get('target_observation')
                                         or frame.get('ios_region_px') is not None):
        raise ValueError('navigation action gap needs the approved title, target predicate and full viewport')
    if gap_measurement and (schema_version != RELATIONSHIP_SCHEMA or diagnostic_surface is not None
                            or frame.get('ios_region_px') is not None or not pair.get('target_observation')):
        raise ValueError('native gap measurement requires an approved full viewport and target predicate')
    if native_search_hint is None:
        native_search_hint = native_control_roles
    if native_search_hint and not native_control_roles:
        raise ValueError('native search hint binding requires native control roles')
    if audit_control_clipping is None:
        audit_control_clipping = audit_viewport
    if audit_control_clipping and not audit_viewport:
        raise ValueError('control clipping audit requires a viewport audit')
    if respect_presentation and (tab_bar_id is None or not audit_viewport):
        raise ValueError('presentation-aware viewport audit requires a custom tab bar ID')
    if tab_bar_id is not None and (
        not audit_viewport or diagnostic_surface is not None
        or not isinstance(tab_bar_id, str) or not re.fullmatch(r'[\w.-]+', tab_bar_id)
    ):
        raise ValueError('custom tab bar ID requires an unscoped viewport audit and a valid control ID')
    if not isinstance(navigation_control_ids, (tuple, list)) or any(
        not isinstance(name, str) or not re.fullmatch(r'[\w.-]+', name) for name in navigation_control_ids
    ):
        raise ValueError('invalid navigation control ID')
    if audit_status_bar and diagnostic_surface is not None:
        raise ValueError('status bar audit requires an unscoped foreground tree')
    if navigation_control_ids and not audit_status_bar:
        raise ValueError('navigation control IDs require a status bar audit')
    if approved_source_navigation and (diagnostic_surface is not None or schema_version != RELATIONSHIP_SCHEMA):
        raise ValueError('approved source navigation requires the current unscoped relationship contract')
    if approved_form_picker_scope is not None and not (approved_source_navigation and native_control_roles):
        raise ValueError('form Picker comparison requires approved active navigation and native control roles')
    if form_picker_button_rows and approved_form_picker_scope is None:
        raise ValueError('button Picker rows require an approved form Picker scope')
    if picker_child_labels and not form_picker_button_rows:
        raise ValueError('Picker child labels require the approved native Button Picker scope')
    if form_picker_cell_spacing and not form_picker_button_rows:
        raise ValueError('Picker cell spacing requires approved button Picker rows')
    if harmony_rendered_image is not None and (diagnostic_surface is not None or schema_version != RELATIONSHIP_SCHEMA
                                               or not (pair.get('target_observation') or {}).get('bundle')):
        raise ValueError('rendered text requires the current active application relationship contract')
    if rendered_text_contract not in (RENDERED_TEXT_CONTRACT, SHORT_IDEOGRAPH_INK_CONTRACT,
                                       PREFIX_ICON_INK_CONTRACT):
        raise ValueError('unsupported rendered text contract')
    if rendered_text_contract != RENDERED_TEXT_CONTRACT and harmony_rendered_image is None:
        raise ValueError('rendered text geometry requires a checked target screenshot')
    if native_composed_anchors and not (approved_source_navigation and native_control_roles):
        raise ValueError('composed anchors require approved source navigation and native control roles')
    if unlabeled_button_geometry and not (approved_source_navigation and native_control_roles):
        raise ValueError('unlabeled button geometry requires approved source navigation and native control roles')
    toggle_contract = TOGGLE_ROW_LABEL_CONTRACT if native_toggle_row_labels is True else native_toggle_row_labels
    if toggle_contract and toggle_contract not in (TOGGLE_ROW_LABEL_CONTRACT, LEGACY_TOGGLE_ROW_LABEL_CONTRACT):
        raise ValueError('unsupported native toggle row contract')
    if toggle_contract and (schema_version != RELATIONSHIP_SCHEMA or not native_control_roles
                                     or diagnostic_surface is not None):
        raise ValueError('toggle row labels require the current approved relationship contract')
    if occupied_tab_gaps and (schema_version != RELATIONSHIP_SCHEMA or not native_control_roles or tab_bar_id is None):
        raise ValueError('occupied tab gaps require the approved native relationship and tab bar')
    if native_tab_context and (schema_version != RELATIONSHIP_SCHEMA or not native_control_roles
                              or not tab_bar_id or not (pair.get('target_observation') or {}).get('bundle')):
        raise ValueError('mounted tab context requires the current approved native relationship and tab bar')
    if native_symbol_anchors and (schema_version != RELATIONSHIP_SCHEMA or not native_control_roles
                                  or diagnostic_surface is not None or not pair.get('target_observation')):
        raise ValueError('native symbols require the current approved relationship and target predicate')
    baseline = pair['baseline']
    source = checked_artifact(_project_file(root, baseline['ui_json_path']), baseline['ui_json_sha256'])
    target = checked_artifact(target_path, target_sha256) if target_sha256 else target_path.read_bytes()
    source_data, target_data = json.loads(source), json.loads(target)
    if not isinstance(source_data, dict) or not isinstance(target_data, dict):
        raise ValueError('native dumps must be JSON objects')
    ios_nav, harmony_surface = diagnostic_surface or (None, None)
    source_navigation = None
    if approved_source_navigation:
        source_navigation = _approved_source_navigation(source_data, target_data, pair.get('target_observation'))
        ios_nav = source_navigation['identifier']
    source_view, source_nodes = collect_ios(source_data, navigation_identifier=ios_nav)
    if source_navigation and sum(node.label == ios_nav and any(r == 'navigation' for r, _ in node.context)
                                 for node in source_nodes) != 1:
        raise ValueError('approved source navigation title is not a unique visible source anchor')
    expected_bundle = (pair.get('target_observation') or {}).get('bundle')
    active_layer_only = expected_bundle is not None and diagnostic_surface is None
    confirmation = None
    if (native_confirmation_scope and schema_version == RELATIONSHIP_SCHEMA and active_layer_only
            and source_navigation is None and frame.get('ios_region_px') is None):
        scoped = _native_confirmation_scope(source_data.get('debug_description'), source_nodes, target_data,
                                            pair['target_observation'])
        if scoped:
            source_nodes, confirmation = scoped
    tab_context = (_mounted_tab_context(root, target_data, pair['target_observation'], tab_bar_id)
                   if native_tab_context else None)
    tab_path = tab_context['target_tree_path'] if tab_context else None
    if native_toggle_row_labels or occupied_tab_gaps or native_symbol_anchors:
        _window_contract().observe_state(target_data, pair.get('target_observation'))
    toggle_proof, unknown_toggle_frames = {}, set()
    if toggle_contract == TOGGLE_ROW_LABEL_CONTRACT:
        source_nodes, toggle_proof, unknown_toggle_frames = _source_toggle_frames(source_data, source_view, source_nodes)
    source_lines = source_data['debug_description'].splitlines() if native_composed_anchors else []
    source_images = _ios_image_labels(source_lines, source_nodes) if native_composed_anchors else {}
    button_ids = (_source_button_ids(source_data['debug_description'], source_navigation, source_nodes)
                  if unlabeled_button_geometry else {})
    observed_buttons = {identifier: [] for identifier in button_ids}
    picker_fields = (_approved_picker_fields(root, approved_form_picker_scope, pair)[0] if picker_child_labels else ())
    symbol_candidates = [] if native_symbol_anchors else None
    target_view, target_nodes = collect_harmony(target_data, native_control_roles=native_control_roles,
                                               surface_type=harmony_surface, native_search_hint=native_search_hint,
                                               expected_bundle=expected_bundle, active_layer_only=active_layer_only,
                                               native_composed_anchors=native_composed_anchors, named_source_images=source_images,
                                               native_toggle_row_labels=native_toggle_row_labels,
                                               picker_fields=frozenset(map(normalize, picker_fields)),
                                               observed_control_ids=observed_buttons if unlabeled_button_geometry else None,
                                               mounted_tab_path=tab_path,
                                               mounted_tab_icons=_mounted_tab_icon_labels(
                                                   source_data.get('debug_description'), source_nodes) if tab_context else None,
                                               native_symbol_candidates=symbol_candidates)
    if tab_context:
        bounds = tab_context['target_bounds']
        tabs = [node for node in target_nodes if node.role == 'button'
                and node.tree_path[:len(tab_path)] == tab_path]
        intact = {node for node in tabs if node.original_box == node.box and contains_box(bounds, node.box)
                  and _attributes_at_path(target_data, node.tree_path).get('clickable') == 'true'}
        clipped = set(tabs) - intact
        target_nodes = [node for node in target_nodes if node not in clipped and (
            not (node.drawing_identifier and node.tree_path[:len(tab_path)] == tab_path)
            or sum(node.tree_path[:len(parent.tree_path)] == parent.tree_path
                   and contains_box(parent.box, node.box) for parent in intact) == 1)]
    if native_composed_anchors:
        counts = Counter(node.key for node in source_nodes)
        source_groups = {(node.key, parts) for node in source_nodes
                         if counts[node.key] == 1 and (parts := _ios_composed_parts(source_lines, node))}
        target_nodes = [node for node in target_nodes if not node.composed_parts
                        or (node.key, tuple(map(normalize, node.composed_parts))) in source_groups]
    if source_view is None or target_view is None:
        raise ValueError('both native dumps must provide a valid viewport')
    width, height = source_view[2]-source_view[0], source_view[3]-source_view[1]
    png = None
    if frame.get('ios_region_px') is not None or harmony_rendered_image is not None or alignment is not None:
        png = checked_artifact(_project_file(root, baseline['png_path']), baseline['png_sha256'])
    region = _comparison_region(width, height, frame.get('ios_region_px'), png)
    projected_nodes = [project_nodes(source_nodes, source_view, width, height),
                       project_nodes(target_nodes, target_view, width, height)]
    source_nodes, target_nodes = ([node for node in nodes if in_region(node, region)] for nodes in projected_nodes)
    unnamed_buttons = None
    if unlabeled_button_geometry:
        identifiers_by_path = {source.tree_path: name for name, source in button_ids.items()}
        projected_buttons = {identifiers_by_path[node.tree_path]: node for node in projected_nodes[0]
                             if node.tree_path in identifiers_by_path}
        unnamed_buttons = _unlabeled_button_geometry(projected_buttons, observed_buttons, target_view,
                                                      region, width, height)
    picker_proof, picker_findings, picker_gap_source, picker_gap_target = None, [], {}, {}
    unmatched = [] if (repair_diagnostics is not None and active_layer_only) or native_symbol_anchors else None
    if approved_form_picker_scope is None:
        pairs, unresolved = match(source_nodes, target_nodes, native_presentation_matching=native_presentation_matching,
                                  mounted_tab_path=tab_path, unmatched=unmatched)
    else:
        picker_pairs, picker_unresolved, picker_findings, picker_proof, picker_gap_source, picker_gap_target = _form_picker_matches(
            root, approved_form_picker_scope, pair, source_data, target_data, source_nodes, target_nodes, source_navigation,
            button_rows=form_picker_button_rows, cell_spacing_view=source_view if form_picker_cell_spacing else None,
            target_spacing_view=target_view if picker_child_labels else None,
            region=region,
        )
        paired_source = {node for node, _ in picker_pairs} | picker_unresolved.keys()
        paired_target = {node for _, node in picker_pairs}
        pairs, unresolved = match([node for node in source_nodes if node not in paired_source],
                                  [node for node in target_nodes if node not in paired_target],
                                  native_presentation_matching=native_presentation_matching,
                                  mounted_tab_path=tab_path, unmatched=unmatched)
        pairs.extend(picker_pairs)
        unresolved.extend(picker_unresolved.values())
    symbol_matches = []
    if native_symbol_anchors:
        symbol_matches, resolved_symbols = _native_symbol_matches(
            source_data.get('debug_description'), unmatched,
            project_nodes(symbol_candidates, target_view, width, height), pairs, region)
        pairs.extend(symbol_matches)
        target_nodes.extend(node for _, node in symbol_matches)
        unmatched = [(index, node) for index, node in unmatched if index not in resolved_symbols]
    if unmatched and repair_diagnostics is not None:
        repair_diagnostics['locator_witnesses'] = _unmatched_identifier_witnesses(
            source_data.get('debug_description'), target_data, expected_bundle, unmatched, target_nodes, pairs,
            region, source_navigation=source_navigation)
        if native_symbol_anchors:
            remaining = {index: next_index for next_index, index in enumerate(
                index for index in range(len(unresolved)) if index not in resolved_symbols)}
            repair_diagnostics['locator_witnesses'] = {remaining[index]: proof for index, proof in
                                                       repair_diagnostics['locator_witnesses'].items()}
    if native_symbol_anchors:
        unresolved = [item for index, item in enumerate(unresolved) if index not in resolved_symbols]
    unresolved.extend(
        {'role': anchor.role, 'label': anchor.label, 'context': anchor.context, 'candidate_count': 1,
         'reason': 'ios_composite_switch_frame_unverified'}
        for anchor, _ in pairs if anchor.tree_path in unknown_toggle_frames
    )
    cross_presentation_overlaps = [] if audit_presentation_overlap else None
    suppressed_presentation_overlaps = []
    guard_cell_frame = schema_version == RELATIONSHIP_SCHEMA or diagnostic_surface is not None
    source_prefixes = (_leading_source_images(source_data['debug_description'].splitlines(), projected_nodes[0])
                       if rendered_text_contract == PREFIX_ICON_INK_CONTRACT else {})
    unknown_horizontal = [(source, target) for source, target in pairs
                          if guard_cell_frame and (source.shares_source_cell_frame or source in source_prefixes)]
    rendered_text = None
    if harmony_rendered_image is not None:
        resolved, measurements = {}, []
        if unknown_horizontal:
            images = (checked_image(png, source_view), checked_image(harmony_rendered_image, target_view))
            resolved, measurements = _rendered_text_pairs(
                unknown_horizontal, *projected_nodes, images, region, width, height,
                allow_short_ideographs=rendered_text_contract != RENDERED_TEXT_CONTRACT,
                source_prefixes=source_prefixes)
        rendered_text = {'contract': rendered_text_contract, 'ios_png_sha256': sha256(png),
                         'harmony_png_sha256': sha256(harmony_rendered_image), 'measurements': measurements}
        pairs = [resolved.get(source, (source, target)) for source, target in pairs]
        unknown_horizontal = [(source, target) for source, target in unknown_horizontal if source not in resolved]

    def covered_overlap(finding, first, second):
        proof = (_native_cover(first, second, target_data, target_view, width, height)
                 or _native_cover(second, first, target_data, target_view, width, height))
        if proof:
            suppressed_presentation_overlaps.append({
                **finding, **proof,
                'target_presentation_paths': [first.presentation, second.presentation],
                'target_boxes': [first.box, second.box],
            })
        return proof is not None

    spacing = None
    if gap_measurement:
        _window_contract().observe_state(target_data, pair['target_observation'])
        source_image = png
        if source_image is None and gap_image is not None:
            source_image = checked_artifact(_project_file(root, baseline['png_path']), baseline['png_sha256'])
        spacing = SpacingObservations(source_data, target_data, (source_view, target_view),
                                      (source_image, gap_image), sys.modules[__name__], expected_bundle,
                                      section_text=gap_measurement == GAP_MEASUREMENT_CONTRACT)
    findings = geometry([pair for pair in pairs if pair[0].tree_path not in unknown_toggle_frames],
                        width, GEOMETRY_TOLERANCE,
                        cross_presentation_overlaps=cross_presentation_overlaps,
                        covered_overlap=covered_overlap if respect_presentation else None,
                        horizontal_exclusions={source for source, _ in unknown_horizontal},
                        vertical_gap_source=picker_gap_source, vertical_gap_target=picker_gap_target,
                        occupied_tab_gaps=occupied_tab_gaps, spacing=spacing)
    findings.extend(picker_findings)
    alignment_report = None
    if alignment is not None:
        if row_gap_method not in (LEGACY_ROW_GAP, SINGLE_IDEOGRAPH_CONTRACT):
            raise ValueError('unsupported business row ink method')
        ref, tasks = alignment
        original_findings = list(findings)
        geometry_tasks = [row for row in tasks if row['kind'] in {'row_gap', 'navigation_title'}]
        findings, measured = apply_alignment(findings, geometry_tasks, source_data, target_data,
                                             (png, alignment_image), expected_bundle, sys.modules[__name__],
                                             region=region if frame.get('ios_region_px') else None,
                                             predicate=pair.get('target_observation'), row_gap_method=row_gap_method,
                                             navigation_action_gap_method=navigation_action_gap_method)
        alignment_report = {'plan': ref, 'measurements': measured, 'original_findings': original_findings,
                            'ios_png_sha256': sha256(png),
                            'harmony_png_sha256': sha256(alignment_image) if alignment_image else None}
        if row_gap_method != LEGACY_ROW_GAP and any(row['kind'] == 'row_gap' for row in geometry_tasks):
            alignment_report['row_gap_method'] = row_gap_method
        if navigation_action_gap_method is not None:
            alignment_report['navigation_action_gap_method'] = navigation_action_gap_method
    button_findings = unnamed_buttons['findings'] if unnamed_buttons is not None else ()
    unverified_button_names = unnamed_buttons is not None and bool(unnamed_buttons['measurements'])
    unverified_alignment = alignment_report is not None and any(
        row['status'] == 'UNRESOLVED' for row in alignment_report['measurements'])
    verdict = ('FAIL' if findings or button_findings else
               'UNRESOLVED' if unresolved or unknown_horizontal or unverified_button_names or unverified_alignment
               or not pairs else 'PASS')
    report = {
        'schema_version': schema_version, 'comparison_id': frame['comparison_id'], 'verdict': verdict,
        'ios_ui_sha256': sha256(source), 'harmony_ui_sha256': sha256(target),
        'ios_viewport': source_view, 'harmony_viewport': target_view,
        'geometry_units': 'normalized-ios-viewport-points', 'geometry_tolerance': GEOMETRY_TOLERANCE,
        'source_anchors': len(source_nodes), 'target_anchors': len(target_nodes), 'matched_anchors': len(pairs),
        'unresolved': unresolved, 'findings': findings,
    }
    if native_control_roles:
        report['native_control_roles'] = True
    if native_search_hint:
        report['native_search_hint'] = True
    if native_toggle_row_labels:
        report['native_toggle_row_labels'] = toggle_contract
    if occupied_tab_gaps:
        report['tab_gap_coverage'] = TAB_GAP_COVERAGE_CONTRACT
    if toggle_proof:
        report['native_toggle_row_geometry'] = [
            {**toggle_proof[source.tree_path[0]], 'target_toggle_path': target.tree_path}
            for source, target in pairs if source.tree_path and source.tree_path[0] in toggle_proof
        ]
    if native_presentation_matching:
        report['native_presentation_matching'] = True
    if native_composed_anchors:
        report['native_composed_anchors'] = {
            'text_groups': [{'label': source.label, 'ios_tree_line': source.tree_path[0],
                             'harmony_tree_path': target.tree_path, 'child_labels': target.composed_parts}
                            for source, target in pairs if target.composed_parts],
            'named_graphics': [{'label': source.label, 'ios_tree_line': source.tree_path[0],
                                'harmony_tree_path': target.tree_path, 'harmony_identifier': target.drawing_identifier}
                               for source, target in pairs if target.drawing_identifier and source.tree_path],
        }
    if unnamed_buttons is not None:
        report['unlabeled_button_geometry'] = unnamed_buttons
    if audit_presentation_overlap:
        report['cross_presentation_overlaps'] = cross_presentation_overlaps
    if audit_status_bar:
        report['navigation_control_ids'] = sorted(set(navigation_control_ids))
        report['navigation_status_bar'] = audit_navigation_status_bar(target_data, navigation_control_ids)
    if diagnostic_surface is not None:
        report['diagnostic_surface'] = {'ios_navigation_identifier': ios_nav,
                                        'harmony_surface_type': harmony_surface}
    if source_navigation is not None:
        report['source_navigation_scope'] = source_navigation
    if confirmation is not None:
        report['native_confirmation_scope'] = confirmation
    if picker_proof is not None:
        report['approved_form_picker_scope'] = picker_proof
        if picker_child_labels:
            picker_proof['child_labels'] = PICKER_CHILD_LABEL_CONTRACT
    if rendered_text is not None:
        report['rendered_text'] = rendered_text
    if alignment_report is not None:
        report['check3_alignment'] = alignment_report
    if spacing is not None and (observations := spacing.report()):
        report['native_gap_observations'] = {
            'contract': gap_measurement, **observations,
            'harmony_png_sha256': sha256(gap_image) if gap_image else None,
        }
    if tab_context is not None:
        tab_context['matched_symbols'] = [
            {'ios_tree_line': source.tree_path[0], 'harmony_tree_path': target.tree_path,
             'id': target.drawing_identifier}
            for source, target in pairs if source.tree_path and target.drawing_identifier
            and target.tree_path[:len(tab_path)] == tab_path
        ]
        report['native_tab_context'] = tab_context
    if native_symbol_anchors:
        report['native_symbol_anchors'] = {
            'contract': NATIVE_SYMBOL_CONTRACT,
            'matches': [{'ios_tree_line': source.tree_path[0], 'harmony_tree_path': target.tree_path,
                         'id': target.drawing_identifier} for source, target in symbol_matches],
        }
    if unknown_horizontal:
        report['unresolved_horizontal_text_alignment'] = [
            {'label': source.label, 'source_accessibility_frame': source.box, 'target_accessibility_frame': target.box,
             'reason': ('ios_static_text_includes_prefix_image' if source in source_prefixes
                        else 'ios_static_text_uses_collection_cell_frame')}
            for source, target in unknown_horizontal
        ]
    if audit_viewport:
        report['audit_viewport'] = True
        if audit_control_clipping:
            report['audit_control_clipping'] = True
        scoped_tree, _ = _harmony_scope(target_data)
        detected = [] if diagnostic_surface is not None else list(_visible_tab_surfaces(scoped_tree, tab_bar_id))
        viewport_target = projected_nodes[1]
        custom = []
        if tab_bar_id is not None:
            custom = [box for declared, box in detected if declared]
            if len(custom) > 1:
                raise ValueError('custom tab bar ID matches multiple visible controls')
            report['tab_bar_id'] = tab_bar_id
            report['custom_tab_bar_bounds'] = custom[0] if custom else None
        if active_layer_only or custom:
            _, audit_nodes = _viewport_nodes(
                target_data, native_control_roles=native_control_roles,
                custom_tab_bar_ids=(tab_bar_id,) if custom else (), native_search_hint=native_search_hint,
                expected_bundle=expected_bundle, native_toggle_row_labels=native_toggle_row_labels,
            )
            viewport_target = project_nodes(audit_nodes, target_view, width, height)
        if respect_presentation:
            report['respect_presentation'] = True
            if suppressed_presentation_overlaps:
                report['suppressed_presentation_overlaps'] = suppressed_presentation_overlaps
            effective = list(_visible_tab_surfaces(scoped_tree, tab_bar_id, respect_presentation=True))
            report['effective_tab_bar_bounds'] = [box for _, box in effective]
        else:
            effective = detected
        bars = [project_box(box, target_view, width, height) for _, box in effective]
        viewport_source = projected_nodes[0]
        if source_navigation is not None or confirmation is not None:
            _, unscoped_source = collect_ios(source_data)
            viewport_source = project_nodes(unscoped_source, source_view, width, height)
        report['viewport_findings'] = viewport_findings(viewport_source, viewport_target, region, bars,
                                                        audit_control_clipping=audit_control_clipping)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', required=True)
    parser.add_argument('--scope', required=True)
    parser.add_argument('--comparison-id', required=True)
    parser.add_argument('--harmony-tree', required=True)
    parser.add_argument('--out')
    parser.add_argument('--audit-viewport', action='store_true',
                        help='Diagnose absent, clipped or overlapping target viewport anchors')
    parser.add_argument('--native-control-roles', action='store_true',
                        help='Recognize UITest controls, explicit accessibility names and native Search placeholders')
    parser.add_argument('--tab-bar-id', help='Include a project-declared custom bottom bar in the viewport audit')
    parser.add_argument('--respect-presentation', action='store_true',
                        help='Exclude bottom bars and false control overlaps fully covered by a later native sheet or modal')
    parser.add_argument('--audit-presentation-overlap', action='store_true',
                        help='Record which new overlaps span distinct native sheets or modals')
    parser.add_argument('--audit-status-bar', action='store_true', help='Check foreground title controls against the status bar')
    parser.add_argument('--navigation-control-id', action='append', default=[],
                        help='Also audit this declared custom title or navigation control ID')
    parser.add_argument('--diagnostic-surface', nargs=2, metavar=('IOS_NAV_IDENTIFIER', 'HARMONY_SURFACE_TYPE'),
                        help='Inspect a known foreground layer. Output is diagnostic and cannot satisfy acceptance.')
    parser.add_argument('--approved-source-navigation', action='store_true',
                        help='Bind the approved active target modal to iOS navigation by title or shared control ID')
    parser.add_argument('--approved-form-pickers', action='store_true',
                        help='Compare approved compact form Picker rows against native Select or compound Button controls')
    parser.add_argument('--picker-child-labels', action='store_true',
                        help='Measure an unnamed approved Picker Button with one intact row of field and value text')
    parser.add_argument('--harmony-image', help='Replay isolated text geometry from a bound PNG or JPEG screenshot')
    parser.add_argument('--harmony-image-sha256', help='Digest of the captured HarmonyOS screenshot')
    parser.add_argument('--alignment-plan',
                        help='Spec-relative approved CHECK-3 supplement for the current comparison')
    ink_mode = parser.add_mutually_exclusive_group()
    ink_mode.add_argument('--short-ideograph-ink', action='store_true',
                          help='Also measure isolated two-ideograph labels from both original screenshots')
    ink_mode.add_argument('--prefix-icon-ink', action='store_true',
                          help='Measure isolated text ink when the native source frame includes a leading image')
    parser.add_argument('--native-composed-anchors', action='store_true',
                        help='Compare native combined text and annotated figures in the approved navigation surface')
    parser.add_argument('--unlabeled-button-geometry', action='store_true',
                        help='Measure same-ID native buttons with missing target names in the approved modal')
    parser.add_argument('--native-toggle-row-labels', action='store_true',
                        help='Bind a unique visible row Text to its unnamed native Toggle within the approved state')
    parser.add_argument('--occupied-tab-gaps', action='store_true',
                        help='Exclude a non-adjacent gap when a matched intervening tab fully occupies it on both sides')
    parser.add_argument('--native-tab-context', action='store_true',
                        help='Keep same-named toolbar and tab controls in separate verified native containers')
    parser.add_argument('--native-symbol-anchors', action='store_true',
                        help='Pair explicit native symbol IDs in the approved active layout')
    args = parser.parse_args(argv)
    try:
        root = Path(args.project_root).expanduser().resolve()
        scope = _read_object(_project_file(root, args.scope))
        if scope.get('schema_version') != 2:
            raise ValueError('an iOS schema-2 visual scope is required')
        selected = [(pair, frame) for pair in scope['pairs'] for frame in pair['comparisons']
                    if frame['comparison_id'] == args.comparison_id]
        if len(selected) != 1:
            raise ValueError('comparison ID must select one frozen frame')
        pair, frame = selected[0]
        if bool(args.harmony_image) != bool(args.harmony_image_sha256):
            raise ValueError('rendered text requires both HarmonyOS image and digest')
        harmony_image = (checked_artifact(_project_file(root, args.harmony_image), args.harmony_image_sha256)
                         if args.harmony_image else None)
        alignment = None
        if args.alignment_plan:
            from .ios_alignment import checked_plan, for_comparison, plan_pointer, validate_current_scope
            ref = plan_pointer(root, args.alignment_plan)
            plan = checked_plan(root, ref)
            validate_current_scope(root, scope, plan)
            if tasks := for_comparison(plan, pair, frame):
                alignment = (ref, tasks)
        if (args.approved_form_pickers or args.unlabeled_button_geometry or args.native_toggle_row_labels
                or args.occupied_tab_gaps or args.short_ideograph_ink or args.prefix_icon_ink
                or args.native_tab_context or args.native_symbol_anchors):
            from .ios_stage1_scope import build_scope_from_inventory
            if scope != build_scope_from_inventory(root, None):
                kind = ('toggle row labels' if args.native_toggle_row_labels else
                        'form Picker comparison' if args.approved_form_pickers else
                        'occupied tab gaps' if args.occupied_tab_gaps else
                        'rendered text geometry' if args.short_ideograph_ink or args.prefix_icon_ink else
                        'native symbol comparison' if args.native_symbol_anchors
                        else 'unlabeled button geometry')
                raise ValueError(f'{kind} requires the current approved scope')
        rendered_text_contract = RENDERED_TEXT_CONTRACT
        if args.prefix_icon_ink:
            rendered_text_contract = PREFIX_ICON_INK_CONTRACT
        elif args.short_ideograph_ink:
            rendered_text_contract = SHORT_IDEOGRAPH_INK_CONTRACT
        gap_measurement = GAP_MEASUREMENT_CONTRACT if (
            pair.get('target_observation') and args.native_control_roles and args.diagnostic_surface is None
            and frame.get('ios_region_px') is None) else None
        navigation_action_gap = NAVIGATION_ACTION_GAP if (
            alignment and gap_measurement and any(task['kind'] == 'navigation_title' for task in alignment[1])
        ) else None
        result = compare_relationships(root, pair, frame, _project_file(root, args.harmony_tree),
                                       audit_viewport=args.audit_viewport, native_control_roles=args.native_control_roles,
                                       diagnostic_surface=args.diagnostic_surface, tab_bar_id=args.tab_bar_id,
                                       respect_presentation=args.respect_presentation,
                                       audit_presentation_overlap=args.audit_presentation_overlap,
                                       audit_status_bar=args.audit_status_bar,
                                       navigation_control_ids=args.navigation_control_id,
                                       native_presentation_matching=True,
                                       approved_source_navigation=args.approved_source_navigation,
                                       approved_form_picker_scope=scope if args.approved_form_pickers else None,
                                       form_picker_button_rows=args.approved_form_pickers,
                                       form_picker_cell_spacing=args.approved_form_pickers,
                                       harmony_rendered_image=harmony_image,
                                       native_composed_anchors=args.native_composed_anchors,
                                       unlabeled_button_geometry=args.unlabeled_button_geometry,
                                       native_toggle_row_labels=args.native_toggle_row_labels,
                                       occupied_tab_gaps=args.occupied_tab_gaps,
                                       picker_child_labels=args.picker_child_labels,
                                       rendered_text_contract=rendered_text_contract,
                                       native_tab_context=args.native_tab_context,
                                       native_symbol_anchors=args.native_symbol_anchors,
                                       alignment=alignment, alignment_image=harmony_image,
                                       gap_measurement=gap_measurement, gap_image=harmony_image,
                                       navigation_action_gap_method=navigation_action_gap)
        raw = json_bytes(result)
        if args.out:
            output = _project_file(root, args.out)
            if output.exists():
                raise ValueError('relationship report already exists')
            atomic_write(output, raw)
        else:
            print(raw.decode('utf-8'), end='')
    except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError, struct.error, ImportError) as exc:
        print(f'ui_relationships tool_error: {exc}', file=sys.stderr)
        return 3
    return 0 if result['verdict'] == 'PASS' else 2
