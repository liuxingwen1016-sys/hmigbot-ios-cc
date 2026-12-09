"""Replay protected, independent native app taps without replacing scenario runs."""
import importlib
import json
from pathlib import Path
import re
import shlex
import sys
from uuid import UUID

from native_file_evidence import NAME, _file, _ref, _require, _time
from native_form_refresh import _bounds, _within
from native_inspector_evidence import _matches as match_inspected_node, read_window, valid_node_expectation
from native_scenario_evidence import (
    _active_modal_index, _selector_matches, _strict_bool, _subtree,
    _validate_selector, _visible_window_records, focused_window, observe_state,
)
from native_visual_evidence import TEMP, _command


CONTRACT = 'protected-native-app-transition-v1'
PRESERVATION_PASS = 'PASS_EXISTING_ROOT_ROUNDTRIP_ONLY'


def restored_session(run):
    return (run.get('preservation_terminal_status') == PRESERVATION_PASS
            and run.get('candidate_installed') is True and run.get('formal_main_restored') is True
            and run.get('main_may_be_candidate') is False and run.get('may_have_protected_data') is False
            and run.get('final_stop_confirmed') is True and not run.get('primary_error')
            and not run.get('cleanup_errors') and not run.get('recovery_errors'))


def _verify_installation(root, handoff):
    scripts = Path(__file__).resolve().parents[2] / 'i2h-execute' / 'scripts'
    expected = scripts / 'lib' / 'host_verify_handoff.py'
    for name, path in (('lib', scripts / 'lib' / '__init__.py'), ('lib.host_verify_handoff', expected),
                       ('host_build_checkpoint', scripts / 'host_build_checkpoint.py')):
        if name in sys.modules and Path(sys.modules[name].__file__).resolve() != path:
            raise ValueError('host installation replay module belongs to a different tool installation')
    sys.path.insert(0, str(scripts))
    try:
        module = importlib.import_module('lib.host_verify_handoff')
        _require(Path(module.__file__).resolve() == expected, 'host installation verifier is not from this installation')
        identity = module.validate(root, handoff)
    finally:
        sys.path.remove(str(scripts))
    return module, identity


def _installation(root, hap_hash, device, bundle, candidate, handoff, reference, commands, index):
    _require(candidate['host_handoff_sha256'] == reference['sha256'] and
             all(handoff[key] == candidate[key] for key in ('build_receipt', 'install_receipt')),
             'session does not bind its signed installation')
    tool, identity = _verify_installation(root, handoff)
    _require(identity == {'hap_sha256': hap_hash, 'device': device, 'bundle': bundle,
                          'version_code': candidate['version_code']}
             and all(candidate[key] == value for key, value in identity.items()),
             'session belongs to another device, bundle or signed HAP')
    build, install = (json.loads(tool._read(root, handoff[key])) for key in ('build_receipt', 'install_receipt'))
    argv, output = _command(commands[index], device)
    install_path = Path(install['hap_path'])
    _require(len(argv) == 3 and argv[:2] == ['install', '-r'] and Path(argv[2]).is_absolute() and
             Path(argv[2]).parts[-len(install_path.parts):] == install_path.parts and
             output.encode() == tool._read(root, install['install_log']),
             'transcript lacks the matching native package installation')
    argv, output = _command(commands[index+1], device)
    _require(argv == ['shell', f'bm dump -n {bundle}'] and output.encode() == tool._read(root, install['identity_log']),
             'transcript lacks the matching installed bundle observation')
    return [{'path': value['path'], 'sha256': value['sha256'].removeprefix('sha256:')} for value in
            (handoff['scope'], handoff['build_receipt'], handoff['install_receipt'], install['install_log'],
             install['identity_log'], build['build_log'], build['signature_log'])]


def _captured_layout(directory, origin, commands, device, index, layout, catalog):
    _require(type(index) is int and 0 < index < len(commands)-1, 'invalid frame transfer index')
    tree, reference = _ref(directory, layout)
    argv, transfer = _command(commands[index], device)
    _require(len(argv) == 4 and argv[:2] == ['file', 'recv'] and re.fullmatch(TEMP+r'\.json', argv[2]),
             'frame lacks a native layout transfer')
    remote = argv[2]
    target = Path(argv[3])
    _require(target.is_absolute() and re.fullmatch(r'\.i2h-uitest-[a-z0-9_]{8}', target.parent.name),
             'frame transfer path is outside the recorder contract')
    if not (target.parent.parent.is_relative_to(origin) and target.name == reference['path']):
        matches = [item for item in catalog['observations']
                   if item.get('transfer_index') == index and item.get('layout') == reference]
        _require(len(matches) == 1, 'staged layout is not archived in the original session catalog')
    size = (directory / reference['path']).stat().st_size
    _require(re.search(fr'^FileTransfer finish, Size:{size}, File count = 1(?:,|$)', transfer, re.M),
             'native frame transfer size differs')
    capture, ack = _command(commands[index-1], device)
    cleanup, _ = _command(commands[index+1], device)
    _require(capture == ['shell', f'uitest dumpLayout -p {remote}'] and ack.strip() == f'DumpLayout saved to:{remote}'
             and cleanup == ['shell', f'rm -f {remote}'], 'native frame capture or cleanup differs')
    return tree, reference


def _frame(directory, origin, commands, device, bundle, row, catalog):
    _require({'capture_index', 'layout', 'state'} <= row.keys() <= {'capture_index', 'layout', 'state', 'full_window'}
             and type(row.get('full_window', False)) is bool, 'invalid native frame reference')
    index = row['capture_index']
    tree, reference = _captured_layout(directory, origin, commands, device, index, row['layout'], catalog)
    state = row['state']
    _require(state['bundle'] == bundle, 'native frame predicate names another bundle')
    observed = observe_state(tree, state)
    surface = focused_window(tree, bundle)['attributes']
    if row.get('full_window'):
        _, records, active = _active_tree(tree, bundle)
        _require(active is not None and _bounds(records[active]['attributes']) == _bounds(surface),
                 'active native layer did not fill the application viewport')
    return index, tree, reference, observed['predicate_sha256']


def _active_tree(tree, bundle):
    window = focused_window(tree, bundle)
    attrs = window['attributes']
    records = _visible_window_records(window, bundle, attrs.get('hostWindowId'))
    return attrs, records, _active_modal_index(records)


def _tap(commands, device, bundle, before, after, action, *, reads_before=0):
    _require({'command_index', 'selector'} <= action.keys() <= {'command_index', 'selector', 'descendant', 'sibling'},
             'invalid protected native tap')
    index = action['command_index']
    _require(type(index) is int and index == before[0]+2+reads_before and after[0] == index+2,
             'before and after captures do not directly bracket the native tap')
    return _tap_control(commands, device, bundle, before, action)


def _tap_control(commands, device, bundle, before, action):
    index = action['command_index']
    _validate_selector(action['selector'])
    descendant = action.get('descendant')
    if descendant is not None:
        _validate_selector(descendant)
    sibling = action.get('sibling')
    if sibling is not None:
        _validate_selector(sibling)
    viewport, records, active = _active_tree(before[1], bundle)
    scope = _subtree(records, active) if active is not None else range(len(records))

    def same_row(index):
        if sibling is None:
            return True
        parent = records[index]['direct_parent']
        return parent in scope and sum(other != index and records[other]['direct_parent'] == parent
                                       and _selector_matches(records[other]['attributes'], sibling)
                                       for other in records[parent]['children']) == 1

    matches = [records[i]['attributes'] for i in scope if _selector_matches(records[i]['attributes'], action['selector'])
               and (descendant is None or any(_selector_matches(records[j]['attributes'], descendant)
                   for j in _subtree(records, i)[1:])) and same_row(i)]
    _require(len(matches) == 1, 'action does not select one unique visible control in the active layer')
    attrs = matches[0]
    _require(_strict_bool(attrs['enabled'], 'enabled') and _strict_bool(attrs['clickable'], 'clickable')
             and 'origBounds' in attrs and attrs['origBounds'] == attrs['bounds']
             and _within(attrs, viewport), 'selected native control is disabled, clipped or outside the viewport')
    left, top, right, bottom = _bounds(attrs)
    argv, output = _command(commands[index], device)
    _require(argv == ['shell', f'uitest uiInput click {(left+right)//2} {(top+bottom)//2}'] and output.strip() == 'No Error',
             'transcript action does not tap the selected control')
    return index


def _capture_or_log(argv, query):
    if argv == query:
        return True
    if len(argv) == 2 and argv[0] == 'shell':
        return re.fullmatch(rf'(?:uitest dumpLayout -p {TEMP}\.json|'
                            rf'snapshot_display -f {TEMP}\.jpeg|rm -f {TEMP}\.(?:json|jpeg))', argv[1]) is not None
    return (len(argv) == 4 and argv[:2] == ['file', 'recv']
            and re.fullmatch(TEMP + r'\.(?:json|jpeg)', argv[2]) is not None)


def _new_own_log_event(bundle, tag, message, prior, current):
    _require(isinstance(tag, str) and NAME.fullmatch(tag) is not None
             and isinstance(message, str) and message.strip() == message and 0 < len(message) <= 512
             and message.isprintable(), 'invalid protected native log event')
    line = re.compile(r'\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} +[1-9]\d* +\d+ +[VDIWEF] '
                      rf'A[0-9a-fA-F]{{5}}/{re.escape(bundle)}/{re.escape(tag)}: {re.escape(message)}')
    old = set(prior.splitlines())
    added = {row for row in current.splitlines() if row not in old and line.fullmatch(row)}
    _require(len(added) == 1, 'log outcome has no unique new event from the signed application bundle')
    return added.pop()


def _log_observation(commands, device, bundle, spec, frames, taps):
    """Read a new own-bundle event before the follow-up frame, with no intervening UI inputs."""
    fields = {'before_index', 'after_index', 'tag', 'message', 'followup'}
    _require(isinstance(spec, dict) and spec.keys() == fields and len(taps) == 1,
             'log outcome requires one native tap and a follow-up frame')
    before, after, tag, message, followup = (spec[k] for k in
        ('before_index', 'after_index', 'tag', 'message', 'followup'))
    tap = taps[0]
    click = tap['action']['command_index']
    _require(all(type(i) is int for i in (before, click, after)) and 0 < before == click - 1 < after < len(commands)
             and isinstance(followup, str) and followup in frames
             and frames[tap['after']][0] < after and frames[followup][0] == after + 2
             and frames[tap['before']][0] + 2 == before and after - click <= 64,
             'log outcome does not bracket the tap and its follow-up observation')
    query = ['shell', f'hilog -x -T {tag}']
    old_command, old_text = _command(commands[before], device)
    new_command, new_text = _command(commands[after], device)
    _require(old_command == new_command == query, 'log outcome did not use the same read-only native query')
    _require(all(_capture_or_log(_command(row, device)[0], query) for row in commands[click+1:after]),
             'log outcome was interrupted by a non-capture command')
    event = _new_own_log_event(bundle, tag, message, old_text, new_text)
    return {**spec, 'event': event, 'before_sha256': commands[before]['stdout_sha256'],
            'after_sha256': commands[after]['stdout_sha256']}


def _protected_session(directory, device, transcript):
    run, run_ref = _ref(directory, transcript)
    run_id, bundle = run['run_id'], run['bundle']
    _require(restored_session(run) and str(UUID(run_id)) == run_id and run['device'] == device
             and bool(run['after']) and run['preflight']['before'] == run['preserved_originals'] == run['after'],
             'native transition protection did not finish on the selected device')
    _time(run['ended_at'])
    active, active_ref = _file(directory, 'closed-host-active.json', run['active_sha256'])
    origin = Path(active['folder'])
    _require(origin.is_absolute() and origin.name.endswith(run_id) and all(active[key] == run[key] for key in
             ('run_id', 'device', 'bundle', 'preflight_sha256', 'scope', 'shared_lock_identity')),
             'closed native session identity differs')
    return run, origin, run_ref, active_ref


def _inspector_observation(directory, commands, device, bundle, spec, frames, taps):
    fields = {'command_index', 'before', 'after', 'capture', 'properties'}
    _require(isinstance(spec, dict) and spec.keys() == fields
             and any(row['after'] == spec['before'] for row in taps), 'inspector read must follow a recorded app tap')
    before, after = frames[spec['before']], frames[spec['after']]
    start = spec['command_index']
    _require(type(start) is int and start == before[0]+2 and after[0] == start+5,
             'inspector read must be directly bracketed by app layouts')
    expectations = spec['properties']
    _require(isinstance(expectations, list) and 1 <= len(expectations) <= 12
             and all(isinstance(item, dict) and item.keys() == {'node', 'equals'}
                     and valid_node_expectation(item['node'], item['equals']) for item in expectations),
             'invalid inspector property expectations')
    window, nodes = read_window(commands[start:start+4], {'device': device, 'bundle': bundle},
                                directory, spec['capture'], before[1], after[1])
    original = [focused_window(tree, bundle) for tree in (before[1], after[1])]
    properties = []
    for item in expectations:
        verified, native = match_inspected_node(*original, nodes, item)
        _require(verified, 'expected native runtime properties were not observed')
        properties.append({'node': item['node'], 'observed': {key: native[key] for key in item['equals']}})
    return {'window': window, 'properties': properties, 'before': spec['before'], 'after': spec['after']}


def _require_production_launch(commands, index, device, bundle, ability):
    argv, output = _command(commands[index], device)
    _require(len(argv) == 2 and argv[0] == 'shell' and shlex.split(argv[1]) in (
        ['aa', 'start', '-a', ability, '-b', bundle], ['aa', 'start', '-b', bundle, '-a', ability]),
        'native observation did not use the production launch')
    _require(output.strip() in ('start ability successfully', 'start ability successfully.'),
             'native production launch did not report success')


def evaluate(root, hap_hash, device, entry, envelope, binding):
    fields = {'contract', 'criterion_sha256', 'transcript', 'host_handoff', 'catalog',
              'install_index', 'launch', 'frames', 'taps'}
    _require(fields <= envelope.keys() <= fields | {'granted_permission', 'log_outcome', 'inspector_outcome'}
             and envelope['criterion_sha256'] == entry['criterion_sha256'], 'native transition belongs to another criterion')
    directory = root / Path(binding['path']).parent
    run, origin, run_ref, active_ref = _protected_session(directory, device, envelope['transcript'])
    run_id, bundle = run['run_id'], run['bundle']
    candidate = run['candidate_installation']
    handoff, handoff_ref = _ref(directory, envelope['host_handoff'])
    catalog, catalog_ref = _ref(directory, envelope['catalog'])
    _require(catalog['device'] == device and catalog['run_id'] == run_id and catalog['candidate'] == candidate,
             'archived layout catalog belongs to another session')
    frames_spec, taps = envelope['frames'], envelope['taps']
    _require(isinstance(frames_spec, dict) and 2 <= len(frames_spec) <= 16 and all(NAME.fullmatch(key) for key in frames_spec)
             and isinstance(taps, list) and 1 <= len(taps) <= 8, 'expected bounded native transition frames and taps')
    commands = run['commands']
    launch, installation = envelope['launch'], envelope['install_index']
    _require(launch.keys() == {'command_index', 'ability'} and isinstance(launch['ability'], str) and NAME.fullmatch(launch['ability'])
             and type(launch['command_index']) is int and type(installation) is int
             and 0 <= installation < launch['command_index']-1 < len(commands)-1, 'invalid protected launch sequence')
    launch_index = launch['command_index']
    install_refs = _installation(root, hap_hash, device, bundle, candidate, handoff, handoff_ref, commands, installation)
    _require_production_launch(commands, launch_index, device, bundle, launch['ability'])
    if (permission := envelope.get('granted_permission')) is not None:
        _require(permission.keys() == {'command_index', 'name'} and NAME.fullmatch(permission['name'])
                 and type(permission['command_index']) is int and installation+1 < permission['command_index'] < launch_index,
                 'invalid pre-granted permission observation')
        argv, output = _command(commands[permission['command_index']], device)
        observed = json.loads(output)
        grants = [row['grantStatus'] for row in observed['permStateList'] if row['permissionName'] == permission['name']]
        _require(argv == ['shell', f'atm dump -t -b {bundle}'] and observed['bundleName'] == bundle
                 and len(grants) == 1 and type(grants[0]) is int and grants[0] == 0, 'runtime permission was not already granted')

    frames = {key: _frame(directory, origin, commands, device, bundle, row, catalog) for key, row in frames_spec.items()}
    order = [row[0] for row in frames.values()]
    _require(order == sorted(set(order)) and launch_index < order[0], 'frame observations are not ordered after the protected launch')
    action_indices, used_frames = [], set()
    for row in taps:
        _require(row.keys() == {'before', 'after', 'action'}, 'invalid tap transition fields')
    log = (_log_observation(commands, device, bundle, envelope['log_outcome'], frames, taps)
           if 'log_outcome' in envelope else None)
    if log is not None:
        used_frames.add(log['followup'])
    for row in taps:
        used_frames.update([row['before'], row['after']])
        action_indices.append(_tap(commands, device, bundle, frames[row['before']], frames[row['after']], row['action'],
                                   reads_before=int(log is not None)))
    inspector_spec = envelope.get('inspector_outcome')
    inspector = None
    inspector_refs = []
    if 'inspector_outcome' in envelope:
        inspector = _inspector_observation(directory, commands, device, bundle, inspector_spec, frames, taps)
        used_frames.add(inspector['after'])
        inspector_refs.append(inspector_spec['capture'])
    _require(used_frames == set(frames) and action_indices == sorted(set(action_indices)),
             'transition has unused frames or duplicate actions')
    for command in commands[launch_index+1:order[-1]+1]:
        tail = command['argv'][3:]
        _require(tail[0] != 'install' and not (tail[0] == 'shell' and shlex.split(tail[-1])[:2] in
                 (['aa','start'], ['aa','force-stop'], ['aa','test'])), 'native transition was interrupted by a different launch or install')

    prefix = Path(binding['path']).parent
    artifacts = [{**ref, 'path': (prefix / ref['path']).as_posix()} for ref in
                 (run_ref, active_ref, handoff_ref, catalog_ref, *(row[2] for row in frames.values()), *inspector_refs)]
    return {'contract': CONTRACT, 'run_id': run_id, 'device': device, 'hap_sha256': hap_hash, 'binding': binding,
            'install': install_refs[2], 'transcript': artifacts[0], 'artifacts': artifacts+install_refs,
            'actions': action_indices, 'frame_predicates': {key: row[3] for key, row in frames.items()},
            **({'log_outcome': log} if log is not None else {}),
            **({'inspector_outcome': inspector} if inspector is not None else {})}
