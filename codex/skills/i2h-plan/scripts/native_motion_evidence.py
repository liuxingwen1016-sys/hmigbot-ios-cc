"""Replay a protected, paired recording for a declared annular motion bound."""
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile

from native_app_transition import _captured_layout, _installation, _protected_session
from native_file_evidence import _ref, _relative, _require
from native_form_refresh import _bounds
from native_scenario_evidence import focused_window, observe_state
from native_screen_recording import MAX_SECONDS, _decoder, _video_bytes, measure
from native_system_appearance import SETTINGS, SETTINGS_ABILITY, _control, _one
from native_visual_evidence import _command


CONTRACT = 'protected-native-bounded-annular-motion-v1'
COUNTDOWN_CONTRACT = 'protected-native-countdown-annular-motion-v1'
SWITCH = 'Setting.AccessibilityAnimationPage.single_animation_group.single_animation_switch.result'
SUMMARY = 'Setting.AccessibilityAdvancedVisualPage.advancedVisual_group.transition_animation_switch.result'
VALUES = {'enabled': '已开启', 'disabled': '已关闭'}
MAX_PIXEL_BYTES = 192 * 1024 * 1024


def _setting(record, expected, commands, device, tree):
    def window(key):
        return focused_window(tree(record[key], SETTINGS), SETTINGS)

    _require(record['native_id'] == SWITCH and record['summary_id'] == SUMMARY,
             'recording did not use the native transition setting')
    before = _one(window('before_layout'), {'id': SUMMARY})[0]['text']
    reopened = _one(window('reopened_layout'), {'id': SUMMARY})[0]['text']
    _require(before in VALUES.values() and record['before'] == before
             and record['reopened_summary'] == reopened == expected,
             'raw transition setting readback did not match the requested state')
    earliest = record['before_layout']['capture_index']
    latest = record['reopened_layout']['capture_index']
    anchor = record.get('after_toggle_layout', record['before_layout'])['capture_index']
    actions = [_command(row, device) for row in commands[anchor + 2:latest - 1]]
    homes = [i for i, (argv, output) in enumerate(actions)
             if argv == ['shell', 'uitest uiInput keyEvent Home'] and output.strip() == 'No Error']
    _require(homes and any(argv == ['shell', f'aa start -a {SETTINGS_ABILITY} -b {SETTINGS}']
                          and output.strip().rstrip('.') == 'start ability successfully'
                          for argv, output in actions[homes[-1] + 1:]),
             'transition setting was not verified after reopening Settings')
    confirmation = before == VALUES['enabled'] and expected == VALUES['disabled']
    _require(record['confirmed_dialog'] is confirmation, 'unexpected native transition confirmation state')
    if before == expected:
        return before

    first = record['before_toggle_layout']['capture_index']
    click = record['toggle_command_index']
    _require(earliest < first and click == first + 2 and click < anchor < latest,
             'transition toggle commands do not bracket the original trees')
    selector = {'id': SWITCH, 'type': 'Toggle'}
    old = window('before_toggle_layout')
    toggle, parents = _one(old, selector)
    _require(toggle['checked'] == ('true' if before == VALUES['enabled'] else 'false')
             and _one(window('after_toggle_layout'), selector)[0]['checked'] ==
             ('true' if expected == VALUES['enabled'] else 'false'), 'native toggle did not change state')
    _control(*_command(commands[click], device), old, toggle, parents)
    if confirmation:
        dialog = window('confirmation_layout')
        _one(dialog, {'text': '是否关闭过渡动画？'})
        confirm = record['confirmation_command_index']
        frame = record['confirmation_layout']['capture_index']
        _require(click < frame and confirm == frame + 2 and confirm < anchor,
                 'transition confirmation is outside the toggle sequence')
        _control(*_command(commands[confirm], device), dialog,
                 *_one(dialog, {'id': 'confirm_down_btn', 'type': 'Button', 'text': '确定'}))
    return before


def _region(tree, state, viewport):
    matches = observe_state(tree, state, include_active_layer=True)['matched']
    _require(len(matches) == 2 and matches[0] != matches[1],
             'approved state must identify an annular control and its distinct trigger')
    for match in matches:
        _require(match['bounds'] == match['origBounds'], 'motion evidence control is clipped')
    ring, trigger = map(_bounds, matches)
    screen = _bounds(tree['attributes'])
    _require(screen[:2] == (0, 0) and viewport[0] <= ring[0] <= trigger[0] < trigger[2] <= ring[2] <= viewport[2]
             and viewport[1] <= ring[1] <= trigger[1] < trigger[3] <= ring[3] <= viewport[3]
             and abs((ring[2] - ring[0]) / (ring[3] - ring[1]) - 1) <= .05,
             'motion controls do not describe a visible, circular ring with a nested trigger')
    return screen[2:], ring, trigger


def _pixels(directory, recording, timing, regions, claim, *, read_clock=None):
    import numpy as np

    screen, ring, trigger = regions
    width, height = timing['dimensions_px']
    _require(abs((width / height) / (screen[0] / screen[1]) - 1) < .01,
             'recording and native screen use different viewports')

    def scaled(rect):
        return tuple(round(value * dimension / native) for value, dimension, native in
                     zip(rect, (width, height) * 2, screen * 2))

    left, top, right, bottom = scaled(ring)
    x0, y0, x1, y1 = scaled(trigger)
    w, h = right - left, bottom - top
    size = w * h * 3
    frames = timing['frame_count']
    _require(32 <= w <= 1024 and 32 <= h <= 1024 and size * frames <= MAX_PIXEL_BYTES,
             'annular pixel replay exceeds the supported crop or output size')
    yy, xx = np.ogrid[:h, :w]
    rx, ry = (xx + .5) * 2 / w - 1, (yy + .5) * 2 / h - 1
    radial = rx**2 + ry**2
    annulus = (radial >= .83**2) & (radial <= 1.01**2)
    degrees = np.mod(np.degrees(np.arctan2(rx, -ry)), 360.0)[annulus].astype(int)
    accent = np.asarray(claim['accent_rgb'], dtype=np.int32)
    series, previous = [], None
    _, raw = _video_bytes(directory, recording['video'])
    with TemporaryDirectory(prefix='i2h-native-motion-') as temp, TemporaryFile() as pixels:
        source = Path(temp) / 'capture.mp4'
        source.write_bytes(raw)
        try:
            result = subprocess.run(
                [_decoder(), '-nostdin', '-loglevel', 'error', '-xerror', '-filter_threads', '1',
                 '-f', 'mov', '-enable_drefs', '0', '-use_absolute_path', '0', '-protocol_whitelist', 'file,pipe',
                 '-threads', '1', '-i', str(source), '-map', '0:v:0', '-vf',
                 f'format=rgb24,crop={w}:{h}:{left}:{top}:exact=1', '-fps_mode', 'passthrough',
                 '-frames:v', str(frames + 1), '-c:v', 'rawvideo', '-threads:v', '1', '-f', 'rawvideo', '-'],
                stdout=pixels, stderr=subprocess.PIPE, timeout=MAX_SECONDS, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError('native annular pixel decode did not finish') from exc
        _require(result.returncode == 0 and pixels.tell() == size * frames,
                 'annular pixel decode did not match the presentation frame count')
        pixels.seek(0)
        clock_frames = []
        if read_clock is not None:
            from PIL import Image
            _require(16 <= x1 - x0 <= w and 16 <= y1 - y0 <= h,
                     'countdown crop is too small for replay')
        for index in range(frames):
            frame = np.frombuffer(pixels.read(size), dtype=np.uint8).reshape(h, w, 3)
            colors = frame[annulus].astype(np.int32)
            matching = np.sum((colors - accent)**2, axis=1) <= claim['accent_distance']**2
            bins = np.bincount(degrees[matching], minlength=360)
            edge = np.flatnonzero(bins[:180] >= 3)
            _require(edge.size, 'recorded progress arc is not distinguishable from its background')
            trigger_pixels = frame[y0-top:y1-top, x0-left:x1-left]
            trigger_mask = trigger_pixels.max(axis=2) < claim['trigger_dark_cutoff']
            changed = int(np.count_nonzero(trigger_mask != previous)) if previous is not None else 0
            series.append((int(edge[-1]), changed))
            previous = trigger_mask
            if read_clock is not None:
                clock_frame = Path(temp) / f'clock-{index:04d}.png'
                Image.fromarray(trigger_pixels).save(clock_frame)
                clock_frames.append(clock_frame)
        return series, read_clock(clock_frames) if read_clock is not None else None


def _sample_events(series, timing, claim, *, reduced):
    pts = timing['frame_pts']
    unit = Fraction(timing['time_base']) * 1000
    gaps = [(b - a) * unit for a, b in zip(pts, pts[1:])]
    if reduced:
        _require(max(gaps) < claim['duration_ms'], 'reduced recording contains a gap at least as long as the bound')
    ticks = [i for i, (_, changed) in enumerate(series) if changed >= claim['trigger_delta_pixels']]
    _require(len(ticks) >= 2 and ticks[0] > 0 and ticks[-1] < len(series) - 1,
             'recording lacks two trigger events with observed endpoints')
    edges = [edge for edge, _ in series]
    _require(all(edge == edges[0] for edge in edges[:ticks[0]]), 'arc moved before the first captured trigger')
    result = []
    for start, end in zip(ticks, [*ticks[1:], len(series)]):
        sequence = list(dict.fromkeys(edges[start-1:end]))
        _require(edges[start-1:end] == sorted(edges[start-1:end]) and sequence[-1] - sequence[0] == claim['step_degrees']
                 and edges[end-2] == edges[end-1], 'trigger does not show a stable forward progress step')
        if reduced:
            _require(len(sequence) == 2 and edges[start] == sequence[-1],
                     'reduced recording still shows intermediate or delayed arc positions')
        else:
            _require(len(sequence) >= 3, 'normal recording lacks a visible intermediate arc position')
        result.append({'frame_index': start, 'arc_degrees': sequence,
                       'adjacent_gap_ms': round(float(gaps[start-1]), 6)})
    return result


def _seconds(value):
    match = re.fullmatch(r'([0-9]{1,3}):([0-5][0-9])', value) if isinstance(value, str) else None
    _require(match is not None, 'countdown reading is not an unambiguous minutes:seconds value')
    return int(match[1]) * 60 + int(match[2])


def _countdown(readings, timing, events, before, after):
    pts = timing['frame_pts']
    _require(len(readings) == len(pts), 'clock reading count differs from the recording')
    seconds = list(map(_seconds, readings))
    _require(_seconds(before) >= seconds[0] >= seconds[-1] >= _seconds(after),
             'native countdown observations do not bracket the recorded digits')
    ticks = [index for index in range(1, len(seconds)) if seconds[index] != seconds[index - 1]]
    _require(len(ticks) >= 2 and ticks == [event['frame_index'] for event in events],
             'countdown changes do not match the observed ring triggers')
    _require(all(seconds[index] == seconds[index - 1] - 1 for index in ticks),
             'countdown skips or increases')
    unit = Fraction(timing['time_base'])
    start = pts[0]
    windows = [((pts[index - 1] - start) * unit, (pts[index] - start) * unit) for index in ticks]
    # A real tick may fall anywhere between its two observed frames. All ticks
    # must admit the same starting phase after subtracting their whole seconds.
    earliest = max(first - tick for tick, (first, _) in enumerate(windows))
    latest = min(last - tick for tick, (_, last) in enumerate(windows))
    _require(earliest <= latest, 'countdown presentation times do not support one-second ticks')
    return {'frame_count': len(readings), 'values': [readings[0], *(readings[index] for index in ticks)],
            'ticks': ticks, 'native_before': before, 'native_after': after,
            'common_phase_ms': [round(float(value * 1000), 6) for value in (earliest, latest)]}


def _capture(root, directory, handoff_link, manifest_link, device, hap_hash, mode, claim, *, read_clock=None):
    manifest, manifest_ref = _ref(directory, manifest_link)
    run, origin, run_ref, closed = _protected_session(directory, device, manifest['transcript'])
    span = manifest['command_range']
    bundle, commands = run['bundle'], run['commands']
    handoff, handoff_ref = _ref(root, handoff_link)
    recorded_handoff = run['recording_installation_handoff']
    _require(recorded_handoff['sha256'] == handoff_ref['sha256']
             and Path(recorded_handoff['path']).parts[-len(Path(handoff_ref['path']).parts):]
             == Path(handoff_ref['path']).parts, 'recording handoff does not match the archived installation')
    setting, restore = run['verified_transition_switch_reads']
    original = run['original_transition_setting']
    first = setting['reopened_layout']['capture_index'] + 2
    final = manifest['foreground']['after'][-1]['capture_index']
    _require(run['condition'] == mode and original['id'] == SUMMARY and original['value'] in VALUES.values()
             and run['restored_transition_setting'] == original['value']
             and run['transition_setting_may_differ'] is False
             and 0 < first < span[0] < span[1] < final < restore['before_layout']['capture_index'] < len(commands),
             'transition setting sequence does not bracket the recording')
    installs = [i for i in range(first, final) if _command(commands[i], device)[0][:2] == ['install', '-r']]
    _require(len(installs) == 1 and installs[0] < span[0] - 3, 'recording has no single verified HAP installation')
    install_refs = _installation(root, hap_hash, device, bundle, run['candidate_installation'], handoff,
                                 handoff_ref, commands, installs[0])

    native = run['native_recording_layouts']
    catalog = {'observations': [{'transfer_index': row['capture_index'], 'layout': row['layout']} for row in native]}
    refs = []

    def tree(row, owner):
        _require(row in native and row['bundle'] == owner, 'unrelated archived transition layout')
        layout, ref = _captured_layout(directory, origin, commands, device, row['capture_index'], row['layout'], catalog)
        refs.append(ref)
        return layout

    _require(_setting(setting, VALUES[mode], commands, device, tree) == original['value']
             and _setting(restore, original['value'], commands, device, tree) == VALUES[mode],
             'captured native preference round trip did not restore the original value')
    try:
        capture = measure(directory, manifest, device)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('native recording frame decode did not finish') from exc
    foreground = capture['foreground']
    clip = run['motion_control_clip']
    _require((clip['path'], clip['sha256'], clip['signed_hap_sha256']) ==
             (capture['transport']['original_host_path'], manifest['video']['sha256'], hap_hash),
             'closed session does not bind the recorded MP4 to the signed installation')
    state, viewport = manifest['foreground']['state'], foreground['viewport']
    layouts = [tree(foreground[key], bundle) for key in ('before', 'after')]
    regions = [_region(layout, state, viewport) for layout in layouts]
    _require(regions[0] == regions[1], 'recorded motion controls changed bounds across the capture')
    timing = capture['timing']
    pixels, readings = _pixels(directory, manifest, timing, regions[0], claim, read_clock=read_clock)
    events = _sample_events(pixels, timing, claim, reduced=mode == 'disabled')
    refs.extend((manifest_ref, run_ref, closed, manifest['video'], *foreground['intermediate_recorder_previews']))
    artifacts = [{**ref, 'path': (directory.relative_to(root) / ref['path']).as_posix()} for ref in refs]
    scope = (state, viewport, foreground['active_layer'], regions[0], original, run['scope'], run['after'])
    result = {'run_id': run['run_id'], 'recording_sha256': manifest['video']['sha256'], 'events': events,
              'frame_count': timing['frame_count'], 'max_frame_gap_ms': timing['max_frame_gap_ms'],
              'artifacts': artifacts + [handoff_ref, *install_refs]}
    if read_clock is not None:
        controls = [observe_state(layout, state, include_active_layer=True)['matched'][1] for layout in layouts]
        _require(all(control.get('type') == 'Text' and control.get('id') for control in controls)
                 and controls[0]['id'] == controls[1]['id'], 'countdown requires the same native text control')
        result['countdown'] = _countdown(readings, timing, events, *(control.get('text') for control in controls))
    return scope, result


def evaluate(root, hap_hash, device, entry, requirement, envelope, binding, *, read_clock=None):
    _require(envelope.keys() == {'contract', 'criterion_sha256', 'claim', 'captures'} and envelope['contract'] == CONTRACT
             and envelope['criterion_sha256'] == entry['criterion_sha256'], 'motion proof belongs to another criterion')
    clauses = [line.strip(' `') for line in requirement['continuation'] if line.strip(' `').startswith('判:visual |')]
    durations = re.findall(r'(\d+(?:\.\d+)?)\s*(毫秒|秒|ms|s)(?![A-Za-z0-9_])', ' '.join(clauses))
    claim = envelope['claim']
    _require(claim.keys() == {'duration_ms', 'accent_rgb', 'accent_distance', 'trigger_dark_cutoff',
                              'trigger_delta_pixels', 'step_degrees'}
             and all(type(claim[key]) is int for key in claim if key != 'accent_rgb')
             and len(durations) == 1 and 1 <= claim['duration_ms'] <= 5000
             and claim['duration_ms'] == Fraction(durations[0][0]) * (1 if durations[0][1] in ('毫秒', 'ms') else 1000),
             'motion evidence requires the exact duration named by the approved visual criterion')
    _require(isinstance(claim['accent_rgb'], list) and len(claim['accent_rgb']) == 3
             and all(type(value) is int and 0 <= value <= 255 for value in claim['accent_rgb'])
             and 1 <= claim['accent_distance'] <= 64 and 1 <= claim['trigger_dark_cutoff'] <= 254
             and 20 <= claim['trigger_delta_pixels'] <= 100000 and 2 <= claim['step_degrees'] <= 45,
             'invalid annular progress or trigger pixel thresholds')
    captures = envelope['captures']
    _require(captures.keys() == VALUES.keys(), 'paired recordings require both independent settings')
    prefix = root / Path(binding['path']).parent
    results, scopes = {}, []
    for mode in VALUES:
        link = captures[mode]
        _require(link.keys() == {'host_handoff', 'recording'} and _relative(link['recording']['path'])
                 and len(Path(link['recording']['path']).parts) == 2,
                 'each recording needs its own archived session directory')
        name, filename = Path(link['recording']['path']).parts
        _require(not (prefix / name).is_symlink(), 'invalid motion session directory')
        ref = {'path': filename, 'sha256': link['recording']['sha256']}
        scope, results[mode] = _capture(root, prefix / name, link['host_handoff'], ref, device, hap_hash, mode, claim,
                                        read_clock=read_clock)
        scopes.append(scope)
    _require(scopes[0] == scopes[1] and results['enabled']['run_id'] != results['disabled']['run_id']
             and results['enabled']['recording_sha256'] != results['disabled']['recording_sha256'],
             'paired recordings differ in native scope or reuse the same capture')
    return {'contract': CONTRACT, 'binding': binding, 'device': device, 'hap_sha256': hap_hash,
            'observation': 'SAMPLED_TRANSITIONS_BELOW_APPROVED_DURATION', 'upper_bound_ms': claim['duration_ms'],
            'captures': results}


def _ocr_command(command, error):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(error) from exc
    _require(result.returncode == 0, error)
    return result.stdout


def _read_clock(binary, frames):
    values = []
    # Keep the subprocess argv below macOS's size limit for long recordings.
    for offset in range(0, len(frames), 256):
        batch = frames[offset:offset + 256]
        output = _ocr_command([binary, *batch], 'native clock OCR is unavailable in this execution environment')
        rows = [json.loads(line) for line in output.splitlines()]
        _require(len(rows) == len(batch) and all(isinstance(row, list) and len(row) == 1 for row in rows),
                 'countdown OCR did not produce one reading per original frame')
        values.extend(row[0] for row in rows)
    return values


def _source_anchor(requirement):
    lines = [line.strip(' `') for line in requirement['continuation']]
    return (tuple(line for line in lines if line.startswith('真:') and line[2:].strip()),
            any(line.startswith('判:visual |') for line in lines))


def _replay_clock(root, hap_hash, device, entry, requirement, pair, binding):
    provider = os.environ.get('I2H_COUNTDOWN_OCR', 'auto')
    _require(provider in ('auto', 'vision'), 'I2H_COUNTDOWN_OCR must be auto or vision')
    node = shutil.which('node') if provider == 'auto' else None
    if node is not None:
        from native_countdown_ocr import read_frames as read_offline_clock, verify_assets as verify_clock_assets

        verify_clock_assets(Path(__file__).with_name('countdown_ocr_vendor'))
        return evaluate(root, hap_hash, device, entry, requirement, pair, binding,
                        read_clock=lambda frames: read_offline_clock(node, frames))

    compiler = shutil.which('swiftc') if sys.platform == 'darwin' else None
    _require(compiler is not None, 'countdown replay needs Node.js or macOS Vision with the Swift toolchain')
    with TemporaryDirectory(prefix='i2h-countdown-ocr-') as scratch:
        binary = Path(scratch) / 'read-clock'
        source = Path(__file__).with_name('native_countdown_ocr.swift')
        _ocr_command([compiler, '-module-cache-path', Path(scratch) / 'modules', source, '-o', binary],
                     'could not compile the installed native clock OCR reader')
        return evaluate(root, hap_hash, device, entry, requirement, pair, binding,
                        read_clock=lambda frames: _read_clock(binary, frames))


def evaluate_countdown(root, hap_hash, device, entry, requirement, envelope, binding, plan_entries, requirements):
    _require(envelope.keys() == {'contract', 'criterion_sha256', 'motion_criterion_id', 'motion_criterion_sha256'}
             and envelope['contract'] == COUNTDOWN_CONTRACT and envelope['criterion_sha256'] == entry['criterion_sha256'],
             'countdown proof belongs to another criterion')
    related_id = envelope['motion_criterion_id']
    other = plan_entries.get(related_id)
    _require(other is not None and related_id != entry['requirement_id'] and 'native_host' in other
             and envelope['motion_criterion_sha256'] == other.get('criterion_sha256'),
             'countdown requires a separately bound current motion criterion')
    anchor, visual = _source_anchor(requirement)
    duration_requirement = requirements[related_id]
    _require(visual and len(anchor) == 1 and _source_anchor(duration_requirement) == (anchor, True),
             'countdown and motion rules must share their sole visual source anchor')
    pair, pair_binding = _ref(root, other['native_host'])
    result = _replay_clock(root, hap_hash, device, other, duration_requirement, pair, pair_binding)
    return {**result, 'contract': COUNTDOWN_CONTRACT, 'binding': binding,
            'observation': 'ONE_SECOND_COUNTDOWN_WITH_SAMPLED_REDUCED_MOTION',
            'motion_criterion_id': related_id, 'motion_criterion_sha256': other['criterion_sha256'],
            'motion_binding': pair_binding}
