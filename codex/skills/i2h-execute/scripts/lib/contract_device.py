"""Adapter from source scenarios to existing HDevice and ScenarioRecorder.

No hidden app entry, data reset, fake provider, model verdict or UI SDK scanner.
Only explicitly requested signed-app runs operate a device. Captured screenshots
are not visual verdicts; the existing CHECK-3/5 contracts remain authoritative.
"""
import json
from pathlib import Path
import sys
import shutil
import time
from copy import deepcopy

from .ios_ui_dispatch import json_bytes, sha256

SKILLS = Path(__file__).resolve().parents[3]


def source_scenarios(plan):
    scenarios = deepcopy(plan['source_expectations']['scenarios'])
    for scenario in scenarios:
        for step in scenario['steps']:
            step['expect'] = step.get('ui_expect',step['expect'])
    return scenarios


def require_source_observation(value,expected):
    from .contract_conversion import _strict_equal
    if not all(k in value and _strict_equal(v,value[k]) for k,v in expected.items()):
        raise AssertionError('source native assertion failed')


def dependencies():
    return [Path(__file__), *sorted((SKILLS/'visual-verify-speed/scripts/vvs').glob('*.py')),
            SKILLS/'i2h-plan/scripts/native_scenario_evidence.py',
            SKILLS/'i2h-verify/scripts/uitest_scenario.py']


def _helpers():
    for path in (SKILLS/'i2h-plan/scripts', SKILLS/'i2h-verify/scripts',
                 SKILLS/'visual-verify-speed/scripts'):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    from native_scenario_evidence import active_layout_attributes, _selector_matches, _attribute_bool
    from native_form_refresh import _bounds
    from uitest_scenario import ScenarioRecorder
    from vvs.hdevice import HDevice, subprocess_backend
    return active_layout_attributes, _selector_matches, _attribute_bool, _bounds, ScenarioRecorder, HDevice, subprocess_backend


def _locations(tree, bundle, selector):
    active, matches, *_ = _helpers()
    return [row for row in active(tree, bundle) if matches(row, selector)]


def observe(tree, bundle, bindings):
    result = {}
    _, _, boolean, *_ = _helpers()
    for name, binding in bindings.items():
        attribute = binding.get('attribute')
        if attribute not in {'exists', 'text', 'checked', 'enabled'}:
            raise ValueError('device observation needs an explicit native attribute')
        rows = _locations(tree, bundle, binding['selector'])
        if attribute == 'exists':
            if len(rows) > 1:
                raise ValueError('ambiguous native visibility observation')
            result[name] = bool(rows)
        else:
            if len(rows) != 1:
                raise ValueError('native observation must identify one active control')
            result[name] = rows[0].get('text', '') if attribute == 'text' else boolean(rows[0], attribute)
    return result


def drive(device, tree, bundle, action, value, purpose):
    operation = action.get('operation')
    if operation not in {'click', 'long_press', 'input_text', 'back', 'observe'}:
        raise ValueError('device action needs an explicit operation')
    rows = _locations(tree, bundle, action['selector'])
    if len(rows) != 1:
        raise ValueError('native action must identify one active control')
    if operation == 'observe':
        return
    if operation == 'back':
        device.back(purpose)
        return
    _, _, _, bounds, *_ = _helpers()
    left, top, right, bottom = bounds(rows[0])
    if str(rows[0].get('enabled', 'true')).lower() == 'false':
        raise ValueError('cannot operate a disabled control')
    xy = (round((left+right)/2), round((top+bottom)/2))
    if operation == 'click':
        device.tap(*xy, purpose)
    elif operation == 'long_press':
        device.long_press(*xy,purpose)
    else:
        if not isinstance(value, str):
            raise ValueError('real native input requires source text, not a model result')
        device.input_text(value, purpose, xy=xy)


def execute(root, work, plan, bindings, handoff_path, hdc='hdc', timeout=120):
    from .contract_conversion import _file, _business_result
    from .host_verify_handoff import validate, _observed_identity
    raw_handoff = _file(root, handoff_path).read_bytes()
    handoff = json.loads(raw_handoff)
    identity = validate(root, handoff)
    if plan.get('expected_bundle_id') and identity['bundle'] != plan['expected_bundle_id']:
        raise ValueError('signed device bundle differs from approved source-first identity')
    scenarios = source_scenarios(plan)
    if not scenarios:
        raise ValueError('no source-owned device scenarios; do not fabricate device coverage')
    active, matches, boolean, bounds, Recorder, Device, backend = _helpers()
    command_rows = []
    deadline = time.monotonic()+timeout
    def captured(argv, command_timeout):
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise TimeoutError('source-bound native run deadline exceeded')
        command_timeout = min(command_timeout,remaining)
        index = len(command_rows)
        row = {'argv': argv, 'timeout': command_timeout}
        command_rows.append(row)
        try:
            code, stdout, stderr = backend(argv, command_timeout)
        except BaseException as exc:
            row.update(error=type(exc).__name__)
            raise
        for name, data in [('stdout',stdout or b''),('stderr',stderr or b'')]:
            filename = f'command-{index:04d}.{name}.bin'
            (work/filename).write_bytes(data)
            row[name] = {'path': filename, 'sha256': sha256(data)}
        row['exit_code'] = code
        return code, stdout, stderr
    device = Device(identity['device'], identity['bundle'], hdc=hdc, backend=captured)
    context = {'device':identity['device'], 'bundle':identity['bundle'], 'hap_sha256':identity['hap_sha256'],
               'runner_sha256':sha256(Path(__file__).read_bytes()), 'fixture_sha256':sha256(json_bytes(plan))}
    recorder = Recorder(work, context, [s['id'] for s in scenarios])
    observations, error = [], None
    try:
        raw = device.shell('bm dump -n ' + identity['bundle'], purpose='signed_identity_before')
        _observed_identity(raw.decode(), identity['bundle'], identity['version_code'])
        for scenario_index,scenario in enumerate(scenarios):
            recorder.fixture(scenario['id'], ready=True)
            with recorder.case(scenario['id']):
                for index, step in enumerate(scenario['steps']):
                    tag = scenario['id'] + '-' + str(index)
                    before = device.dump(tag + '-before')
                    (work/(tag+'-before.json')).write_bytes(before.raw)
                    drive(device, json.loads(before.raw), identity['bundle'],
                          bindings['ui_bindings']['actions'][step['action']], step.get('value',''), tag)
                    after = device.dump(tag + '-after')
                    layout = work/(tag+'-after.json')
                    layout.write_bytes(after.raw)
                    (work/(tag+'.png')).write_bytes(device.screencap(tag))
                    value = observe(json.loads(after.raw), identity['bundle'], {
                        k:bindings['ui_bindings']['observations'][k] for k in step['expect']})
                    row = {'scenario':scenario['id'], 'step':step['id'], 'observed':value}
                    observations.append(row)
                    # The actual driver cannot choose/modify the expected result.
                    require_source_observation(value,step['expect'])
                    recorder.step(step['id'], layout, checkpoint=step['action'])
                if scenario_index == len(scenarios)-1:
                    raw = device.shell('bm dump -n ' + identity['bundle'], purpose='signed_identity_after')
                    _observed_identity(raw.decode(), identity['bundle'], identity['version_code'])
                    if validate(root, handoff) != identity or _file(root, handoff_path).read_bytes() != raw_handoff:
                        raise ValueError('signed installation changed during native execution')
    except Exception as exc:
        error = {'reason':type(exc).__name__, 'detail':str(exc)}
    (work/'commands.json').write_bytes(json_bytes(command_rows))
    (work/'observations.json').write_bytes(json_bytes(observations))
    (work/'handoff.json').write_bytes(raw_handoff)
    if error:
        result = {'status':'FAIL', 'assertions':len(observations), **error}
    else:
        result = _business_result(json_bytes(observations), scenarios, 0)
    return {**result, 'identity':identity, 'handoff':{'path':handoff_path, 'sha256':sha256(raw_handoff)},
            'scope':'SOURCE_SCENARIOS_ON_SIGNED_DEVICE_NOT_FULL_CHECK5_OR_VISUAL',
            'device_commands':len(command_rows), 'visual_verified':False,
            'hdc_executable':({'path':str(Path(shutil.which(hdc) or hdc).resolve()),
                               'sha256':sha256(Path(shutil.which(hdc) or hdc).read_bytes())}
                              if Path(shutil.which(hdc) or hdc).is_file() else None)}


def replay(root, directory, plan, bindings, detail):
    from .contract_conversion import _file, _business_result
    from .host_verify_handoff import validate
    raw = _file(root, detail['handoff']['path']).read_bytes()
    if sha256(raw) != detail['handoff']['sha256'] or validate(root,json.loads(raw)) != detail['identity']:
        raise ValueError('native receipt belongs to a different signed installation')
    rows = json.loads((directory/'observations.json').read_bytes())
    if detail['status'] != 'PASS':
        return 'FAIL'
    derived = []
    scenarios = source_scenarios(plan)
    for scenario in scenarios:
        for index, step in enumerate(scenario['steps']):
            tree = json.loads((directory/(scenario['id']+'-'+str(index)+'-after.json')).read_bytes())
            value = observe(tree, detail['identity']['bundle'],
                            {k:bindings['ui_bindings']['observations'][k] for k in step['expect']})
            derived.append({'scenario':scenario['id'],'step':step['id'],'observed':value})
    if derived != rows or _business_result(json_bytes(rows),scenarios,0)['status'] != 'PASS':
        raise ValueError('native observations disagree with source assertions or original trees')
    return 'PASS'
