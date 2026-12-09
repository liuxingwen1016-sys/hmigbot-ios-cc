"""Check clock-derived picker defaults against the approved elapsed-time rule."""
from datetime import datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .ios_alignment import read_ref
from .ios_ui_dispatch import digest


METHOD = 'capture-relative-calendar-default-v1'


def _clock(value):
    if not isinstance(value, str):
        return None
    try:
        if value.endswith('Z'):
            value = value[:-1] + '+00:00'
        result = datetime.fromisoformat(value)
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def _source_clock(root, rule, baseline):
    capture_ref = rule['ios_capture']
    capture = json.loads(read_ref(root, capture_ref))
    evidence = json.loads(read_ref(root, rule['ios_runtime_evidence']))
    identity = (baseline['page_id'], baseline['state_id'], baseline['device'])
    if (evidence.get('runtime_available') is not True
            or digest(evidence.get('capture_sha256')) != digest(capture_ref['sha256'])
            or digest(evidence.get('screenshot_sha256')) != digest(baseline['png_sha256'])
            or digest(evidence.get('ui_json_sha256')) != digest(baseline['ui_json_sha256'])
            or any(tuple(row.get(key) for key in ('page_id', 'state_id', 'device')) != identity
                   for row in (capture, evidence))):
        raise ValueError('source default clock differs from the approved runtime capture')
    stamp = _clock(capture.get('captured_at'))
    if stamp != _clock(evidence.get('captured_at')) or stamp != _clock(baseline.get('captured_at')):
        raise ValueError('source default clock does not bind the approved capture time')
    return stamp.isoformat() if stamp is not None else None


def build_rules(root, entries, frame_index):
    """Validate the source rule, scope and original clock evidence before Plan approval."""
    if not isinstance(entries, dict) or not entries or entries.keys() - frame_index.keys():
        raise ValueError('rolling calendar must use approved comparison IDs')
    fields = {'source_spec', 'offset_seconds', 'ios_timezone', 'harmony_timezone', 'ios_capture',
              'ios_runtime_evidence', 'ios_picker_label', 'harmony_controls', 'harmony_landing_step'}
    rules = {}
    for cid, row in entries.items():
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError('rolling calendar requires a source rule, clocks and default-state controls')
        pair, _ = frame_index[cid]
        predicate = pair.get('target_observation') or {}
        controls = row['harmony_controls']
        if (pair.get('arrival_mode') != 'formal' or type(row['offset_seconds']) is not int
                or not 0 < row['offset_seconds'] <= int(timedelta.max.total_seconds())
                or not isinstance(controls, list) or len(controls) != 2
                or not all(isinstance(key, str) and key.strip() for key in controls)
                or len(set(controls)) != 2
                or set(controls) - {item.get('id') for item in predicate.get('present', ())}
                or not all(isinstance(row[key], str) and row[key].strip() for key in
                           ('ios_picker_label', 'harmony_landing_step', 'ios_timezone', 'harmony_timezone'))):
            raise ValueError('rolling calendar must bind a formal default scenario and its native controls')
        try:
            ZoneInfo(row['ios_timezone'])
            ZoneInfo(row['harmony_timezone'])
        except ZoneInfoNotFoundError as exc:
            raise ValueError('rolling calendar requires recorded IANA capture zones') from exc
        read_ref(root, row['source_spec'])
        rules[cid] = {**row, 'ios_observed_at': _source_clock(root, row, pair['baseline'])}
    return rules


def current_landing(root, rule, arrival, observed):
    """Read the clock from the same signed arrival and original frame being assessed."""
    if not arrival or not arrival.get('landing_evidence'):
        return None
    from .ios_stage1_visual_gate import _checked_json, _spec_reference

    ref = arrival['landing_evidence']
    landing = _checked_json(root, ref)
    if ((landing.get('pair_id'), landing.get('state'), landing.get('step'), landing.get('comparison_id')) != (
            arrival['pair_id'], arrival['declared_state_id'], rule['harmony_landing_step'], observed['comparison_id'])
            or landing.get('screen') != observed['harmony_png']
            or landing.get('after_tree') != observed['harmony_xml']):
        return None

    def _control_values(observation):
        matches = observation.get('matched', ())
        required = set(rule['harmony_controls'])
        values = [(row['id'], row.get('text')) for row in matches if row.get('id') in required]
        return sorted(values) if len(values) == len(required) and {key for key, _ in values} == required else []

    before = _control_values(arrival.get('pre_capture_observation', {}))
    after = _control_values(arrival.get('page_state_observation', {}))
    if not before or before != after:
        return None
    return {'observed_at': landing.get('observed_at'), 'ref': _spec_reference(ref)}


def assess_default(rule, landing, ios_value, harmony_value):
    result = {'method': METHOD, 'offset_seconds': rule['offset_seconds']}
    clocks = {
        'ios': _clock(rule.get('ios_observed_at')),
        'harmony': _clock((landing or {}).get('observed_at')),
    }
    if not all(clocks.values()):
        return {**result, 'status': 'UNRESOLVED', 'reason': 'default-state capture clock or frame binding missing'}
    expected = {}
    actual = {'ios': ios_value, 'harmony': harmony_value}
    try:
        for side, stamp in clocks.items():
            due = stamp.astimezone(timezone.utc) + timedelta(seconds=rule['offset_seconds'])
            expected[side] = due.astimezone(ZoneInfo(rule[f'{side}_timezone'])).replace(
                tzinfo=None, second=0, microsecond=0,
            )
    except (OverflowError, ZoneInfoNotFoundError):
        return {**result, 'status': 'UNRESOLVED', 'reason': 'capture clock cannot project the approved default'}
    if expected['ios'] != actual['ios']:
        outcome = {'status': 'UNRESOLVED', 'reason': 'source capture does not establish the approved relative default'}
    elif expected['harmony'] != actual['harmony']:
        outcome = {'status': 'FAIL', 'reason': 'target differs from the approved relative default'}
    else:
        outcome = {'status': 'PASS'}
    return {
        **result, **outcome,
        'expected': {side: due.isoformat(timespec='minutes') for side, due in expected.items()},
        'clocks': {side: {'timestamp': stamp.isoformat(), 'timezone': rule[f'{side}_timezone']}
                   for side, stamp in clocks.items()},
        'source_spec': rule['source_spec'], 'ios_capture': rule['ios_capture'], 'harmony_landing': landing['ref'],
    }
