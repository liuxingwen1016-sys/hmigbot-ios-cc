"""Approved confirmation styles and replay of the first signed local witness."""
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import shlex

from . import ios_ui_relationships as ui
from .ios_ui_delivery_gate import _project_file
from .ios_ui_dispatch import checked_artifact, digest
from .visual_review_reuse import image_dimensions


CONTRACT = 'native-confirmation-style-v1'
TOLERANCE = ui.GEOMETRY_TOLERANCE
ADAPTABLE = {
    'material': 'system blur and refraction intensity',
    'outline': 'subtle outline',
    'arrow_tip': 'arrow tip roundness',
}
FEATURES = frozenset({'text_legibility', 'typography', 'action_legibility', *ADAPTABLE})
ARROW_DIRECTION = {'bottom': 'down', 'top': 'up', 'left': 'left', 'right': 'right'}
TEXT_ROLES = ('title', 'body', 'action')


def _one(rows, what):
    matches = list(rows)
    if len(matches) != 1:
        raise ValueError(f'confirmation style requires one {what}; observed {len(matches)}')
    return matches[0]


def _frame(match):
    return ui.rect(tuple(float(match[index]) for index in range(3, 7)))


def _metrics(frames, width):
    panel, title, body, action = (frames[key] for key in ('panel', *TEXT_ROLES))
    return {
        'panel_width': panel[2]-panel[0], 'panel_height': panel[3]-panel[1], 'panel_top': panel[1],
        'panel_center_x': ui.center(panel)[0]-width/2,
        'title_left_inset': title[0]-panel[0], 'title_top_inset': title[1]-panel[1],
        'title_line_frame': title[3]-title[1], 'title_to_body': body[1]-title[3],
        'body_left_inset': body[0]-panel[0], 'body_right_inset': panel[2]-body[2],
        'body_line_frame': body[3]-body[1], 'body_to_action': action[1]-body[3],
        'action_left_inset': action[0]-panel[0], 'action_right_inset': panel[2]-action[2],
        'action_bottom_inset': panel[3]-action[3], 'action_height': action[3]-action[1],
    }


def derive_style(root, pair, frame, style):
    """Bind author-specified traits to verified native facts and approved originals."""
    if not isinstance(style, dict) or set(style) != {'spec', 'texts', 'arrow', 'typography'}:
        raise ValueError('confirmation style requires spec, texts, arrow and typography')
    spec = style['spec']
    if not isinstance(spec, dict) or set(spec) != {'path', 'sha256', 'lines'}:
        raise ValueError('confirmation style requires a spec section reference')
    spec_path = _project_file(root, spec['path'])
    if not spec_path.is_relative_to(root/'spec/baseline/ui'):
        raise ValueError('confirmation style page spec must be under spec/baseline/ui')
    lines = checked_artifact(spec_path, spec['sha256']).decode().splitlines()
    start, stop = spec['lines']
    if (type(start) is not int or type(stop) is not int or not 1 <= start <= stop <= len(lines)
            or not any(pair['state_id'] in line for line in lines[start-1:stop])):
        raise ValueError('confirmation style spec section does not name the approved state')
    texts = style['texts']
    if (not isinstance(texts, dict) or set(texts) != set(TEXT_ROLES)
            or any(not isinstance(value, str) or not value.strip() for value in texts.values())):
        raise ValueError('confirmation style needs title, body and action text')
    arrow = style['arrow']
    if (not isinstance(arrow, dict) or set(arrow) != {'side', 'direction', 'alignment', 'basis'}
            or arrow.get('side') not in ARROW_DIRECTION or arrow['direction'] != ARROW_DIRECTION[arrow['side']]
            or arrow['alignment'] != 'center' or arrow['basis'] != 'source_image_observation'):
        raise ValueError('confirmation arrow semantics need an explicit source screenshot observation')
    typography = style['typography']
    if not isinstance(typography, dict) or set(typography) != set(TEXT_ROLES):
        raise ValueError('confirmation style needs typography provenance for every text role')
    for value in typography.values():
        if not isinstance(value, dict) or value.get('basis') not in {'source_code', 'rendered_estimate', 'system_default'}:
            raise ValueError('unknown confirmation typography provenance')
        fields = {'basis'} if value['basis'] == 'system_default' else {'basis', 'font_size_pt', 'line_height_pt'}
        if set(value) != fields or any(type(value[key]) not in (int, float) or not 0 < value[key] <= 100
                                      for key in fields-{'basis'}):
            raise ValueError('font and line height estimates must keep their measurement basis')
    baseline = pair['baseline']
    if frame.get('ios_region_px') is not None or baseline.get('evidence_kind') != 'ios-accessibility-json':
        raise ValueError('confirmation style requires a full native source comparison')
    raw = checked_artifact(_project_file(root, baseline['ui_json_path']), baseline['ui_json_sha256'])
    tree = json.loads(raw)
    description = tree.get('debug_description')
    layers = ui._ios_confirmation_layers(description) if isinstance(description, str) else None
    if layers is None:
        raise ValueError('approved source does not establish a unique confirmation Popover and Sheet')
    native, (_, popover_line, sheet_line, stop), popup, title = layers
    if title != texts['title']:
        raise ValueError('confirmation title differs from the native source sheet')
    selectors = [row for row in pair['target_observation']['present'] if row.get('text') == texts['action']]
    action_selector = _one(selectors, 'approved confirmation action selector')
    view, objects = ui.collect_ios(tree)
    sheet = _frame(ui.XCUI_NODE.match(native[sheet_line]))
    exterior = _frame(popup)
    if not sheet or not exterior or not ui.contains_box(exterior, sheet):
        raise ValueError('confirmation exterior and sheet frames are inconsistent')
    frames = {'panel': sheet}
    indexes = {}
    for role, text in texts.items():
        anchor = _one((node for node in objects if node.label == text
                       and node.role == ('button' if role == 'action' else 'text') and node.tree_path
                       and sheet_line < node.tree_path[0] < stop), role)
        if not ui.contains_box(sheet, anchor.box):
            raise ValueError('source confirmation control is clipped')
        frames[role] = anchor.box
        indexes[role] = anchor.tree_path[0]+1
    background = ui.confirmation_background_rows(root, pair)
    if not background:
        raise ValueError('confirmation style needs a source data witness for cancellation equivalence')
    return {
        **style, 'source_viewport_pt': view, 'source_native_frames_pt': frames,
        'source_native_metrics_pt': _metrics(frames, view[2]-view[0]),
        'source_native_tree_lines': {'popover': popover_line+1, 'panel': sheet_line+1, **indexes},
        'source_popover_bounds_pt': exterior, 'target_action': action_selector,
        'background_rows': background,
    }


def _native_panel(tree, pair, style):
    native = ui._window_contract()
    predicate = pair['target_observation']
    window = native.focused_window(tree, predicate['bundle'])
    attributes = window['attributes']
    records = native._visible_window_records(window, attributes['bundleName'], attributes.get('hostWindowId'))
    active = native._active_modal_index(records)
    observed = native.observe_state(tree, predicate, include_active_layer=True,
                                    background_rows=style['background_rows'])
    if active is None or observed['active_layer']['type'] != 'Popup':
        raise ValueError('confirmation style requires the active Popup')
    elements = native._subtree(records, active)[1:]
    controls = {}
    for role, text in style['texts'].items():
        controls[role] = _one((
            index for index in elements if records[index]['attributes'].get('type') == (
                'Button' if role == 'action' else 'Text')
            and (native._selector_matches(records[index]['attributes'], style['target_action']) if role == 'action'
                 else records[index]['attributes'].get('text') == text)
        ), f'active native {role}')
    action = records[controls['action']]['attributes']
    if action.get('enabled') not in (True, 'true') or action.get('clickable') not in (True, 'true'):
        raise ValueError('confirmation action is not enabled and clickable')

    def ancestors(index):
        found = []
        while (index := records[index]['direct_parent']) is not None and index != active:
            found.append(index)
        return found

    title, body, button = (ancestors(controls[role]) for role in TEXT_ROLES)
    panel = next((index for index in title if index in body and index in button), None)
    if panel is None:
        raise ValueError('confirmation children have no common visible panel inside the Popup')
    frames = {}
    for key, index in {'panel': panel, **controls}.items():
        attrs = records[index]['attributes']
        frame = ui.hdc_rect(attrs.get('bounds'))
        if frame is None or frame != ui.hdc_rect(attrs.get('origBounds')):
            raise ValueError(f'confirmation native {key} is clipped or has no original bounds')
        frames[key] = frame
    if not all(ui.contains_box(frames['panel'], frames[role]) for role in TEXT_ROLES):
        raise ValueError('confirmation control is outside the native panel')
    view, _ = ui.collect_harmony(tree, expected_bundle=predicate['bundle'])
    if view is None or not ui.contains_box(view, frames['panel']):
        raise ValueError('confirmation panel is outside the target viewport')
    return view, frames


def measure_geometry(tree, pair, style):
    viewport, boxes = _native_panel(tree, pair, style)
    source = style['source_viewport_pt']
    width, height = source[2]-source[0], source[3]-source[1]
    projected = {name: ui.project_box(box, viewport, width, height) for name, box in boxes.items()}
    expected = {name: ui.project_box(box, source, width, height)
                for name, box in style['source_native_frames_pt'].items()}
    baseline = _metrics(expected, width)
    current = _metrics(projected, width)
    measurements = {key: {'source_pt': round(value, 6), 'target_pt': round(current[key], 6),
                          'delta_pt': round(current[key]-value, 6),
                          'pass': abs(current[key]-value) <= TOLERANCE} for key, value in baseline.items()}
    return viewport, boxes, measurements


def _check_ref(root, ref):
    return checked_artifact(_project_file(root, ref['path']), ref['sha256'])


def _approved_adaptation(root, ref, pair, observed, identity, scope):
    approval = json.loads(_check_ref(root/'spec', ref))
    hap, device, _ = identity
    if (approval.get('version'), approval.get('status'), approval.get('decision'),
            approval.get('geometry_tolerance_pt'), approval.get('device')) != (
            1, 'USER_APPROVED', 'allow_popup_material_and_outline_differences_in_bound_pairs', TOLERANCE, device):
        raise ValueError('confirmation sample requires an explicit local human approval')
    if not isinstance(approval.get('confirmation_ref'), str) or not approval['confirmation_ref'].strip():
        raise ValueError('confirmation sample is missing the human confirmation reference')
    if digest(approval['signed_hap']['sha256']) != hap:
        raise ValueError('confirmation sample belongs to a different signed HAP')
    image_dimensions(_check_ref(root, approval['approved_visual_example']))
    for key in ('signed_hap', 'spec', 'ui_plan'):
        _check_ref(root, approval[key])
    reviewed_scope = json.loads(_check_ref(root, approval['scope']))
    reviewed_pair = _one((row for row in reviewed_scope['pairs'] if row['pair_id'] == pair['pair_id']),
                         'human-approved scope pair')
    if reviewed_pair != pair or reviewed_scope['inventory_sha256'] != scope['inventory_sha256']:
        raise ValueError('confirmation sample was approved for a different scope or state')
    state = _one((row for row in approval['states'] if row['id'] == observed['comparison_id']), 'approved sample state')
    if (state.get('state'), state.get('region'), state.get('appearance_verdict')) != (
            pair['state_id'], 'foreground_confirmation_popup', 'PASS_PLATFORM_ADAPTATION'):
        raise ValueError('confirmation approval does not cover this popup region')
    refs = {'ios_png': pair['baseline']['png_sha256'], 'harmony_png': observed['harmony_png']['sha256'],
            'harmony_tree': observed['harmony_xml']['sha256']}
    for key, expected in refs.items():
        if digest(state[key]['sha256']) != digest(expected):
            raise ValueError('confirmation approval originals differ from the currently compared originals')
        _check_ref(root, state[key])
    if not isinstance(approval['accepted_differences'], list) or not set(approval['accepted_differences']) <= set(ADAPTABLE.values()):
        raise ValueError('confirmation approval contains an unsupported appearance exception')
    return {key for key, text in ADAPTABLE.items() if text in approval['accepted_differences']}


def _verify_arrow(reviewed, style, viewport, panel, image):
    """The renderer observation supplies points in the original target image."""
    arrow = reviewed['arrow']
    expected = style['arrow']
    if not isinstance(arrow, dict) or set(arrow) != {'side', 'direction', 'base_px', 'tip_px'}:
        raise ValueError('confirmation review needs the rendered arrow side, direction, base and tip')
    if (arrow['side'], arrow['direction']) != (expected['side'], expected['direction']):
        return False
    pixel_width, pixel_height = image_dimensions(image)
    width = style['source_viewport_pt'][2] - style['source_viewport_pt'][0]
    height = style['source_viewport_pt'][3] - style['source_viewport_pt'][1]
    base, tip = (arrow[key] for key in ('base_px', 'tip_px'))
    for point in (base, tip):
        if (not isinstance(point, list) or len(point) != 2 or
                any(type(value) not in (int, float) or not math.isfinite(value) for value in point)
                or not 0 <= point[0] < pixel_width or not 0 <= point[1] < pixel_height):
            raise ValueError('confirmation arrow observations must mark points in the original image')
    projected = ui.project_box(panel, viewport, width, height)
    normal_axis = 1 if arrow['side'] in {'top', 'bottom'} else 0
    transverse_axis = 1-normal_axis
    positive = arrow['side'] in {'bottom', 'right'}
    edge = projected[normal_axis+(2 if positive else 0)]
    center = ui.center(projected)[transverse_axis]
    scales = width/pixel_width, height/pixel_height
    start, end = ([point[i]*scales[i] for i in (0, 1)] for point in (base, tip))
    protrusion = (end[normal_axis]-start[normal_axis]) * (1 if positive else -1)
    return (protrusion > 0 and abs(start[normal_axis]-edge) <= TOLERANCE
            and abs(start[transverse_axis]-center) <= TOLERANCE and abs(end[transverse_axis]-center) <= TOLERANCE
            and (end[normal_axis]-edge)*(1 if positive else -1) > 0)


def _cancel(root, witness, pair, style, panel, viewport, identity):
    _, device, _ = identity
    command = json.loads(_check_ref(root/'spec', witness['command']))
    argv = command['argv']
    if (not isinstance(argv, list) or len(argv) < 5 or Path(argv[0]).name != 'hdc'
            or argv[1:4] != ['-t', device, 'shell']
            or (command.get('status'), command.get('exit_code')) != ('TERMINAL', 0)
            or command.get('stdout', '').strip() != 'No Error' or command.get('stderr', '').strip()
            or sha256(command['stdout'].encode()).hexdigest() != digest(command['stdout_sha256'])):
        raise ValueError('confirmation cancellation must replay a successful native action on the bound device')
    action = shlex.split(argv[4]) if len(argv) == 5 else argv[4:]
    if action[:3] == ['uitest', 'uiInput', 'click'] and len(action) == 5:
        x, y = (int(value) for value in action[3:])
        if (not (viewport[0] <= x < viewport[2] and viewport[1] <= y < viewport[3])
                or (panel[0] <= x <= panel[2] and panel[1] <= y <= panel[3])):
            raise ValueError('outside dismissal action must hit the visible viewport outside the confirmation panel')
    elif action != ['uitest', 'uiInput', 'keyEvent', 'Back']:
        raise ValueError('confirmation cancellation requires Back or a native outside click')
    clocks = tuple(datetime.fromisoformat(value) for value in (
        witness['popup_observed_at'], command['started_at'], command['ended_at'], witness['closed_observed_at']))
    if any(value.tzinfo is None for value in clocks) or not clocks[0] <= clocks[1] <= clocks[2] <= clocks[3]:
        raise ValueError('native cancellation action is not bracketed by observations')
    tree = json.loads(_check_ref(root/'spec', witness['closed_tree']))
    native = ui._window_contract()
    predicate = pair['target_observation']
    window = native.focused_window(tree, predicate['bundle'])
    attrs = window['attributes']
    records = native._visible_window_records(window, attrs['bundleName'], attrs.get('hostWindowId'))
    if attrs.get('pagePath') != predicate['page_path'] or native._active_modal_index(records) is not None:
        raise ValueError('cancel did not return to the approved unobscured native route')
    if not style['background_rows']:
        raise ValueError('cancellation lacks an approved native data witness')
    native._verify_background_rows(records, style['background_rows'])


def check_confirmation(root, task, reviewed, runtime, tree, observed, pair, identity, plan, scope, image):
    style = task['style']
    viewport, boxes, measurements = measure_geometry(tree, pair, style)
    facts = {'measurements_pt': measurements, 'geometry_tolerance_pt': TOLERANCE}
    if any(not row['pass'] for row in measurements.values()):
        return {'status': 'FAIL', 'reason': 'confirmation panel or text/action frame exceeds tolerance', **facts}
    if not isinstance(reviewed, dict) or reviewed.get('plan_sha256') != plan['sha256']:
        raise ValueError('confirmation requires a paired original-image review bound to its plan')
    if not _verify_arrow(reviewed, style, viewport, boxes['panel'], image):
        return {'status': 'FAIL', 'reason': 'rendered confirmation arrow side, direction or centering differs', **facts}
    features = reviewed.get('features')
    if (not isinstance(features, dict) or set(features) != FEATURES
            or any(value not in ('PASS', 'FAIL', 'UNVERIFIED', 'PLATFORM_DIFFERENCE') for value in features.values())):
        raise ValueError('confirmation review requires all explicit local appearance features')
    if any(value == 'FAIL' or (value == 'PLATFORM_DIFFERENCE' and key not in ADAPTABLE)
           for key, value in features.items()):
        return {'status': 'FAIL', 'reason': 'mandatory confirmation appearance differs', **facts}
    if 'UNVERIFIED' in features.values() or runtime is None or identity is None:
        raise ValueError('confirmation appearance or same-install cancellation evidence is incomplete')
    hap, device, run = identity
    proof = json.loads(_check_ref(root/'spec', runtime))
    bindings = {'contract': CONTRACT, 'hap_sha256': hap, 'device_id': device, 'capture_run_id': run,
                'comparison_id': observed['comparison_id'], 'harmony_image_sha256': digest(observed['harmony_png']['sha256']),
                'harmony_tree_sha256': digest(observed['harmony_xml']['sha256'])}
    if any(proof.get(key) != value for key, value in bindings.items()):
        raise ValueError('confirmation runtime must bind the current signed HAP, run, state, image and native tree')
    differences = {key for key, value in features.items() if value == 'PLATFORM_DIFFERENCE'}
    if differences:
        if 'appearance_approval' not in proof:
            raise ValueError('confirmation material differences need a bound human sample')
        allowed = _approved_adaptation(root, proof['appearance_approval'], pair, observed, identity, scope)
        if not differences <= allowed:
            raise ValueError('observed confirmation difference is outside the human-approved local sample')
    _cancel(root, proof['cancellation'], pair, style, boxes['panel'], viewport, identity)
    return {'status': 'PASS', 'region': 'foreground_confirmation_popup', 'runtime': runtime,
            'accepted_local_differences': sorted(differences), 'unchanged_background_rows_after_cancel': style['background_rows'],
            **facts}
