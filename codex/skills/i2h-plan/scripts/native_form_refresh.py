"""Verify an existing protected device run of a desktop form refresh."""
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import shlex
from string import Formatter
from uuid import UUID
from zipfile import ZipFile

from native_file_evidence import HASH, NAME, _file, _ref, _relative, _require, _time
from native_scenario_evidence import focused_window, focused_window_records
from native_visual_evidence import TEMP, _command, _image


CONTRACT = 'protected-desktop-form-refresh-v1'
SNAPSHOT_ONLY = 'protected-desktop-form-snapshot-only-v1'
HOST_BUNDLE = 'com.ohos.sceneboard'
TERMINAL = 'PROTECTED_WIDGET_LIFECYCLE_HOST_TERMINAL_AND_RESTORED'
PHASES = ('pinned_A', 'refreshed_B')


def valid_binding(value):
    return (isinstance(value, dict) and value.keys() == {'path', 'sha256'}
            and _relative(value['path']) and value['path'].startswith('spec/execution/')
            and value['path'].endswith('.json') and isinstance(value['sha256'], str)
            and HASH.fullmatch(value['sha256']) is not None)


def _package_json(package, name):
    members = [entry for entry in package.infolist() if entry.filename == name]
    _require(len(members) == 1 and 0 < members[0].file_size <= 1024 * 1024, 'missing or ambiguous form declaration in HAP')
    return json.loads(package.read(members[0]))


def _declared_form(hap, provider, bundle, version):
    _require(isinstance(provider, dict) and provider.keys() == {'module', 'ability', 'name'}
             and all(isinstance(value, str) and NAME.fullmatch(value) for value in provider.values()),
             'invalid declared form provider')
    with ZipFile(hap) as package:
        manifest = _package_json(package, 'module.json')
        app, module = manifest['app'], manifest['module']
        _require(app['bundleName'] == bundle and app['versionCode'] == version and module['name'] == provider['module'],
                 'form transcript differs from signed HAP identity')
        abilities = [row for row in module['extensionAbilities']
                     if row.get('name') == provider['ability'] and row.get('type') == 'form']
        _require(len(abilities) == 1, 'HAP does not declare the recorded form provider')
        resources = [row['resource'] for row in abilities[0]['metadata'] if row['name'] == 'ohos.extension.form']
        _require(len(resources) == 1 and re.fullmatch(r'\$profile:[A-Za-z0-9_]+', resources[0]),
                 'invalid HAP form profile')
        profile = resources[0].split(':')[1]
        forms = _package_json(package, f'resources/base/profile/{profile}.json')['forms']
    _require(sum(row['name'] == provider['name'] for row in forms) == 1, 'HAP does not declare the recorded form')


def _same_origin(directory, origin, ref):
    path = Path(ref['path'])
    _require(path.parent == origin and NAME.fullmatch(path.name), 'native host reference names another run')
    return _ref(directory, {'path': path.name, 'sha256': ref['sha256']})


def _install_ref(root, ref):
    _require(isinstance(ref['sha256'], str) and ref['sha256'].startswith('sha256:'), 'invalid install reference')
    return _ref(root, {'path': ref['path'], 'sha256': ref['sha256'].removeprefix('sha256:')})


def _host_query(query, expected_ids, provider, bundle, device):
    _require(query.get('status') == 'COMPLETE_OWN_FORM_LISTS_ONLY' and query.get('other_app_values_not_retained') is True
             and query.get('temporary_forms_enumerated') is False and len(query['commands']) == 2,
             'form query lacks completed filtered running and storage lists')
    stamps = []
    for group, option, cmd in zip(('running', 'storage'), ('-r', '-s'), query['commands']):
        _require(len(cmd['argv']) == 5 and Path(cmd['argv'][0]).is_absolute() and Path(cmd['argv'][0]).name == 'hdc'
                 and cmd['argv'][1:] == ['-t', device, 'shell', f'hidumper -s FormMgr -a {option}']
                 and type(cmd['exit_code']) is int and cmd['exit_code'] == 0 and cmd['stderr_empty'] is True
                 and HASH.fullmatch(cmd['stdout_sha256']) and type(cmd['stdout_bytes']) is int and cmd['stdout_bytes'] > 0,
                 'form query command belongs to another device or did not complete')
        parsed = query[group]
        own = parsed['own_records']
        _require(cmd['parsed'] == parsed and parsed['own_count'] == len(own) == len(expected_ids)
                 and {row['formId'] for row in own} == expected_ids, 'form identities changed')
        for row in own:
            _require((row['bundleName'], row['moduleName'], row['abilityName'], row['formName']) ==
                     (bundle, provider['module'], provider['ability'], provider['name'])
                     and (group != 'running' or row['formLocation'] == 'DESKTOP'),
                     'observed form is not a pinned form of the signed provider')
        stamps.append(_time(cmd['started_at']))
    _require(stamps[0] <= stamps[1], 'form query command order changed')
    return stamps


def _snapshot_commands(commands, device, bundle, path):
    _require(_relative(path) and path.startswith('data/storage/el2/base/') and path.endswith('.json'),
             'expected an app-scoped production snapshot path')
    found = []
    for index, row in enumerate(commands):
        argv = row['argv']
        if argv[3:6] == ['shell', '-b', bundle] and shlex.split(argv[6]) == ['cat', path]:
            tail, stdout = _command(row, device)
            _require(tail[:3] == ['shell', '-b', bundle] and 0 < len(stdout) <= 65536,
                     'snapshot read did not use the app-scoped command')
            value = json.loads(stdout)
            _require(isinstance(value, dict), 'snapshot must be an object')
            found.append((index, value, row['stdout_sha256']))
    _require(len(found) == 2, 'need two original HDC snapshot reads')
    return found


def _display(templates, snapshot):
    _require(isinstance(templates, list) and 0 < len(templates) <= 8, 'expected display templates')
    texts = []
    for template in templates:
        _require(isinstance(template, str) and 0 < len(template) <= 256, 'invalid display template')
        fields = [(field, spec, conversion) for _, field, spec, conversion in Formatter().parse(template)
                  if field is not None]
        _require(fields, 'a displayed claim must reference the snapshot')
        for field, spec, conversion in fields:
            _require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', field) and not spec and conversion is None,
                     'invalid snapshot field in display template')
            value = snapshot[field]
            _require((isinstance(value, str) and 0 < len(value) <= 256) or type(value) is int
                     or (type(value) is float and math.isfinite(value)), 'invalid snapshot display value')
        texts.append(template.format_map(snapshot))
    return texts


def _check_database_absence(commands, device, bundle, database, observations, before, frame, after):
    from native_rdb_flow import _exists_query

    _require(_relative(database) and re.fullmatch(
        r'data/storage/el2/database/(?:[\w.-]+/)+[\w.-]+\.db', database),
        'expected an app-scoped private database')
    _require(isinstance(observations, list) and len(observations) == 2 and all(
        isinstance(indices, list) and len(indices) == 3 and all(type(index) is int for index in indices)
        for indices in observations), 'expected ordered database and sidecar absence observations')
    early, late = observations
    _require(early == list(range(early[0], early[0]+3)) and late == list(range(late[0], late[0]+3))
             and 0 <= early[0] <= early[-1] < before < frame < after < late[0] and late[-1] < len(commands),
             'database absence must bracket the shared snapshot and desktop capture')
    for indices in observations:
        for index, suffix in zip(indices, ('', '-wal', '-shm')):
            _require(_command(commands[index], device) == (
                ['shell', '-b', bundle, _exists_query(database + suffix)], 'CUIKE_NODE_EXISTS=0\n'),
                'private database or sidecar absence was not observed')


def evaluate_snapshot_only(root, hap, hap_hash, device, entry, envelope, binding):
    from native_app_transition import _capture_or_log, _installation, _protected_session

    fields = {'contract', 'criterion_sha256', 'transcript', 'host_handoff', 'install_index',
              'provider', 'form_id', 'form_queries', 'layout', 'screenshot', 'display_templates',
              'snapshot_path', 'fixture', 'upload_index', 'database', 'absence'}
    _require(envelope.keys() == fields and envelope['criterion_sha256'] == entry['criterion_sha256'],
             'snapshot-only observation belongs to another criterion or has unexpected fields')
    prefix = Path(binding['path']).parent
    directory = root / prefix
    run, origin, transcript, active = _protected_session(directory, device, envelope['transcript'])
    _require(run.get('widget_cleanup_verified') is True and run.get('production_ability_started') is False
             and not run.get('production_start_command_sent'), 'snapshot-only card session started the app or lacks cleanup')
    bundle, commands = run['bundle'], run['commands']
    handoff, reference = _ref(directory, envelope['host_handoff'])
    install_index = envelope['install_index']
    _require(type(install_index) is int and 0 <= install_index < len(commands)-1, 'missing signed form installation')
    install = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff,
                            reference, commands, install_index)
    provider, fid = envelope['provider'], envelope['form_id']
    _declared_form(hap, provider, bundle, run['candidate_installation']['version_code'])
    _require(isinstance(fid, str) and re.fullmatch(r'[1-9][0-9]{0,19}', fid)
             and fid in run['widget_created_ids'], 'snapshot-only form identity differs from the device session')

    query_refs = envelope['form_queries']
    _require(isinstance(query_refs, list) and len(query_refs) == 3
             and all(row in run['widget_form_queries'] for row in query_refs), 'missing original form query references')
    query_records = [_same_origin(directory, origin, row) for row in query_refs]
    timestamps = [stamp for (query, _), ids in zip(query_records, (set(), {fid}, set()))
                  for stamp in _host_query(query, ids, provider, bundle, device)]
    _require(timestamps == sorted(timestamps) and timestamps[-1] <= _time(run['ended_at']),
             'snapshot-only form lifecycle is out of order')

    path, upload = envelope['snapshot_path'], envelope['upload_index']
    (before, first, sha_before), (after, second, sha_after) = _snapshot_commands(commands, device, bundle, path)
    fixture, fixture_ref = _ref(directory, envelope['fixture'])
    _require(type(upload) is int and install_index+1 < upload < before and first == second == fixture
             and sha_before == sha_after == fixture_ref['sha256'], 'shared snapshot did not match the uploaded bytes')
    args, output = _command(commands[upload], device)
    _require(args == ['file', 'send', '-b', bundle, str(origin / fixture_ref['path']), path]
             and re.search(fr"^FileTransfer finish, Size:{(directory / fixture_ref['path']).stat().st_size}, File count = 1(?:,|$)",
                           output, re.M), 'snapshot was not loaded into the protected app working path')

    tree, layout = _ref(directory, envelope['layout'])
    window, = focused_window_records(tree)
    _require(window['bundle'] == HOST_BUNDLE, 'desktop is not uniquely focused')
    cards = [node for node in _visible_nodes(window['node'])
             if node['attributes'].get('id') == f'FormItem_{bundle}_{fid}column']
    _require(len(cards) == 1, 'snapshot-only form is missing or ambiguous')
    forms = [node for node in _visible_nodes(cards[0]) if node['attributes'].get('type') == 'FormComponent']
    _require(len(forms) == 1, 'missing observed desktop form body')
    form = forms[0]['attributes']
    texts = {attrs['text'] for node in _visible_nodes(forms[0]) if (attrs := node['attributes']).get('text')
             and attrs.get('visible') in ('true', True) and _within(attrs, form)}
    _require(_within(form, window['attributes']) and set(_display(envelope['display_templates'], fixture)) <= texts,
             'pinned form did not display the snapshot values')
    frame = _transfer(directory, origin, commands, device, layout)
    screenshot = envelope['screenshot']
    dimensions, _ = _image(directory, screenshot)
    photo = _transfer(directory, origin, commands, device, screenshot, dimensions=dimensions)
    _require(tree['attributes']['bounds'] == f'[0,0][{dimensions[0]},{dimensions[1]}]'
             and frame + 3 == photo < after, 'snapshot-only screenshot is detached from the desktop capture')
    database, absence = envelope['database'], envelope['absence']
    _check_database_absence(commands, device, bundle, database, absence, before, frame, after)
    _require(install_index+1 < absence[0][0] and absence[0][-1] < upload, 'absence did not precede snapshot loading')
    snapshot_stat = ['shell', '-b', bundle, shlex.join(['stat', '-c', '%i|%a|%u|%g|%s|%Y|%f', path])]
    for row in commands[before+1:after]:
        args, _ = _command(row, device)
        _require(args == snapshot_stat or _capture_or_log(args, None) or len(args) == 2 and args[0] == 'shell'
                 and re.fullmatch(r'uitest uiInput (?:click|longClick|swipe) (?:\d+ )*\d+', args[1]),
                 'another command intervened before the native form observation')
    _require(not any(row['argv'][3] == 'shell' and shlex.split(row['argv'][-1])[:2] == ['aa', 'start']
                     for row in commands[install_index+2:absence[1][-1]+1]),
             'application was launched before the snapshot-only observation')

    artifacts = [transcript, active, reference, fixture_ref, layout, screenshot, *(ref for _, ref in query_records)]
    archived = [{**ref, 'path': (prefix / ref['path']).as_posix()} for ref in artifacts]
    return {'contract': SNAPSHOT_ONLY, 'run_id': run['run_id'], 'device': device, 'hap_sha256': hap_hash,
            'binding': binding, 'install': install[2], 'transcript': archived[0], 'artifacts': archived + install,
            'form_id': fid, 'provider': provider, 'snapshot_sha256': sha_before, 'absent_database': database}


def _bounds(attributes):
    values = re.fullmatch(r'\[(-?[0-9]+),(-?[0-9]+)\]\[(-?[0-9]+),(-?[0-9]+)\]', attributes['bounds'])
    _require(values is not None, 'unreadable device bounds')
    left, top, right, bottom = map(int, values.groups())
    _require(left < right and top < bottom, 'empty device bounds')
    return left, top, right, bottom


def _within(node, container):
    left, top, right, bottom = _bounds(node)
    x1, y1, x2, y2 = _bounds(container)
    return x1 <= left < right <= x2 and y1 <= top < bottom <= y2


def _visible_nodes(tree):
    stack = [tree]
    while stack:
        node = stack.pop()
        attrs = node['attributes']
        if attrs.get('visible') in ('false', False):
            continue
        yield node
        stack.extend(node['children'])


def _transfer(directory, origin, commands, device, ref, *, dimensions=None):
    name = ref['path']
    _require(NAME.fullmatch(name), 'invalid native capture name')
    matches = [(index, row) for index, row in enumerate(commands) if row['argv'][3:5] == ['file', 'recv']
               and Path(row['argv'][-1]).name == name]
    _require(len(matches) == 1 and 0 < matches[0][0] < len(commands) - 1, 'native capture transfer is missing or ambiguous')
    index, row = matches[0]
    argv, output = _command(row, device)
    target, capture, cleanup = Path(argv[3]), _command(commands[index-1], device), _command(commands[index+1], device)
    remote = argv[2]
    _require(len(argv) == 4 and target.parent.parent == origin and re.fullmatch(r'\.i2h-uitest-[a-z0-9_]{8}', target.parent.name)
             and cleanup[0] == ['shell', f'rm -f {remote}'], 'native capture was transferred from another run')
    size = (directory / name).stat().st_size
    _require(re.search(fr'^FileTransfer finish, Size:{size}, File count = 1(?:,|$)', output, re.M),
             'native capture transfer size changed')
    if dimensions is None:
        _require(re.fullmatch(TEMP + r'\.json', remote) and capture[0] == ['shell', f'uitest dumpLayout -p {remote}']
                 and capture[1].strip() == f'DumpLayout saved to:{remote}', 'layout capture command differs')
    else:
        ext = Path(remote).suffix.removeprefix('.')
        width, height = dimensions
        message = f'success: snapshot display 0 , write to {remote} as {ext}, width: {width}, height: {height}'
        _require(re.fullmatch(TEMP + r'\.(jpeg|png)', remote) and capture[0] == ['shell', f'snapshot_display -f {remote}']
                 and message in capture[1].splitlines(), 'screenshot capture command differs')
    return index


def _observe_operations(commands, device, bundle, snapshot_path, origin):
    temporary = TEMP + r'\.(json|jpeg|png)'
    for row in commands:
        argv, _ = _command(row, device)
        if len(argv) == 4 and argv[:2] == ['file', 'recv'] and re.fullmatch(temporary, argv[2]):
            target = Path(argv[3])
            _require(target.parent.parent == origin, 'captured refresh output belongs to another session')
            continue
        if len(argv) == 4 and argv[:3] == ['shell', '-b', bundle]:
            _require(shlex.split(argv[3]) == ['cat', snapshot_path], 'direct snapshot manipulation in refresh run')
            continue
        _require(len(argv) == 2 and argv[0] == 'shell', 'unexpected host operation in refresh run')
        command = shlex.split(argv[1])
        prefix = command[:-1]
        if prefix in (['rm', '-f'], ['uitest', 'dumpLayout', '-p'], ['snapshot_display', '-f']):
            _require(re.fullmatch(temporary, command[-1]), 'capture accessed a non-temporary path')
            continue
        if command[:2] == ['uitest', 'uiInput'] and len(command) > 3:
            _require(command[2] in ('click', 'swipe', 'longClick', 'keyEvent')
                     and all(re.fullmatch(r'[A-Za-z0-9_-]+', value) for value in command[3:]),
                     'unexpected UITest action in refresh run')
            continue
        _require(command == ['aa', 'force-stop', bundle] or (len(command) == 6
                 and command[:5] == ['aa', 'start', '-b', bundle, '-a'] and NAME.fullmatch(command[5])),
                 'unexpected device operation in refresh run')


def evaluate(root, hap, hap_hash, device, entry):
    binding = entry['native_host']
    _require(valid_binding(binding), 'invalid desktop form evidence binding')
    envelope, envelope_ref = _ref(root, binding)
    _require(envelope.keys() == {'contract', 'criterion_sha256', 'transcript', 'provider', 'snapshot_path',
                                'identity_field', 'display_templates', 'publish'} and envelope['contract'] == CONTRACT
             and envelope['criterion_sha256'] == entry['criterion_sha256'], 'host evidence belongs to another criterion')
    directory = root / Path(binding['path']).parent
    host, host_ref = _ref(directory, envelope['transcript'])
    run_id, bundle, provider = host['run_id'], host['bundle'], envelope['provider']
    _require(str(UUID(run_id)) == run_id and host['status'] == TERMINAL and host['device'] == device
             and host.get('candidate_installed') is True and host.get('may_have_protected_data') is False
             and host.get('main_may_be_candidate') is False and host.get('formal_main_restored') is True
             and host.get('final_stop_confirmed') is True and host.get('widget_cleanup_verified') is True
             and host.get('widget_host_checks_completed') is True and not host.get('primary_error') and not host.get('recovery_errors')
             and bool(host['after']) and host['preflight']['before'] == host['after'] == host['preserved_originals'],
             'native host run did not finish with original data and package restored')
    candidate = host['candidate_installation']
    _require((candidate['hap_sha256'], candidate['device'], candidate['bundle']) == (hap_hash, device, bundle),
             'host run used another signed HAP or device')
    _declared_form(hap, provider, bundle, candidate['version_code'])
    install, install_ref = _install_ref(root, candidate['install_receipt'])
    _require(install['kind'] == 'install' and install['status'] == 'PASS'
             and (install['device_id'], install['bundle'], install['hap_sha256'], install['version_code']) ==
                 (device, bundle, 'sha256:' + hap_hash, candidate['version_code']), 'candidate installation differs')
    active, active_ref = _file(directory, 'closed-host-active.json', host['active_sha256'])
    origin = Path(active['folder'])
    _require(origin.is_absolute() and origin.name.endswith(run_id)
             and all(active[key] == host[key] for key in ('run_id', 'device', 'bundle', 'preflight_sha256', 'shared_lock_identity')),
             'closed protected run identity differs')
    result, result_ref = _same_origin(directory, origin, host['widget_host_result'])
    _require(result['run_id'] == run_id and result['hap_sha256'] == hap_hash and result['queries'] == host['widget_form_queries']
             and result.get('owned_forms_zero_after_cleanup') is True and result.get('cleanup_current_id') is None
             and result['baseline_form_ids'] == [], 'native host result does not bind the protected session')
    by_size = result['added_by_size']
    ids = set(by_size.values())
    _require(len(ids) == len(by_size) and 0 < len(ids) <= 8 and all(re.fullmatch(r'[1-9][0-9]{0,19}', fid) for fid in ids)
             and ids == set(result['removed_ids']) and len(result['removed_ids']) == len(ids)
             and ids <= set(result['created_ids']) == set(host['widget_created_ids']), 'owned form ID lifecycle differs')
    queries = [_same_origin(directory, origin, ref) for ref in result['queries']]
    selected = [(query, ref) for query, ref in queries
                if query['label'] == 'baseline-0' or query['label'] == 'cleanup-final-0'
                or any(query['label'].startswith(phase + '-identities-') for phase in PHASES)]
    labels = [query['label'] for query, _ in selected]
    _require(len(labels) == 4 and labels[0] == 'baseline-0' and labels[-1] == 'cleanup-final-0'
             and all(label.startswith(phase + '-identities-') for label, phase in zip(labels[1:3], PHASES)),
             'baseline, refresh or cleanup query is missing or repeated')
    times = [stamp for (query, _), expected in zip(selected, (set(), ids, ids, set()))
             for stamp in _host_query(query, expected, provider, bundle, device)]
    _require(times == sorted(times) and times[-1] <= _time(host['ended_at']), 'form query chronology differs')

    commands = host['commands']
    (index_a, snap_a, sha_a), (index_b, snap_b, sha_b) = _snapshot_commands(commands, device, bundle, envelope['snapshot_path'])
    identity = envelope['identity_field']
    _require(isinstance(snap_a[identity], str) and bool(snap_a[identity]) and snap_a[identity] == snap_b[identity]
             and {**snap_a, 'raw_sha256': sha_a} == result['snapshot_A'] and snap_b == result['snapshot_B'],
             'snapshot reads do not identify the same saved item')
    templates = envelope['display_templates']
    displayed = [_display(templates, snap) for snap in (snap_a, snap_b)]
    _require(displayed[0] != displayed[1], 'snapshot did not produce a distinguishable expected display change')
    checks = {row['step']: row for row in result['checks']}
    _require(len(checks) == len(result['checks']), 'ambiguous original UI steps')
    publish = envelope['publish']
    _require(publish.keys() == {'before_step', 'saved_step', 'button_text'} and isinstance(publish['button_text'], str)
             and bool(publish['button_text'].strip()), 'missing production save predicate')
    before, saved = [checks[publish[key]] for key in ('before_step', 'saved_step')]
    tree, before_ref = _ref(directory, before['layout'])
    before_save = _transfer(directory, origin, commands, device, before_ref)
    window = focused_window(tree, bundle)
    buttons = [node['attributes'] for node in _visible_nodes(window)
               if node['attributes'].get('type') == 'Button' and node['attributes'].get('text') == publish['button_text']
               and node['attributes'].get('enabled') in ('true', True) and node['attributes'].get('clickable') in ('true', True)]
    _require(len(buttons) == 1 and _within(buttons[0], window['attributes']), 'production save button is missing or ambiguous')
    left, top, right, bottom = _bounds(buttons[0])
    cmd, _ = _command(commands[before_save + 2], device)
    _require(cmd == ['shell', f'uitest uiInput click {(left + right) // 2} {(top + bottom) // 2}'],
             'production save button was not clicked')
    saved_tree, saved_ref = _ref(directory, saved['layout'])
    focused_window(saved_tree, bundle)
    saved_index = _transfer(directory, origin, commands, device, saved_ref)
    _require(before_save + 2 < saved_index < index_b, 'snapshot read did not follow the production save')
    end_refresh = result['cold_card_click_command_index']
    _require(type(end_refresh) is int and index_b < end_refresh < len(commands), 'invalid refresh command range')
    _observe_operations(commands[index_a:end_refresh], device, bundle, envelope['snapshot_path'], origin)

    artifacts = [host_ref, active_ref, result_ref, before_ref, saved_ref, *(ref for _, ref in selected)]
    for phase, display, start, end in zip(PHASES, displayed, (index_a, index_b), (before_save, end_refresh)):
        _require(set(result[phase]) == set(by_size), 'recorded sizes differ from the pinned forms')
        for size, fid in by_size.items():
            row = result[phase][size]
            capture = checks[f'{phase}-{size}-verified']
            layout, layout_ref = _ref(directory, capture['layout'])
            windows = focused_window_records(layout)
            _require(len(windows) == 1 and windows[0]['bundle'] == HOST_BUNDLE, 'desktop is not uniquely focused')
            nodes = [node for node in _visible_nodes(windows[0]['node'])
                     if node['attributes'].get('id') == f'FormItem_{bundle}_{fid}column']
            _require(len(nodes) == 1 and row['form_id'] == fid and row['host_action_node'] == nodes[0]['attributes'],
                     'focused desktop does not show exactly the observed form ID')
            forms = [node for node in _visible_nodes(nodes[0]) if node['attributes'].get('type') == 'FormComponent']
            _require(len(forms) == 1 and forms[0]['attributes'] == row['native_form'], 'native form view is missing or ambiguous')
            form = forms[0]['attributes']
            _require(_within(form, windows[0]['attributes']), 'native form is outside the desktop viewport')
            texts = {attrs.get('text') for node in _visible_nodes(forms[0]) if (attrs := node['attributes']).get('text')
                     and attrs.get('visible') in ('true', True) and _within(attrs, form)}
            _require(set(display) <= texts, 'desktop form does not display the saved snapshot')
            position = _transfer(directory, origin, commands, device, layout_ref)
            dimensions, _ = _image(directory, capture['screenshot'])
            width, height = dimensions
            _require(layout['attributes']['bounds'] == f'[0,0][{width},{height}]', 'form screenshot is not the full display')
            image_position = _transfer(directory, origin, commands, device, capture['screenshot'], dimensions=dimensions)
            _require(start < position and image_position == position + 3 and image_position < end,
                     'desktop capture does not belong to the bound snapshot phase')
            artifacts.extend((layout_ref, capture['screenshot']))
    source_folder = Path(binding['path']).parent
    return {'contract': CONTRACT, 'run_id': run_id, 'device': device, 'hap_sha256': hap_hash,
            'provider': provider, 'form_ids': by_size, 'snapshot_sha256': [sha_a, sha_b],
            'binding': envelope_ref, 'install': install_ref,
            'transcript': {**host_ref, 'path': (source_folder / host_ref['path']).as_posix()},
            'artifacts': [{**ref, 'path': (source_folder / ref['path']).as_posix()}
                          for ref in artifacts]}
