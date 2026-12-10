"""Source-bound model design review on the existing dispatch archive chain.

This validates identities and coverage, never UI semantics or native evidence.
"""
import json
import re
from pathlib import Path

from .ios_ui_dispatch import (append_event, checked_artifact, dispatch_root, events, json_bytes,
    load_inventory_bytes, locked, project_relative, read_prepared, save_directory,
    select_unit, sha256, store_artifact, _project_file)

POLICY = 'ui-first-v1'
DIMENSIONS = ('layout_and_scroll', 'safe_area', 'bars_and_tools', 'icons_and_artwork',
              'typography_color_spacing', 'states_and_presentation', 'no_design_regression')


def responsibility(unit):
    return {'policy': POLICY, 'unit_id': unit['unit_id'], 'page_id': unit['page_id'],
            'owner': unit['output'], 'required_states': unit['required_states'],
            'presentation': unit.get('presentation_role', 'page'),
            'feature_assignment_does_not_remove_ui_responsibility': True}


def _ref(root, path):
    return {'path': project_relative(root, path), 'sha256': sha256(path.read_bytes())}


def _read(root, ref):
    return json.loads(checked_artifact(_project_file(root, ref['path']), ref['sha256']))


def _basis(root, records, dispatch_id, target_files, *, version=1, reuse_context=None):
    prepared, packet, _ = read_prepared(root, records, dispatch_id)
    _, inventory, raw = load_inventory_bytes(root, None)
    if sha256(raw) != packet['inventory_source']['sha256']:
        raise ValueError('design review inventory is not current approved authority')
    unit = select_unit(inventory, prepared['unit_id'])
    from .ios_inventory_resolution import inventory_source_root
    source_root = inventory_source_root(root, inventory)
    inputs = []
    for row in packet['required_inputs']:
        checked_artifact(_project_file(root, row['object']), row['sha256'])
        if row['kind'] in {'ios_source', 'ios_source_proof'}:
            checked_artifact(_project_file(source_root, row['path']), row['sha256'])
        elif row['kind'] in {'screenshot_png', 'view_tree_json', 'page_ui_contract'}:
            checked_artifact(_project_file(root, row['path']), row['sha256'])
        inputs.append({k: row[k] for k in ('input_id', 'kind', 'path', 'sha256')})
    names = set(target_files)
    names.add(unit['output']['file'])
    from .contract_conversion import _host_dependencies
    names.update(_host_dependencies(root, unit))
    # Bind existing relative product dependencies, without imposing target UI syntax.
    queue = list(names)
    while queue:
        name = queue.pop()
        path = _project_file(root, name)
        if not path.is_file() or path.suffix not in {'.ets', '.ts', '.js', '.mjs'}:
            continue
        for relative in re.findall(r'''(?:from\s*|import\s*)['"](\.[^'"\n]+)['"]''', path.read_text()):
            base = path.parent / relative
            candidates = [base, *[Path(str(base) + suffix) for suffix in ('.ets', '.ts', '.js', '.mjs')],
                          base / 'Index.ets', base / 'index.ts']
            selected = next((f for f in candidates if f.is_file()), None)
            if selected is not None:
                selected = project_relative(root, _project_file(root, str(selected)))
                if selected not in names:
                    names.add(selected)
                    queue.append(selected)
        if version >= 2:
            from .ui_reuse_context import product_resources
            names.update(product_resources(root, path))
    targets = []
    for name in sorted(names):
        path = _project_file(root, name)
        if project_relative(root, path) != name or not path.is_file():
            raise ValueError('design target must be an existing project-relative product file')
        targets.append(_ref(root, path))
    expected = unit.get('page_ui_contract', {}).get('source_expectations', {})
    requirements = sorted(set(['dimension:' + v for v in DIMENSIONS]
        + ['state:' + v['state_id'] for v in unit['required_states']]
        + ['obligation:' + v for v in expected.get('obligations', [])]))
    extra = {}
    if version >= 2:
        from .ui_reuse_context import discover
        context = reuse_context if reuse_context is not None else packet.get('ui_reuse_context')
        if context is None:
            context = discover(root, unit)
        extra['ui_reuse_context'] = context
    return {**extra, 'responsibility': responsibility(unit), 'inventory': packet['inventory_source'],
            'inputs': inputs, 'source_expectations': expected, 'targets': targets,
            'requirements': requirements}, prepared, packet


def _load_task(root, records, ref):
    if not any(r.get('event') == 'ui_design_task' and r.get('task') == ref for r in records):
        raise ValueError('design task was not issued by the dispatch chain')
    task = _read(root, ref)
    if task.get('schema_version') not in {1, 2}:
        raise ValueError('unsupported UI design task version')
    for row in task['basis'].get('ui_reuse_context', {}).get('candidates', []):
        if 'object' in row:
            checked_artifact(_project_file(root, row['object']), row['sha256'])
    for row in task['input_objects'] + task['target_objects']:
        checked_artifact(_project_file(root, row['object']), row['sha256'])
    current, _, _ = _basis(root, records, task['dispatch_id'], [r['path'] for r in task['basis']['targets']],
                             version=task['schema_version'], reuse_context=task['basis'].get('ui_reuse_context'))
    if task['basis'] != current or task['basis_sha256'] != sha256(json_bytes(current)):
        raise ValueError('design source, scope, owner or target changed; review affected UI again')
    return task


def _validate_review(task, value):
    fields = {'schema_version', 'task_sha256', 'reviewer', 'checks'}
    if task['basis'].get('ui_reuse_context', {}).get('source_facts'):
        fields.add('realization_choices')
    if (not isinstance(value, dict) or set(value) != fields
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or value['task_sha256'] != sha256(json_bytes(task))):
        raise ValueError('design review must bind the exact issued task without native verdict fields')
    reviewer = value['reviewer']
    if (not isinstance(reviewer, dict) or set(reviewer) != {'kind', 'model', 'run_id'}
            or reviewer['kind'] != 'model' or any(not isinstance(reviewer[k], str) or not reviewer[k].strip()
                                                     for k in ('model', 'run_id'))):
        raise ValueError('record the actual model and review run identity')
    rows = value['checks']
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError('design checks must be structured rows')
    if sorted(r.get('id', '') for r in rows) != task['basis']['requirements']:
        raise ValueError('review every source obligation, required state and design dimension exactly once')
    sources = {r['input_id'] for r in task['basis']['inputs']}
    targets = {r['path'] for r in task['basis']['targets']}
    for row in rows:
        if (set(row) != {'id', 'status', 'detail', 'source_refs', 'target_refs'}
                or row['status'] not in {'PASS', 'FAIL', 'UNRESOLVED'}
                or not isinstance(row['detail'], str) or not row['detail'].strip()):
            raise ValueError('design verdict requires a reason; missing evidence remains UNRESOLVED')
        for key, allowed in [('source_refs', sources), ('target_refs', targets)]:
            refs = row[key]
            if not isinstance(refs, list) or not refs or any(not isinstance(r, str) or r not in allowed for r in refs):
                raise ValueError('design evidence reference is outside the bound input/product scope')
    from .ui_reuse_context import validate_choices
    pending = validate_choices(task, value)
    return 'DESIGN_REVIEWED' if not pending and all(r['status'] == 'PASS' for r in rows) else 'DESIGN_REPAIR_REQUIRED'


def _enabled(root, records):
    return (any(r.get('event') == 'ui_design_task' for r in records)
            or any(read_prepared(root, records, r['dispatch_id'])[1].get('ui_execution_policy')
                   for r in records if r.get('event') == 'prepare'))


def _review_basis(task):
    """Advisory candidates do not change source criteria or selected product bytes."""
    basis = dict(task['basis'])
    context = basis.pop('ui_reuse_context', {})
    facts, recipes = context.get('source_facts', []), context.get('source_recipes', [])
    if facts or recipes:
        basis['source_realization_criteria'] = {'source_facts': facts, 'source_recipes': recipes}
    return basis


def unit_status(root, records, dispatch_id):
    prepared, packet, _ = read_prepared(root, records, dispatch_id)
    tasks = [r for r in records if r.get('event') == 'ui_design_task' and r.get('dispatch_id') == dispatch_id]
    if not tasks:
        active = _enabled(root, records)
        return {'status': 'DESIGN_REVIEW_PENDING' if active else 'LEGACY_NOT_REVIEWED',
                'policy': POLICY if active else None, 'native_visual': 'NOT_VERIFIED'}
    ref = tasks[-1]['task']
    try:
        task = _load_task(root, records, ref)
        # Equal source/target basis can reuse an earlier attempt's genuine review.
        reviews = []
        for row in records:
            if row.get('event') != 'ui_design_review':
                continue
            try:
                reviewed = _load_task(root, records, row['task'])
            except (ValueError, OSError, KeyError, TypeError):
                continue  # Invalid historical evidence never grants admission.
            if _review_basis(reviewed) == _review_basis(task):
                reviews.append(row)
        if not reviews:
            return {'status': 'DESIGN_REVIEW_PENDING', 'policy': POLICY, 'task': ref, 'native_visual': 'NOT_VERIFIED'}
        event = reviews[-1]
        old_task = _load_task(root, records, event['task'])
        review = _read(root, event['review'])
        status = _validate_review(old_task, review)
        return {'status': status, 'policy': POLICY, 'task': ref, 'review': event['review'],
                'checks': review['checks'],
                **({'realization_choices': review['realization_choices']} if 'realization_choices' in review else {}),
                'reused': event['task'] != ref, 'native_visual': 'NOT_VERIFIED'}
    except (ValueError, OSError, KeyError, TypeError) as error:
        return {'status': 'DESIGN_REVIEW_STALE', 'policy': POLICY, 'detail': str(error), 'native_visual': 'NOT_VERIFIED'}


def task(root, dispatch_id, target_files=()):
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        basis, prepared, packet = _basis(root, records, dispatch_id, target_files, version=2)
        for candidate in basis['ui_reuse_context']['candidates']:
            if 'object' not in candidate:
                path = _project_file(root, candidate['path'])
                saved = store_artifact(folder, candidate['sha256'], checked_artifact(path, candidate['sha256']), path.suffix)
                candidate['object'] = project_relative(root, saved)
        objects = []
        for row in basis['targets']:
            path = _project_file(root, row['path'])
            obj = store_artifact(folder, row['sha256'], checked_artifact(path, row['sha256']), path.suffix)
            objects.append({**row, 'object': project_relative(root, obj)})
        value = {'schema_version': 2, 'kind': 'ui-design-task', 'dispatch_id': dispatch_id,
                 'packet_sha256': prepared['packet_sha256'], 'basis': basis,
                 'basis_sha256': sha256(json_bytes(basis)), 'target_objects': objects,
                 'input_objects': packet['required_inputs'], 'native_visual': 'NOT_VERIFIED',
                 'review_instructions': 'Review each source style realization. Prefer equivalent source artwork and existing shared theme/style; '
                     'explain any necessary custom rendering. Inspect glyph contour, stroke, fill, visible size and state, '
                     'button grouping/backplate, layout, colors and typography individually. Whole-screen pHash/MAE is diagnostic only. '
                     'Preserve unknowns and actual native verification pending; design review cannot prove a rendered page.'}
        raw = json_bytes(value)
        destination = folder / dispatch_id / 'design-reviews' / sha256(raw)
        if not destination.exists():
            destination.parent.mkdir(exist_ok=True)
            save_directory(destination, {'task.json': raw})
        ref = _ref(root, destination / 'task.json')
        if not any(r.get('event') == 'ui_design_task' and r.get('task') == ref for r in records):
            append_event(folder, records, {'event': 'ui_design_task', 'dispatch_id': dispatch_id, 'task': ref})
        return {'status': 'UI_IMPLEMENTED', 'meaning': 'target files bound; implementation claim, not design/native PASS',
                'task': ref, 'design_review': unit_status(root, events(folder), dispatch_id), 'native_visual': 'NOT_VERIFIED'}


def archive(root, task_path, review_path):
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        ref = _ref(root, _project_file(root, task_path))
        issued = _load_task(root, records, ref)
        raw = _project_file(root, review_path).read_bytes()
        value = json.loads(raw)
        status = _validate_review(issued, value)
        destination = _project_file(root, task_path).parent / sha256(raw)
        if not destination.exists():
            save_directory(destination, {'review.json': raw})
        review_ref = _ref(root, destination / 'review.json')
        if not any(r.get('event') == 'ui_design_review' and r.get('task') == ref and r.get('review') == review_ref for r in records):
            append_event(folder, records, {'event': 'ui_design_review', 'dispatch_id': issued['dispatch_id'],
                'task': ref, 'review': review_ref, 'basis_sha256': issued['basis_sha256']})
        return {'status': status, 'review': review_ref, 'native_visual': 'NOT_VERIFIED', 'acceptance_complete': False}


def progress(root):
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        try:
            _, inventory, raw = load_inventory_bytes(root, None)
        except (ValueError, OSError) as error:
            if _enabled(root, records):
                raise ValueError('UI-first authority cannot be replayed') from error
            return None  # Original legacy authority/G1 still reports its error.
        from .ios_ui_dispatch import attempts_for_inventory
        attempts, _ = attempts_for_inventory(root, records, sha256(raw))
        rows = []
        for unit in inventory['units']:
            if unit.get('required') is False:
                continue
            current = attempts.get(unit['unit_id'], [])
            status = unit_status(root, records, current[-1]['dispatch_id']) if current else {
                'status': 'UI_NOT_IMPLEMENTED', 'policy': None, 'native_visual': 'NOT_VERIFIED'}
            rows.append({'unit_id': unit['unit_id'], 'responsibility': responsibility(unit), **status})
        enabled = _enabled(root, records)
        pending = [r for r in rows if r['status'] != 'DESIGN_REVIEWED']
        return {'policy': POLICY, 'enabled': enabled, 'units': rows, 'pending_units': [r['unit_id'] for r in pending],
                'design_complete': enabled and not pending, 'native_visual': 'NOT_VERIFIED', 'acceptance_complete': False}


def require_for_claims(root, pages=(), features=()):
    """Both manifest generation and application must consume fresh UI responsibility."""
    current = progress(root)
    if not current or not current['enabled']:
        return  # Historical claims keep their original protocol.
    selected = []
    for row in current['units']:
        page = row['responsibility']['page_id']
        number = re.match(r'page_(\d+)_', page)
        aliases = {row['unit_id'], page}
        if number:
            aliases.update({number[1], str(int(number[1]))})
        if features or aliases.intersection(pages):
            selected.append(row)
    if any(r['status'] != 'DESIGN_REVIEWED' for r in selected):
        raise ValueError('UI-first completion requires fresh per-page design reviews, including Feature-owned embedded UI')
