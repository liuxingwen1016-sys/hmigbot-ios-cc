"""Verify release and reacquisition of the signed app's native camera frame outputs."""
from pathlib import Path
import re

from native_app_transition import _frame, _installation, _protected_session, _require_production_launch, _tap_control
from native_file_evidence import NAME, _ref, _require
from native_visual_evidence import _command


CONTRACT = 'protected-native-camera-release-v1'
PHASES = ('before', 'opened', 'closed', 'reopened', 'final_close')
CLIENT_SECTION = '--------Dump Clientwise Info Begin-------'


def camera_producers(raw, pid, *, opened):
    active = re.findall(r'^# Number of Active Cameras:\[(\d+)\]\s*$', raw, re.M)
    sessions = re.findall(r'^\s*Number of Camera sessions:\[(\d+)\]\s*$', raw, re.M)
    _require(raw.count('----------------------------------CameraService----------------------------------') == 1
             and raw.count(CLIENT_SECTION) == 1, 'invalid CameraService dump')
    clients = raw.split(CLIENT_SECTION, 1)[1]
    if not opened:
        _require(active == sessions == ['0'] and not clients.strip(),
                 'closed camera still has a native session or frame output')
        return []
    owners = re.findall(r'^\s*Client pid:\[([1-9]\d*)\]\s+Client uid:\[\d+\]\s*$', clients, re.M)
    states = re.findall(r'^\s*session state:\[([^\]]+)\]\s*$', clients, re.M)
    _require(active == sessions == ['1'] and owners == [pid] and states == ['Started'],
             'native camera session does not belong to the live app process')
    streams = re.findall(r'^\s*## repeat stream\s*\n\s*Buffer producer Id:\[([1-9]\d*)\]'
                         r'\s+stream Id:\[(\d+)\].*?StreamType:\[0\]', clients, re.M)
    _require(len(streams) >= 2 and len(streams) == clients.count('Buffer producer Id:')
             and len({prod for prod, _ in streams}) == len({stream for _, stream in streams}) == len(streams),
             'opened camera did not show distinct native repeating frame outputs')
    return sorted(int(prod) for prod, _ in streams)


def _sample(commands, device, bundle, offset, *, opened):
    process_argv, process = _command(commands[offset], device)
    service_argv, raw = _command(commands[offset + 1], device)
    pid = process.strip()
    _require(process_argv == ['shell', f'pidof {bundle}'] and re.fullmatch(r'[1-9]\d*', pid)
             and service_argv == ['shell', 'hidumper -s CameraService'], 'missing paired process and camera diagnostics')
    return int(pid), camera_producers(raw, pid, opened=opened)


def _full_cycle(directory, origin, commands, device, bundle, frames, actions, catalog):
    _require(isinstance(frames, dict) and tuple(frames) == PHASES and actions.keys() == {'open', 'close'},
             'camera evidence needs the full ordered open, close and reopen cycle')
    _require(all({'selector'} <= action.keys() <= {'selector', 'descendant'} for action in actions.values()),
             'invalid native camera click selector')
    observed = []
    refs = []
    for position, phase in enumerate(PHASES):
        opened = position % 2 == 1
        row = frames[phase]
        state = row['state']
        selectors = 'present' if opened else 'absent'
        _require(row.get('full_window', False) is opened
                 and any(selector.get('type') == 'XComponent' for selector in state[selectors]),
                 'camera observations must bind the opened preview or its absence')
        frame = _frame(directory, origin, commands, device, bundle, row, catalog)
        index = frame[0]
        if position:
            _require(index == observed[-1]['capture_index'] + 8,
                     'camera readbacks and action do not bracket successive UI frames')
            action = {**actions['open' if opened else 'close'], 'command_index': index - 2}
            _tap_control(commands, device, bundle, previous_frame, action)
        first, second = [_sample(commands, device, bundle, offset, opened=opened)
                         for offset in (index + 2, index + 4)]
        _require(first == second, 'successive camera service snapshots disagree')
        pid, producers = first
        observed.append({'phase': phase, 'capture_index': index, 'pid': pid, 'buffer_producers': producers,
                         'camera_commands': [index + 3, index + 5], 'state_sha256': frame[3]})
        refs.append(frame[2])
        previous_frame = frame
    closed, opened, closed_again, reopened, final = observed
    _require(len({row['pid'] for row in observed}) == 1
             and closed['state_sha256'] == closed_again['state_sha256'] == final['state_sha256']
             and opened['state_sha256'] == reopened['state_sha256']
             and not set(opened['buffer_producers']).intersection(reopened['buffer_producers']),
             'camera reopened with a different app process, state or reused frame producers')
    return observed, refs


def evaluate(root, hap_hash, device, entry, envelope, binding):
    fields = {'contract', 'criterion_sha256', 'transcript', 'host_handoff', 'catalog', 'install_index',
              'launch', 'frames', 'actions'}
    _require(envelope.keys() == fields and envelope['criterion_sha256'] == entry['criterion_sha256'],
             'camera evidence belongs to another criterion')
    prefix = Path(binding['path']).parent
    directory = root / prefix
    run, origin, run_ref, closed = _protected_session(directory, device, envelope['transcript'])
    bundle, commands = run['bundle'], run['commands']
    handoff, handoff_ref = _ref(directory, envelope['host_handoff'])
    catalog, catalog_ref = _ref(directory, envelope['catalog'])
    _require(catalog['device'] == device and catalog['run_id'] == run['run_id']
             and catalog['candidate'] == run['candidate_installation'], 'camera tree catalog belongs to another run')
    install, launch = envelope['install_index'], envelope['launch']
    _require(launch.keys() == {'ability', 'command_index'} and NAME.fullmatch(launch['ability'])
             and type(install) is int and type(launch['command_index']) is int
             and 0 <= install < launch['command_index'] - 1 < len(commands) - 1,
             'invalid native camera install or launch sequence')
    installation = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff,
                                 handoff_ref, commands, install)
    _require_production_launch(commands, launch['command_index'], device, bundle, launch['ability'])
    phases, refs = _full_cycle(directory, origin, commands, device, bundle, envelope['frames'], envelope['actions'], catalog)
    _require(launch['command_index'] < phases[0]['capture_index'], 'camera cycle precedes the production launch')
    artifacts = [{**ref, 'path': (prefix / ref['path']).as_posix()}
                 for ref in (run_ref, closed, handoff_ref, catalog_ref, *refs)]
    return {'contract': CONTRACT, 'binding': binding, 'device': device, 'hap_sha256': hap_hash,
            'observation': 'NATIVE_FRAME_OUTPUTS_RELEASED_AND_REOPENED', 'phases': phases,
            'run_id': run['run_id'], 'artifacts': artifacts + installation}
