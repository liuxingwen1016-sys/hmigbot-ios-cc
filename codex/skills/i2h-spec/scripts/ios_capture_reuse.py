"""Relocate verified, completed iOS source evidence into a local project."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

from ios_capture_job import HANDOFF, encode, handoff_lock, job_path, verified_job_result, write
from ios_evidence_protocol import sha256_file, source_identity, validate_manifest
from ios_runtime_capture import validate_foreground_receipt
from ios_runtime_capture_batch import verify_launch_mode, verify_xctest_pair
from ios_runtime_capture_plan import load_plan


ARTIFACTS = {
    'screenshot': 'ios-runtime.png',
    'ui_json': 'ios-accessibility.json',
    'foreground_receipt': 'foreground-receipt.json',
    'foreground_ack': 'foreground-capture-ack.json',
}
STATE_FILES = ('manifest.json', 'runtime-evidence.json', 'capture.json', *ARTIFACTS.values())


def local_path(root, value):
    path = root / value
    if not path.is_relative_to(root) or path.resolve() != path or path.is_symlink():
        raise ValueError(f'capture path must stay local without redirection: {path}')
    return path


def json_object(raw):
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('expected a capture JSON object')
    return value


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('capture timestamp is missing')
    stamp = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    if stamp.utcoffset() is None:
        raise ValueError('capture timestamp requires a timezone')
    return stamp


def plan_contract(plan):
    # Every permitted batch state requires its own extraction command. The
    # plan-level fallback is unused and often refers to the old project.
    if any(state.get('accessibility_json') or not state.get('accessibility_command') for state in plan['states']):
        raise ValueError('capture reuse requires native batch extraction for every state')
    return {key: value for key, value in plan.items() if key != 'accessibility_command'}


def state_path(page, name):
    if not all(isinstance(part, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', part)
               for part in (page, name)):
        raise ValueError(f'invalid capture directory for {page}/{name}')
    return Path(page) / 'states' / name


def reuse_capture_files(states):
    files = set()
    for state in states:
        page = state['page_id']
        directory = state_path(page, state.get('state_id', 'normal'))
        files.add(Path(page) / 'meta.json')
        files.update(directory / name for name in STATE_FILES)
    return files


def validate_reuse_tree(output, expected):
    if output.resolve() != output or not output.is_dir():
        raise ValueError('reused iOS capture output must be a local directory without redirection')
    files = set(expected)
    directories = {parent for file in files for parent in file.parents if parent != Path('.')}
    observed = set()
    for path in output.rglob('*'):
        relative = path.relative_to(output)
        if path.is_symlink() or path.resolve() != path:
            raise ValueError(f'reused iOS capture entry is redirected: {relative}')
        if path.is_dir() and relative in directories:
            continue
        if not path.is_file() or relative not in files:
            raise ValueError(f'unexpected reused iOS capture entry: {relative}')
        observed.add(relative)
    if observed != files:
        raise ValueError(f'reused iOS capture output is incomplete: {sorted(files - observed)}')


def verified_state(folder, state, inputs, window):
    page, name = state['page_id'], state.get('state_id', 'normal')
    identity = {
        'platform': 'ios', 'page_id': page, 'state_id': name, 'device_udid': inputs['device_id'],
        'source_sha256': inputs['source_sha256'], 'configuration_id': inputs['configuration_id'],
        'scenario_id': inputs['scenario_id'], 'checkpoint_id': f'{page}:{name}',
    }
    paths = {filename: local_path(folder, filename) for filename in STATE_FILES}
    raw = {filename: path.read_bytes() for filename, path in paths.items()}
    manifest = json_object(raw['manifest.json'])
    evidence = json_object(raw['runtime-evidence.json'])
    app = evidence.get('app')
    # Check paths before the shared verifier opens files from the manifest.
    if manifest.get('artifacts') != {
        kind: {'path': filename, 'sha256': sha256(raw[filename]).hexdigest()}
        for kind, filename in ARTIFACTS.items()
    }:
        raise ValueError(f'invalid artifact binding for {page}/{name}')
    checked = validate_manifest(paths['manifest.json'], identity)
    if (checked['status'] != 'current' or checked['manifest'] != manifest
            or (manifest.get('page_id'), manifest.get('state_id'), manifest.get('status')) != (page, name, 'audited')
            or manifest.get('runtime_evidence') != evidence or evidence.get('runtime_available') is not True
            or any(evidence.get(field) != identity[field] for field in
                   ('page_id', 'state_id', 'source_sha256', 'device_udid', 'configuration_id',
                    'scenario_id', 'checkpoint_id'))
            or not isinstance(app, dict) or app.get('bundle_id') != inputs['bundle_id']
            or not isinstance(app.get('bundle_sha256'), str)
            or not re.fullmatch('[a-f0-9]{64}', app['bundle_sha256'])
            or app['bundle_sha256'] != manifest['identity'].get('build_sha256')
            or evidence.get('evidence_identity') != {**identity, 'build_sha256': app['bundle_sha256']}
            or evidence.get('capture_sha256') != sha256(raw['capture.json']).hexdigest()):
        raise ValueError(f'invalid bound iOS evidence for {page}/{name}')
    for kind, filename in ARTIFACTS.items():
        actual = manifest['artifacts'][kind]['sha256']
        hash_key = kind + '_sha256'
        if (manifest['identity'].get(hash_key) != actual or evidence.get(hash_key) != actual
                or evidence.get(kind) != filename):
            raise ValueError(f'invalid {kind} binding for {page}/{name}')
    if (not raw[ARTIFACTS['screenshot']].startswith(b'\x89PNG\r\n\x1a\n')
            or not json_object(raw[ARTIFACTS['ui_json']])):
        raise ValueError(f'invalid native screenshot or tree for {page}/{name}')
    receipt = json_object(raw[ARTIFACTS['foreground_receipt']])
    bundle = inputs['bundle_id']
    try:
        observed = validate_foreground_receipt(paths[ARTIFACTS['foreground_receipt']], bundle_id=bundle,
                                              page_id=page, state_id=name)
        if observed != receipt:
            raise RuntimeError('foreground receipt changed during adoption')
        verify_launch_mode(receipt, state)
        if state.get('capture_mode') == 'xctest_app':
            verify_xctest_pair(receipt, paths[ARTIFACTS['screenshot']], paths[ARTIFACTS['ui_json']])
            if any(receipt.get(kind + '_sha256') != sha256(raw[ARTIFACTS[kind]]).hexdigest()
                   for kind in ('screenshot', 'ui_json')):
                raise RuntimeError('XCTest pair changed during adoption')
    except RuntimeError as exc:
        raise ValueError(f'invalid foreground receipt for {page}/{name}: {exc}') from exc
    ack = json_object(raw[ARTIFACTS['foreground_ack']])
    expected_ack = {
        'schema': 'hmigbot-ios-foreground-ack/1', 'bundle_id': bundle, 'page_id': page, 'state_id': name,
        'screenshot_sha256': evidence['screenshot_sha256'],
    }
    if (any(ack.get(key) != value for key, value in expected_ack.items())
            or not window[0] <= timestamp(ack.get('captured_at')) <= timestamp(evidence.get('captured_at')) <= window[1]):
        raise ValueError(f'invalid foreground acknowledgement for {page}/{name}')
    return raw, evidence


def verify_snapshot(index, page, name, evidence):
    base = f'states/{name}'
    expected = {
        'page_id': page, 'state_id': name, 'state': name, 'status': 'audited', 'source_platform': 'ios',
        'png_path': f'{base}/ios-runtime.png', 'png_sha256': evidence['screenshot_sha256'],
        'ui_json_path': f'{base}/ios-accessibility.json', 'ui_json_sha256': evidence['ui_json_sha256'],
        'captured_at': evidence['captured_at'], 'device': evidence['device'],
        'device_id': evidence['device_udid'], 'app': evidence['app'],
        'app_identity': evidence['app']['bundle_id'], 'build_identity': evidence['app']['build_identity'],
    }
    if 'appearance_context' in evidence:
        expected.update(appearance_context=evidence['appearance_context'],
                        foreground_receipt_path=f'{base}/foreground-receipt.json',
                        foreground_receipt_sha256=evidence['foreground_receipt_sha256'])
    if index != expected:
        raise ValueError(f'page metadata does not match the original native evidence for {page}/{name}')


def collect(output, plan, inputs, window, destination=None):
    page_metadata = {}
    names = defaultdict(set)
    builds = set()
    copied = {}
    for state in plan['states']:
        page, name = state['page_id'], state.get('state_id', 'normal')
        relative = state_path(page, name)
        raw_files, evidence = verified_state(local_path(output, relative), state, inputs, window)
        builds.add(evidence['app']['bundle_sha256'])
        if page not in page_metadata:
            metadata = local_path(output, Path(page) / 'meta.json').read_bytes()
            page_metadata[page] = json_object(metadata)
            raw_files_by_path = {Path(page) / 'meta.json': metadata}
        else:
            raw_files_by_path = {}
        raw_files_by_path.update({relative / file: data for file, data in raw_files.items()})
        indexes = page_metadata[page].get('runtime_evidence_by_state')
        if not isinstance(indexes, dict) or page_metadata[page].get('page_id') != page:
            raise ValueError(f'invalid page metadata for {page}')
        verify_snapshot(indexes.get(name), page, name, evidence)
        names[page].add(name)
        for path, raw in raw_files_by_path.items():
            copied[path] = sha256(raw).hexdigest()
            if destination is not None:
                write(destination / path, raw)
    if len(builds) != 1 or any(
        set(meta['runtime_evidence_by_state']) != names[page]
        or meta.get('runtime_evidence') not in meta['runtime_evidence_by_state'].values()
        for page, meta in page_metadata.items()
    ):
        raise ValueError('source evidence does not share a single build and exact page/state coverage')
    return copied


def adopt(args):
    project = local_path(Path(os.path.abspath(args.project_root.expanduser())), '.')
    previous = local_path(Path(os.path.abspath(args.previous_project_root.expanduser())), '.')
    if not project.is_dir() or not previous.is_dir() or project == previous:
        raise ValueError('capture reuse requires distinct existing projects')
    job = job_path(previous, args.job)
    if job != previous / 'spec/execution/ios-runtime-jobs' / args.job:
        raise ValueError('original capture job must not be redirected')
    result_file = local_path(job, 'result.json')
    result_raw = result_file.read_bytes()
    result = json_object(result_raw)
    if (result.get('status'), result.get('exit_code')) != ('captured', 0):
        raise ValueError('capture reuse requires a fully captured original terminal receipt')
    original_inputs = local_path(job, 'inputs.json')
    raw_inputs = original_inputs.read_bytes()
    input_values = json_object(raw_inputs)
    previous_plan = local_path(previous, input_values['plan'])
    frozen_plan = local_path(job, 'capture-plan.json')
    original_output = local_path(job, 'states')
    original_manifest = local_path(original_output, 'capture-plan-manifest.json')
    inputs, manifest, manifest_raw = verified_job_result(job, result)
    if input_values != inputs or sha256(raw_inputs).hexdigest() != result['inputs_sha256']:
        raise ValueError('original job inputs changed during verification')
    if (sha256(frozen_plan.read_bytes()).hexdigest() != inputs['plan_sha256']
            or manifest.get('schema_version') != 1 or manifest.get('plan_path') != str(frozen_plan)
            or manifest.get('output_root') != str(original_output)):
        raise ValueError('original manifest does not match the frozen capture job')
    window = timestamp(manifest.get('started_at')), timestamp(result.get('finished_at'))
    if window[1] < window[0]:
        raise ValueError('original capture timestamps are out of order')

    config_path = local_path(project, '.migbot/config.json')
    config_raw = config_path.read_bytes()
    config = json_object(config_raw)
    if not isinstance(config.get('ios'), str) or not config['ios']:
        raise ValueError('capture reuse requires the same confirmed read-only iOS source')
    source = Path(os.path.abspath(project / config['ios']))
    source_hash = inputs.get('source_sha256')
    if (config.get('confirmed') is not True or config.get('source_platform', 'ios') != 'ios'
            or source.resolve(strict=True) != source or source != Path(inputs['source_root'])
            or project.is_relative_to(source) or previous.is_relative_to(source)
            or not isinstance(source_hash, str) or not re.fullmatch(r'[a-f0-9]{64}', source_hash)):
        raise ValueError('capture reuse requires the same confirmed read-only iOS source')
    xctest = local_path(source, args.xctest_test_source)
    if (inputs.get('configuration') != args.configuration or inputs.get('xctest_target') != args.xctest_target
            or xctest.relative_to(source).as_posix() != inputs.get('xctest_test_source')
            or not args.xctest_target.strip() or not xctest.is_file()):
        raise ValueError('Xcode configuration or XCTest inputs do not match the previous job')
    current_plan = local_path(project, args.plan.expanduser())
    current_raw = current_plan.read_bytes()
    plan = load_plan(current_plan)
    old_plan = load_plan(frozen_plan)
    if plan_contract(plan) != plan_contract(old_plan):
        raise ValueError('current iOS capture plan differs from the frozen plan')
    for field in ('source_root', 'device_id', 'bundle_id', 'scheme', 'configuration_id', 'scenario_id'):
        if not isinstance(inputs.get(field), str) or not inputs[field] or plan.get(field) != inputs[field]:
            raise ValueError(f'capture plan does not bind the original {field}')
    xcode_project = local_path(source, inputs['xcode_project'])
    if plan.get('project') != str(xcode_project) or not xcode_project.is_dir():
        raise ValueError('capture plan does not bind the original Xcode project')
    states = plan['states']
    totals = tuple(manifest.get(key) for key in ('state_count', 'captured_count', 'blocked_count'))
    if any(type(total) is not int for total in totals) or totals != (len(states), len(states), 0):
        raise ValueError('original capture does not cover the full ordered plan')
    rows = manifest.get('states')
    if not isinstance(rows, list) or len(rows) != len(states):
        raise ValueError('original capture does not cover the full ordered plan')
    handoff = local_path(project, HANDOFF)
    local_path(handoff.parent, '.capture-job.lock')
    manifest_sha = result['manifest_sha256']
    output = local_path(handoff.parent, f'reused-source-{manifest_sha}')
    adopted_rows = []
    for state, row in zip(states, rows):
        page, name = state['page_id'], state.get('state_id', 'normal')
        relative = Path(page) / 'states' / name
        if (not isinstance(row, dict) or (row.get('page_id'), row.get('state_id'), row.get('status'),
                                         row.get('exit_code'), row.get('output_dir')) !=
                (page, name, 'captured', 0, str(original_output / relative))
                or any(row.get(field) != state.get(field) for field in ('launch_mode', 'capture_mode'))):
            raise ValueError(f'original ordered capture state does not match {page}/{name}')
        adopted_rows.append({**{k: v for k, v in row.items() if k != 'log_path'}, 'output_dir': str(output / relative)})
    provenance = {
        'kind': 'reused_ios_capture', 'fresh_recapture': False, 'job': str(job),
        'captured_started_at': manifest['started_at'], 'captured_finished_at': result['finished_at'],
        'result_sha256': sha256(result_raw).hexdigest(), 'manifest_sha256': manifest_sha,
        'inputs_sha256': result['inputs_sha256'], 'source_sha256': inputs['source_sha256'],
        'original_plan_sha256': inputs['plan_sha256'], 'current_plan_sha256': sha256(current_raw).hexdigest(),
    }
    adopted = encode({**manifest, 'capture_origin': provenance, 'plan_path': str(current_plan),
                      'output_root': str(output), 'handoff_manifest': str(handoff), 'states': adopted_rows})

    def verify_inputs():
        if (config_path.read_bytes() != config_raw or current_plan.read_bytes() != current_raw
                or result_file.read_bytes() != result_raw or original_inputs.read_bytes() != raw_inputs
                or original_manifest.read_bytes() != manifest_raw
                or source_identity(source) != source_hash
                or any(sha256_file(path) != inputs['plan_sha256'] for path in (previous_plan, frozen_plan))):
            raise ValueError('capture or current plan changed during adoption')

    if args.dry_run:
        collect(original_output, plan, inputs, window)
        verify_inputs()
    else:
        with handoff_lock(project) as target, tempfile.TemporaryDirectory(dir=handoff.parent) as temporary:
            if target.exists() and target.read_bytes() != adopted:
                raise ValueError('another capture already owns the canonical handoff')
            stage = Path(temporary) / 'states'
            copied = collect(original_output, plan, inputs, window, None if output.exists() else stage)
            verify_inputs()
            if output.exists():
                validate_reuse_tree(output, copied)
                for path, expected in copied.items():
                    if sha256_file(local_path(output, path)) != expected:
                        raise ValueError(f'existing reusable source evidence differs: {path}')
            else:
                # Move a complete tree; retry after an interrupted publish verifies it in place.
                stage.rename(output)
            if not target.exists():
                write(target, adopted, overwrite=False)
    print(json.dumps({'status': 'REUSE_VERIFIED' if args.dry_run else 'SOURCE_CAPTURE_REUSED',
                      'state_count': len(states), 'handoff': str(handoff),
                      'capture_origin': provenance}, ensure_ascii=False))
    return 0
