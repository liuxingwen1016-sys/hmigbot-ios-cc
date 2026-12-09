"""Replay an embedded HarmonyOS photo picker and the resulting app state."""
from hashlib import sha256
from pathlib import Path
import re
import shlex

from native_app_transition import (_capture_or_log, _captured_layout, _installation,
                                  _protected_session, _tap_control)
from native_file_evidence import NAME, _ref, _relative, _require
from native_form_refresh import _bounds, _within
from native_scenario_evidence import _attribute_bool, focused_window, observe_state
from native_visual_evidence import _command


CONTRACT = 'protected-native-photo-picker-v1'
GRID = 'photo_grid_base'
TILE_PREFIX = 'ThirdSelectAlbumGridBase_GridItem'
PREVIEW_PREFIX = 'browserFocusColumn'


def _fixture(directory, ref, suffix):
    _require(ref.keys() == {'path', 'sha256'} and _relative(ref['path']), 'invalid media fixture reference')
    lexical = directory / ref['path']
    path = lexical.resolve(strict=True)
    _require(path == lexical and path.is_file() and path.suffix == suffix
             and 0 < path.stat().st_size <= 16 * 1024 * 1024, 'invalid protected media fixture file')
    data = path.read_bytes()
    _require(sha256(data).hexdigest() == ref['sha256'], 'media fixture digest changed')
    _require(data.startswith(b'\xff\xd8') if suffix == '.jpg' else data[4:8] == b'ftyp',
             'fixture does not match its media type')
    return len(data)


def _media(directory, origin, run, device, item):
    _require(item.keys() == {'source', 'received', 'upload', 'delete', 'uri'}, 'unexpected media fixture fields')
    upload, delete, uri = (item[key] for key in ('upload', 'delete', 'uri'))
    filename = uri.rsplit('/', 1)[-1]
    stem = 'i2h_ocr_' + run['run_id'][:8] + '_'
    _require(re.fullmatch(r'file://media/Photo/[1-9]\d*/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', uri)
             and filename.startswith(stem) and Path(filename).suffix in ('.jpg', '.mp4'),
             'media URI does not identify a session-owned fixture')
    commands = run['commands']
    _require(type(upload) is int and type(delete) is int and 1 <= upload < upload+2 < delete-1 < len(commands)-2,
             'invalid media fixture transfer interval')
    source, received = (item[key] for key in ('source', 'received'))
    suffix = Path(filename).suffix
    size = _fixture(directory, source, suffix)
    _require(_fixture(directory, received, suffix) == size and source['sha256'] == received['sha256'],
             'native media roundtrip differs from the uploaded fixture')
    args, sent = _command(commands[upload], device)
    _require(len(args) == 4 and args[:2] == ['file', 'send'], 'expected a native media upload')
    original, remote = args[2:]
    _require(Path(original).is_absolute() and Path(original).name == Path(source['path']).name
             and run['inputs_sha256'].get(original) == source['sha256']
             and re.fullmatch(r'/mnt/data/[0-9]+/media_fuse/Photo/(?:[^/\s]+/)*' + re.escape(filename), remote)
             and '..' not in Path(remote).parts, 'upload does not use this session fixture')
    args, output = _command(commands[upload+2], device)
    _require(len(args) == 4 and args[:3] == ['file', 'recv', remote], 'expected the native media roundtrip')
    target = Path(args[3])
    _require(target.is_relative_to(origin) and target.name == Path(received['path']).name,
             'media roundtrip path belongs to another session')
    transfer = re.compile(fr'^FileTransfer finish, Size:{size}, File count = 1(?:,|$)', re.M)
    _require(transfer.search(sent) and transfer.search(output), 'native fixture transfer size differs')
    query = ['shell', f'mediatool query -u {filename}']
    for index in (upload-1, delete+1):
        _require(_command(commands[index], device) == (query, 'find 0 result\n'),
                 'fixture absence was not observed before upload and after cleanup')
    for index in (upload+1, delete-1):
        _require(_command(commands[index], device) == (query, f'find 1 result\nuri\n"{uri}"\n'),
                 'media index lacks one exact fixture URI')
    _require(_command(commands[delete], device) ==
             (['shell', shlex.join(['mediatool', 'delete', uri])], '[SUCCESS] delete success.\n'),
             'cleanup did not remove the session-owned media URI')
    return set(range(upload-1, upload+3)) | set(range(delete-1, delete+2))


def _visible(node, host, bundle, ancestors=()):
    attrs = node['attributes']
    visible = _attribute_bool(attrs, 'visible')
    if (visible is False or attrs.get('hostWindowId', host) != host
            or attrs.get('bundleName', bundle) != bundle):
        return
    if visible is True:
        yield attrs, ancestors
    for child in node.get('children', []):
        yield from _visible(child, host, bundle, (*ancestors, attrs))


def _one(items, detail):
    matches = list(items)
    _require(len(matches) == 1, detail)
    return matches[0]


def _extensions(window):
    attrs = window['attributes']
    host, bundle = attrs['hostWindowId'], attrs['bundleName']
    rows = list(_visible(window, host, bundle))
    return [(node, parents) for node, parents in rows if node.get('type') == 'UIExtensionComponent'], rows


def _picker(window, spec, media, index):
    extensions, rows = _extensions(window)
    extension, ancestors = _one(extensions, 'expected one visible picker extension in the focused app window')
    _require(ancestors and ancestors[-1].get('type') == 'ModalPage'
             and _within(extension, ancestors[-1]) and _within(extension, window['attributes']),
             'picker extension is outside the foreground modal')
    subtree = [(node, parents) for node, parents in rows if any(parent is extension for parent in parents)]
    grids = [(node, parents) for node, parents in subtree if node.get('id') == GRID and node.get('type') == 'Stack']
    item = media[spec['media']]
    uri = item['uri']
    _require(uri.endswith('.jpg') and item['upload']+2 < index < item['delete']-1,
             'selected image is outside its indexed fixture interval')
    if spec['kind'] == 'grid':
        _require(spec.keys() == {'kind', 'media', 'filter_label', 'excluded_media'},
                 'unexpected picker grid observation fields')
        grid, _ = _one(grids, 'expected one system photo grid in the picker extension')
        _require(isinstance(spec['filter_label'], str) and bool(spec['filter_label'].strip()), 'missing image filter label')
        _one((attrs for attrs, _ in subtree
              if attrs.get('type') == 'Text' and attrs.get('text') == spec['filter_label']),
             'picker does not show the approved filter')
        asset, parents = _one(((attrs, parents) for attrs, parents in subtree
                               if attrs.get('type') == 'CachedImage' and
                               attrs.get('id', '').split('?', 1)[0] == TILE_PREFIX + uri and
                               any(parent is grid for parent in parents)), 'picker grid does not identify the selected fixture')
        control = _one((p for p in parents if re.fullmatch(r'ImageGridItem_Column_[0-9]+', p.get('id', ''))),
                       'selected media tile has no unique grid control')
        _require(control['bounds'] == asset['bounds'], 'grid tile does not cover the selected fixture')
        excluded = spec['excluded_media']
        _require(isinstance(excluded, list) and len(set(excluded)) == len(excluded), 'invalid picker exclusions')
        for key in excluded:
            other = media[key]
            _require(other['uri'].endswith('.mp4') and other['upload']+2 < index < other['delete']-1
                     and not any(attr.get('id', '').split('?', 1)[0] == TILE_PREFIX + other['uri'] for attr, _ in subtree),
                     'indexed video is present in the photo grid or was unavailable to the picker')
    else:
        _require(spec.keys() == {'kind', 'media'} and spec['kind'] == 'preview' and not grids,
                 'expected an embedded photo preview')
        _one((attrs for attrs, parents in subtree if attrs.get('type') == 'Column'
              and attrs.get('id') == PREVIEW_PREFIX + uri
              and any(parent.get('id') == 'PhotoDisplayArea' for parent in parents)),
             'preview is not displaying the chosen fixture URI')
        control = _one((attrs for attrs, _ in subtree if attrs.get('type') == 'Button' and attrs.get('id') == 'Complete'),
                       'missing unique system picker confirmation control')
    _require(_attribute_bool(control, 'enabled') is True and _attribute_bool(control, 'clickable') is True
             and control.get('origBounds') == control['bounds'] and _within(control, extension),
             'picker control is disabled, clipped or outside the extension')
    left, top, right, bottom = _bounds(control)
    return ['shell', f'uitest uiInput click {(left+right)//2} {(top+bottom)//2}']


def _frame(directory, origin, commands, device, bundle, row, media):
    index = row['index']
    tree, ref = _captured_layout(directory, origin, commands, device, index, row['layout'], {'observations': []})
    window = focused_window(tree, bundle)
    if 'state' in row:
        _require(row.keys() == {'index', 'layout', 'state'} and row['state']['bundle'] == bundle,
                 'application result names another bundle or unexpected fields')
        _require(not _extensions(window)[0], 'application observation is behind a visible extension')
        observe_state(tree, row['state'])
        return index, tree, ref, 'app', None
    _require(row.keys() == {'index', 'layout', 'picker'}, 'unexpected picker observation fields')
    spec = row['picker']
    return index, tree, ref, spec['kind'], _picker(window, spec, media, index)


def evaluate(root, hap_hash, device, entry, envelope, binding):
    _require(envelope.keys() == {'contract', 'criterion_sha256', 'flow', 'events'}
             and envelope['criterion_sha256'] == entry['criterion_sha256'], 'photo flow belongs to another criterion')
    prefix = Path(binding['path']).parent
    directory = root / prefix
    flow, flow_ref = _ref(directory, envelope['flow'])
    _require(flow.keys() == {'transcript', 'host_handoff', 'ability', 'install_index', 'media', 'frames', 'events'},
             'unexpected protected photo flow fields')
    run, origin, run_ref, active_ref = _protected_session(directory, device, flow['transcript'])
    bundle, commands = run['bundle'], run['commands']
    handoff, handoff_ref = _ref(directory, flow['host_handoff'])
    install_index, ability = flow['install_index'], flow['ability']
    _require(type(install_index) is int and 0 <= install_index < len(commands)-1 and NAME.fullmatch(ability),
             'invalid protected photo flow install or launch')
    install = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff,
                            handoff_ref, commands, install_index)
    media, specs, events = (flow[key] for key in ('media', 'frames', 'events'))
    _require(1 <= len(media) <= 8 and 4 <= len(specs) <= 32 and 4 <= len(events) <= 24
             and len({item['uri'] for item in media.values()}) == len(media), 'invalid protected photo flow size')
    allowed = set()
    for item in media.values():
        activity = _media(directory, origin, run, device, item)
        _require(not (allowed & activity) and min(activity) > install_index+1, 'overlapping media fixture operations')
        allowed.update(activity)
    frames = {name: _frame(directory, origin, commands, device, bundle, spec, media) for name, spec in specs.items()}
    indices = [frame[0] for frame in frames.values()]
    _require(len(set(indices)) == len(indices)
             and all(not ({index-1, index, index+1} & allowed) for index in indices),
             'duplicate photo flow captures or media operation overlaps')

    actions, previous_index, previous_end = {}, install_index+1, None
    transitions = {'tap': ('app', 'app'), 'open': ('app', 'grid'), 'choose': ('grid', 'preview'), 'confirm': ('preview', 'app')}
    for position, event in enumerate(events):
        name, kind, index = (event[key] for key in ('name', 'kind', 'index'))
        end = event['after']
        after = frames[end]
        fields = {'name', 'kind', 'index', 'after'}
        if position:
            fields.add('before')
        if kind in ('tap', 'open'):
            fields.add('control')
        _require(event.keys() == fields and NAME.fullmatch(name) and name not in actions
                 and type(index) is int and previous_index < index < after[0]
                 and index not in allowed, 'photo flow operations are not in observed order')
        argv, output = _command(commands[index], device)
        if position == 0:
            _require(kind == 'launch' and after[3] == 'app' and argv == ['shell', f'aa start -a {ability} -b {bundle}']
                     and output.strip() == 'start ability successfully.', 'photo flow did not launch the signed app')
        else:
            before_name = event['before']
            before = frames[before_name]
            _require(previous_index <= before[0] < index and (before[3], after[3]) == transitions.get(kind)
                     and (frames[previous_end][3] == 'app' if kind in ('tap', 'open') else before_name == previous_end),
                     'photo flow transition does not match its observed window states')
            if kind in ('tap', 'open'):
                _require({'selector'} <= event['control'].keys() <= {'selector', 'descendant'},
                         'invalid native application picker action')
                _tap_control(commands, device, bundle, before, {**event['control'], 'command_index': index})
            else:
                _require(argv == before[4] and output.strip() == 'No Error' and index == before[0]+2,
                         'native input did not tap the observed picker control')
                if kind == 'choose':
                    _require(specs[before_name]['picker']['media'] == specs[event['after']]['picker']['media'],
                             'preview changed the selected photo')
        actions[name], previous_index, previous_end = index, after[0], end
        allowed.add(index)
    _require(frames[previous_end][3] == 'app', 'photo flow did not return to the application')
    for index in range(events[0]['index'], previous_index+2):
        _require(index in allowed or _capture_or_log(_command(commands[index], device)[0], None),
                 'unrecorded operation interrupted the photo flow')
    selected = envelope['events']
    _require(isinstance(selected, list) and len(set(selected)) == len(selected) and selected
             and set(selected) <= actions.keys() and [actions[key] for key in selected] == sorted(actions[key] for key in selected),
             'criterion has missing or out-of-order photo observations')
    selected_frames = {event[field] for event in events if event['name'] in selected
                       for field in ('before', 'after') if field in event}
    required_media = {key for name in selected_frames if (picker := specs[name].get('picker'))
                      for key in (picker['media'], *picker.get('excluded_media', []))}
    _require(required_media, 'photo criterion must reference an observed media selection or filter')
    refs = [run_ref, active_ref, handoff_ref, flow_ref, *(row[2] for row in frames.values())]
    refs.extend(item[key] for item in media.values() for key in ('source', 'received'))
    artifacts = [{**ref, 'path': (prefix / ref['path']).as_posix()} for ref in refs]
    return {'contract': CONTRACT, 'run_id': run['run_id'], 'device': device, 'hap_sha256': hap_hash,
            'binding': binding, 'transcript': artifacts[0], 'install': install[2], 'artifacts': artifacts + install,
            'actions': {name: actions[name] for name in selected}, 'fixtures': sorted(required_media)}
