"""Collect a draft native Hypium binding on an explicitly selected clean emulator."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
from shutil import copyfile
import subprocess
import tempfile
from time import monotonic_ns
from uuid import uuid4
from zipfile import BadZipFile

import acceptance_plan as plan_tools
from native_app_transition import _verify_installation
from native_file_evidence import NAME, _artifact_path, _require
from native_isolated_hypium import (
    CONTRACT, _package, _signature, check_clean_emulator, check_install_output,
    check_installed_bundle, evaluate, isolated_target, test_command,
)


RUN_ROOT = Path('spec/execution/native-isolated-hypium')
HOST_HANDOFF = 'spec/verify/host-installation.json'


def _json(path, value):
    raw = (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()
    path.write_bytes(raw)
    return raw


def _stamp(path, base):
    return {'path': path.relative_to(base).as_posix(), 'sha256': plan_tools.hash_package(path)}


def _approved(root, ac):
    path = _artifact_path(root, plan_tools.DEFAULT_PLAN)
    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    plan = json.loads(raw)
    _require(plan.get('schema_version') == 3 and plan_tools.approved_plan(root, path, digest),
             'isolated Hypium needs a current approved schema-3 Plan')
    requirements = plan_tools.current_requirements(root)
    plan_tools.validate_sealed_plan(plan, requirements)
    plan_tools.require_scenario_scope(plan, plan_tools.configured_scenario_scope(root))
    entry = next((row for row in plan['criteria'] if row['requirement_id'] == ac), None)
    _require(entry is not None and entry['scenario'] is None and 'hypium' not in entry,
             'select a current standalone AC without UI or primary Hypium bindings')
    return plan, requirements, entry, digest


def _main_package(root):
    handoff = plan_tools.read(_artifact_path(root, HOST_HANDOFF))
    host, identity = _verify_installation(root, handoff)
    build = json.loads(host._read(root, handoff['build_receipt']))
    return _artifact_path(root, build['hap_path']), identity


@contextmanager
def _exclusive_target(device):
    import fcntl

    lock = Path(tempfile.gettempdir()) / f'i2h-isolated-hypium-{os.getuid()}-{device.rsplit(":", 1)[1]}.lock'
    with os.fdopen(os.open(lock, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'wb') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('another isolated Hypium collection owns this target') from exc
        yield


def _sdk_signature(directory, label, path, package, metadata, java, signer):
    bundle, version, module = metadata
    before = plan_tools.hash_package(path)
    with tempfile.TemporaryDirectory(prefix='sdk-', dir=directory) as temporary:
        chain, profile = (Path(temporary) / name for name in ('chain.cer', 'profile.p7b'))
        argv = [str(java), '-jar', str(signer), 'verify-app', '-inFile', str(path),
                '-outCertChain', str(chain), '-outProfile', str(profile)]
        result = subprocess.run(argv, capture_output=True, timeout=25)
        log = directory / f'{label}-signature.log'
        log.write_bytes(result.stdout)
        if result.stderr:
            (directory / f'{label}-signature.stderr').write_bytes(result.stderr)
        _require(result.returncode == 0 and chain.is_file() and profile.is_file(), f'{label} SDK signature verification failed')
        receipt = {'input': {'path': str(path), 'sha256': before}, 'verify_app_argv': argv,
                   'before_sha256': before, 'after_sha256': plan_tools.hash_package(path),
                   'bundle': bundle, 'version_code': version, 'module': module, 'exit_code': result.returncode,
                   'log': _stamp(log, directory), 'chain_sha256': plan_tools.hash_package(chain),
                   'profile_sha256': plan_tools.hash_package(profile)}
    return receipt, _signature(directory, receipt, package, metadata)


def _command(directory, hdc, device, records, journal, name, args, timeout=25):
    argv = [str(hdc), '-t', device, *args]
    start = monotonic_ns()
    failure = None
    try:
        result = subprocess.run(argv, capture_output=True, timeout=timeout)
        output, err, status = result.stdout, result.stderr, result.returncode
    except subprocess.TimeoutExpired as exc:
        output, err, status, failure = exc.stdout or b'', exc.stderr or b'', None, exc
    end = monotonic_ns()
    log = directory / name
    log.write_bytes(output)
    if err:
        (directory / (name + '.stderr')).write_bytes(err)
    records.append({'argv': argv, 'exit_code': status, 'stdout': _stamp(log, directory),
                    'stderr_sha256': sha256(err).hexdigest(), 'before_ns': start, 'after_ns': end})
    _json(directory / journal, records)
    if failure is not None:
        raise ValueError(f'{name}: HDC command timed out') from failure
    _require(status == 0 and not err, f'{name}: HDC command failed (exit {status})')
    return output.decode('utf-8')


def _run_device(directory, hdc, device, main, companion, metadata, test, timeout):
    bundle, version, module, test_module = metadata
    commands, cleanup = [], []

    def send(name, *args, deadline=25):
        return _command(directory, hdc, device, commands, 'invocations.json', name, args, deadline)

    api = send('api.log', 'shell', 'param get const.ohos.apiversion')
    _require(re.fullmatch(r'[1-9][0-9]*', api.strip()), 'isolated Hypium could not read the emulator API')
    inventory = send('preinstall-bundles.log', 'shell', 'bm dump -a')
    check_clean_emulator(inventory, bundle)
    check_install_output(send('app-install.log', 'install', '-r', str(main)), str(main))
    try:
        check_install_output(send('test-install.log', 'install', '-r', str(companion)), str(companion))
        check_installed_bundle(send('installed-bundle.log', 'shell', f'bm dump -n {bundle}'),
                               bundle, version, module, test_module)
        argv = [*test_command(bundle, test_module, test), str(timeout * 1000)]
        return send('hypium.log', 'shell', shlex.join(argv), deadline=timeout + 20)
    finally:
        try:
            stopped = send('app-stop.log', 'shell', f'aa force-stop {bundle}')
            _require(stopped.strip().rstrip('.') == 'force stop process successfully', 'isolated app stop failed')
        finally:
            response = _command(directory, hdc, device, cleanup, 'cleanup.json', 'uninstall.log', ('uninstall', bundle))
            _require(re.search(r'msg:uninstall bundle successfully\.[ \t\r]*$', response, re.M),
                     'isolated package uninstall did not report success')
            clean = _command(directory, hdc, device, cleanup, 'cleanup.json', 'post-cleanup-bundles.log',
                             ('shell', 'bm dump -a'))
            check_clean_emulator(clean, bundle)


def collect(args):
    root = args.project_root.resolve(strict=True)
    test = {'suite': args.suite, 'test': args.case}
    _require(all(NAME.fullmatch(value) for value in test.values()) and args.timeout > 0,
             'use one exact Hypium suite/case and a positive timeout')
    approved = _approved(root, args.requirement)
    installation = _main_package(root)
    _, identity = installation
    _require(isolated_target(args.device, identity['device']), 'select a dedicated loopback emulator distinct from the primary device')
    deveco = args.deveco_root.resolve(strict=True)
    tools = deveco / 'sdk/default/openharmony/toolchains'
    hdc, signer, java = (path.resolve(strict=True) for path in (
        tools / 'hdc', tools / 'lib/hap-sign-tool.jar', deveco / 'jbr/Contents/Home/bin/java'))
    source_test = args.test_hap.resolve(strict=True)

    with _exclusive_target(args.device):
        evidence_root = root / RUN_ROOT
        _require(not any(part.is_symlink() for part in (evidence_root, *evidence_root.parents)
                         if part != root and part.is_relative_to(root)), 'isolated Hypium output path uses a symbolic link')
        directory = evidence_root / str(uuid4())
        directory.mkdir(parents=True, mode=0o700)
        marker = directory / '.partial'
        marker.write_text('Collection incomplete. No approval or positive binding has been written.\n')
        try:
            result = _collect_run(root, directory, source_test, approved, installation, (hdc, java, signer), args, test)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, BadZipFile,
                subprocess.SubprocessError) as exc:
            _json(directory / 'failure.json', {'status': 'INCOMPLETE', 'reason': str(exc)})
            raise ValueError(f'{directory}: {exc}') from exc
        marker.unlink()
        return result


def _collect_run(root, directory, source_test, approved, installation, sdk, args, test):
    plan, requirements, entry, approved_sha = approved
    app, identity = installation
    hdc, java, signer = sdk
    device = args.device
    main, companion = (directory / name for name in ('main.hap', 'companion.hap'))
    copyfile(app, main)
    copyfile(source_test, companion)
    package = {'archive': _stamp(main, root), 'original_path': str(main)}
    test_package = {'archive': _stamp(companion, directory), 'original_path': str(companion)}
    bundle, version, main_module = app_metadata = _package(root, package)
    test_bundle, test_version, test_module = test_metadata = _package(directory, test_package)
    _require(package['archive']['sha256'] == identity['hap_sha256']
             and (bundle, version) == (identity['bundle'], identity['version_code']) == (test_bundle, test_version)
             and test_module != main_module and test_module.endswith('_test'), 'selected packages do not match the verified app')
    app_signature, app_chain = _sdk_signature(directory, 'app', main, package, app_metadata, java, signer)
    test_signature, test_chain = _sdk_signature(directory, 'test', companion, test_package, test_metadata, java, signer)
    _json(directory / 'sdk-verified.json', {'app': app_signature, 'companion': test_signature})
    _require(app_chain == test_chain, 'selected packages have different SDK signing chains or profiles')
    _run_device(directory, hdc, device, main, companion, (bundle, version, main_module, test_module), test, args.timeout)
    log = _stamp(directory / 'hypium.log', directory)
    _json(directory / 'native-results.json', {'app_hap_sha256': identity['hap_sha256'],
          'test_hap_sha256': test_package['archive']['sha256'], 'device': device, 'exit_code': 0, 'log_sha256': log['sha256']})
    envelope = {'contract': CONTRACT, 'criterion_sha256': entry['criterion_sha256'], 'primary_device': identity['device'],
                'collection_device': device, 'test': test, 'app': package, 'companion': test_package,
                'commands': _stamp(directory / 'invocations.json', directory),
                'signatures': _stamp(directory / 'sdk-verified.json', directory),
                'run': _stamp(directory / 'native-results.json', directory)}
    _, _, current_entry, current_sha = _approved(root, entry['requirement_id'])
    _require(approved_sha == current_sha and current_entry == entry and _main_package(root) == (app, identity),
             'approved Plan or verified main installation changed during collection')

    proposed = directory / 'evidence.json'
    pending = directory / 'evidence.pending'
    raw = _json(pending, envelope)
    binding = {'path': proposed.relative_to(root).as_posix(), 'sha256': sha256(raw).hexdigest()}
    evaluate(root, identity['hap_sha256'], identity['device'], entry, envelope, binding)
    draft = plan_tools.draft_from_sealed(plan)
    ac = entry['requirement_id']
    draft['bindings'] = [row for row in draft['bindings'] if row['requirement_id'] != ac]
    draft['bindings'].append({'requirement_id': ac, 'native_host': binding})
    plan_tools.seal(requirements, draft)
    _json(directory / 'acceptance-draft.json', draft)
    pending.replace(proposed)
    return {'status': 'DRAFT', 'requirement_id': ac, 'device': device, 'native_host': binding,
            'draft': str(directory / 'acceptance-draft.json')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, default=Path.cwd())
    parser.add_argument('--requirement', required=True)
    parser.add_argument('--suite', required=True)
    parser.add_argument('--case', required=True)
    parser.add_argument('--device', required=True)
    parser.add_argument('--test-hap', type=Path, required=True)
    parser.add_argument('--deveco-root', type=Path, required=True, help='DevEco Studio.app/Contents')
    parser.add_argument('--timeout', type=int, default=60, help='Hypium case timeout in seconds')
    args = parser.parse_args()
    try:
        result = collect(args)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, ImportError, BadZipFile) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
