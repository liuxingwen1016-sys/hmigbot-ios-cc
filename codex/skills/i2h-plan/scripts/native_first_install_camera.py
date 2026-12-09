"""Replay a first camera request and its observed fallback on an isolated device."""
import json
import re

from native_app_transition import (
    _active_tree, _bounds, _captured_layout, _require_production_launch, _tap, _within,
)
from native_file_evidence import _require
from native_first_install_notification import _isolated_session, _require_stop, _session_origin, _silent_process_probe
from native_photo_picker import GRID, _extensions
from native_scenario_evidence import _selector_matches, _subtree, _validate_selector, focused_window
from native_visual_evidence import _command


CONTRACT = 'native-first-install-camera-permission-v1'
PRIVACY_CENTER = 'com.huawei.hmos.security.privacycenter'
PROMPT_PAGE = 'pages/permissionGrantDialog/PermissionGrantDialog'
CLAIMS = {'prompt-on-scan': 'FIRST_CAMERA_REQUEST_AFTER_EXPLICIT_SCAN',
          'denial-guidance': 'CAMERA_DENIED_WITH_WORKING_ALTERNATIVE_INPUTS',
          'granted-unavailable': 'CAMERA_GRANTED_WITH_UNAVAILABLE_GUIDANCE_AND_ALTERNATIVES',
          'no-rear-camera': 'NO_REAR_CAMERA_WITH_WORKING_ALTERNATIVE_INPUTS'}


def _active_nodes(tree, bundle, selector):
    _, records, active = _active_tree(tree, bundle)
    indexes = _subtree(records, active) if active is not None else range(len(records))
    return [records[i]['attributes'] for i in indexes if _selector_matches(records[i]['attributes'], selector)]


def _visible_once(tree, bundle, selector):
    _require(len(_active_nodes(tree, bundle, selector)) == 1, 'missing unique control in the active permission flow')


def _permission(commands, index, device, bundle, flag, *, status=-1):
    argv, output = _command(commands[index], device)
    _require(argv == ['shell', f'atm dump -t -b {bundle}'], 'permission state lacks its native package query')
    dump = json.loads(output)
    rows = [row for row in dump['permStateList'] if row.get('permissionName') == 'ohos.permission.CAMERA']
    _require(dump['bundleName'] == bundle and len(rows) == 1 and type(rows[0]['grantStatus']) is int
             and type(rows[0]['grantFlag']) is int and (rows[0]['grantStatus'], rows[0]['grantFlag']) == (status, flag),
             'native camera permission flags do not prove the requested state')


def _front_only_inventory(commands, index, device):
    argv, output = _command(commands[index], device)
    _require(argv == ['shell', 'hidumper -s CameraService'], 'camera inventory lacks its native service query')
    lines = [line.strip() for line in output.splitlines()]
    boundaries = (
        '----------------------------------CameraService----------------------------------',
        '--------Dump Summary Begin-------', '--------Dump CameraDevice Begin-------',
        '--------Dump PreconfigInfo Begin-------',
    )
    _require(all(lines.count(label) == 1 for label in boundaries), 'missing or ambiguous camera service sections')
    service, summary, devices, end = (lines.index(label) for label in boundaries)
    _require(service < summary < devices < end, 'camera service sections are out of order')

    def number(label, pattern):
        fields = [line[len(label):] for line in lines[summary + 1:devices] if line.startswith(label)]
        _require(len(fields) == 1 and re.fullmatch(pattern, fields[0]), f'invalid camera inventory field: {label}')
        return int(fields[0][1:-1])

    count = number('# Number of Cameras:', r'\[[1-9][0-9]{0,2}\]')
    number('# Number of Active Cameras:', r'\[0\]')
    number('Number of Camera sessions:', r'\[0\]')
    body = lines[devices + 1:end]
    records = [i for i, line in enumerate(body) if line.startswith('# Camera ID')]
    positions = [line for line in body if line.startswith('## Camera Position')]
    _require(len(records) == len(positions) == count, 'camera inventory counts differ from its device records')
    cameras = set()
    for first, last in zip(records, records[1:] + [len(body)], strict=True):
        record = re.fullmatch(r'# Camera ID:\[([^\[\]\s]+)\]:', body[first])
        _require(record is not None and record[1] not in cameras, 'missing or repeated camera ID')
        position = [line for line in body[first + 1:last] if line.startswith('## Camera Position')]
        _require(position == ['## Camera Position:[Front]'], 'camera inventory contains a rear or unrecognized position')
        cameras.add(record[1])
    return sorted(cameras)


def _scan_layer(tree, bundle):
    window, records, active = _active_tree(tree, bundle)
    _require(active is not None and window.get('hostWindowId') and window.get('pagePath'),
             'scan entry needs an active layer and a focused native window identity')
    modal = records[active]['attributes']
    return window['hostWindowId'], window['pagePath'], modal['type'], _bounds(modal)


def _picker(tree, bundle):
    window = focused_window(tree, bundle)
    extensions, rows = _extensions(window)
    _require(len(extensions) == 1, 'photo picker lacks a unique system extension')
    extension, parents = extensions[0]
    _require(parents and parents[-1].get('type') == 'ModalPage'
             and extension.get('focused') in ('true', True)
             and _within(extension, parents[-1]) and _within(extension, window['attributes'])
             and sum(node.get('id') == GRID and node.get('type') == 'Stack'
                     and any(parent is extension for parent in ancestors) for node, ancestors in rows) == 1,
             'photo picker is not the active system grid extension')


def _validate_swipe(commands, device, bundle, before):
    argv, output = _command(commands[before[0] + 2], device)
    match = re.fullmatch(r'uitest uiInput swipe (\d+) (\d+) (\d+) (\d+) (\d+)', argv[-1])
    _require(argv[0:-1] == ['shell'] and match and output.strip() == 'No Error', 'manual option was not revealed by a native swipe')
    x, y, end_x, end_y, duration = map(int, match.groups())
    scrolls = [_bounds(node) for node in _active_nodes(before[1], bundle, {'type': 'Scroll'})]
    _require(x == end_x and 0 < end_y < y and 100 <= duration <= 2000
             and any(left < x < right and top < end_y < y < bottom for left, top, right, bottom in scrolls),
             'manual option swipe did not stay inside the active form')


def evaluate(root, hap_hash, primary_device, entry, envelope, binding):
    no_rear = envelope.get('claim') == 'no-rear-camera'
    lengths = (40, 44) if no_rear else (41, 45)
    directory, run, api, packages, artifacts, refs = _isolated_session(
        root, hap_hash, primary_device, entry, envelope, binding, CLAIMS, lengths)
    _require(api == 26 and PRIVACY_CENTER in packages, 'unsupported native camera privacy dialog environment')
    device, bundle, commands = run['device'], run['bundle'], run['commands']
    selectors = envelope['selectors']
    selector_types = {'library': None, 'new_bean': 'Button', 'camera_label': 'Text', 'prompt_title': 'Text',
                      'guidance': 'Text', 'album_label': 'Text', 'example': 'Button',
                      'manual': 'Button', 'editor': 'TextInput'}
    role_labels = ['camera_label', 'guidance', 'album_label', 'example', 'manual']
    if no_rear:
        del selector_types['prompt_title']
    else:
        role_labels.append('prompt_title')
    _require(selectors.keys() == selector_types.keys(), 'invalid camera permission selectors')
    for name, selector in selectors.items():
        _validate_selector(selector)
        expected = selector_types[name]
        _require(expected is None or selector.get('type') == expected, 'unexpected camera permission control type')
    _require(all(selectors[name].get('text') for name in role_labels)
             and len({selectors[name]['text'] for name in role_labels}) == len(role_labels)
             and (no_rear or selectors['prompt_title'].get('id') == 'permission_dialog_title'),
             'permission labels must be explicit')

    _permission(commands, 4, device, bundle, 0)
    _silent_process_probe(commands, 5, device, bundle)
    _require_production_launch(commands, 6, device, bundle, envelope['launch_ability'])
    origin = _session_origin(commands, 8, device, directory, run['run_id'])
    indices = {'home': 8, 'library': 12, 'entry': 16}
    if no_rear:
        indices.update(settled=21, returned=32)
        indices['photo-picker'] = 28
    else:
        indices.update({'after-camera-click': 20, 'settled': 24, 'photo-picker': 29, 'returned': 33})
    indices['manual-editor'] = len(commands) - 4
    if len(commands) == lengths[-1]:
        indices['manual-ready'] = 36 if no_rear else 37
    _require(run['frames'].keys() == indices.keys(), 'incomplete camera permission layout sequence')
    frames = {}
    for name, index in indices.items():
        frame = run['frames'][name]
        _require(frame.keys() == {'capture_index', 'layout'} and frame['capture_index'] == index,
                 'camera permission layout is not paired to its command')
        tree, reference = _captured_layout(directory, origin, commands, device, index, frame['layout'], {'observations': []})
        if name != 'after-camera-click':
            focused_window(tree, bundle)
            _require(not any(window.get('attributes', {}).get('bundleName') == PRIVACY_CENTER for window in tree['children']),
                     'camera privacy dialog is present outside the first scan request')
        frames[name] = (index, tree)
        refs.append(reference)

    def tap(before, after, selector, *, owner=bundle, descendant=None, reads=0):
        first = frames[before]
        action = {'command_index': first[0] + 2 + reads, 'selector': selector}
        if descendant is not None:
            action['descendant'] = descendant
        _tap(commands, device, owner, first, frames[after], action, reads_before=reads)

    button = {'type': 'Button'}
    tap('home', 'library', selectors['library'])
    tap('library', 'entry', selectors['new_bean'])
    granted = envelope['claim'] == 'granted-unavailable'
    inventory = {}
    if no_rear:
        before_cameras = _front_only_inventory(commands, 18, device)
        tap('entry', 'settled', button, descendant=selectors['camera_label'], reads=1)
        _permission(commands, 23, device, bundle, 0)
        after_cameras = _front_only_inventory(commands, 24, device)
        _permission(commands, 25, device, bundle, 0)
        _require(before_cameras == after_cameras, 'camera inventory changed across the scan click')
        inventory = {'camera_service_indices': [18, 24], 'front_camera_ids': before_cameras}
    else:
        tap('entry', 'after-camera-click', button, descendant=selectors['camera_label'])
        prompt = frames['after-camera-click'][1]
        _require(focused_window(prompt, PRIVACY_CENTER)['attributes']['pagePath'] == PROMPT_PAGE,
                 'camera request did not show the system permission dialog')
        _visible_once(prompt, PRIVACY_CENTER, selectors['prompt_title'])
        _visible_once(prompt, PRIVACY_CENTER, {**button, 'id': 'permission_dialog_allow_button',
                                              'enabled': True, 'clickable': True})
        action_id = 'permission_dialog_allow_button' if granted else 'permission_dialog_deny_button'
        tap('after-camera-click', 'settled', {**button, 'id': action_id}, owner=PRIVACY_CENTER)
        _permission(commands, 26, device, bundle, 2, status=0 if granted else -1)
    settled = frames['settled'][1]
    _visible_once(settled, bundle, selectors['guidance'])
    _visible_once(settled, bundle, {**selectors['example'], 'enabled': True, 'clickable': True})
    _require(not any(_active_nodes(frames[name][1], bundle, {'type': 'XComponent'})
                     for name in ('entry', 'settled', 'returned')), 'unexpected active camera preview in the fallback flow')
    if granted or no_rear:
        entry_tree = frames['entry'][1]
        _require(_scan_layer(entry_tree, bundle) == _scan_layer(settled, bundle),
                 'camera fallback did not return to the same scan entry layer')
        _require(not _active_nodes(entry_tree, bundle, selectors['guidance']),
                 'camera unavailable guidance was already visible before the request')
        _require(not _active_nodes(settled, bundle, selectors['editor']),
                 'an editor was already open in the scan fallback')
        _visible_once(settled, bundle, selectors['camera_label'])
    tap('settled', 'photo-picker', button, descendant=selectors['album_label'], reads=3 if no_rear else 1)
    _picker(frames['photo-picker'][1], bundle)
    argv, output = _command(commands[indices['photo-picker'] + 2], device)
    _require(argv == ['shell', 'uitest uiInput keyEvent Back'] and output.strip() == 'No Error'
             and not _extensions(focused_window(frames['returned'][1], bundle))[0], 'system picker did not close')
    manual_frame = 'returned'
    if 'manual-ready' in frames:
        _validate_swipe(commands, device, bundle, frames['returned'])
        manual_frame = 'manual-ready'
    tap(manual_frame, 'manual-editor', selectors['manual'])
    _visible_once(frames['manual-editor'][1], bundle, selectors['editor'])
    _require_stop(commands, len(commands) - 2, device, bundle)
    prefix = directory.relative_to(root)
    return {'contract': CONTRACT, 'binding': binding, 'hap_sha256': hap_hash, 'device': device,
            'primary_device': primary_device, 'device_kind': 'isolated-harmonyos-emulator', 'api_version': api,
            'observation': CLAIMS[envelope['claim']], 'run_id': run['run_id'], 'capture_indices': indices,
            **inventory,
            'artifacts': artifacts + [{**ref, 'path': (prefix / ref['path']).as_posix()} for ref in refs]}
