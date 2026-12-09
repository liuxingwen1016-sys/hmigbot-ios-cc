"""Replay the approved CHECK-3 standard against full native comparison evidence."""
from __future__ import annotations

import json
import re
import math
from datetime import datetime

from .ios_alignment import read_ref
from .ios_ui_relationships import (
    GEOMETRY_TOLERANCE, XCUI_IDENTIFIER, XCUI_NODE, _ios_navigation_records, _window_contract,
    audit_navigation_status_bar, center, collect_harmony, collect_ios, contains_box, hdc_rect, rect,
)
from .visual_review_reuse import image_dimensions

CONTRACT = 'approved-ui-visual-standard-v1'
STATUS_CHECKS = {'background_continuity', 'system_foreground_legibility', 'safe_area', 'presentation_and_restore'}
ICON_CHECKS = {'contour', 'stroke_and_fill', 'placement', 'state_variant'}
ICON_GEOMETRY_CONTRACT = 'visible-icon-geometry-v2'
MATERIAL_CHECKS = {'background_detail_visibility', 'outline', 'selected_background'}
EDITOR_FEATURES = {'sheet_header_placement', 'sheet_action_button_placement', 'native_card_margins',
                   'native_card_corner_radius', 'native_card_separator_appearance', 'date_time_capsule_appearance',
                   'date_time_locale_presentation', 'due_date_switch_appearance', 'due_date_switch_outline'}
HEADER_GEOMETRY = {'horizontal_edge_drift', 'vertical_position_drift'}
LOCAL_GEOMETRY = HEADER_GEOMETRY | {'gap_changed'}
REVIEW_IDENTITY = ('plan_sha256', 'hap_sha256', 'device_id', 'capture_run_id')


def merge_specialty_reviews(reviews):
    """Compose already verified observations without overwriting measured results."""
    merged, glyphs, gaps = {}, {}, {}
    for review in reviews:
        observed_ids = {row['id'] for row in review.get('icons', ())}
        if any(row['id'] in observed_ids for row in review.get('icon_gaps', ())):
            raise ValueError('a specialty glyph cannot be both observed and missing in one review')
        for key, value in review.items():
            if key not in {'icons', 'icon_gaps'}:
                if key in merged and merged[key] != value:
                    raise ValueError(f'conflicting CHECK-3 specialty observation: {key}')
                merged[key] = value
                continue
            destination = glyphs if key == 'icons' else gaps
            if not isinstance(value, list):
                raise ValueError('icon observations and gaps must be arrays')
            unique = set()
            for row in value:
                ident = row['id']
                if ident in unique or (ident in destination and destination[ident] != row):
                    raise ValueError(f'conflicting CHECK-3 glyph observation: {ident}')
                unique.add(ident)
                destination[ident] = row
    if glyphs or any('icons' in review for review in reviews):
        merged['icons'] = list(glyphs.values())
    if gaps:
        merged['icon_gaps'] = [row for ident, row in gaps.items() if ident not in glyphs]
    return merged


def missing_specialties(profile, cid, reviewed, assessed, tree):
    """Select absent specialties and unmeasured glyphs for a same-install supplement."""
    pending = {}
    if 'status_bar' not in reviewed and assessed['status_bar'] == 'UNRESOLVED':
        band = audit_navigation_status_bar(tree).get('status_bar_px')
        pending['status_bar'] = {'harmony_band_px': list(band) if band else None,
                                 'checks': sorted(STATUS_CHECKS)}
    census = profile['icons'].get(cid, {})
    if 'absence_ref' in census:
        if 'icon_absence' not in reviewed:
            pending['icon_absence'] = ['ios', 'harmony']
    else:
        measured = {row['id'] for row in reviewed.get('icons', ())}
        unmeasured = {ident: {'source_px': source['source_px'], 'variant': source['variant']}
                      for ident, source in census.items() if ident not in measured}
        if unmeasured:
            pending['icons'] = {'approved': unmeasured, 'checks': sorted(ICON_CHECKS)}
    if cid in profile['material_comparisons'] and 'tab_material' not in reviewed:
        pending['tab_material'] = sorted(MATERIAL_CHECKS)
    return pending


def specialty_identity(identity):
    return {**{key: identity[key] for key in REVIEW_IDENTITY[1:]},
            'plan_sha256': identity['alignment_sha256']}


def specialty_fields(profile, cid):
    fields = {*REVIEW_IDENTITY, 'status_bar'}
    if (census := profile['icons'].get(cid)) is not None:
        fields.update({'icon_absence'} if 'absence_ref' in census else {'icons', 'icon_gaps'})
    if cid in profile['material_comparisons']:
        fields.add('tab_material')
    if cid in profile['editor']:
        fields.add('editor_sample_match')
    if any(row['comparison_id'] == cid for row in profile['regional_geometry'].values()):
        fields.add('regional_matches')
    for feature, observation in (('sampled_text_colors', 'sampled_text_color_points'),
                                 ('global_layout', 'bottom_safe_area'), ('safe_area_states', 'safe_area'),
                                 ('form_layout', 'form_outlines'), ('glass_buttons', 'glass_button_surfaces')):
        if cid in profile.get(feature, {}):
            fields.add(observation)
    return fields


def check_specialty_response(task, review):
    metadata = specialty_identity(task['identity'])
    request = task['specialties']
    if (not isinstance(review, dict) or any(review.get(key) != value for key, value in metadata.items())
            or review.keys() - metadata.keys() - request.keys() - ({'icon_gaps'} if 'icons' in request else set())
            or request.keys() - review.keys() - {'icons'}):
        raise ValueError('specialty response omits required fields or exceeds the approved task')
    sizes = task['binding']['platform_dimensions']
    if 'status_bar' in request:
        status = review['status_bar']
        keys = {'ios_band_px', 'harmony_band_px', 'checks', 'protected_control_ids'}
        if (not isinstance(status, dict) or status.keys() != keys
                or status['protected_control_ids'] != []
                or status['harmony_band_px'] != request['status_bar']['harmony_band_px']):
            raise ValueError('specialty response does not bind the selected status strip')
        _box(status['ios_band_px'], sizes['ios'], 'source status strip')
        _box(status['harmony_band_px'], sizes['harmony'], 'target status strip')
        _checks(status['checks'], STATUS_CHECKS)
    if 'icons' in request:
        approved = request['icons']['approved']
        observations, gaps = review.get('icons', []), review.get('icon_gaps', [])
        if not isinstance(observations, list) or not isinstance(gaps, list):
            raise ValueError('specialty glyph observations and gaps must be arrays')
        ids = []
        for item in observations:
            if not isinstance(item, dict) or item.keys() != {'id', 'variant', 'ios_px', 'harmony_px', 'checks'}:
                raise ValueError('specialty response needs structured glyph observations')
            source = approved.get(item['id'])
            if not source or (item['ios_px'], item['variant']) != (source['source_px'], source['variant']):
                raise ValueError('specialty response names an unapproved glyph or source region')
            _box(item['harmony_px'], sizes['harmony'], 'target glyph')
            _checks(item['checks'], ICON_CHECKS)
            ids.append(item['id'])
        for gap in gaps:
            if (not isinstance(gap, dict) or gap.keys() != {'id', 'reason'}
                    or not isinstance(gap['reason'], str) or not gap['reason'].strip()):
                raise ValueError('unmeasured specialty glyph needs a reason')
            ids.append(gap['id'])
        if len(ids) != len(set(ids)) or set(ids) != approved.keys():
            raise ValueError('specialty response must account for exactly the requested glyphs')
    if 'icon_absence' in request:
        _checks(review['icon_absence'], {'ios', 'harmony'})
    if 'tab_material' in request:
        _checks(review['tab_material'], MATERIAL_CHECKS)


def _sheet_header(tree, bundle, labels):
    native = _window_contract()
    focused = native.focused_window(tree, bundle)
    attrs = focused['attributes']
    rows = native._visible_window_records(focused, bundle, attrs.get('hostWindowId'))
    active = native._active_modal_index(rows)
    if active is None or rows[active]['attributes'].get('type') != 'SheetPage':
        raise ValueError('editor approval requires an active native SheetPage')
    header_rows = []
    for index in native._subtree(rows, active):
        row = rows[index]
        if row['attributes'].get('type') not in {'Row', 'TitleBar'}:
            continue
        children = [rows[key]['attributes'] for key in row['children']]
        if (set(labels) <= {child.get('text') for child in children}
                and sum(child.get('type') == 'Button' and child.get('text') in labels for child in children) >= 2):
            header_rows.append(hdc_rect(row['attributes'].get('bounds')))
    if len(header_rows) != 1 or header_rows[0] is None:
        raise ValueError('editor approval needs a unique active header row containing its title and actions')
    return header_rows[0]


def _read_receipt(root, reference):
    raw = read_ref(root, reference)
    data = json.loads(raw)
    if (data.get('version'), data.get('kind'), data.get('is_formal_verdict'), data.get('general_geometry_tolerance_pt')) != (
            1, 'user_decision_and_tool_implementation_handoff', False, 4.0):
        raise ValueError('unrecognized CHECK-3 user standard receipt')
    return data


def build_standard(root, intent, frame_index, units):
    """Freeze only approved comparison IDs and checked originals."""
    required = {'window_owner', 'icons'}
    options = {'receipt', 'editor_headers', 'regional_geometry', 'material_comparisons', 'rolling_calendar',
               'material_calibration', 'sampled_text_colors', 'global_layout', 'control_frame_identity',
               'glass_button_approvals'}
    if (not isinstance(intent, dict) or required - intent.keys() or intent.keys() - required - options
            or intent['window_owner'] not in units or not isinstance(intent['icons'], dict)):
        raise ValueError('visual standard requires an approved window owner and per-comparison icons')
    reference = intent.get('receipt')
    receipt = _read_receipt(root, reference) if reference else {}
    if receipt and (receipt['comparison_count'] != len(frame_index)
            or {x['comparison_id'] for x in receipt['status_bar']['color_samples']} != set(frame_index)
            or receipt['status_bar']['required_in_all_approved_comparisons'] is not True
            or receipt['app_icons']['required_in_all_approved_comparisons'] is not True):
        raise ValueError('visual standard must address every approved comparison')
    if set(intent['icons']) - frame_index.keys():
        raise ValueError('icon inventory includes an unapproved comparison')
    material = intent.get('material_comparisons', [])
    if not isinstance(material, list) or len(set(material)) != len(material) or set(material) - frame_index.keys():
        raise ValueError('material review requires unique approved comparison IDs')
    if receipt:
        legacy_material = receipt['root_tab_material']
        ident = legacy_material['comparison_id']
        if ident not in frame_index or legacy_material['frame_coverage_check'] != 'independent':
            raise ValueError('material approval requires an approved comparison and independent geometry')
        material = sorted(set(material) | {ident})
        read_ref(root, receipt['reference_hap'])
        read_ref(root, receipt['evidence'])
    samples = {}
    editorial = receipt.get('editor_native_adaptations', [])
    headers = intent.get('editor_headers', {})
    if len(editorial) != len(headers) or {item['comparison_id'] for item in editorial} != set(headers):
        raise ValueError('editor header selectors must cover exactly the approved sample comparisons')
    for item in editorial:
        cid = item['comparison_id']
        pair, frame = frame_index[cid]
        labels = headers[cid]
        if (item['user_decision'] != 'ACCEPT_IN_SCOPE' or item['native_state_id'] != pair['state_id']
                or frame.get('ios_region_px') is not None or not isinstance(labels, list)
                or len(labels) != 3 or len(set(labels)) != 3 or not all(isinstance(x, str) and x.strip() for x in labels)
                or not set(item['approved_native_differences']) <= EDITOR_FEATURES):
            raise ValueError('editor approval differs from the approved Sheet state, full frame or feature range')
        refs = item['refs']
        for side, key in (('ios_image', 'png_sha256'), ('ios_tree', 'ui_json_sha256')):
            if refs[side]['sha256'].removeprefix('sha256:') != pair['baseline'][key].removeprefix('sha256:'):
                raise ValueError('editor sample source bytes differ from the approved originals')
        encoded = {kind: read_ref(root, refs[kind]) for kind in (
            'ios_image', 'ios_tree', 'harmony_image', 'harmony_tree', 'harmony_tree_before_image',
            'relationship', 'arrival', 'appearance',
        )}
        approved_arrival = json.loads(encoded['arrival'])
        frame_record = next((row for row in approved_arrival['frames'] if row['comparison_id'] == cid), None)
        relation = json.loads(encoded['relationship'])
        if (approved_arrival.get('status') != 'PASS' or approved_arrival.get('device_id') != receipt['reference_device']
                or not frame_record or frame_record['harmony_xml']['sha256'] != refs['harmony_tree']['sha256']
                or frame_record['harmony_png']['sha256'] != refs['harmony_image']['sha256']
                or relation['comparison_id'] != cid or relation['geometry_tolerance'] != 4.0
                or relation['ios_ui_sha256'].removeprefix('sha256:') != refs['ios_tree']['sha256']
                or relation['harmony_ui_sha256'].removeprefix('sha256:') != refs['harmony_tree']['sha256']):
            raise ValueError('editor sample must bind sealed arrival and native geometry originals')
        bundle = pair['target_observation']['bundle']
        header = _sheet_header(json.loads(encoded['harmony_tree']), bundle, labels)
        if header != _sheet_header(json.loads(encoded['harmony_tree_before_image']), bundle, labels):
            raise ValueError('editor sample active header changed during capture')
        readings = [finding for finding in relation['findings']
                    if finding['code'] in HEADER_GEOMETRY and len(finding['labels']) == 1
                    and finding['labels'][0] in labels]
        if not readings:
            raise ValueError('editor sample has no approved header readings')
        samples[cid] = {'state_id': pair['state_id'], 'refs': refs, 'header_labels': labels,
                        'target_header_px': list(header), 'features': item['approved_native_differences'],
                        'header_readings': readings}
    icons = {}
    artwork_bindings = {}
    screenshot_digests = {pair['baseline']['png_sha256'].removeprefix('sha256:')
                          for pair, _ in frame_index.values() if pair.get('baseline', {}).get('png_sha256')}
    for cid, contents in intent['icons'].items():
        if isinstance(contents, dict) and set(contents) == {'absence_ref'}:
            read_ref(root, contents['absence_ref'])
            icons[cid] = contents
            continue
        frame = frame_index[cid][0]['baseline']
        image = read_ref(root, {'path': frame['png_path'], 'sha256': frame['png_sha256']})
        if not isinstance(contents, list) or not contents:
            raise ValueError('icon inventory must contain individual visible application glyphs')
        entries = {}
        for row in contents:
            if set(row) - {'artwork'} != {'id', 'variant', 'source_px', 'source_ref'}:
                raise ValueError('icon requires id, variant, source graphic bounds and source reference')
            if (row['id'] in entries or row['id'] == 'absence_ref' or not all(isinstance(row[key], str) and row[key].strip()
                                                for key in ('id', 'variant'))):
                raise ValueError('duplicate or invalid approved icon identity')
            read_ref(root, row['source_ref'])
            _box(row['source_px'], image_dimensions(image), 'source glyph')
            if 'artwork' in row:
                from .ios_visual_rendering import approved_artwork

                art = approved_artwork(root, row['artwork'], frame_index[cid][0]['implementation_units'],
                                       screenshot_digests)
                key = art['owner_unit'], art['node_id']
                if artwork_bindings.setdefault(key, art) != art:
                    raise ValueError('one mounted Image identity cannot bind different approved artwork')
            entries[row['id']] = row
        icons[cid] = entries
    owners = {cid: pair['implementation_units'] for cid, (pair, _) in frame_index.items()}
    white_strip = {
        row['comparison_id']: row['refs']['harmony_image']['sha256']
        for row in receipt.get('status_bar', {}).get('color_samples', [])
        if (row['ios_sample_color'].lower(), row['harmony_sample_color'].lower()) == ('#f2f2f7', '#ffffff')
        and row['refs']['ios_image']['sha256'].removeprefix('sha256:') ==
        frame_index[row['comparison_id']][0]['baseline']['png_sha256'].removeprefix('sha256:')
    }
    if 'rolling_calendar' in intent:
        from .ios_rolling_calendar import build_rules

        rolling = {'rolling_calendar': build_rules(root, intent['rolling_calendar'], frame_index)}
    else:
        rolling = {}
    calibration = {}
    if 'material_calibration' in intent:
        from .ios_visual_rendering import material_rules

        calibration['material_calibration'] = material_rules(root, intent['material_calibration'], frame_index, material)
    text_facts = {unit: row['source_obligations']['text_style_fidelity'] for unit, row in units.items()
                  if row.get('source_obligations', {}).get('text_style_fidelity')} if isinstance(units, dict) else {}
    text = {'text_style_fidelity': text_facts} if text_facts else {}
    if 'sampled_text_colors' in intent:
        from .ios_text_style import build_samples

        text['sampled_text_colors'] = build_samples(root, intent['sampled_text_colors'], frame_index, units)
    if 'global_layout' in intent and intent['global_layout'] is not True:
        raise ValueError('global layout requires the shared bottom and control-frame contract')
    if 'control_frame_identity' in intent:
        from .ios_global_layout import NATIVE_CONTROL_IDENTITY

        if not intent.get('global_layout') or intent['control_frame_identity'] != NATIVE_CONTROL_IDENTITY:
            raise ValueError('control frame identity requires the approved native global layout method')
        text['control_frame_identity'] = intent['control_frame_identity']
    if intent.get('global_layout'):
        from .ios_global_layout import source_layout

        text['global_layout'] = source_layout(root, frame_index, identity_method=text.get('control_frame_identity'))
    if 'glass_button_approvals' in intent:
        from .ios_glass_button_approval import build_approvals

        text['glass_buttons'] = build_approvals(root, intent['glass_button_approvals'], frame_index)
    return {'contract': CONTRACT, 'receipt': reference, 'window_owner': intent['window_owner'], 'owners': owners,
            'reference_hap': receipt.get('reference_hap', {}).get('sha256'),
            'reference_device': receipt.get('reference_device'),
            'editor': samples, 'material_comparisons': material, 'icons': icons, 'white_strip_controls': white_strip,
            'regional_geometry': _build_regions(root, intent.get('regional_geometry', []), frame_index),
            **rolling, **calibration, **text}


def _box(value, dimensions, what):
    if (not isinstance(value, list) or len(value) != 4 or any(type(x) is not int for x in value)
            or not 0 <= value[0] < value[2] <= dimensions[0] or not 0 <= value[1] < value[3] <= dimensions[1]):
        raise ValueError(f'{what} lies outside the verified screenshot')
    return value


def _region_labels(source_tree, target_tree, bundle, pixels, boxes, labels):
    source_view, source_nodes = collect_ios(source_tree)
    target_view, target_nodes = collect_harmony(target_tree, native_control_roles=True,
                                               expected_bundle=bundle, active_layer_only=True)
    for view, nodes, dimensions, box in zip((source_view, target_view), (source_nodes, target_nodes), pixels, boxes):
        if view is None:
            return False
        region = tuple(view[i % 2] + box[i] * (view[2 + i % 2] - view[i % 2]) / dimensions[i % 2]
                       for i in range(4))
        for label in labels:
            matching = [node for node in nodes if node.label == label]
            if len(matching) != 1 or not contains_box(region, matching[0].box):
                return False
    return True


def _reading_key(reading):
    return reading.get('code'), tuple(reading.get('labels', ())), reading.get('axis')


def _geometry_dispositions(findings, approved, reference, *, exact=False):
    """Replay local numerical limits for any approved UI region."""
    limits = {_reading_key(reading): reading['delta'] for reading in approved}
    counts = {}
    for finding in findings:
        key = _reading_key(finding)
        counts[key] = counts.get(key, 0) + 1
    accepted = []
    for index, finding in enumerate(findings):
        key = _reading_key(finding)
        limit = limits.get(key)
        value = finding.get('delta')
        if (counts[key] != 1 or limit is None or type(value) not in (int, float) or not math.isfinite(value)
                or (value != limit if exact else not 0 < value / limit <= 1)):
            continue
        accepted.append({'original_index': index, 'finding': finding,
                         'status': 'PASS_PLATFORM_ADAPTATION', 'approval': reference})
    return accepted


def _build_regions(root, entries, frame_index):
    if not isinstance(entries, list):
        raise ValueError('regional geometry must be an array')
    regions = {}
    used_readings = set()
    fields = {'id', 'comparison_id', 'approval', 'regions', 'finding_indices', 'sample'}
    ref_keys = {'scope', 'arrival', 'install', 'relationship', 'harmony_image', 'harmony_tree'}
    for row in entries:
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError('regional geometry requires identity, approval, sample, regions and reading indices')
        name, cid = row['id'], row['comparison_id']
        if not isinstance(name, str) or not name.strip() or name in regions or cid not in frame_index:
            raise ValueError('invalid or duplicate local geometry identity or comparison')
        pair, frame = frame_index[cid]
        sample = row['sample']
        if (pair.get('arrival_mode') != 'formal' or not pair.get('target_observation')
                or frame.get('ios_region_px') is not None or ref_keys - sample.keys()
                or sample.keys() - ref_keys - {'alignment'}
                or set(row['regions']) != {'ios', 'harmony'}):
            raise ValueError('regional geometry requires both full native originals and approved regions')
        read_ref(root, row['approval'])
        originals = {key: read_ref(root, sample[key]) for key in ref_keys}
        relation, arrival, install, historical_scope = (
            json.loads(originals[key]) for key in ('relationship', 'arrival', 'install', 'scope')
        )
        target = json.loads(originals['harmony_tree'])
        baseline = pair['baseline']
        source_image = read_ref(root, {'path': baseline['png_path'], 'sha256': baseline['png_sha256']})
        source_tree = json.loads(read_ref(root, {'path': baseline['ui_json_path'], 'sha256': baseline['ui_json_sha256']}))
        native_frame = next((item for item in arrival.get('frames', []) if item['comparison_id'] == cid), None)
        if (relation.get('comparison_id') != cid or relation.get('geometry_tolerance') != 4.0
                or relation.get('ios_ui_sha256') != baseline['ui_json_sha256'].removeprefix('sha256:')
                or relation.get('harmony_ui_sha256') != sample['harmony_tree']['sha256']
                or arrival.get('pair_id') != pair['pair_id'] or arrival.get('declared_state_id') != pair['state_id']
                or arrival.get('status') != 'PASS' or install.get('status') != 'PASS'
                or install.get('bundle') != pair['target_observation']['bundle']
                or install.get('device_id') != arrival.get('device_id')
                or arrival['install_receipt']['sha256'] != sample['install']['sha256']
                or not native_frame or native_frame['harmony_png']['sha256'] != sample['harmony_image']['sha256']
                or native_frame['harmony_xml']['sha256'] != sample['harmony_tree']['sha256']):
            raise ValueError('regional approval does not match the approved comparison and signed sample originals')
        historical_pair = next((item for item in historical_scope['pairs'] if item['pair_id'] == pair['pair_id']), None)
        if not historical_pair or any(historical_pair.get(key) != pair.get(key) for key in (
                'page_id', 'state_id', 'baseline', 'target_observation', 'comparisons')):
            raise ValueError('regional sample and current approval differ in state, source or scope')
        _replay_sample(root, sample, historical_scope, historical_pair, frame, arrival, relation,
                       originals['harmony_image'])
        indices = row['finding_indices']
        if (not isinstance(indices, list) or not indices or any(type(i) is not int
                or not 0 <= i < len(relation['findings']) for i in indices) or len(indices) != len(set(indices))):
            raise ValueError('regional approval requires unique original finding indices')
        readings = [relation['findings'][i] for i in indices]
        if any(item['code'] not in LOCAL_GEOMETRY or type(item.get('delta')) not in (int, float)
               or not math.isfinite(item['delta']) or abs(item['delta']) <= 4.0 for item in readings):
            raise ValueError('regional approval can only cover measured positions and spacing')
        keys = {(cid, _reading_key(item)) for item in readings}
        if len(keys) != len(readings) or keys & used_readings:
            raise ValueError('regional approval contains ambiguous or previously approved readings')
        used_readings |= keys
        dimensions = [image_dimensions(source_image), image_dimensions(originals['harmony_image'])]
        boxes = [_box(row['regions'][side], box, f'{side} local approval region')
                 for side, box in zip(('ios', 'harmony'), dimensions)]
        labels = sorted({label for reading in readings for label in reading['labels']})
        if not _region_labels(source_tree, target, install['bundle'], dimensions, boxes, labels):
            raise ValueError('approved readings do not have unique anchors within both local regions')
        regions[name] = {**row, 'readings': readings, 'sample_hap': install['hap_sha256'],
                         'sample_device': install['device_id'], 'pixel_dimensions': dimensions, 'labels': labels}
    return regions


def _replay_sample(root, sample, scope, pair, frame, arrival, relation, image):
    from .ios_alignment import checked_plan, encoded, for_comparison
    from .ios_stage1_visual_gate import _arrival, _checked_ref, compare_relationships, relationship_replay_options

    _arrival(root, pair, {}, sample['scope']['sha256'], scope['source_sha256'], receipt=arrival)
    options = relationship_replay_options(relation, image, scope)
    if proof := relation.get('check3_alignment'):
        ref = proof['plan']
        archived = sample.get('alignment', ref)
        if archived['sha256'] != ref['sha256']:
            raise ValueError('archived plan differs from the approved sample plan')
        plan = checked_plan(root, archived)
        options.update(alignment=(ref, for_comparison(plan, pair, frame)), alignment_image=image,
                       row_gap_method=proof['row_gap_method'])
    elif 'alignment' in sample:
        raise ValueError('sample measurements do not bind the archived alignment plan')
    tree_reference = next(item['harmony_xml'] for item in arrival['frames']
                          if item['comparison_id'] == frame['comparison_id'])
    tree_path, _ = _checked_ref(root, tree_reference)
    replay = compare_relationships(
        root, pair, frame, tree_path, tree_reference['sha256'],
        schema_version=relation['schema_version'], **options,
    )
    if encoded(replay) != encoded(relation):
        raise ValueError('sample measurements no longer match the original relationship replay')


def _checks(values, wanted):
    if not isinstance(values, dict) or set(values) != wanted or any(
            value not in {'PASS', 'FAIL', 'UNVERIFIED'} for value in values.values()):
        raise ValueError('structured review checks differ from the approved visual standard')
    return 'FAIL' if 'FAIL' in values.values() else 'UNRESOLVED' if 'UNVERIFIED' in values.values() else 'PASS'


def _date_equivalence(source_tree, tree, pair, *, picker_label='Date and Time Picker',
                      target_ids=('editor_date', 'editor_time'), rolling=None, landing=None):
    """Recognize the recorded source wall value and the two approved target controls."""
    if source_tree is None:
        return {'status': 'UNRESOLVED', 'reason': 'source date/time tree unavailable'}
    source = json.loads(source_tree).get('debug_description', '')
    source_values = re.findall(
        rf"label: '{re.escape(picker_label)}', value: (\d{{1,2}}:\d{{2}}, [A-Za-z]{{3}} \d{{1,2}}, \d{{4}})(?!\d)", source,
    )
    predicate = pair['target_observation']
    date_id, time_id = target_ids
    if not set(target_ids) <= {row.get('id') for row in predicate.get('present', [])}:
        return {'status': 'UNRESOLVED', 'reason': 'current predicate does not identify the date and time controls'}
    active = _window_contract().observe_state(tree, predicate, include_active_layer=True)
    values = {row['id']: row.get('text', '') for row in active['matched'] if 'id' in row}
    date = re.fullmatch(r'(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日', values.get(date_id, ''))
    time = re.fullmatch(r'(上午|下午)?\s*(\d{1,2}):(\d{2})', values.get(time_id, ''))
    if len(source_values) != 1 or date is None or time is None:
        return {'status': 'UNRESOLVED', 'reason': 'native calendar values cannot be normalized unambiguously'}
    try:
        hour, minute = map(int, time.groups()[1:])
        if time[1]:
            if not 1 <= hour <= 12:
                raise ValueError('invalid 12-hour time')
            hour = hour % 12 + (12 if time[1] == '下午' else 0)
        a = datetime.strptime(source_values[0], '%H:%M, %b %d, %Y')
        b = datetime(*map(int, date.groups()), hour, minute)
    except ValueError:
        return {'status': 'UNRESOLVED', 'reason': 'invalid native calendar value'}
    original = {'ios': a.isoformat(timespec='minutes'), 'harmony': b.isoformat(timespec='minutes')}
    if rolling:
        from .ios_rolling_calendar import assess_default

        return {**original, **assess_default(rolling, landing, a, b)}
    return {**original, 'status': 'PASS' if a == b else 'UNRESOLVED'}


def _icon_geometry(source, target, source_size, target_size, viewport_size, *, uniform_size=False):
    width, height = viewport_size
    measurements = []
    for axis, span in enumerate((width, height)):
        size_span = width if uniform_size else span
        source_step = size_span / source_size[0 if uniform_size else axis]
        target_step = size_span / target_size[0 if uniform_size else axis]
        # Each recorded bounding box has one pixel of edge quantization on each side.
        delta = (target[axis + 2] - target[axis]) * target_step - (source[axis + 2] - source[axis]) * source_step
        measurements.append({'delta_pt': round(delta, 6), 'uncertainty_pt': round(source_step + target_step, 6)})
    placement = [
        round(((target[axis] + target[axis + 2]) / target_size[axis]
               - (source[axis] + source[axis + 2]) / source_size[axis]) * span / 2, 6)
        for axis, span in enumerate((width, height))
    ]
    return measurements, placement


def _ios_toolbar(source, glyph, symbol, window):
    description = source.get('debug_description')
    if not isinstance(description, str):
        return None
    lines, _, _, main_windows, _ = _ios_navigation_records(description)
    if len(main_windows) != 1:
        return None
    bars = []
    for node in collect_ios(source)[1]:
        if (node.role != 'button' or not node.tree_path or ('navigation', '') not in node.context
                or not contains_box(node.box, glyph)):
            continue
        index, = node.tree_path
        match = XCUI_NODE.match(lines[index])
        identifier = XCUI_IDENTIFIER.search(match['rest'])
        if identifier is None or identifier[1] != symbol:
            continue
        depth = len(match['indent'])
        for line in reversed(lines[main_windows[0]:index]):
            parent = XCUI_NODE.match(line)
            if parent and len(parent['indent']) < depth:
                depth = len(parent['indent'])
                if parent['role'] != 'NavigationBar':
                    continue
                box = rect(tuple(float(parent[i]) for i in range(3, 7)))
                if box and (box[0], box[2]) == (window[0], window[2]) and contains_box(box, glyph):
                    bars.append(box)
                break
    return bars[0] if len(bars) == 1 else None


def _harmony_toolbar(tree, bundle, glyph, symbol, window):
    native = _window_contract()
    try:
        focused = native.focused_window(tree, bundle)
        attrs = focused['attributes']
        records = native._visible_window_records(focused, bundle, attrs.get('hostWindowId'))
        if native._active_modal_index(records) is not None:
            return None
    except ValueError:
        return None
    bars = []
    for node in records:
        attrs = node['attributes']
        if (attrs.get('id'), attrs.get('type'), attrs.get('enabled')) not in (
                (symbol, 'Button', 'true'), (symbol, 'Button', True)):
            continue
        visible = hdc_rect(attrs.get('bounds'))
        if not visible or not contains_box(visible, glyph):
            continue
        parent = node['parent']
        while parent is not None:
            container = records[parent]['attributes']
            if container.get('type') == 'TitleBar':
                box = hdc_rect(container.get('bounds'))
                if box and (box[0], box[2]) == (window[0], window[2]) and contains_box(box, glyph):
                    bars.append(box)
                break
            parent = records[parent]['parent']
    return bars[0] if len(bars) == 1 else None


def _native_navigation_inset(source_tree, target_tree, pair, status, glyph, boxes, image_sizes,
                             source_window, placement):
    """Allow the platform-owned vertical inset only on a proven native toolbar action."""
    predicate = pair.get('target_observation')
    if not source_tree or not predicate or not status or abs(placement[0]) > GEOMETRY_TOLERANCE:
        return None
    a, b = boxes
    source_size, target_size = image_sizes
    width, height = source_window[2] - source_window[0], source_window[3] - source_window[1]
    i_scale, h_scale = height / source_size[1], height / target_size[1]
    scaled_source = tuple(value * (width / source_size[0] if axis % 2 == 0 else i_scale)
                          for axis, value in enumerate(a))
    symbol = glyph['variant']
    ios_bar = _ios_toolbar(json.loads(source_tree), scaled_source, symbol, source_window)
    target_bar = _harmony_toolbar(target_tree, predicate['bundle'], b, symbol, (0, 0, *target_size))
    native_status = audit_navigation_status_bar(target_tree, [symbol])
    if not ios_bar or not target_bar or native_status['status'] != 'CLEAR':
        return None
    ios_status_end = status['ios_band_px'][3] * i_scale
    target_status_end = native_status['status_bar_px'][3] * h_scale
    if (abs(ios_bar[1] - ios_status_end) > GEOMETRY_TOLERANCE
            or abs(target_bar[1] * h_scale - target_status_end) > GEOMETRY_TOLERANCE):
        return None
    local_delta = (center(b)[1] - target_bar[1]) * h_scale - (center(a)[1] * i_scale - ios_bar[1])
    if abs(local_delta) > GEOMETRY_TOLERANCE:
        return None
    return {'rule': 'native_navigation_safe_area', 'identifier': symbol,
            'ios_navigation_bar_pt': ios_bar, 'harmony_title_bar_px': target_bar,
            'status_inset_delta_pt': round(target_status_end - ios_status_end, 6),
            'local_vertical_delta_pt': round(local_delta, 6)}


def assess_standard(profile, pair, observed, appearance, relationship, tree, images, identity, plan_sha,
                    *, source_tree=None, rolling_landing=None, project_root=None, custom_tab_bar_ids=(),
                    icon_geometry_contract=None):
    """Apply structured local verdicts while keeping the original readings."""
    cid = observed['comparison_id']
    result = {'comparison_id': cid, 'contract': CONTRACT, 'accepted_geometry': [],
              'editor_features': [], 'status_bar': 'UNRESOLVED', 'icons': 'UNRESOLVED'}
    reference_install = identity is not None and identity[:2] == (profile['reference_hap'], profile['reference_device'])
    white_strip = reference_install and profile['white_strip_controls'].get(cid) == observed['harmony_png']['sha256']
    if white_strip:
        result.update(status_bar='FAIL', status_bar_reason='approved original shows discontinuous white status strip')
    review = appearance.get('visual_standard')
    if review:
        if review.get('plan_sha256') != plan_sha:
            raise ValueError('visual standard review requires the active approval')
        if identity is None or (review.get('hap_sha256'), review.get('device_id'), review.get('capture_run_id')) != identity:
            raise ValueError('visual standard review belongs to a different signed installation or capture')
    glass_buttons = profile.get('glass_buttons', {}).get(cid, [])
    glass_observations = (review or {}).get('glass_button_surfaces', [])
    if glass_buttons or glass_observations:
        from .ios_glass_button_approval import assess_approvals

        result['glass_button_surfaces'] = assess_approvals(
            glass_buttons, glass_observations, identity, pair, observed, json.loads(source_tree), tree, images['harmony'],
        )
    if layout := profile.get('global_layout', {}).get(cid):
        from .ios_global_layout import bottom_safe_area, button_layout

        predicate = pair.get('target_observation')
        if not predicate or source_tree is None:
            result.update(bottom_safe_area={'status': 'UNRESOLVED'}, control_frames={'status': 'UNRESOLVED'})
        else:
            result['bottom_safe_area'] = bottom_safe_area(
                project_root, (review or {}).get('bottom_safe_area'), tree, images, pair, observed, identity,
            )
            result['control_frames'] = button_layout(
                json.loads(source_tree), tree, predicate, custom_tab_bar_ids,
                identity_method=profile.get('control_frame_identity'),
            )
            if layout['floating_tab'] and (palette := profile.get('shared_tab_backdrop_tint')):
                from .ios_tab_tint import observed_tint

                result['shared_tab_tint'] = observed_tint(
                    tree, predicate['bundle'], palette, observed.get('appearance_context'), allow_backdrop=True,
                )
    material = cid in profile.get('material_comparisons', ())
    if material:
        result['tab_material'] = 'UNRESOLVED'
    if calibration := profile.get('material_calibration', {}).get(cid):
        from .ios_visual_rendering import material_result

        result['tab_material_calibration'] = material_result(
            calibration, images['harmony'], tree, pair['target_observation']['bundle'],
        )
    if samples := profile.get('sampled_text_colors', {}).get(cid):
        from .ios_text_style import assess_sampled_colors

        result['sampled_text_colors'] = assess_sampled_colors(
            samples, images['harmony'], tree, pair['target_observation']['bundle'],
            (review or {}).get('sampled_text_color_points'),
        )
    rolling = profile.get('rolling_calendar', {}).get(cid)
    if rolling:
        result['calendar_equivalence'] = _date_equivalence(
            source_tree, tree, pair, picker_label=rolling['ios_picker_label'],
            target_ids=rolling['harmony_controls'], rolling=rolling, landing=rolling_landing,
        )
    editor = profile['editor'].get(cid)
    if editor:
        locale = 'date_time_locale_presentation' in editor['features']
        if locale:
            result['editor_date_equivalence'] = (
                result.get('calendar_equivalence') or _date_equivalence(source_tree, tree, pair)
            )
        refs = editor['refs']
        same_sample = (reference_install
                       and observed['harmony_png']['sha256'] == refs['harmony_image']['sha256']
                       and observed['harmony_xml']['sha256'] == refs['harmony_tree']['sha256'])
        if same_sample:
            header = _sheet_header(tree, pair['target_observation']['bundle'], editor['header_labels'])
            if list(header) != editor['target_header_px']:
                raise ValueError('current editor header is outside the approved sample region')
            result['accepted_geometry'].extend(_geometry_dispositions(
                relationship['findings'], editor['header_readings'], profile['receipt'], exact=True,
            ))
            result['editor_features'] = [
                {'feature': name, 'status': (
                    'UNRESOLVED' if name == 'date_time_locale_presentation'
                    and result['editor_date_equivalence']['status'] != 'PASS' else 'PASS_PLATFORM_ADAPTATION'
                ), 'approval': profile['receipt']}
                for name in editor['features']
            ]
    regions = {name: row for name, row in profile.get('regional_geometry', {}).items() if row['comparison_id'] == cid}
    requested = (review or {}).get('regional_matches', [])
    if not isinstance(requested, list) or len(set(requested)) != len(requested) or set(requested) - regions.keys():
        raise ValueError('regional review refers to an unapproved comparison or area')
    for ident, region in regions.items():
        sample = region['sample']
        exact = (identity and identity[:2] == (region['sample_hap'], region['sample_device'])
                 and observed['harmony_png']['sha256'] == sample['harmony_image']['sha256']
                 and observed['harmony_xml']['sha256'] == sample['harmony_tree']['sha256'])
        if not exact and ident not in requested:
            continue
        dimensions = [image_dimensions(images[side]) for side in ('ios', 'harmony')]
        boxes = [
            [round(value * actual[axis % 2] / expected[axis % 2]) for axis, value in enumerate(region['regions'][side])]
            for side, actual, expected in zip(('ios', 'harmony'), dimensions, region['pixel_dimensions'])
        ]
        if source_tree is None or not _region_labels(json.loads(source_tree), tree, pair['target_observation']['bundle'],
                                                    dimensions, boxes, region['labels']):
            raise ValueError('regional review anchors have left their approved active areas')
        result['accepted_geometry'].extend(_geometry_dispositions(
            relationship['findings'], region['readings'], region['approval'], exact=bool(exact),
        ))
    if not review:
        return result
    if editor and (matched := review.get('editor_sample_match')):
        names = matched['features']
        if (not isinstance(names, list) or len(set(names)) != len(names)
                or not set(names) <= set(editor['features'])):
            raise ValueError('editor review expands the approved sample feature range')
        header = _sheet_header(tree, pair['target_observation']['bundle'], editor['header_labels'])
        if matched.get('target_header_px') != list(header):
            raise ValueError('editor evidence does not bind the current active header region')
        if not result['editor_features']:
            result['editor_features'] = [
                {'feature': name, 'status': (
                    'UNRESOLVED' if name == 'date_time_locale_presentation'
                    and result['editor_date_equivalence']['status'] != 'PASS' else 'PASS_PLATFORM_ADAPTATION'
                ), 'approval': profile['receipt']}
                for name in names
            ]
        if 'sheet_header_placement' in names and not same_sample:
            result['accepted_geometry'].extend(_geometry_dispositions(
                relationship['findings'], editor['header_readings'], profile['receipt'],
            ))

    status = review.get('status_bar')
    if status:
        dimensions = [image_dimensions(images[side]) for side in ('ios', 'harmony')]
        source_band = _box(status['ios_band_px'], dimensions[0], 'source status strip')
        target_band = _box(status['harmony_band_px'], dimensions[1], 'target status strip')
        bounds = audit_navigation_status_bar(tree, status.get('protected_control_ids', []))
        source_at_top = source_band[1] <= dimensions[0][1] * 0.025 and source_band[3] <= dimensions[0][1] * 0.12
        if not source_at_top or list(bounds.get('status_bar_px', ())) != target_band:
            raise ValueError('status strip does not bind the uncropped upper image and actual target system bar')
        result['status_bar'] = _checks(status['checks'], STATUS_CHECKS)
        if white_strip or bounds['status'] in {'CLIPPED', 'INTERSECTS'}:
            result['status_bar'] = 'FAIL'
        elif result['status_bar'] == 'PASS' and bounds['status'] != 'CLEAR':
            result['status_bar'] = 'UNRESOLVED'
    icons = profile['icons'].get(cid)
    if icons is not None and 'absence_ref' in icons:
        if 'icons' in review and review['icons']:
            result['icons'] = 'FAIL'
        elif 'icon_absence' in review:
            result['icons'] = _checks(review['icon_absence'], {'ios', 'harmony'})
    elif icons is not None and ('icons' in review or 'icon_gaps' in review):
        observations = review.get('icons', [])
        gaps = review.get('icon_gaps', [])
        if not isinstance(observations, list) or not isinstance(gaps, list):
            raise ValueError('icon observations and gaps must be arrays')
        indexed = {item['id']: item for item in observations}
        missing = {item['id']: item['reason'] for item in gaps}
        if (len(indexed) != len(observations) or len(missing) != len(gaps)
                or indexed.keys() & missing.keys() or (indexed.keys() | missing.keys()) - icons.keys()):
            raise ValueError('icon review has duplicate or unapproved glyph IDs')
        if any(not isinstance(reason, str) or not reason.strip() for reason in missing.values()):
            raise ValueError('icon evidence gaps require a reason')
        if indexed:
            source_size = image_dimensions(images['ios'])
            target_size = image_dimensions(images['harmony'])
            sx1, sy1, sx2, sy2 = relationship['ios_viewport']
            sw, sh = sx2 - sx1, sy2 - sy1
        states = set()
        details = []
        use_measured_geometry = (icon_geometry_contract == ICON_GEOMETRY_CONTRACT
                                 and observed.get('ios_region_px') is None)
        for ident, source in icons.items():
            if ident not in indexed:
                states.add('UNRESOLVED')
                details.append({'id': ident, 'status': 'UNRESOLVED',
                                'reason': missing.get(ident, 'No bound target glyph observation')})
                continue
            item = indexed[ident]
            if item['variant'] != source['variant'] or item['ios_px'] != source['source_px']:
                raise ValueError('icon observation does not bind the approved glyph variant and source box')
            a = _box(item['ios_px'], source_size, 'source glyph')
            b = _box(item['harmony_px'], target_size, 'target glyph')
            measurement, placement = _icon_geometry(a, b, source_size, target_size, (sw, sh),
                                                    uniform_size=use_measured_geometry)
            raw_checks = item['checks']
            state = _checks(raw_checks, ICON_CHECKS)
            details_row = {'id': ident, 'visible_size': measurement}
            oversized = any(abs(row['delta_pt']) > row['uncertainty_pt'] for row in measurement)
            if use_measured_geometry:
                placement_status = raw_checks['placement']
                if any(abs(delta) > GEOMETRY_TOLERANCE for delta in placement):
                    placement_status = 'FAIL'
                    if (not oversized and result['status_bar'] == 'PASS'
                            and all(raw_checks[key] == 'PASS' for key in ICON_CHECKS - {'placement'})):
                        adaptation = _native_navigation_inset(
                            source_tree, tree, pair, status, item, (a, b), (source_size, target_size),
                            relationship['ios_viewport'], placement,
                        )
                        if adaptation:
                            placement_status = 'PASS'
                            details_row['platform_adaptation'] = adaptation
                elif placement_status != 'UNVERIFIED':
                    placement_status = 'PASS'
                state = _checks({**raw_checks, 'placement': placement_status}, ICON_CHECKS)
                details_row.update(geometry_contract=icon_geometry_contract, appearance_checks=raw_checks,
                                   visible_placement={'delta_pt': placement, 'tolerance_pt': GEOMETRY_TOLERANCE,
                                                      'status': placement_status})
            if oversized:
                state = 'FAIL'
            states.add(state)
            details.append({**details_row, 'status': state})
        result['icons'] = 'FAIL' if 'FAIL' in states else 'UNRESOLVED' if 'UNRESOLVED' in states else 'PASS'
        result['icon_measurements'] = details
    if material:
        result['tab_material'] = (_checks(review['tab_material'], MATERIAL_CHECKS)
                                  if 'tab_material' in review else 'UNRESOLVED')
    return result


def first_package_result(assessment, scope, selected):
    allowed = {frame['comparison_id'] for pair in scope['pairs'] for frame in pair['comparisons']}
    if not selected or len(set(selected)) != len(selected) or set(selected) - allowed:
        raise ValueError('first package must select distinct approved comparisons')
    area_first = {frame['comparison_id'] for pair in scope['pairs'] if pair.get('safe_area_first_package')
                  for frame in pair['comparisons']}
    form_first = {frame['comparison_id'] for pair in scope['pairs'] if pair.get('form_layout_first_package')
                  for frame in pair['comparisons']}
    observations = {}
    for pair in assessment['pairs']:
        if pair['verdict'] not in {'PASS', 'FAIL'} or not pair.get('hap_sha256'):
            continue
        for row in pair.get('visual_standard', []):
            observations[row['comparison_id']] = {
                **row, 'hap_sha256': pair['hap_sha256'], 'device_id': pair['device_id'],
            }
    rows = [observations.get(name, {'comparison_id': name, 'status': 'UNRESOLVED'}) for name in selected]
    statuses = {row.get(key, 'UNRESOLVED') for row in rows for key in ('status_bar', 'icons')}
    statuses.update(row['tab_material'] for row in rows if 'tab_material' in row)
    statuses.update(tint['status'] for row in rows for tint in row.get('tab_backdrop_tint', ()))
    statuses.update(row[key]['status'] for row in rows
                    for key in ('bottom_safe_area', 'control_frames', 'shared_tab_tint', 'safe_area', 'form_layout') if key in row)
    missing = sorted(area_first - set(selected))
    unresolved = [row['comparison_id'] for row in rows
                  if row['comparison_id'] in area_first and 'safe_area' not in row]
    forms_missing = sorted(form_first - set(selected))
    forms_unresolved = [row['comparison_id'] for row in rows
                        if row['comparison_id'] in form_first and 'form_layout' not in row]
    if missing or unresolved or forms_missing or forms_unresolved:
        statuses.add('UNRESOLVED')
    statuses.update(color['status'] for row in rows for color in row.get('sampled_text_colors', ()))
    statuses.update(surface['status'] for row in rows for surface in row.get('glass_button_surfaces', ()))
    statuses.update(row['tab_material_calibration']['status'] for row in rows if 'tab_material_calibration' in row)
    statuses.update(row['calendar_equivalence']['status'] for row in rows if 'calendar_equivalence' in row)
    statuses.update(row['editor_date_equivalence']['status'] for row in rows if 'editor_date_equivalence' in row)
    installs = {(row['hap_sha256'], row['device_id']) for row in rows if 'hap_sha256' in row}
    status = 'PASS' if statuses == {'PASS'} and len(installs) == 1 else 'FAIL' if 'FAIL' in statuses else 'BLOCKED'
    return {'status': status, 'contract': CONTRACT, 'scope_sha256': assessment['scope_sha256'],
            'report_sha256': assessment['report_sha256'], 'whole_scope_status': assessment['status'],
            'whole_scope_required_pairs': assessment['required_pairs'], 'comparison_results': rows,
            **({'safe_area_missing_first_package': missing, 'safe_area_missing_observations': unresolved}
               if area_first else {}),
            **({'form_layout_missing_first_package': forms_missing, 'form_layout_missing_observations': forms_unresolved}
               if form_first else {})}
