#!/usr/bin/env python3
"""Replay evidence before starting device work in the installed migration flow."""
from __future__ import annotations

import argparse
import ast
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import shlex
import subprocess
import sys

SKILLS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SKILLS / 'i2h-execute/scripts'), str(SKILLS / 'i2h-plan/scripts')]

from acceptance_plan import DEFAULT_PLAN, approved_plan, load_run
from lib.host_verify_handoff import HANDOFF, validate
from lib.ios_stage1_summary import read_visual
from lib.ios_stage1_visual_gate import visual_passed
from lib.ios_ui_delivery_gate import _project_file
from native_scenario_evidence import CONTRACT, checked_layout, focused_window, observe_state
from uitest_action import _bounds, control_fits_viewport


DRIVER_PROBES = ('back', 'text_input', 'menu', 'scroll', 'time_boundary', 'wheel')
TARGET_PROBES = ('back', 'search', 'detail', 'edit', 'wheel')
ACTION_KINDS = {
    'back': {'keyEvent'}, 'text_input': {'inputText'}, 'search': {'inputText'},
    'menu': {'click', 'longClick'}, 'scroll': {'swipe'}, 'time_boundary': {'click', 'swipe'},
    'wheel': {'swipe'}, 'detail': {'click'}, 'edit': {'click'},
}
DRIVER_ARTIFACTS = (
    'i2h-verify/scripts/uitest_action.py', 'i2h-verify/scripts/uitest_checkpoint.py',
    'i2h-verify/scripts/uitest_scenario.py', 'i2h-plan/scripts/native_scenario_evidence.py',
    'i2h-verify/scripts/runtime_admission.py',
)


def _installation(root, device):
    path = _project_file(root, HANDOFF)
    handoff = json.loads(path.read_bytes())
    identity = validate(root, handoff)
    if identity['device'] != device:
        raise ValueError('host installation belongs to a different device')
    return handoff, identity


def check5_admission(root, device):
    root = root.resolve()
    handoff, identity = _installation(root, device)
    scope = _project_file(root, handoff['scope']['path'])
    visual, archive, requires_smoke = read_visual(root, scope.read_bytes(), None)
    if visual is None or not visual_passed(visual, requires_smoke):
        raise ValueError('full CHECK-5 requires a current strict visual PASS before running the device suite')
    if any((pair['device_id'], pair['hap_sha256']) != (device, identity['hap_sha256'])
           for pair in visual['pairs']):
        raise ValueError('strict visual evidence and host installation use different HAPs or devices')
    return {'status': 'PASS', 'admission': 'check5', **identity, 'visual_scope': handoff['scope'],
            'visual_archive': archive, 'visual_comparison_sha256': visual['report_sha256']}


def _file_ref(root, ref):
    raw = _project_file(root, ref['path']).read_bytes()
    if sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError(f"device probe artifact changed: {ref['path']}")
    return raw


def runner_dependencies(fixture, runner, helpers):
    """Bind project-local Python imports and the installed native helper implementation."""
    entry = _project_file(fixture, runner)
    pending = [entry, *(_project_file(fixture, name) for name in helpers)]
    files = {}
    while pending:
        path = pending.pop()
        relative = path.relative_to(fixture).as_posix()
        if relative in files:
            continue
        raw = path.read_bytes()
        files[relative] = sha256(raw).hexdigest()
        if path.suffix != '.py':
            continue
        for node in ast.walk(ast.parse(raw, filename=relative)):
            modules = []
            if isinstance(node, ast.Import):
                modules = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    modules = [node.module, *(f'{node.module}.{item.name}' for item in node.names)]
                else:
                    modules = [item.name for item in node.names]
            for module in modules:
                for directory in (path.parent, entry.parent, fixture):
                    local = directory.joinpath(*module.split('.'))
                    for candidate in (local.with_suffix('.py'), local / '__init__.py'):
                        if candidate.is_file():
                            pending.append(_project_file(fixture, str(candidate)))
    return {'project': files, 'installed': {
        name: sha256((SKILLS / name).read_bytes()).hexdigest() for name in DRIVER_ARTIFACTS
    }}


def _command(row, device, hdc):
    argv = row['argv']
    if (argv[:4] != [hdc, '-t', device, 'shell'] or len(argv) != 5
            or row.get('status') != 'TERMINAL' or row.get('exit_code') != 0
            or row.get('stderr') or not isinstance(row.get('stdout'), str)
            or sha256(row['stdout'].encode()).hexdigest() != row.get('stdout_sha256')
            or any(marker in row['stdout'].lower() for marker in ('[fail]', 'invalid parameter', 'error:'))):
        raise ValueError('device probe requires an original successful HDC operation')
    start, end = (datetime.fromisoformat(row[field]) for field in ('started_at', 'ended_at'))
    if start.tzinfo is None or end.tzinfo is None or start > end:
        raise ValueError('device probe requires ordered native timestamps')
    return shlex.split(argv[4]), start, end


def _transition(run, case, name, profile, operations, last_end):
    observations = []
    calls = []
    viewport = None
    for step in ('before', 'after'):
        evidence = case['evidence'][step]
        tree = checked_layout(run.path.parent, evidence, run.data['bundle'])
        predicate = profile[name][step]
        if predicate['bundle'] != run.data['bundle'] or any(
                str(selector.get('id', '')).startswith('i2h.driver.') for selector in predicate['present']):
            raise ValueError('synthetic state markers cannot establish native driver semantics')
        observations.append(observe_state(tree, predicate, include_active_layer=True))
        if step == 'before':
            viewport = focused_window(tree, run.data['bundle'])['attributes']
        dump = evidence['dump']
        index = dump['operation_index']
        if type(index) is not int or not 0 <= index < len(operations):
            raise ValueError('invalid layout operation index')
        command, started, ended = _command(operations[index], run.data['device'], run.data['driver_environment']['hdc'])
        remote = dump['remote_path']
        if (command != ['uitest', 'dumpLayout', '-p', remote] or not remote.startswith('/data/local/tmp/')
                or remote not in operations[index]['stdout']):
            raise ValueError('raw layout is not tied to the recorded dump command')
        calls.append((index, started, ended))
    before, after = calls
    if (before[0] >= after[0] or before[2] >= after[1] or
            (last_end is not None and last_end > before[1]) or all(
                observations[0][key] == observations[1][key] for key in ('page_path', 'matched', 'active_layer'))
            or case['evidence']['before']['layout_sha256'] == case['evidence']['after']['layout_sha256']):
        raise ValueError(f'probe has no ordered distinct before/after state: {name}')
    kinds = set()
    entered = set()
    for index in case['action_indices']:
        if type(index) is not int or not before[0] < index < after[0]:
            raise ValueError('action is outside the layout observation interval')
        command, started, ended = _command(operations[index], run.data['device'], run.data['driver_environment']['hdc'])
        if started < before[2] or ended > after[1] or command[:2] != ['uitest', 'uiInput'] or len(command) < 4:
            raise ValueError('device probe requires real UITest actions between observations')
        if command[2] == 'keyEvent' and command[3:] != ['Back']:
            raise ValueError('back probe must contain the native Back action')
        if command[2] == 'inputText':
            entered.add(command[-1])
        if name == 'wheel' and command[2] == 'swipe':
            target = observations[0]['matched'][0]
            frame = _bounds(target)
            points = list(map(int, command[3:7]))
            if (len(points) != 4 or not frame or not control_fits_viewport(target, viewport, [])
                    or not all(frame[0] <= x < frame[2] and frame[1] <= y < frame[3]
                               for x, y in zip(points[::2], points[1::2]))):
                raise ValueError('wheel swipe did not use an intact actionable target')
        kinds.add(command[2])
    if not kinds & ACTION_KINDS[name]:
        raise ValueError(f'required real UITest action is missing: {name}')
    if name == 'time_boundary':
        values = [{str(row.get('text', '')).lstrip('0') or '0' for row in state['matched']}
                  for state in observations]
        if '0' not in values[0] or '23' not in values[1]:
            raise ValueError('time boundary must observe the actual 0 and 23 controls')
    if name == 'menu' and (observations[1]['active_layer'] or {}).get('type') not in {'Menu', 'MenuWrapper', 'Popup'}:
        raise ValueError('menu probe must observe a real active menu layer')
    if name in {'text_input', 'search'}:
        if not any(row.get('type') in {'TextInput', 'TextArea', 'Search', 'SearchField'}
                   and row.get('text') and row['text'] in entered for row in observations[1]['matched']):
            raise ValueError('text input probe must observe the entered value in an active native input')
    return after[2]


def driver_admission(fixture, device, runner, inputs, receipt, *, target=False):
    fixture = fixture.resolve()
    _, identity = _installation(fixture, device)
    cases = TARGET_PROBES if target else DRIVER_PROBES
    run = load_run(_project_file(fixture, receipt))
    data = run.data
    if (data.get('evidence_contract') != CONTRACT
            or any(data.get(key) != value for key, value in identity.items())
            or data.get('planned_cases') != list(cases) or data.get('driver_contract') != 'native-action-probe-v1'):
        raise ValueError('driver probe requires real action evidence and current signed installation on this device')
    for key, path in (('runner_sha256', runner), ('fixture_sha256', inputs)):
        if data.get(key) != sha256(_project_file(fixture, path).read_bytes()).hexdigest():
            raise ValueError(f'driver probe context changed: {key}')
    profile = json.loads(_project_file(fixture, inputs).read_bytes())
    if profile['dependencies'] != runner_dependencies(fixture, runner, profile['helpers']):
        raise ValueError('driver helper or installed runtime changed')
    environment = data['driver_environment']
    hdc = Path(environment['hdc'])
    sdk = Path(environment['sdk_metadata'])
    if (environment != profile['environment'] or not hdc.is_absolute() or hdc.name != 'hdc'
            or sha256(hdc.read_bytes()).hexdigest() != environment['hdc_sha256']
            or not sdk.is_absolute() or sha256(sdk.read_bytes()).hexdigest() != environment['sdk_sha256']
            or not environment['software_version'].strip()):
        raise ValueError('driver SDK or device environment changed')
    if set(profile['predicates']) != set(cases):
        raise ValueError('driver configuration must bind each approved case to its own semantic predicates')
    operation_log = json.loads(_file_ref(fixture, data['public_operations']))
    operations = operation_log if isinstance(operation_log, list) else operation_log['operations']
    last_end = None
    for name in cases:
        case = data['cases'].get(name)
        if not case or case['status'] != 'PASS' or case['passed_steps'] != ['before', 'after']:
            raise ValueError(f'driver probe lacks a passing before/after observation: {name}')
        last_end = _transition(run, case, name, profile['predicates'], operations, last_end)
    return {'status': 'PASS', 'admission': 'target' if target else 'driver', **identity, 'probes': list(cases),
            'receipt_sha256': run.digest, 'environment': environment, 'runner_dependencies': profile['dependencies']}


def launch_check5(root, device):
    admitted = check5_admission(root, device)
    config = json.loads(_project_file(root, '.migbot/config.json').read_bytes())
    fixture = config.get('driver_probe')
    target = config.get('target_driver_probe')
    if not fixture or not target:
        raise ValueError('NEEDS_DEVICE_VALIDATION: fixture and current target short-path evidence are required')
    if fixture['device'] != device or target['device'] != device:
        raise ValueError('configured driver probes must use the current CHECK-5 device')
    fixture_root = (root / fixture['fixture_root']).resolve()
    driver = driver_admission(fixture_root, device, fixture['runner'], fixture['fixture_input'], fixture['receipt'])
    short = driver_admission(root, device, target['runner'], target['fixture_input'], target['receipt'], target=True)
    if (short['hap_sha256'] != admitted['hap_sha256'] or short['environment'] != driver['environment']
            or short['runner_dependencies']['installed'] != driver['runner_dependencies']['installed']):
        raise ValueError('NEEDS_DEVICE_VALIDATION: fixture and target must prove the same current runner environment')
    launch = config['check5_runner']
    args = launch['args']
    runner_path = _project_file(root, launch['runner'])
    runner_hash = sha256(runner_path.read_bytes()).hexdigest()
    if (launch['runner'] != target['runner'] or not isinstance(args, list)
            or any(not isinstance(arg, str) for arg in args)
            or launch.get('runner_sha256') != runner_hash
            or short['runner_dependencies']['project'].get(runner_path.relative_to(root).as_posix()) != runner_hash
            or args.count('--execute') != 1 or '--check-only' in args):
        raise ValueError('full CHECK-5 requires the bound protected runner and its explicit execute invocation')
    acceptance = _project_file(root, DEFAULT_PLAN)
    plan_sha256 = sha256(acceptance.read_bytes()).hexdigest()
    if launch.get('plan_sha256') != plan_sha256 or not approved_plan(root, acceptance, plan_sha256):
        raise ValueError('full CHECK-5 requires the runner configuration to bind the current approved acceptance Plan')
    environment = short['environment']
    current = subprocess.run([environment['hdc'], '-t', device, 'shell',
                              'param get const.product.software.version'],
                             cwd=root, capture_output=True, text=True, timeout=15)
    if (current.returncode != 0 or current.stderr or current.stdout.strip() != environment['software_version']):
        raise ValueError('NEEDS_DEVICE_VALIDATION: device software version differs or could not be confirmed')
    completed = subprocess.run([sys.executable, '-B', str(runner_path), *args], cwd=root)
    return completed.returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    driver = modes.add_parser('driver', help='replay a signed six-action driver fixture')
    driver.add_argument('--fixture-root', required=True, type=Path)
    driver.add_argument('--device', required=True)
    driver.add_argument('--runner', required=True)
    driver.add_argument('--fixture-input', required=True)
    driver.add_argument('--receipt', required=True)
    driver.add_argument('--target', action='store_true', help='replay the limited target short path')
    check5 = modes.add_parser('check5', help='require strict visual PASS on the current HAP and device')
    check5.add_argument('--project-root', required=True, type=Path)
    check5.add_argument('--device', required=True)
    launch = modes.add_parser('run-check5', help='admit and then launch the configured protected runner')
    launch.add_argument('--project-root', required=True, type=Path)
    launch.add_argument('--device', required=True)
    args = parser.parse_args(argv)
    try:
        if args.mode == 'driver':
            result = driver_admission(args.fixture_root.resolve(), args.device, args.runner, args.fixture_input,
                                      args.receipt, target=args.target)
        elif args.mode == 'run-check5':
            return launch_check5(args.project_root.resolve(), args.device)
        else:
            result = check5_admission(args.project_root.resolve(), args.device)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, SyntaxError, subprocess.TimeoutExpired) as exc:
        result = {'status': 'BLOCKED', 'admission': args.mode, 'reason': str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['status'] == 'PASS' else 2


if __name__ == '__main__':
    raise SystemExit(main())
