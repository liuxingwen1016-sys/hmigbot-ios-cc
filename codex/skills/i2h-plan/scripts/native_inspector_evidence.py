"""Consume native ArkUI runtime properties bound to a protected UI step."""
from functools import lru_cache
from hashlib import sha256
import importlib.util
from pathlib import Path
import re
import shlex
from native_file_evidence import _require, _file, _ref, _time, CONTEXT, HASH, NAME
from native_scenario_evidence import CONTRACT as UI_CONTRACT, checked_layout, focused_window

CONTRACT = 'protected-native-inspector-evidence-v1'
OBSERVATIONS = 'protected-native-inspector-observation-v1'
FIELDS = {'accessibilityText', 'accessibilityGroup', 'accessibilityLevel', 'accessibilityCustomRole',
          'accessibilityDescription', 'checked', 'checkable', 'visible', 'clickable', 'text', 'hint'}


def valid_predicate(value):
    if not isinstance(value, dict) or value.keys() != {'receipt', 'observation', 'node', 'equals'}:
        return False
    if (not isinstance(value['receipt'], str) or not NAME.fullmatch(value['receipt'])
            or not value['receipt'].endswith('.json') or not isinstance(value['observation'], str)
            or not NAME.fullmatch(value['observation'])):
        return False
    return valid_node_expectation(value['node'], value['equals'])


def valid_node_expectation(node, equals):
    return (isinstance(node, dict) and 'type' in node and not node.keys() - {'id', 'type'}
            and isinstance(node['type'], str) and bool(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_:./<>-]{0,127}', node['type']))
            and ('id' not in node or isinstance(node['id'], str) and len(node['id']) <= 128)
            and isinstance(equals, dict) and bool(equals) and not equals.keys() - FIELDS
            and all(isinstance(v, str) and len(v) <= 4096 for v in equals.values()))


@lru_cache(maxsize=1)
def _parser():
    path = Path(__file__).resolve().parents[2] / 'i2h-verify/scripts/arkui_inspector.py'
    spec = importlib.util.spec_from_file_location('_i2h_arkui_inspector_properties', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def _command(row, context, expected):
    argv = row.get('argv')
    _require(isinstance(argv, list) and len(argv) == 5 and Path(argv[0]).is_absolute()
             and Path(argv[0]).name == 'hdc' and argv[1:4] == ['-t', context['device'], 'shell']
             and shlex.split(argv[4]) == expected, 'inspector command differs from approved read-only operation')
    _require(row.get('status') == 'TERMINAL' and type(row.get('exit_code')) is int
             and row['exit_code'] == 0 and row.get('stderr') == '' and isinstance(row.get('stdout'), str),
             'inspector command did not terminate successfully')
    output = row['stdout']
    _require(row.get('stdout_sha256') == sha256(output.encode()).hexdigest(), 'inspector stdout digest changed')
    return output


def _raw(directory, reference):
    _require(isinstance(reference, dict) and reference.keys() == {'path', 'sha256'}
             and isinstance(reference['path'], str) and NAME.fullmatch(reference['path'])
             and reference['path'].endswith('.txt') and isinstance(reference['sha256'], str)
             and HASH.fullmatch(reference['sha256']), 'invalid in-run inspector reference')
    lexical = directory / reference['path']; path = lexical.resolve(strict=True)
    _require(not lexical.is_symlink() and path.parent == directory.resolve() and path.is_file(),
             'inspector output escaped its run')
    raw = path.read_bytes()
    _require(len(raw) <= 4 * 1024 * 1024 and sha256(raw).hexdigest() == reference['sha256'],
             'inspector raw output changed')
    return raw.decode('utf-8')


def _walk(node):
    yield node
    for child in node.get('children', []):
        yield from _walk(child)


def _matches(before, after, native_nodes, predicate):
    selector = predicate['node']
    def controls(tree):
        return [n.get('attributes', {}) for n in _walk(tree)
                if n.get('attributes', {}).get('type') == selector['type']
                and ('id' not in selector or n.get('attributes', {}).get('id') == selector['id'])]
    first, last = controls(before), controls(after)
    if len(first) != 1 or len(last) != 1:
        return False, None
    a, b = first[0], last[0]
    visible = lambda value: value is True or isinstance(value, str) and value == 'true'
    if not visible(a.get('visible')) or not visible(b.get('visible')):
        return False, None
    native_id = a.get('accessibilityId')
    if not isinstance(native_id, str) or not re.fullmatch('[0-9]+', native_id) or b.get('accessibilityId') != native_id:
        return False, None
    matched = [n for n in native_nodes if n['type'] == selector['type']
               and ('id' not in selector or n['attributes']['compid'] == selector['id']) and n['attributes']['ID'] == native_id]
    if len(matched) != 1:
        return False, None
    native = matched[0]['attributes']
    for control in (a, b):
        bounds = re.fullmatch(r'\[(-?[0-9]+),(-?[0-9]+)\]\[(-?[0-9]+),(-?[0-9]+)\]', control.get('bounds', ''))
        if not bounds:
            return False, native
        left, top, right, bottom = map(int, bounds.groups())
        actual = [float(native['left']), float(native['top']), float(native['left']) + float(native['width']),
                  float(native['top']) + float(native['height'])]
        if any(abs(x - y) > 1 for x, y in zip((left, top, right, bottom), actual)):
            return False, native
    return (native.get('visible') == '1' and all(native.get(k) == v for k, v in predicate['equals'].items())), native


def read_window(commands, context, directory, capture, before, after):
    """Replay the owner-checked native property read between two UI captures."""
    _require(len(commands) == 4, 'inspector read requires four native commands')
    parser = _parser()
    window = parser.focused_window(_command(commands[0], context, ['hidumper', '-s', 'WindowManagerService', '-a', '-a']))
    owner = _command(commands[1], context, ['cat', f"/proc/{window['pid']}/cmdline"])
    _require(owner.split('\x00')[0].strip() == context['bundle'], 'inspector process belongs to another app')
    raw = _command(commands[2], context, ['hidumper', '-s', 'WindowManagerService', '-a', f"-w {window['window_id']} -inspector"])
    _require(raw == _raw(directory, capture), 'inspector file differs from actual stdout')
    nodes = parser.parse_inspector(raw, bundle=context['bundle'], window_id=window['window_id'], pid=window['pid'])
    _require(parser.focused_window(_command(commands[3], context, ['hidumper', '-s', 'WindowManagerService', '-a', '-a'])) == window,
             'inspector focus changed during capture')
    for tree in (before, after):
        attrs = focused_window(tree, context['bundle'])['attributes']
        _require(str(attrs.get('hostWindowId')) == str(window['window_id']), 'inspector window differs from UI window')
    return window, nodes


def evaluate(run, scenario, step, predicate):
    _require(valid_predicate(predicate), 'invalid native inspector predicate')
    _require(run.data.get('evidence_contract') == UI_CONTRACT, 'inspector evidence requires native-scenario-v2')
    folder = run.path.parent
    envelope, envelope_ref = _file(folder, predicate['receipt'])
    _require(type(envelope.get('schema_version')) is int and envelope['schema_version'] == 1
             and envelope.get('evidence_contract') == CONTRACT and envelope.get('ui_run_sha256') == run.digest,
             'inspector envelope belongs to another UI run')
    data, data_ref = _ref(folder, envelope['observations']); transcript, transcript_ref = _ref(folder, envelope['transcript'])
    legacy, legacy_ref = _ref(folder, run.data['legacy_receipt'])
    _require(legacy.get('native_inspector_observations') == data_ref, 'UI run does not bind its inspector observations')
    _require(type(data.get('schema_version')) is int and data['schema_version'] == 1
             and data.get('evidence_contract') == OBSERVATIONS and data.get('operations') == 'READ_ONLY',
             'unknown inspector observation contract')
    context = {key: run.data.get(key) for key in CONTEXT}
    _require(all(isinstance(v, str) and v for v in context.values())
             and all(HASH.fullmatch(context[k]) for k in CONTEXT if k not in ('bundle', 'device'))
             and all(data.get('context', {}).get(k) == legacy.get(k) == v for k, v in context.items()),
             'inspector observation UI context differs')
    ui_ref = transcript.get('behavior_manifest', {})
    _require(data.get('run_id') == transcript.get('run_id') and isinstance(data.get('run_id'), str)
             and ui_ref.get('sha256') == run.digest and isinstance(ui_ref.get('path'), str) and Path(ui_ref['path']).is_absolute()
             and transcript.get('device') == context['device'] and transcript.get('bundle') == context['bundle']
             and transcript.get('candidate_installation', {}).get('hap_sha256') == context['hap_sha256']
             and transcript.get('candidate_installation', {}).get('host_handoff_sha256') == context['host_handoff_sha256'],
             'inspector transcript belongs to another protection run or installation')
    _require(transcript.get('may_have_protected_data') is False and transcript.get('formal_main_restored') is True
             and transcript.get('final_stop_confirmed') is True
             and transcript['preflight']['before'] == transcript['preserved_originals'] == transcript['after']
             and bool(transcript['after']), 'inspector protection session has not restored original data')
    suffix = envelope.get('after_read_suffix')
    _require(isinstance(suffix, str) and re.fullmatch('_[A-Za-z0-9_]{1,63}', suffix), 'invalid inspector after-read marker')
    order, rows = data.get('observation_order'), data.get('observations')
    _require(isinstance(order, list) and bool(order) and len(set(order)) == len(order)
             and isinstance(rows, dict) and set(rows) == set(order), 'inspector observations are incomplete')
    observed = {}; previous_last = -1
    for name in order:
        row = rows[name]; case_name, point = row['scenario'], row['step']; case = run.data['cases'][case_name]
        steps = case['passed_steps']; after_step = point + suffix; old_case = legacy['cases'][case_name]
        _require(case['status'] == old_case['status'] == 'PASS' and old_case['passed_steps'] == steps
                 and point in steps and after_step in steps and steps.index(after_step) == steps.index(point) + 1,
                 'inspector capture lacks adjacent passed UI states')
        evidence = case['evidence'][point]
        _require(row['layout'] == {'path': evidence['layout'], 'sha256': evidence['layout_sha256']}, 'inspector UI layout differs')
        before = checked_layout(folder, evidence, context['bundle'])
        after = checked_layout(folder, case['evidence'][after_step], context['bundle'])
        _require(_time(old_case['steps'][point]['ended_at']) <= _time(row['started_at']) <= _time(row['ended_at'])
                 <= _time(old_case['steps'][after_step]['started_at']), 'inspector capture is outside its UI interval')
        first, last = row['command_first'], row['command_last_exclusive']
        _require(type(first) is int and type(last) is int and 0 <= first < last and previous_last <= first
                 and last - first == 4 and last <= len(transcript['commands']), 'invalid inspector command range')
        window, nodes = read_window(transcript['commands'][first:last], context, folder, row['capture'], before, after)
        observed[name] = {'scenario': case_name, 'step': point, 'nodes': nodes, 'before': before, 'after': after,
                          'capture': row['capture'], 'window': window, 'command_end': last}
        previous_last = last
    current = observed.get(predicate['observation'])
    _require(current is not None and current['scenario'] == scenario and current['step'] == step,
             'inspector predicate names another scenario or step')
    matches, native = _matches(current['before'], current['after'], current['nodes'], predicate)
    proof = {'receipt': envelope_ref, 'observations': data_ref, 'transcript': transcript_ref, 'legacy_ui': legacy_ref,
             'ui_run_sha256': run.digest, 'observation': predicate['observation'], 'scenario': scenario, 'step': step,
             'capture': current['capture'], 'window': current['window'], 'command_end': current['command_end'],
             'native_attributes': native, 'scope': 'RUNTIME_PROPERTIES_ONLY'}
    return proof, None if matches else 'NATIVE_INSPECTOR_PREDICATE_NOT_OBSERVED'
