"""Read-only replay of protected foreground operations and app RDB snapshots."""
from contextlib import closing
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
import shlex
import sqlite3
from tempfile import TemporaryDirectory

from native_app_transition import (_active_tree, _capture_or_log, _captured_layout, _frame, _installation, _new_own_log_event,
                                  _protected_session, _require_production_launch, _tap_control)
from native_file_evidence import HASH, NAME, _ref, _relative, _require
from native_launcher_shortcut import _center, _foreground_launcher
from native_scenario_evidence import _selector_matches, _subtree, _validate_selector
from native_visual_evidence import _command


CONTRACT = 'protected-native-rdb-flow-v1'
VIBRATION_CONTRACT = 'protected-native-vibration-comparison-v1'
STAGE_VIBRATION_CONTRACT = 'protected-native-stage-vibration-v1'
IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z_0-9]{0,63}')
LIMIT = 16 * 1024 * 1024


def _vibration_projection(command, device, bundle):
    argv = command['argv']
    _require(len(argv) == 5 and Path(argv[0]).is_absolute() and Path(argv[0]).name == 'hdc'
             and argv[1:] == ['-t', device, 'shell', 'hidumper -s MiscDeviceService -a -r']
             and command['status'] == 'TERMINAL' and type(command['exit_code']) is int
             and command['exit_code'] == 0 and command['stderr'] == '' and 'stdout' not in command,
             'missing filtered native vibration service query')
    projection = dict(command['vibration_projection'])
    digest = projection.pop('sha256')
    raw_hash, total, size, lines = (projection[key] for key in ('raw_sha256', 'total', 'raw_bytes', 'rows'))
    canonical = json.dumps(projection, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    _require(projection.keys() == {'raw_sha256', 'total', 'raw_bytes', 'rows'} and digest == sha256(canonical).hexdigest()
             and HASH.fullmatch(raw_hash) and raw_hash == command['stdout_sha256'] and isinstance(lines, list)
             and type(total) is int and 0 < len(lines) <= total <= 1024 and type(size) is int and 0 < size <= LIMIT
             and all(isinstance(line, str) and 0 < len(line) <= 512 for line in lines),
             'invalid vibration service projection')
    pattern = re.compile(r'startTime:[0-9.: -]+ \| uid:[0-9]+ \| pid:([1-9][0-9]*) \| packageName:' +
                         re.escape(bundle) + r' \| (duration:[1-9][0-9]*|effect:[\w.]+ \| count:[1-9][0-9]*) \| usage:\w+')
    rows = {}
    for line in lines:
        match = pattern.fullmatch(line)
        _require(match is not None and line not in rows, 'vibration row belongs to another app or is ambiguous')
        rows[line] = match.groups()
    return rows


def _compare_vibration_windows(spec, commands, device, bundle, frames, events, pid):
    _require(spec.keys() == {'enabled', 'disabled', 'duration_ms'} and type(spec['duration_ms']) is int
             and 0 < spec['duration_ms'] <= 1000, 'invalid vibration comparison')
    positive = None
    result, reads = {}, set()
    for mode in ('enabled', 'disabled'):
        window = spec[mode]
        _require(window.keys() == {'before_read', 'event', 'after_read'}, 'invalid vibration observation window')
        before, after, event = window['before_read'], window['after_read'], events[window['event']]
        start, end = frames[event['before']][0], frames[event['after']][0]
        _require(event['kind'] == 'tap' and type(before) is int and type(after) is int
                 and 0 <= start+2 == before == event['index']-1 < end < after == end+2 < len(commands),
                 'vibration reads do not bracket the approved action')
        reads.update((before, after))
        early, late = (_vibration_projection(commands[index], device, bundle) for index in (before, after))
        delta = {line: properties for line, properties in late.items() if line not in early and properties[0] == pid}
        if mode == 'enabled':
            _require(len(delta) == 1 and next(iter(delta.values()))[1] == f"duration:{spec['duration_ms']}",
                     'enabled action lacks its unique positive vibration record')
            positive = next(iter(delta))
            result[mode] = {'action': event['index'], 'observed': positive}
        else:
            _require(result['enabled']['action'] < before and positive in early and positive in late and not delta,
                     'disabled action emitted feedback or lost the positive control')
            result[mode] = {'action': event['index'], 'observed': None}
    return result, reads


def _raw_file(directory, ref):
    _require(ref.keys() == {'path', 'sha256'} and _relative(ref['path']), 'invalid RDB artifact reference')
    path = (directory / ref['path']).resolve(strict=True)
    _require(path.is_relative_to(directory) and path.relative_to(directory).as_posix() == ref['path']
             and path.is_file() and path.stat().st_size <= LIMIT, 'invalid protected database file')
    raw = path.read_bytes()
    _require(sha256(raw).hexdigest() == ref['sha256'], 'protected database digest changed')
    return raw


def _project_field(row, parts):
    value = row[parts[0]]
    if len(parts) == 1 or value is None:
        return value
    return json.loads(value)[parts[1]]


def _rows(files, query):
    required = {'table', 'key', 'fields'}
    _require(required <= query.keys() <= required | {'schema_columns'} and isinstance(query['fields'], list)
             and 1 <= len(query['fields']) <= 16, 'invalid RDB projection')
    table, key = query['table'], query['key']
    fields = {name: name.split('.') for name in query['fields']}
    _require(len(fields) == len(query['fields']) and key not in fields and all(
        isinstance(name, str) and IDENTIFIER.fullmatch(name) for name in (table, key, *(part for parts in fields.values() for part in parts)))
        and all(len(parts) in (1, 2) for parts in fields.values()), 'invalid RDB projection identifiers')
    columns = list(dict.fromkeys([key, *(parts[0] for parts in fields.values())]))
    schema = query.get('schema_columns')
    if 'schema_columns' in query:
        _require(isinstance(schema, list) and 1 <= len(schema) <= 128
                 and all(isinstance(column, str) and IDENTIFIER.fullmatch(column) for column in schema)
                 and len(set(schema)) == len(schema) and set(columns) <= set(schema),
                 'invalid expected RDB schema columns')
    with TemporaryDirectory(prefix='i2h-native-rdb-') as folder:
        db_path = Path(folder) / 'snapshot.db'
        for suffix, raw in files.items():
            db_path.with_name('snapshot.db' + suffix).write_bytes(raw)
        with closing(sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True)) as connection:
            connection.execute('PRAGMA query_only = ON')
            connection.execute('PRAGMA trusted_schema = OFF')
            connection.set_progress_handler(lambda: 1, 200000)
            entry = connection.execute('SELECT type FROM sqlite_schema WHERE name = ?', (table,)).fetchone()
            _require(entry == ('table',), 'RDB projection requires an ordinary table')
            if schema is not None:
                actual = [row[1] for row in connection.execute(f'PRAGMA table_xinfo("{table}")')]
                _require(actual == schema, 'protected RDB schema columns differ from the approved list')
            projection = ', '.join(f'source_row."{column}"' for column in columns)
            sql = f'SELECT {projection} FROM "{table}" AS source_row LIMIT 1025'
            rows = connection.execute(sql).fetchall()
    _require(len(rows) <= 1024, 'RDB projection exceeds the replay result limit')
    values = {}
    for row in rows:
        source = dict(zip(columns, row))
        identity = source[key]
        _require(isinstance(identity, str) and bool(identity) and identity not in values, 'RDB projection key is not unique text')
        values[identity] = {name: _project_field(source, parts) for name, parts in fields.items()}
    return values


def _exists_query(path):
    return (f'if [ -e {path} ] || [ -L {path} ]; then\n echo CUIKE_NODE_EXISTS=1\n'
            'else\n echo CUIKE_NODE_EXISTS=0\nfi')


def _snapshot(directory, origin, commands, device, bundle, name, database, item, queries):
    before, after = item['before'], item['after']
    entries = item['files']
    _require(type(before) is int and type(after) is int and 1 < before < after < len(commands)-1
             and isinstance(entries, list) and len(entries) in (1, 2) and after == before + len(entries) + 1,
             'invalid protected RDB transfer interval')
    suffixes = ('', '-wal')[:len(entries)]
    remotes = [database + suffix for suffix in suffixes]
    hashed = ['shell', '-b', bundle, shlex.join(['sha256sum', *remotes])]
    wal = ['shell', '-b', bundle, _exists_query(database + '-wal')]
    for idx in (before-1, after+1):
        command, output = _command(commands[idx], device)
        _require(command == wal and output.strip() == f'CUIKE_NODE_EXISTS={len(entries)-1}', 'RDB WAL membership changed')
    args, prior = _command(commands[before], device)
    _require(args == hashed and _command(commands[after], device) == (hashed, prior), 'database changed during transfer')
    lines = prior.splitlines()
    _require(len(lines) == len(entries), 'RDB hash output does not cover all files')
    raw = {}
    for index, (suffix, remote, artifact, line) in enumerate(zip(suffixes, remotes, entries, lines), before+1):
        expected, path = line.split(maxsplit=1)
        _require(path == remote and HASH.fullmatch(expected) and artifact['sha256'] == expected, 'native RDB file digest differs')
        output_bytes = _raw_file(directory, artifact)
        addr, output = _command(commands[index], device)
        dest = Path(addr[-1])
        _require(addr[:-1] == ['file', 'recv', '-b', bundle, remote] and dest.is_relative_to(origin)
                 and dest.parts[-2:] == (name, Path(remote).name)
                 and re.search(fr'^FileTransfer finish, Size:{len(output_bytes)}, File count = 1(?:,|$)', output, re.M),
                 'RDB file transfer does not match its protected session')
        raw[suffix] = output_bytes
    try:
        return {label: _rows(raw, query) for label, query in queries.items()}
    except sqlite3.Error as error:
        raise ValueError(f'cannot replay protected RDB snapshot {name}: {error}') from error


def _event(commands, device, bundle, app, frames, entry):
    index, kind = entry['index'], entry['kind']
    _require(type(index) is int and 0 < index < len(commands), 'invalid native flow command index')
    before = frames[entry['before']][0] if 'before' in entry else 0
    after = frames[entry['after']][0] if 'after' in entry else len(commands)
    _require(before < index < after, 'native operation is outside its observed frame interval')
    args, output = _command(commands[index], device)
    if kind == 'home':
        _require('before' in entry and 'after' in entry and frames[entry['before']][3] != 'system_home'
                 and frames[entry['after']][3] == 'system_home'
                 and args == ['shell', 'uitest uiInput keyEvent Home'] and output.strip() == 'No Error',
                 'expected native Home key from the app to the system desktop')
    elif kind == 'launcher_return':
        _require('before' in entry and 'after' in entry and frames[entry['before']][3] == 'system_home'
                 and frames[entry['after']][3] != 'system_home', 'expected a native desktop to app return')
        viewport, records = _foreground_launcher(frames[entry['before']][1])
        prefix = f'SwiperPage_GridItem_[{bundle}___'
        icons = [attrs for row in records if (attrs := row['attributes']).get('type') == 'GridItem'
                 and attrs.get('id', '').startswith(prefix)]
        _require(len(icons) == 1 and args == ['shell', 'uitest uiInput click ' + _center(icons[0], viewport)]
                 and output.strip() == 'No Error', 'native desktop tap does not select the signed app icon')
    elif kind == 'tap':
        _require('before' in entry and 'after' in entry, 'native tap requires bracketing frames')
        action = {key: entry[key] for key in ('selector', 'descendant', 'sibling') if key in entry}
        _tap_control(commands, device, bundle, frames[entry['before']], {**action, 'command_index': index})
    elif kind == 'launch':
        _require('after' in entry, 'native launch requires a resulting frame')
        expected = ['aa', 'start', '-a', app, '-b', bundle]
        if address := entry.get('uri'):
            _require('before' in entry and re.fullmatch(r'[a-zA-Z][a-zA-Z0-9+.-]*://[^\s]{1,300}', address),
                     'invalid protected app URI')
            expected += ['-A', 'ohos.want.action.viewData', '-U', address]
        _require(len(args) == 2 and args[0] == 'shell' and shlex.split(args[1]) == expected
                 and 'start ability successfully' in output, 'protected app launch command differs')
    elif kind == 'stop':
        _require(args == ['shell', f'aa force-stop {bundle}'] and output.strip() == 'force stop process successfully.',
                 'protected app stop command differs')
    elif kind == 'swipe':
        _require('before' in entry and 'after' in entry and isinstance(entry.get('input'), str)
                 and re.fullmatch(r'uitest uiInput swipe (?:[0-9]{1,5} ){4}[0-9]{1,5}', entry['input'])
                 and args == ['shell', entry['input']] and output.strip() == 'No Error', 'protected app swipe command differs')
    else:
        raise ValueError('unknown protected app operation')
    return index


def _check(item, rows, events):
    kind = item['kind']
    if kind == 'same':
        names = item['snapshots']
        _require(isinstance(names, list) and len(set(names)) >= 2, 'same rows require two or more different captures')
        equal = all(rows[name] == rows[names[0]] for name in names)
    elif kind == 'added':
        old, new = rows[item['before']], rows[item['after']]
        added = new.keys() - old.keys()
        equal = (len(added) == 1 and all(new.get(key) == value for key, value in old.items())
                 and all(new[next(iter(added))].get(key) == value for key, value in item['where'].items()))
    elif kind == 'uri_row':
        event = events[item['event']]
        prefix = item['prefix']
        address = event.get('uri', '')
        owned = rows[item['snapshot']].get(address.removeprefix(prefix))
        equal = (event['kind'] == 'launch' and bool(prefix) and address.startswith(prefix) and owned is not None
                 and all(owned.get(key) == value for key, value in item['where'].items()))
    else:
        raise ValueError('unknown protected RDB relation')
    _require(equal, f'protected RDB relation did not hold: {item["name"]}')


def _display_value(value):
    if isinstance(value, str):
        return value
    if type(value) is int:
        return str(value)
    _require(type(value) is float and isfinite(value), 'RDB display field must be text or a finite number')
    return str(int(value)) if value.is_integer() else str(value)


def _row_view(item, snapshots, projections, events, frames, bundle):
    fields = {'name', 'kind', 'candidates', 'reference', 'links', 'display', 'observations'}
    _require(item.keys() == fields and isinstance(item['links'], dict) and len(item['links']) <= 4
             and isinstance(item['display'], list) and 1 <= len(item['display']) <= 12
             and isinstance(item['observations'], list) and 1 <= len(item['observations']) <= 8,
             'invalid RDB row-view check')
    candidate_label, reference = item['candidates'], item['reference']
    _require(candidate_label not in item['links'] and reference.keys() == {'projection', 'key', 'field'},
             'invalid RDB row-view reference or link')
    selectors = []
    for display in item['display']:
        _require({'projection', 'field', 'selector'} <= display.keys() <= {'projection', 'field', 'selector', 'prefix', 'suffix'}
                 and display['projection'] in (candidate_label, *item['links'])
                 and 'text' not in display['selector'], 'invalid RDB display projection')
        for side in ('prefix', 'suffix'):
            value = display.get(side, '')
            _require(isinstance(value, str) and len(value) <= 32, 'invalid RDB display text wrapper')
        _validate_selector({**display['selector'], 'text': ''})
        selectors.append(display)
    observed_ids, indices = {}, []
    for observation in item['observations']:
        _require(observation.keys() == {'event', 'snapshot'}, 'invalid RDB row-view observation')
        event_name, snapshot_name = observation['event'], observation['snapshot']
        event, snapshot = events[event_name], snapshots[snapshot_name]
        _require(event_name not in observed_ids and event['kind'] in ('tap', 'launch')
                 and (snapshot['before_event'] == event_name or snapshot['after_frame'] == event['after']),
                 'RDB row-view capture is not adjacent to its app operation')
        chosen = projections[snapshot_name]
        expected = chosen[reference['projection']][reference['key']][reference['field']]
        candidates = chosen[candidate_label]
        _require(isinstance(expected, str) and expected in candidates, 'RDB row-view reference has no candidate record')
        tree = frames[event['after']][1]
        _, records, active = _active_tree(tree, bundle)
        scope = _subtree(records, active) if active is not None else range(len(records))
        present = [records[index]['attributes'] for index in scope]
        matched = []
        for identity, row in candidates.items():
            joined = {candidate_label: row, **{label: chosen[label].get(row[field])
                                               for label, field in item['links'].items()}}
            if any(related is None for related in joined.values()):
                continue
            actual = [{**d['selector'], 'text': d.get('prefix', '') +
                       _display_value(joined[d['projection']][d['field']]) + d.get('suffix', '')} for d in selectors]
            if all(sum(_selector_matches(attrs, selector) for attrs in present) == 1 for selector in actual):
                matched.append(identity)
        _require(matched == [expected], 'active native controls do not identify a unique referenced RDB row')
        observed_ids[event_name] = expected
        indices.append(event['index'])
    _require(indices == sorted(indices) and len(set(observed_ids.values())) == 1,
             'RDB row-view observations identify different records or are out of order')
    return observed_ids


def _capture_only(args):
    return (_capture_or_log(args, None) or (len(args) == 2 and args[0] == 'shell'
            and args[1].startswith('hilog -x -T ') and NAME.fullmatch(args[1].removeprefix('hilog -x -T '))))


def _preference_reads(spec, commands, device, bundle):
    _require(isinstance(spec, list) and len(spec) <= 16, 'expected bounded native preference reads')
    approved = set()
    for row in spec:
        _require(row.keys() == {'index', 'path'}, 'unexpected preference read fields')
        index, path = row['index'], row['path']
        _require(type(index) is int and 0 <= index < len(commands) and index not in approved and _relative(path)
                 and re.fullmatch(r'data/storage/el2/base/(?:haps/[\w-]+/)?preferences/[\w.-]+', path),
                 'preference read is outside the app scope')
        args, output = _command(commands[index], device)
        _require(args == ['shell', '-b', bundle, _exists_query(path)]
                 and output in ('CUIKE_NODE_EXISTS=0\n', 'CUIKE_NODE_EXISTS=1\n'),
                 'native preference existence query did not complete')
        approved.add(index)
    return approved


def _log_delta(item, commands, device, bundle, events, frames):
    _require(item.keys() == {'name', 'kind', 'event', 'before', 'after', 'followup', 'tag', 'message'},
             'invalid RDB log check fields')
    event = events[item['event']]
    before, after = item['before'], item['after']
    followup = frames[item['followup']][0]
    _require(type(before) is int and type(after) is int and event['kind'] in ('tap', 'launch', 'launcher_return')
             and 0 < before == event['index']-1 < frames[event['after']][0] < after < followup < len(commands)
             and followup-before <= 64 and not any(before < other['index'] < followup
                 for other in events.values() if other is not event), 'RDB log event is outside its operation interval')
    first_args, first_output = _command(commands[before], device)
    last_args, last_output = _command(commands[after], device)
    _require(first_args == last_args == ['shell', 'hilog -x -T ' + item['tag']],
             'RDB log event did not use the same native tag query')
    return {'operation': item['event'], 'observation': _new_own_log_event(
        bundle, item['tag'], item['message'], first_output, last_output),
        'before_sha256': commands[before]['stdout_sha256'], 'after_sha256': commands[after]['stdout_sha256']}


def _flow_frame(directory, origin, commands, device, bundle, row):
    if row.get('kind') != 'system_home':
        return _frame(directory, origin, commands, device, bundle, row, {'observations': []})
    _require(row.keys() == {'kind', 'capture_index', 'layout'}, 'invalid protected system desktop capture')
    index = row['capture_index']
    tree, ref = _captured_layout(directory, origin, commands, device, index, row['layout'], {'observations': []})
    _, records = _foreground_launcher(tree)
    _require(any(a.get('type') == 'Grid' and re.fullmatch(r'SwiperPage_Grid_WorkSpace_[0-9]+', a.get('id', ''))
                 for r in records if (a := r['attributes'])), 'focused launcher is not its desktop workspace')
    return index, tree, ref, 'system_home'


def _continuity(event, previous, next_index, commands, device, bundle, frames):
    _require(previous is not None and previous['kind'] == 'home' and previous['after'] == event['before'],
             'desktop return lacks the preceding Home transition')
    proof = event['process']
    _require(proof.keys() == {'before_index', 'after_index'}, 'unexpected native process receipt fields')
    before, after = proof['before_index'], proof['after_index']
    _require(type(before) is int and type(after) is int
             and frames[event['before']][0]+1 < before < event['index']
             < frames[event['after']][0]+1 < after < next_index, 'process receipt does not bracket the desktop return')
    observed = [_command(commands[index], device) for index in (before, after)]
    expected = ['shell', f'pidof {bundle}']
    _require(observed[0][0] == observed[1][0] == expected and re.fullmatch('[1-9][0-9]*\n?', observed[0][1])
             and observed[0][1].strip() == observed[1][1].strip(), 'different app process after the desktop return')
    return (before, after), observed[0][1].strip()


def evaluate_vibration(root, hap_hash, device, entry, envelope, binding):
    _require(envelope.keys() == {'contract', 'criterion_sha256', 'flow', 'comparison'}
             and envelope['criterion_sha256'] == entry['criterion_sha256'], 'vibration comparison belongs to another criterion')
    prefix = Path(binding['path']).parent
    directory = (root / prefix).resolve(strict=True)
    flow, flow_ref = _ref(directory, envelope['flow'])
    _require(flow.keys() == {'transcript', 'host_handoff', 'install_index', 'ability', 'frames', 'events',
                              'process_indices', 'comparison', 'toggle'}, 'unexpected vibration flow fields')
    run, origin, run_ref, active_ref = _protected_session(directory, device, flow['transcript'])
    bundle, commands = run['bundle'], run['commands']
    handoff, handoff_ref = _ref(directory, flow['host_handoff'])
    install_index = flow['install_index']
    _require(type(install_index) is int and 0 <= install_index < len(commands)-1
             and isinstance(flow['ability'], str) and NAME.fullmatch(flow['ability'])
             and 1 <= len(flow['frames']) <= 48 and 1 <= len(flow['events']) <= 48
             and 1 <= len(flow['comparison']) <= 8, 'invalid or unbounded vibration action flow')
    install = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff,
                            handoff_ref, commands, install_index)
    frames = {name: _flow_frame(directory, origin, commands, device, bundle, row)
              for name, row in flow['frames'].items()}
    events = {item['name']: item for item in flow['events']}
    order = [_event(commands, device, bundle, flow['ability'], frames, item) for item in flow['events']]
    _require(len(events) == len(order) and order == sorted(set(order))
             and install_index+1 < order[0] and flow['events'][0]['kind'] == 'launch'
             and 'uri' not in flow['events'][0] and all(row['kind'] in ('tap','swipe') for row in flow['events'][1:]),
             'vibration flow must use one ordinary production launch and ordered input')
    for event in events.values():
        index = event['index']
        before = frames[event['before']][0] if 'before' in event else index-1
        after = frames[event['after']][0]
        _require(not any(before < other < after for other in order if other != index),
                 'another input intervened between the vibration action and its result')
    start, end = flow['process_indices']
    _require(type(start) is int and type(end) is int and order[0] < start < order[1]
             and order[-1] < end < len(commands), 'missing bracketing vibration process identity')
    expected = ['shell', f'pidof {bundle}']
    executable, output = _command(commands[start], device)
    _require(executable == expected and re.fullmatch(r'[1-9][0-9]*\n?', output)
             and _command(commands[end], device) == (expected, output),
             'vibration observations belong to different app processes')
    allowed, observations = set(order) | {start, end}, {}
    toggle = events[flow['toggle']]
    _require(toggle['kind'] == 'tap', 'vibration preference transition requires a real tap')
    for name, pair in flow['comparison'].items():
        observed, reads = _compare_vibration_windows(pair, commands, device, bundle, frames, events, output.strip())
        _require(observed['enabled']['action'] < toggle['index'] < observed['disabled']['action'],
                 'vibration toggle must separate enabled and disabled inputs')
        observations[name] = observed
        allowed.update(reads)
    _require(all(index in allowed or _capture_only(_command(commands[index], device)[0])
                 for index in range(order[0]+1, end)), 'unrecorded operation during vibration comparison')
    name = envelope['comparison']
    _require(name in observations, 'criterion is missing the selected vibration comparison')
    artifacts = [{**ref, 'path': (prefix / ref['path']).as_posix()}
                 for ref in (run_ref, active_ref, handoff_ref, flow_ref, *(frame[2] for frame in frames.values()))]
    return {'contract': VIBRATION_CONTRACT, 'run_id': run['run_id'], 'device': device, 'hap_sha256': hap_hash,
            'binding': binding, 'transcript': artifacts[0], 'install': install[2], 'artifacts': artifacts + install,
            'comparison': name, 'process': output.strip(), 'requests': observations[name]}


def _phase_remaining(tree, bundle, selector):
    _validate_selector(selector)
    _, records, active = _active_tree(tree, bundle)
    scope = _subtree(records, active) if active is not None else range(len(records))
    counts = [records[index]['attributes'].get('text') for index in scope
              if _selector_matches(records[index]['attributes'], selector)]
    _require(len(counts) == 1 and isinstance(counts[0], str) and re.fullmatch(r'[0-9]{2}:[0-5][0-9]', counts[0]),
             'expected one native countdown in the active stage')
    minutes, seconds = map(int, counts[0].split(':'))
    return minutes*60+seconds


def _stage_crossing(start, end, boundary, desktop_span=None):
    _require(type(boundary) is int and 0 < end <= boundary < start, 'native countdown did not cross the approved stage')
    if desktop_span is not None:
        _require(type(desktop_span) is int and (start-boundary)*10**9 <= desktop_span <= 120*10**9,
                 'desktop interval does not cover the approved stage boundary')


def _stage_vibration_result(commands, device, bundle, samples, pid):
    first, front, before, desktop, resumed = [_vibration_projection(commands[index], device, bundle) for index in samples]
    positive = [line for line in front.keys()-first.keys() if front[line][0] == pid]
    _require(len(positive) == 1 and front[positive[0]][1] in ('effect:haptic.notice.success | count:1', 'duration:30'),
             'foreground stage transition lacks one positive vibration record')
    _require(positive[0] in before and positive[0] in desktop
             and not any(desktop[line][0] == pid for line in desktop.keys()-before.keys()),
             'background stage transition emitted feedback or lost its positive control')
    _require(positive[0] in resumed, 'return to foreground lost its positive control')
    return positive[0], sum(resumed[line][0] == pid for line in resumed.keys()-desktop.keys())


def _desktop_observation_span(trace, run_id, device, frames, points):
    _require(trace['run_id'] == run_id and trace['device'] == device, 'desktop clock trace belongs to another run')
    stamps = []
    for name in points:
        recorded, frame = trace['frames'][name], frames[name]
        _require(recorded['index'] == frame[0] and recorded['sha256'] == frame[2]['sha256']
                 and recorded['path'] == frame[2]['path'] and type(recorded['host_monotonic_ns']) is int,
                 'desktop clock trace does not bind the captured frame')
        stamps.append(recorded['host_monotonic_ns'])
    return stamps[1]-stamps[0]


def evaluate_stage_vibration(root, hap_hash, device, entry, envelope, binding):
    _require(envelope.keys() == {'contract', 'criterion_sha256', 'flow'}
             and envelope['criterion_sha256'] == entry['criterion_sha256'], 'stage comparison belongs to another criterion')
    prefix = Path(binding['path']).parent
    directory = (root / prefix).resolve(strict=True)
    flow, flow_ref = _ref(directory, envelope['flow'])
    _require(flow.keys() == {'transcript', 'host_handoff', 'install_index', 'ability', 'frames', 'events', 'process',
                              'foreground', 'background', 'resume_read', 'countdown', 'boundary_remaining', 'desktop_trace'},
             'unexpected stage observation fields')
    run, origin, run_ref, active_ref = _protected_session(directory, device, flow['transcript'])
    bundle, commands = run['bundle'], run['commands']
    handoff, handoff_ref = _ref(directory, flow['host_handoff'])
    install_index = flow['install_index']
    _require(type(install_index) is int and 0 <= install_index < len(commands)-1 and NAME.fullmatch(flow['ability'])
             and 4 <= len(flow['frames']) <= 48 and 3 <= len(flow['events']) <= 48, 'invalid stage observation flow')
    install = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff,
                            handoff_ref, commands, install_index)
    frames = {key: _flow_frame(directory, origin, commands, device, bundle, row)
              for key, row in flow['frames'].items()}
    events = {row['name']: row for row in flow['events']}
    order = [_event(commands, device, bundle, flow['ability'], frames, row) for row in flow['events']]
    first_event = flow['events'][0]
    _require(len(events) == len(order) and order == sorted(set(order)) and install_index+1 < order[0]
             and first_event['kind'] == 'launch' and 'uri' not in first_event, 'stage comparison requires normal production launch')
    _require_production_launch(commands, order[0], device, bundle, flow['ability'])
    for row in flow['events']:
        before = frames[row['before']][0] if 'before' in row else row['index']-1
        after = frames[row['after']][0]
        _require(not any(before < i < after and i != row['index'] for i in order), 'another input intervened before stage arrival')
    process = flow['process']
    _require(isinstance(process, list) and len(process) == 3 and all(type(i) is int for i in process)
             and order[0] < process[0] < order[1] and process[-1] < len(commands), 'missing stage process observations')
    observed = [_command(commands[i], device) for i in process]
    _require(observed[0][0] == ['shell', f'pidof {bundle}'] and re.fullmatch(r'[1-9][0-9]*\n?', observed[0][1])
             and all(row == observed[0] for row in observed), 'stage comparison used a different application process')

    front, back = flow['foreground'], flow['background']
    keys = {'start', 'end', 'before', 'after'}
    _require(front.keys() == keys and back.keys() == keys | {'home', 'return'}, 'missing stage window fields')
    leave, resume = (events[back[key]] for key in ('home', 'return'))
    _require(leave['kind'] == 'home' and resume['kind'] == 'launcher_return' and leave['before'] == back['start']
             and resume['after'] == back['end'] and [row['index'] for row in flow['events'] if row['kind'] in
                 ('home','launcher_return')] == [leave['index'], resume['index']], 'missing the unique desktop roundtrip')
    active_frames = [frames[row[key]] for row in (front, back) for key in ('start', 'end')]
    a, b, c, d = (frame[0] for frame in active_frames)
    first_desktop, last_desktop = (frames[name] for name in (leave['after'], resume['before']))
    _require(first_desktop[3] == last_desktop[3] == 'system_home', 'background comparison requires two native desktop frames')
    samples = [front['before'], front['after'], back['before'], back['after'], flow['resume_read']]
    _require(all(type(index) is int for index in samples) and samples == [a+2, b+2, c+2, last_desktop[0]+2, d+2]
             and process[0] < a < samples[0] < b < samples[1] < c < samples[2] < leave['index'] < first_desktop[0]
             < last_desktop[0] < samples[3] < process[1] < resume['index'] < d < samples[4] < process[2],
             'native service reads do not bracket the two stage comparisons')
    _require(not any(samples[0] < i < samples[1] or leave['index'] < i < resume['index'] for i in order),
             'another input intervened during the stage observation')
    seconds = [_phase_remaining(frame[1], bundle, flow['countdown']) for frame in active_frames]
    trace, trace_ref = _ref(directory, flow['desktop_trace'])
    span = _desktop_observation_span(trace, run['run_id'], device, frames, (leave['after'], resume['before']))
    _stage_crossing(*seconds[:2], flow['boundary_remaining'])
    _stage_crossing(*seconds[2:], flow['boundary_remaining'], span)
    pid = observed[0][1].strip()
    positive, resumed = _stage_vibration_result(commands, device, bundle, samples, pid)
    allowed = set(order) | set(samples) | set(process)
    _require(all(i in allowed or _capture_only(_command(commands[i], device)[0])
                 for i in range(order[0]+1, process[-1])), 'unrecorded operation during the stage comparison')
    artifacts = [{**ref, 'path': (prefix / ref['path']).as_posix()}
                 for ref in (run_ref, active_ref, handoff_ref, flow_ref, trace_ref, *(frame[2] for frame in frames.values()))]
    return {'contract': STAGE_VIBRATION_CONTRACT, 'run_id': run['run_id'], 'device': device, 'hap_sha256': hap_hash,
            'binding': binding, 'transcript': artifacts[0], 'install': install[2], 'artifacts': artifacts + install,
            'process': pid, 'foreground': positive, 'background_requests': 0, 'resume_requests': resumed,
            'desktop_span_ns': span,
            'remaining_seconds': {'foreground': seconds[:2], 'background': seconds[2:]}}


def evaluate(root, hap_hash, device, entry, envelope, binding):
    _require(set(envelope) == {'contract', 'criterion_sha256', 'flow', 'events', 'checks'}
             and envelope['criterion_sha256'] == entry['criterion_sha256'], 'protected RDB flow belongs to another criterion')
    prefix = Path(binding['path']).parent
    directory = (root / prefix).resolve(strict=True)
    flow, flow_ref = _ref(directory, envelope['flow'])
    run, origin, run_ref, active_ref = _protected_session(directory, device, flow['transcript'])
    bundle, commands = run['bundle'], run['commands']
    handoff, handoff_ref = _ref(directory, flow['host_handoff'])
    install = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff,
                            handoff_ref, commands, flow['install_index'])
    _require(isinstance(flow['ability'], str) and NAME.fullmatch(flow['ability']), 'invalid protected RDB app ability')
    _require(1 <= len(flow['frames']) <= 32 and 1 <= len(flow['events']) <= 32 and 1 <= len(flow['snapshots']) <= 32,
             'unbounded protected RDB flow')
    frames = {name: _flow_frame(directory, origin, commands, device, bundle, value)
              for name, value in flow['frames'].items()}
    events, indices = {}, []
    for event in flow['events']:
        name = event['name']
        _require(isinstance(name, str) and NAME.fullmatch(name) and name not in events, 'invalid protected app event name')
        events[name] = event
        indices.append(_event(commands, device, bundle, flow['ability'], frames, event))
    _require(indices == sorted(set(indices)) and flow['install_index']+1 < indices[0]
             and flow['events'][0]['kind'] == 'launch' and 'uri' not in flow['events'][0], 'protected flow must start with the installed app')
    for event in events.values():
        index = event['index']
        before = frames[event['before']][0] if 'before' in event else index-1
        after = frames[event['after']][0] if 'after' in event else index+1
        _require(not any(before < other < after for other in indices if other != index),
                 'another native operation intervened between the approved frames')
    _require(all(isinstance(name, str) and NAME.fullmatch(name) for name in flow['snapshots']), 'invalid RDB snapshot name')
    database = flow['database']
    _require(_relative(database) and re.fullmatch(r'data/storage/el2/database/(?:[\w.-]+/)+[\w.-]+\.db', database),
             'protected RDB file must be app-scoped')
    additional = flow.get('additional_queries', {})
    _require(isinstance(additional, dict) and len(additional) <= 7
             and all(label != 'primary' and NAME.fullmatch(label) for label in additional), 'invalid additional RDB projections')
    queries = {'primary': flow['query'], **additional}
    supplemental_reads = _preference_reads(flow.get('preference_reads', []), commands, device, bundle)
    projections, allowed, files = {}, set(indices) | supplemental_reads, []
    return_processes = {}
    ordered = flow['events']
    for position, event in enumerate(ordered):
        if event['kind'] == 'launcher_return':
            following = ordered[position+1]['index'] if position+1 < len(ordered) else len(commands)
            process_indices, pid = _continuity(event, ordered[position-1] if position else None, following,
                                               commands, device, bundle, frames)
            allowed.update(process_indices)
            return_processes[event['name']] = pid
    for name, snapshot in flow['snapshots'].items():
        after_name, before_name = snapshot['after_frame'], snapshot['before_event']
        _require(frames[after_name][0]+1 < snapshot['before']-1
                 and snapshot['after']+1 < events[before_name]['index']
                 and not any(frames[after_name][0] < index < events[before_name]['index'] for index in indices),
                 'RDB read is outside its approved operation interval')
        projections[name] = _snapshot(directory, origin, commands, device, bundle, name, database, snapshot, queries)
        allowed.update(range(snapshot['before']-1, snapshot['after']+2))
        files.extend(snapshot['files'])
    end = max(frame[0]+1 for frame in frames.values())
    _require(all(index in allowed or _capture_only(_command(commands[index], device)[0])
                 for index in range(indices[0], end+1)), 'unrecorded operation during protected RDB flow')
    checks, row_views, log_events = {}, {}, {}
    rows = {name: result['primary'] for name, result in projections.items()}
    for item in flow['checks']:
        _require(item['name'] not in checks, 'duplicate protected RDB relation')
        if item['kind'] == 'row_view':
            row_views[item['name']] = _row_view(item, flow['snapshots'], projections, events, frames, bundle)
        elif item['kind'] == 'log_delta':
            log_events[item['name']] = _log_delta(item, commands, device, bundle, events, frames)
        else:
            _check(item, rows, events)
        checks[item['name']] = item
    for key, found in (('events', events), ('checks', checks)):
        selected = envelope[key]
        _require(isinstance(selected, list) and bool(selected) and len(set(selected)) == len(selected)
                 and set(selected) <= found.keys(), 'criterion has missing protected RDB observations')
    artifacts = [{**ref, 'path': (prefix / ref['path']).as_posix()}
                 for ref in (run_ref, active_ref, handoff_ref, flow_ref, *(row[2] for row in frames.values()), *files)]
    chosen_views = {name: row_views[name] for name in envelope['checks'] if name in row_views}
    _require(all(set(result) <= set(envelope['events']) for result in chosen_views.values()),
             'criterion does not include the native operations of its row-view check')
    chosen_logs = {name: log_events[name] for name in envelope['checks'] if name in log_events}
    _require(all(value['operation'] in envelope['events'] for value in chosen_logs.values()),
             'criterion does not include the operation of its native log check')
    for log in chosen_logs.values():
        if log['operation'] in return_processes:
            _require(log['observation'].split()[2] == return_processes[log['operation']],
                     'log event was not emitted by the resumed application process')
    active_processes = {name: return_processes[name] for name in envelope['events'] if name in return_processes}
    return {'contract': CONTRACT, 'run_id': run['run_id'], 'device': device, 'hap_sha256': hap_hash,
            'binding': binding, 'transcript': artifacts[0], 'install': install[2], 'artifacts': artifacts + install,
            'actions': {name: events[name]['index'] for name in envelope['events']}, 'checks': envelope['checks'],
            **({'row_views': chosen_views} if chosen_views else {}),
            **({'log_events': chosen_logs} if chosen_logs else {}),
            **({'return_processes': active_processes} if active_processes else {})}
