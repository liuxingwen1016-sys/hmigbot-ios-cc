"""Reference-based acceptance for the visible surface of native glass buttons."""
from collections import defaultdict
import json
import re

from .ios_alignment import read_ref
from .ios_global_layout import _apple_source
from .ios_ui_delivery_gate import _project_file
from .ios_ui_dispatch import digest
from .ios_ui_relationships import GEOMETRY_TOLERANCE, _window_contract, contains_box, hdc_rect, project_box
from .visual_review_reuse import image_dimensions


CONTRACT = 'glass-button-appearance-approval-v1'
ALLOWED_DIFFERENCES = {'surface_tint', 'thin_outline', 'translucency'}


def _native_button(tree, bundle, identifier):
    native = _window_contract()
    window = native.focused_window(tree, bundle)
    rows = native._visible_window_records(window, bundle, window['attributes'].get('hostWindowId'))
    active = native._active_modal_index(rows)
    candidates = range(len(rows)) if active is None else native._subtree(rows, active)
    matches = [rows[i]['attributes'] for i in candidates if rows[i]['attributes'].get('id') == identifier]
    if len(matches) != 1 or matches[0].get('type') != 'Button':
        raise ValueError('glass button must resolve to one active native Button')
    return matches[0]


def _frame_readings(source, tree, button, label):
    source_view, nodes, _ = _apple_source(source)
    targets = [node for node in nodes if node.label == label]
    view = hdc_rect(tree.get('attributes', {}).get('bounds'))
    box = hdc_rect(button.get('bounds'))
    if (len(targets) != 1 or not source_view or not view or not box or box != hdc_rect(button.get('origBounds'))
            or not contains_box(view, box)):
        raise ValueError('glass approval requires one complete source and target button frame')
    width, height = source_view[2] - source_view[0], source_view[3] - source_view[1]
    sl, st, sr, sb = project_box(targets[0].box, source_view, width, height)
    tl, tt, tr, tb = project_box(box, view, width, height)
    delta = {'width': tr - tl - sr + sl, 'height': tb - tt - sb + st,
             'center_x': (tr + tl - sr - sl) / 2, 'center_y': (tb + tt - sb - st) / 2}
    source_line = source['debug_description'].splitlines()[targets[0].tree_path[0]]
    enabled = 'false' if re.search(r', Disabled(?:,|$)', source_line) else 'true'
    return box, {field: round(value, 6) for field, value in delta.items()}, enabled


def build_approvals(root, refs, frames):
    if not isinstance(refs, list):
        raise ValueError('glass button approvals must be a list of digest-bound references')
    output, used = defaultdict(list), set()
    for approval in refs:
        decision = json.loads(read_ref(root, approval))
        if (decision.get('contract') != CONTRACT
                or set(decision.get('allowed_differences', ())) != ALLOWED_DIFFERENCES
                or not isinstance(decision.get('comparisons'), list) or not decision['comparisons']):
            raise ValueError('glass button approval may cover only tint, thin outline and translucency')
        for key in ('approval_evidence', 'approved_visual_example'):
            if key in decision:
                read_ref(root, decision[key])
        native_ref = decision['native_receipt']
        receipt = json.loads(read_ref(root, native_ref))
        capture_dir = _project_file(root, native_ref['path']).parent
        if (receipt.get('status') != 'PASS' or not re.fullmatch(r'[0-9a-f]{64}', receipt.get('hap_sha256', ''))
                or not receipt.get('device') or not receipt.get('actions')):
            raise ValueError('glass sample requires a signed native interaction receipt')
        for item in decision['comparisons']:
            cid = item['comparison_id']
            if cid not in frames or not isinstance(item.get('target_ids'), list) or not item['target_ids']:
                raise ValueError('glass approval refers to an unapproved comparison or missing target buttons')
            pair, frame = frames[cid]
            predicate = pair.get('target_observation')
            records = [row for row in receipt['observations'] if row.get('comparison_id') == cid]
            if (len(records) != 1 or not predicate or pair.get('arrival_mode') != 'formal'
                    or frame.get('ios_region_px') is not None
                    or predicate['bundle'] != receipt.get('bundle')):
                raise ValueError('glass approval requires one observed full native comparison')
            record, = records
            baseline = pair['baseline']
            if any(digest(record[name]['sha256']) != digest(baseline[key])
                   for name, key in (('source_image', 'png_sha256'), ('source_tree', 'ui_json_sha256'))):
                raise ValueError('glass sample does not bind the approved iOS originals')
            originals = {name: {**record[name], 'path': (_project_file(capture_dir, record[name]['path'])
                          .relative_to(root).as_posix())}
                         for name in ('source_image', 'source_tree', 'harmony_image',
                                      'harmony_before_tree', 'harmony_after_tree')}
            read_ref(root, originals['source_image'])
            source = json.loads(read_ref(root, originals['source_tree']))
            raw = read_ref(root, originals['harmony_image'])
            tree = json.loads(read_ref(root, originals['harmony_after_tree']))
            before = json.loads(read_ref(root, originals['harmony_before_tree']))
            native = _window_contract()
            native.observe_state(before, predicate)
            native.observe_state(tree, predicate)
            size = image_dimensions(raw)
            for identifier in item['target_ids']:
                key = cid, identifier
                if (not isinstance(identifier, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', identifier)
                        or key in used):
                    raise ValueError('glass approval requires distinct native button identities')
                used.add(key)
                target = _native_button(tree, receipt['bundle'], identifier)
                before_target = _native_button(before, receipt['bundle'], identifier)
                button = record['toolbar'][identifier]
                label, enabled = button.get('text'), button.get('enabled')
                if (not label or enabled not in ('true', 'false') or button.get('clickable') != enabled
                        or any(target.get(field) != button.get(field) or before_target.get(field) != target.get(field)
                               for field in ('text', 'enabled', 'clickable', 'bounds'))):
                    raise ValueError('glass sample differs from the recorded native control state')
                box, delta, source_enabled = _frame_readings(source, tree, target, label)
                if enabled != source_enabled:
                    raise ValueError('glass reference differs from the iOS enabled state')
                if not contains_box((0, 0, *size), box) or max(map(abs, delta.values())) > GEOMETRY_TOLERANCE:
                    raise ValueError('glass sample must meet the existing control-frame tolerance')
                output[cid].append({'target_id': identifier, 'label': label, 'enabled': enabled,
                                    'approval': approval, 'sample_receipt': native_ref,
                                    'sample_hap': receipt['hap_sha256'], 'sample_device': receipt['device'],
                                    'sample_box_px': list(box), 'originals': originals})
    return dict(output)


def assess_approvals(rules, observations, identity, pair, observed, source, tree, target_image):
    if not isinstance(observations, list) or any(not isinstance(row, dict)
            or row.keys() != {'target_id', 'frame_px', 'surface'} for row in observations):
        raise ValueError('glass review requires per-button current original regions')
    selected = {row['target_id']: row for row in observations}
    if len(selected) != len(observations) or selected.keys() - {row['target_id'] for row in rules}:
        raise ValueError('glass review expands the approved control scope')
    findings = []
    for rule in rules:
        identifier = rule['target_id']
        row = {'target_id': identifier, 'approval': rule['approval'], 'allowed_differences': sorted(ALLOWED_DIFFERENCES)}
        try:
            bundle = pair['target_observation']['bundle']
            button = _native_button(tree, bundle, identifier)
            enabled = rule['enabled']
            if (button.get('text') != rule['label'] or button.get('enabled') != enabled
                    or button.get('clickable') != enabled):
                findings.append({**row, 'status': 'FAIL', 'reason': 'native label or enabled state differs'})
                continue
            box, delta, source_enabled = _frame_readings(source, tree, button, rule['label'])
            if source_enabled != enabled:
                findings.append({**row, 'status': 'FAIL', 'reason': 'source enabled state differs'})
                continue
            if not contains_box((0, 0, *image_dimensions(target_image)), box):
                raise ValueError('glass button frame is outside the signed screenshot')
            row.update(frame_px=list(box), delta_pt=delta)
            if max(map(abs, delta.values())) > GEOMETRY_TOLERANCE:
                findings.append({**row, 'status': 'FAIL', 'reason': 'button frame exceeds 4.0 pt'})
                continue
            images = rule['originals']
            exact = (identity and identity[:2] == (rule['sample_hap'], rule['sample_device'])
                     and digest(observed['harmony_png']['sha256']) == digest(images['harmony_image']['sha256'])
                     and digest(observed['harmony_xml']['sha256']) == digest(images['harmony_after_tree']['sha256']))
            if exact:
                findings.append({**row, 'status': 'PASS', 'appearance': 'approved_signed_sample',
                                 'disposition': 'PASS_PLATFORM_ADAPTATION'})
                continue
            check = selected.get(identifier)
            if (not check or not identity or check['frame_px'] != list(box)
                    or check['surface'] not in {'meets_reference', 'worse_than_reference'}):
                raise ValueError('current signed frame needs a scoped comparison against the approved glass sample')
            matching = check['surface'] == 'meets_reference'
            findings.append({**row, 'status': 'PASS' if matching else 'FAIL', 'appearance': check['surface'],
                             **({'disposition': 'PASS_PLATFORM_ADAPTATION'} if matching else {})})
        except ValueError as error:
            findings.append({**row, 'status': 'UNRESOLVED', 'reason': str(error)})
    return findings
