"""Read-only acceptance of hash-bound files observed inside a protected UI run.

This contract consumes a producer transcript, never executes its commands and
never treats the producer's expected values or PASS labels as an oracle.
"""
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path, PurePosixPath
import re
import shlex
import stat

from native_scenario_evidence import CONTRACT as UI_CONTRACT, checked_layout

CONTRACT = 'protected-native-file-evidence-v1'
OBSERVATIONS = 'protected-native-file-observation-v1'
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
HASH = re.compile('[0-9a-f]{64}')
CONTEXT = ('bundle', 'device', 'hap_sha256', 'runner_sha256', 'fixture_sha256',
           'acceptance_plan_sha256', 'host_handoff_sha256')
FORMAT = '%i|%a|%u|%g|%s|%Y|%f'


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _relative(value):
    return (isinstance(value, str) and bool(value) and '\\' not in value
            and not PurePosixPath(value).is_absolute() and '..' not in PurePosixPath(value).parts
            and str(PurePosixPath(value)) == value)


def _json_equal(left, right):
    # JSON booleans must not compare equal to numeric one/zero.
    return type(left) is type(right) and json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def valid_predicate(value):
    if not isinstance(value, dict) or value.keys() - {'receipt', 'observation', 'path', 'exists', 'json_equal', 'json_formats', 'same_fields_as', 'greater_fields_than'}:
        return False
    if (not {'receipt', 'observation', 'path', 'exists'} <= value.keys()
            or not isinstance(value['receipt'], str) or not NAME.fullmatch(value['receipt'])
            or not value['receipt'].endswith('.json')
            or not isinstance(value['observation'], str) or not NAME.fullmatch(value['observation'])
            or not _relative(value['path']) or not value['path'].startswith('data/storage/el2/')
            or type(value['exists']) is not bool):
        return False
    fields = value.get('json_equal')
    if not value['exists']:
        return fields is None and not set(value) & {'same_fields_as', 'greater_fields_than', 'json_formats'}
    if not isinstance(fields, dict) or not fields or any(not isinstance(k, str) or not k for k in fields):
        return False
    try:
        json.dumps(fields, allow_nan=False)
    except (ValueError, TypeError, OverflowError):
        return False
    formats = value.get('json_formats', {})
    if not isinstance(formats, dict) or any(not isinstance(k, str) or not k
            or v not in ('uuid', 'finite_number', 'nonempty_string') for k, v in formats.items()):
        return False
    for key in ('same_fields_as', 'greater_fields_than'):
        relation = value.get(key)
        if relation is not None and not (isinstance(relation, dict) and relation.keys() == {'observation', 'fields'}
                and isinstance(relation['observation'], str) and NAME.fullmatch(relation['observation']) is not None
                and relation['observation'] != value['observation'] and isinstance(relation['fields'], list)
                and bool(relation['fields']) and all(isinstance(k, str) and k for k in relation['fields'])
                and len(set(relation['fields'])) == len(relation['fields'])):
            return False
    return True



def _artifact_path(directory, name):
    _require(_relative(name), 'file evidence requires an in-run relative path')
    directory = Path(directory).resolve(); lexical = directory / name
    _require(not any(p.is_symlink() for p in (lexical, *lexical.parents)
                     if p != directory and p.is_relative_to(directory)), 'file evidence uses a symbolic link')
    path = lexical.resolve(strict=True)
    _require(path.is_relative_to(directory) and path.is_file(), 'file evidence escaped its UI run')
    return path


def _file(directory, name, expected=None):
    path = _artifact_path(directory, name)
    raw = path.read_bytes()
    _require(len(raw) <= 32 * 1024 * 1024, 'file evidence input exceeds 32 MiB')
    digest = sha256(raw).hexdigest()
    if expected is not None:
        _require(isinstance(expected, str) and HASH.fullmatch(expected) and digest == expected,
                 'file evidence digest changed')
    value = json.loads(raw)
    _require(isinstance(value, dict), 'file evidence must be a JSON object')
    return value, {'path': name, 'sha256': digest}


def _ref(directory, value):
    _require(isinstance(value, dict) and value.keys() == {'path', 'sha256'}, 'invalid file evidence reference')
    return _file(directory, value['path'], value['sha256'])


def _stamp(text, directory):
    match = re.fullmatch(r'([1-9][0-9]*)\|([0-7]+)\|([0-9]+)\|([0-9]+)\|([0-9]+)\|([0-9]+)\|([a-fA-F0-9]+)\n?', text)
    _require(match is not None, 'invalid device file stat')
    inode, mode, uid, gid, size, mtime, native = match.groups(); native = int(native, 16)
    _require(stat.S_IFMT(native) == (stat.S_IFDIR if directory else stat.S_IFREG)
             and native & 0o7777 == int(mode, 8), 'device file type or mode changed')
    return {'inode': inode, 'permission': int(mode, 8), 'uid': int(uid), 'gid': int(gid),
            'size': int(size), 'mtime_seconds': int(mtime), 'native_mode': native}


def _time(value):
    _require(isinstance(value, str), 'file observation requires a capture time')
    result = datetime.fromisoformat(value)
    _require(result.tzinfo is not None, 'file capture time must include its timezone')
    return result


def _command(row, context, expected, *, script=False):
    argv = row.get('argv')
    _require(isinstance(argv, list) and len(argv) == 7 and isinstance(argv[0], str)
             and Path(argv[0]).is_absolute() and Path(argv[0]).name == 'hdc'
             and argv[1:6] == ['-t', context['device'], 'shell', '-b', context['bundle']],
             'file command device, bundle or transport differs')
    _require(row.get('status') == 'TERMINAL' and type(row.get('exit_code')) is int
             and row['exit_code'] == 0 and row.get('stderr') == '' and isinstance(row.get('stdout'), str),
             'file command did not terminate successfully')
    _require(row.get('stdout_sha256') == sha256(row['stdout'].encode()).hexdigest(), 'file command stdout digest changed')
    _require((argv[6] if script else shlex.split(argv[6])) == expected, 'file command is not the approved read-only operation')
    return row['stdout']


def _attempt(a, transcript, context, root, path, prefix, original):
    first, last = a.get('command_first'), a.get('command_last_exclusive')
    commands = transcript['commands']
    _require(type(first) is int and type(last) is int and 0 <= first < last <= len(commands), 'invalid file command range')
    rows = commands[first:last]
    _require(len(rows) in (2, 7), 'file read has an incomplete command range')
    observed_root = _stamp(_command(rows[0], context, ['stat', '-c', FORMAT, root]), True)
    _require(observed_root == a.get('work_root_stat') and observed_root['inode'] != original['inode']
             and observed_root['uid'] == original['uid'] and a.get('protected_original_root_inode') == original['inode']
             and a.get('source_path') == path, 'file observation read the original root or wrong owner')
    quoted = shlex.quote(path)
    test = f'if [ -L {quoted} ]; then echo {prefix}_SYMLINK; elif [ -e {quoted} ]; then echo {prefix}_PRESENT; else echo {prefix}_ABSENT; fi'
    found = _command(rows[1], context, test, script=True).strip()
    _require(found in (prefix + '_PRESENT', prefix + '_ABSENT'), 'file path is invalid or a symbolic link')
    exists = found == prefix + '_PRESENT'
    _require(type(a.get('exists')) is bool and a['exists'] == exists, 'file existence declaration differs from device')
    _time(a.get('observed_at'))
    if not exists:
        _require(len(rows) == 2 and a.get('stable') is True
                 and not any(k in a for k in ('raw_body', 'json', 'body_sha256')), 'invalid absent-file evidence')
        return {'exists': False, 'stable': True, 'json': None}
    _require(len(rows) == 7, 'file read needs both-end stat and hashes')
    before = _stamp(_command(rows[2], context, ['stat', '-c', FORMAT, path]), False)
    h1 = _command(rows[3], context, ['sha256sum', path]).strip()
    raw = _command(rows[4], context, ['cat', path]).encode()
    h2 = _command(rows[5], context, ['sha256sum', path]).strip()
    after = _stamp(_command(rows[6], context, ['stat', '-c', FORMAT, path]), False)
    _require(before == a.get('stat_before') and after == a.get('stat_after')
             and before['uid'] == after['uid'] == observed_root['uid'] and 0 <= before['size'] <= 65536,
             'file stat or owner differs')
    _require(all(re.fullmatch(r'[a-f0-9]{64}\s+' + re.escape(path), h) for h in (h1, h2)), 'invalid device file hash')
    digest = sha256(raw).hexdigest()
    _require(h1[:64] == a.get('device_sha256_before') and h2[:64] == a.get('device_sha256_after')
             and digest == a.get('body_sha256') and len(raw) == a.get('body_bytes')
             and raw.decode() == a.get('raw_body') and len(raw) <= 65536, 'raw file body differs from recorded device output')
    stable = before == after and h1 == h2 and digest == h1[:64] and len(raw) == before['size']
    _require(type(a.get('stable')) is bool and a['stable'] == stable, 'file stability declaration differs')
    try:
        body = json.loads(raw)
    except ValueError:
        _require(a.get('json_error') == 'INVALID_JSON' and 'json' not in a, 'invalid JSON declaration differs')
        body = None
    else:
        _require(_json_equal(body, a.get('json')), 'recorded JSON differs from raw file')
    return {'exists': True, 'stable': stable, 'json': body, 'body_sha256': digest}


def evaluate(run, scenario, step, predicate):
    """Return a file proof or an unmet predicate; malformed provenance raises ValueError."""
    _require(valid_predicate(predicate), 'invalid native file predicate')
    _require(run.data.get('evidence_contract') == UI_CONTRACT, 'native file evidence requires native-scenario-v2')
    folder = run.path.parent
    envelope, envelope_ref = _file(folder, predicate['receipt'])
    _require(type(envelope.get('schema_version')) is int and envelope['schema_version'] == 1 and envelope.get('evidence_contract') == CONTRACT
             and envelope.get('ui_run_sha256') == run.digest, 'file envelope belongs to another UI run')
    data, data_ref = _ref(folder, envelope['observations'])
    transcript, transcript_ref = _ref(folder, envelope['transcript'])
    legacy, legacy_ref = _ref(folder, run.data['legacy_receipt'])
    _require(legacy.get('native_file_observations') == data_ref, 'UI run does not bind the observed file manifest')
    _require(type(data.get('schema_version')) is int and data['schema_version'] == 1 and data.get('evidence_contract') == OBSERVATIONS
             and data.get('operations') == 'READ_ONLY', 'unknown file observation contract')
    context = {key: run.data.get(key) for key in CONTEXT}
    _require(all(isinstance(value, str) and bool(value) for value in context.values())
             and all(HASH.fullmatch(context[key]) for key in CONTEXT if key not in ('bundle', 'device'))
             and all(data.get('context', {}).get(key) == legacy.get(key) == value for key, value in context.items()),
             'file observation UI context differs')
    _require(isinstance(data.get('run_id'), str) and data['run_id'] == transcript.get('run_id'),
             'file observation protection run differs')
    # SHA identifies the original UI bytes, including when replaying an exact archive copy.
    ui_ref = transcript.get('behavior_manifest', {})
    _require(ui_ref.get('sha256') == run.digest and isinstance(ui_ref.get('path'), str) and Path(ui_ref['path']).is_absolute()
             and transcript.get('device') == context['device'] and transcript.get('bundle') == context['bundle']
             and transcript.get('candidate_installation', {}).get('hap_sha256') == context['hap_sha256']
             and transcript.get('candidate_installation', {}).get('host_handoff_sha256') == context['host_handoff_sha256'],
             'file transcript belongs to another device, package or UI installation')
    _require(transcript.get('may_have_protected_data') is False and transcript.get('formal_main_restored') is True
             and transcript.get('final_stop_confirmed') is True
             and transcript['preflight']['before'] == transcript['preserved_originals'] == transcript['after'],
             'protected file session has not established original restoration')
    root, path, prefix, suffix = (envelope.get(key) for key in ('protected_root', 'path', 'marker_prefix', 'after_read_suffix'))
    _require(_relative(root) and _relative(path) and path.startswith(root + '/')
             and path == predicate['path'] == data.get('source_path')
             and isinstance(prefix, str) and re.fullmatch('[A-Z][A-Z0-9_]{0,63}', prefix)
             and isinstance(suffix, str) and re.fullmatch('_[A-Za-z0-9_]{1,63}', suffix), 'invalid file path or capture markers')
    original = transcript['preserved_originals'][root]['directory_metadata']['.']['stat']
    order, rows = data.get('observation_order'), data.get('observations')
    _require(isinstance(order, list) and order and len(set(order)) == len(order)
             and isinstance(rows, dict) and set(rows) == set(order), 'file observation order is incomplete')
    observed = {}; previous_last = -1
    for name in order:
        row = rows[name]; case_name = row['scenario']; point = row['step']
        case = run.data['cases'][case_name]; steps = case['passed_steps']; after_step = point + suffix
        _require(case['status'] == 'PASS' and point in steps and after_step in steps
                 and steps.index(after_step) == steps.index(point) + 1, 'file observation lacks its before/after native UI steps')
        layout = case['evidence'][point]
        _require(row['layout'] == {'path': layout['layout'], 'sha256': layout['layout_sha256']}, 'file observation layout differs')
        checked_layout(folder, layout, context['bundle']); checked_layout(folder, case['evidence'][after_step], context['bundle'])
        old_case = legacy['cases'][case_name]
        _require(old_case['status'] == 'PASS' and old_case['passed_steps'] == steps, 'file observation legacy/UI steps differ')
        start = _time(old_case['steps'][point]['ended_at']); end = _time(old_case['steps'][after_step]['started_at'])
        attempts = row.get('attempts'); _require(isinstance(attempts, list) and attempts, 'file observation has no raw reads')
        actual = None
        for attempt in attempts:
            _require(type(attempt.get('command_first')) is int and attempt['command_first'] >= previous_last
                     and start <= _time(attempt.get('observed_at')) <= end, 'file observation is out of UI/command order')
            actual = _attempt(attempt, transcript, context, root, path, prefix, original)
            previous_last = attempt['command_last_exclusive']
        observed[name] = {'scenario': case_name, 'step': point, 'actual': actual,
                          'last_attempt': len(attempts) - 1, 'command_end': previous_last}
    current = observed.get(predicate['observation'])
    _require(current is not None and current['scenario'] == scenario and current['step'] == step,
             'approved file observation belongs to another scenario or step')
    actual = current['actual']
    matches = actual['stable'] and actual['exists'] == predicate['exists']
    if predicate['exists']:
        body = actual['json']; fields = predicate['json_equal']
        matches = matches and isinstance(body, dict) and all(k in body and _json_equal(body[k], v) for k, v in fields.items())
        def formatted(value, kind):
            if kind == 'uuid':
                return isinstance(value, str) and re.fullmatch('[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', value) is not None
            if kind == 'finite_number':
                if type(value) not in (int, float):
                    return False
                try:
                    return math.isfinite(value)
                except OverflowError:
                    return False
            return isinstance(value, str) and bool(value)
        matches = matches and all(isinstance(body, dict) and k in body and formatted(body[k], kind)
                                  for k, kind in predicate.get('json_formats', {}).items())
        for key in ('same_fields_as', 'greater_fields_than'):
            relation = predicate.get(key)
            if relation is None:
                continue
            prior = observed.get(relation['observation'])
            _require(prior is not None and order.index(relation['observation']) < order.index(predicate['observation']),
                     'related file observation must precede the current one')
            other = prior['actual']['json']
            def compare(field):
                if not isinstance(body, dict) or not isinstance(other, dict) or field not in body or field not in other:
                    return False
                if key == 'same_fields_as':
                    return _json_equal(body[field], other[field])
                return formatted(body[field], 'finite_number') and formatted(other[field], 'finite_number') and body[field] > other[field]
            matches = matches and prior['actual']['stable'] and prior['actual']['exists'] and all(map(compare, relation['fields']))
    proof = {'receipt': envelope_ref, 'observations': data_ref, 'transcript': transcript_ref,
             'legacy_ui': legacy_ref, 'ui_run_sha256': run.digest, 'observation': predicate['observation'],
             'scenario': scenario, 'step': step, 'path': path, 'last_attempt': current['last_attempt'],
             'command_end': current['command_end']}
    return proof, None if matches else 'NATIVE_FILE_PREDICATE_NOT_OBSERVED'
