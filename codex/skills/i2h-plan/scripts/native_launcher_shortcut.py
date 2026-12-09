"""Replay a real Harmony launcher shortcut across the launcher/app window boundary."""
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZipFile

from native_app_transition import _captured_layout, _installation, _protected_session
from native_file_evidence import HASH, NAME, _ref, _relative, _require
from native_form_refresh import _bounds, _display, _package_json, _within
from native_scenario_evidence import (
    _is_ancestor, _strict_bool, _visible_window_records, focused_window_records, observe_state,
)
from native_visual_evidence import _command


CONTRACT = 'protected-launcher-shortcut-v1'
LAUNCHER = 'com.ohos.sceneboard'


def _profile(hap, bundle, shortcut):
    _require(shortcut.keys() == {'id', 'ability', 'uri', 'title'}
             and all(isinstance(shortcut[key], str) and NAME.fullmatch(shortcut[key]) for key in ('id', 'ability'))
             and isinstance(shortcut['uri'], str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9+.-]*://[A-Za-z0-9_./-]{1,180}', shortcut['uri'])
             and isinstance(shortcut['title'], str) and 0 < len(shortcut['title'].strip()) <= 160,
             'invalid shortcut expectation')
    with ZipFile(hap) as package:
        metadata = _package_json(package, 'module.json')
        _require(metadata['app']['bundleName'] == bundle, 'shortcut profile belongs to another application')
        module = metadata['module']
        abilities = [row for row in module['abilities'] if row['name'] == shortcut['ability']]
        _require(len(abilities) == 1, 'signed HAP does not have the approved shortcut ability')
        resources = [row['resource'] for row in abilities[0]['metadata'] if row['name'] == 'ohos.ability.shortcuts']
        _require(len(resources) == 1 and re.fullmatch(r'\$profile:[A-Za-z0-9_]+', resources[0]),
                 'signed ability lacks an unambiguous launcher shortcut declaration')
        member = 'resources/base/profile/' + resources[0].split(':')[1] + '.json'
        profile = _package_json(package, member)
        raw_hash = sha256(package.read(member)).hexdigest()
    rows = profile['shortcuts']
    matching = [index for index, row in enumerate(rows) if row['shortcutId'] == shortcut['id']]
    _require(len(matching) == 1 and rows[matching[0]].get('visible') is True,
             'approved shortcut is missing or not visible in the signed profile')
    entry = rows[matching[0]]
    expected = {'abilityName': shortcut['ability'], 'moduleName': module['name'], 'bundleName': bundle,
                'parameters': {'uri': shortcut['uri']}}
    _require(entry['wants'] == [expected] and isinstance(entry['label'], str) and bool(entry['label']),
             'signed shortcut route differs from the approved target')
    return member, raw_hash, sum(row.get('visible') is True for row in rows[:matching[0]])


def _foreground_launcher(tree):
    windows = focused_window_records(tree)
    _require(len(windows) == 1 and windows[0]['bundle'] == LAUNCHER,
             'the system launcher is not the unique focused window')
    window = windows[0]['node']
    attrs = window['attributes']
    return attrs, _visible_window_records(window, LAUNCHER, attrs.get('hostWindowId'))


def _center(attrs, viewport):
    _require('origBounds' in attrs and attrs['origBounds'] == attrs['bounds'] and _within(attrs, viewport)
             and _strict_bool(attrs['enabled'], 'enabled'), 'launcher control is clipped, disabled or outside the window')
    left, top, right, bottom = _bounds(attrs)
    return f'{(left+right)//2} {(top+bottom)//2}'


def _launcher_locations(desktop, menu, bundle, title, slot):
    visible, records = _foreground_launcher(desktop)
    prefix = f'SwiperPage_GridItem_[{bundle}___'
    icons = [attrs for row in records if (attrs := row['attributes']).get('type') == 'GridItem'
             and isinstance(attrs.get('id'), str) and attrs['id'].startswith(prefix)]
    _require(len(icons) == 1 and _strict_bool(icons[0]['longClickable'], 'longClickable'),
             'expected exactly one long-press target for the signed application')
    icon_position = _center(icons[0], visible)
    visible, records = _foreground_launcher(menu)
    labels = [i for i, row in enumerate(records) if row['attributes'].get('type') == 'Text' and
              row['attributes'].get('id') == 'AppMenu_Text_shortCutName' and row['attributes'].get('text') == title]
    _require(len(labels) == 1, 'shortcut title does not identify one visible menu entry')
    containers = [i for i, row in enumerate(records) if row['attributes'].get('type') == 'MenuItem'
                  and _is_ancestor(records, i, labels[0])]
    slots = [i for i, row in enumerate(records) if row['attributes'].get('id') == f'AppMenu_HorizontalMenuItem_dynamicMenu{slot}'
             and _is_ancestor(records, i, labels[0])]
    _require(len(containers) == len(slots) == 1 and _is_ancestor(records, containers[0], slots[0]),
             'observed label is not in the signed shortcut slot')
    control = records[containers[0]]['attributes']
    label = records[labels[0]]['attributes']
    _require(_strict_bool(control['clickable'], 'clickable') and _within(label, control), 'shortcut label is not in a clickable menu item')
    return icon_position, _center(label, visible), icons[0]['id']


def _native_tap(commands, device, index, operation, point):
    argv, text = _command(commands[index], device)
    _require(argv == ['shell', f'uitest uiInput {operation} {point}'] and text.strip() == 'No Error',
             'launcher action did not hit the selected native control')


def evaluate(root, hap, hap_hash, device, entry, envelope, binding):
    fields = {'contract','criterion_sha256','transcript','host_handoff','catalog','install_index','shortcut',
              'icon_frame','menu_frame','arrival_frame','stop_index','long_press_index','click_index','snapshot'}
    _require(envelope.keys() == fields and envelope['criterion_sha256'] == entry['criterion_sha256'],
             'shortcut evidence belongs to another criterion')
    prefix = Path(binding['path']).parent
    directory = root / prefix
    run, origin, run_ref, active_ref = _protected_session(directory, device, envelope['transcript'])
    run_id, bundle = run['run_id'], run['bundle']
    candidate = run['candidate_installation']
    handoff, handoff_ref = _ref(directory, envelope['host_handoff'])
    catalog, catalog_ref = _ref(directory, envelope['catalog'])
    _require(catalog['device'] == device and catalog['run_id'] == run_id and catalog['candidate'] == candidate,
             'launcher capture catalog belongs to another session')
    member, config_hash, slot = _profile(hap, bundle, envelope['shortcut'])
    _require(catalog['shortcut_member'] == member and catalog['shortcut_member_sha256'] == config_hash and
             catalog['shortcut_id'] == envelope['shortcut']['id'] and catalog['title'] == envelope['shortcut']['title'] and
             catalog['expected_uri'] == envelope['shortcut']['uri'], 'original capture was not made for this signed shortcut')

    commands = run['commands']
    install, stop, held, tapped = (envelope[key] for key in ('install_index','stop_index','long_press_index','click_index'))
    snapshot = envelope['snapshot']
    _require(snapshot.keys() == {'command_index','path','visible_text'} and _relative(snapshot['path']) and
             snapshot['path'].startswith('data/storage/el2/base/') and snapshot['path'].endswith('.json'),
             'launcher route must reference a production snapshot')
    snapshot_index = snapshot['command_index']
    _require(all(type(index) is int for index in (install,stop,held,tapped,snapshot_index)) and
             0 <= install and install+1 < snapshot_index == stop-1 < held < tapped < len(commands)-3,
             'invalid launcher action order')
    install_refs = _installation(root,hap_hash,device,bundle,candidate,handoff,handoff_ref,commands,install)
    saved_argv, saved_text = _command(commands[snapshot_index], device)
    current = json.loads(saved_text)
    _require(saved_argv == ['shell','-b',bundle,f"cat {snapshot['path']}"] and current == catalog['shared_snapshot'],
             'display values do not come from the bound application snapshot')
    stop_argv, stop_ack = _command(commands[stop],device)
    _require(stop_argv == ['shell',f'aa force-stop {bundle}'] and 'force stop process successfully.' in stop_ack,
             'application process was not stopped before invoking the launcher')

    keys = ('icon_frame','menu_frame','arrival_frame')
    names = [envelope[key] for key in keys]
    _require(all(isinstance(name,str) and NAME.fullmatch(name) for name in names) and len(set(names))==3,
             'invalid launcher frame identities')
    frames = [catalog['frames'][key] for key in names]
    _require(all(frame.keys()=={'layout','transfer_index'} for frame in frames), 'invalid launcher capture catalog rows')
    indices = [frame['transfer_index'] for frame in frames]
    _require(all(type(index) is int for index in indices) and stop+2 <= indices[0] == held-2 and
             indices[1] == held+2 == tapped-2 and indices[2] == tapped+2,
             'launcher actions are not immediately bracketed by their original native frames')
    for record in commands[stop+1:indices[0]-1]:
        _require(record['argv'][1:] == ['-t',device,'shell','hidumper -s WindowManagerService -a -a'] and
                 record['status'] == 'TERMINAL' and record['exit_code'] == 0 and record['stderr'] == '' and
                 HASH.fullmatch(record['stdout_sha256']), 'unrelated launch or manipulation before using the launcher')
    captured = [_captured_layout(directory,origin,commands,device,index,frame['layout'],{})
                for index,frame in zip(indices,frames)]
    desktop,menu,arrival = [tree for tree,_ in captured]
    icon_position,label_position,icon_id = _launcher_locations(desktop,menu,bundle,envelope['shortcut']['title'],slot)
    _require(icon_id == catalog['icon_id'] and catalog['long_press_index'] == held and catalog['click_index'] == tapped,
             'native launcher actions refer to another captured shortcut')
    _native_tap(commands,device,held,'longClick',icon_position)
    _native_tap(commands,device,tapped,'click',label_position)
    approved_arrival = snapshot['visible_text']
    _require(approved_arrival.keys()=={'page_path','templates','anchor','absent'}, 'missing approved shortcut arrival')
    evidence = observe_state(arrival,{'bundle':bundle,'page_path':approved_arrival['page_path'],
        'present':[approved_arrival['anchor'], *({'type':'Text','text':text} for text in _display(approved_arrival['templates'],current))],
        'absent':approved_arrival['absent']})
    artifacts = [{**ref, 'path': (prefix/ref['path']).as_posix()} for ref in
                 (run_ref,active_ref,handoff_ref,catalog_ref,*(ref for _,ref in captured))]
    return {'contract':CONTRACT,'run_id':run_id,'device':device,'hap_sha256':hap_hash,'binding':binding,
            'install':install_refs[2],'transcript':artifacts[0],'artifacts':artifacts+install_refs,
            'profile_member':member,'profile_sha256':config_hash,'declared_uri':envelope['shortcut']['uri'],
            'launcher_title':envelope['shortcut']['title'],'tap_indices':[held,tapped],
            'runtime_want_read_independently':False,'arrival_predicate_sha256':evidence['predicate_sha256']}
