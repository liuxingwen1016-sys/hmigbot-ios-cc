"""Replay a reviewed original frame bound to two adjacent native UI steps."""
from functools import lru_cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import shlex

from native_file_evidence import CONTEXT, HASH, NAME, _file, _ref, _require, _time
from native_scenario_evidence import CONTRACT as UI_CONTRACT, checked_layout, focused_window

CONTRACT = 'protected-native-frame-evidence-v1'
REVIEW = 'native-frame-review-v1'
TEMP = r'/data/local/tmp/i2h-uitest-[a-f0-9]{32}'
MAX_FRAME_BYTES = 24 * 1024 * 1024


def valid_predicate(value):
    return (isinstance(value, dict) and value.keys() == {'receipt', 'observation', 'claim_sha256'}
            and all(isinstance(value[key], str) and NAME.fullmatch(value[key])
                    for key in ('receipt', 'observation'))
            and value['receipt'].endswith('.json')
            and isinstance(value['claim_sha256'], str) and HASH.fullmatch(value['claim_sha256']) is not None)


@lru_cache(maxsize=1)
def _image_dimensions():
    path = Path(__file__).resolve().parents[2] / 'i2h-execute/scripts/lib/visual_review_reuse.py'
    spec = spec_from_file_location('_i2h_native_frame_dimensions', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.image_dimensions


def _image(directory, ref):
    name, digest = ref['path'], ref['sha256']
    _require(ref.keys() == {'path', 'sha256'} and NAME.fullmatch(name) and HASH.fullmatch(digest),
             'invalid native frame reference')
    file = directory / name
    _require(not file.is_symlink() and file.is_file() and file.resolve().parent == directory,
             'native frame must be an ordinary in-run file')
    with file.open('rb') as stream:
        raw = stream.read(MAX_FRAME_BYTES + 1)
    _require(0 < len(raw) <= MAX_FRAME_BYTES and sha256(raw).hexdigest() == digest, 'native frame bytes differ')
    ext = Path(name).suffix
    if ext == '.png':
        format_ok = raw.startswith(b'\x89PNG\r\n\x1a\n') and raw.endswith(b'\x00\x00\x00\x00IEND\xaeB`\x82') and b'IDAT' in raw
    else:
        format_ok = ext in ('.jpg', '.jpeg') and raw.startswith(b'\xff\xd8') and raw.endswith(b'\xff\xd9') and b'\xff\xda' in raw
    _require(format_ok, 'native frame is not a complete PNG or JPEG')
    width, height = _image_dimensions()(raw)
    _require(width <= 16384 and height <= 16384, 'native frame dimensions exceed the supported range')
    return (width, height), len(raw)


def _command(row, device):
    argv = row['argv']
    _require(isinstance(argv, list) and len(argv) >= 5 and all(isinstance(v, str) for v in argv)
             and Path(argv[0]).is_absolute() and Path(argv[0]).name == 'hdc' and argv[1:3] == ['-t', device],
             'frame capture used a different transport or device')
    output = row.get('stdout')
    _require(row.get('status') == 'TERMINAL' and type(row.get('exit_code')) is int and row['exit_code'] == 0
             and row.get('stderr') == '' and isinstance(output, str)
             and row.get('stdout_sha256') == sha256(output.encode()).hexdigest(), 'frame capture command did not succeed')
    return argv[3:], output


def _read_only_inspection(command):
    if command == ['hidumper', '-s', 'WindowManagerService', '-a', '-a']:
        return True
    if command[:4] == ['hidumper', '-s', 'WindowManagerService', '-a'] and len(command) == 5:
        return re.fullmatch(r'-w [0-9]+ -inspector', command[4]) is not None
    return (len(command) == 2 and command[0] == 'cat'
            and re.fullmatch(r'/proc/[0-9]+/cmdline', command[1]) is not None)


def _capture_sequence(commands, device, original_dir, before, frame, after, sizes, dimensions):
    """Admit only the recorder's dump/receive/remove protocol and read-only inspection."""
    output = []
    index = 0
    while index < len(commands):
        argv, stdout = _command(commands[index], device)
        _require(len(argv) == 2 and argv[0] == 'shell', 'unexpected command during screenshot acquisition')
        command = shlex.split(argv[1])
        if _read_only_inspection(command):
            index += 1
            continue
        _require(len(command) in (3, 4), 'unsupported capture command')
        destination = command[-1]
        if command[:-1] == ['uitest', 'dumpLayout', '-p']:
            _require(re.fullmatch(TEMP + r'\.json', destination) and stdout.strip() == f'DumpLayout saved to:{destination}',
                     'layout command output does not bind its captured file')
            candidates = {before, after}
        else:
            _require(command[:-1] == ['snapshot_display', '-f'] and re.fullmatch(TEMP + r'\.(jpeg|png)', destination),
                     'unexpected device operation during screenshot acquisition')
            width, height = dimensions
            ext = Path(destination).suffix[1:]
            success = f'success: snapshot display 0 , write to {destination} as {ext}, width: {width}, height: {height}'
            _require(success in stdout.splitlines(), 'screenshot command did not bind capture dimensions and destination')
            candidates = {frame}
        recv, received = _command(commands[index + 1], device)
        _require(len(recv) == 4 and recv[:3] == ['file', 'recv', destination], 'capture transfer does not bind its device file')
        received_path = Path(recv[3])
        name = received_path.name
        _require(name in candidates and received_path.parent.parent == original_dir
                 and re.fullmatch(r'\.i2h-uitest-[a-z0-9_]{8}', received_path.parent.name),
                 'capture transfer names another run or step')
        _require(re.search(fr'^FileTransfer finish, Size:{sizes[name]}, File count = 1(?:,|$)', received, re.M),
                 'capture transfer byte count differs from the bound artifact')
        cleanup, _ = _command(commands[index + 2], device)
        _require(len(cleanup) == 2 and cleanup[0] == 'shell' and shlex.split(cleanup[1]) == ['rm', '-f', destination],
                 'capture cleanup differs from its own temporary file')
        output.append(name)
        index += 3
    _require(len(output) >= 3 and output[0] == before and output[-1] == after and output.count(frame) == 1
             and set(output[:output.index(frame)]) <= {before, after}
             and all(name == after for name in output[output.index(frame) + 1:]),
             'screenshot is not bracketed by the bound native layouts')


def evaluate(run, scenario, step, predicate, criterion):
    _require(valid_predicate(predicate) and run.data.get('evidence_contract') == UI_CONTRACT,
             'native visual evidence requires a native-scenario-v2 step')
    directory = run.path.parent.resolve()
    envelope, envelope_ref = _file(directory, predicate['receipt'])
    _require(envelope.keys() == {'evidence_contract', 'ui_run_sha256', 'transcript', 'observations'}
             and envelope.get('evidence_contract') == CONTRACT and envelope.get('ui_run_sha256') == run.digest,
             'frame envelope belongs to another UI run')
    transcript, transcript_ref = _ref(directory, envelope['transcript'])
    legacy, legacy_ref = _ref(directory, run.data['legacy_receipt'])
    context = {key: run.data.get(key) for key in CONTEXT}
    _require(all(isinstance(value, str) and value and legacy.get(key) == value for key, value in context.items())
             and all(HASH.fullmatch(context[key]) for key in CONTEXT if key not in ('bundle', 'device')),
             'frame legacy receipt does not bind the native UI context')
    ui_ref = transcript['behavior_manifest']
    original = Path(ui_ref['path'])
    install = transcript['candidate_installation']
    _require(original.is_absolute() and original.name == run.path.name and ui_ref['sha256'] == run.digest
             and transcript.get('bundle') == context['bundle'] and transcript.get('device') == context['device']
             and install['hap_sha256'] == context['hap_sha256'] and install['host_handoff_sha256'] == context['host_handoff_sha256'],
             'frame transcript belongs to another installation or device')
    _require(transcript.get('may_have_protected_data') is False and transcript.get('formal_main_restored') is True
             and transcript.get('final_stop_confirmed') is True and bool(transcript['after'])
             and transcript['preflight']['before'] == transcript['after'] == transcript['preserved_originals'],
             'frame protection run has not restored original data')
    row = envelope['observations'][predicate['observation']]
    _require(row.keys() == {'scenario', 'step', 'before_step', 'command_first', 'command_last_exclusive', 'review'}
             and row['scenario'] == scenario and row['step'] == step, 'frame observation names another step')
    case, old_case = run.data['cases'][scenario], legacy['cases'][scenario]
    steps = case['passed_steps']
    before_step = row['before_step']
    _require(case['status'] == old_case['status'] == 'PASS' and steps == old_case['passed_steps']
             and scenario in run.data['planned_cases'] and before_step in steps and step in steps
             and steps.index(before_step) + 1 == steps.index(step), 'frame layouts must bind consecutive passed steps')
    selected = []
    for name in (before_step, step):
        original_step = old_case['steps'][name]
        ref = case['evidence'][name]
        layout = {'path': ref['layout'], 'sha256': ref['layout_sha256']}
        _require(original_step['status'] == 'PASS' and original_step['layout'] == layout
                 and NAME.fullmatch(layout['path']) and layout['path'].endswith('.json'), 'frame layout reference differs')
        selected.append((original_step, layout, checked_layout(directory, ref, context['bundle'])))
    (first_step, before_ref, before_tree), (last_step, after_ref, after_tree) = selected
    _require(before_ref['path'] != after_ref['path'] and _time(first_step['ended_at']) <= _time(last_step['started_at'])
             <= _time(last_step['ended_at']), 'frame layout steps overlap or reuse one file')
    _require(focused_window(before_tree, context['bundle']) == focused_window(after_tree, context['bundle']),
             'focused application tree changed around the screenshot')
    image = last_step['screenshot']
    dimensions, image_bytes = _image(directory, image)
    width, height = dimensions
    _require(before_tree['attributes']['bounds'] == after_tree['attributes']['bounds'] == f'[0,0][{width},{height}]',
             'screenshot and layout display bounds differ')
    commands = transcript['commands']
    first, last = row['command_first'], row['command_last_exclusive']
    _require(type(first) is int and type(last) is int and 0 <= first < last <= len(commands) and 9 <= last-first <= 64,
             'invalid screenshot command range')
    sizes = {ref['path']: (directory / ref['path']).stat().st_size for ref in (before_ref, after_ref)}
    sizes[image['path']] = image_bytes
    _capture_sequence(commands[first:last], context['device'], original.parent,
                      before_ref['path'], image['path'], after_ref['path'], sizes, dimensions)
    review, review_ref = _ref(directory, row['review'])
    _require(review.keys() == {'contract', 'reviewer', 'method', 'reviewed_at', 'requirement_id', 'criterion_sha256',
                               'claim', 'image', 'verdict', 'observation'} and review['contract'] == REVIEW
             and review['method'] == 'MANUAL_FULL_FRAME' and review['image'] == image
             and review['requirement_id'] == criterion['requirement_id']
             and review['criterion_sha256'] == criterion['criterion_sha256']
             and all(isinstance(review[key], str) and 0 < len(review[key].strip()) <= 4096
                     for key in ('reviewer', 'claim', 'observation'))
             and sha256(review['claim'].encode()).hexdigest() == predicate['claim_sha256']
             and review['verdict'] in {'PASS', 'FAIL', 'UNVERIFIED'}
             and _time(review['reviewed_at']) >= _time(last_step['ended_at']), 'frame judgement differs from the bound claim')
    proof = {'receipt': envelope_ref, 'transcript': transcript_ref, 'legacy_ui': legacy_ref, 'review': review_ref,
             'ui_run_sha256': run.digest, 'claim_sha256': predicate['claim_sha256'], 'observation': predicate['observation'],
             'before_layout': before_ref, 'after_layout': after_ref, 'image': image, 'image_dimensions': list(dimensions),
             'command_range': [first, last], 'scope': 'MANUAL_FULL_FRAME_CLAIM', 'verdict': review['verdict']}
    return proof, None if review['verdict'] == 'PASS' else 'NATIVE_VISUAL_CLAIM_' + review['verdict']
