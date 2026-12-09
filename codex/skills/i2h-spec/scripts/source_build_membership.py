"""Read observed compiler inputs for one captured Xcode target/configuration/arch."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
import shlex

SELECTION = re.compile(r'[A-Za-z0-9_. -]+')
CLANG_SUFFIXES = {'.m', '.mm', '.c', '.cc', '.cpp', '.cxx'}
JOB = re.compile(r"SwiftDriver .*\(in target '([^']+)' from project '([^']+)'\)\s*")
TRIPLE = re.compile(r'([A-Za-z0-9_]+)-apple-ios\d+(?:\.\d+)*(?:-(simulator))?')


def _swift_job(text: str, file_list: Path, target: str, project: str,
               architecture: str, destination: str) -> dict:
    job = None
    contexts = []
    for line in text.splitlines():
        if line and not line[0].isspace():
            job = JOB.fullmatch(line)
        if not job or job.groups() != (target, project) or not line.lstrip().startswith('builtin-SwiftDriver -- '):
            continue
        arguments = shlex.split(line)[2:]
        if not any(arg.startswith('@/') and Path(arg[1:]).resolve() == file_list for arg in arguments):
            continue
        flags, triples = set(), []
        forwarded = False
        unsupported = False
        index = 1  # The observed executable is evidence only.
        while index < len(arguments):
            option = arguments[index]
            index += 1
            if option in {'-Xcc', '-Xfrontend', '-Xllvm', '-Xlinker'}:
                if index >= len(arguments):
                    raise ValueError('incomplete SwiftDriver forwarding option')
                forwarded |= option == '-Xfrontend' and arguments[index].startswith(('-D', '-target'))
                index += 1
            elif option in {'-target', '-D'}:
                if index >= len(arguments):
                    raise ValueError('incomplete SwiftDriver selection')
                value = arguments[index]
                index += 1
                if option == '-target':
                    triples.append(value)
                else:
                    flags.add(value)
            elif option.startswith('-D'):
                flags.add(option[2:])
            elif option.startswith('@') and Path(option[1:]).resolve() != file_list:
                unsupported = True
            elif option.startswith('-target-variant'):
                unsupported = True
        match = TRIPLE.fullmatch(triples[0]) if len(triples) == 1 else None
        simulator = destination.endswith('-iphonesimulator')
        if (not match or match[1] != architecture or bool(match[2]) != simulator
                or f' normal {architecture} ' not in job[0]):
            raise ValueError('SwiftDriver target triple does not match the selected build job')
        if not all(re.fullmatch(r'[A-Za-z_]\w*', flag, re.ASCII) for flag in flags):
            raise ValueError('unsupported SwiftDriver compilation flag')
        contexts.append({'triple': triples[0], 'defines': sorted(flags),
                         'conditions_resolvable': not (forwarded or unsupported)})
    if not contexts or any(context != contexts[0] for context in contexts):
        raise ValueError('successful build log must bind one consistent SwiftDriver job to the selected file list')
    return contexts[0]


def _source_path(root: Path, value: str) -> str | None:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('compiler inputs must be absolute paths')
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        return None
    if not resolved.is_file():
        raise ValueError(f'compiled source file is no longer available: {resolved}')
    return resolved.relative_to(root).as_posix()


def _source_bytes(path: Path, build_mtime_ns: int) -> tuple[str, int]:
    """Hash stable, pre-build bytes without weakening native build provenance."""
    if not path.is_file():
        raise ValueError(f'compiled source file is no longer available: {path}')
    before = path.stat()
    if before.st_mtime_ns > build_mtime_ns:
        raise ValueError(f'compiled source changed after the observed build: {path}')
    data = path.read_bytes()
    after = path.stat()
    identity = lambda stat: (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    if identity(before) != identity(after) or len(data) != before.st_size:
        raise ValueError(f'compiled source changed while validating its digest: {path}')
    return sha256(data).hexdigest(), before.st_mtime_ns


def _snapshot_source(root: Path, observed_root: Path, value: str, language: str,
                     build_mtime_ns: int, mapped: dict, excluded: dict) -> str | None:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('compiler inputs must be absolute paths')
    if path.is_relative_to(observed_root):
        relative = path.relative_to(observed_root)
        if '..' in relative.parts:
            raise ValueError(f'compiler input has parent traversal outside the source root: {path}')
        observed = path.resolve()
        if not observed.is_relative_to(observed_root):
            raise ValueError(f'compiled source symlink escapes the observed source root: {path}')
        source = (root / relative).resolve()
        if not source.is_relative_to(root):
            raise ValueError(f'source counterpart symlink escapes the original source root: {root / relative}')
        observed_digest, observed_mtime = _source_bytes(observed, build_mtime_ns)
        source_digest, source_mtime = _source_bytes(source, build_mtime_ns)
        if observed_digest != source_digest:
            raise ValueError(f'compiled source snapshot content does not match original source: {relative}')
        member = relative.as_posix()
        row = {'path': member, 'language': language, 'compiler_input': value,
               'observed_source': str(observed), 'source': str(source),
               'observed_sha256': observed_digest, 'source_sha256': source_digest,
               'observed_mtime_ns': observed_mtime, 'source_mtime_ns': source_mtime}
        previous = mapped.setdefault(member, row)
        if previous != row:
            raise ValueError(f'compiler input maps inconsistently to original source: {member}')
        return member
    # Existing direct-root inputs still use their original policy. The explicit
    # mapping is only an addition for files demonstrably beneath observed_root.
    if path.is_relative_to(root):
        relative = path.relative_to(root)
        if '..' in relative.parts or not path.resolve().is_relative_to(root):
            raise ValueError(f'compiler input escapes the original source root: {path}')
        member = _source_path(root, value)
        _source_bytes(path.resolve(), build_mtime_ns)
        return member
    excluded[value] = {'path': value, 'language': language, 'reason': 'outside_source_roots'}
    return None


def collect(root: Path, file_list: Path, build_log: Path, source_hash: str,
            compiled_source_root: Path | None = None) -> dict:
    """Cross-check native compiler evidence, optionally from an explicit source copy.

    A source-copy mapping never rewrites the native evidence. Each observed
    source must still exist, predate the build and match its original file byte
    for byte. Generated or external inputs remain outside the source selection.
    """
    root = root.resolve(strict=True)
    observed_root = compiled_source_root.expanduser().resolve(strict=True) if compiled_source_root is not None else None
    if observed_root is not None and not observed_root.is_dir():
        raise ValueError('compiled source root must be a directory')
    file_list = file_list.resolve(strict=True)
    build_log = build_log.resolve(strict=True)
    if file_list.suffix != '.SwiftFileList':
        raise ValueError('expected an Xcode .SwiftFileList')
    arch_dir = file_list.parent
    target_dir = arch_dir.parent.parent
    configuration_dir = target_dir.parent
    if (arch_dir.parent.name != 'Objects-normal' or target_dir.suffix != '.build'
            or configuration_dir.parent.suffix != '.build'):
        raise ValueError('compiler file list does not identify an Xcode target/configuration/architecture')
    target, architecture, destination = target_dir.stem, arch_dir.name, configuration_dir.name
    if not all(SELECTION.fullmatch(value) for value in (target, architecture, destination)):
        raise ValueError('invalid captured build selection')
    if not destination.endswith(('-iphoneos', '-iphonesimulator')):
        raise ValueError('compiler file list is not from an iPhone build configuration')
    log = build_log.read_bytes()
    file_list_bytes = file_list.read_bytes()
    text = log.decode('utf-8')
    target_marker = f"(in target '{target}' from project "
    if '** BUILD FAILED **' in text or '** BUILD SUCCEEDED **' not in text:
        raise ValueError('successful build log does not bind the selected Swift file list')
    context = _swift_job(text, file_list, target, configuration_dir.parent.stem, architecture, destination)
    build_mtime_ns = build_log.stat().st_mtime_ns
    if file_list.stat().st_mtime_ns > build_mtime_ns:
        raise ValueError('Swift file list changed after the observed build log')
    mapped, excluded = {}, {}
    def source_path(value: str, language: str) -> str | None:
        if observed_root is not None:
            return _snapshot_source(root, observed_root, value, language, build_mtime_ns, mapped, excluded)
        return _source_path(root, value)
    swift = set()
    for line in file_list_bytes.decode('utf-8-sig').splitlines():
        if value := line.strip().strip('"'):
            if Path(value).suffix != '.swift':
                raise ValueError('Swift file list contains a non-Swift input')
            if member := source_path(value, 'swift'):
                if (root / member).stat().st_mtime_ns > build_mtime_ns:
                    raise ValueError(f'compiled Swift source changed after the observed build: {member}')
                swift.add(member)
    clang = set()
    for line in text.splitlines():
        if not (line.startswith('CompileC ') and target_marker in line):
            continue
        fields = shlex.split(line.partition(target_marker)[0])
        if (len(fields) < 5 or fields[3:5] != ['normal', architecture]
                or (configuration_dir.name + '/' + target_dir.name) not in fields[1]
                or Path(fields[2]).suffix.lower() not in CLANG_SUFFIXES):
            continue
        if member := source_path(fields[2], 'clang'):
            clang.add(member)
    if observed_root is not None and not any(row['language'] == 'swift' for row in mapped.values()):
        raise ValueError('compiled source root did not match any Swift compiler inputs')
    result = {
        'schema_version': 2, 'target_input_sha256': source_hash,
        'target': target, 'project': configuration_dir.parent.stem,
        'architecture': architecture, 'configuration_destination': destination,
        'evidence_scope': 'observed_compiler_inputs', 'swift_driver': context,
        'swift_source_files': sorted(swift), 'clang_source_files': sorted(clang),
        'file_list': {'path': str(file_list), 'sha256': sha256(file_list_bytes).hexdigest()},
        'build_log': {'path': str(build_log), 'sha256': sha256(log).hexdigest()},
    }
    if observed_root is not None:
        result['source_snapshot_mapping'] = {
            'schema_version': 1, 'policy': 'explicit-root-byte-identical',
            'source_root': str(root), 'compiled_source_root': str(observed_root),
            'build_log_mtime_ns': build_mtime_ns,
            'files': [mapped[key] for key in sorted(mapped)],
            'excluded_compiler_inputs': [excluded[key] for key in sorted(excluded)],
        }
    return result
