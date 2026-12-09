"""Produce and replay source-bound host installation evidence."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory, gettempdir, mkdtemp
from zipfile import BadZipFile, ZipFile

from .ios_ui_dispatch import atomic_write, checked_artifact, json_bytes, locked
from .ios_ui_delivery_gate import _project_file
from .stage1_contract import digest, source_digest

HANDOFF = 'spec/verify/host-installation.json'
VERIFY_REPORTS = ('spec/verify-report.md', 'spec/verify/verify-report.md', 'spec/verify/report.md')
SIGN_SUCCESS = re.compile(r'\bverify-app success\s*$', re.MULTILINE)
INSTALL_SUCCESS = re.compile(r'\bmsg:install bundle successfully\.\s*$', re.MULTILINE)
INSTALL_REJECTION = re.compile(r'\bmsg:[ \t]*error:[^\r\n]*', re.IGNORECASE)
NATIVE_CODE = re.compile(r'\bcode:[ \t]*(\d+)\b', re.IGNORECASE)
PERMISSION_NAME = re.compile(r'\bPermissionName:[ \t]*([\w.]+)\b', re.IGNORECASE)
HDC_FAILURE = re.compile(r'^\s*\[Fail\](?:\[(E\d+)\])?', re.MULTILINE)


class InstallFailure(ValueError):
    """HDC did not establish installation and produced a diagnostic receipt."""

    def __init__(self, receipt, diagnostic):
        self.receipt = receipt
        self.diagnostic = diagnostic
        details = ' '.join(diagnostic[k] for k in ('reason', 'code', 'permission') if k in diagnostic)
        super().__init__(f'{details}; see {receipt["path"]}')


def diagnose_install(log: str, exit_code: int | None) -> dict:
    """Read HDC's install result, including failures reported with exit code zero."""
    result = {'hdc_exit_code': exit_code}
    if rejection := INSTALL_REJECTION.search(log):
        text = rejection[0]
        reason = 'hdc_install_rejected'
        if code := NATIVE_CODE.search(text):
            result['code'] = code[1]
        if permission := PERMISSION_NAME.search(text):
            result['permission'] = permission[1]
            reason = 'hdc_install_permission_denied'
        return {**result, 'status': 'FAIL', 'reason': reason}
    if failure := HDC_FAILURE.search(log):
        code = failure[1]
        if code:
            result['code'] = code
        reason = 'hdc_device_unavailable' if code == 'E001005' else 'hdc_command_failed'
        return {**result, 'status': 'BLOCKED', 'reason': reason}
    if exit_code == 0 and INSTALL_SUCCESS.search(log):
        return {**result, 'status': 'PASS', 'reason': 'hdc_install_succeeded'}
    reason = 'hdc_command_failed' if exit_code not in (0, None) else 'hdc_install_unconfirmed'
    return {**result, 'status': 'BLOCKED', 'reason': reason}


def _reference(root, path):
    return {'path': path.relative_to(root).as_posix(), 'sha256': digest(path)}


def _read(root, ref):
    return checked_artifact(_project_file(root, ref['path']), ref['sha256'])


def _identity(hap):
    try:
        with ZipFile(hap) as package:
            module, = (item for item in package.infolist() if item.filename == 'module.json')
            metadata = json.loads(package.read(module))
            if not isinstance(metadata, dict) or not isinstance(metadata.get('app'), dict):
                raise ValueError('HAP app identity must be an object')
            app = metadata['app']
            bundle, version = app['bundleName'], app['versionCode']
    except (BadZipFile, ValueError, KeyError, NotImplementedError) as exc:
        raise ValueError('HAP module metadata is invalid') from exc
    if not isinstance(bundle, str) or not re.fullmatch(r'[\w]+(?:\.[\w]+)+', bundle):
        raise ValueError('invalid HAP bundle name')
    if type(version) is not int or version < 1:
        raise ValueError('invalid HAP version code')
    return bundle, version


def _observed_identity(raw, bundle, version):
    prefix, separator, body = raw.strip().partition(':')
    if prefix.strip() != bundle or not separator:
        raise ValueError('device bundle query did not confirm the selected application')
    observed = json.loads(body)
    if not isinstance(observed, dict):
        raise ValueError('device bundle query must contain a JSON object')
    if (observed.get('bundleName', observed.get('name')) != bundle or type(observed.get('versionCode')) is not int
            or observed['versionCode'] != version):
        raise ValueError('device bundle or version differs from the signed HAP')


def _capture(root, command, timeout):
    return subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=timeout, check=False)


def _run(root, command, timeout, log):
    result = _capture(root, command, timeout)
    atomic_write(log, result.stdout)
    if result.returncode:
        raise ValueError(f'host command exited {result.returncode}; see {log.name}')
    return result.stdout.decode(errors='replace')


def _attempt_install(root, command, timeout, log):
    try:
        result = _capture(root, command, timeout)
    except subprocess.TimeoutExpired as exc:
        atomic_write(log, exc.output or b'')
        return {'status': 'BLOCKED', 'reason': 'hdc_install_timeout', 'hdc_exit_code': None}
    except OSError:
        atomic_write(log, b'')
        return {'status': 'BLOCKED', 'reason': 'hdc_command_unavailable', 'hdc_exit_code': None}
    atomic_write(log, result.stdout)
    return diagnose_install(result.stdout.decode(errors='replace'), result.returncode)


def publish(root, args, build, initial_hap_stamp):
    """Run on the authorized host after a source-stable Hvigor build."""
    scope = _project_file(root, str(args.scope))
    hap = _project_file(root, str(args.signed_hap))
    source = build['source_sha256']
    if not hap.is_file() or hap.suffix != '.hap' or hap_stamp(hap) == initial_hap_stamp:
        raise ValueError('build did not produce a fresh HAP at the selected output')
    if json.loads(scope.read_bytes()).get('source_sha256') != source:
        raise ValueError('visual scope is bound to different source')
    scope_ref = _reference(root, scope)
    hap_ref = _reference(root, hap)
    bundle, version = _identity(hap)
    if bundle != args.bundle or not re.fullmatch(r'[\w.:-]+', args.device) or args.device.startswith('-'):
        raise ValueError('HAP or device differs from the selected installation')
    build_log = _project_file(root, build['log']['path'])
    build_ref = {'path': build_log.relative_to(root).as_posix(), 'sha256': build['log']['sha256']}
    _read(root, build_ref)

    out = (root / 'spec/execution/host-verify').resolve()
    if not out.is_relative_to(root / 'spec/execution'):
        raise ValueError('host Verify evidence must stay inside spec/execution')
    out.mkdir(parents=True, exist_ok=True)
    run = Path(mkdtemp(prefix='installation-', dir=out))
    sign_log = run / 'signature.log'
    with TemporaryDirectory(dir=run) as temporary:
        cert, profile = Path(temporary) / 'chain.cer', Path(temporary) / 'profile.p7b'
        signed = _run(root, [args.java, '-jar', args.sign_tool, 'verify-app', '-inFile', str(hap),
                             '-outCertChain', str(cert), '-outProfile', str(profile)], args.timeout, sign_log)
        if not SIGN_SUCCESS.search(signed) or not cert.is_file() or not profile.is_file():
            raise ValueError('SDK signature verifier did not confirm the HAP')

    def recheck():
        if source_digest(root) != source:
            raise ValueError('production source changed during host handoff')
        _read(root, hap_ref)
        _read(root, scope_ref)

    device_key = sha256(args.device.encode()).hexdigest()
    with locked(Path(gettempdir()) / 'i2h-harmony-install-locks' / device_key):
        recheck()
        handoff_path = _project_file(root, HANDOFF)
        handoff_path.parent.mkdir(parents=True, exist_ok=True)
        handoff_path.unlink(missing_ok=True)
        hdc = [args.hdc, '-t', args.device]
        install_log = run / 'install.log'
        install_result = _attempt_install(root, [*hdc, 'install', '-r', str(hap)], args.timeout, install_log)
        if install_result['status'] != 'PASS':
            failure_path = run / 'install-failure.json'
            failure = {
                'schema_version': 1, 'kind': 'host-install-failure',
                'scope': scope_ref, 'source_sha256': source, 'hap': hap_ref,
                'device_id': args.device, 'bundle': bundle, 'version_code': version,
                'build_log': build_ref, 'signature_log': _reference(root, sign_log),
                'install_log': _reference(root, install_log), **install_result,
            }
            atomic_write(failure_path, json_bytes(failure))
            raise InstallFailure(_reference(root, failure_path), install_result)
        identity_log = run / 'bundle.log'
        _observed_identity(_run(root, [*hdc, 'shell', 'bm', 'dump', '-n', bundle],
                                args.timeout, identity_log), bundle, version)
        recheck()

        common = {'schema_version': 1, 'status': 'PASS', 'scope_sha256': scope_ref['sha256'],
                  'source_sha256': source, 'hap_path': hap_ref['path'], 'hap_sha256': hap_ref['sha256']}
        build_path = run / 'build.json'
        install_path = run / 'install.json'
        atomic_write(build_path, json_bytes({**common, 'kind': 'build', 'build_log': build_ref,
                                            'signature_log': _reference(root, sign_log)}))
        atomic_write(install_path, json_bytes({**common, 'kind': 'install', 'device_id': args.device,
            'bundle': bundle, 'version_code': version, 'install_log': _reference(root, install_log),
            'identity_log': _reference(root, identity_log)}))
        handoff = {'schema_version': 1, 'scope': scope_ref, 'build_receipt': _reference(root, build_path),
                   'install_receipt': _reference(root, install_path)}
        validate(root, handoff)
        atomic_write(handoff_path, json_bytes(handoff))
        return handoff


def hap_stamp(path):
    if not path.is_file():
        return None
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, digest(path)


def validate(root, handoff):
    """Read-only replay for Verify, preserving the existing Stage-1 receipt shape."""
    if handoff.get('schema_version') != 1:
        raise ValueError('unsupported host Verify handoff')
    scope = json.loads(_read(root, handoff['scope']))
    source = source_digest(root)
    if scope.get('source_sha256') != source:
        raise ValueError('host Verify handoff is stale for current source')
    build, install = (json.loads(_read(root, handoff[key])) for key in ('build_receipt', 'install_receipt'))
    for kind, receipt in (('build', build), ('install', install)):
        expected = (kind, 'PASS', source, handoff['scope']['sha256'])
        if tuple(receipt.get(k) for k in ('kind', 'status', 'source_sha256', 'scope_sha256')) != expected:
            raise ValueError(f'{kind} receipt does not match the host Verify handoff')
    return validate_installation_artifacts(root, build, install)


def validate_installation_artifacts(root, build, install, *, approved_bundle=None):
    """Replay the existing verified host build, install and device package evidence."""
    if any(build[key] != install[key] for key in ('hap_path', 'hap_sha256')):
        raise ValueError('build and installation refer to different HAPs')
    hap = _project_file(root, build['hap_path'])
    checked_artifact(hap, build['hap_sha256'])
    bundle, version = _identity(hap)
    if ((install.get('bundle'), install.get('version_code')) != (bundle, version)
            or type(install.get('version_code')) is not int or not install.get('device_id')):
        raise ValueError('installation does not match the HAP identity')
    if approved_bundle is not None and approved_bundle != bundle:
        raise ValueError('approved predicate bundle differs from installed HAP bundle')
    from host_build_checkpoint import diagnose
    if diagnose(_read(root, build['build_log']).decode(errors='replace'), 0)['status'] != 'PASS':
        raise ValueError('host build log does not confirm successful compilation')
    if not SIGN_SUCCESS.search(_read(root, build['signature_log']).decode(errors='replace')):
        raise ValueError('host signature log does not confirm verification')
    install_output = _read(root, install['install_log']).decode(errors='replace')
    if diagnose_install(install_output, 0)['status'] != 'PASS':
        raise ValueError('host install log does not confirm installation')
    _observed_identity(_read(root, install['identity_log']).decode(errors='replace'), bundle, version)
    return {'hap_sha256': build['hap_sha256'].removeprefix('sha256:'), 'device': install['device_id'],
            'bundle': bundle, 'version_code': version}


def bind_verify_report(root, report):
    path = _project_file(root, str(report))
    active = next((root / name for name in VERIFY_REPORTS if (root / name).is_file()), None)
    if path != active:
        raise ValueError('expected the current project Verify report')
    handoff = _project_file(root, HANDOFF)
    raw = handoff.read_bytes()
    result = validate(root, json.loads(raw))
    if handoff.read_bytes() != raw:
        raise ValueError('host installation changed during report binding')
    text = path.read_bytes()
    key = b'host-installation-sha256:'
    line = key + b' ' + sha256(raw).hexdigest().encode()
    prior = [item for item in text.splitlines() if item.startswith(key)]
    if prior and prior != [line]:
        raise ValueError('Verify report already binds different or duplicate installation evidence')
    if not prior:
        newline = b'\r\n' if b'\r\n' in text else b'\n'
        separator = newline if text and not text.endswith(b'\n') else b''
        atomic_write(path, text + separator + newline + line + newline)
    return {**result, 'host_installation_sha256': sha256(raw).hexdigest()}
