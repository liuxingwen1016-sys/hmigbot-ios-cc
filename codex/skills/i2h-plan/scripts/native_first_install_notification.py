"""Replay an isolated first-install permission flow without replacing the main device run."""
from pathlib import Path
import re
from uuid import UUID

from native_app_transition import _active_tree, _captured_layout, _installation, _require_production_launch, _tap_control
from native_file_evidence import NAME, _ref, _require
from native_form_refresh import _within
from native_scenario_evidence import (
    _selector_matches, _subtree, _validate_selector, _visible_window_records, focused_window, observe_state,
    validate_bundle,
)
from native_visual_evidence import _command


CONTRACT = 'native-first-install-notification-v1'
DIALOG = 'com.ohos.notificationdialog'
EMULATOR_SERVICE = 'com.huawei.emulatormultiscreen'
FRAMES = ('home-1', 'home-2', 'home-3', 'settings', 'prompt', 'settled')
CLAIMS = {'default-off': 'FIRST_INSTALL_DEFAULT_OFF_WITH_NO_EARLY_PROMPT',
          'prompt-on-enable': 'SYSTEM_NOTIFICATION_PROMPT_AFTER_EXPLICIT_ENABLE',
          'denial-guidance': 'SYSTEM_NOTIFICATION_DENIAL_RESTORES_OFF_WITH_GUIDANCE'}


def _command_clock(commands):
    latest = 0
    for row in commands:
        start, end = row['before_ns'], row['after_ns']
        _require(type(start) is type(end) is int and latest <= start < end,
                 'first-install command transcript is out of order')
        latest = end


def _silent_process_probe(commands, index, device, bundle):
    argv, output = _command(commands[index], device)
    _require(argv == ['shell', f"sh -c 'pidof {bundle} || true'"] and not output.strip(),
             'signed application was not stopped at the first-install boundary')


def _has_selector(window, bundle, selector):
    records = _visible_window_records(window, bundle, window['attributes'].get('hostWindowId'))
    return sum(_selector_matches(row['attributes'], selector) for row in records) == 1


def _denial_outcome(before, settled, bundle, setting_label, guidance):
    initial = focused_window(before, bundle)['attributes']
    state = {'bundle': bundle, 'page_path': initial['pagePath'], 'present': [setting_label], 'absent': [guidance]}
    previous = observe_state(before, state, include_active_layer=True)
    current = observe_state(settled, {**state, 'present': [setting_label, guidance], 'absent': []},
                            include_active_layer=True)
    _require(previous['active_layer'] == current['active_layer'],
             'notification denial did not return to the same active app layer')

    viewport, records, active = _active_tree(settled, bundle)
    scope = _subtree(records, active) if active is not None else range(len(records))
    label, = [records[index] for index in scope if _selector_matches(records[index]['attributes'], setting_label)]
    parent = label['direct_parent']
    _require(parent is not None and parent in scope, 'notification label has no active setting row')
    controls = [records[index]['attributes'] for index in records[parent]['children']
                if _selector_matches(records[index]['attributes'], {'type': 'Toggle'})]
    _require(len(controls) == 1 and _selector_matches(
        controls[0], {'type': 'Toggle', 'checked': False, 'enabled': True}),
        'notification denial did not restore the labeled toggle to off')
    message = current['matched'][1]
    _require(all(attrs.get('bounds') == attrs.get('origBounds') and _within(attrs, viewport)
                 for attrs in (controls[0], message)),
             'notification denial toggle or guidance is clipped')
    return {'active_layer': current['active_layer'], 'toggle_checked': False,
            'toggle_bounds': controls[0]['bounds'], 'guidance': message['text'],
            'guidance_bounds': message['bounds']}


def _flow(directory, origin, commands, device, bundle, frames, selectors):
    _require(isinstance(frames, dict) and frames.keys() == set(FRAMES),
             'first-install flow requires the complete ordered set of native layouts')
    expected_indices = (7, 10, 13, 17, 21, 25)
    capture_indices, layouts, references = {}, {}, []
    for name, index in zip(FRAMES, expected_indices):
        frame = frames[name]
        _require(frame.keys() == {'capture_index', 'layout'} and type(frame['capture_index']) is int
                 and frame['capture_index'] == index, 'unaligned first-install layout')
        tree, ref = _captured_layout(directory, origin, commands, device, index, frame['layout'], {'observations': []})
        owner = DIALOG if name == 'prompt' else bundle
        window = focused_window(tree, owner)
        if name != 'prompt':
            _require(not any(node.get('attributes', {}).get('bundleName') == DIALOG
                             for node in tree.get('children', ())),
                     'unexpected notification dialog outside the explicit permission step')
        if name.startswith('home-'):
            _require(_has_selector(window, bundle, selectors['settings']), 'first launch did not show the app home')
        layouts[name] = (index, tree, ref)
        capture_indices[name] = index
        references.append(ref)
    _require(commands[expected_indices[2] - 1]['before_ns'] - commands[5]['after_ns'] >= 3_000_000_000,
             'first launch was not observed for the required settling interval')

    _tap_control(commands, device, bundle, layouts['home-3'],
                 {'command_index': 15, 'selector': selectors['settings']})
    off = {'type': 'Toggle', 'checked': False}
    toggle = {'selector': off, 'sibling': selectors['setting_label']}
    _tap_control(commands, device, bundle, layouts['settings'], {'command_index': 19, **toggle})

    dialog = focused_window(layouts['prompt'][1], DIALOG)
    _require(_has_selector(dialog, DIALOG, selectors['prompt_title'])
             and _has_selector(dialog, DIALOG, {**selectors['allow'], 'clickable': True, 'enabled': True}),
             'the native permission prompt does not match the approved prompt and actions')
    _tap_control(commands, device, DIALOG, layouts['prompt'],
                 {'command_index': 23, 'selector': selectors['deny']})

    settled = focused_window(layouts['settled'][1], bundle)
    _require(_has_selector(settled, bundle, selectors['setting_label']),
             'app settings did not return after the native prompt')
    outcome = (_denial_outcome(layouts['settings'][1], layouts['settled'][1], bundle,
                               selectors['setting_label'], selectors['guidance'])
               if 'guidance' in selectors else None)
    return capture_indices, references, outcome


def _isolated_session(root, hap_hash, primary_device, entry, envelope, binding, claims, lengths):
    fields = {'contract', 'claim', 'criterion_sha256', 'primary_device', 'collection_device',
              'transcript', 'host_handoff', 'launch_ability', 'selectors'}
    device = envelope.get('collection_device')
    _require(envelope.keys() == fields and envelope['claim'] in claims
             and envelope['criterion_sha256'] == entry['criterion_sha256']
             and envelope['primary_device'] == primary_device
             and isinstance(device, str) and re.fullmatch(r'127\.0\.0\.1:[1-9]\d{3,4}', device)
             and 1024 <= int(device.split(':')[-1]) <= 65535
             and NAME.fullmatch(envelope['launch_ability']),
             'first-install evidence differs from its approved criterion or device scope')
    prefix = Path(binding['path']).parent
    directory = root / prefix
    run, run_ref = _ref(directory, envelope['transcript'])
    uuid = UUID(run['run_id'])
    _require(type(run['schema_version']) is int and run['schema_version'] == 1 and run['run_id'] == str(uuid)
             and run['status'] == 'COMPLETE' and run['device'] == device,
             'first-install session is incomplete or belongs to another device')
    bundle, commands = run['bundle'], run['commands']
    validate_bundle(bundle)
    _require(isinstance(commands, list) and len(commands) in lengths, 'incomplete or modified first-install command sequence')
    _command_clock(commands)
    argv, api = _command(commands[0], device)
    _require(argv == ['shell', 'param get const.ohos.apiversion'] and re.fullmatch(r'[1-9]\d*', api.strip()),
             'first-install session did not observe the device API version')
    argv, listed = _command(commands[1], device)
    packages = {line.strip() for line in listed.splitlines()}
    _require(argv == ['shell', 'bm dump -a'] and re.search(r'^ID:\s*\d+:\s*$', listed, re.M)
             and EMULATOR_SERVICE in packages and bundle not in packages,
             'device bundle inventory did not prove an isolated first installation')
    handoff, handoff_ref = _ref(directory, envelope['host_handoff'])
    installed = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff,
                              handoff_ref, commands, 2)
    return directory, run, int(api), packages, installed, [run_ref, handoff_ref]


def _session_origin(commands, index, device, directory, run_id):
    recv, _ = _command(commands[index], device)
    origin = Path(recv[-1]).parent.parent
    _require(origin.name == directory.name == f'fresh-{run_id}', 'first-install frames came from another session')
    return origin


def _require_stop(commands, index, device, bundle):
    argv, result = _command(commands[index], device)
    _require(argv == ['shell', f'aa force-stop {bundle}'] and result.strip() in (
        'force stop process successfully', 'force stop process successfully.'), 'first-install session did not stop the app')
    _silent_process_probe(commands, index + 1, device, bundle)


def evaluate(root, hap_hash, primary_device, entry, envelope, binding):
    directory, run, api, _, installed, refs = _isolated_session(
        root, hap_hash, primary_device, entry, envelope, binding, CLAIMS, (29,))
    device, bundle, commands = run['device'], run['bundle'], run['commands']
    _silent_process_probe(commands, 4, device, bundle)
    _require_production_launch(commands, 5, device, bundle, envelope['launch_ability'])

    selectors = envelope['selectors']
    text_selectors = {'setting_label', 'prompt_title'}
    required = {'settings', 'setting_label', 'prompt_title', 'allow', 'deny'}
    if envelope['claim'] == 'denial-guidance':
        required.add('guidance')
        text_selectors.add('guidance')
    _require(selectors.keys() == required
             and selectors['allow'] != selectors['deny'], 'invalid first-install native selectors')
    for selector in selectors.values():
        _validate_selector(selector)
    _require(all(selectors[key].get('type') == 'Text' and selectors[key].get('text')
                 for key in text_selectors)
             and all(selectors[key].get('type') == 'Button' and selectors[key].get('text')
                     for key in ('allow', 'deny')), 'native notification labels and actions must be explicit')
    origin = _session_origin(commands, 7, device, directory, run['run_id'])
    indices, references, outcome = _flow(directory, origin, commands, device, bundle, run['frames'], selectors)
    _require_stop(commands, 27, device, bundle)
    prefix = directory.relative_to(root)
    return {
        'contract': CONTRACT, 'binding': binding, 'hap_sha256': hap_hash, 'device': device,
        'primary_device': primary_device, 'device_kind': 'isolated-harmonyos-emulator', 'api_version': api,
        'observation': CLAIMS[envelope['claim']], 'run_id': run['run_id'], 'capture_indices': indices,
        **({'denial_outcome': outcome} if outcome is not None else {}),
        'artifacts': installed + [{**ref, 'path': (prefix / ref['path']).as_posix()}
                                  for ref in (*refs, *references)],
    }
