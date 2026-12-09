"""Read-only replay of a signed app exercised with a protected database fixture."""
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import sqlite3
from zipfile import ZipFile

from native_app_transition import _active_tree, _capture_or_log, _frame, _installation, _protected_session
from native_file_evidence import HASH, NAME, _ref, _relative, _require
from native_rdb_flow import _event, _exists_query, _raw_file, _rows
from native_scenario_evidence import _selector_matches, _validate_selector
from native_visual_evidence import _command


CONTRACT = 'protected-native-fixture-flow-v1'
DATABASE = re.compile(r'data/storage/el2/database/(?:[\w.-]+/)+[\w.-]+\.db')
APP_FILE = re.compile(r'data/storage/el2/base/haps/(?:[\w.-]+/)+[\w.-]+')


def _at(commands, device, index):
    _require(type(index) is int and 0 <= index < len(commands), 'invalid fixture command index')
    return _command(commands[index], device)


def _hash_command(commands, device, bundle, index, path):
    argv, value = _at(commands, device, index)
    _require(argv == ['shell', '-b', bundle, shlex.join(['sha256sum', path])],
             'fixture hash was not read from the approved sandbox path')
    digest, name = value.split()
    _require(HASH.fullmatch(digest) and name == path, 'invalid sandbox file hash')
    return digest


def _force_stop(commands, device, bundle, index):
    argv, value = _at(commands, device, index)
    return argv == ['shell', f'aa force-stop {bundle}'] and value.strip() == 'force stop process successfully.'


def _transfer(directory, origin, commands, device, bundle, reference, index, remote, direction):
    raw = _raw_file(directory, reference)
    argv, output = _at(commands, device, index)
    _require(len(argv) == 6 and argv[:4] == ['file', direction, '-b', bundle], 'fixture transfer is not app scoped')
    path, remote_path = (argv[4], argv[5]) if direction == 'send' else (argv[5], argv[4])
    local = Path(path)
    _require(remote_path == remote and local.is_absolute() and local.is_relative_to(origin)
             and local.relative_to(origin).as_posix() == reference['path']
             and re.search(fr'^FileTransfer finish, Size:{len(raw)}, File count = 1(?:,|$)', output, re.M),
             'fixture bytes do not bind the native transfer')
    return raw


def _companion(directory, commands, run, reference):
    path, index = reference['file'], reference['install_index']
    _require(Path(path['path']).suffix == '.hap', 'fixture companion is not a HAP')
    _raw_file(directory, path)
    with ZipFile(directory / path['path']) as hap:
        manifest = json.loads(hap.read('module.json'))
    argv, output = _at(commands, run['device'], index)
    _require(manifest['app']['bundleName'] == run['bundle'] and manifest['module']['name'] == 'entry_test'
             and manifest['app']['versionCode'] == run['candidate_installation']['version_code']
             and path['sha256'] == run['preflight']['test_hap_sha256']
             and len(argv) == 3 and argv[:2] == ['install', '-r']
             and Path(argv[-1]).is_absolute() and Path(argv[-1]).name == Path(path['path']).name
             and 'msg:install bundle successfully.' in output, 'fixture companion installation differs')


def _fixture(directory, origin, commands, run, database, spec, protocol):
    device, bundle, nonce = run['device'], run['bundle'], run['run_id']
    index, upload = spec['setup_index'], spec['upload_index']
    name = spec['phase']
    _require(NAME.fullmatch(name) and upload + 3 == index, 'fixture setup lacks its consecutive transfer and hashes')
    staged = f'{database}.cuike-test-{nonce}-{name}'
    reference = spec['file']
    _transfer(directory, origin, commands, device, bundle, reference, upload, staged, 'send')
    _require(_hash_command(commands, device, bundle, upload+1, staged) == reference['sha256'],
             'staged fixture bytes differ')
    previous = _hash_command(commands, device, bundle, upload+2, database)
    argv, output = _at(commands, device, index)
    _require(len(argv) == 2 and argv[0] == 'shell' and shlex.split(argv[1]) == [
        'aa', 'test', '-b', bundle, '-m', 'entry_test', '-s', 'unittest', protocol['runner'],
        '-s', 'historyFixtureId', nonce, '-s', 'historyFixtureDevice', device, '-s', 'fixturePhase', name,
        '-s', 'expectedDatabaseSha256', previous, '-s', 'stagedSha256', reference['sha256'],
        '-s', 'timeout', '60000'], 'unexpected native fixture setup command')
    prefix, finished = protocol['result_prefix'] + '=', 'TestFinished-ResultMsg: ' + protocol['finish_prefix'] + '='
    records = [line for line in output.splitlines() if line.startswith(prefix)]
    done = [line[len(finished):] for line in output.splitlines() if line.startswith(finished)]
    _require(len(records) == 1 and done == [sha256(records[0].encode()).hexdigest()]
             and re.findall(r'^TestFinished-ResultCode: (\S+)\s*$', output, re.M) == ['0'],
             'native fixture result is missing or incomplete')
    result = json.loads(records[0][len(prefix):])
    expected = {'schema': 1, 'status': protocol['pass_status'], 'phase': name, 'runId': nonce, 'device': device,
                'bundle': bundle, 'applicationArea': 1, 'expectedDatabaseSha256': previous,
                'stagedSha256': reference['sha256'], 'productionAbilityStarted': False, 'errors': []}
    _require(all(key in result and type(result[key]) is type(value) and result[key] == value
                 for key, value in expected.items()), 'native fixture did not identify its owned setup')
    installed = result['fixture']['installed']
    parent = database.rsplit('/', 2)[0]
    original = run['preserved_originals'][parent]
    originals = {row['stat']['inode'] for row in original['files'].values()}
    _require(result['fixture']['nativeCooperativeLockHeld'] is True
             and result['fixture']['journalShaVerifiedUnchanged'] is True
             and installed['inode'] not in originals and installed['sha256'] == reference['sha256'],
             'fixture setup did not preserve the active protection roots')
    _require(_force_stop(commands, device, bundle, index+1)
             and _at(commands, device, index+2) == (
                 ['shell', '-b', bundle, _exists_query(staged)], 'CUIKE_NODE_EXISTS=0\n')
             and _hash_command(commands, device, bundle, index+3, database) == reference['sha256'],
             'installed fixture was not independently read after stopping its SDK runner')
    return reference


def _database(directory, origin, commands, device, bundle, remote, spec):
    index = spec['transfer_index']
    _require(type(index) is int and spec.keys() in ({'file', 'transfer_index'}, {'file', 'transfer_index', 'wal'}),
             'invalid protected database snapshot')
    result, refs = {}, []
    argv, stdout = _at(commands, device, index+2)
    _require(argv == ['shell', '-b', bundle, _exists_query(remote + '-wal')]
             and stdout.strip() == ('CUIKE_NODE_EXISTS=1' if 'wal' in spec else 'CUIKE_NODE_EXISTS=0'),
             'protected database WAL membership differs')
    for key, name, offset in (('file', '', 0), ('wal', '-wal', 4)):
        if key not in spec:
            continue
        ref, begin, path = spec[key], index+offset, remote+name
        result[name] = _transfer(directory, origin, commands, device, bundle, ref, begin, path, 'recv')
        _require(all(_hash_command(commands, device, bundle, idx, path) == ref['sha256']
                     for idx in (begin-1, begin+1)), 'database file changed across the native read')
        refs.append(ref)
    return result, refs


def _row_checks(files, assertions):
    _require(isinstance(assertions, list) and len(assertions) <= 16, 'unbounded fixture queries')
    matched = {}
    for item in assertions:
        name, key = item['name'], item['row']
        _require(NAME.fullmatch(name) and name not in matched and isinstance(key, str),
                 'invalid fixture row assertion')
        try:
            rows = _rows(files, item['query'])
        except sqlite3.Error as exc:
            raise ValueError('cannot read protected fixture database') from exc
        if item.keys() == {'name', 'row', 'query', 'absent'}:
            _require(item['absent'] is True and key not in rows, f'fixture row still exists: {name}')
            matched[name] = {'absent': True}
            continue
        _require(key in rows and {'name', 'row', 'query', 'equals'} <= item.keys()
                 <= {'name', 'row', 'query', 'equals', 'json_absent'}, f'missing or invalid fixture row: {name}')
        row = rows[key]
        for field, expected in item['equals'].items():
            column, separator, member = field.partition('.')
            actual = json.loads(row[column])[member] if separator else row[column]
            _require(type(actual) is type(expected) and actual == expected, f'fixture row value differs: {name}')
        for field in item.get('json_absent', []):
            column, separator, member = field.partition('.')
            data = json.loads(row[column])
            _require(separator and isinstance(data, dict) and member not in data, f'fixture member still exists: {name}')
        _require(item['equals'] or item.get('json_absent'), 'fixture row assertion must check a value')
        matched[name] = {'row': key, 'equals': item['equals']}
    return matched


def _timeline(commands, device, bundle, ability, frames, events, launch, stop, reads):
    indices = []
    for event in events:
        kind = event['kind']
        _require(kind in ('launch', 'tap', 'back', 'swipe'), 'unsupported fixture timeline operation')
        if kind in ('back', 'swipe'):
            index = event['index']
            argv, value = _at(commands, device, index)
            if kind == 'back':
                expected = 'uitest uiInput keyEvent Back'
            else:
                expected = event['input']
                _require(re.fullmatch(r'uitest uiInput swipe(?: [0-9]{1,5}){4,5}', expected),
                         'fixture scroll must identify a touch gesture')
            _require(frames[event['before']][0] < index < frames[event['after']][0]
                     and argv == ['shell', expected] and value.strip() == 'No Error',
                     'native navigation input is not bracketed by its approved frames')
        else:
            index = _event(commands, device, bundle, ability, frames, event)
        indices.append(index)
    _require(indices == sorted(set(indices)) and indices and indices[0] == launch
             and events[0]['kind'] == 'launch' and 'uri' not in events[0]
             and all(launch < frame[0] < stop for frame in frames.values()), 'fixture timeline is out of order')
    for event in events:
        left = frames[event['before']][0] if 'before' in event else event['index']-1
        right = frames[event['after']][0] if 'after' in event else event['index']+1
        _require(not any(left < other < right for other in indices if other != event['index']),
                 'another input interfered with the protected frame transition')
    _require(all(i in indices or i in reads or _capture_or_log(_at(commands, device, i)[0], None)
                 for i in range(launch, stop)), 'undeclared operation in the fixture observation interval')
    return indices


def _fixture_frame(directory, origin, commands, device, bundle, spec):
    frame = _frame(directory, origin, commands, device, bundle,
                   {key: value for key, value in spec.items() if key != 'window_present'}, {'observations': []})
    if 'window_present' in spec:
        selectors = spec['window_present']
        _require(isinstance(selectors, list) and 1 <= len(selectors) <= 8, 'invalid focused-window selectors')
        _, records, _ = _active_tree(frame[1], bundle)
        for selector in selectors:
            _validate_selector(selector)
            _require(sum(_selector_matches(row['attributes'], selector) for row in records) == 1,
                     'focused-window fixture selector does not match one visible node')
    return frame


def _file_outcome(directory, origin, commands, device, bundle, spec, setup, launch, stop):
    path = spec['remote']
    source, upload, observe = spec['original_index'], spec['upload_index'], spec['absence_index']
    _require(_relative(path) and APP_FILE.fullmatch(path)
             and source < setup and setup+3 < upload < upload+1 < launch < observe < stop,
             'app file observation is outside the protected fixture run')
    ref = spec['file']
    original = _transfer(directory, origin, commands, device, bundle, ref, source, path, 'recv')
    if 'json_equals' in spec:
        expected = spec['json_equals']
        value = json.loads(original)
        _require(isinstance(expected, dict) and 1 <= len(expected) <= 8 and isinstance(value, dict)
                 and all(key in value and type(value[key]) is type(item) and value[key] == item
                         for key, item in expected.items()), 'original app file does not contain its approved data')
    _require(all(_hash_command(commands, device, bundle, i, path) == ref['sha256'] for i in (source-1, source+1)),
             'preexisting runtime file does not match the upload')
    _transfer(directory, origin, commands, device, bundle, ref, upload, path, 'send')
    _require(_hash_command(commands, device, bundle, upload+1, path) == ref['sha256'],
             'existing app file bytes did not reach the selected fixture')
    for index in spec['absence_checks']:
        argv, output = _at(commands, device, index)
        _require(observe <= index < stop and argv == ['shell', '-b', bundle, _exists_query(path)]
                 and output.strip() == 'CUIKE_NODE_EXISTS=0', 'the app file was still present')
    checks = spec['absence_checks']
    _require(len(checks) >= 2 and checks == sorted(set(checks)) and checks[0] == observe,
             'no native app file absence observation')
    for index in spec.get('directory_reads', []):
        argv, _ = _at(commands, device, index)
        _require(observe < index < stop and argv == ['shell', '-b', bundle, shlex.join(['ls', str(Path(path).parent)])],
                 'unexpected sandbox listing during the absence observation')
    return ref, set(spec['absence_checks']) | set(spec.get('directory_reads', []))


def evaluate(root, hap_hash, device, entry, envelope, binding):
    _require(envelope.keys() == {'contract', 'criterion_sha256', 'flow', 'cases'}
             and envelope['criterion_sha256'] == entry['criterion_sha256'],
             'protected fixture evidence belongs to another criterion')
    prefix = Path(binding['path']).parent
    directory = root / prefix
    flow, flow_ref = _ref(directory, envelope['flow'])
    run, origin, transcript, active = _protected_session(directory, device, flow['transcript'])
    bundle, commands = run['bundle'], run['commands']
    handoff, handoff_ref = _ref(directory, flow['host_handoff'])
    install = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff, handoff_ref,
                            commands, flow['install_index'])
    _companion(directory, commands, run, flow['companion'])
    _require(flow['companion']['install_index'] < flow['install_index']
             and NAME.fullmatch(flow['ability']) and _relative(flow['database']) and DATABASE.fullmatch(flow['database']),
             'invalid protected fixture installation order or database')
    protocol = flow['protocol']
    _require(protocol.keys() == {'runner', 'result_prefix', 'finish_prefix', 'pass_status'}
             and all(NAME.fullmatch(value) for value in protocol.values()), 'invalid native fixture protocol')
    selected = envelope['cases']
    _require(isinstance(selected, list) and 1 <= len(selected) <= 8 and len(set(selected)) == len(selected),
             'expected distinct bounded fixture cases')
    artifacts = [transcript, active, handoff_ref, flow_ref, flow['companion']['file']]
    proofs = {}
    for name in selected:
        case = flow['cases'][name]
        fixture, launch, stop = case['fixture'], case['launch_index'], case['stop_index']
        _require(flow['install_index'] < fixture['upload_index'] < fixture['setup_index']+3 < launch < stop
                 and stop+2 == case['database']['transfer_index'], 'protected fixture case execution order differs')
        artifacts.append(_fixture(directory, origin, commands, run, flow['database'], fixture, protocol))
        _require(_force_stop(commands, device, bundle, stop),
                 'protected database was read before the production app stopped')
        files, refs = _database(directory, origin, commands, device, bundle, flow['database'], case['database'])
        artifacts.extend(refs)
        recording = flow['recording']
        _require(NAME.fullmatch(recording) and (directory / recording).resolve(strict=True) == directory / recording
                 and 1 <= len(case['frames']) <= 32 and 1 <= len(case['events']) <= 32,
                 'invalid protected fixture recording')
        frames = {key: _fixture_frame(directory / recording, origin / recording, commands, device, bundle, row)
                  for key, row in case['frames'].items()}
        reads = set()
        if outcome := case.get('file_outcome'):
            ref, reads = _file_outcome(directory, origin, commands, device, bundle, outcome,
                                       fixture['setup_index'], launch, stop)
            artifacts.append(ref)
        events = _timeline(commands, device, bundle, flow['ability'], frames, case['events'], launch, stop, reads)
        artifacts.extend({**item[2], 'path': f"{recording}/{item[2]['path']}"} for item in frames.values())
        proofs[name] = {'phase': fixture['phase'], 'events': events,
                        'frames': {key: item[3] for key, item in frames.items()},
                        'rows': _row_checks(files, case['rows'])}
    archived = [{**item, 'path': (prefix / item['path']).as_posix()} for item in artifacts]
    return {'contract': CONTRACT, 'run_id': run['run_id'], 'device': device, 'hap_sha256': hap_hash,
            'binding': binding, 'transcript': archived[0], 'install': install[2],
            'artifacts': archived + install, 'cases': proofs}
