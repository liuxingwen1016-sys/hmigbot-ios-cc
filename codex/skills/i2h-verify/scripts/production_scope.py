"""Opt-in, project-bound production directories, not a verified compiler graph."""
import hashlib
import json
from pathlib import Path, PurePosixPath

from verify_json5 import config_object

DEFAULT_SCOPE = '.migbot/verify-production-scope.json'
BASIS = 'configured_production_modules_v1'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':')).encode()).hexdigest()


def confined(root, value, *, base=None):
    if (not isinstance(value, str) or not value or '\\' in value
            or any(ord(c) < 32 for c in value) or PurePosixPath(value).is_absolute()):
        raise ValueError('production scope requires a project-relative path')
    path = (base or root) / value
    # Check lexical ancestors before resolve so an in-root alias is not accepted.
    for part in [path, *path.parents]:
        if part == root:
            break
        if part.is_symlink():
            raise ValueError('production scope contains a symbolic-link ancestor')
    path = path.resolve()
    path.relative_to(root)
    return path


def scope_path(root, requested=None):
    root = Path(root).resolve()
    standard = root / DEFAULT_SCOPE
    active = standard.exists() or standard.is_symlink()
    if requested is None:
        return confined(root, DEFAULT_SCOPE) if active else None
    selected = confined(root, requested)
    if active and selected != confined(root, DEFAULT_SCOPE):
        raise ValueError('explicit production scope conflicts with the active project scope')
    return selected


def resolve(root, requested=None):
    root = Path(root).resolve()
    selected = scope_path(root, requested)
    if selected is None:
        return None
    inputs = {}

    def read(path, *, required=False):
        relative = path.relative_to(root).as_posix()
        path = confined(root, relative)
        if not path.exists():
            if required:
                raise ValueError('required production configuration is missing: ' + relative)
            entry = {'path': relative, 'sha256': None}
            value = None
        else:
            if not path.is_file():
                raise ValueError('production configuration is not a regular file: ' + relative)
            raw = path.read_bytes()
            entry = {'path': relative, 'sha256': hashlib.sha256(raw).hexdigest()}
            value = raw
        if relative in inputs and inputs[relative] != entry:
            raise ValueError('production configuration changed during scope discovery')
        inputs[relative] = entry
        return value

    def obj(path, *, required=False):
        raw = read(path, required=required)
        return config_object(raw) if raw is not None else None

    declaration = obj(selected, required=True)
    if (set(declaration) != {'schema_version', 'mode', 'project_root', 'extra_source_roots'}
            or type(declaration['schema_version']) is not int or declaration['schema_version'] != 1
            or declaration['mode'] != 'configured-modules'
            or declaration['project_root'] != str(root)
            or not isinstance(declaration['extra_source_roots'], list)):
        raise ValueError('invalid production scope schema, mode or project root')
    # Bind the absence of an active default even when using a custom scope.
    if selected != root / DEFAULT_SCOPE:
        read(root / DEFAULT_SCOPE)
    profile = obj(root / 'build-profile.json5', required=True)
    modules = profile.get('modules')
    if not isinstance(modules, list) or not modules:
        raise ValueError('production scope requires the complete configured modules list')
    named, paths, module_rows, directories = set(), set(), [], set()
    for module in modules:
        if (not isinstance(module, dict) or not isinstance(module.get('name'), str)
                or not module['name'] or module['name'] in named):
            raise ValueError('invalid or duplicate configured production module')
        path = confined(root, module.get('srcPath'))
        if path in paths or not path.is_dir():
            raise ValueError('configured production module is missing or duplicated')
        descriptor = obj(path / 'src/main/module.json5', required=True).get('module')
        if not isinstance(descriptor, dict) or descriptor.get('name') != module['name']:
            raise ValueError('configured module and actual module descriptor disagree')
        obj(path / 'build-profile.json5')
        named.add(module['name']); paths.add(path); directories.add(path)
        module_rows.append({'name': module['name'], 'path': path.relative_to(root).as_posix()})
    for value in declaration['extra_source_roots']:
        path = confined(root, value)
        if not path.is_dir() or path in directories:
            raise ValueError('extra production source directory is missing or duplicated')
        directories.add(path)

    opaque = []
    queue = [root, *sorted(directories)]
    seen = set()
    while queue:
        directory = queue.pop(0)
        if directory in seen:
            continue
        seen.add(directory)
        package = obj(directory / 'oh-package.json5')
        if package is None:
            continue
        dependencies = package.get('dependencies', {})
        if not isinstance(dependencies, dict):
            raise ValueError('production dependencies must be an object')
        for value in dependencies.values():
            if not isinstance(value, str) or not value:
                raise ValueError('production dependency must be a concrete string')
            local = value[5:] if value.startswith('file:') else value if value.startswith('.') else None
            if local is None:
                continue  # Registry dependencies retain the existing third-party boundary.
            path = confined(root, local, base=directory)
            if path.is_dir():
                directories.add(path)
                queue.append(path)
            elif path.is_file() and path.suffix == '.har':
                read(path, required=True)
                opaque.append(path.relative_to(root).as_posix())
            else:
                raise ValueError('local production dependency is missing or unsupported')
    result = {'schema_version': 1, 'project_root': str(root),
              'scope_file': inputs[selected.relative_to(root).as_posix()],
              'modules': sorted(module_rows, key=lambda r: (r['name'], r['path'])),
              'source_roots': sorted(p.relative_to(root).as_posix() for p in directories),
              'config_inputs': sorted(inputs.values(), key=lambda r: r['path']),
              'opaque_dependencies': sorted(set(opaque))}
    return {**result, 'sha256': digest(result)}


def validate(root, source_scope):
    """Recompute authority and full source inventory; a declared subset is not proof."""
    from ios_static_analyzer import IOSStaticAnalyzer, InputFailure
    contract = source_scope.get('production_scope')
    if not isinstance(contract, dict) or not isinstance(contract.get('scope_file'), dict):
        raise ValueError('complete production scope binding is required')
    requested = contract['scope_file']['path']
    analyzer = IOSStaticAnalyzer(str(root), production_scope=requested)
    try:
        inventory = analyzer.inventory()
    except InputFailure as error:
        raise ValueError('current production scope cannot be completely replayed: ' + str(error)) from error
    if analyzer.production_contract != contract:
        raise ValueError('production scope or configuration differs from current authority')
    files = [{'path': p, 'sha256': signature[0]} for p, signature in sorted(inventory.items())]
    if source_scope['files'] != files or source_scope.get('inventory_sha256') != digest(files):
        raise ValueError('production source collection or bytes differ from the complete current inventory')
