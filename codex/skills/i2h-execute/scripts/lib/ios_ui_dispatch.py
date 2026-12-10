"""Bind converter attempts to approved iOS inputs and preserve their original G0."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path

from .ios_inventory_resolution import INPUTS_INDEX as INDEX
from .ios_inventory_resolution import inventory_source_root
from .ios_stage1_scope import inventory_source, load_inventory_bytes
from .ios_ui_delivery_gate import (
    _check_unit, _project_file, _read_object, _states, drawing_definition_key, host_slots,
    verify_drawing_definition_digest,
)


DISPATCH = 'spec/execution/dispatch'
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')
MIGRATION_REVIEW = {
    'navigation': ('Resolve the enclosing presentation and approved host. Dismiss the current modal, or pop '
                   'the owning NavPathStack for a pushed page. Preserve parameters and return results.',
                   'CHECK-5: exercise save and cancel, then verify the actual return destination and state.'),
    'state': ('Choose the existing ArkUI state version from the plan and target SDK. Verify owner, identity, '
              'read/update direction and observation depth before choosing decorators.',
              'CHECK-5: verify child write-back, parent refresh, recreation and identity changes.'),
    'layout': ('Preserve the source alignment edge, intrinsic size, expansion and compression separately. '
               'Use layoutWeight for allocation of remaining space under a bounded parent.',
               'CHECK-3: check the applicable edges and clipping in the approved viewports.'),
    'modifier_chains': ('Keep the observed modifier order. Review which box carries padding, the background, '
                       'clipping and the hit area. Use a wrapper if needed to preserve that distinction.',
                       'CHECK-3: inspect the rendered contour. CHECK-5: exercise the actual hit area.'),
    'list': ('Choose lazy rendering and reuse using the target SDK and project state version. Keep stable '
             'business keys, data notifications and item-local state on scroll, replacement and reorder.',
             'CHECK-5: scroll away and back, reorder and select the correct item, including duplicate labels.'),
    'composition': ('Preserve which component owns the caller-supplied content, state and actions. '
                    'Check the actual BuilderParam binding and rendered hit area.',
                    'CHECK-5: exercise the slot content with changed caller state.'),
    'lifecycle': ('Preserve start, cancellation, cleanup and stale-response handling. Check separate creation, '
                  'appearance, reuse and disappearance semantics on the selected host.',
                  'CHECK-4/5: exercise re-entry, cancellation, and a late result after a new request.'),
    'data': ('Check the API or persistence boundary for large integer precision, decimal and missing versus '
             'null semantics. Translate each session delegate by its actual callback responsibility.',
             'CHECK-4/5: compare source-bound boundary samples and applicable callbacks.'),
}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return value.removeprefix('sha256:').lower() if isinstance(value, str) else ''


def project_relative(root, path):
    return path.resolve().relative_to(root).as_posix()


def dispatch_root(root):
    return _project_file(root, DISPATCH)


@contextmanager
def locked(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / '.lock').open('a+b') as lock:
        if lock.tell() == 0:
            lock.write(b'\0')
            lock.flush()
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def atomic_write(path, data):
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        candidate = Path(directory) / path.name
        candidate.write_bytes(data)
        candidate.replace(path)


def events(folder):
    path = folder / 'events.jsonl'
    return _parse_events(path.read_bytes() if path.is_file() else None)


def _parse_events(content):
    records = []
    previous = None
    for line in (content or b'').decode('utf-8').splitlines():
        row = json.loads(line)
        body = dict(row)
        actual = body.pop('sha256', None)
        if body.get('previous_sha256') != previous or sha256(json_bytes(body)) != actual:
            raise ValueError('dispatch event hash chain is invalid')
        previous = actual
        records.append(row)
    return records


def append_event(folder, records, row):
    event = {**row, 'previous_sha256': records[-1]['sha256'] if records else None}
    event['sha256'] = sha256(json_bytes(event))
    lines = (json.dumps(item, ensure_ascii=False, sort_keys=True) for item in [*records, event])
    atomic_write(folder / 'events.jsonl', ('\n'.join(lines) + '\n').encode('utf-8'))


def save_directory(destination, files):
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        payload = Path(directory) / 'payload'
        payload.mkdir()
        for name, content in files.items():
            path = payload / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        if destination.exists():
            raise ValueError(f'original receipt already exists: {destination}')
        payload.rename(destination)


def checked_artifact(path, expected):
    data = path.read_bytes()
    if sha256(data) != digest(expected):
        raise ValueError(f'frozen input SHA-256 mismatch: {path}')
    return data


def store_artifact(folder, expected, data, suffix):
    path = _project_file(folder, f'objects/{digest(expected)}{suffix}')
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        checked_artifact(path, expected)
    else:
        atomic_write(path, data)
    return path


def select_unit(inventory, name):
    matches = [unit for unit in inventory['units'] if unit['unit_id'] == name]
    if len(matches) != 1:
        raise ValueError(f'approved inventory must select exactly one unit: {name}')
    return matches[0]


def state_artifacts(root, unit_state, state):
    evidence = state['evidence']
    if evidence['status'] != 'audited':
        raise ValueError(evidence.get('reason', evidence['status']))
    selected = {}
    for kind, key in [('screenshot_png', 'png'), ('accessibility_json', 'ui_json')]:
        selected[kind] = (_project_file(root, evidence[f'{key}_path']), evidence[f'{key}_sha256'])
    if 'foreground_receipt' in unit_state.get('required_evidence', []):
        image_dir = selected['screenshot_png'][0].parent
        manifest_path = _project_file(root, str(image_dir / 'manifest.json'))
        manifest = _read_object(manifest_path)
        if (manifest.get('schema'), manifest.get('status'), manifest.get('page_id'), manifest.get('state_id')) != (
            'hmigbot-ios-ui-evidence/1', 'audited', evidence['page_id'], evidence['state_id']
        ):
            raise ValueError('audited iOS evidence manifest does not bind the required checkpoint')
        artifacts = manifest['artifacts']
        for manifest_key, kind in [('screenshot', 'screenshot_png'), ('ui_json', 'accessibility_json')]:
            original = artifacts[manifest_key]
            if (_project_file(root, str(image_dir / original['path'])), original['sha256']) != selected[kind]:
                raise ValueError('iOS evidence manifest does not match the frozen screenshot and tree')
        foreground = artifacts['foreground_receipt']
        selected['foreground_receipt'] = (_project_file(root, str(image_dir / foreground['path'])), foreground['sha256'])
        if 'foreground_ack' in artifacts:
            ack = artifacts['foreground_ack']
            selected['foreground_ack'] = (_project_file(root, str(image_dir / ack['path'])), ack['sha256'])
    return selected


def _dispatch_scope(root):
    index_path = _project_file(root, INDEX)
    index_bytes = index_path.read_bytes()
    index = json.loads(index_bytes)
    source = inventory_source(index)
    inventory_path, inventory, inventory_bytes = load_inventory_bytes(root, source['path'])
    if sha256(inventory_bytes) != source['sha256']:
        raise ValueError(f"inventory SHA mismatch for active index: {inventory_path}")
    _validate_dispatch_rows(root, inventory.get('units'), 'units')
    _validate_dispatch_rows(root, index.get('packets'), 'packets')
    return index_path, index_bytes, index, inventory_path, inventory_bytes, inventory


def _validate_dispatch_rows(root, rows, field):
    if not isinstance(rows, list):
        raise ValueError(f'{field}: expected an array')
    seen = set()
    for index, row in enumerate(rows):
        where = f'{field}[{index}]'
        if not isinstance(row, dict):
            raise ValueError(f'{where}: expected an object')
        unit_id = row.get('unit_id')
        if not isinstance(unit_id, str) or not NAME.fullmatch(unit_id) or unit_id in seen:
            raise ValueError(f'{where}.unit_id: expected a unique safe identifier')
        seen.add(unit_id)
        output = row.get('output')
        name = output.get('file') if isinstance(output, dict) else None
        if (not isinstance(name, str) or not name.strip() or Path(name).is_absolute()
                or '..' in Path(name).parts or not (root / name).resolve().is_relative_to(root)):
            raise ValueError(f'{where}.output.file: expected a project-relative output path')
        states = row.get('required_states')
        if not isinstance(states, list) or not states:
            raise ValueError(f'{where}.required_states: expected a nonempty array')
        state_ids = set()
        for number, state in enumerate(states):
            state_path = f'{where}.required_states[{number}]'
            if not isinstance(state, dict):
                raise ValueError(f'{state_path}: expected an object')
            state_id = state.get('state_id')
            if not isinstance(state_id, str) or not state_id.strip() or state_id in state_ids:
                raise ValueError(f'{state_path}.state_id: expected a unique nonempty identifier')
            state_ids.add(state_id)
            if 'evidence' in state and not isinstance(state['evidence'], dict):
                raise ValueError(f'{state_path}.evidence: expected an object')
            _validate_ref_rows(state.get('source_refs', []), f'{state_path}.source_refs')
        _validate_ref_rows(row.get('source_refs', []), f'{where}.source_refs')
        if 'source_obligations' in row and not isinstance(row['source_obligations'], dict):
            raise ValueError(f'{where}.source_obligations: expected an object')


def _validate_ref_rows(rows, field):
    if not isinstance(rows, list):
        raise ValueError(f'{field}: expected an array')
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f'{field}[{index}]: expected an object')


def source_only_proof_states(root, inventory_path, inventory, unit, packet):
    from .ui_delivery_inputs_ios import checked_source_alternatives

    alternatives = checked_source_alternatives(root, inventory_path, inventory, unit, packet)
    recorded = [item for item in packet['required_inputs'] if item['kind'] == 'ios_source_proof']
    if len(recorded) != len(alternatives):
        raise ValueError('frozen packet requires one source_only proof input per alternative')
    states = set()
    for item in recorded:
        state = item.get('state_id')
        alt = alternatives.get(state)
        if (alt is None or state in states or item.get('input_id') != f'{state}:source_proof'
                or item.get('alternative_kind') != 'source_only' or item.get('path') != alt['source_file']
                or item.get('sha256') != alt['source_sha256']):
            raise ValueError(f'frozen source proof input does not match the approved alternative: {state}')
        states.add(state)
    return states


def prepare(root, unit_id, attempt, *, no_working_copies=False, check_only=False, resume_pending=False,
            _scope=None, _records=None, _ui_first=True):
    if not NAME.fullmatch(unit_id) or attempt < 1:
        raise ValueError('unit_id must be a safe identifier and attempt must be positive')
    _, _, index, inventory_path, inventory_bytes, inventory = _scope if _scope is not None else _dispatch_scope(root)
    source = index['inventory_source']
    unit = select_unit(inventory, unit_id)
    matches = [packet for packet in index['packets'] if packet['unit_id'] == unit_id]
    if index.get('schema_version') != 2 or len(matches) != 1:
        raise ValueError(f'approved schema-2 frozen packet is required: {unit_id}')
    frozen = matches[0]
    if frozen['output'] != unit['output'] or _states(frozen['required_states']) != _states(unit['required_states']):
        raise ValueError(f'frozen unit output or states differ from approved inventory: {unit_id}')
    folder = dispatch_root(root)
    dispatch_id = f'{unit_id}.attempt-{attempt}'
    destination = folder / dispatch_id
    gaps = []
    source_only_states = []
    inputs = []
    originals = {}
    working_copies = index.get('working_copies', True) and not no_working_copies

    def add(input_id, path, expected, kind, display_path, **identity):
        data = checked_artifact(path, expected)
        if check_only and not resume_pending:
            inputs.append({'input_id': input_id, 'kind': kind, 'path': display_path, 'sha256': digest(expected)})
            return
        if check_only:
            content_path = _project_file(folder, f'objects/{digest(expected)}{path.suffix}')
        else:
            content_path = store_artifact(folder, expected, data, path.suffix)
        if kind == 'screenshot_png':
            identity['comparison_id'] = input_id
        inputs.append({'input_id': input_id, 'kind': kind, 'path': display_path,
                       'sha256': digest(expected), 'object': project_relative(root, content_path), **identity})
        originals[input_id] = (content_path if working_copies else path)

    with nullcontext() if check_only else locked(folder):
        records = [] if check_only else events(folder)
        approved_states = {state['state_id']: state for state in unit['required_states']}
        source_root = inventory_source_root(root, inventory)
        refs = [*unit.get('source_refs', [])]
        for state in approved_states.values():
            refs.extend(state.get('source_refs', []))
        slots = host_slots(unit)
        for slot in slots:
            if isinstance(slot, dict) and slot.get('source_ref'):
                refs.append(slot['source_ref'])
        read_anchors = set()
        for ref in refs:
            name, line = ref['file'], ref['line']
            if (name, line) in read_anchors:
                continue
            read_anchors.add((name, line))
            add(f'source:{name}:{line}', _project_file(source_root, name), ref.get('sha256'), 'ios_source',
                name, line=line)
        if not read_anchors:
            raise ValueError(f'no approved iOS source anchors for {unit_id}')
        for state in frozen['required_states']:
            state_id = state['state_id']
            try:
                for kind, (path, expected) in state_artifacts(root, approved_states[state_id], state).items():
                    add(f'{state_id}:{kind}', path, expected, kind, project_relative(root, path), state_id=state_id)
            except (OSError, ValueError, KeyError) as exc:
                gaps.append({'state_id': state_id, 'code': 'runtime_input_unavailable', 'detail': str(exc)})
                approved_state = approved_states[state_id]
                evidence = state.get('evidence', {})
                if (approved_state.get('arrival_mode') == 'behavior' and approved_state.get('source_refs')
                        and not approved_state.get('required_evidence')
                        and (evidence.get('status') == 'blocked'
                             or (evidence.get('status') == 'missing'
                                 and evidence.get('reason') == 'runtime evidence missing'))):
                    source_only_states.append(state_id)
        from .ui_delivery_inputs_ios import checked_source_alternatives

        alternatives = checked_source_alternatives(root, inventory_path, inventory, unit, frozen)
        for state, alternative in alternatives.items():
            name = alternative['source_file']
            add(f'{state}:source_proof', _project_file(source_root, name), alternative['source_sha256'],
                'ios_source_proof', name, state_id=state, alternative_kind='source_only')
        gap_states = {gap['state_id'] for gap in gaps}
        status = 'SOURCE_ONLY' if gap_states and gap_states <= alternatives.keys() else 'BLOCKED' if gaps else 'READY'
        if any(alt.get('proof_kind') == 'reviewed_page_contract' for alt in alternatives.values()):
            status = 'SOURCE_ONLY'
        advisory = {}
        if alternatives:
            advisory = {'source_only_states': sorted(alternatives), 'visual_status': 'BLOCKED'}
        elif source_only_states and len(source_only_states) == len(gaps):
            # A fully verified runtime state must still be available as a visual reference for the unit.
            if any(state['state_id'] not in gap_states for state in frozen['required_states']):
                advisory = {'conversion_scope': 'SOURCE_ONLY_BEHAVIOR_GAPS', 'source_only_states': source_only_states}
        packet = {**frozen, 'schema_version': 2, 'dispatch_id': dispatch_id, 'attempt': attempt,
                  'required_inputs': inputs, 'input_gaps': gaps, 'inventory_source': source, **advisory}
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'i2h-spec/scripts'))
        from ios_bundle_identity import validate_binding as validate_identity
        identity = validate_identity(root, inventory)
        if identity is not None:
            binding = inventory['bundle_identity']
            add('bundle-identity', _project_file(root, binding['path']), binding['sha256'],
                'bundle_identity', binding['path'])
            packet['bundle_identity'] = binding
            packet['expected_bundle_id'] = identity['expected_bundle_id']
        if inventory.get('component_choices'):
            from component_choices import validate_binding as validate_component_choices
            selected = validate_component_choices(root, inventory)
            binding = selected['reference']
            add('component-choices', _project_file(root, binding['path']), binding['sha256'],
                'component_choices', binding['path'])
            packet['component_selections'] = selected['selections']
        if 'page_ui_contract' in unit:
            binding = unit['page_ui_contract']
            spec = binding['spec']
            add('page-ui-contract', _project_file(root, spec['path']), spec['sha256'],
                'page_ui_contract', spec['path'], lines=spec['lines'])
            packet['page_ui_contract'] = binding
            from .ios_native_controls import CAPABILITIES, TEMPLATES, node_controls, template_ref
            for node in (() if binding.get('implementation_policy') == 'contract-driven-v1' else node_controls(binding)):
                path = TEMPLATES / CAPABILITIES[node['native_control']['kind']][2]
                if node.get('native_control_template') != template_ref(node['native_control']):
                    raise ValueError('native control template differs from the approved plan')
                add('native-control:' + node['id'], path, node['native_control_template']['sha256'],
                    'native_control_template', path.name)
        if chain_slots := [slot for slot in host_slots(unit) if isinstance(slot,dict) and 'host_chain' in slot]:
            packet['host_chain_contracts']=json.loads(json_bytes(chain_slots))
        if 'native_style_recipes' in unit or any(
                state.get('layout_links')
                for state in unit.get('page_ui_contract', {}).get('form_layout_states', {}).values()):
            from .ios_style_recipes import SKILLS_ROOT, checked_recipes

            packet['native_style_recipes'] = checked_recipes(unit)
            for recipe in packet['native_style_recipes']:
                for ref in recipe['files']:
                    path = _project_file(SKILLS_ROOT, ref['path'])
                    if path.name in {'SKILL.md', 'implementation.md', 'verification.md'}:
                        add(f"native-style:{ref['path']}", path, ref['sha256'], 'native_style_recipe', ref['path'])
        from .ios_alignment import active_plan, read_ref
        alignment = active_plan(root)
        if alignment is not None:
            alignment_ref, plan = alignment
            if digest(plan['approved_inventory']['sha256']) != digest(source['sha256']):
                raise ValueError('dispatch alignment plan uses a different approved inventory')
            owned = [task for task in plan['tasks'] if task['owner_unit'] == unit_id]
            styles = [row for row in plan.get('style_sections', []) if row['owner_unit'] == unit_id]
            if owned:
                for task in owned:
                    if task['kind'] == 'confirmation_surface':
                        spec = task['style']['spec']
                        binding, = task['comparison_bindings']
                        add(f'{task["id"]}:state_spec', _project_file(root, spec['path']), spec['sha256'],
                            'page_state_spec', spec['path'], lines=spec['lines'],
                            state_id=binding['state_id'], comparison_id=binding['comparison_id'])
                packet['check3_alignment'] = {
                    'plan': alignment_ref,
                    'tasks': [task for task in owned if task['kind'] != 'row_gap'],
                    'verify_measurements': [task['id'] for task in owned if task['kind'] == 'row_gap'],
                }
                for task in owned:
                    if tint := task.get('backdrop_tint'):
                        packet['tab_backdrop_tint'] = tint
                        break
            if styles:
                packet.setdefault('check3_alignment', {
                    'plan': alignment_ref, 'tasks': [], 'verify_measurements': [],
                })['style_sections'] = styles
                for row in styles:
                    identity = {key: row[key] for key in ('comparison_id', 'page_id', 'state_id')}
                    prefix = f"style:{row['comparison_id']}"
                    spec = row['spec']
                    add(f'{prefix}:spec', _project_file(root, spec['path']), spec['sha256'],
                        'page_state_spec', spec['path'], lines=spec['lines'], **identity)
                    for name, ref in row['source'].items():
                        add(f'{prefix}:{name}', _project_file(root, ref['path']), ref['sha256'],
                            f'style_source_{name}', ref['path'], **identity)
            if standard := plan.get('visual_standard'):
                comparisons = [cid for cid, owners in standard['owners'].items() if unit_id in owners]
                tab_comparisons = {row['comparison_id'] for task in owned if task['kind'] == 'tab_surface'
                                   for row in task['comparison_bindings']}
                materials = [cid for cid in standard['material_comparisons']
                             if cid in comparisons or cid in tab_comparisons]
                areas = {cid: row for cid, row in standard.get('safe_area_states', {}).items()
                         if unit_id in {row[key]['unit_id'] for key in ('active_target', 'background_target', 'window_target')}}
                forms = {cid: row for cid, row in standard.get('form_layout', {}).items() if unit_id == row['owner_unit']}
                if comparisons or materials or areas or forms or standard['window_owner'] == unit_id:
                    standard_ref = standard['receipt'] or {
                        **alignment_ref, 'path': f"spec/{alignment_ref['path']}",
                    }
                    packet['visual_standard'] = {
                        'receipt': standard_ref, 'plan': alignment_ref,
                        'window_owner': standard['window_owner'], 'owns_shared_window': standard['window_owner'] == unit_id,
                        'comparisons': comparisons,
                        'editor': {cid: standard['editor'][cid] for cid in comparisons if cid in standard['editor']},
                        'icons': {cid: standard['icons'].get(cid) for cid in comparisons},
                        'regional_geometry': {key: row for key, row in standard['regional_geometry'].items()
                                              if row['comparison_id'] in comparisons},
                        'root_tab_material': bool(materials),
                    }
                    if rules := standard.get('global_layout'):
                        packet['visual_standard']['global_layout'] = {cid: rules[cid] for cid in comparisons}
                    if areas:
                        packet['visual_standard']['safe_area_states'] = areas
                        for cid, area in areas.items():
                            for name, ref in {'spec': area['spec'], **area['ios_originals']}.items():
                                add(f'safe-area:{cid}:{name}', _project_file(root, ref['path']), ref['sha256'],
                                    f'safe_area_{name}', ref['path'], comparison_id=cid,
                                    **({'lines': ref['lines']} if name == 'spec' else {}))
                    if forms:
                        packet['visual_standard']['form_layout'] = forms
                        for cid, form in forms.items():
                            for name, ref in {'spec': form['spec'], **form['ios_originals']}.items():
                                add(f'form-layout:{cid}:{name}', _project_file(root, ref['path']), ref['sha256'],
                                    f'form_layout_{name}', ref['path'], comparison_id=cid,
                                    **({'lines': ref['lines']} if name == 'spec' else {}))
                    add('visual-standard:approval', _project_file(root, standard_ref['path']),
                        standard_ref['sha256'], 'visual_standard_approval', standard_ref['path'])
                    from .ios_visual_rendering import artwork_size_contract, icon_sizes

                    scope = json.loads(read_ref(root, plan['reference_scope']))
                    baselines = {frame['comparison_id']: pair['baseline']
                                 for pair in scope['pairs'] for frame in pair['comparisons']}
                    for cid in comparisons:
                        if glass := standard.get('glass_buttons', {}).get(cid):
                            packet['visual_standard'].setdefault('glass_buttons', {})[cid] = glass
                            for row in glass:
                                ref = row['approval']
                                add(f"visual-standard:{cid}:glass:{row['target_id']}", _project_file(root, ref['path']),
                                    ref['sha256'], 'glass_button_appearance_approval', ref['path'], comparison_id=cid)
                        samples = [row for row in standard.get('sampled_text_colors', {}).get(cid, ())
                                   if row['owner_unit'] == unit_id and row.get('target_sampling')]
                        if samples:
                            packet['visual_standard'].setdefault('sampled_text_colors', {})[cid] = samples
                        inventory = standard['icons'].get(cid, {})
                        if inventory and 'absence_ref' not in inventory:
                            packet['visual_standard'].setdefault('visible_icon_size_pt', {})[cid] = icon_sizes(
                                root, baselines[cid], inventory,
                            )
                            packet['visual_standard'].setdefault('original_artwork_coverage', {})[cid] = {
                                ident: ('ORIGINAL_NOT_BOUND' if not row.get('artwork') else
                                        'BOUND_ORIGINAL' if row['artwork']['origin'] == 'app_source' else
                                        'APPROVED_EQUIVALENT')
                                for ident, row in inventory.items()
                            }
                        for ident, row in inventory.items():
                            ref = row if ident == 'absence_ref' else row['source_ref']
                            add(f'visual-standard:{cid}:icon:{ident}', _project_file(root, ref['path']),
                                ref['sha256'], 'visual_standard_icon_reference', ref['path'], comparison_id=cid)
                            art = row.get('artwork')
                            if art and art['owner_unit'] == unit_id:
                                packet['visual_standard'].setdefault('artwork_size_contracts', {}).setdefault(
                                    art['node_id'], [],
                                ).append({'comparison_id': cid, **artwork_size_contract(root, baselines[cid], row)})
                                bindings = packet['visual_standard'].setdefault('artwork', {})
                                if art['node_id'] not in bindings:
                                    bindings[art['node_id']] = art
                                    ref = art['ref']
                                    add(f'visual-standard:artwork:{art["node_id"]}', _project_file(root, ref['path']),
                                        ref['sha256'], 'visual_standard_icon_artwork', ref['path'], comparison_id=cid)
                        if rule := standard.get('rolling_calendar', {}).get(cid):
                            packet['visual_standard'].setdefault('rolling_calendar', {})[cid] = rule
                            ref = rule['source_spec']
                            add(f'visual-standard:{cid}:calendar', _project_file(root, ref['path']),
                                ref['sha256'], 'visual_standard_calendar_spec', ref['path'], comparison_id=cid)
                    for cid in materials:
                        if rule := standard.get('material_calibration', {}).get(cid):
                            packet['visual_standard'].setdefault('material_calibration', {})[cid] = rule
        if slots:
            packet['integration'] = slots
        source_obligations = unit.get('source_obligations', {})
        if actions := source_obligations.get('shared_actions'):
            packet['shared_actions'] = actions
            for action in actions:
                for role, ref in action['specs'].items():
                    add(f"action:{action['id']}:{role}", _project_file(root, ref['path']), ref['sha256'],
                        'shared_action_spec', ref['path'], line=ref['line'])
        review = source_obligations.get('migration_review', {})
        if isinstance(review, dict):
            scoped = {kind: {'source': review[kind], 'guidance': guidance, 'verification': verify}
                      for kind, (guidance, verify) in MIGRATION_REVIEW.items()
                      if isinstance(review.get(kind), list) and review[kind]}
            if scoped:
                packet['migration_review'] = scoped
        for key in ('system_symbol_fidelity', 'asset_icon_fidelity', 'asset_icon_unresolved',
                    'date_format_calls', 'share_link_calls', 'style_candidates', 'text_style_fidelity',
                    'button_surface_fidelity', 'uikit_source', 'compiler_membership', 'uikit_bridges'):
            if rows := source_obligations.get(key):
                packet[key] = rows
        drawing_calls = unit.get('source_obligations', {}).get('drawing_component_calls', [])
        if drawing_calls:
            packet['drawing_component_calls'] = drawing_calls
            definitions = {key for row in drawing_calls
                           if isinstance(row, dict) and (key := drawing_definition_key(row.get('definition'))) is not None}
            drawing_bindings = [row for row in inventory.get('drawing_component_bindings', [])
                                if isinstance(row, dict) and drawing_definition_key(row.get('definition')) in definitions]
            if drawing_bindings:
                for drawing_binding in drawing_bindings:
                    verify_drawing_definition_digest(drawing_binding['definition'], source_root)
                packet['drawing_component_bindings'] = drawing_bindings
        from .ui_reuse_context import discover
        context = discover(root, unit)
        if not check_only:
            for candidate in context['candidates']:
                path = _project_file(root, candidate['path'])
                obj = store_artifact(folder, candidate['sha256'], checked_artifact(path, candidate['sha256']), path.suffix)
                candidate['object'] = project_relative(root, obj)
        packet['ui_reuse_context'] = context
        if _ui_first:
            from .ui_design_review import responsibility
            packet['ui_execution_policy'] = responsibility(unit)
        if check_only:
            if _scope is None:
                checked_artifact(inventory_path, source['sha256'])
            result = {'status': status, 'scope': 'INPUT_CHECK_ONLY',
                      'unit_id': unit_id, 'inventory_sha256': source['sha256'],
                      'checked_inputs': inputs, 'input_gaps': gaps, **advisory}
            if 'check3_alignment' in packet:
                result['check3_alignment'] = packet['check3_alignment']
            if 'migration_review' in packet:
                result['migration_review'] = list(packet['migration_review'])
            if resume_pending and status != 'BLOCKED':
                pending = resumable_preparation(root, unit_id, packet, records=_records)
                if pending is not None:
                    result['pending_attempt'] = pending
            return result
        packet_bytes = json_bytes(packet)
        result = {
            'status': status, 'dispatch_id': dispatch_id, 'unit_id': unit_id, 'attempt': attempt,
            'packet_path': project_relative(root, destination / 'packet.json'), 'packet_sha256': sha256(packet_bytes),
            'prompt_path': project_relative(root, destination / 'prompt.md'), 'input_gaps': gaps, **advisory,
        }
        prompt = [
            '# iOS UI converter input', '', f'Unit {unit_id} / {unit["page_id"]} / {unit["component"]}',
            f'Output {unit["output"]["file"]}', f'Dispatch {dispatch_id}',
            f'Packet {destination / "packet.json"}', f'Packet SHA-256 {result["packet_sha256"]}', '',
            'Read every required input. Cross-check each image against its state tree.',
            'For image_observations use the state_id and comparison_id from the packet.',
            'Record every required input by input_id in input_applications.',
            'Write the declared output and its conversion report, then call ui_dispatch.py complete.', '',
        ]
        prompt.extend(['', 'UI-first: implement the complete source design before bulk compilation or business wiring. '
            'Feature-owned and embedded pages retain this unit UI owner. Read source and existing images; '
            'preserve layout/scroll, safe areas, toolbars, real icons, typography, colors, spacing and states. '
            'Default controls or text symbols may not replace an explicit source design as final UI. '
            'After implementation, call ui_dispatch.py design-task --project-root . --dispatch-id ' + dispatch_id +
            ' (repeat --target-file for actual shared UI dependencies), then model-review every task requirement '
            'using bound inputs and target snapshots. Archive via design-review before normal compilation. '
            'Only an explicit contract-run --ui-preview app-build may build minimally to display this UI; '
            'preview/compile/install/click success never equals design or native visual PASS. '
            'Compilation edits require affected design review again; keep valid unrelated reviews.'])
        prompt.extend(['', 'Before drawing or substituting UI, read ui_reuse_context in packet.json. '
            'Reuse the actual source artwork and suitable existing SVG/Image, theme and shared style implementations first. '
            'Candidates carry snapshots and hashes, not equivalence verdicts. Confirm outline/fill, glyph details, '
            'state, original visible size, grouping, toolbar/background and source colors. A matching filename is not proof. '
            'Record source-specific realization_choices in the design review; give a reason and actual target dependencies '
            'when native configuration or custom rendering is needed. Do not automatically switch Path to Canvas, '
            'add glass to every Button, or use a demo width/inset as a universal iOS value. '
            'Follow existing approved native recipes and use apply-artwork for approved source copies.'])
        for candidate in context['candidates']:
            prompt.append('- Reuse candidate (inspect before selection): ' + candidate['path'] + ' SHA-256 ' + candidate['sha256'])
        for item in inputs:
            prompt.append(f'- {item["input_id"]} {originals[item["input_id"]]}')
        if packet.get('bundle_identity'):
            prompt.extend(['', f'Use the source-bound application identity {packet["expected_bundle_id"]} exactly. '
                           'Run .migbot/bin/i2h bundle-identity apply, then identity_signing_preflight.py. '
                           'Do not choose the Harmony template/profile ID or invent a package name. '
                           'A mismatched signing profile requires matching signing material, not renaming the app.'])
        if selections := packet.get('component_selections'):
            prompt.extend(['', 'Implement the developer-confirmed replacement components in packet.json. '
                           'Do not substitute another provider or the recommendation. Preserve source UI/behavior '
                           'requirements, accepted integration conditions and pending runtime checks. Never embed service secrets.'])
            for selection in selections:
                option = selection['selected_option']
                prompt.append(f"- {selection['decision_id']}: {option['name']} — {option['approach']} "
                              f"Conditions: {option['conditions']}")
        if alignment_packet := packet.get('check3_alignment'):
            if alignment_packet['tasks']:
                prompt.extend(['', 'Implement the CHECK-3 product tasks listed in packet.json.'])
            for task in alignment_packet['tasks']:
                prompt.extend([f'- {task["id"]} ({task["method"]})', *task['instructions']])
            if alignment_packet['verify_measurements']:
                prompt.extend(['', 'Verify will replay these measurement references:',
                               *[f'- {name}' for name in alignment_packet['verify_measurements']]])
            if styles := alignment_packet.get('style_sections'):
                prompt.extend([
                    '', 'Implement the approved style sections for this unit. Read only the named '
                    'lines and compare them with the bound original image and tree. Read identical '
                    'artifacts once. Keep code facts, native frames, screenshot estimates and '
                    'platform defaults distinct. Report the implemented choices and what still '
                    'needs checking on the first signed package.',
                ])
                for row in styles:
                    spec = row['spec']
                    prompt.append(f"- {row['comparison_id']} ({', '.join(row['aspects'])}), "
                                  f"{spec['path']} lines {spec['lines'][0]}–{spec['lines'][1]}")
        if migration_review := packet.get('migration_review'):
            prompt.extend(['', 'Use the source anchors in migration_review to select applicable behavior. '
                               'Use the approved Plan for acceptance scope.'])
            for kind, record in migration_review.items():
                prompt.extend([f'- {kind}: {record["guidance"]} {record["verification"]}'])
        if packet.get('style_candidates'):
            prompt.extend([
                '', 'Read the matching ios-style-recipes.md sections by trigger_id. '
                'The recorded native declarations identify candidates. Confirm the actual state, '
                'source appearance, selected target SDK and fallback from the approved Spec before implementing.',
            ])
        if packet.get('uikit_source', {}).get('entry_binding'):
            prompt.extend([
                '', 'Read the bound main storyboard scene and the application manifest that selects it. '
                    'Preserve its initial screen, mounted controls and source constraints. '
                    'Report any action or segue whose owning destination cannot be confirmed.',
            ])
        elif packet.get('uikit_source'):
            prompt.extend([
                '', 'Read the bound Objective-C implementation, class declarations and Interface Builder objects. '
                    'Preserve controller lifecycle, typed outlets, actual selector effects and delegate ownership. '
                    'Distinguish control declarations from mounted objects, and source constraints from device geometry.',
            ])
        if packet.get('compiler_membership', {}).get('swift_branches'):
            prompt.extend([
                '', 'Use the selected Xcode target and configuration in compiler_membership. '
                    'Ignore excluded source lines for implementation. Report unresolved branches with their '
                    'source lines and required evidence if they affect an approved state.',
            ])
        if packet.get('uikit_bridges'):
            prompt.extend([
                '', 'Use the bound SwiftUI/UIKit bridge sources. Preserve the observed creation, state updates, '
                    'coordinator callbacks, sizing and teardown responsibilities in the target component lifecycle.',
            ])
        if packet.get('native_style_recipes'):
            prompt.extend([
                '', 'Use only the bound native iOS style recipes for this unit. Read their implementation and '
                'verification guidance, and open a demonstration asset only when choosing its SDK branch. '
                'Bind the recipe to actual source states and approved frames before applying it. Keep signed '
                'visual and interaction evidence separate from SDK and compilation results.',
            ])
        if binding := packet.get('page_ui_contract'):
            spec = binding['spec']
            from .ios_native_controls import node_controls
            if binding.get('implementation_policy') != 'contract-driven-v1' and (controls := node_controls(binding)):
                prompt.extend([
                    '', f'Run ui_dispatch.py apply-native-controls --project-root . --dispatch-id {dispatch_id}.',
                    'Each approved native_control is a separate source-bound component. Import and mount its named '
                    'output, wire the real owner state and callbacks, and preserve source modifier order. '
                    'Do not merge unrelated controls or replace a glass, original-artwork or Form recipe. '
                    'Pending styles require evidence; generated code and compilation are not visual acceptance.',
                ])
            prompt.extend(['', f'Read the bound page contract in {spec["path"]} lines {spec["lines"][0]}–{spec["lines"][1]}.'])
            if binding.get('implementation_policy') != 'contract-driven-v1':
                prompt.extend([
                    'Implement the approved components with their parent, appearance conditions and layout. '
                    'Use the declared state producer and consumer interfaces; preserve initialization and writeback. '
                    'Wire interactions to the concrete handler and its stated acceptance IDs. '
                    'A producer in another unit is a read-only dependency. Report any evidence or design gap.',
                ])
            if binding.get('implementation_policy') == 'contract-driven-v1':
                prompt.extend([
                    '', 'Implementation policy: contract-driven-v1. Preserve every source obligation and expected '
                    'value in page_ui_contract.source_expectations. Choose legal ArkTS/SDK organization freely; '
                    'native recipes are optional references, not required template bytes or one struct per Text. '
                    'Target handler/property names above are migration hints, not proof of source behavior. '
                    'Preserve actual source styles, visual fidelity, AC, state scope, ownership and SDK semantics.',
                    'Write spec/execution/contract-bindings/' + unit_id + '.json with schema_version=1, '
                    'dispatch_id, packet_sha256, entry (approved file/symbol/builder), files (path/sha256), '
                    'coverage (every source obligation -> target file/lines), ui_bindings '
                    '(actions and observations -> selector), business (actual module/adapter or null), strategy. '
                    'No expected-value override or verdict is allowed in this target binding.',
                    f'Run ui_dispatch.py contract-plan --project-root . --dispatch-id {dispatch_id} '
                    f'--bindings spec/execution/contract-bindings/{unit_id}.json. Use the returned plan path for '
                    'contract-run --kind app-build --hap entry/build/default/outputs/default/entry-default-unsigned.hap '
                    'and, when source scenarios and a real business boundary exist, --kind host-unit. '
                    'Run contract-assess to replay actual results. Preserve the ordinary complete/G0 receipt '
                    'even if the legacy code-shape inference is BLOCKED. The independent conversion assessment '
                    'permits scoped execution; it never changes original G0, G1 or full Verify. '
                    'Unknown source styles and unresolved native reachability remain pending; host tests do not '
                    'prove UI wiring. Use the existing signed native scenario and CHECK-3 paths for device/visual evidence.',
                ])
        if packet.get('host_chain_contracts'):
            prompt.extend([
                '', 'Read host_chain_contracts from the approved packet. Keep the source modal host, '
                'source_ref, mount, every actual callback forwarding edge and final owner intact. '
                'Shared host files are read-only dependencies of this unit. Update stale target mapping '
                'through the normal Plan draft/validate/approve/freeze flow; do not add a dead import, '
                'duplicate UI or a hidden route to satisfy the direct-host reader. Relative structural '
                'binding is not proof of AppRoot mounting or runtime selection. Unknown branches need '
                'actual source-bound execution, and original G0/unknown evidence must be retained.',
            ])
        if tint := packet.get('tab_backdrop_tint'):
            colors = tint['colors']
            prompt.extend([
                '', f'Apply the approved floating tab tint via ui_dispatch.py apply-tab-tint --project-root . '
                    f'--dispatch-id {dispatch_id}. Light {colors["light"]}, dark {colors["dark"]}.',
                f'Mount the full-size passive color layer between backdrop blur and foreground controls. Use '
                f'.backgroundColor($r(\'app.color.{tint["resource"]}\')).id(\'{tint["node_id"]}\') and '
                '.hitTestBehavior(HitTestMode.None). Replace the previous tint layer, and keep the shell and '
                'foreground opacity at 1.',
            ])
        if packet.get('text_style_fidelity'):
            prompt.extend([
                '', 'Use text_style_fidelity for text and input styles. Reuse declared ARGB values and fixed '
                'font sizes exactly. Bind declared-style controls with the recorded style ID or approved target ID. '
                'Set and verify placeholderColor and placeholderFont separately from input text. '
                'Resolve system and inherited values from the matching iOS capture before making an estimate. '
                'Use pixel samples only for roles without a resolved source color.',
            ])
        if packet.get('button_surface_fidelity'):
            prompt.extend([
                '', 'Read button_surface_fidelity. Reuse approved literal tint and border shape, and preserve the '
                'source role, placement, enabled action and callback. The native_toolbar_context entries require '
                'matching rendered iOS material in the approved state. A glassEffect on a button is a separate '
                'custom surface. For the same verified glass style, run ui_dispatch.py apply-glass-button-style '
                f'--project-root . --dispatch-id {dispatch_id}. Apply the shared modifier to the mounted Button '
                'and reuse it across that style family. Keep the layout and interaction on each real button.',
            ])
        if packet.get('visual_standard'):
            prompt.extend([
                '', 'Read the approved visual standard. The window owner implements one shared status area '
                'for all states. Extend the active page or sheet background behind visible system indicators, '
                'apply readable foreground and restore on dismissal. Keep content and hit targets in the safe area.',
                'Preserve the original icon artwork, variant and source visible dimensions. Use original_artwork_coverage '
                'to identify source originals still needing a binding. A similarly named system symbol or a nominal '
                'font size cannot establish original artwork fidelity. Bind the original resource before claiming '
                'reuse. Capture signed originals for the first package. '
                'Treat accepted regional measurements as Verify criteria. Keep interaction and other geometry checks.',
            ])
            if packet['visual_standard']['root_tab_material']:
                prompt.append('Tune the tab surface composite by background detail visibility. '
                              'Preserve independent occlusion checks.')
            if packet['visual_standard'].get('artwork'):
                prompt.append(f'Run ui_dispatch.py apply-artwork --project-root . --dispatch-id {dispatch_id}. '
                              'Mount the approved resources in the indicated Image nodes. Size visible ink from '
                              'visible_icon_size_pt and artwork_size_contracts, allowing for original canvas padding, '
                              'and keep the hit areas separate. Preserve the source asset bytes and dimensions.')
            if packet['visual_standard'].get('material_calibration'):
                prompt.append('Measure backdrop contrast in the four approved patches. Tune surface tint and blur '
                              'independently using the supported SDK, keeping foreground and hit targets opaque.')
            if packet['visual_standard'].get('sampled_text_colors'):
                prompt.append('For sampled_text_colors, use the approved source RGB for its named text role '
                              'and mount the specified target ID. Locate the target glyph in the signed frame '
                              'during appearance review to record sampled_text_color_points.')
            if packet['visual_standard'].get('glass_buttons'):
                prompt.append('Use approved glass_buttons as the local surface benchmark. Keep the approved labels, '
                              'enabled states and whole Button frames; apply the accepted tint, thin outline and '
                              'translucency only to each specified control.')
            if 'global_layout' in packet['visual_standard']:
                prompt.extend([
                    'The shared window owner reads the current navigation indicator avoid area, extends only '
                    'the page background through that band, and reserves it once for the active content. '
                    'Record the same-HAP bottom window observation after presentation and dismissal.',
                    'Apply global_layout button frames to the whole Button, including the visible row behind a popup. '
                    'Use source width, height and placement relations. Keep the glyph and label frames independent.',
                ])
            if packet['visual_standard'].get('safe_area_states'):
                prompt.extend([
                    'Apply each safe_area_states contract on its specified shared window, background, and modal or page owner. '
                    'Implement the shared window and background before consumers. In background_only mode extend only the '
                    'background through its declared edges and leave the foreground in system layout. In window_fullscreen '
                    'mode share the live window avoid-area observer and apply its values exactly once to foreground controls.',
                    'Mount the declared background and foreground IDs. Keep the visible Tab capsule, native touches and '
                    'scroll-end clearance, and bind modal dismissal to the approved restore state. Record full signed originals '
                    'and do not crop out the system indicator.',
                ])
            if packet['visual_standard'].get('form_layout'):
                prompt.append('Use form_layout for the mounted shared Form, sections and row frames. '
                              'Measure approved defaults from the given state and preserve explicit source styles, '
                              'conditional rows, focus and original native action semantics. Give the live nodes the '
                              'approved frame IDs. Verify the form and its presentation host separately. '
                              'Mount an approved background Form on its page behind the overlay, and keep active '
                              'Sheet Form frames inside the presentation.')
                if any(form.get('source_layout_metrics') for form in packet['visual_standard']['form_layout'].values()):
                    prompt.append('Use the approved source_layout_metrics for group order, row size and inner control '
                                  'insets. Apply the group gap once and preserve sibling and conditional-row geometry. '
                                  'Measure system-added spacing before keeping a native card theme.')
            if packet['visual_standard'].get('rolling_calendar'):
                prompt.append('Implement the approved calendar default as elapsed time at initialization. '
                              'Keep existing and manually selected values. Capture the configured fresh-default step '
                              'with both date and time controls and its original capture timestamp.')
        if packet.get('shared_actions'):
            prompt.extend(['', 'Use the referenced shared actions in packet.json. Read the bound owner and '
                           'consumer sections. Keep request, completion, failure and cancellation distinct.'])
        for gap in gaps:
            mode = 'SOURCE_ONLY' if gap['state_id'] in alternatives else 'BLOCKED'
            prompt.append(f'- {mode} {gap["state_id"]} {gap["detail"]}')
        if alternatives:
            prompt.extend(['', 'Use each approved Swift proof to implement its state.',
                           'Record its source proof input in input_applications.',
                           'Record image observations only for supplied runtime frames.',
                           'Source-only states remain blocked for visual acceptance.'])
        elif advisory:
            prompt.extend([
                '',
                'Source-only behavior gaps: ' + ', '.join(source_only_states),
                'Implement the declared states from their approved Swift/ObjC anchors after the host authorizes',
                'work with gaps under Stage 1 policy. Use all supplied visual inputs for the other states.',
                'Do not report image observations for missing states. G0 remains BLOCKED until evidence is supplied.',
            ])
        prompt_bytes = ('\n'.join(prompt) + '\n').encode('utf-8')
        result['prompt_sha256'] = sha256(prompt_bytes)
        old = next((row for row in records if row['event'] == 'prepare' and row['dispatch_id'] == dispatch_id), None)
        if old:
            if old['result'] != result:
                raise ValueError(f'{dispatch_id} has different frozen inputs. Use a new attempt.')
            checked_artifact(destination / 'packet.json', result['packet_sha256'])
            checked_artifact(destination / 'prompt.md', result['prompt_sha256'])
            checked_artifact(destination / 'inventory.json', source['sha256'])
            return result
        save_directory(destination, {'packet.json': packet_bytes, 'prompt.md': prompt_bytes,
                                     'inventory.json': inventory_bytes})
        append_event(folder, records, {'event': 'prepare', 'dispatch_id': dispatch_id, 'result': result})
        return result


def check_required_inputs(root, *, resume_pending=False, unit_ids: set[str] | None = None):
    """Check approved dispatch inputs without creating per-unit attempts."""
    scope = _dispatch_scope(root)
    index_path, index_bytes, index, inventory_path, _, inventory = scope
    source = index['inventory_source']
    required = [unit['unit_id'] for unit in inventory['units'] if unit.get('required') is not False]
    if unit_ids is not None:
        if not unit_ids:
            raise ValueError('select at least one required dispatch unit')
        unexpected = unit_ids.difference(required)
        if unexpected:
            raise ValueError(f"selected dispatch units are not required: {', '.join(sorted(unexpected))}")
        required = [unit_id for unit_id in required if unit_id in unit_ids]
    folder = dispatch_root(root)
    event_path = folder / 'events.jsonl'
    event_bytes = event_path.read_bytes() if resume_pending and event_path.is_file() else None
    records = _parse_events(event_bytes) if resume_pending else None
    units = []
    for unit_id in required:
        result = prepare(root, unit_id, 1, check_only=True, resume_pending=resume_pending,
                         _scope=scope, _records=records)
        result['checked_inputs_count'] = len(result.pop('checked_inputs'))
        result.pop('inventory_sha256')
        result.pop('scope')
        units.append(result)
    checked_artifact(inventory_path, source['sha256'])
    checked_artifact(index_path, sha256(index_bytes))
    if resume_pending:
        current_events = event_path.read_bytes() if event_path.is_file() else None
        if current_events != event_bytes:
            raise ValueError('dispatch events changed while checking required inputs')
    ready = sum(unit['status'] == 'READY' for unit in units)
    source_only = sum(unit['status'] == 'SOURCE_ONLY' for unit in units)
    blocked = len(units) - ready - source_only
    result_scope = 'REQUIRED_INPUT_CHECK_ONLY' if unit_ids is None else 'SELECTED_REQUIRED_INPUT_CHECK_ONLY'
    status = 'BLOCKED' if not units or blocked else 'SOURCE_ONLY' if source_only else 'READY'
    result = {'status': status, 'scope': result_scope, 'inventory_sha256': source['sha256'],
              'required_units': len(units), 'ready_units': ready, 'blocked_units': blocked, 'units': units}
    if source_only:
        result.update(source_only_units=source_only, visual_status='BLOCKED')
    return result


def read_prepared(root, records, dispatch_id):
    if not NAME.fullmatch(dispatch_id):
        raise ValueError('invalid dispatch_id')
    prepared = next((row['result'] for row in records if row['event'] == 'prepare' and row['dispatch_id'] == dispatch_id), None)
    if prepared is None:
        raise ValueError(f'dispatch not prepared: {dispatch_id}')
    directory = dispatch_root(root) / dispatch_id
    packet_bytes = checked_artifact(directory / 'packet.json', prepared['packet_sha256'])
    packet = json.loads(packet_bytes)
    prompt = checked_artifact(directory / 'prompt.md', prepared['prompt_sha256'])
    inventory = checked_artifact(directory / 'inventory.json', packet['inventory_source']['sha256'])
    return prepared, packet, {'packet.json': packet_bytes, 'prompt.md': prompt, 'inventory.json': inventory}


def read_completed(root, records, dispatch_id):
    completed = next((row['result'] for row in records if row['event'] == 'complete' and row['dispatch_id'] == dispatch_id), None)
    if completed:
        directory = _project_file(root, completed['archive_path'])
        preflight = checked_artifact(directory / 'preflight.json', completed['preflight_sha256'])
        for name, expected in json.loads(preflight)['archive_sha256'].items():
            checked_artifact(_project_file(root, str(directory / name)), expected)
        packet = _read_object(directory / 'packet.json')
        for item in packet['required_inputs']:
            checked_artifact(_project_file(root, item['object']), item['sha256'])
    return completed


def complete(root, dispatch_id):
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        prepared, packet, files = read_prepared(root, records, dispatch_id)
        existing = read_completed(root, records, dispatch_id)
        if existing:
            from .ui_design_review import unit_status
            return {**existing, 'ui_design': unit_status(root, records, dispatch_id)}
        unit = select_unit(json.loads(files['inventory.json']), prepared['unit_id'])
        for item in packet['required_inputs']:
            checked_artifact(_project_file(root, item['object']), item['sha256'])
        errors, warnings = [], []
        if packet.get('bundle_identity'):
            try:
                sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'i2h-spec/scripts'))
                from ios_bundle_identity import reference as identity_reference, target_bundle
                if packet['bundle_identity'] != identity_reference(root):
                    raise ValueError('frozen source bundle identity is stale')
                if target_bundle(root) != packet.get('expected_bundle_id'):
                    raise ValueError('AppScope/app.json5 must use the approved source-first bundle identity')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append({'code': 'bundle_identity_mismatch', 'detail': str(exc),
                               'unit_id': unit['unit_id'], 'root_cause': 'information_gap'})
        inventory_source = packet['inventory_source']
        source_states = set()
        try:
            active_path, active, active_bytes = load_inventory_bytes(root, None)
            if active_path != _project_file(root, inventory_source['path']) or sha256(active_bytes) != inventory_source['sha256']:
                raise ValueError('dispatch inventory differs from current approved authority')
        except (OSError, ValueError) as exc:
            errors.append({'code': 'approved_inventory_changed', 'detail': str(exc), 'unit_id': unit['unit_id'],
                           'root_cause': 'information_gap'})
        else:
            try:
                source_states = source_only_proof_states(root, active_path, active, unit, packet)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append({'code': 'source_only_proof_invalid', 'detail': str(exc), 'unit_id': unit['unit_id'],
                               'root_cause': 'information_gap'})
        for gap in prepared['input_gaps']:
            if gap['state_id'] in source_states:
                warnings.append({**gap, 'unit_id': unit['unit_id'], 'resolution': 'source_only'})
            else:
                errors.append({**gap, 'unit_id': unit['unit_id'], 'root_cause': 'information_gap'})
        artifacts = {
            'output.ets': _project_file(root, unit['output']['file']),
            'conversion-report.json': _project_file(root, f'spec/execution/conversion-reports/{unit["unit_id"]}.json'),
        }
        for name, path in artifacts.items():
            if path.is_file():
                files[name] = path.read_bytes()
        _check_unit(root, unit, {**packet, 'packet_sha256': prepared['packet_sha256']},
                    errors, warnings, check_host=False)
        if packet.get('text_style_fidelity') and 'output.ets' in files:
            from .ios_text_style import check_exact_styles

            try:
                style_errors = check_exact_styles(root, unit['output'], packet['text_style_fidelity'])
            except (OSError, KeyError, ValueError) as exc:
                style_errors = [str(exc)]
            errors.extend({'code': 'source_text_style_mismatch', 'detail': detail, 'unit_id': unit['unit_id'],
                           'root_cause': 'product_defect'} for detail in style_errors)
        if tint := packet.get('tab_backdrop_tint'):
            from .ios_alignment import active_plan
            from .ios_tab_tint import resource_errors
            from .ui_floating_tabbar import has_mounted_tab_tint

            try:
                current_plan = active_plan(root)
                if not current_plan or current_plan[0] != packet['check3_alignment']['plan']:
                    raise ValueError('tab tint dispatch differs from the current approval')
                tint_errors = resource_errors(root, unit['output'], tint)
                if not has_mounted_tab_tint(root, unit['output'], tint):
                    tint_errors.append('tab tint must be mounted after the backdrop and before the tab controls')
            except (OSError, KeyError, ValueError) as exc:
                tint_errors = [str(exc)]
            errors.extend({'code': 'tab_backdrop_tint_invalid', 'detail': detail, 'unit_id': unit['unit_id'],
                           'root_cause': 'product_defect'} for detail in tint_errors)
        if 'output.ets' in files and (artwork := packet.get('visual_standard', {}).get('artwork')):
            from .ios_visual_rendering import check_artwork_delivery

            try:
                findings = check_artwork_delivery(
                    root, files['output.ets'].decode('utf-8'), unit, artwork.values(),
                    size_contracts=packet['visual_standard'].get('artwork_size_contracts'),
                )
            except UnicodeDecodeError:
                findings = []  # _check_unit already reports unreadable ArkTS.
            errors.extend({**finding, 'root_cause': 'product_defect'} for finding in findings)
        if 'output.ets' in files and (packet.get('date_format_calls') or packet.get('share_link_calls')
                                     or packet.get('asset_icon_fidelity') or any(
            row.get('role') == 'label' and row.get('target_symbol')
            for row in packet.get('system_symbol_fidelity', [])
        )):
            from ui_obligation_gate import check_asset_icons, check_date_formats, check_label_symbols, check_share_links
            try:
                arkts = files['output.ets'].decode('utf-8')
                findings = check_label_symbols(arkts, unit) + check_date_formats(arkts, unit) + check_share_links(arkts, unit)
                findings.extend(check_asset_icons(root, arkts, unit, check_media=False))
            except UnicodeDecodeError:
                findings = []  # _check_unit already reports unreadable ArkTS.
            errors.extend({**finding, 'root_cause': 'product_defect'} for finding in findings)
        if 'conversion-report.json' in files:
            try:
                report = json.loads(files['conversion-report.json'])
                observations = {(item['state_id'], item['comparison_id']) for item in report.get('image_observations', [])}
            except (AttributeError, TypeError, KeyError, ValueError):
                observations = set()
            for item in packet['required_inputs']:
                if item['kind'] == 'screenshot_png' and (item['state_id'], item['input_id']) not in observations:
                    errors.append({'code': 'image_observation_missing', 'unit_id': unit['unit_id'],
                                   'state_id': item['state_id'], 'input_id': item['input_id'],
                                   'root_cause': 'product_defect'})
            for state in sorted({name for name, _ in observations} & source_states):
                errors.append({'code': 'source_only_image_observation', 'unit_id': unit['unit_id'],
                               'state_id': state, 'root_cause': 'product_defect'})
        for name, path in artifacts.items():
            current = path.read_bytes() if path.is_file() else None
            if current != files.get(name):
                raise ValueError(f'conversion output changed during G0 preflight: {path}')
        status = 'BLOCKED' if errors else 'SOURCE_ONLY' if source_states else 'PASS'
        preflight = {'schema_version': 2, 'policy_gate': 'execute.stage1-g0', 'dispatch_id': dispatch_id,
                     'unit_id': unit['unit_id'], 'status': status,
                     'failure_findings': errors, 'warnings': warnings,
                     'archive_sha256': {name: sha256(data) for name, data in files.items()}}
        if packet.get('page_ui_contract', {}).get('implementation_policy') == 'contract-driven-v1':
            preflight['conversion_contract'] = {
                'implementation_policy': 'contract-driven-v1',
                'source_expectations_sha256': packet['page_ui_contract']['source_expectations_sha256'],
                'assessment_entry': 'ui_dispatch.py contract-assess',
                'original_machine_findings_overridden': False, 'runtime_verified': False,
            }
        if status == 'SOURCE_ONLY':
            preflight.update(result_scope='SOURCE_ONLY', structural_status='PASS', visual_status='BLOCKED')
        files['preflight.json'] = json_bytes(preflight)
        archive = folder / dispatch_id / 'g0'
        save_directory(archive, files)
        result = {**prepared, 'status': preflight['status'], 'archive_path': project_relative(root, archive),
                  'preflight_sha256': sha256(files['preflight.json']), 'failure_findings': errors}
        append_event(folder, records, {'event': 'complete', 'dispatch_id': dispatch_id, 'result': result})
        from .ui_design_review import unit_status
        return {**result, 'ui_design': unit_status(root, events(folder), dispatch_id)}


def apply_native_controls(root, dispatch_id, *, node_ids=None):
    from .ios_native_controls import CAPABILITIES, TEMPLATES, node_controls, output_file, render

    folder = dispatch_root(root)
    with locked(folder):
        _, packet, _ = read_prepared(root, events(folder), dispatch_id)
        _, _, inventory = load_inventory_bytes(root, None)
        if digest(packet['inventory_source']['sha256']) != sha256(inventory):
            raise ValueError('native controls dispatch belongs to a different approved inventory')
        nodes = node_controls(packet.get('page_ui_contract'))
        wanted = set(node_ids) if node_ids is not None else {n['id'] for n in nodes}
        if not wanted or wanted - {n['id'] for n in nodes}:
            raise ValueError('requested native controls are not in this approved dispatch')
        writes, seen, results = [], set(), []
        # Prevalidate every target before any write, including conflicts and aliases.
        for node in nodes:
            if node['id'] not in wanted:
                continue
            target = output_file(root, packet['output'], node['component'])
            if target in seen:
                raise ValueError('independent native nodes require distinct output components')
            seen.add(target)
            template = TEMPLATES / CAPABILITIES[node['native_control']['kind']][2]
            required = next((r for r in packet['required_inputs'] if r['input_id'] == 'native-control:' + node['id']), None)
            if not required or sha256(template.read_bytes()) != required['sha256']:
                raise ValueError('native control template differs from the prepared dispatch')
            data = render(node['component'], node['native_control'])
            if target.exists() and (not target.is_file() or target.read_bytes() != data):
                raise ValueError('native control target contains different existing content')
            writes.append((target, data))
            results.append({'node_id': node['id'], 'kind': node['native_control']['kind'],
                            'file': project_relative(root, target), 'sha256': sha256(data),
                            'pending': node['native_control']['pending']})
        for target, data in writes:
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                atomic_write(target, data)
    return {'status': 'PARTIAL' if any(r['pending'] for r in results) else 'READY',
            'verification_scope': 'SOURCE_CODE_ONLY', 'dispatch_id': dispatch_id, 'controls': results}


def apply_tab_tint(root, dispatch_id):
    from .ios_alignment import active_plan
    from .ios_tab_tint import apply_resource_colors

    folder = dispatch_root(root)
    with locked(folder):
        _, packet, _ = read_prepared(root, events(folder), dispatch_id)
        approved = active_plan(root)
        tint = packet.get('tab_backdrop_tint')
        if not tint or not approved or approved[0] != packet['check3_alignment']['plan']:
            raise ValueError('dispatch has no floating tab tint bound to the current visual approval')
        paths = apply_resource_colors(root, packet['output'], tint)
    return {'status': 'READY', 'dispatch_id': dispatch_id, 'tab_backdrop_tint': tint, 'resources': paths}


def apply_glass_button_style(root, dispatch_id):
    """Install the shared appearance code for a prepared source-backed glass button unit."""
    folder = dispatch_root(root)
    with locked(folder):
        _, packet, _ = read_prepared(root, events(folder), dispatch_id)
        _, _, inventory = load_inventory_bytes(root, None)
        if digest(packet['inventory_source']['sha256']) != sha256(inventory):
            raise ValueError('glass button dispatch belongs to a different approved inventory')
        rules = [row for row in packet.get('button_surface_fidelity', ())
                 if row['basis'] in {'explicit_button_style', 'native_toolbar_context'}]
        if not rules:
            raise ValueError('dispatch has no native Button glass surface in the approved source')
        output = _project_file(root, packet['output']['file'])
        ets = next((parent for parent in output.parents if parent.parts[-3:] == ('src', 'main', 'ets')), None)
        if ets is None:
            raise ValueError('glass button owner must be in an ArkTS application module')
        name = 'I2HGlassButtonModifier.ets'
        source = (Path(__file__).resolve().parents[1] / 'templates' / name).read_bytes()
        destination = _project_file(root, str(ets / 'common' / name))
        if destination.is_file():
            if destination.read_bytes() != source:
                raise ValueError('existing glass button modifier differs from the shared template')
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(destination, source)
    return {'status': 'READY', 'dispatch_id': dispatch_id, 'file': project_relative(root, destination),
            'sha256': sha256(source), 'source_surfaces': rules}


def apply_artwork(root, dispatch_id):
    from ui_obligation_gate import _icon_media_dirs
    from .ios_alignment import active_plan

    folder = dispatch_root(root)
    with locked(folder):
        prepared, packet, _ = read_prepared(root, events(folder), dispatch_id)
        approved = active_plan(root)
        visual = packet.get('visual_standard', {})
        if not approved or visual.get('plan') != approved[0] or not visual.get('artwork'):
            raise ValueError('dispatch has no reusable artwork bound to the current visual plan')
        outputs = _icon_media_dirs(root, packet['output'])
        if not outputs:
            raise ValueError('dispatch output has no module media directory')
        media_dir = _project_file(root, project_relative(root, outputs[0]))
        inputs = {row['input_id']: row for row in packet['required_inputs']
                  if row['kind'] == 'visual_standard_icon_artwork'}
        resources = {}
        names = set()
        for ident, row in visual['artwork'].items():
            ref, media = row['ref'], row['target_media']
            item = inputs[f'visual-standard:artwork:{ident}']
            data = checked_artifact(_project_file(root, item['object']), ref['sha256'])
            path = _project_file(media_dir, media + Path(ref['path']).suffix.lower())
            if (row['owner_unit'] != prepared['unit_id'] or item['sha256'] != digest(ref['sha256'])
                    or (media in names and path not in resources)
                    or (path in resources and resources[path] != data)):
                raise ValueError(f'conflicting approved icon artwork: {media}')
            alternatives = [file for directory in outputs for file in directory.glob(f'{media}.*')]
            if any(file.is_symlink() or file.resolve() != path or not file.is_file() or file.read_bytes() != data
                   for file in alternatives):
                raise ValueError(f'icon artwork conflicts with existing app.media.{media}')
            names.add(media)
            resources[path] = data
        media_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=media_dir) as staging:
            for path, data in resources.items():
                candidate = Path(staging) / path.name
                candidate.write_bytes(data)
                try:
                    os.link(candidate, path)
                except FileExistsError:
                    checked_artifact(path, sha256(data))
        return {'status': 'READY', 'dispatch_id': dispatch_id,
                'media': [{'path': project_relative(root, path), 'sha256': sha256(data)}
                          for path, data in resources.items()]}


def reuse_metadata(root, dispatch_id, packet_path):
    folder = dispatch_root(root)
    with locked(folder):
        prepared, _, _ = read_prepared(root, events(folder), dispatch_id)
        checked_artifact(_project_file(root, packet_path), prepared['packet_sha256'])
        return {**prepared, 'reused': True}


def attempts_for_inventory(root, records, inventory_hash):
    attempts = {}
    stale_units = set()
    for event in records:
        if event['event'] != 'prepare':
            continue
        row = event['result']
        raw = checked_artifact(_project_file(root, row['packet_path']), row['packet_sha256'])
        packet = json.loads(raw)
        unit = row['unit_id']
        if digest(packet['inventory_source']['sha256']) == inventory_hash:
            attempts.setdefault(unit, []).append(row)
        else:
            stale_units.add(unit)
    for rows in attempts.values():
        rows.sort(key=lambda row: row['attempt'])
    return attempts, stale_units


def first_archived_g0(root, records, attempts):
    """Return the earliest numbered attempt with an actual archive in this approved scope."""
    completed = {event['dispatch_id'] for event in records if event['event'] == 'complete'}
    for row in attempts:
        if row['dispatch_id'] in completed:
            return read_completed(root, records, row['dispatch_id'])
    return None


def prior_authority_history(root, records, inventory_hash):
    """Read only the history preceding the selected authority's first dispatch."""
    earlier = []
    boundary = len(records)
    for position, event in enumerate(records):
        if event['event'] != 'prepare':
            continue
        row = event['result']
        raw = checked_artifact(_project_file(root, row['packet_path']), row['packet_sha256'])
        previous = digest(json.loads(raw)['inventory_source']['sha256'])
        if previous == inventory_hash:
            boundary = position
            break
        earlier.append((row, previous))
    history = {}
    for row, previous in earlier:
        completed = read_completed(root, records[:boundary], row['dispatch_id'])
        history.setdefault(row['unit_id'], []).append({
            'unit_id': row['unit_id'], 'dispatch_id': row['dispatch_id'], 'inventory_sha256': previous,
            'status': completed['status'] if completed else 'NOT_RUN',
            'archive_path': completed['archive_path'] if completed else None,
        })
    return history


def packet_inputs(packet):
    return {key: value for key, value in packet.items() if key not in {'attempt', 'dispatch_id', 'ui_reuse_context'}}


def resumable_preparation(root, unit_id, packet, *, records=None):
    """Find the earliest equivalent pending preparation after the latest completed attempt."""
    folder = dispatch_root(root)
    if records is None:
        records = events(folder)
    rows = [event['result'] for event in records if event['event'] == 'prepare' and event['result']['unit_id'] == unit_id]
    checkpoint = packet['inventory_source']['sha256']
    # The event does not duplicate the inventory digest. Verify it from the frozen packet.
    completed_ids = {event['dispatch_id'] for event in records if event['event'] == 'complete'}
    prepared_for_scope = []
    for row in rows:
        if row['status'] != 'READY' and row['dispatch_id'] not in completed_ids:
            continue
        prepared, old_packet, _ = read_prepared(root, records, row['dispatch_id'])
        if old_packet['inventory_source']['sha256'] == checkpoint:
            prepared_for_scope.append((prepared, old_packet))
    latest_complete = max((row['attempt'] for row, _ in prepared_for_scope
                           if row['dispatch_id'] in completed_ids), default=0)
    report_path = _project_file(root, f'spec/execution/conversion-reports/{unit_id}.json')
    bound_dispatch = _read_object(report_path).get('dispatch_id') if report_path.is_file() else None
    for prepared, old_packet in sorted(prepared_for_scope, key=lambda item: item[0]['attempt']):
        if (prepared['attempt'] <= latest_complete or packet_inputs(old_packet) != packet_inputs(packet)
                or (bound_dispatch is not None and prepared['dispatch_id'] != bound_dispatch)):
            continue
        archive = folder / prepared['dispatch_id'] / 'g0'
        if archive.exists():
            raise ValueError(f'G0 archive without a complete event: {prepared["dispatch_id"]}')
        for item in old_packet['required_inputs']:
            checked_artifact(_project_file(root, item['object']), item['sha256'])
        return prepared
    return None


def current_g0(root, records, attempts):
    """Use an archived result across a pending retry with byte-equivalent inputs."""
    if not attempts:
        return None
    latest_id = attempts[-1]['dispatch_id']
    latest = read_completed(root, records, latest_id)
    if latest is not None or len(attempts) == 1:
        return latest
    for attempt in reversed(attempts[:-1]):
        candidate = read_completed(root, records, attempt['dispatch_id'])
        if candidate is not None:
            break
    else:
        return None
    if candidate['status'] not in {'PASS', 'SOURCE_ONLY'}:
        return None
    prepared, packet, _ = read_prepared(root, records, latest_id)
    if prepared['status'] == 'BLOCKED':
        return None
    archive = _project_file(root, candidate['archive_path'])
    old = _read_object(archive / 'packet.json')
    if packet_inputs(packet) != packet_inputs(old):
        return None
    output = _project_file(root, packet['output']['file'])
    report = _project_file(root, f'spec/execution/conversion-reports/{prepared["unit_id"]}.json')
    if (not output.is_file() or output.read_bytes() != (archive / 'output.ets').read_bytes()
            or not report.is_file() or report.read_bytes() != (archive / 'conversion-report.json').read_bytes()):
        return None
    return candidate


def recovery_review(root):
    """Compare current prepared units with their last passing historical G0."""
    folder = dispatch_root(root)
    with locked(folder):
        inventory_path, inventory, raw_inventory = load_inventory_bytes(root, None)
        inventory_hash = sha256(raw_inventory)
        records = events(folder)
        current, _ = attempts_for_inventory(root, records, inventory_hash)
        passing = {}
        for event in records:
            row = event['result']
            if event['event'] == 'complete' and row['status'] == 'PASS':
                passing.setdefault(row['unit_id'], []).append(row)
        units = []
        for unit in inventory['units']:
            if unit.get('required') is False:
                continue
            name = unit['unit_id']
            attempts = current.get(name, [])
            row = {'unit_id': name, 'status': 'NEEDS_CURRENT_DISPATCH'}
            if not attempts:
                units.append(row)
                continue
            prepared, packet, _ = read_prepared(root, records, attempts[-1]['dispatch_id'])
            row['dispatch_id'] = prepared['dispatch_id']
            if prepared['status'] == 'BLOCKED':
                row.update(status='INPUT_BLOCKED', input_gaps=prepared['input_gaps'])
            elif (completed := current_g0(root, records, attempts)) and completed['status'] in {'PASS', 'SOURCE_ONLY'}:
                row['status'] = 'CURRENT_G0_' + completed['status']
                row['g0_dispatch_id'] = completed['dispatch_id']
            elif old_attempts := passing.get(name):
                previous = max(old_attempts, key=lambda row: row['attempt'])
                old = read_completed(root, records, previous['dispatch_id'])
                archive = _project_file(root, old['archive_path'])
                old_packet = _read_object(archive / 'packet.json')
                old_unit = select_unit(_read_object(archive / 'inventory.json'), name)
                packet_fields = (packet.keys() | old_packet.keys()) - {'inventory_source', 'attempt', 'dispatch_id'}
                changed_fields = sorted(key for key in packet_fields if packet.get(key) != old_packet.get(key))
                changed_unit_fields = sorted(key for key in unit.keys() | old_unit.keys()
                                             if unit.get(key) != old_unit.get(key))
                output = _project_file(root, packet['output']['file'])
                output_changed = not output.is_file() or output.read_bytes() != (archive / 'output.ets').read_bytes()
                row.update(status='REVIEW_REQUIRED', previous_dispatch_id=old['dispatch_id'],
                           changed_packet_fields=changed_fields, changed_unit_fields=changed_unit_fields,
                           output_changed=output_changed)
            else:
                row['status'] = 'REVIEW_REQUIRED'
                row['reason'] = 'no_passing_historical_g0'
            units.append(row)
        checked_artifact(inventory_path, inventory_hash)
    ready = units and all(row['status'] in {'CURRENT_G0_PASS', 'CURRENT_G0_SOURCE_ONLY'} for row in units)
    source_only = any(row['status'] == 'CURRENT_G0_SOURCE_ONLY' for row in units)
    result = {'schema_version': 1, 'status': 'SOURCE_ONLY' if ready and source_only else 'PASS' if ready else 'BLOCKED',
              'inventory_sha256': inventory_hash, 'units': units}
    if source_only:
        result['visual_status'] = 'BLOCKED'
    return result


def aggregate_g0(root):
    folder = dispatch_root(root)
    with locked(folder):
        _, inventory, raw_inventory = load_inventory_bytes(root, None)
        inventory_hash = sha256(raw_inventory)
        records = events(folder)
        attempts, stale_units = attempts_for_inventory(root, records, inventory_hash)
        units = []
        for unit in inventory['units']:
            if unit.get('required') is False:
                continue
            name = unit['unit_id']
            rows = attempts.get(name, [])
            if not rows and name in stale_units:
                units.append({'unit_id': name, 'status': 'STALE', 'code': 'approved_inventory_changed'})
                continue
            archived = first_archived_g0(root, records, rows)
            units.append(archived or {'unit_id': name, 'status': 'NOT_RUN', 'code': 'first_g0_archive_missing'})
        result = {'schema_version': 2, 'policy_gate': 'execute.stage1-g0', 'result_scope': 'ORIGINAL_G0',
                  'status': 'PASS' if units and all(row['status'] == 'PASS' for row in units) else 'BLOCKED',
                  'stage1_complete': False, 'required_units': len(units), 'units': units}
        if inventory.get('baseline_ancestor_sha256') or any(row['status'] == 'SOURCE_ONLY' for row in units):
            history = prior_authority_history(root, records, inventory_hash)
            for row in units:
                if row['unit_id'] in history:
                    row['prior_authority_history'] = history[row['unit_id']]
            structural = bool(units) and all(row['status'] in {'PASS', 'SOURCE_ONLY'} for row in units)
            result.update(structural_status='PASS' if structural else 'BLOCKED', visual_status='BLOCKED',
                          inventory_sha256=inventory_hash)
        if units and all(row['status'] in {'PASS', 'BLOCKED', 'SOURCE_ONLY'} for row in units):
            destination = folder / 'g0' / f'{inventory_hash}.json'
            destination.parent.mkdir(exist_ok=True)
            raw = json_bytes(result)
            if destination.exists():
                original = destination.read_bytes()
                if original != raw:
                    # This older online PASS shape is already archived in valid projects.
                    online_pass = {**result, 'inventory_sha256': inventory_hash,
                                   'structural_status': 'PASS', 'visual_status': 'BLOCKED'}
                    if result['status'] != 'PASS' or original != json_bytes(online_pass):
                        raise ValueError('original aggregate already exists for a different approved scope')
                    result, raw = online_pass, original
            else:
                atomic_write(destination, raw)
            first = folder / 'g0.json'
            if not first.exists():
                atomic_write(first, raw)
        return result
