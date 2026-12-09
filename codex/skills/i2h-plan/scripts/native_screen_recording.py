"""Replay a named HarmonyOS screen recording and measure its decoded frame cadence."""
from __future__ import annotations

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from native_app_transition import _captured_layout, _protected_session
from native_file_evidence import HASH, _file, _ref, _relative, _require
from native_form_refresh import _bounds
from native_scenario_evidence import focused_window, observe_state, validate_state_predicate
from native_visual_evidence import _command


CONTRACT = 'native-screen-recording-v1'
RECORDER = 'com.huawei.hmos.screenrecorder'
RECORDER_CONTROL = ['aa', 'start', '-b', RECORDER, '-a', f'{RECORDER}.ServiceExtAbility']
RECORDING_NAME = re.compile(r'i2h-motion-[a-f0-9]{32}\.mp4')
MEDIA_URI = re.compile(r'file://media/Photo/[0-9]+/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.mp4')
MAX_RECORDING_BYTES = 64 * 1024 * 1024
MAX_FRAMES = 1800
MAX_SECONDS = 30
TIME_BASE = re.compile(r'\[Parsed_showinfo_\d+ @ [^\]]+\] config in time_base: (\d+)/(\d+)')
FRAME = re.compile(r'\[Parsed_showinfo_\d+ @ [^\]]+\] n:\s*(\d+)\s+pts:\s*(-?\d+)\s+'
                   r'pts_time:\S+.*?\bs:(\d+)x(\d+)\b')
FRAME_LINE = re.compile(r'\[Parsed_showinfo_\d+ @ [^\]]+\] n:')


def _video_bytes(root, reference):
    _require(isinstance(reference, dict) and reference.keys() == {'path', 'sha256'},
             'invalid native recording reference')
    name, digest = reference['path'], reference['sha256']
    _require(_relative(name) and RECORDING_NAME.fullmatch(PurePosixPath(name).name)
             and isinstance(digest, str) and HASH.fullmatch(digest), 'invalid name or digest for native recording')
    lexical = root / name
    _require(lexical.is_file() and lexical.resolve(strict=True).is_relative_to(root)
             and not any(part.is_symlink() for part in (lexical, *lexical.parents)
                         if part != root and part.is_relative_to(root)),
             'native recording is absent or uses a symbolic link')
    with lexical.open('rb') as stream:
        raw = stream.read(MAX_RECORDING_BYTES + 1)
    _require(12 <= len(raw) <= MAX_RECORDING_BYTES and raw[4:8] == b'ftyp'
             and sha256(raw).hexdigest() == digest, 'native recording is not the referenced MP4')
    return lexical.name, raw


def _shell(row):
    argv, output = row
    _require(len(argv) == 2 and argv[0] == 'shell', 'expected a recorder shell operation')
    return shlex.split(argv[1]), output.strip()


def _query_result(output, name):
    if output == 'find 0 result':
        return None
    lines = output.splitlines()
    if len(lines) == 3 and lines[:2] == ['find 1 result', 'uri']:
        uri = lines[2].strip('"')
        _require(MEDIA_URI.fullmatch(uri) and PurePosixPath(uri).name == name
                 and '..' not in PurePosixPath(uri).parts, 'media query identified a different recording')
        return uri
    # Some mediatool versions return the on-device absolute path instead of a media URI.
    path = PurePosixPath(output)
    _require(re.fullmatch(r'/[A-Za-z0-9_./-]+', output) and str(path) == output
             and '..' not in path.parts and path.name == name, 'ambiguous native recording media query')
    return output


def recording_transport(commands, device, first, last, name, size):
    """Bind an immutable media file to one contiguous device transcript slice."""
    _require(RECORDING_NAME.fullmatch(name) and type(size) is int and 0 < size <= MAX_RECORDING_BYTES,
             'invalid recording transport asset')
    _require(isinstance(commands, list) and type(first) is int and type(last) is int
             and 0 <= first < last <= len(commands) and 5 <= last - first <= 14,
             'invalid native recording command range')
    rows = [_command(row, device) for row in commands[first:last]]
    idle, start, stop = map(_shell, rows[:3])
    acknowledged = {'start ability successfully', 'start ability successfully.'}
    _require(idle == (['sh', '-c', f'pidof {RECORDER} || true'], '')
             and start[0] == [*RECORDER_CONTROL, '--ps', 'CustomizedFileName', name]
             and stop[0] == RECORDER_CONTROL and start[1] in acknowledged and stop[1] in acknowledged,
             'native recording start, stop or recorder ownership differs')

    position = 3
    location = None
    while position < min(len(rows), 11):
        argv, output = _shell(rows[position])
        position += 1
        _require(argv == ['mediatool', 'query', name, '-u'], 'expected a query for the named recording')
        location = _query_result(output, name)
        if location is not None:
            break
    _require(location is not None, 'named native recording did not appear in media')

    temporary = f'/data/local/tmp/{name}'
    if location.startswith('file://'):
        _require(position < len(rows), 'native recording media export is missing')
        argv, output = _shell(rows[position])
        position += 1
        _require(argv == ['mediatool', 'recv', location, '/data/local/tmp']
                 and temporary in output.splitlines(), 'media export does not bind the named recording')
        device_file = temporary
    else:
        device_file = location
    _require(position < len(rows), 'native recording transfer is missing')
    argv, output = rows[position]
    position += 1
    _require(len(argv) == 4 and argv[:3] == ['file', 'recv', device_file]
             and Path(argv[3]).is_absolute() and Path(argv[3]).name == name
             and re.search(fr'^FileTransfer finish, Size:{size}, File count = 1(?:,|$)', output, re.M),
             'recording does not match its original device transfer')
    if device_file == temporary:
        _require(position < len(rows) and _shell(rows[position]) == (['rm', '-f', temporary], ''),
                 'native recording temporary export did not close')
        position += 1
    _require(position == len(rows), 'unexpected operation in recording transport')
    return {'command_range': [first, last], 'original_host_path': argv[3], 'byte_size': size}


def _decoder():
    if binary := shutil.which('ffmpeg'):
        return binary
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError:
        raise ValueError('native recording measurement requires ffmpeg or imageio-ffmpeg') from None
    return get_ffmpeg_exe()


def _decode(raw):
    # Decode exactly the hashed bytes. Never pass a device path or receipt text to the decoder.
    with TemporaryDirectory(prefix='i2h-native-recording-') as directory:
        path = Path(directory) / 'capture.mp4'
        path.write_bytes(raw)
        result = subprocess.run(
            [_decoder(), '-nostdin', '-hide_banner', '-xerror', '-filter_threads', '1',
             '-f', 'mov', '-enable_drefs', '0', '-use_absolute_path', '0', '-protocol_whitelist', 'file,pipe',
             '-threads', '1', '-i', str(path), '-map', '0:v:0', '-vf', 'showinfo', '-fps_mode', 'passthrough',
             '-frames:v', str(MAX_FRAMES + 1), '-f', 'null', '-'],
            capture_output=True, text=True, errors='replace', timeout=MAX_SECONDS, check=False,
        )
    _require(result.returncode == 0, 'native MP4 frame decode failed')
    bases = TIME_BASE.findall(result.stderr)
    frames = [tuple(map(int, match)) for match in FRAME.findall(result.stderr)]
    _require(len(bases) == 1 and all(int(part) > 0 for part in bases[0])
             and 2 <= len(frames) <= MAX_FRAMES and len(frames) == len(FRAME_LINE.findall(result.stderr))
             and [row[0] for row in frames] == list(range(len(frames))),
             'unsupported native recording time base or decoded frame count')
    dimensions = {(width, height) for _, _, width, height in frames}
    _require(len(dimensions) == 1 and all(0 < value <= 4096 for value in next(iter(dimensions))),
             'native recording dimensions changed or exceed the supported limit')
    time_base = Fraction(*map(int, bases[0]))
    pts = [row[1] for row in frames]
    gaps = [(end - start) * time_base for start, end in zip(pts, pts[1:])]
    _require(all(gap > 0 for gap in gaps) and 0 < (pts[-1] - pts[0]) * time_base <= MAX_SECONDS,
             'native recording has non-monotonic frame time or excessive duration')
    return {
        'frame_count': len(frames), 'dimensions_px': list(next(iter(dimensions))),
        'time_base': str(time_base), 'frame_pts': pts,
        'duration_ms': round(float((pts[-1] - pts[0]) * time_base * 1000), 6),
        'median_frame_gap_ms': round(float(median(gaps) * 1000), 6),
        'max_frame_gap_ms': round(float(max(gaps) * 1000), 6),
    }


def _recorder_preview(tree):
    return any(window.get('attributes', {}).get('bundleName') == RECORDER
               and window['attributes'].get('visible') in ('true', True)
               for window in tree.get('children', []))


def _scope(root, transcript_ref, device, span, evidence):
    _require(isinstance(evidence, dict) and evidence.keys() == {'state', 'before', 'after'},
             'invalid recording foreground scope')
    state = validate_state_predicate(evidence['state'])
    bundle = state['bundle']
    run, origin, _, active_ref = _protected_session(root, device, transcript_ref)
    before, after = evidence['before'], evidence['after']
    _require(isinstance(after, list) and 1 <= len(after) <= 7 and run['bundle'] == bundle
             and run['recording_transport_range'] == span
             and run['recording_app_layouts'] == [before, after[-1]]
             and run.get('recording_app_after_attempts', [after[-1]]) == after,
             'foreground scope differs from the closed recording session')
    native = run['native_recording_layouts']
    catalog = {'observations': [{'transfer_index': row['capture_index'], 'layout': row['layout']} for row in native]}
    identity = None
    visible = None
    scope_digest = None
    cleared = []
    observations = [before, *after]
    for offset, row in enumerate(observations):
        index = span[0] - 2 if offset == 0 else span[1] + 1 + 3 * (offset - 1)
        _require(isinstance(row, dict) and row.keys() == {'layout', 'capture_index', 'bundle'}
                 and row in native and row['bundle'] == bundle and row['capture_index'] == index,
                 'recording foreground samples do not bracket the native recording')
        tree, reference = _captured_layout(root, origin, run['commands'], device, index, row['layout'], catalog)
        window = focused_window(tree, bundle)['attributes']
        host = window.get('hostWindowId')
        _require(isinstance(host, str) and host.strip(), 'recording window lacks a native host identity')
        appraisal = observe_state(tree, state, include_active_layer=True)
        layer = appraisal['active_layer']
        if layer is not None:
            layer = {name: value for name, value in layer.items() if name != 'record'}
            _require(len(layer) > 1, 'recording active layer lacks a stable native identity')
        original_bounds = _bounds({'bounds': window['origBounds']})
        bounds = _bounds(window)
        recorded = (host, original_bounds, layer)
        preview = _recorder_preview(tree)
        if offset == 0:
            identity, visible = recorded, bounds
            scope_digest = appraisal['predicate_sha256']
            _require(not preview, 'recorder preview occluded the pre-recording window')
        else:
            _require(recorded == identity, 'recording focused window or active layer changed')
            if offset == len(observations) - 1:
                _require(not preview and bounds == visible,
                         'recording viewport did not return after the recorder preview')
            else:
                _require(preview, 'unnecessary or unbound post-recording foreground retry')
                cleared.append(reference)
    return {'state_sha256': scope_digest, 'host_window_id': identity[0], 'viewport': list(visible),
            'active_layer': identity[2], 'before': before, 'after': after[-1],
            'intermediate_recorder_previews': cleared, 'closed_session': active_ref}


def measure(root, manifest, device):
    """Verify the receipt and decode PTS without changing any project artifact."""
    root = Path(root).resolve(strict=True)
    _require(root.is_dir(), 'native recording evidence root must be a directory')
    _require(isinstance(device, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', device),
             'invalid native recording device')
    required = {
        'contract', 'video', 'transcript', 'command_range',
    }
    _require(isinstance(manifest, dict) and required <= manifest.keys() <= required | {'foreground'}
             and manifest['contract'] == CONTRACT, 'unsupported native recording manifest')
    name, raw = _video_bytes(root, manifest['video'])
    transcript, reference = _ref(root, manifest['transcript'])
    _require(transcript.get('device') == device, 'recording transcript names a different device')
    span = manifest['command_range']
    _require(isinstance(span, list) and len(span) == 2, 'invalid native recording command range')
    transport = recording_transport(transcript['commands'], device, *span, name, len(raw))
    result = {'status': 'MEASURED', 'contract': CONTRACT, 'device': device, 'video': manifest['video'],
              'transcript': reference, 'transport': transport}
    if 'foreground' in manifest:
        result['foreground'] = _scope(root, reference, device, span, manifest['foreground'])
    result['timing'] = _decode(raw)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-root', type=Path, required=True)
    parser.add_argument('--manifest', required=True, help='recording manifest relative to the evidence root')
    parser.add_argument('--device', required=True, help='authorized target that produced the recording')
    args = parser.parse_args()
    try:
        root = args.evidence_root.resolve(strict=True)
        manifest, _ = _file(root, args.manifest)
        result = measure(root, manifest, args.device)
    except (OSError, KeyError, TypeError, ValueError, RecursionError, subprocess.SubprocessError) as exc:
        print(json.dumps({'status': 'BLOCKED', 'reason': str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
