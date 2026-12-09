#!/usr/bin/env python3
"""Read-only CHECK-2 source/configuration preflight, not signed-device acceptance."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid

from ios_static_analyzer import EXCLUDED_DIRS
from check1_runner import parse_report


REPORT_PATH = Path('spec/verify/check2_result.json')
LEGACY_REPORT_PATH = Path('spec/verify/check2-result.json')


class InputUnavailable(ValueError):
    pass


def literal_id(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*', value) is not None


def config_object(raw):
    """Parse JSON directly, or JSON5 with an available JSON5 library; never eval."""
    text = raw.decode('utf-8')
    try:
        value = json.loads(text)
    except json.JSONDecodeError as original:
        try:
            import json5
        except ImportError:
            node = shutil.which('node')
            sdk_node = Path('/Applications/DevEco-Studio.app/Contents/tools/node/bin/node')
            if node is None and sdk_node.is_file():
                node = str(sdk_node)
            if node is None:
                raise ValueError('JSON5 requires an available json5 library and Node.js or Python') from original
            code = (
                'const fs=require("fs");let parser;'
                'for(const base of process.argv.slice(1)){try{'
                'parser=require(require.resolve("json5",{paths:[base]}));break;}catch(e){}}'
                'if(!parser)throw new Error("json5 parser unavailable");'
                'process.stdout.write(JSON.stringify(parser.parse(fs.readFileSync(0,"utf8"))));')
            bases = [str(Path(node).resolve().parent),
                     '/Applications/DevEco-Studio.app/Contents/tools/hvigor/hvigor-ohos-plugin',
                     '/Applications/DevEco-Studio.app/Contents/tools/node/lib/node_modules/@deveco/deveco-code']
            result = subprocess.run([node, '-e', code, *bases], input=text, capture_output=True,
                                    text=True, timeout=20, check=False)
            if result.returncode or result.stderr:
                raise ValueError('JSON5 parse failed or parser unavailable') from original
            value = json.loads(result.stdout)
        else:
            value = json5.loads(text)
    if not isinstance(value, dict):
        raise ValueError('Configuration must be an object')
    return value


class IdentityCheck:
    def __init__(self, ios_root, project_root):
        self.ios = Path(ios_root).resolve()
        self.root = Path(project_root).resolve()
        self.inputs = {}
        self.findings, self.gaps, self.notes = [], [], []
        self.icon_paths = set()

    def issue(self, code, message, *, level='ERROR', **details):
        self.findings.append({'code': code, 'level': level, 'message': message, **details})

    def gap(self, code, message):
        self.gaps.append({'code': code, 'message': message})

    def data(self, path, base):
        path = Path(path)
        try:
            resolved = path.resolve(strict=True)
            relative = resolved.relative_to(base)
            if not resolved.is_file():
                raise ValueError('Input is not a regular file')
            raw = resolved.read_bytes()
        except (OSError, ValueError, RuntimeError) as error:
            raise ValueError(f'Cannot read project input: {path.name}') from error
        key = str(resolved)
        digest = hashlib.sha256(raw).hexdigest()
        if key in self.inputs and self.inputs[key]['sha256'] != digest:
            raise ValueError('Input changed while checking')
        self.inputs[key] = {'root': 'ios' if base == self.ios else 'harmony',
                            'path': str(relative), 'sha256': digest}
        return raw

    def object(self, path, base):
        try:
            return config_object(self.data(path, base))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise InputUnavailable(f'Cannot parse/read configuration: {Path(path).name}') from error

    def discover(self, root, filename):
        paths = []
        def error(problem):
            raise ValueError('Cannot enumerate project inputs') from problem
        for directory, dirs, files in os.walk(root, followlinks=False, onerror=error):
            parent = Path(directory)
            dirs[:] = [name for name in sorted(dirs) if name not in EXCLUDED_DIRS
                       and name not in {'.build', 'Pods', 'Carthage'}
                       and parent / name != root / 'spec/execution/dispatch']
            for name in dirs:
                if (parent / name).is_symlink():
                    raise ValueError('Linked project inputs need an explicit source selection')
            if filename in files:
                paths.append(parent / filename)
        return sorted(paths)

    def source(self, plist_path, source_id, version, build, icon_set):
        info = {}
        try:
            if plist_path:
                selected = self.ios / plist_path
            elif (self.ios / 'Info.plist').is_file():
                selected = self.ios / 'Info.plist'
            else:
                candidates = self.discover(self.ios, 'Info.plist')
                if len(candidates) != 1:
                    raise ValueError('Select the application Info.plist explicitly; missing or multiple targets')
                selected = candidates[0]
            raw = plistlib.loads(self.data(selected, self.ios))
            if not isinstance(raw, dict):
                raise ValueError('Info.plist must contain a dictionary')
            for name, key, override in [('bundle_id', 'CFBundleIdentifier', source_id),
                                        ('version', 'CFBundleShortVersionString', version),
                                        ('build', 'CFBundleVersion', build)]:
                value = raw.get(key)
                literal = isinstance(value, (str, int)) and not isinstance(value, bool) and bool(str(value)) and '$(' not in str(value) and '${' not in str(value)
                if override is not None:
                    if literal and str(value) != override:
                        self.issue('SOURCE.OVERRIDE_MISMATCH', f'{key} override contradicts literal source')
                    info[name] = override
                elif literal:
                    info[name] = str(value)
                else:
                    self.gap('SOURCE.UNRESOLVED_' + name.upper(), f'Resolve selected Xcode target {key}')
            if info.get('bundle_id') and not literal_id(info['bundle_id']):
                self.issue('SOURCE.BUNDLE', 'Source bundle identifier is not literal')
            display = raw.get('CFBundleDisplayName', raw.get('CFBundleName'))
            if not isinstance(display, str) or not display:
                self.gap('SOURCE.DISPLAY_NAME', 'Source display name is missing or not a string')
            info['display_name'] = display if isinstance(display, str) else None
            info['plist'] = str(selected.relative_to(self.ios))
        except (OSError, ValueError, plistlib.InvalidFileException) as error:
            self.gap('SOURCE.PLIST', str(error))
        icons = []
        try:
            if icon_set:
                sets = [self.ios / icon_set]
            else:
                sets = [path.parent for path in self.discover(self.ios, 'Contents.json')
                        if path.parent.name == 'AppIcon.appiconset']
            if len(sets) != 1:
                raise ValueError('Select one source AppIcon.appiconset; missing or ambiguous')
            contents = self.object(sets[0] / 'Contents.json', self.ios)
            images = contents.get('images')
            if not isinstance(images, list):
                raise ValueError('Invalid source app icon manifest')
            for image in images:
                if not isinstance(image, dict):
                    raise ValueError('Invalid source icon entry')
                filename = image.get('filename')
                if filename:
                    if not isinstance(filename, str) or Path(filename).name != filename:
                        raise ValueError('Source icon filename escapes icon set')
                    data = self.data(sets[0] / filename, self.ios)
                    if not data:
                        raise ValueError('Source app icon is empty')
                    icons.append({'file': str((sets[0] / filename).relative_to(self.ios)),
                                  'sha256': hashlib.sha256(data).hexdigest()})
            if not icons:
                raise ValueError('Source app icon has no actual image files')
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            self.gap('SOURCE.ICON', str(error))
        info['icons'] = icons
        return info

    def string(self, reference, resource_roots):
        if not isinstance(reference, str) or not reference:
            raise ValueError('Missing application label')
        if not reference.startswith('$'):
            return reference
        match = re.fullmatch(r'\$string:([A-Za-z0-9_]+)', reference)
        if not match:
            raise ValueError('Invalid label resource reference')
        for root in resource_roots:
            path = root / 'base/element/string.json'
            if not path.is_file():
                continue
            rows = self.object(path, self.root).get('string')
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError('Invalid string resource table')
            values = [row.get('value') for row in rows if row.get('name') == match[1]]
            if len(values) > 1:
                raise ValueError('Ambiguous label resource')
            if values:
                if not isinstance(values[0], str) or not values[0]:
                    raise ValueError('Empty or invalid app label')
                return values[0]
        raise ValueError('Referenced app label does not exist')

    def media(self, reference, resource_roots, visited=None):
        match = re.fullmatch(r'\$media:([A-Za-z0-9_]+)', reference) if isinstance(reference, str) else None
        if not match:
            raise ValueError('Missing or invalid app icon resource reference')
        for root in resource_roots:
            directory = root / 'base/media'
            matches = sorted(path for path in directory.glob(match[1] + '.*') if path.is_file())
            if len(matches) > 1:
                raise ValueError('Ambiguous icon resource')
            if not matches:
                continue
            path = matches[0]
            visited = set(visited or ())
            key = str(path.resolve())
            if key in visited:
                raise ValueError('Cyclic layered icon reference')
            visited.add(key)
            raw = self.data(path, self.root)
            if not raw:
                raise ValueError('Referenced icon is empty')
            self.icon_paths.add(key)
            if path.suffix == '.json':
                layered = self.object(path, self.root).get('layered-image')
                if not isinstance(layered, dict):
                    raise ValueError('Invalid layered icon')
                for part in ('foreground', 'background'):
                    entry = layered.get(part)
                    part_reference = entry.get('icon') if isinstance(entry, dict) else entry
                    if not isinstance(part_reference, str) or not part_reference:
                        raise ValueError('Missing layered icon component')
                    self.media(part_reference, resource_roots, visited)
            return str(path.relative_to(self.root))
        raise ValueError('Referenced icon does not exist')

    def evaluate(self, *, source_plist=None, source_bundle_id=None, source_version=None,
                 source_build=None, source_icon_set=None, module_root=None, expected_app_name=None):
        source = self.source(source_plist, source_bundle_id, source_version, source_build, source_icon_set)
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'i2h-spec/scripts'))
        from ios_bundle_identity import enabled, load, STATE
        identity = None
        try:
            if enabled(self.root):
                identity = load(self.root)
                if Path(identity['source_root']) != self.ios:
                    raise ValueError('CHECK-2 source differs from bound iOS identity')
                if source.get('bundle_id') and source['bundle_id'] != identity['source_bundle_id']:
                    raise ValueError('selected plist/override contradicts bound source identity')
                self.data(self.root / STATE, self.root)
                for item in identity['inputs']:
                    self.data(self.ios / item['path'], self.ios)
                source['bundle_id'] = identity['source_bundle_id']
        except (OSError, ValueError, KeyError, TypeError) as error:
            identity = None
            self.gap('SOURCE.IDENTITY', str(error))
        target, config = {}, {}
        config_path = self.root / '.migbot/config.json'
        if config_path.exists():
            try:
                config = self.object(config_path, self.root)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                self.gap('INPUT.INIT', str(error))
        expected_id = identity['expected_bundle_id'] if identity else source.get('bundle_id')
        if 'target_bundle_id' in config:
            if config.get('confirmed') is not True or not literal_id(config['target_bundle_id']):
                self.issue('TARGET.APPROVAL', 'Target identity override requires a confirmed literal value')
            else:
                expected_id = config['target_bundle_id']
        locked = config.get('app_name')
        if locked is not None and (not isinstance(locked, str) or not locked):
            self.gap('INPUT.APP_NAME', 'Locked app_name must be a nonempty string')
            locked = None
        if locked and expected_app_name and locked != expected_app_name:
            self.issue('NAME.OVERRIDE', 'Expected name cannot override init-locked app_name')
        expected_name = locked or expected_app_name
        if not expected_name:
            self.notes.append('No init/Spec expected app name supplied; name equality not assessed')
        app_resources = self.root / 'AppScope/resources'
        try:
            app = self.object(self.root / 'AppScope/app.json5', self.root).get('app')
            if not isinstance(app, dict):
                raise ValueError('Missing app object')
            target = {key: app.get(key) if isinstance(app.get(key), (str, int))
                      and not isinstance(app.get(key), bool) else None
                      for key in ['bundleName', 'vendor', 'versionName', 'versionCode']}
            bundle = target['bundleName']
            source_example = bool(identity and identity['identity_origin'] == 'ios-source'
                                  and bundle == identity['source_bundle_id'])
            if not literal_id(bundle) or (not source_example and (bundle == 'com.example' or bundle.startswith('com.example.'))):
                self.issue('TARGET.BUNDLE', 'Target bundleName is missing, invalid or still a template')
            if expected_id and bundle != expected_id:
                self.issue('TARGET.MISMATCH', 'Target differs from confirmed target/source identity', expected=expected_id, actual=bundle)
            vendor = target['vendor']
            if not isinstance(vendor, str) or not vendor.strip() or vendor.strip().lower() == 'example':
                self.issue('TARGET.VENDOR', 'Target vendor is missing or still example')
            for source_key, target_key in [('version', 'versionName'), ('build', 'versionCode')]:
                value = target[target_key]
                if (not isinstance(value, (str, int)) or isinstance(value, bool) or not str(value)):
                    self.gap('TARGET.' + target_key, f'Missing/invalid {target_key}')
                elif source.get(source_key) and str(value) != source[source_key]:
                    self.issue('VERSION.' + target_key, 'Version differs from selected source', level='WARN',
                               source=source[source_key], target=str(value))
            self.check_brand('app', app, [app_resources], expected_name, target)
        except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
            self.gap('INPUT.APP', str(error))
        try:
            paths = [self.root / module_root / 'src/main/module.json5'] if module_root else self.discover(self.root, 'module.json5')
            entries = []
            for path in paths:
                if not path.parts[-3:] == ('src', 'main', 'module.json5'):
                    continue
                module = self.object(path, self.root).get('module')
                if not isinstance(module, dict):
                    raise ValueError('Invalid module object')
                if module.get('type') == 'entry':
                    entries.append((path, module))
            if len(entries) != 1:
                raise ValueError('Select one entry module; missing or multiple entry modules')
            path, module = entries[0]
            abilities = module.get('abilities')
            if not isinstance(abilities, list) or any(not isinstance(row, dict) for row in abilities):
                raise ValueError('Missing/invalid entry abilities')
            main = [row for row in abilities if row.get('name') == module.get('mainElement')]
            if not isinstance(module.get('mainElement'), str) or not module['mainElement'] or len(main) != 1:
                self.issue('MODULE.MAIN', 'mainElement does not resolve to one ability')
            else:
                self.check_brand('launcher', main[0], [path.parent / 'resources', app_resources], expected_name, target)
            target['module'] = str(path.parent.parent.parent.relative_to(self.root))
        except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
            self.gap('INPUT.MODULE', str(error))
        for name in sorted(self.icon_paths):
            path = Path(name)
            try:
                raw = self.data(path, self.root)
            except ValueError as error:
                self.gap('INPUT.ICON_CHANGED', str(error))
                continue
            if path.suffix.lower() == '.png' and len(raw) <= 1024:
                self.issue('ICON.SMALL', 'Referenced PNG is <= 1 KB; inspect for a default image',
                           level='WARN', file=str(path.relative_to(self.root)), bytes=len(raw))
        for name, evidence in list(self.inputs.items()):
            try:
                if hashlib.sha256(Path(name).read_bytes()).hexdigest() != evidence['sha256']:
                    raise ValueError('Input changed during identity check')
            except (OSError, ValueError) as error:
                self.gap('INPUT.CHANGED', str(error))
        errors = sum(row['level'] == 'ERROR' for row in self.findings)
        return {'schema_version': 1, 'run_id': uuid.uuid4().hex,
                'status': 'FAIL' if errors else 'PARTIAL' if self.gaps else 'PASS',
                'result_scope': 'SOURCE_AND_BASE_CONFIGURATION_ONLY',
                'signed_HAP_or_device_identity_verified': False,
                'source_root': str(self.ios), 'project_root': str(self.root),
                'source': source, 'target': target, 'expected_bundle_id': expected_id,
                'expected_app_name': expected_name,
                'findings': self.findings, 'input_gaps': self.gaps, 'notes': self.notes,
                'inputs': sorted(self.inputs.values(), key=lambda row: (row['root'], row['path'])),
                'summary': {'errors': errors, 'warnings': len(self.findings) - errors,
                            'input_gaps': len(self.gaps)}}

    def check_brand(self, role, data, roots, expected, target):
        try:
            label = self.string(data.get('label'), roots)
            target[role + '_label'] = label
            if expected and label != expected:
                self.issue('NAME.' + role, 'Resolved label differs from init/Spec name', expected=expected, actual=label)
        except InputUnavailable as error:
            self.gap('INPUT.LABEL_' + role, str(error))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.issue('LABEL.' + role, str(error))
        try:
            target[role + '_icon'] = self.media(data.get('icon'), roots)
        except InputUnavailable as error:
            self.gap('INPUT.ICON_' + role, str(error))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.issue('ICON.' + role, str(error))


def approved_source(root):
    candidates = set()
    for relative, field in (('.migbot/config.json', 'ios'),
                            ('spec/.i2h/resources-inventory.json', 'project_root')):
        path = root / relative
        if not path.exists() and not path.is_symlink():
            continue
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('Source-root record must be a project-local file')
        value = parse_report(path.read_bytes()).get(field)
        if value is None:
            continue
        if not isinstance(value, str) or not value:
            raise ValueError('Invalid source-root selection')
        source = (root / Path(value).expanduser()).resolve(strict=True)
        if not source.is_dir():
            raise ValueError('Selected iOS source root is not a directory')
        candidates.add(source)
    if len(candidates) != 1:
        raise ValueError('Missing or conflicting iOS source-root selection in init and Spec')
    return candidates.pop()


def relative_selection(value):
    if not isinstance(value, str) or not value:
        raise ValueError('Missing archived identity input selection')
    path = Path(value)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Archived identity selection must be relative to its input root')
    return path


def replay_check2(root, lines, host):
    """Replay selected base configuration and reconcile any verified installation."""
    path = root / REPORT_PATH
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        path = root / LEGACY_REPORT_PATH
        mode = path.lstat().st_mode
    if not stat.S_ISREG(mode) or path.resolve(strict=True) != path:
        raise ValueError('Identity archive must be a project-local regular file')
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    bindings = [line for line in lines if line.lstrip().startswith('check2-identity-sha256:')]
    if bindings and bindings != [f'check2-identity-sha256: {digest}']:
        raise ValueError('Identity archive digest does not match its Verify binding')
    archive = parse_report(raw)
    ios = approved_source(root)
    if archive['source_root'] != str(ios) or archive['project_root'] != str(root):
        raise ValueError('Identity archive roots differ from the current project')
    source = archive['source']
    if any(not isinstance(source[key], str) or not source[key] for key in ('bundle_id', 'version', 'build')):
        raise ValueError('Archived source identity must have resolved values')
    icon_sets = {relative_selection(row['file']).parent for row in source['icons']}
    if len(icon_sets) != 1:
        raise ValueError('Identity archive must select one source icon set')
    module_root = relative_selection(archive['target']['module'])
    module_file = (module_root / 'src/main/module.json5').as_posix()
    # Automatic entry selection may have read additional non-entry module descriptors.
    discovered_modules = any(
        row['root'] == 'harmony' and row['path'] != module_file
        and Path(row['path']).parts[-3:] == ('src', 'main', 'module.json5')
        for row in archive['inputs'])
    current = IdentityCheck(ios, root).evaluate(
        source_plist=relative_selection(source['plist']), source_icon_set=icon_sets.pop(),
        module_root=None if discovered_modules else module_root,
        source_bundle_id=source['bundle_id'], source_version=source['version'], source_build=source['build'],
        expected_app_name=archive['expected_app_name'])
    if current['status'] != 'PASS':
        raise ValueError(f'Identity replay returned {current["status"]}')
    archive.pop('run_id')
    current.pop('run_id')
    if json.dumps(archive, sort_keys=True) != json.dumps(current, sort_keys=True):
        raise ValueError('Identity archive differs from current replay')
    target = current['target']
    if host and (host['bundle'] != target['bundleName'] or str(host['version_code']) != str(target['versionCode'])):
        raise ValueError('Replayed target identity differs from the verified host installation')
    if path.read_bytes() != raw or approved_source(root) != ios:
        raise ValueError('Identity archive or source selection changed during replay')
    return {'status': 'PASS', 'path': path.relative_to(root).as_posix(), 'report_sha256': digest,
            'scope': current['result_scope'], 'host_identity_bound': host is not None,
            'input_count': len(current['inputs']), 'bundle': target['bundleName'],
            'version_code': target['versionCode'], 'warn_count': current['summary']['warnings']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ios-root', required=True)
    parser.add_argument('--project-root', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--shell-summary', action='store_true')
    for key in ['source-plist', 'source-bundle-id', 'source-version', 'source-build',
                'source-icon-set', 'module-root', 'expected-app-name']:
        parser.add_argument('--' + key)
    args = parser.parse_args()
    values = vars(args).copy()
    for name in ['ios_root', 'project_root', 'output', 'shell_summary']:
        values.pop(name)
    check = IdentityCheck(args.ios_root, args.project_root)
    report = check.evaluate(**values)
    output = Path(args.output)
    try:
        if str(output.resolve()) in check.inputs:
            raise OSError('Report output cannot replace a checked input')
        if output.exists() and not output.is_file() and not output.is_symlink():
            raise OSError('Report output must be a file')
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=output.parent,
                                         prefix='check2-', suffix='.json', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        if output.exists() or output.is_symlink():
            os.replace(output, output.with_name(output.name + '.before-' + report['run_id']))
        os.replace(temporary, output)
    except OSError as error:
        report['status'] = 'FAIL' if report['summary']['errors'] else 'PARTIAL'
        report['input_gaps'].append({'code': 'OUTPUT.WRITE', 'message': str(error)})
        report['summary']['input_gaps'] += 1
        print('Cannot save CHECK-2 report', file=sys.stderr)
    if args.shell_summary:
        target, source = report['target'].get('bundleName'), report['source'].get('bundle_id')
        print(report['status'], report['summary']['errors'], report['summary']['input_gaps'],
              target if literal_id(target) else '-', source if literal_id(source) else '-')
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return {'PASS': 0, 'FAIL': 1, 'PARTIAL': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
