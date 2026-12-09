#!/usr/bin/env python3
"""Run an approved iOS capture independently of static specification work."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from ios_evidence_protocol import source_identity


CAPTURE = Path(__file__).resolve().with_name('ios_runtime_capture_plan.py')
JOB_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
HANDOFF = 'spec/execution/ios-runtime-capture/capture-plan-manifest.json'


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()


def write(path, raw, *, overwrite=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
        if overwrite:
            temporary.replace(path)
        else:
            os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read(path):
    return json.loads(path.read_bytes())


def job_path(project, name):
    if not JOB_NAME.fullmatch(name):
        raise ValueError('invalid capture job name')
    base = project / 'spec/execution/ios-runtime-jobs'
    result = (base / name).resolve()
    if result.parent != base:
        raise ValueError('capture job must remain inside the project')
    return result


def reuse_job(job, inputs):
    """Recover the original handle or terminal receipt without spawning another worker."""
    stored = (job / 'inputs.json').read_bytes()
    frozen_plan = (job / 'capture-plan.json').read_bytes()
    if json.loads(stored) != inputs or sha256(frozen_plan).hexdigest() != inputs['plan_sha256']:
        raise ValueError('existing capture job has different frozen inputs')
    result = job / 'result.json'
    if result.is_file():
        receipt = read(result)
        if receipt.get('inputs_sha256') != sha256(stored).hexdigest():
            raise ValueError('existing capture result does not match frozen inputs')
        return {'job': str(job), 'reused': True, 'status': 'RESULT_AVAILABLE'}
    launch = job / 'launch.json'
    if not launch.is_file():
        raise ValueError('existing capture job has no durable launch or result receipt')
    return {**read(launch), 'reused': True, 'status': 'EXISTING_LAUNCH'}


def check_source(inputs):
    expected = inputs.get('source_sha256')
    if expected is not None:
        root = inputs.get('source_root')
        if not isinstance(root, str) or not root or source_identity(root) != expected:
            raise ValueError('iOS capture source bytes changed from the frozen job')


def verified_job_result(job, receipt):
    raw_inputs = (job / 'inputs.json').read_bytes()
    inputs = json.loads(raw_inputs)
    if (not isinstance(inputs, dict) or sha256(raw_inputs).hexdigest() != receipt['inputs_sha256']
            or not isinstance(inputs.get('plan'), str)
            or sha256(Path(inputs['plan']).read_bytes()).hexdigest() != inputs['plan_sha256']):
        raise ValueError('capture plan changed before handoff')
    check_source(inputs)
    raw_manifest = (job / 'states/capture-plan-manifest.json').read_bytes()
    if sha256(raw_manifest).hexdigest() != receipt['manifest_sha256']:
        raise ValueError('capture manifest changed before handoff')
    manifest = json.loads(raw_manifest)
    if not isinstance(manifest, dict) or manifest.get('status') != receipt['status']:
        raise ValueError('capture manifest status differs from terminal receipt')
    return inputs, manifest, raw_manifest


@contextmanager
def handoff_lock(project):
    import fcntl

    target = (project / HANDOFF).resolve()
    if project not in target.parents:
        raise ValueError('capture handoff must remain inside the project')
    target.parent.mkdir(parents=True, exist_ok=True)
    with (target.parent / '.capture-job.lock').open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield target


def retry_plan(args):
    from ios_runtime_capture_plan import load_plan

    project = args.project_root.resolve(strict=True)
    job = job_path(project, args.job)
    frozen_plan = job / 'capture-plan.json'
    output_root = job / 'states'
    result = job / 'result.json'
    if not result.is_file():
        raise ValueError('retry-plan requires a terminal partial capture receipt; use join to check the job')
    files = (result, frozen_plan, job / 'inputs.json', output_root / 'capture-plan-manifest.json')
    if job.name != args.job or any(path != path.resolve() for path in files):
        raise ValueError('frozen capture job paths must not be redirected')
    receipt = read(result)
    if not isinstance(receipt, dict) or (receipt.get('status'), receipt.get('exit_code')) != ('partial', 2):
        raise ValueError('retry-plan requires a terminal partial capture')
    inputs, manifest, _ = verified_job_result(job, receipt)
    source = inputs.get('source_sha256')
    if not isinstance(source, str) or not re.fullmatch(r'[0-9a-f]{64}', source):
        raise ValueError('partial capture job has no frozen iOS source fingerprint')
    if (manifest.get('schema_version') != 1 or manifest.get('plan_path') != str(frozen_plan)
            or manifest.get('output_root') != str(output_root)
            or sha256(frozen_plan.read_bytes()).hexdigest() != inputs['plan_sha256']):
        raise ValueError('partial runtime capture does not match the frozen job receipt')
    original_plan = Path(inputs['plan'])
    if project not in original_plan.parents or original_plan.resolve() != original_plan:
        raise ValueError('original capture plan must remain a project-local file')
    plan = load_plan(frozen_plan)
    rows = manifest.get('states')
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('invalid partial capture manifest states')
    planned = [(state['page_id'], state.get('state_id', 'normal')) for state in plan['states']]
    observed = [(row.get('page_id'), row.get('state_id', 'normal')) for row in rows]
    statuses = [row.get('status') for row in rows]
    counts = (len(rows), statuses.count('captured'), statuses.count('blocked'))
    totals = tuple(manifest.get(key) for key in ('state_count', 'captured_count', 'blocked_count'))
    if (planned != observed or any(type(total) is not int for total in totals)
            or counts != totals or counts[1] + counts[2] != counts[0] or not counts[2]):
        raise ValueError('partial runtime capture changed the frozen state coverage')
    plan['states'] = [state for state, status in zip(plan['states'], statuses) if status == 'blocked']
    raw = encode(plan)
    if args.out is None:
        sys.stdout.write(raw.decode())
        return 0
    requested = project / args.out.expanduser()
    output = Path(os.path.abspath(requested))
    if (output != requested.resolve() or project not in output.parents
            or output.is_relative_to(Path(inputs['source_root']))
            or output.is_relative_to(job.parent) or output == project / HANDOFF):
        raise ValueError('retry plan output must be a new project-local file outside capture job and handoff paths')
    write(output, raw, overwrite=False)
    print(json.dumps({'status': 'retry_plan_written', 'plan_path': str(output),
                      'state_count': counts[2]}, ensure_ascii=False))
    return 0


def start(args):
    project = args.project_root.resolve(strict=True)
    job = job_path(project, args.job)
    source_root = args.source_root.resolve(strict=True)
    if project == source_root or source_root in project.parents:
        raise ValueError('capture output project must be outside the read-only iOS source')
    plan = (project / args.plan).resolve(strict=True)
    xcode_project = (source_root / args.xcode_project).resolve(strict=True)
    test_source = (source_root / args.xctest_test_source).resolve(strict=True)
    if project not in plan.parents or any(source_root not in p.parents for p in (xcode_project, test_source)):
        raise ValueError('expected a project-local plan and Xcode project under the selected iOS source')
    if args.batch_size < 1 or args.capture_timeout < 1 or not args.device_id.strip():
        raise ValueError('invalid device, batch size or capture timeout')
    raw = plan.read_bytes()
    inputs = {
        'plan': str(plan), 'plan_sha256': sha256(raw).hexdigest(), 'device_id': args.device_id, 'bundle_id': args.bundle_id,
        'source_root': str(source_root), 'source_sha256': source_identity(source_root),
        'xcode_project': str(xcode_project), 'scheme': args.scheme,
        'configuration': args.configuration, 'configuration_id': args.configuration_id,
        'scenario_id': args.scenario_id, 'batch_size': args.batch_size, 'capture_timeout': args.capture_timeout,
        'xctest_target': args.xctest_target, 'xctest_test_source': str(test_source.relative_to(source_root)),
        'capture_script_sha256': sha256(CAPTURE.read_bytes()).hexdigest(),
    }
    encoded = encode(inputs)
    try:
        job.mkdir(parents=True)
    except FileExistsError:
        if not args.reuse_existing:
            raise
        print(json.dumps(reuse_job(job, inputs), ensure_ascii=False))
        return 0
    frozen_plan = job / 'capture-plan.json'
    write(frozen_plan, raw)
    write(job / 'inputs.json', encoded)
    with (job / 'worker.log').open('wb') as log:
        process = subprocess.Popen(
            [sys.executable, '-B', str(Path(__file__).resolve()), '_worker', str(job), sha256(encoded).hexdigest()],
            cwd=job, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
        )
    launch = {'job': str(job), 'pid': process.pid, 'launched_at': utc_now()}
    write(job / 'launch.json', encode(launch))
    print(json.dumps(launch))
    return 0


def worker(job, expected_digest):
    import fcntl

    raw = (job / 'inputs.json').read_bytes()
    if sha256(raw).hexdigest() != expected_digest:
        raise ValueError('capture job inputs changed before launch')
    inputs = json.loads(raw)
    frozen_plan = job / 'capture-plan.json'
    if (sha256(frozen_plan.read_bytes()).hexdigest() != inputs['plan_sha256']
            or sha256(CAPTURE.read_bytes()).hexdigest() != inputs['capture_script_sha256']):
        raise ValueError('frozen capture plan or capture tool changed')
    write(job / 'running.json', encode({'started_at': utc_now(), 'pid': os.getpid()}))
    lock_root = Path(tempfile.gettempdir()) / f'i2h-device-locks-{os.getuid()}'
    lock_root.mkdir(mode=0o700, exist_ok=True)
    lock = lock_root / (sha256(inputs['device_id'].encode()).hexdigest() + '.lock')
    started = time.monotonic()
    receipt = {'status': 'ERROR', 'exit_code': 2}
    try:
        check_source(inputs)
        with lock.open('a') as stream, tempfile.TemporaryDirectory(prefix='i2h-capture-derived-') as derived:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            work_project = job / 'capture-project'
            work_project.mkdir()
            command = [
                sys.executable, '-B', str(CAPTURE), '--project-root', str(work_project),
                '--plan', str(frozen_plan), '--output-root', str(job / 'states'),
                '--project', inputs['xcode_project'], '--source-root', inputs['source_root'],
                '--scheme', inputs['scheme'], '--bundle-id', inputs['bundle_id'],
                '--device-id', inputs['device_id'], '--configuration', inputs['configuration'],
                '--configuration-id', inputs['configuration_id'], '--scenario-id', inputs['scenario_id'],
                '--xctest-batch-size', str(inputs['batch_size']), '--timeout', str(inputs['capture_timeout']),
                '--derived-data', derived, '--xctest-target', inputs['xctest_target'],
                '--xctest-test-source', inputs['xctest_test_source'],
            ]
            if inputs.get('source_sha256'):
                command.extend(['--expected-source-sha256', inputs['source_sha256']])
            completed = subprocess.run(command, cwd=job, check=False)
            check_source(inputs)
            manifest = job / 'states/capture-plan-manifest.json'
            if manifest.is_file():
                status = read(manifest).get('status')
                if (completed.returncode, status) in {(0, 'captured'), (2, 'partial')}:
                    receipt = {'status': status, 'exit_code': completed.returncode,
                               'manifest_sha256': sha256(manifest.read_bytes()).hexdigest()}
            if 'manifest_sha256' not in receipt:
                receipt['issue'] = f'capture exited {completed.returncode} without a valid manifest'
    except BlockingIOError:
        receipt['issue'] = 'this simulator already has an active i2h capture job'
    except (OSError, ValueError, KeyError) as error:
        receipt['issue'] = str(error)
    receipt.update(finished_at=utc_now(), elapsed_seconds=round(time.monotonic() - started, 3),
                   inputs_sha256=expected_digest)
    write(job / 'result.json', encode(receipt))
    return receipt['exit_code']


def join(args):
    project = args.project_root.resolve(strict=True)
    job = job_path(project, args.job)
    result = job / 'result.json'
    if args.timeout < 0:
        raise ValueError('join timeout must be nonnegative')
    deadline = time.monotonic() + args.timeout
    liveness = 'observed'
    while not result.is_file():
        try:
            launch = read(job / 'launch.json')
        except FileNotFoundError:
            if result.is_file():
                break
            raise
        try:
            os.kill(launch['pid'], 0)
        except PermissionError:
            # A restricted caller can consume the durable receipt without process inspection.
            liveness = 'unobservable'
        except ProcessLookupError:
            if result.is_file():
                break
            raise ValueError('capture process ended before writing a terminal receipt')
        if time.monotonic() >= deadline:
            print(json.dumps({'status': 'RUNNING' if liveness == 'observed' else 'AWAITING_RECEIPT',
                              'process_liveness': liveness, **launch}))
            return 124
        time.sleep(0.25)
    receipt = read(result)
    if args.publish and receipt['status'] in {'captured', 'partial'}:
        _, _, raw_manifest = verified_job_result(job, receipt)
        with handoff_lock(project) as target:
            if target.is_file() and target.read_bytes() != raw_manifest:
                raise ValueError('another capture already owns the canonical handoff')
            write(target, raw_manifest)
    print(json.dumps(receipt, ensure_ascii=False))
    return receipt['exit_code']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    launch = modes.add_parser('start')
    wait = modes.add_parser('join')
    retry = modes.add_parser('retry-plan', help='derive a missing-state plan from a frozen partial job')
    reuse = modes.add_parser('adopt', help='reuse a completed iOS capture in an equivalent local project')
    for command in (launch, wait, retry, reuse):
        command.add_argument('--project-root', type=Path, default=Path.cwd())
        command.add_argument('--job', required=True)
    reuse.add_argument('--previous-project-root', type=Path, required=True)
    reuse.add_argument('--plan', type=Path, required=True)
    reuse.add_argument('--configuration', default='Debug')
    reuse.add_argument('--xctest-target', required=True)
    reuse.add_argument('--xctest-test-source', required=True, type=Path)
    reuse.add_argument('--dry-run', action='store_true', help='verify evidence without writing a handoff')
    launch.add_argument('--plan', required=True, type=Path)
    launch.add_argument('--source-root', required=True, type=Path)
    launch.add_argument('--xcode-project', required=True, type=Path)
    launch.add_argument('--scheme', required=True)
    launch.add_argument('--device-id', required=True)
    launch.add_argument('--bundle-id', required=True)
    launch.add_argument('--configuration', default='Debug')
    launch.add_argument('--configuration-id', required=True)
    launch.add_argument('--scenario-id', required=True)
    launch.add_argument('--batch-size', type=int, default=6)
    launch.add_argument('--capture-timeout', type=int, default=600)
    launch.add_argument('--xctest-target', required=True)
    launch.add_argument('--xctest-test-source', required=True)
    launch.add_argument('--reuse-existing', action='store_true',
                        help='reuse the existing job only when all frozen inputs match')
    wait.add_argument('--timeout', type=int, default=600)
    wait.add_argument('--publish', action='store_true')
    retry.add_argument('--out', type=Path, help='new project-local plan path; default: print plan to stdout')
    child = modes.add_parser('_worker', help=argparse.SUPPRESS)
    child.add_argument('path', type=Path)
    child.add_argument('sha256')
    args = parser.parse_args()
    try:
        if args.mode == '_worker':
            return worker(args.path, args.sha256)
        if args.mode == 'start':
            return start(args)
        if args.mode == 'retry-plan':
            return retry_plan(args)
        if args.mode == 'adopt':
            from ios_capture_reuse import adopt

            return adopt(args)
        return join(args)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f'iOS capture job: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
