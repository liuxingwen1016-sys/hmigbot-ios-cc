"""Pair complete control frames and check the shared window's bottom inset."""
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
import shlex

from .ios_alignment import read_ref
from .ios_ui_relationships import (
    GEOMETRY_TOLERANCE, XCUI_IDENTIFIER, XCUI_LABEL, XCUI_NODE, _attributes_at_path, _native_confirmation_scope,
    _ios_navigation_records,
    _source_tab_capsule, _window_contract, collect_harmony, collect_ios, contains_box, hdc_rect,
    normalize, project_box, rect,
)


BOTTOM_CHECKS = {'background_continuity', 'system_foreground_legibility', 'presentation_and_restore'}
BOTTOM_LOG_MARKER = 'hmigbot.check3.bottom_safe_area '
MAX_DISMISS_OBSERVATION_GAP_SECONDS = 30
NATIVE_CONTROL_IDENTITY = 'native-control-identity-v1'


def _apple_source(data):
    tabs = []
    viewport, nodes = collect_ios(data, native_tab_buttons=tabs)
    tab_lines = {line for line, _ in tabs}
    covers = []
    description = data.get('debug_description')
    lines = description.splitlines() if isinstance(description, str) else []
    capsule = _source_tab_capsule(data, viewport, tabs)
    for index, line in enumerate(lines):
        node = XCUI_NODE.match(line)
        if not node:
            continue
        box = rect(tuple(float(node[key]) for key in range(3, 7)))
        if box is None:
            continue
        if node['role'] in {'Sheet', 'Popover'}:
            covers.append((index, box))
        elif (capsule and index > capsule[0] and node['role'] == 'Other'
              and box[0] == viewport[0] and box[1] > viewport[1] and box[2:] == viewport[2:]
              and contains_box(box, capsule[1])):
            depth = len(node['indent'])
            for child in lines[index + 1:]:
                nested = XCUI_NODE.match(child)
                if not nested or len(nested['indent']) <= depth:
                    break
                if nested['role'] == 'NavigationBar':
                    covers.append((index, box))
                    break
    labels = [node for node in nodes if viewport and node.role == 'button'
              and node.tree_path and node.tree_path[0] not in tab_lines and contains_box(viewport, node.box)
              and not any(index > node.tree_path[0] and contains_box(box, node.box) for index, box in covers)]
    floating = capsule is not None and not any(index > capsule[0] and contains_box(box, capsule[1])
                                               for index, box in covers)
    return viewport, labels, floating


def source_layout(root, frame_index, *, identity_method=None):
    geometry = {}
    for cid, (pair, _) in frame_index.items():
        baseline = pair['baseline']
        raw = read_ref(root, {'path': baseline['ui_json_path'], 'sha256': baseline['ui_json_sha256']})
        data = json.loads(raw)
        viewport, buttons, tabs = _apple_source(data)
        identities = (_source_button_identity(data['debug_description'], buttons)
                      if buttons and identity_method == NATIVE_CONTROL_IDENTITY else {})
        geometry[cid] = {
            'viewport': list(viewport) if viewport else None,
            'buttons': [{'label': node.label, 'bounds_pt': list(node.box), 'tree_line': node.tree_path[0],
                         **({'identity': identities[node.tree_path[0]]} if node.tree_path[0] in identities else {})}
                        for node in buttons],
            'floating_tab': tabs,
        }
    return geometry


def _matching_source_originals(state, baseline):
    originals = {name: {'path': baseline[path], 'sha256': baseline[sha]}
                 for name, path, sha in (('image', 'png_path', 'png_sha256'), ('tree', 'ui_json_path', 'ui_json_sha256'))}
    if any(originals[key]['path'] != state['ios_originals'][key]['path']
           or originals[key]['sha256'].removeprefix('sha256:') != state['ios_originals'][key]['sha256']
           for key in originals):
        raise ValueError('approved iOS originals differ from the Spec state')
    return originals


def _form_box_insets(child, parent):
    return [round(value, 6) for value in
            (child[0] - parent[0], child[1] - parent[1], parent[2] - child[2], parent[3] - child[3])]


def _form_source_metrics(links, frames, comparison_id):
    metrics = {}
    for link in links:
        child, parent, after = link['id'], link['parent'], link.get('after')
        box, container = (frames[ident]['ios_box_pt'] for ident in (child, parent))
        if any(value < 0 for value in _form_box_insets(box, container)):
            raise ValueError(f'{comparison_id}/{child}: Form frame is outside its declared source container')
        row = {'id': child, 'parent': parent, 'insets_pt': _form_box_insets(box, container),
               'size_pt': [round(box[2]-box[0], 6), round(box[3]-box[1], 6)]}
        if after is not None:
            gap = round(box[1] - frames[after]['ios_box_pt'][3], 6)
            if gap < 0:
                raise ValueError(f'{comparison_id}/{child}: ordered Form source rows overlap')
            row.update(after=after, gap_after_pt=gap)
        metrics[child] = row
    return metrics


def bind_form_layout(root, frames, units):
    from .ios_rendered_text import checked_image

    result = {}
    for cid, (pair, frame) in frames.items():
        contract = units[pair['unit_id']].get('page_ui_contract', {})
        state = contract.get('form_layout_states', {}).get(pair['state_id'])
        if not state:
            continue
        if frame.get('ios_region_px') is not None or not pair.get('target_observation'):
            raise ValueError(f'{cid}: Form layout requires its approved full viewport')
        originals = _matching_source_originals(state, pair['baseline'])
        data = json.loads(read_ref(root, originals['tree']))
        viewport, _ = collect_ios(data)
        if viewport is None:
            raise ValueError(f'{cid}: Form source viewport is missing')
        image = checked_image(read_ref(root, originals['image']), viewport)
        width, height = viewport[2]-viewport[0], viewport[3]-viewport[1]
        description = data.get('debug_description', '')
        lines = description.splitlines()
        background = None
        if state.get('layer') == 'background':
            _, _, ends, windows, end = _ios_navigation_records(description)
            if len(windows) != 1:
                raise ValueError(f'{cid}: background Form requires one iOS main window')
            window = windows[0]
            window_range = range(window + 1, ends.get(window, end))
            modal_rows = [range(index, ends.get(index, index + 1)) for index in window_range
                          if (node := XCUI_NODE.match(lines[index])) and node['role'] in {'Popover', 'Sheet', 'Alert'}]
            if not modal_rows or any(row['origin'] != 'tree' for row in state['frames'] if row['role'] == 'form'):
                raise ValueError(f'{cid}: background Form needs a native iOS modal and page Form root')
            background = set(window_range).difference(*(set(span) for span in modal_rows))
        boxes = {}
        for row in state['frames']:
            if row['origin'] == 'tree':
                at = row['tree_line']
                parsed = XCUI_NODE.match(lines[at - 1]) if 1 <= at <= len(lines) else None
                if background is not None and at - 1 not in background:
                    raise ValueError(f"{cid}/{row['id']}: Form source anchor is outside its approved background layer")
                bounds = rect(tuple(float(parsed[key]) for key in range(3, 7))) if parsed else None
                if not bounds or not contains_box(viewport, bounds):
                    raise ValueError(f"{cid}/{row['id']}: Form source node lacks a complete native frame")
                box = project_box(bounds, viewport, width, height)
            else:
                bounds = row['image_box_px']
                if not contains_box((0, 0, image.width, image.height), bounds):
                    raise ValueError(f"{cid}/{row['id']}: Form frame is outside the original iOS image")
                box = project_box(bounds, (0, 0, image.width, image.height), width, height)
            boxes[row['id']] = {**row, 'ios_box_pt': box}
        result[cid] = {**state, 'spec': contract['spec'], 'frame_index': boxes, 'size_pt': [width, height],
                       'owner_unit': pair['unit_id']}
        if links := state.get('layout_links'):
            result[cid]['source_layout_metrics'] = _form_source_metrics(links, boxes, cid)
    return result


def assess_form_layout(state, review, tree, image, pair):
    from .visual_review_reuse import image_dimensions

    if not review:
        return {'status': 'UNRESOLVED', 'reason': 'signed Form appearance observation missing'}
    outlines = review.get('form_outlines', {})
    if (not isinstance(outlines, dict)
            or outlines.keys() - {ident for ident, row in state['frame_index'].items() if row['role'] == 'section'}
            or any(value not in {'PASS', 'FAIL', 'UNVERIFIED'} for value in outlines.values())):
        raise ValueError('Form outlines must match named approved sections')
    native = _window_contract()
    bundle = pair['target_observation']['bundle']
    window = native.focused_window(tree, bundle)
    records = native._visible_window_records(window, bundle, window['attributes'].get('hostWindowId'))
    layer = native._active_modal_index(records)
    scope = native._subtree(records, layer) if layer is not None else range(len(records))
    form_layer = state.get('layer', 'active')
    if form_layer == 'background':
        if layer is None:
            return {'status': 'UNRESOLVED', 'layer': form_layer, 'reason': 'approved background Form requires an active modal'}
        if not native.observe_state(tree, pair['target_observation'], include_active_layer=True)['active_layer']:
            return {'status': 'UNRESOLVED', 'layer': form_layer, 'reason': 'approved modal identity is missing'}
        modal_nodes = {index for start, node in enumerate(records)
                       if node['attributes'].get('type') in native.MODAL_TYPES
                       for index in native._subtree(records, start)}
        scope = [index for index in range(len(records)) if index not in modal_nodes]
    scoped_ids = {records[index]['attributes'].get('id') for index in scope}
    all_ids = {record['attributes'].get('id') for record in records}
    width, height = image_dimensions(image)
    rows = []
    projected = {}
    for ident, frame in state['frame_index'].items():
        nodes = [records[index]['attributes'] for index in scope if records[index]['attributes'].get('id') == ident]
        outline = outlines.get(ident, 'UNVERIFIED') if frame['role'] == 'section' else 'PASS'
        if len(nodes) != 1 or not (box := hdc_rect(nodes[0].get('bounds'))):
            if 'layer' in state and ident in all_ids and ident not in scoped_ids:
                rows.append({'id': ident, 'role': frame['role'], 'status': 'FAIL', 'reason': 'Form frame belongs to another layer'})
            else:
                rows.append({'id': ident, 'role': frame['role'], 'status': 'UNRESOLVED',
                             'reason': f'unique {form_layer} frame missing'})
            continue
        target = project_box(box, (0, 0, width, height), *state['size_pt'])
        projected[ident] = target
        delta = [round(a-b, 6) for a, b in zip(target, frame['ios_box_pt'])]
        size_delta = [round(delta[axis+2]-delta[axis], 6) for axis in (0, 1)]
        failed = (any(abs(value) > GEOMETRY_TOLERANCE for value in delta)
                  or any(abs(value) > GEOMETRY_TOLERANCE for value in size_delta)
                  or not contains_box((0, 0, width, height), box)
                  or box != hdc_rect(nodes[0].get('origBounds')) or outline == 'FAIL')
        status = 'FAIL' if failed else 'UNRESOLVED' if outline == 'UNVERIFIED' else 'PASS'
        rows.append({'id': ident, 'role': frame['role'], 'status': status, 'delta_edges_pt': delta,
                     'delta_size_pt': size_delta,
                     'ios_box_pt': frame['ios_box_pt'], 'harmony_box_px': box, 'outline': outline})
    for conditional in state.get('conditional_rows', {}).values():
        if not conditional['visible'] and conditional['id'] in scoped_ids:
            rows.append({'id': conditional['id'], 'role': 'row', 'status': 'FAIL',
                         'reason': 'conditional Form control remains visible in the approved absent state'})
    layout_metrics = []
    for metric in state.get('source_layout_metrics', {}).values():
        child, parent, after = metric['id'], metric['parent'], metric.get('after')
        if child not in projected or parent not in projected or after is not None and after not in projected:
            layout_metrics.append({'id': child, 'status': 'UNRESOLVED', 'reason': 'Form layout anchors missing'})
            continue
        box = projected[child]
        margins = _form_box_insets(box, projected[parent])
        deltas = [round(actual - source, 6) for actual, source in zip(margins, metric['insets_pt'])]
        row = {'id': child, 'parent': parent, 'delta_insets_pt': deltas}
        if after is not None:
            row['after'] = after
            row['delta_gap_after_pt'] = round(box[1] - projected[after][3] - metric['gap_after_pt'], 6)
            deltas = [*deltas, row['delta_gap_after_pt']]
        row['status'] = 'FAIL' if any(abs(value) > GEOMETRY_TOLERANCE for value in deltas) else 'PASS'
        layout_metrics.append(row)
    statuses = {row['status'] for row in rows}
    statuses.update(row['status'] for row in layout_metrics)
    return {'status': 'FAIL' if 'FAIL' in statuses else 'PASS' if statuses == {'PASS'} else 'UNRESOLVED',
            'tolerance_pt': GEOMETRY_TOLERANCE, 'frames': rows,
            **({'layout_metrics': layout_metrics} if layout_metrics else {}),
            **({'layer': form_layer} if 'layer' in state else {})}


def bind_safe_area(root, frames, units, window_owner, tab_tasks):
    """Bind the page Spec projection to all approved full-viewport pairs."""
    from .ios_rendered_text import checked_image

    states = {(pair['page_id'], pair['state_id']): pair for pair, _ in frames.values()}
    tabs = {entry['comparison_id']: task for task in tab_tasks for entry in task['comparison_bindings']}
    result = {}
    for cid, (pair, frame) in frames.items():
        binding = units[pair['unit_id']].get('page_ui_contract', {})
        state = binding.get('safe_area_states', {}).get(pair['state_id'])
        if (state is None or frame.get('ios_region_px') is not None or not pair.get('target_observation')
                or state['window_target']['unit_id'] != window_owner):
            raise ValueError(f'{cid}: safe area requires the approved full viewport and one shared window authority')
        originals = _matching_source_originals(state, pair['baseline'])
        data = json.loads(read_ref(root, originals['tree']))
        viewport, _, floating = _apple_source(data)
        if viewport is None:
            raise ValueError(f'{cid}: iOS native viewport is missing')
        checked_image(read_ref(root, originals['image']), viewport)
        tab = state['tab']
        has_tab = tab['visibility'] in {'interactive', 'background'}
        if floating != has_tab:
            raise ValueError(f'{cid}: safe area Tab visibility differs from the original iOS tree')
        if has_tab:
            buttons = []
            collect_ios(data, native_tab_buttons=buttons)
            _, capsule = _source_tab_capsule(data, viewport, buttons)
            if tuple(tab['ios_frame_pt']) != tuple(capsule):
                raise ValueError(f'{cid}: Tab frame differs from its full native iOS capsule')
        if tab['visibility'] == 'interactive':
            task = tabs.get(cid)
            if not task or set(task['tab_ids']) != set(tab['action_ids']):
                raise ValueError(f'{cid}: interactive Tab needs its approved real click obligation')
        restored = None
        if restore := state.get('restore_to'):
            restored = states.get((restore['page_id'], restore['state_id']))
            if not restored or not restored.get('target_observation'):
                raise ValueError(f'{cid}: missing approved restore predicate')
        result[cid] = {**state, 'spec': binding['spec'], 'source_viewport_pt': list(viewport),
                       'restore_predicate': restored['target_observation'] if restored else None}
    return result


def _source_button_identity(description, sources):
    lines = description.splitlines()
    identity = {}
    for node in sources:
        line = node.tree_path[0]
        button = XCUI_NODE.match(lines[line])
        if button['role'] == 'Button' and (mark := XCUI_IDENTIFIER.search(button['rest'])):
            identity[line] = ('shared_identifier', mark[1])
            continue
        nested = []
        for text in lines[line + 1:]:
            child = XCUI_NODE.match(text)
            if not child or len(child['indent']) <= len(button['indent']):
                break
            nested.append(child)
        icons = [image for image in nested if image['role'] == 'Image']
        labels = [normalize(found[1]) for item in nested if item['role'] == 'StaticText'
                  if (found := XCUI_LABEL.search(item['rest']))]
        if (not labels and len(icons) == 1 and any(role == 'navigation' for role, _ in node.context)
                and (mark := XCUI_IDENTIFIER.search(icons[0]['rest']))
                and (word := XCUI_LABEL.search(icons[0]['rest']))
                and normalize(word[1]) == normalize(node.label)):
            identity[line] = ('owned_symbol_identifier', mark[1])
        elif (len(labels) >= 2 and any(role == 'row' for role, _ in node.context)
              and ','.join(labels) == normalize(node.label)):
            identity[line] = ('native_list_row_text', tuple(sorted(labels)))
    counts = Counter(value for _, value in identity.values())
    return {line: match for line, match in identity.items() if counts[match[1]] == 1}


def _control_targets(records, native, popup_records):
    identities = defaultdict(list)
    for index, row in enumerate(records):
        attrs = row['attributes']
        if any(attrs.get(flag) not in ('true', True) for flag in ('visible', 'enabled', 'clickable')):
            continue
        layer = 'popup' if id(attrs) in popup_records else 'page'
        identifier = attrs.get('id')
        if attrs.get('type') == 'Button' and isinstance(identifier, str) and identifier:
            for method in ('shared_identifier', 'owned_symbol_identifier'):
                identities[layer, method, identifier].append(attrs)
        parent = row.get('direct_parent')
        if (attrs.get('type') not in {'Button', 'Row'} or parent is None
                or records[parent]['attributes'].get('type') != 'ListItem'):
            continue
        labels = tuple(sorted(
            normalize(child['text']) for child_index in native._subtree(records, index)
            if (child := records[child_index]['attributes']).get('type') == 'Text'
            and child.get('visible') in ('true', True) and normalize(child.get('text'))
        ))
        if labels:
            identities[layer, 'native_list_row_text', labels].append(attrs)
    return identities


def button_layout(source_data, target, predicate, tab_ids=(), *, identity_method=None):
    """Measure whole controls, including the presenting page behind a confirmed popup."""
    source_view, sources, _ = _apple_source(source_data)
    target_view, targets = collect_harmony(target, native_control_roles=True, expected_bundle=predicate['bundle'],
                                           custom_tab_bar_ids=tab_ids)
    if source_view is None or target_view is None or not isinstance(source_data.get('debug_description'), str):
        return {'status': 'UNRESOLVED', 'reason': 'native viewport unavailable', 'measurements': []}
    if not sources:
        return {'status': 'PASS', 'measurements': [], 'unresolved': []}
    _, all_apple_nodes = collect_ios(source_data)
    scoped = _native_confirmation_scope(source_data.get('debug_description'), all_apple_nodes, target, predicate)
    popup_lines = {node.tree_path[0] for node in scoped[0]} if scoped else set()
    popup_records = set()
    identities, mounted = {}, {}
    if scoped or identity_method == NATIVE_CONTROL_IDENTITY:
        native = _window_contract()
        bundle = predicate['bundle']
        window = native.focused_window(target, bundle)
        records = native._visible_window_records(window, bundle, window['attributes'].get('hostWindowId'))
        if scoped and (active := native._active_modal_index(records)) is not None:
            popup_records = {id(records[index]['attributes']) for index in native._subtree(records, active)}
        if identity_method == NATIVE_CONTROL_IDENTITY:
            identities = _source_button_identity(source_data['debug_description'], sources)
            mounted = _control_targets(records, native, popup_records)
    groups, observed = defaultdict(list), defaultdict(list)
    for node in sources:
        key = (normalize(node.label), 'popup' if node.tree_path[0] in popup_lines else 'page')
        groups[key].append(node)
    for node in targets:
        if node.role != 'button' or any(role == 'tabs' for role, _ in node.context):
            continue
        attrs = _attributes_at_path(target, node.tree_path)
        key = (normalize(node.label), 'popup' if id(attrs) in popup_records else 'page')
        observed[key].append(node)
    width, height = source_view[2] - source_view[0], source_view[3] - source_view[1]
    measurements, unresolved = [], []
    used = set()
    for (name, layer), rows in groups.items():
        matches = observed[name, layer]
        method = 'label'
        attrs = None
        if len(rows) == 1 and len(matches) == 1:
            attrs = _attributes_at_path(target, matches[0].tree_path)
            if identity_method == NATIVE_CONTROL_IDENTITY and attrs.get('type') != 'Button':
                attrs = None
        if attrs is None and len(rows) == 1 and (key := identities.get(rows[0].tree_path[0])):
            candidates = mounted.get((layer, *key), ())
            if len(candidates) == 1:
                attrs = candidates[0]
                method = key[0]
        if attrs is None or id(attrs) in used:
            reason = 'no unique label and button match in this layer' if identity_method is None else (
                'no unique mounted control with label, identifier, or list-row evidence in this layer'
            )
            unresolved.append({'label': rows[0].label, 'layer': layer, 'reason': reason})
            continue
        box = hdc_rect(attrs.get('bounds'))
        original = hdc_rect(attrs.get('origBounds'))
        if (identity_method == NATIVE_CONTROL_IDENTITY and box and original
                and max(abs(a - b) for a, b in zip(box, original)) <= 1):
            box = original
        if ((attrs.get('type') != 'Button' and method != 'native_list_row_text')
                or not box or box != original or not contains_box(target_view, box)):
            unresolved.append({'label': rows[0].label, 'layer': layer, 'reason': 'whole target Button frame unavailable'})
            continue
        if identity_method == NATIVE_CONTROL_IDENTITY:
            used.add(id(attrs))
        source = project_box(rows[0].box, source_view, width, height)
        left, top, right, bottom = project_box(box, target_view, width, height)
        delta = {'width': right - left - (source[2] - source[0]),
                 'height': bottom - top - (source[3] - source[1]),
                 'center_x': (left + right - source[0] - source[2]) / 2,
                 'center_y': (top + bottom - source[1] - source[3]) / 2}
        measurements.append({
            'label': rows[0].label, 'layer': layer, 'ios_pt': list(rows[0].box),
            'harmony_projected_pt': [left, top, right, bottom],
            'delta_pt': {field: round(value, 6) for field, value in delta.items()},
            'status': 'FAIL' if any(abs(value) > GEOMETRY_TOLERANCE for value in delta.values()) else 'PASS',
            **({'identity': method} if identity_method == NATIVE_CONTROL_IDENTITY else {}),
        })
    status = 'FAIL' if any(row['status'] == 'FAIL' for row in measurements) else 'UNRESOLVED' if unresolved else 'PASS'
    return {'status': status, 'tolerance_pt': GEOMETRY_TOLERANCE,
            'measurements': measurements, 'unresolved': unresolved}


def bottom_safe_area(root, review, tree, images, pair, observed, identity, *, expected_fullscreen=None):
    from .ios_stage1_visual_gate import _checked_json, _checked_ref
    from .ios_ui_dispatch import digest
    from .ios_visual_standard import _box, _checks
    from .visual_review_reuse import image_dimensions

    if not review or identity is None:
        return {'status': 'UNRESOLVED', 'reason': 'signed bottom-window observation missing'}
    probe = _checked_json(root, review['harmony_probe'])
    hap, device, run = identity
    bindings = {
        'contract': 'native-bottom-safe-area-v1', 'hap_sha256': hap, 'device_id': device,
        'capture_run_id': run, 'comparison_id': observed['comparison_id'],
        'harmony_tree_sha256': digest(observed['harmony_xml']['sha256']),
        'harmony_png_sha256': digest(observed['harmony_png']['sha256']),
        'method': 'window.getWindowAvoidArea(TYPE_NAVIGATION_INDICATOR)',
    }
    if any(probe.get(field) != value for field, value in bindings.items()):
        raise ValueError('bottom inset observation differs from the current signed frame')
    _, log = _checked_ref(root, probe['log'])
    raw_inset = read_bottom_log(log, run, pair['target_observation']['bundle'], observed['comparison_id'])
    width, height = image_dimensions(images['harmony'])
    source_resolution = image_dimensions(images['ios'])
    source = _box(review['ios_band_px'], source_resolution, 'source bottom region')
    if source[3] != source_resolution[1] or source[1] < source[3] * 0.85:
        raise ValueError('source bottom region does not cover the physical screen edge')
    inset = probe.get('inset_px')
    if (probe.get('display_px') != raw_inset.get('display_px') or inset != raw_inset.get('inset_px')
            or probe.get('display_px') != [width, height] or type(inset) is not int or not 0 <= inset <= 0.15 * height
            or review.get('harmony_band_px') != [0, height - inset, width, height]):
        raise ValueError('bottom inset does not bind the target screen and navigation-avoid area')
    expected = review['protected_control_ids']
    if not isinstance(expected, list) or len(set(expected)) != len(expected):
        raise ValueError('bottom inset controls must be unique named controls')
    native = _window_contract()
    bundle = pair['target_observation']['bundle']
    window = native.focused_window(tree, bundle)
    records = native._visible_window_records(window, bundle, window['attributes'].get('hostWindowId'))
    active = native._active_modal_index(records)
    scoped = native._subtree(records, active) if active is not None else range(len(records))
    matches = {ident: [records[index]['attributes'] for index in scoped
                       if records[index]['attributes'].get('id') == ident] for ident in expected}
    clipped, missing = [], []
    for ident, nodes in matches.items():
        if len(nodes) != 1 or not (visible := hdc_rect(nodes[0].get('bounds'))):
            missing.append(ident)
        elif visible[3] > height - inset or visible != hdc_rect(nodes[0].get('origBounds')):
            clipped.append(ident)
    status = _checks(review['checks'], BOTTOM_CHECKS)
    layout = {}
    if expected_fullscreen is not None:
        actual = raw_inset.get('window_layout_fullscreen')
        layout = {
            'window_layout_fullscreen': actual,
            'window_mode_status': ('UNRESOLVED' if type(actual) is not bool else
                                   'PASS' if actual is expected_fullscreen else 'FAIL'),
        }
        if layout['window_mode_status'] == 'FAIL':
            status = 'FAIL'
        elif layout['window_mode_status'] == 'UNRESOLVED' and status == 'PASS':
            status = 'UNRESOLVED'
    if clipped:
        status = 'FAIL'
    elif missing and status == 'PASS':
        status = 'UNRESOLVED'
    return {'status': status, 'target_inset_px': inset, 'clipped_controls': clipped,
            'missing_controls': missing, 'probe': review['harmony_probe'], **layout}


def _safe_area_restore(root, state, witness, observed, identity, dismissed_layer, records):
    from .ios_stage1_visual_gate import _checked_json
    from .ios_ui_dispatch import digest, sha256

    expected = state['restore_predicate']
    if expected is None:
        return 'PASS'
    if not witness:
        return 'UNRESOLVED'
    proof = _checked_json(root, witness)
    hap, device, run = identity
    bound = {'hap_sha256': hap, 'device_id': device, 'capture_run_id': run,
             'comparison_id': observed['comparison_id'], 'open_tree_sha256': digest(observed['harmony_xml']['sha256'])}
    if any(proof.get(key) != value for key, value in bound.items()):
        raise ValueError('safe area restore witness belongs to another signed state')
    command = _checked_json(root, proof['command'])
    argv = command['argv']
    if (not isinstance(argv, list) or len(argv) < 5 or Path(argv[0]).name != 'hdc'
            or argv[1:4] != ['-t', device, 'shell'] or command.get('status') != 'TERMINAL'
            or command.get('exit_code') != 0 or command.get('stdout', '').strip() != 'No Error'
            or command.get('stderr', '').strip()
            or sha256(command['stdout'].encode()) != digest(command.get('stdout_sha256'))):
        raise ValueError('safe area dismissal needs a successful native action on the signed device')
    action = shlex.split(argv[4]) if len(argv) == 5 else argv[4:]
    if action != ['uitest', 'uiInput', 'keyEvent', 'Back']:
        selector = proof.get('dismiss_control_id')
        matches = [records[i]['attributes'] for i in _window_contract()._subtree(records, dismissed_layer)
                   if records[i]['attributes'].get('id') == selector
                   and records[i]['attributes'].get('clickable') == 'true'] if isinstance(selector, str) else []
        box = hdc_rect(matches[0].get('bounds')) if len(matches) == 1 else None
        if (not box or len(action) != 5 or action[:3] != ['uitest', 'uiInput', 'click']
                or any(not re.fullmatch(r'\d+', coordinate) for coordinate in action[3:])):
            raise ValueError('safe area dismissal must use Back or a unique native modal control')
        x, y = map(int, action[3:])
        if not (box[0] <= x < box[2] and box[1] <= y < box[3]):
            raise ValueError('native dismissal action missed its declared control')
    times = tuple(datetime.fromisoformat(value.removesuffix('Z') + '+00:00' if value.endswith('Z') else value)
                  for value in (
        proof['open_observed_at'], command['started_at'], command['ended_at'], proof['closed_observed_at'],
    ))
    if any(timestamp.tzinfo is None for timestamp in times) or tuple(sorted(times)) != times:
        raise ValueError('safe area dismissal is not between its open and closed captures')
    opened, started, ended, closed_at = times
    gaps = ((started - opened).total_seconds(), (closed_at - ended).total_seconds())
    if max(gaps) > MAX_DISMISS_OBSERVATION_GAP_SECONDS:
        return 'UNRESOLVED'
    closed_tree = _checked_json(root, proof['closed_tree'])
    native = _window_contract()
    try:
        closed = native.observe_state(closed_tree, expected, include_active_layer=True)
    except ValueError:
        return 'FAIL'
    window = native.focused_window(closed_tree, expected['bundle'])
    closed_records = native._visible_window_records(window, expected['bundle'], window['attributes'].get('hostWindowId'))
    if native._active_modal_index(closed_records) is not None:
        return 'FAIL'
    return 'PASS' if closed else 'UNRESOLVED'


def assess_safe_area(root, state, review, tree, images, pair, observed, identity, tab_results):
    """Check window, active layer, full Tab and restoration on the installed frame."""
    from .visual_review_reuse import image_dimensions

    if identity is None or not review or not review.get('bottom_safe_area'):
        return {'status': 'UNRESOLVED', 'reason': 'signed full-viewport safe area observation missing'}
    snap = review['bottom_safe_area']
    if set(snap['protected_control_ids']) != set(state['foreground']['protected_controls']):
        raise ValueError('safe area protected controls differ from the approved Spec state')
    bottom = bottom_safe_area(root, snap, tree, images, pair, observed, identity,
                              expected_fullscreen=state['mode'] == 'window_fullscreen')
    width, height = image_dimensions(images['harmony'])
    native = _window_contract()
    bundle = pair['target_observation']['bundle']
    window = native.focused_window(tree, bundle)
    records = native._visible_window_records(window, bundle, window['attributes'].get('hostWindowId'))
    layer = native._active_modal_index(records)
    active = native._subtree(records, layer) if layer is not None else range(len(records))
    actual_layer = 'modal' if layer is not None else 'page'
    statuses = {**snap['checks'],
                'foreground_unobscured': ('FAIL' if bottom['clipped_controls'] else
                                          'UNRESOLVED' if bottom['missing_controls'] else 'PASS'),
                'active_layer': 'PASS' if actual_layer == state['layer'] else 'FAIL'}
    for key, group in (('background', range(len(records))), ('foreground', active)):
        count = sum(records[index]['attributes'].get('id') == state[key]['id'] for index in group)
        statuses[f'{key}_layer_present'] = 'PASS' if count == 1 else 'UNRESOLVED'
    tab = state['tab']
    if tab['visibility'] in {'interactive', 'background'}:
        group = active if tab['visibility'] == 'interactive' else range(len(records))
        indexed = defaultdict(list)
        for index in group:
            attrs = records[index]['attributes']
            indexed[attrs.get('id')].append(attrs)
        boxes = {}
        for name in (tab['capsule_id'], *tab['action_ids']):
            choices = indexed[name]
            if len(choices) != 1:
                continue
            attrs, = choices
            box = hdc_rect(attrs.get('bounds'))
            if box and box == hdc_rect(attrs.get('origBounds')):
                boxes[name] = box
        capsule = boxes.get(tab['capsule_id'])
        if capsule is None or not all(name in boxes for name in tab['action_ids']):
            statuses['tab_frame_and_touch'] = 'UNRESOLVED'
        else:
            viewport = state['source_viewport_pt']
            projected = project_box(capsule, (0, 0, width, height), viewport[2]-viewport[0], viewport[3]-viewport[1])
            source = project_box(tab['ios_frame_pt'], viewport, viewport[2]-viewport[0], viewport[3]-viewport[1])
            intact = all(contains_box(capsule, boxes[name]) and boxes[name][3] <= height-bottom['target_inset_px']
                         for name in tab['action_ids'])
            if not intact or any(abs(a-b) > GEOMETRY_TOLERANCE for a, b in zip(projected, source)):
                statuses['tab_frame_and_touch'] = 'FAIL'
            elif tab['visibility'] == 'interactive' and not any(row.get('runtime') for row in tab_results):
                statuses['tab_frame_and_touch'] = 'UNRESOLVED'
            else:
                statuses['tab_frame_and_touch'] = 'PASS'
    statuses['restore_target'] = (_safe_area_restore(root, state, observed.get('safe_area_restore'), observed, identity,
                                                     layer, records)
                                  if state['layer'] == actual_layer else 'FAIL')
    values = set(statuses.values()) | {bottom['status']}
    return {'status': 'FAIL' if 'FAIL' in values else 'PASS' if values == {'PASS'} else 'UNRESOLVED',
            'checks': statuses, 'bottom': bottom, 'tab_visibility': tab['visibility'],
            'geometry_tolerance_pt': GEOMETRY_TOLERANCE}


def read_bottom_log(raw, run, bundle, comparison):
    results = {}
    for line in raw.decode().splitlines():
        _, found, payload = line.partition(BOTTOM_LOG_MARKER)
        if not found:
            continue
        row = json.loads(payload)
        if (row.get('capture_run_id'), row.get('bundle'), row.get('comparison_id')) == (run, bundle, comparison):
            key = json.dumps([row.get('display_px'), row.get('inset_px'), row.get('window_layout_fullscreen')],
                             sort_keys=True)
            results[key] = row
    if len(results) != 1:
        raise ValueError('bottom safe area requires one consistent native window log for this frame')
    return next(iter(results.values()))
