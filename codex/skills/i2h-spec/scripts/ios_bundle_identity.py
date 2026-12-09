#!/usr/bin/env python3
"""Source-first application identity. Never infer approval from a target/profile."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

POLICY = 'source-ios-v1'
STATE = 'spec/.i2h/bundle-identity.json'
EXCLUDED = {'.git', '.agents', '.codex', '.claude', '.migbot', '.build', 'build',
            'DerivedData', 'Pods', 'Carthage', 'node_modules', 'oh_modules'}
VARIABLE = re.compile(r'\$\(([^)]+)\)|\$\{([^}]+)\}')


def literal(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*', value) is not None


def harmony_literal(value):
    if not isinstance(value, str) or not 7 <= len(value.encode()) <= 128:
        return False
    parts = value.split('.')
    return (len(parts) >= 3 and re.fullmatch(r'[A-Za-z](?:[A-Za-z0-9_]*[A-Za-z0-9])?', parts[0]) is not None
            and all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9_]*[A-Za-z0-9])?', p) for p in parts[1:]))


def local(root, name):
    path = root / name
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError('bundle identity path escapes or aliases its project')
    return path


def config(root):
    path = local(root, '.migbot/config.json')
    value = json.loads(path.read_bytes()) if path.is_file() else {}
    if not isinstance(value, dict):
        raise ValueError('invalid project identity configuration')
    if value.get('bundle_identity_policy') not in (None, POLICY):
        raise ValueError('unsupported bundle identity policy')
    return value


def enabled(root):
    return config(root).get('bundle_identity_policy') == POLICY or local(root, STATE).exists()


class Source:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        self.inputs = {}

    def read(self, path):
        path = Path(path).resolve(strict=True)
        if not path.is_relative_to(self.root) or not path.is_file():
            raise ValueError('identity source must stay inside the selected iOS root')
        raw = path.read_bytes()
        name, digest = path.relative_to(self.root).as_posix(), sha256(raw).hexdigest()
        if name in self.inputs and self.inputs[name] != digest:
            raise ValueError('identity source changed during resolution')
        self.inputs[name] = digest
        return raw

    def discover(self, suffix):
        found = []
        for directory, folders, files in os.walk(self.root, followlinks=False):
            parent = Path(directory)
            folders[:] = sorted(n for n in folders if n not in EXCLUDED and not (parent / n).is_symlink())
            found.extend(parent / n for n in sorted(files) if n.endswith(suffix))
        return found

    def pbx(self, path):
        raw = self.read(path)
        try:
            data = plistlib.loads(raw)
        except (plistlib.InvalidFileException, ValueError):
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeError):
                binary = '/usr/bin/plutil' if Path('/usr/bin/plutil').is_file() else shutil.which('plutil')
                if not binary:
                    raise ValueError('OpenStep project requires macOS plutil; no identity guessed')
                result = subprocess.run([binary, '-convert', 'json', '-o', '-', '--', str(path)],
                                        capture_output=True, timeout=20, check=False)
                if result.returncode:
                    raise ValueError('cannot decode selected Xcode project')
                data = json.loads(result.stdout)
                if self.read(path) != raw:
                    raise ValueError('Xcode project changed during decoding')
        if (not isinstance(data, dict) or not isinstance(data.get('objects'), dict)
                or any(not isinstance(v, dict) for v in data['objects'].values())):
            raise ValueError('invalid Xcode project object table')
        return data

    def xcconfig(self, path, stack=()):
        path = Path(path).resolve(strict=True)
        if path in stack or len(stack) >= 32:
            raise ValueError('xcconfig include cycle or depth limit')
        text = self.read(path).decode('utf-8-sig')
        # Comments have no settings semantics; conditional settings remain pending.
        text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
        values = {}
        for line in text.replace('\\\n', '').splitlines():
            line = re.sub(r'\s*//.*$', '', line).strip()
            if not line:
                continue
            include = re.fullmatch(r'#include(\?)?\s+["<]([^">]+)[">]', line)
            if include:
                candidate = path.parent / include[2]
                if include[1] and not candidate.exists():
                    # Absence participates in replay: resolution discovers it again.
                    continue
                values.update(self.xcconfig(candidate, (*stack, path)))
                continue
            assignment = re.fullmatch(r'([A-Za-z_][A-Za-z0-9_]*(?:\[[^]]+\])*)\s*=\s*(.*?)\s*;?', line)
            if not assignment:
                raise ValueError('unsupported xcconfig syntax; resolve the selected configuration explicitly')
            key, value = assignment.groups()
            value = value.strip().strip('"')
            if key in values:
                value = value.replace('$(inherited)', values[key]).replace('${inherited}', values[key])
            values[key] = value
        return values


def expand(value, settings):
    if not isinstance(value, str):
        raise ValueError('identity build setting is not a string')
    for _ in range(32):
        if not VARIABLE.search(value):
            if '$' in value:
                raise ValueError('unresolved identity build setting')
            return value
        new = VARIABLE.sub(lambda m: str(settings.get(m[1] or m[2], m[0])), value)
        if new == value:
            break
        value = new
    raise ValueError('unknown or cyclic identity build variable')


def merge_settings(lower, upper):
    result = dict(lower)
    for key, value in upper.items():
        if isinstance(value, str):
            inherited = str(result.get(key, ''))
            value = value.replace('$(inherited)', inherited).replace('${inherited}', inherited)
        result[key] = value
    return result


def project_candidates(source, path, target_name=None, configuration=None):
    data = source.pbx(path)
    objects, directory = data['objects'], path.parent.parent
    projects = [v for v in objects.values() if v.get('isa') == 'PBXProject']
    parent = {}
    for key, row in objects.items():
        for child in row.get('children', []):
            if child in parent:
                raise ValueError('ambiguous Xcode file group owner')
            parent[child] = key

    def file_path(key, seen=()):
        if key in seen or len(seen) >= 64:
            raise ValueError('cyclic Xcode file group')
        row = objects[key]
        tree = row.get('sourceTree', '<group>')
        if tree in ('SOURCE_ROOT', '<absolute>'):
            base = directory
        elif tree == '<group>':
            base = file_path(parent[key], (*seen, key)) if key in parent else directory
        else:
            raise ValueError('unsupported sourceTree for identity configuration')
        return base / row.get('path', '')

    def configurations(owner):
        listing = objects.get(owner.get('buildConfigurationList'), {})
        return [objects[key] for key in listing.get('buildConfigurations', [])]

    def settings(row, lower):
        values = dict(lower)
        if row.get('baseConfigurationReference'):
            values = merge_settings(values, source.xcconfig(file_path(row['baseConfigurationReference'])))
        return merge_settings(values, row.get('buildSettings', {}))

    targets = [v for v in objects.values() if v.get('isa') == 'PBXNativeTarget'
               and v.get('productType') == 'com.apple.product-type.application']
    if target_name:
        targets = [v for v in targets if v.get('name') == target_name]
    if not targets and target_name:
        raise ValueError('selected Xcode project has no matching application target')
    result = []
    for target in targets:
        rows = [v for v in configurations(target) if configuration is None or v.get('name') == configuration]
        if not rows:
            raise ValueError('selected application configuration not found')
        for row in rows:
            inherited = {}
            for project in projects:
                matched = [v for v in configurations(project) if v.get('name') == row.get('name')]
                if len(matched) > 1:
                    raise ValueError('ambiguous project build configuration')
                if matched:
                    inherited = settings(matched[0], inherited)
            values = settings(row, inherited)
            values = merge_settings({'SRCROOT': str(directory), 'PROJECT_DIR': str(directory),
                                     'SOURCE_ROOT': str(directory), 'TARGET_NAME': target.get('name', ''),
                                     'PROJECT_NAME': path.parent.stem}, values)
            sdk = str(values.get('SDKROOT', '')).lower()
            platforms = str(values.get('SUPPORTED_PLATFORMS', '')).lower()
            if sdk in {'macosx', 'appletvos', 'appletvsimulator', 'watchos', 'watchsimulator', 'xros', 'xrsimulator'}:
                continue
            if platforms and '$' not in platforms and 'iphone' not in platforms:
                continue
            dependencies = {'PRODUCT_BUNDLE_IDENTIFIER', 'INFOPLIST_FILE'}
            for _ in range(32):
                discovered = {m[1] or m[2] for k in dependencies for m in VARIABLE.finditer(str(values.get(k, '')))}
                if discovered <= dependencies:
                    break
                dependencies.update(discovered)
            if any('[' in key and key.split('[')[0] in dependencies for key in values):
                raise ValueError('conditional bundle identity needs selected resolved Xcode settings')
            ident = expand(values.get('PRODUCT_BUNDLE_IDENTIFIER', ''), values)
            if plist_name := values.get('INFOPLIST_FILE'):
                plist_path = Path(expand(plist_name, values))
                raw = plistlib.loads(source.read(plist_path if plist_path.is_absolute() else directory / plist_path))
                if raw.get('CFBundleIdentifier') is not None:
                    from_plist = expand(raw['CFBundleIdentifier'], values)
                    if ident and ident != from_plist:
                        raise ValueError('selected Info.plist and PRODUCT_BUNDLE_IDENTIFIER conflict')
                    ident = from_plist
            if not literal(ident):
                raise ValueError('application bundle identifier is unresolved')
            result.append({'project': path.relative_to(source.root).as_posix(), 'target': target['name'],
                           'configuration': row['name'], 'bundle_id': ident})
    return result


def resolve_source(root, *, project=None, target=None, configuration=None, plist=None):
    source = Source(root)
    candidates, problems = [], []
    try:
        selected = source.root / project if project else None
        if selected and selected.suffix == '.xcodeproj':
            selected = selected / 'project.pbxproj'
        paths = [selected] if selected else source.discover('project.pbxproj')
        if plist:
            if paths:
                raise ValueError('--plist is only for source without Xcode metadata; select the application target/configuration')
            value = plistlib.loads(source.read(source.root / plist)).get('CFBundleIdentifier')
            if not literal(value):
                raise ValueError('selected Info.plist bundle identifier is unresolved')
            candidates = [{'plist': plist, 'bundle_id': value}]
        elif paths:
            for path in paths:
                candidates.extend(project_candidates(source, path, target, configuration))
            owners = {(r['project'], r['target']) for r in candidates}
            if len(owners) != 1:
                raise ValueError('multiple application targets; select --xcode-project and --target')
        elif target or configuration or project:
            raise ValueError('selected Xcode project is missing')
        else:
            for path in source.discover('Info.plist'):
                value = plistlib.loads(source.read(path))
                if value.get('CFBundlePackageType') not in (None, 'APPL'):
                    continue
                ident = value.get('CFBundleIdentifier')
                if literal(ident):
                    candidates.append({'plist': path.relative_to(source.root).as_posix(), 'bundle_id': ident})
            for path in source.discover('.xcconfig'):
                values = source.xcconfig(path)
                if 'PRODUCT_BUNDLE_IDENTIFIER' in values:
                    value = expand(values['PRODUCT_BUNDLE_IDENTIFIER'], values)
                    if literal(value):
                        candidates.append({'xcconfig': path.relative_to(source.root).as_posix(), 'bundle_id': value})
        identities = {v['bundle_id'] for v in candidates}
        if len(identities) != 1:
            raise ValueError('missing or ambiguous source bundle identifier; select application/configuration')
        ident = next(iter(identities))
    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException, subprocess.SubprocessError) as exc:
        ident = None
        problems.append(str(exc))
    return {'status': 'RESOLVED' if ident else 'UNRESOLVED', 'source_root': str(source.root),
            'source_bundle_id': ident, 'selection': {'project': project, 'target': target,
                'configuration': configuration, 'plist': plist}, 'candidates': candidates,
            'inputs': [{'path': n, 'sha256': d} for n, d in sorted(source.inputs.items())], 'issues': problems}


def derive(root, source_root=None, **selection):
    cfg = config(root)
    selected = cfg.get('ios_identity', {}) if not selection else selection
    if not isinstance(selected, dict) or set(selected) - {'project', 'target', 'configuration', 'plist'}:
        raise ValueError('invalid iOS identity target selection')
    value = source_root or cfg.get('ios')
    if not isinstance(value, (str, Path)) or not str(value):
        raise ValueError('confirmed iOS source root is required')
    source = (root / value).resolve(strict=True)
    if cfg.get('ios') and (root / cfg['ios']).resolve() != source:
        raise ValueError('bundle identity source differs from project configuration')
    result = resolve_source(source, **selected)
    target = cfg.get('target_bundle_id')
    if 'target_bundle_id' in cfg and (cfg.get('confirmed') is not True or not harmony_literal(target)):
        raise ValueError('target_bundle_id requires a confirmed compatible literal identity')
    expected = target if target is not None else result['source_bundle_id']
    if expected and not harmony_literal(expected):
        result['issues'].append('source ID is not HarmonyOS-compatible; explicitly confirm an alternative target_bundle_id; do not normalize it')
    ready = result['status'] == 'RESOLVED' and harmony_literal(expected)
    return {'schema_version': 1, 'policy': POLICY, **result, 'configured_selection': cfg.get('ios_identity', {}),
            'status': 'READY' if ready else 'BLOCKED', 'expected_bundle_id': expected,
            'identity_origin': 'confirmed-target-override' if target else 'ios-source'}


def prepare(root, source_root=None, **selection):
    result = derive(root, source_root, **selection)
    from runtime_view import atomic_json
    atomic_json(local(root, STATE), result)
    return result


def load(root, *, require_ready=True):
    stored = json.loads(local(root, STATE).read_bytes())
    current = derive(root, stored['source_root'], **stored['selection'])
    if current != stored:
        raise ValueError('bundle identity source/configuration changed; refresh Spec and reapprove affected Plan')
    if require_ready and current['status'] != 'READY':
        raise ValueError('bundle identity is unresolved: ' + '; '.join(current['issues']))
    return current


def reference(root):
    value = load(root)
    return {'path': STATE, 'sha256': sha256(local(root, STATE).read_bytes()).hexdigest(),
            'source_bundle_id': value['source_bundle_id'], 'expected_bundle_id': value['expected_bundle_id']}


def bind(root, inventory):
    if enabled(root):
        inventory['bundle_identity'] = reference(root)


def validate_binding(root, inventory):
    binding = inventory.get('bundle_identity')
    # Historical approvals without this protocol retain their original contract.
    if binding is None and inventory.get('status') == 'approved':
        if not enabled(root):
            return None
        authority = local(root, 'spec/baseline/ui-delivery-approved.json')
        previous = json.loads(authority.read_bytes()) if authority.is_file() else None
        if (config(root).get('bundle_identity_policy') != POLICY
                and previous == inventory and 'bundle_identity' not in previous):
            return None
    if binding is None and not enabled(root):
        return None
    current = reference(root)
    if binding != current:
        raise ValueError('Plan bundle identity is missing, stale or bound to another source')
    return load(root)


def json5_object(raw):
    # Reuse the installed, non-eval JSON5 parser and its SDK/Node fallback.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'i2h-verify/scripts'))
    from check2_identity import config_object
    return config_object(raw)


def target_bundle(root):
    app = json5_object(local(root, 'AppScope/app.json5').read_bytes()).get('app')
    if not isinstance(app, dict):
        raise ValueError('app.json5 needs an app object')
    return app.get('bundleName')


def bundle_span(text):
    token = re.compile(r'\s+|//[^\r\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}\[\],:]|[^\s{}\[\],:]+', re.S)
    tokens = [m for m in token.finditer(text) if not m[0].isspace() and not m[0].startswith(('//', '/*'))]
    found = []
    def walk(index, path, depth=0):
        if depth > 64 or index >= len(tokens):
            raise ValueError('unsupported app.json5 structure')
        item = tokens[index][0]
        if item == '{':
            index += 1
            while tokens[index][0] != '}':
                key = tokens[index][0].strip('"\'')
                if '\\' in key or tokens[index + 1][0] != ':':
                    raise ValueError('ambiguous app.json5 property')
                index = walk(index + 2, (*path, key), depth + 1)
                if tokens[index][0] == ',':
                    index += 1
            return index + 1
        if item == '[':
            index += 1
            while tokens[index][0] != ']':
                index = walk(index, (*path, '[]'), depth + 1)
                if tokens[index][0] == ',':
                    index += 1
            return index + 1
        if path == ('app', 'bundleName'):
            if item[:1] not in ('"', "'"):
                raise ValueError('bundleName must be a literal string')
            found.append(tokens[index].span())
        return index + 1
    if walk(0, ()) != len(tokens) or len(found) != 1:
        raise ValueError('app.bundleName needs one unambiguous property')
    return found[0]


def apply(root):
    value = load(root)
    if config(root).get('confirmed') is not True:
        raise ValueError('confirm Init configuration before applying source identity')
    approval = local(root, 'spec/baseline/ui-delivery-approved.json')
    if approval.exists():
        approved = json.loads(approval.read_bytes())
        if approved.get('bundle_identity') != reference(root):
            raise ValueError('existing approval needs a source-identity Plan increment before changing bundleName')
    path = local(root, 'AppScope/app.json5')
    raw = path.read_bytes()
    parsed = json5_object(raw)
    text = raw.decode('utf-8')
    start, end = bundle_span(text)
    expected = value['expected_bundle_id']
    changed = parsed.get('app', {}).get('bundleName') != expected
    if changed:
        updated = (text[:start] + json.dumps(expected) + text[end:]).encode('utf-8')
        check = json5_object(updated)
        parsed['app']['bundleName'] = expected
        if check != parsed or path.read_bytes() != raw:
            raise ValueError('identity update changed unrelated data or input changed')
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.bundle-id-', delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(updated)
                stream.flush()
                os.fsync(stream.fileno())
                temporary.chmod(path.stat().st_mode & 0o777)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
    return {'status': 'APPLIED' if changed else 'UNCHANGED', 'bundle_identity': reference(root),
            'target_bundle_name': expected, 'signing_profile_modified': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['inspect', 'prepare', 'check', 'apply'])
    parser.add_argument('--project-root', type=Path, default=Path.cwd())
    parser.add_argument('--source-root')
    for flag in ['xcode-project', 'target', 'configuration', 'plist']:
        parser.add_argument('--' + flag)
    args = parser.parse_args(argv)
    root = args.project_root.resolve(strict=True)
    selection = {k: getattr(args, k) for k in ['target', 'configuration', 'plist']}
    selection['project'] = args.xcode_project
    selection = {k: v for k, v in selection.items() if v is not None}
    try:
        if args.command in ('inspect', 'prepare'):
            function = prepare if args.command == 'prepare' else derive
            result = function(root, args.source_root, **selection)
        else:
            if selection or args.source_root:
                raise ValueError('selection changes require prepare and the normal Spec/Plan approval flow')
            result = apply(root) if args.command == 'apply' else load(root)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if result['status'] == 'BLOCKED' else 0
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(json.dumps({'status': 'BLOCKED', 'reason': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
