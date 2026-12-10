"""Source-scoped UI reuse suggestions, never an asset-equivalence verdict."""
import hashlib
import json
import re
from pathlib import Path

FACTS = ('system_symbol_fidelity', 'asset_icon_fidelity', 'text_style_fidelity',
         'button_surface_fidelity', 'style_candidates')


def reference(root, path):
    linked = any(part.is_symlink() for part in (path, *path.parents) if part != root and root in part.parents)
    if linked or not path.resolve().is_relative_to(root):
        raise ValueError('UI reuse candidate escapes the project or is a symbolic link')
    return {'path': path.relative_to(root).as_posix(),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def module_root(root, product):
    parts = Path(product).parts
    if 'src' not in parts:
        return None
    return root.joinpath(*parts[:parts.index('src')])


def _name(value):
    return re.sub(r'[^a-z0-9]', '', value.lower())


def discover(root, unit):
    """Find existing candidates for approved source facts; do not require glass/icons."""
    facts = []
    source = unit.get('source_obligations', {})
    for family in FACTS:
        for index, value in enumerate(source.get(family, [])):
            facts.append({'id': family + ':' + str(index), 'family': family, 'source': value})
    module = module_root(root, unit['output']['file'])
    candidates, gaps = [], []
    resources = module / 'src/main/resources' if module is not None else None
    media = sorted(resources.glob('*/media/*')) if resources is not None else []
    for fact in facts:
        if fact['family'] != 'system_symbol_fidelity':
            continue
        symbol = fact['source'].get('source_symbol')
        if not isinstance(symbol, str) or not symbol:
            continue
        matched = []
        for file in media:
            if not file.is_file() or file.suffix.lower() not in {'.svg', '.png', '.webp', '.jpg', '.jpeg'}:
                continue
            stem = re.sub(r'^(?:source_symbol_|symbol_|icon_)', '', file.stem, flags=re.I)
            exact = _name(stem) == _name(symbol)
            if not exact and not _name(stem).startswith(_name(symbol)):
                continue
            matched.append({'source_fact': fact['id'], 'requested_symbol': symbol,
                'kind': 'existing_artwork', 'name_relation': 'exact_name_only' if exact else 'related_variant_not_equivalent',
                **reference(root, file), 'equivalence_verified': False})
        # Bound discovery output, preserving the gap and not pretending full coverage.
        candidates.extend(sorted(matched, key=lambda r: (r['name_relation'] != 'exact_name_only', r['path']))[:8])
        if not any(r['name_relation'] == 'exact_name_only' for r in matched):
            gaps.append({'source_fact': fact['id'], 'reason': 'no exact-name artwork; inspect related variants or reuse/copy source artwork'})
        if len(matched) > 8:
            gaps.append({'source_fact': fact['id'], 'reason': 'candidate list bounded; additional assets were not projected'})
    if module is not None and facts:
        styles = []
        for file in sorted((module / 'src/main/ets').rglob('*.ets')):
            name = file.stem.lower()
            if not any(token in name for token in ('theme', 'style', 'modifier', 'artwork')):
                continue
            styles.append({'kind': 'existing_shared_implementation', **reference(root, file),
                           'equivalence_verified': False})
        candidates.extend(styles[:12])
        if len(styles) > 12:
            gaps.append({'reason': 'shared implementation list bounded; follow actual imports and source recipes'})
    if len(candidates) > 64:
        gaps.append({'reason': 'candidate projection capped at 64; source facts remain complete'})
    return {'schema_version': 1, 'source_facts': facts, 'candidates': candidates[:64], 'gaps': gaps,
            'source_recipes': unit.get('native_style_recipes', []),
            'candidate_is_not_equivalent': True, 'requires_glass_without_source_evidence': False}


def product_resources(root, path):
    """Bind static resource references in real product code across all qualifiers.

    Dynamic resource expressions still require explicit --target-file dependencies.
    This is conservative dependency discovery, not a compiler or rendering proof.
    """
    module = module_root(root, path.relative_to(root).as_posix())
    if module is None or path.suffix not in {'.ets', '.ts', '.js', '.mjs'}:
        return set()
    resources = module / 'src/main/resources'
    names = set()
    for kind, name in re.findall(r'''\$r\(\s*['"]app\.(media|color|float|string)\.([A-Za-z0-9_]+)['"]\s*\)''', path.read_text()):
        if kind == 'media':
            files = resources.glob('*/media/' + name + '.*')
        else:
            files = []
            # Element filenames are not the resource identity. Match kind/name.
            for file in resources.glob('*/element/*.json'):
                reference(root, file)
                value = json.loads(file.read_text())
                entries = value.get(kind, []) if isinstance(value, dict) else []
                if any(isinstance(row, dict) and row.get('name') == name for row in entries):
                    files.append(file)
        for file in files:
            if file.is_file():
                names.add(reference(root, file)['path'])
    return names


def validate_choices(task, review):
    facts = task['basis'].get('ui_reuse_context', {}).get('source_facts', [])
    if not facts:
        return False
    rows = review.get('realization_choices')
    if (not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows)
            or sorted(r.get('id', '') for r in rows) != sorted(f['id'] for f in facts)):
        raise ValueError('record a realization choice for every bound source style fact exactly once')
    targets = {r['path'] for r in task['basis']['targets']}
    methods = {'existing_asset', 'source_asset', 'shared_implementation', 'native_configuration', 'custom_render', 'pending'}
    for row in rows:
        if (set(row) != {'id', 'method', 'target_refs', 'reason'} or row['method'] not in methods
                or not isinstance(row['reason'], str) or not row['reason'].strip()
                or not isinstance(row['target_refs'], list) or not row['target_refs']
                or any(not isinstance(n, str) or n not in targets for n in row['target_refs'])):
            raise ValueError('realization choice needs a method, source-based reason and actual bound target files')
    return any(row['method'] == 'pending' for row in rows)
