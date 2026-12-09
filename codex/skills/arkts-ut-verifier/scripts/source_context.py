"""Bind a UT Feature manifest to its actual source platform and source files."""
from __future__ import annotations
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from feature_inputs import resolve_features


def anchor_blocks(path: Path) -> dict:
    # Feature specs use either YAML frontmatter or fenced YAML sections.
    import yaml
    text = path.read_text(encoding='utf-8-sig')
    blocks = re.findall(r'^```ya?ml\s*\n(.*?)^```\s*$', text, re.M | re.S)
    front = re.match(r'\A---\s*\n(.*?)\n---(?:\n|$)', text, re.S)
    if front:
        blocks.insert(0, front[1])
    anchors = {}
    for block in blocks:
        try:
            data = yaml.safe_load(block)
        except yaml.YAMLError as exc:
            raise ValueError(f'Invalid YAML in {path}: {exc}') from exc
        if not isinstance(data, dict):
            continue
        for platform in ('ios', 'android'):
            key = platform + '_source_anchors'
            if key not in data:
                continue
            if platform in anchors and anchors[platform] != data[key]:
                raise ValueError(f'Conflicting {key} in {path}')
            anchors[platform] = data[key]
    return anchors


def resolve_source_context(project_root: Path, scope: str | None = None,
                           source_platform: str | None = None,
                           source_root: Path | None = None) -> dict:
    manifest = resolve_features(project_root, scope)
    root = Path(manifest['project_root'])
    config_path = root / '.migbot/config.json'
    config = json.loads(config_path.read_text()) if config_path.is_file() else {}
    if not isinstance(config, dict):
        raise ValueError('Project configuration must be an object')
    configured = {key: config[key] for key in ('ios', 'android') if config.get(key)}
    if any(not isinstance(value, str) for value in configured.values()):
        raise ValueError('Source roots in project configuration must be path strings')
    evidence = {row['feature_id']: [
        {'path': name, 'sha256': sha256(Path(name).read_bytes()).hexdigest(),
         'anchors': anchor_blocks(Path(name))}
        for name in [row['feature_file'], *row['addendum_files']]]
        for row in manifest['features']}
    platforms = set(configured)
    platforms.update(p for documents in evidence.values() for document in documents for p in document['anchors'])
    if source_platform:
        platforms.add(source_platform)
    if len(platforms) != 1:
        raise ValueError('Missing or conflicting source platform: provide one consistent iOS or Android input')
    platform = platforms.pop()
    configured_root = configured.get(platform)
    def absolute(path):
        path = Path(path).expanduser()
        return (root / path).resolve() if not path.is_absolute() else path.resolve()
    if source_root is not None and configured_root and absolute(source_root) != absolute(configured_root):
        raise ValueError('Explicit source root conflicts with project configuration')
    selected_root = absolute(source_root or configured_root) if (source_root or configured_root) else None
    available = selected_root is not None and selected_root.is_dir()
    for row in manifest['features']:
        documents = evidence[row['feature_id']]
        row['source_documents'] = documents
        anchor_sets = [doc['anchors'][platform] for doc in documents if platform in doc['anchors']]
        row['source_anchors'] = anchor_sets[0] if anchor_sets else None
        row['source_files'] = []
        row['source_gaps'] = []
        if platform == 'ios':
            row['oracle_file'] = ''  # Never consume an Android oracle from a previous run.
            paths = []
            for anchors in anchor_sets:
                if not isinstance(anchors, dict):
                    raise ValueError(f"{row['feature_id']}: ios_source_anchors must be a mapping")
                values = anchors.get('primary_files', [])
                if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
                    raise ValueError(f"{row['feature_id']}: primary_files must be a list of paths")
                paths.extend(values)
                if 'primary_file' in anchors:
                    if not isinstance(anchors['primary_file'], str):
                        raise ValueError(f"{row['feature_id']}: primary_file must be a path")
                    paths.append(anchors['primary_file'])
            for raw in dict.fromkeys(paths):
                if not isinstance(raw, str) or not raw.strip() or Path(raw).is_absolute():
                    raise ValueError(f"{row['feature_id']}: source anchor must be a relative path")
                if '..' in Path(raw).parts:
                    raise ValueError(f"{row['feature_id']}: source anchor escapes the source root")
                if selected_root is None:
                    row['source_gaps'].append({'anchor': raw, 'reason': 'source_root_missing'})
                    continue
                path = (selected_root / raw).resolve()
                if not path.is_relative_to(selected_root):
                    raise ValueError(f"{row['feature_id']}: source anchor escapes the source root")
                if path.is_file():
                    row['source_files'].append({'anchor': raw, 'path': str(path),
                                                'sha256': sha256(path.read_bytes()).hexdigest()})
                else:
                    row['source_gaps'].append({'anchor': raw, 'reason': 'source_file_missing'})
            if not paths:
                row['source_gaps'].append({'reason': 'anchors_missing_discover_in_source'})
        row['source_status'] = 'READY_FOR_SOURCE_REVIEW' if available and not row['source_gaps'] else 'NEEDS_REVIEW'
    manifest['source_context'] = {
        'schema_version': 1, 'source_platform': platform,
        'source_root': str(selected_root) if selected_root else None,
        'source_root_available': available,
        'android_oracle_enabled': platform == 'android' and available,
        'config_path': str(config_path) if config_path.is_file() else None,
        'config_sha256': sha256(config_path.read_bytes()).hexdigest() if config_path.is_file() else None,
        'meaning': 'Input routing and file identity only; not a behavior review or a test result',
    }
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, required=True)
    parser.add_argument('--scope')
    parser.add_argument('--source-platform', choices=('ios', 'android'))
    parser.add_argument('--source-root', type=Path)
    args = parser.parse_args()
    try:
        result = resolve_source_context(args.project_root, args.scope, args.source_platform, args.source_root)
    except (OSError, ValueError, TypeError, ImportError) as exc:
        parser.exit(2, f'source_context: {exc}\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
