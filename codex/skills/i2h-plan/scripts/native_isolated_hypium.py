"""Replay one Plan-approved Hypium case from a separate loopback emulator."""

from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
from zipfile import ZipFile

from hypium_evidence import parse_hypium
from native_file_evidence import HASH, NAME, _artifact_path, _ref, _require
from native_first_install_notification import EMULATOR_SERVICE, _command_clock
from native_scenario_evidence import validate_bundle
from native_visual_evidence import _command


CONTRACT = 'native-isolated-hypium-v1'
EMPTY_SHA256 = sha256(b'').hexdigest()
SDK_PASS = re.compile(r'^\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}[ \t]+INFO - verify-app success[ \t]*$', re.M)


def _artifact(directory, ref):
    _require(ref.keys() == {'path', 'sha256'} and isinstance(ref['sha256'], str)
             and HASH.fullmatch(ref['sha256']), 'invalid isolated Hypium artifact reference')
    path = _artifact_path(directory, ref['path'])
    digest = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    _require(digest.hexdigest() == ref['sha256'], 'isolated Hypium artifact digest changed')
    return path


def _text(directory, ref):
    path = _artifact(directory, ref)
    _require(path.stat().st_size <= 32 * 1024 * 1024, 'isolated Hypium log exceeds 32 MiB')
    return path.read_bytes().decode('utf-8')


def _package(directory, package):
    _require(package.keys() == {'archive', 'original_path'} and Path(package['original_path']).is_absolute(),
             'isolated Hypium package lacks its captured installation path')
    with ZipFile(_artifact(directory, package['archive'])) as hap:
        manifests = [member for member in hap.infolist() if member.filename == 'module.json']
        _require(len(manifests) == 1 and 0 < manifests[0].file_size <= 1024 * 1024,
                 'isolated Hypium package has no unique module declaration')
        metadata = json.loads(hap.read(manifests[0]))
    bundle, version = metadata['app']['bundleName'], metadata['app']['versionCode']
    module = metadata['module']['name']
    validate_bundle(bundle)
    _require(type(version) is int and version > 0 and NAME.fullmatch(module),
             'isolated Hypium package has an invalid version or module')
    return bundle, version, module


def _signature(directory, row, package, metadata):
    original = package['original_path']
    expected = package['archive']['sha256']
    _require(row['input'] == {'path': original, 'sha256': expected}
             and row['before_sha256'] == row['after_sha256'] == expected
             and (row['bundle'], row['version_code'], row['module']) == metadata
             and type(row['version_code']) is int and type(row['exit_code']) is int and row['exit_code'] == 0,
             'SDK verification names a different HAP or identity')
    argv = row['verify_app_argv']
    _require(isinstance(argv, list) and len(argv) == 10 and all(isinstance(part, str) for part in argv)
             and Path(argv[0]).is_absolute() and Path(argv[0]).name in ('java', 'java.exe')
             and argv[1] == '-jar' and Path(argv[2]).is_absolute() and Path(argv[2]).name == 'hap-sign-tool.jar'
             and argv[3:7] == ['verify-app', '-inFile', original, '-outCertChain']
             and argv[8] == '-outProfile' and all(Path(argv[index]).is_absolute() for index in (7, 9))
             and len({original, argv[7], argv[9]}) == 3 and Path(argv[7]).parent == Path(argv[9]).parent,
             'SDK verification command does not bind the captured HAP')
    _require(len(SDK_PASS.findall(_text(directory, row['log']))) == 1,
             'SDK log did not confirm a unique successful signature verification')
    pair = row['chain_sha256'], row['profile_sha256']
    _require(all(isinstance(value, str) and HASH.fullmatch(value) for value in pair),
             'SDK signature receipt lacks chain or Profile digests')
    return pair


def _commands(directory, ref, device):
    rows = json.loads(_text(directory, ref))
    _require(isinstance(rows, list) and len(rows) in (7, 8), 'incomplete isolated Hypium command sequence')
    _command_clock(rows)
    replay = []
    for row in rows:
        _require(row['stderr_sha256'] == EMPTY_SHA256, 'isolated Hypium command reported stderr')
        stamp = row['stdout']
        output = _text(directory, stamp)
        argv, _ = _command({**row, 'status': 'TERMINAL', 'stderr': '', 'stdout': output,
                            'stdout_sha256': stamp['sha256']}, device)
        replay.append((argv, output, stamp))
    return replay


def isolated_target(device, primary_device):
    return (isinstance(device, str) and device != primary_device
            and re.fullmatch(r'127\.0\.0\.1:[1-9][0-9]{3,4}', device) is not None
            and 1024 <= int(device.split(':')[-1]) <= 65535)


def check_clean_emulator(inventory, bundle):
    packages = {line.strip() for line in inventory.splitlines()}
    _require(re.search(r'^ID:\s*[0-9]+:\s*$', inventory, re.M)
             and EMULATOR_SERVICE in packages and bundle not in packages,
             'isolated Hypium run did not start on a clean emulator')


def check_install_output(output, origin):
    expected = f'[Info]App install path:{origin} msg:install bundle successfully.'
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    _require(lines in ([expected], [expected, 'AppMod finish']),
             'isolated Hypium transcript lacks its exact package installation')


def check_installed_bundle(installed, bundle, version, module, test_module):
    prefix, separator, raw = installed.strip().partition(':')
    _require(separator and prefix == bundle, 'isolated Hypium did not query the installed bundle')
    identity = json.loads(raw)
    modules = [row['moduleName'] for row in identity['hapModuleInfos'] if row['bundleName'] == bundle]
    _require(identity['name'] == bundle and type(identity['versionCode']) is int
             and identity['versionCode'] == version and modules.count(module) == modules.count(test_module) == 1,
             'installed bundle has a different identity or lacks either module')


def test_command(bundle, module, test):
    return ['aa', 'test', '-b', bundle, '-m', module, '-s', 'unittest', 'OpenHarmonyTestRunner',
            '-s', 'class', f"{test['suite']}#{test['test']}", '-s', 'timeout']


def evaluate(root, hap_hash, primary_device, entry, envelope, binding):
    fields = {'contract', 'criterion_sha256', 'primary_device', 'collection_device', 'test',
              'app', 'companion', 'commands', 'signatures', 'run'}
    device = envelope.get('collection_device')
    _require(envelope.keys() == fields and envelope['criterion_sha256'] == entry['criterion_sha256']
             and envelope['primary_device'] == primary_device and isolated_target(device, primary_device),
             'isolated Hypium criterion or device scope differs')
    test = envelope['test']
    _require(test.keys() == {'suite', 'test'} and all(isinstance(name, str) and NAME.fullmatch(name)
                                                    for name in test.values()), 'isolated Hypium requires one exact case')
    directory = root / Path(binding['path']).parent
    app, companion = envelope['app'], envelope['companion']
    bundle, version, module = app_identity = _package(root, app)
    test_bundle, test_version, test_module = test_identity = _package(directory, companion)
    _require(app['archive']['sha256'] == hap_hash and (test_bundle, test_version) == (bundle, version)
             and test_module != module and test_module.endswith('_test'),
             'isolated Hypium package pair differs from the current signed app or test module')

    signatures, signature_ref = _ref(directory, envelope['signatures'])
    _require(signatures.keys() == {'app', 'companion'} and
             _signature(directory, signatures['app'], app, app_identity) ==
             _signature(directory, signatures['companion'], companion, test_identity),
             'isolated Hypium packages have different SDK signing chains or profiles')
    commands = _commands(directory, envelope['commands'], device)
    argv, api, _ = commands[0]
    _require(argv == ['shell', 'param get const.ohos.apiversion'] and re.fullmatch(r'[1-9][0-9]*', api.strip()),
             'isolated Hypium did not observe the emulator API version')
    argv, inventory, _ = commands[1]
    _require(argv == ['shell', 'bm dump -a'], 'isolated Hypium run did not start on a clean emulator')
    check_clean_emulator(inventory, bundle)
    for package, (argv, output, _) in zip((app, companion), commands[2:4]):
        origin = package['original_path']
        _require(argv == ['install', '-r', origin],
                 'isolated Hypium transcript lacks its exact package installation')
        check_install_output(output, origin)
    argv, installed, _ = commands[4]
    _require(argv == ['shell', f'bm dump -n {bundle}'],
             'isolated Hypium did not query the installed bundle')
    check_installed_bundle(installed, bundle, version, module, test_module)

    argv, log, log_ref = commands[5]
    args = shlex.split(argv[1]) if len(argv) == 2 and argv[0] == 'shell' else []
    expected = test_command(bundle, test_module, test)
    _require(args[:-1] == expected and re.fullmatch(r'[1-9][0-9]*', args[-1]),
             'isolated Hypium command did not select the approved runner and case')
    if len(commands) == 8:
        argv = commands[6][0]
        _require(len(argv) == 2 and argv[0] == 'shell' and
                 re.fullmatch(r'hilog -x -T [A-Za-z0-9_.-]+', argv[1]), 'unexpected isolated Hypium command')
    argv, stopped, _ = commands[-1]
    _require(argv == ['shell', f'aa force-stop {bundle}'] and stopped.strip() in (
        'force stop process successfully', 'force stop process successfully.'),
        'isolated Hypium transcript lacks its successful terminal stop')
    receipt, run_ref = _ref(directory, envelope['run'])
    _require((receipt['app_hap_sha256'], receipt['test_hap_sha256'], receipt['device'], receipt['log_sha256']) ==
             (hap_hash, companion['archive']['sha256'], device, log_ref['sha256'])
             and type(receipt['exit_code']) is int and receipt['exit_code'] == 0,
             'isolated Hypium run receipt differs from the verified packages, device or console log')
    _require(parse_hypium(log)['cases'] == [{**test, 'status': 'PASS'}],
             'isolated Hypium report did not pass exactly the approved test')
    return {'contract': CONTRACT, 'binding': binding, 'primary_device': primary_device, 'collection_device': device,
            'app_hap_sha256': hap_hash, 'test_hap_sha256': companion['archive']['sha256'], 'test': test,
            'commands': envelope['commands'], 'signatures': signature_ref, 'run': run_ref, 'log': log_ref}
