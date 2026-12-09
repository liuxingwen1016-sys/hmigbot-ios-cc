"""Replay theme and font changes observed through HarmonyOS system Settings."""
import json
from pathlib import Path
import re
from zipfile import ZipFile

from native_app_transition import _captured_layout, _installation, _protected_session
from native_file_evidence import NAME, _ref, _require
from native_form_refresh import _bounds, _within
from native_scenario_evidence import (
    _selector_matches, _strict_bool, _validate_selector, focused_window,
)
from native_visual_evidence import TEMP, _command, _image


CONTRACT = 'protected-native-system-appearance-v1'
SETTINGS = 'com.huawei.hmos.settings'
SETTINGS_ABILITY = SETTINGS + '.MainAbility'
DARK_TOGGLE = {'id': 'Setting.DarkMode.open_all_day.openAllDay.result', 'type': 'Toggle'}
DARK_SCHEDULE = {'id': 'Setting.DarkMode.timed_on.timedOn.result', 'text': '已关闭'}
NAVIGATION = {
    'display': {'text': '显示和亮度'},
    'dark': {'id': 'Setting.Display.display_setting.dark_mode.title'},
    'font': {'type': 'Text', 'text': '字体大小和界面缩放'},
}
FONT_STEPS = set('12345')


def _visible(node, ancestors=()):
    attributes = node['attributes']
    if not _strict_bool(attributes.get('visible', True), 'visible'):
        return
    yield attributes, ancestors
    for child in node.get('children', []):
        yield from _visible(child, (*ancestors, attributes))


def _one(window, selector):
    _validate_selector(selector)
    nodes = [(attrs, chain) for attrs, chain in _visible(window) if _selector_matches(attrs, selector)]
    _require(len(nodes) == 1, 'expected one visible settings selector match')
    return nodes[0]


def _font(window):
    sliders = [(attrs, chain) for attrs, chain in _visible(window) if attrs.get('type') == 'Slider']
    ticks = {}
    for attrs, chain in _visible(window):
        if attrs.get('type') == 'Text' and attrs.get('text') in FONT_STEPS:
            nearest = next((parent for parent in reversed(chain) if parent.get('type') == 'Slider'), None)
            if nearest is not None:
                group = ticks.setdefault(id(nearest), {})
                _require(attrs['text'] not in group, 'duplicate system font step')
                group[attrs['text']] = attrs
    primary = [attrs for attrs, _ in sliders if ticks.get(id(attrs), {}).keys() == FONT_STEPS]
    _require(len(primary) == 1, 'expected one system font slider with five identifiable steps')
    slider = primary[0]
    marks = ticks[id(slider)]
    selected = [key for key, attrs in marks.items() if _strict_bool(attrs['selected'], 'selected')]
    _require(len(selected) == 1 and float(slider['text']) == int(selected[0]), 'font step and slider value differ')
    return int(selected[0]), marks, [attrs['text'] for attrs, _ in sliders if attrs is not slider]


def _control(argv, output, window, attrs, chain):
    target = next((candidate for candidate in (attrs, *reversed(chain))
                   if candidate.get('clickable') in (True, 'true')), None)
    _require(target is not None and _strict_bool(target['enabled'], 'enabled')
             and _strict_bool(attrs['enabled'], 'enabled') and attrs['bounds'] == attrs['origBounds']
             and _within(attrs, target) and _within(attrs, window['attributes']),
             'settings click target is disabled, clipped or has no clickable ancestor')
    left, top, right, bottom = _bounds(attrs)
    _require(argv == ['shell', f'uitest uiInput click {(left + right)//2} {(top + bottom)//2}']
             and output.strip() == 'No Error', 'native click does not match the observed control')


def _screenshot(directory, origin, commands, device, index, reference, window):
    dimensions, size = _image(directory, reference)
    _require(dimensions == _bounds(window['attributes'])[2:], 'screenshot and focused viewport differ')
    argv, message = _command(commands[index], device)
    _require(len(argv) == 4 and argv[:2] == ['file', 'recv']
             and re.fullmatch(TEMP + r'\.(png|jpeg)', argv[2]), 'appearance image lacks a native transfer')
    remote, local = argv[2], Path(argv[3])
    _require(local.parent.parent == origin and local.name == reference['path']
             and re.fullmatch(r'\.i2h-uitest-[a-z0-9_]{8}', local.parent.name)
             and re.search(fr'^FileTransfer finish, Size:{size}, File count = 1(?:,|$)', message, re.M),
             'appearance image transfer does not match its original archive')
    capture, ack = _command(commands[index-1], device)
    cleanup, _ = _command(commands[index+1], device)
    width, height = dimensions
    success = f'success: snapshot display 0 , write to {remote} as {Path(remote).suffix[1:]}, width: {width}, height: {height}'
    _require(capture == ['shell', f'snapshot_display -f {remote}'] and success in ack.splitlines()
             and cleanup == ['shell', f'rm -f {remote}'], 'appearance screenshot capture does not bind its file')


def _timeline(directory, origin, commands, device, bundle, ability, flow, install_index):
    rows = flow['timeline']
    _require(isinstance(rows, list) and 9 <= len(rows) <= 128, 'invalid appearance timeline length')
    end = install_index + 1
    frames, images, actions = {}, {}, {}
    current = None
    references = []
    locators = flow['app_navigation']
    _require(locators.keys() == {'open', 'close'}, 'expected app navigation selectors')
    for selector in locators.values():
        _validate_selector(selector)
    names = set()
    for row in rows:
        name, kind, index = row['name'], row['kind'], row['index']
        _require(NAME.fullmatch(name) and name not in names and type(index) is int, 'invalid appearance event identity')
        names.add(name)
        start = index - 1 if kind in ('layout', 'image') else index
        _require(start == end+1 and start < len(commands)-2,
                 'appearance transcript is discontinuous')
        if kind == 'layout':
            _require(row.keys() == {'name', 'kind', 'index', 'file', 'bundle'} and row['bundle'] in (SETTINGS, bundle),
                     'invalid appearance layout')
            reference = row['file']
            transfer, _ = _command(commands[index], device)
            _require(len(transfer) == 4 and Path(transfer[3]).parent.parent == origin
                     and Path(transfer[3]).name == reference['path'], 'layout did not come from this appearance session')
            tree, reference = _captured_layout(directory, origin, commands, device, index, reference,
                                               {'observations': []})
            current = row['bundle'], focused_window(tree, row['bundle'])
            frames[name] = (index, *current)
            references.append(reference)
        elif kind == 'image':
            _require(row.keys() == {'name', 'kind', 'index', 'file', 'layout'}
                     and current is not None and current[0] == bundle and frames[row['layout']] == (index-3, *current),
                     'appearance image is not adjacent to the bound app layout')
            _screenshot(directory, origin, commands, device, index, row['file'], current[1])
            images[row['layout']] = row['file']
            references.append(row['file'])
        else:
            _require(row.keys() == ({'name', 'kind', 'index', 'step'} if kind == 'font' else {'name', 'kind', 'index'}),
                     'invalid appearance action')
            argv, output = _command(commands[index], device)
            if kind in ('launch-app', 'launch-settings'):
                target, target_ability = (bundle, ability) if kind == 'launch-app' else (SETTINGS, SETTINGS_ABILITY)
                _require(argv == ['shell', f'aa start -a {target_ability} -b {target}']
                         and output.strip() in ('start ability successfully', 'start ability successfully.'),
                         'appearance flow used another ability')
            else:
                _require(current is not None, 'appearance action lacks a preceding focused layout')
                owner, window = current
                if kind == 'settings-back':
                    _require(owner == SETTINGS and argv == ['shell', 'uitest uiInput keyEvent Back']
                             and output.strip() == 'No Error', 'Back was not sent to system Settings')
                elif kind in ('app-open', 'app-close'):
                    _require(owner == bundle, 'app navigation was not in the signed app')
                    _control(argv, output, window, *_one(window, locators[kind[4:]]))
                else:
                    _require(owner == SETTINGS, 'system control was not in system Settings')
                    if kind == 'font':
                        _require(type(row['step']) is int and str(row['step']) in FONT_STEPS, 'invalid native font step')
                        _, ticks, _ = _font(window)
                        _control(argv, output, window, ticks[str(row['step'])], ())
                    else:
                        selector = DARK_TOGGLE if kind == 'theme' else NAVIGATION[kind.removeprefix('open-')]
                        _control(argv, output, window, *_one(window, selector))
            current = None
            actions[name] = (index, kind)
        end = index+1 if kind in ('layout', 'image') else index
    final, _ = _command(commands[end+1], device)
    _require(final == ['shell', f'aa force-stop {bundle}'], 'appearance timeline did not end at candidate cleanup')
    return frames, images, actions, references


def _transition(frames, actions, names, kind):
    before, action, after = names
    left, owner, before_window = frames[before]
    right, after_owner, after_window = frames[after]
    _require(owner == after_owner == SETTINGS and actions[action] == (left+2, kind) and right == left+4,
             'native setting mutation is not directly bracketed by its states')
    return before_window, after_window


def _app_sequence(frames, images, bundle, claim, transitions):
    names = claim['app_frames']
    _require(isinstance(names, list) and len(names) == 3 and len(set(names)) == 3, 'expected three app observations')
    indices, owners, windows = zip(*(frames[name] for name in names))
    _require(all(owner == bundle for owner in owners) and all(name in images for name in names)
             and indices[0] < frames[transitions[0][0]][0] < frames[transitions[0][2]][0] < indices[1]
             < frames[transitions[1][0]][0] < frames[transitions[1][2]][0] < indices[2]
             and len({window['attributes']['pagePath'] for window in windows}) == 1,
             'app images do not show the same page before, after and following restoration')
    return windows


def _theme(claim, frames, images, actions, bundle):
    _require(claim.keys() == {'kind', 'system_transitions', 'app_frames', 'colors', 'follow_system'},
             'invalid theme claim')
    transitions = claim['system_transitions']
    changed, restored = [_transition(frames, actions, names, 'theme') for names in transitions]
    _require(sum(kind == 'theme' for _, kind in actions.values()) == 2, 'unexpected theme mutations')

    def checked(window):
        _one(window, DARK_SCHEDULE)
        return _strict_bool(_one(window, DARK_TOGGLE)[0]['checked'], 'checked')

    original, updated = map(checked, changed)
    _require(original != updated and tuple(map(checked, restored)) == (updated, original),
             'theme did not change and return to its original value')
    windows = _app_sequence(frames, images, bundle, claim, transitions)
    colors = claim['colors']
    follow = claim['follow_system']
    _require(follow.keys() == {'frames', 'selector'} and len(follow['frames']) == 2,
             'expected two app system preference observations')
    _require(colors.keys() == {'light', 'dark'} and len(set(colors.values())) == 2
             and all(re.fullmatch(r'#FF[0-9A-F]{6}', value) for value in colors.values()), 'invalid theme surface colors')
    for window, state in zip(windows, (original, updated, original)):
        bounds = _bounds(window['attributes'])
        color = colors['dark' if state else 'light']
        _require(any(attrs.get('backgroundColor') == color and _bounds(attrs) == bounds
                     for attrs, _ in _visible(window)), 'app root did not render the expected system theme')
    for home, frame, transition in zip(claim['app_frames'], follow['frames'], transitions):
        index, owner, preference = frames[frame]
        following = [step for step, kind in actions.values() if kind == 'app-open' and frames[home][0] < step < index]
        _require(owner == bundle and following == [index-2] and index < frames[transition[0]][0],
                 'system preference selector is not bound to the app theme observation')
        _one(preference, follow['selector'])
    return {'original_dark': original, 'changed_dark': updated, 'restored_dark': original, 'colors': colors}


def _font_claim(hap, claim, frames, images, actions, bundle, directory):
    _require(claim.keys() == {'kind', 'system_transitions', 'app_frames', 'labels', 'review'}, 'invalid font claim')
    transitions = claim['system_transitions']
    changed, restored = [_transition(frames, actions, names, 'font') for names in transitions]
    _require(sum(kind == 'font' for _, kind in actions.values()) == 2, 'unexpected font mutations')
    original, updated, before_reset, reset = [_font(window) for window in (*changed, *restored)]
    _require(updated[0] > original[0] and updated[0] == before_reset[0] and reset[0] == original[0]
             and original[2] == updated[2] == before_reset[2] == reset[2], 'font size or neighboring sliders differ')

    windows = _app_sequence(frames, images, bundle, claim, transitions)
    labels = claim['labels']
    _require(isinstance(labels, list) and 2 <= len(labels) <= 20
             and len(labels) == len({json.dumps(selector, sort_keys=True) for selector in labels}),
             'expected distinct scoped main text selectors')
    for selector in labels:
        attrs = [_one(window, selector)[0] for window in windows]
        _require(all(item['type'] == 'Text' and item['bounds'] == item['origBounds']
                     and _within(item, window['attributes']) for item, window in zip(attrs, windows)),
                 'a reviewed text label is clipped or outside the app')
        heights = [bottom-top for _, top, _, bottom in map(_bounds, attrs)]
        _require(0 < heights[0] < heights[1] and heights[2] == heights[0], 'text size did not grow and restore')

    with ZipFile(hap) as archive:
        module = json.loads(archive.read('module.json'))
        profile = module['app']['configuration']
        _require(re.fullmatch(r'\$profile:[A-Za-z0-9_]+', profile), 'signed app has no configuration profile')
        config = json.loads(archive.read(f"resources/base/profile/{profile.split(':')[1]}.json"))
        _require(config['configuration']['fontSizeScale'] == 'followSystem', 'signed app does not follow system font size')
    review, reviewed = _ref(directory, claim['review'])
    _require(review == {'decision': 'READABLE', 'labels': labels, 'frames': [images[key] for key in claim['app_frames']]},
             'font review does not identify the same labels and original screenshots')
    return {'original_font_step': original[0], 'increased_font_step': updated[0],
            'restored_font_step': reset[0], 'labels': labels, 'review': reviewed}


def evaluate(root, hap, hap_hash, device, entry, envelope, binding):
    _require(envelope.keys() == {'contract', 'criterion_sha256', 'flow', 'claim'}
             and envelope['criterion_sha256'] == entry['criterion_sha256'], 'appearance proof belongs to another criterion')
    prefix = Path(binding['path']).parent
    directory = root / prefix
    flow, flow_ref = _ref(directory, envelope['flow'])
    _require(flow.keys() == {'transcript', 'host_handoff', 'install_index', 'recording_dir', 'ability',
                             'timeline', 'app_navigation'}
             and NAME.fullmatch(flow['recording_dir']) and NAME.fullmatch(flow['ability']), 'invalid appearance flow')
    run, origin, run_ref, active = _protected_session(directory, device, flow['transcript'])
    _require(run.get('system_preferences_pending') is False and run.get('system_preferences_restored') is True,
             'system preferences did not restore in the protected device run')
    bundle, commands = run['bundle'], run['commands']
    handoff, handoff_ref = _ref(directory, flow['host_handoff'])
    installation = flow['install_index']
    _require(type(installation) is int and 0 <= installation < len(commands)-2, 'invalid appearance installation index')
    install_refs = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff, handoff_ref,
                                 commands, installation)
    with ZipFile(hap) as archive:
        module = json.loads(archive.read('module.json'))
        _require(module['module']['mainElement'] == flow['ability'], 'appearance flow did not use the main ability')
    frames, images, actions, refs = _timeline(directory, origin / flow['recording_dir'], commands, device, bundle,
                                              flow['ability'], flow, installation)
    claim = envelope['claim']
    if claim['kind'] == 'theme':
        result = _theme(claim, frames, images, actions, bundle)
    else:
        _require(claim['kind'] == 'font', 'unsupported system appearance claim')
        result = _font_claim(hap, claim, frames, images, actions, bundle, directory)
        refs.append(result.pop('review'))
    artifacts = [{**ref, 'path': (prefix / ref['path']).as_posix()}
                 for ref in (flow_ref, run_ref, active, handoff_ref, *refs)]
    return {'contract': CONTRACT, 'run_id': run['run_id'], 'device': device, 'hap_sha256': hap_hash,
            'binding': binding, 'observations': result, 'artifacts': artifacts + install_refs}
