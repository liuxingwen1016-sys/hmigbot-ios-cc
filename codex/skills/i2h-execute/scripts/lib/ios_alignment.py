"""Approved UI alignment supplements without replacing the frozen UI inventory."""
from __future__ import annotations

from hashlib import sha256
import json
import re
from pathlib import Path

from .ios_ui_delivery_gate import _project_file

VERSION = 'ios-check3-alignment-v1'
PLAN = 'baseline/plans/check3-alignment-obligations.json'
SAFE_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}')
METHODS = {
    'tab_surface': 'native-tab-appearance-and-selection-v1',
    'navigation_title': 'visible-title-centered-in-active-navigation-v1',
    'row_gap': 'same-business-row-ink-v1',
    'confirmation_surface': 'native-confirmation-style-v1',
}
NATIVE_SURFACES = {'tab_surface', 'confirmation_surface'}
TAB_FEATURES = ('outer_capsule', 'outline', 'translucency', 'selected_background')
STYLE_ASPECTS = {'material', 'icons', 'layout'}
INSTRUCTIONS = {
    'tab_surface': (
        'Implement the shared tab owner first. Match the outer capsule, outline, translucent surface and selected background in the approved iOS frames.',
        'Use the actual signed HAP light and dark frames to review material and rendering branch. Exercise the real tab and confirm selection using original trees.',
    ),
    'navigation_title': (
        'Match the visible title center in the approved navigation viewport. Keep the original navigation and Back behavior.',
    ),
    'row_gap': (
        'Match the visible label and value edges in one business row. Verify active native siblings and intact glyphs. Preserve the existing projection and 4.0 pt tolerance.',
    ),
    'confirmation_surface': (
        'Read the specified state section and bound original image/tree. Match the popup anchor, arrow direction, '
        'panel, title, body and action, keeping native frames separate from rendered estimates and system defaults.',
        'On the first signed package, capture this exact approved state. Record paired-image arrow and text '
        'observations and replay the real dismissal with unchanged data before advancing visual acceptance.',
    ),
}


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def digest(value):
    return sha256(value).hexdigest()


def read_ref(root, ref):
    raw = _project_file(root, ref['path']).read_bytes()
    if digest(raw) != ref['sha256'].removeprefix('sha256:'):
        raise ValueError(f"alignment evidence digest mismatch: {ref['path']}")
    return raw


def _source_evidence(root, baseline):
    result = {}
    for name, path, expected in (
        ('image', 'png_path', 'png_sha256'), ('tree', 'ui_json_path', 'ui_json_sha256'),
    ):
        ref = {'path': baseline[path], 'sha256': baseline[expected]}
        read_ref(root, ref)
        result[name] = ref
    return result


def _style_sections(root, rows, frames, tasks):
    """Bind a source Spec section to a formal comparison and its implementation owner."""
    if not isinstance(rows, list) or not rows:
        raise ValueError('style_sections must be a nonempty array')
    shared_tabs = {(task['owner_unit'], binding['comparison_id'])
                   for task in tasks if task['kind'] == 'tab_surface'
                   for binding in task['comparison_bindings']}
    sections = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'owner_unit', 'comparison_id', 'aspects', 'spec'}:
            raise ValueError('style section requires owner_unit, comparison_id, aspects and spec')
        owner, cid, aspects, spec = (row[name] for name in ('owner_unit', 'comparison_id', 'aspects', 'spec'))
        if not isinstance(owner, str) or not isinstance(cid, str) or cid not in frames:
            raise ValueError('style section requires an approved comparison and owner')
        key = owner, cid
        pair, frame = frames[cid]
        if (key in sections or pair.get('arrival_mode') != 'formal' or not pair.get('target_observation')
                or (owner not in pair['implementation_units'] and key not in shared_tabs)):
            raise ValueError('duplicate style section or style owner outside the approved comparison')
        if (not isinstance(aspects, list) or not aspects
                or any(not isinstance(value, str) or value not in STYLE_ASPECTS for value in aspects)
                or len(set(aspects)) != len(aspects)):
            raise ValueError('style aspects must be distinct material, icons or layout entries')
        if (not isinstance(spec, dict) or set(spec) != {'path', 'sha256', 'lines'}
                or not isinstance(spec['sha256'], str)
                or not re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}', spec['sha256'])):
            raise ValueError('style section requires a digest-bound Spec line range')
        path = _project_file(root, spec['path'])
        if not path.is_relative_to(root / 'spec/baseline/ui') or path.suffix != '.md':
            raise ValueError('style section must be Markdown under spec/baseline/ui')
        lines = read_ref(root, spec).decode().splitlines()
        interval = spec['lines']
        heading = re.compile(r'#{2,6} ' + re.escape(cid))
        if (not isinstance(interval, list) or len(interval) != 2
                or any(type(index) is not int for index in interval)
                or not 1 <= interval[0] < interval[1] <= len(lines)
                or not heading.fullmatch(lines[interval[0] - 1].strip())
                or not any(line.strip() for line in lines[interval[0]:interval[1]])
                or any(match[1] in frames for line in lines[interval[0]:interval[1]]
                       if (match := re.fullmatch(r'#{2,6} (.+)', line.strip())))):
            raise ValueError('style Spec range must contain only its named approved comparison section')
        sections[key] = {
            **row, 'spec': {**spec, 'path': path.relative_to(root).as_posix()},
            'pair_id': pair['pair_id'], 'page_id': pair['page_id'], 'state_id': pair['state_id'],
            'ios_region_px': frame.get('ios_region_px'), 'source': _source_evidence(root, pair['baseline']),
        }
    return [sections[key] for key in sorted(sections)]


def style_sections_for_comparison(plan, comparison_id):
    return [row for row in plan.get('style_sections', []) if row['comparison_id'] == comparison_id]


def style_context_hashes(sections):
    return {row['spec']['sha256'].removeprefix('sha256:') for row in sections}


def build_plan(root, scope_path, intent, *, include_tab_tint_defaults=False):
    root = root.resolve()
    scope_path = _project_file(root, str(scope_path))
    raw = scope_path.read_bytes()
    scope = json.loads(raw)
    inventory_ref = {'path': scope['inventory_path'], 'sha256': scope['inventory_sha256']}
    inventory = json.loads(read_ref(root, inventory_ref))
    if (scope.get('schema_version') != 2 or scope.get('status') != 'READY'
            or inventory.get('status') != 'approved' or not inventory.get('approval', {}).get('confirmation_ref')
            or not isinstance(intent, dict) or intent.get('schema_version') != 1
            or not isinstance(intent.get('obligations'), list)
            or not (intent['obligations'] or 'style_sections' in intent or 'visual_standard' in intent
                    or 'item_policy' in intent)):
        raise ValueError('alignment requires a ready frozen scope and approved UI inventory')
    approved_pairs = [(row['verification_id'], row['owner'], row['page_id'], row['state_id'])
                      for row in inventory['verification_states']]
    scope_pairs = [(row['pair_id'], row['unit_id'], row['page_id'], row['state_id']) for row in scope['pairs']]
    if (len({row[0] for row in approved_pairs}) != len(approved_pairs)
            or len({row[0] for row in scope_pairs}) != len(scope_pairs)
            or set(scope_pairs) != set(approved_pairs)):
        raise ValueError('alignment scope must cover the entire approved pair set exactly once')
    from .ios_stage1_scope import build_scope_from_inventory
    current = build_scope_from_inventory(root, None)
    if scope != {**current, 'source_sha256': scope['source_sha256']}:
        raise ValueError('alignment reference scope differs from the approved comparison topology')
    approved_units = {row['unit_id']: row for row in inventory['units']}
    frames = {}
    for pair in scope['pairs']:
        for frame in pair['comparisons']:
            if frame['comparison_id'] in frames:
                raise ValueError('duplicate alignment comparison')
            frames[frame['comparison_id']] = (pair, frame)

    tasks = []
    ids = set()
    checks = set()
    for row in intent['obligations']:
        kind, name, owner, target_ids = (row[key] for key in ('kind', 'id', 'owner_unit', 'comparisons'))
        expected = {'kind', 'id', 'owner_unit', 'comparisons'}
        detail = {'tab_surface': 'tab_ids', 'navigation_title': 'title', 'row_gap': 'labels',
                  'confirmation_surface': 'style'}.get(kind)
        if (detail is None or set(row) != (expected | {detail}) or not SAFE_ID.fullmatch(name)
                or name in ids or owner not in approved_units or not isinstance(target_ids, list)
                or not target_ids or len(set(target_ids)) != len(target_ids)):
            raise ValueError('invalid alignment obligation identity, owner, or field set')
        ids.add(name)
        values = row[detail]
        if kind == 'confirmation_surface':
            if len(target_ids) != 1:
                raise ValueError('confirmation style requires its own approved state and comparison')
        elif kind == 'navigation_title':
            if not isinstance(values, str) or not values.strip():
                raise ValueError('navigation title must be nonempty')
        elif (not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values)
              or len(set(values)) != len(values) or (kind == 'row_gap' and len(values) != 2)
              or (kind == 'tab_surface' and (len(values) < 2 or not all(SAFE_ID.fullmatch(v) for v in values)))):
            raise ValueError(f'invalid alignment selectors: {name}')
        binding = []
        for cid in target_ids:
            pair, frame = frames[cid]
            key = (cid, kind, tuple(values) if kind == 'row_gap' else None)
            if key in checks:
                raise ValueError(f'duplicate alignment obligation for {cid}')
            checks.add(key)
            if (pair.get('arrival_mode') != 'formal' or not pair.get('target_observation')
                    or (kind != 'tab_surface' and owner not in pair['implementation_units'])):
                raise ValueError(f'alignment comparison does not bind a formal approved owner/state: {cid}')
            if kind == 'confirmation_surface':
                from .ios_confirmation_style import derive_style
                values = derive_style(root, pair, frame, values)
            binding.append({
                'comparison_id': cid, 'pair_id': pair['pair_id'], 'unit_id': pair['unit_id'],
                'state_id': pair['state_id'], 'page_id': pair['page_id'],
                'source': _source_evidence(root, pair['baseline']),
                'ios_region_px': frame.get('ios_region_px'), 'target_observation': pair['target_observation'],
            })
        unit = approved_units[owner]
        tasks.append({
            'id': name, 'kind': kind, 'owner_unit': owner, 'output': unit['output'],
            'source_refs': unit.get('source_refs', []), 'comparison_bindings': binding,
            'method': METHODS[kind], detail: values,
            'instructions': INSTRUCTIONS[kind], 'generation_order': 0 if kind == 'tab_surface' else 1,
            **({'required_visual_features': TAB_FEATURES, 'platform_material_exception': 'human_approval_only'}
               if kind == 'tab_surface' else {}),
        })
    style_sections = (_style_sections(root, intent['style_sections'], frames, tasks)
                      if 'style_sections' in intent else None)
    tab_tasks = [task for task in tasks if task['kind'] == 'tab_surface']
    if 'floating_tab_tint' in intent or (include_tab_tint_defaults and tab_tasks):
        from .ios_tab_tint import DEFAULT_COLORS, rule

        if not tab_tasks:
            raise ValueError('floating tab tint requires an approved tab surface obligation')
        tint = rule(intent.get('floating_tab_tint', DEFAULT_COLORS))
        intent = {**intent, 'floating_tab_tint': tint['colors']}
        for task in tab_tasks:
            task['backdrop_tint'] = tint
    visual_standard = None
    if 'visual_standard' in intent:
        from .ios_visual_standard import build_standard

        if include_tab_tint_defaults and isinstance(intent['visual_standard'], dict):
            from .ios_global_layout import NATIVE_CONTROL_IDENTITY

            intent = {**intent, 'visual_standard': {
                'global_layout': True, 'control_frame_identity': NATIVE_CONTROL_IDENTITY, **intent['visual_standard'],
            }}
        visual_standard = build_standard(root, intent['visual_standard'], frames, approved_units)
        if visual_standard.get('global_layout') and tab_tasks and tab_tasks[0].get('backdrop_tint'):
            visual_standard['shared_tab_backdrop_tint'] = tab_tasks[0]['backdrop_tint']
    if any(unit.get('page_ui_contract', {}).get('safe_area_states') for unit in approved_units.values()):
        from .ios_global_layout import bind_safe_area

        if not visual_standard:
            raise ValueError('safe area page states require a signed visual standard')
        visual_standard['safe_area_states'] = bind_safe_area(
            root, frames, approved_units, visual_standard['window_owner'], tab_tasks,
        )
    if any(unit.get('page_ui_contract', {}).get('form_layout_states') for unit in approved_units.values()):
        from .ios_global_layout import bind_form_layout

        if not visual_standard:
            raise ValueError('Form page states require a signed visual standard')
        visual_standard['form_layout'] = bind_form_layout(root, frames, approved_units)
    item_policy = None
    if 'item_policy' in intent:
        from .check3_items import policy

        item_policy = policy(intent['item_policy'], frames)
    return {
        'schema_version': 1, 'contract': VERSION, 'status': 'draft',
        'approved_inventory': inventory_ref,
        'reference_scope': {'path': scope_path.relative_to(root).as_posix(), 'sha256': digest(raw)},
        'reference_source_sha256': scope['source_sha256'],
        'approved_pair_count': len(scope['pairs']), 'intent': intent,
        'geometry_policy': 'existing viewport projection; fixed geometry requires separately approved evidence',
        'tasks': sorted(tasks, key=lambda row: (row['generation_order'], row['id'])),
        **({'style_sections': style_sections} if style_sections is not None else {}),
        **({'visual_standard': visual_standard} if visual_standard is not None else {}),
        **({'item_policy': item_policy} if item_policy is not None else {}),
    }


def checked_plan(root, ref):
    root = root.resolve()
    raw = read_ref(root / 'spec', ref)
    stored = json.loads(raw)
    approval = stored.get('approval')
    if (stored.get('status') != 'approved' or not isinstance(approval, dict)
            or not isinstance(approval.get('confirmation_ref'), str) or not approval['confirmation_ref'].strip()):
        raise ValueError('alignment supplement requires explicit approval')
    expected = build_plan(root, stored['reference_scope']['path'], stored['intent'])
    if digest(encoded(expected)) != approval.get('draft_sha256'):
        raise ValueError('alignment approval does not bind the current draft')
    expected.update(status='approved', approval=approval)
    if encoded(expected) != encoded(stored):
        raise ValueError('alignment supplement differs from the approved inputs')
    return stored


def plan_pointer(root, path=PLAN):
    raw = _project_file(root / 'spec', str(path)).read_bytes()
    return {'path': str(path), 'sha256': digest(raw)}


def active_plan(root):
    path = root / 'spec' / PLAN
    if not path.exists() and not path.is_symlink():
        return None
    ref = plan_pointer(root)
    return ref, checked_plan(root, ref)


def for_comparison(plan, pair, frame):
    tasks = []
    for row in plan['tasks']:
        binding = next((x for x in row['comparison_bindings']
                        if x['comparison_id'] == frame['comparison_id']), None)
        if binding is None:
            continue
        if (binding['pair_id'], binding['unit_id'], binding['page_id'], binding['state_id'],
                binding['target_observation'], binding['ios_region_px']) != (
                pair['pair_id'], pair['unit_id'], pair['page_id'], pair['state_id'],
                pair.get('target_observation'), frame.get('ios_region_px')):
            raise ValueError('alignment comparison differs from its approved pair/state or predicate')
        baseline = pair['baseline']
        if any(binding['source'][name] != {'path': baseline[path], 'sha256': baseline[value]}
               for name, path, value in (('image','png_path','png_sha256'), ('tree','ui_json_path','ui_json_sha256'))):
            raise ValueError('alignment comparison differs from its approved source evidence')
        tasks.append(row)
    return tasks


def validate_current_scope(root, scope, plan):
    """Bind the approved topology, allowing a newly built target source and HAP."""
    from .ios_stage1_scope import build_scope_from_inventory
    if (scope != build_scope_from_inventory(root, None)
            or scope.get('inventory_sha256') != plan['approved_inventory']['sha256']
            or len(scope.get('pairs', ())) != plan['approved_pair_count']):
        raise ValueError('alignment requires the entire current approved scope')
