"""Conservative glyph spacing of approved label/value rows."""
from __future__ import annotations

import math
import re

from .ios_rendered_text import _contrast_mask, checked_image

CONTRACT = 'same-business-row-ink-v1'
SINGLE_IDEOGRAPH_CONTRACT = 'same-business-row-ink-v2'
NAVIGATION_ACTION_GAP = 'visible-title-to-native-action-v1'
CONTRASTS = (45, 55, 65)
_IDEOGRAPH = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff]')


def _one(values, description):
    matches = list(values)
    if len(matches) != 1:
        raise ValueError(f'expected one {description}; observed {len(matches)}')
    return matches[0]


def _parent(lines, index, regex):
    current = regex.match(lines[index])
    for line in range(index-1, -1, -1):
        match = regex.match(lines[line])
        if match and len(match['indent']) < len(current['indent']):
            return line, match['role']
    raise ValueError('native text has no parent')


def _walk(node, path=()):
    yield path, node.get('attributes', {})
    for index, child in enumerate(node.get('children', [])):
        yield from _walk(child, (*path, index))


def _tight(image, box, view, contrast, geometry, *, single_ideograph=False, companion_height=None):
    frame = geometry.project_box(box, view, image.width, image.height)
    x0, y0, x1, y1 = (fn(value) for fn, value in zip((math.ceil, math.ceil, math.floor, math.floor), frame))
    if not (0 <= x0 < x1 <= image.width and 0 <= y0 < y1 <= image.height and
            (x1-x0)*(y1-y0) <= 700_000):
        raise ValueError('text crop is outside its original viewport')
    crop = (x0, y0, x1, y1)
    mask = _contrast_mask(image.crop(crop), contrast=contrast)
    box = mask.getbbox() if mask is not None else None
    if not box or not (0 < box[0] < box[2] < mask.width and 0 < box[1] < box[3] < mask.height):
        raise ValueError('glyph is missing, clipped, or touches its crop boundary')
    focus = mask.crop(box)
    if not .06 < focus.histogram()[255] / (focus.width*focus.height) < .76:
        raise ValueError('glyph density does not establish an isolated line')
    empty = [focus.crop((0, y, focus.width, y+1)).getbbox() is None for y in range(focus.height)]
    if any(all(empty[y:y+3]) for y in range(len(empty)-2)):
        # A single native ideograph cannot wrap between characters. Its disconnected
        # strokes still have to fit one near-square character at the row's text height.
        if (not single_ideograph or companion_height is None
                or not .65 <= (focus.width / focus.height) <= 1.35
                or not .70 <= (focus.height / companion_height) <= 1.25
                or (b'\x01' * (focus.height // 5 + 1) in bytes(empty))):
            raise ValueError('more than one text line may be present')
    return crop, (box[0]+x0, box[1]+y0, box[2]+x0, box[3]+y0)


def _nodes(source, target, bundle, geometry, labels, predicate):
    lines = source['debug_description'].splitlines()
    win_api = geometry._window_contract()
    window = win_api.focused_window(target, bundle)
    records = win_api._visible_window_records(window, bundle, window['attributes'].get('hostWindowId'))
    active = win_api._active_modal_index(records)
    navigation = None
    if active is not None:
        if predicate is None:
            raise ValueError('modal row requires an approved predicate and active iOS navigation')
        navigation = geometry._approved_source_navigation(source, target, predicate, allow_observed_modal_title=True)
    elif any((match := geometry.XCUI_NODE.match(line)) and match['role'] in {'Sheet', 'Alert', 'Dialog'}
             for line in lines):
        raise ValueError('iOS has an independently presented layer')
    ios_view, nodes = geometry.collect_ios(source, navigation_identifier=navigation['identifier'] if navigation else None)
    active_ids = {id(attrs) for attrs in win_api.active_layout_attributes(target, bundle)}
    tree = dict(_walk(target))
    left, right = [
        _one((node for node in nodes if node.role == 'text' and node.label == value and node.tree_path
              and not node.shares_source_cell_frame), f'iOS text {value}') for value in labels
    ]
    pairs = [
        _one(((path, attrs) for path, attrs in tree.items() if id(attrs) in active_ids
              and attrs.get('type') == 'Text' and attrs.get('text') == value), f'active HarmonyOS text {value}')
        for value in labels
    ]
    parents = [_parent(lines, node.tree_path[0], geometry.XCUI_NODE) for node in (left, right)]
    if parents[0] != parents[1]:
        value_parent, role = parents[1]
        if (role != 'Button' or f"label: '{', '.join(labels)}'" not in lines[value_parent]
                or _parent(lines, value_parent, geometry.XCUI_NODE) != parents[0]):
            raise ValueError('iOS label/value do not belong to one native row')
    first, second = (pair[0][:-1] for pair in pairs)
    if first != second or tree[first].get('type') != 'Row':
        raise ValueError('HarmonyOS label/value do not belong to one visible Row')
    bounds = []
    for _, attrs in pairs:
        box = geometry.hdc_rect(attrs.get('bounds'))
        if not box or box != geometry.hdc_rect(attrs.get('origBounds')):
            raise ValueError('HarmonyOS native frame is cropped or lacks original bounds')
        bounds.append(box)
    harmony_view, _ = geometry.collect_harmony(target, expected_bundle=bundle)
    for side, view in (((left.box, right.box), ios_view), (bounds, harmony_view)):
        if not all(geometry.contains_box(view, box) for box in side) or side[0][2] > side[1][0]:
            raise ValueError('label/value native frames are clipped or overlap')
    return (ios_view, harmony_view), ((left.box, right.box), bounds), {
        'ios_tree_lines': [left.tree_path[0]+1, right.tree_path[0]+1],
        'ios_row_parent_lines': [line+1 for line, _ in parents],
        'harmony_tree_paths': [path for path, _ in pairs],
        'harmony_row_path': first,
        **({'active_navigation': navigation} if navigation else {}),
    }


def measure(source, target, images, bundle, labels, geometry, predicate=None, *,
            method=SINGLE_IDEOGRAPH_CONTRACT):
    if method not in (CONTRACT, SINGLE_IDEOGRAPH_CONTRACT):
        raise ValueError('unsupported business row ink method')
    views, bounds, bindings = _nodes(source, target, bundle, geometry, labels, predicate)
    pictures = [checked_image(raw, view) for raw, view in zip(images, views)]
    width, height = views[0][2]-views[0][0], views[0][3]-views[0][1]
    candidates, proof = {}, None
    for threshold in CONTRASTS:
        distances, samples = [], []
        for picture, view, boxes in zip(pictures, views, bounds):
            single = [method == SINGLE_IDEOGRAPH_CONTRACT and _IDEOGRAPH.fullmatch(label) is not None
                      for label in labels]
            # Measure the multi-character companion first. Two isolated single-character
            # labels retain the original guard because neither can witness the line height.
            first = 1 if single == [True, False] else 0
            glyphs = [None, None]
            companion_height = None
            for index in (first, 1-first):
                crop, pixels = _tight(picture, boxes[index], view, threshold, geometry,
                                      single_ideograph=single[index], companion_height=companion_height)
                points = geometry.project_box(pixels, (0, 0, picture.width, picture.height), width, height)
                glyphs[index] = {'crop_px': crop, 'ink_px': pixels, 'ink_pt': points}
                if not single[index]:
                    companion_height = pixels[3] - pixels[1]
            left, right = [glyph['ink_pt'] for glyph in glyphs]
            gap = right[0] - left[2]
            if gap < 0 or geometry.overlap(left, right, 1) <= geometry.GEOMETRY_TOLERANCE:
                raise ValueError('visible glyphs are not one ordered text line')
            distances.append(gap)
            samples.append(glyphs)
        candidates[str(threshold)] = round(distances[1]-distances[0], 6)
        if threshold == 55:
            proof = {'gaps_pt': distances, 'glyphs': samples}
    acceptance = {abs(value) > geometry.GEOMETRY_TOLERANCE for value in candidates.values()}
    if len(acceptance) != 1:
        raise ValueError('ink estimate changes side of the unchanged tolerance')
    source_gap = bounds[0][1][0]-bounds[0][0][2]
    target_gap = (bounds[1][1][0]-bounds[1][0][2])*width/(views[1][2]-views[1][0])
    return {'status': 'FAIL' if True in acceptance else 'PASS', 'delta_pt': candidates['55'],
            'original_box_delta_pt': round(target_gap-source_gap, 3),
            'contrast_sweep_pt': candidates, 'proof': {**bindings, **proof}}


def _navigation_action_frames(label, text, path, nodes, lines, tree, active, views, geometry):
    nav_line, _ = _parent(lines, text.tree_path[0], geometry.XCUI_NODE)

    def in_navigation(node):
        if node.role != 'button' or node.label != label or not node.tree_path:
            return False
        line = node.tree_path[0]
        while line > nav_line:
            line, role = _parent(lines, line, geometry.XCUI_NODE)
            if role == 'NavigationBar':
                return line == nav_line
        return False

    source_action = _one((node for node in nodes if in_navigation(node)), 'iOS navigation action')
    target_path, attrs = _one(((p, a) for p, a in tree.items() if p[:len(path)-1] == path[:-1]
                               and id(a) in active and a.get('type') == 'Button' and a.get('text') == label
                               and a.get('clickable') == 'true'), 'active HarmonyOS navigation action')
    target_box = geometry.hdc_rect(attrs.get('bounds'))
    if (not target_box or target_box != geometry.hdc_rect(attrs.get('origBounds'))
            or not geometry.contains_box(views[0], source_action.box)
            or not geometry.contains_box(views[1], target_box)):
        raise ValueError('navigation action has no complete native frame')
    width, height = views[0][2]-views[0][0], views[0][3]-views[0][1]
    boxes = [geometry.project_box(box, view, width, height)
             for box, view in zip((source_action.box, target_box), views)]
    return boxes, {'ios_tree_line': source_action.tree_path[0]+1, 'harmony_tree_path': target_path,
                   'action_boxes_pt': boxes}


def measure_title(source, target, images, bundle, title, geometry, *, action_findings=()):
    ios_view, nodes = geometry.collect_ios(source)
    harmony_view, _ = geometry.collect_harmony(target, expected_bundle=bundle)
    lines = source['debug_description'].splitlines()
    if any((match := geometry.XCUI_NODE.match(line)) and match['role'] in {'Sheet', 'Alert', 'Dialog'}
           for line in lines):
        raise ValueError('iOS has an independently presented layer')
    text = _one((n for n in nodes if n.label == title and n.role == 'text' and n.tree_path
                 and _parent(lines, n.tree_path[0], geometry.XCUI_NODE)[1] == 'NavigationBar'), 'iOS navigation title')
    active = {id(attrs) for attrs in geometry._window_contract().active_layout_attributes(target, bundle)}
    tree = dict(_walk(target))
    path, attrs = _one(((path, attrs) for path, attrs in tree.items() if id(attrs) in active
                        and attrs.get('type') == 'Text' and attrs.get('text') == title
                        and tree.get(path[:-1], {}).get('type') == 'TitleBar'), 'active HarmonyOS title')
    box = geometry.hdc_rect(attrs.get('bounds'))
    if not box or box != geometry.hdc_rect(attrs.get('origBounds')):
        raise ValueError('navigation title is clipped or lacks original bounds')
    width, height = ios_view[2]-ios_view[0], ios_view[3]-ios_view[1]
    if abs((text.box[0]+text.box[2])/2 - ios_view[0] - width/2) > geometry.GEOMETRY_TOLERANCE:
        raise ValueError('source navigation title is not centered in the native viewport')
    ranges, selected, glyph_sweep = {}, None, {}
    views = (ios_view, harmony_view)
    pictures = [checked_image(raw, view) for raw, view in zip(images, views)]
    for cutoff in CONTRASTS:
        proof = []
        for image, view, bounds in zip(pictures, views, (text.box, box)):
            crop, pixels = _tight(image, bounds, view, cutoff, geometry)
            points = geometry.project_box(pixels, (0, 0, image.width, image.height), width, height)
            proof.append({'crop_px': crop, 'ink_px': pixels, 'ink_pt': points, 'center_pt': (points[0]+points[2])/2})
        if abs(proof[0]['center_pt']-width/2) > geometry.GEOMETRY_TOLERANCE:
            raise ValueError('source visible title is not centered')
        ranges[str(cutoff)] = round(abs(proof[1]['center_pt']-proof[0]['center_pt']), 6)
        glyph_sweep[str(cutoff)] = [entry['ink_pt'] for entry in proof]
        if cutoff == 55:
            selected = proof
    outcome = {value > geometry.GEOMETRY_TOLERANCE for value in ranges.values()}
    if len(outcome) != 1:
        raise ValueError('title ink is ambiguous around the unchanged tolerance')
    result = {'status': 'FAIL' if True in outcome else 'PASS', 'delta_pt': ranges['55'],
              'contrast_sweep_pt': ranges, 'proof': {'ios_tree_line': text.tree_path[0]+1,
                                                    'harmony_tree_path': path, 'glyphs': selected}}
    action_gaps = []
    for index, finding in action_findings:
        labels = finding['labels']
        right = labels[0] == title
        label = labels[1] if right else labels[0]
        witness = {'original_index': index, 'labels': labels, 'original_box_delta_pt': finding['delta']}
        try:
            actions, proof = _navigation_action_frames(label, text, path, nodes, lines, tree, active, views, geometry)
            text_boxes = [geometry.project_box(bound, view, width, height)
                          for bound, view in zip((text.box, box), views)]
            def gap(button, outline):
                return button[0] - outline[2] if right else outline[0] - button[2]

            native_gaps = [gap(button, layout) for button, layout in zip(actions, text_boxes)]
            if round(native_gaps[1] - native_gaps[0], 3) != finding['delta']:
                raise ValueError('original gap uses different native frames')
            measured = {cutoff: [gap(button, ink) for button, ink in zip(actions, bounds)]
                        for cutoff, bounds in glyph_sweep.items()}
            sweep = {cutoff: round(gaps[1]-gaps[0], 6) for cutoff, gaps in measured.items()}
            checks = {abs(value) > geometry.GEOMETRY_TOLERANCE for value in sweep.values()}
            if len(checks) != 1:
                raise ValueError('title-to-action spacing is ambiguous around the unchanged tolerance')
            status = 'FAIL' if True in checks else 'PASS'
            witness.update(status=status, delta_pt=sweep['55'], gaps_pt=measured['55'],
                           contrast_sweep_pt=sweep, proof=proof)
        except (KeyError, TypeError, ValueError) as exc:
            witness.update(status='UNRESOLVED', reason=str(exc))
        action_gaps.append(witness)
    if action_gaps:
        result['navigation_action_gaps'] = action_gaps
    return result


def apply(findings, tasks, source, target, images, bundle, geometry, region=None, predicate=None, *,
          row_gap_method=SINGLE_IDEOGRAPH_CONTRACT, navigation_action_gap_method=None):
    original = list(findings)
    index_to_replacement = {}
    extra = []
    measurements = []
    for task in tasks:
        title = task['kind'] == 'navigation_title'
        labels = [task['title']] if title else task['labels']
        code = 'horizontal_edge_drift' if title else 'gap_changed'
        indices = [index for index, finding in enumerate(original) if
                   finding.get('code') == code and (title or finding.get('axis') == 0)
                   and finding.get('labels') == labels]
        try:
            if not all(images):
                raise ValueError('both original screenshots are required')
            if len(indices) > 1:
                raise ValueError('more than one original horizontal finding names this row')
            action_findings = [(index, row) for index, row in enumerate(original)
                               if row.get('code') == 'gap_changed' and row.get('axis') == 0
                               and len(row.get('labels', ())) == 2 and row['labels'].count(labels[0]) == 1
                               ] if title and navigation_action_gap_method and region is None else ()
            title_options = {'action_findings': action_findings} if action_findings else {}
            result = (measure_title(source, target, images, bundle, labels[0], geometry, **title_options) if title
                      else measure(source, target, images, bundle, labels, geometry, predicate, method=row_gap_method))
            components = result['proof']['glyphs']
            glyphs = components if title else [glyph for side in components for glyph in side]
            if region is not None and any(not geometry.contains_box(region, glyph['ink_pt']) for glyph in glyphs):
                raise ValueError('visible glyphs extend outside the approved comparison region')
            if not title and indices and original[indices[0]]['delta'] != result['original_box_delta_pt']:
                raise ValueError('old finding used a different pair of frames')
        except (OSError, KeyError, TypeError, ValueError) as exc:
            measurements.append({'obligation_id': task['id'], 'labels': labels, 'status': 'UNRESOLVED',
                                 'reason': str(exc), 'original_indices': indices})
            continue
        measurements.append({'obligation_id': task['id'], 'labels': labels, 'original_indices': indices, **result})
        for action_gap in result.get('navigation_action_gaps', ()):
            if action_gap['status'] != 'UNRESOLVED':
                index = action_gap['original_index']
                index_to_replacement[index] = (None if action_gap['status'] == 'PASS' else
                                               {**original[index], 'delta': round(action_gap['delta_pt'], 3)})
        replacement = ({'code': code, **({} if title else {'axis': 0}),
                        'labels': labels, 'delta': round(result['delta_pt'], 3)}
                       if result['status'] == 'FAIL' else None)
        if indices:
            index_to_replacement[indices[0]] = replacement
        elif replacement is not None:
            extra.append(replacement)
    adjusted = [replacement for index, row in enumerate(original)
                if (replacement := index_to_replacement.get(index, row)) is not None]
    return [*adjusted, *extra], measurements
