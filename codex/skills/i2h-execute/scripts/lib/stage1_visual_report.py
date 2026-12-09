"""Stage 1 visual acceptance summary.

This module is intentionally deterministic and has no model or network dependency.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import monotonic
from typing import Any

from .ios_alignment import (
    METHODS, NATIVE_SURFACES, active_plan, checked_plan, for_comparison, plan_pointer,
    style_context_hashes, style_sections_for_comparison, validate_current_scope,
)
from . import check3_items
from .stage1_visual_acceptance import accept, report as acceptance_report
from .ios_stage1_scope import build_scope_from_inventory
from .ios_stage1_summary import current_comparison_report
from .ios_stage1_visual_gate import (
    BACKGROUND_STATE_CONTRACT, VIEWPORT_FAILURE_KIND, _arrival, _checked_json, _checked_ref, _comparison, _index, assess_visual,
    appearance_binding, appearance_context_issue, conflicting_state_pairs, relationship_replay_options, required_viewport_failures,
    shared_capture_groups, tab_features,
)
from .ios_ui_delivery_gate import _project_file
from .ios_ui_dispatch import atomic_write, checked_artifact, digest, json_bytes, save_directory, sha256
from .ios_ui_relationships import TAB_OCCLUSION_CONTRACT, compare_relationships
from .ios_visual_standard import ICON_GEOMETRY_CONTRACT
from .stage1_contract import source_digest
from .ui_floating_tabbar import mounted_floating_tab_ids
from .visual_review_reuse import (
    APPEARANCE_REVIEW_PROVIDER, FLASH_RECHECK_MODELS, attempted_labeled_rechecks, labeled_recheck_ids,
    require_review_provider,
)


def reference(root, value):
    if isinstance(value, dict):
        _checked_ref(root, value)
        return value
    path = _project_file(root / 'spec', value)
    raw = path.read_bytes()
    if not raw:
        raise ValueError(f'empty evidence: {path}')
    return {'path': path.relative_to(root / 'spec').as_posix(), 'sha256': sha256(raw)}


def _alignment(root, scope, path=None):
    if path is None:
        result = active_plan(root)
    else:
        ref = plan_pointer(root, path)
        result = ref, checked_plan(root, ref)
    if result is not None:
        validate_current_scope(root, scope, result[1])
    return result


def preflight_capture(root, scope_path, scope, capture, *, bound=False, expected_hap=None):
    """Prepare the approved comparisons before a model is asked to judge them."""
    scope_hash = sha256(scope_path.read_bytes())
    source_hash = scope['source_sha256']
    if scope.get('status') not in {'READY', 'BLOCKED'} or digest(source_hash) != digest(source_digest(root)):
        return {}, {pair['pair_id']: 'approved visual scope is invalid or target source has changed'
                    for pair in scope['pairs']}, []
    if any(finding.get('code') in {'visual_pair_unbound', 'visual_pair_missing'}
           for finding in scope.get('failure_findings', [])):
        return {}, {pair['pair_id']: 'approved visual pair mapping is incomplete'
                    for pair in scope['pairs']}, []
    rows, gaps, installations = {}, {}, set()
    for pair in scope['pairs']:
        name = pair['pair_id']
        try:
            baseline = pair['baseline']
            if baseline.get('evidence_kind') != 'ios-accessibility-json':
                reason = baseline.get('reason', 'approved iOS runtime baseline is unavailable')
                raise ValueError(f'source baseline blocked: {reason}')
            if name not in capture:
                raise ValueError('capture missing for approved pair')
            captured = capture[name]
            if captured.get('blocked') or captured.get('arrival_failure'):
                raise ValueError('pair did not arrive at the approved state')
            if 'frames' not in captured:
                raise ValueError('formal comparison frames missing; diagnostic captures require a native arrival receipt and bound frames')
            for field in ('png', 'ui_json'):
                source = _project_file(root, baseline[f'{field}_path'])
                if sha256(source.read_bytes()) != digest(baseline[f'{field}_sha256']):
                    raise ValueError(f'approved iOS {field} SHA-256 mismatch')
            observed = _index(captured['frames'], 'comparison_id')
            if observed.keys() != {frame['comparison_id'] for frame in pair['comparisons']}:
                raise ValueError('captured comparison IDs differ from the frozen pair')
            arrival = reference(root, captured['arrival_receipt'])
            receipt = _checked_json(root, arrival)
            identity = _arrival(root, pair, {'arrival_receipt': arrival}, scope_hash, source_hash, receipt=receipt)
            if expected_hap is not None and identity[0] != expected_hap:
                raise ValueError('capture HAP differs from the verified application package')
            if bound or 'frames' in receipt:
                if 'frames' not in receipt:
                    raise ValueError('native arrival receipt is missing bound frames')
                if _index(receipt['frames'], 'comparison_id') != observed:
                    raise ValueError('capture frames differ from the native arrival receipt')
            frames = []
            for frame in observed.values():
                if 'appearance_context' in frame and 'frames' not in receipt:
                    raise ValueError('target appearance context requires a native arrival frame')
                appearance_binding(baseline, frame)
                if bound and any(not isinstance(frame.get(key), dict) for key in ('harmony_png', 'harmony_xml')):
                    raise ValueError('native arrival must bind image and control tree SHA-256')
                image = reference(root, frame['harmony_png'])
                tree = reference(root, frame['harmony_xml'])
                _, image_bytes = _checked_ref(root, image)
                if not image_bytes.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')):
                    raise ValueError('target screenshot is not PNG or JPEG')
                nodes = _checked_json(root, tree)
                if not nodes.get('nodes') and not nodes.get('children'):
                    raise ValueError('target accessibility tree is empty')
                frames.append({**frame, 'harmony_png': image, 'harmony_xml': tree})
            rows[name] = {'pair_id': name, 'arrival_receipt': arrival, 'frames': frames}
            installations.add(identity)
        except (OSError, TypeError, KeyError, ValueError) as exc:
            gaps[name] = str(exc)
    if len(installations) > 1:
        for name in rows:
            gaps[name] = 'captured pairs use different HAPs or devices'
        rows.clear()
    groups = shared_capture_groups({pair['pair_id']: pair for pair in scope['pairs']}, rows)
    for name in sorted(conflicting_state_pairs(groups)):
        gaps[name] = 'distinct states of the same page with different source evidence share one target image and tree'
        del rows[name]
    return rows, gaps, groups


def capture_index(root, scope_path, arrival_paths, *, base_index=None, expected_hap=None):
    scope = _read(scope_path)
    if scope != build_scope_from_inventory(root, None):
        raise ValueError('visual scope is stale or differs from the approved inventory')
    approved = _index(scope.get('pairs'), 'pair_id')
    rows = []
    for path in arrival_paths:
        arrival = reference(root, path)
        receipt = _checked_json(root, arrival)
        row = {'pair_id': receipt['pair_id'], 'arrival_receipt': arrival}
        if 'frames' in receipt:
            row['frames'] = receipt['frames']
        rows.append(row)
    capture = _index(rows, 'pair_id')
    if base_index is not None:
        prior = _read(base_index)
        if (prior.get('capture_contract') != 'native-arrival-v1'
                or prior.get('scope_sha256') != sha256(scope_path.read_bytes())
                or prior.get('status') not in {'READY', 'BLOCKED'}):
            raise ValueError('base capture index must match the current approved scope')
        original = _index(prior.get('pairs'), 'pair_id')
        prior_gaps = _index(prior.get('capture_gaps', []), 'pair_id')
        if (not original or original.keys() & prior_gaps.keys()
                or original.keys() | prior_gaps.keys() != approved.keys()
                or (prior.get('status') == 'READY') != (scope['status'] == 'READY' and not prior_gaps)):
            raise ValueError('base capture index must account for the complete approved scope')
        if prior.get('expected_hap_sha256') is not None:
            prior_hap = digest(prior['expected_hap_sha256'])
            if expected_hap is not None and digest(expected_hap) != prior_hap:
                raise ValueError('expected HAP differs from the base capture package')
            expected_hap = prior_hap
        # Revalidate the baseline installation even if every pair is replaced.
        scope_hash = sha256(scope_path.read_bytes())
        source_hash = scope['source_sha256']
        first = next(iter(original))
        baseline_identity = _arrival(root, approved[first], original[first], scope_hash, source_hash)
        for name, row in capture.items():
            if name not in approved:
                raise ValueError('replacement arrival is outside the approved visual scope')
            try:
                replacement_identity = _arrival(root, approved[name], row, scope_hash, source_hash)
            except (OSError, TypeError, KeyError, ValueError):
                continue  # Normal preflight emits the affected pair's evidence diagnostic.
            if replacement_identity != baseline_identity:
                raise ValueError('replacement arrival must use the base capture HAP and device')
        capture = {**original, **capture}
    if not approved or capture.keys() - approved.keys():
        raise ValueError('arrival IDs fall outside the approved visual scope')
    expected_hap = digest(expected_hap) if expected_hap is not None else None
    rows, gaps, groups = preflight_capture(root, scope_path, scope, capture, bound=True, expected_hap=expected_hap)
    return {'schema_version': 2, 'capture_contract': 'native-arrival-v1',
            'scope_sha256': sha256(scope_path.read_bytes()),
            **({'expected_hap_sha256': expected_hap} if expected_hap is not None else {}),
            'status': 'READY' if scope['status'] == 'READY' and not gaps else 'BLOCKED',
            'required_pairs': len(approved), 'pairs': list(rows.values()),
            'shared_capture_groups': groups,
            'capture_gaps': [{'pair_id': name, 'page_id': approved[name]['page_id'],
                              'state_id': approved[name]['state_id'], 'reason': reason}
                             for name, reason in gaps.items()]}


def _read(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    return json.loads(Path(value).read_text(encoding='utf-8'))


def _scope_rows(scope: dict) -> list[dict]:
    return [
        page
        for unit in scope.get('units', [])
        for page in unit.get('pages', [])
        if isinstance(page, dict)
    ]


def _device_rows(cases: list[dict] | None) -> list[dict]:
    rows = []
    for case in cases or []:
        target = case.get('target') or case.get('harmony') or case.get('execute') or {}
        if isinstance(target, dict):
            row = target.get('device_validation') or target.get('device') or {}
            if isinstance(row, dict):
                rows.append(row)
    return rows


def summarize(scope: dict | str | Path, cases: list[dict] | None = None, *, geometry_tolerance: float = 4.0) -> dict:
    scope_data = _read(scope)
    pages = _scope_rows(scope_data)
    expected = {(page.get('page_id'), page.get('state_id')) for page in pages}
    results = acceptance_report(cases or [], geometry_tolerance=geometry_tolerance) if cases is not None else {'results': []}
    observed = {(row.get('page_id'), row.get('state_id')) for row in results.get('results', [])}
    device_rows = _device_rows(cases)
    selected = next((row for row in device_rows if row.get('device_type')), {})
    return {
        'schema_version': 1,
        'status': results.get('status', 'CAPTURE_PENDING') if cases is not None else 'CAPTURE_PENDING',
        'page_count': len({page.get('page_id') for page in pages}),
        'state_count': len(expected),
        'expected_page_states': sorted(f'{page}/{state}' for page, state in expected),
        'observed_page_states': sorted(f'{page}/{state}' for page, state in observed),
        'coverage': round(len(expected & observed) / len(expected), 4) if expected else 0.0,
        'evidence_completeness': results.get('evidence_completeness', 0.0),
        'semantic_coverage': results.get('semantic_coverage', 0.0),
        'geometry_max_error': results.get('geometry_max_error', 0.0),
        'device_validation': {
            'ios_baseline': {
                'device': 'iPhone',
                'role': 'ios_runtime_baseline',
                'device_type': 'real_device',
                'serial': None,
                'system_version': None,
                'evidence_hashes': {},
                'status': 'PENDING_P0_RUNTIME_CAPTURE',
                'blocked_reasons': ['iOS PNG/accessibility JSON not yet captured']
                if cases is None else [],
            },
            'harmony_target': {
                'device': 'Huawei Mate 80 Pro',
                'role': 'harmony_install_screenshot_interaction',
                'preferred_device_type': 'real_device',
                'fallback_device_type': 'emulator',
                'selected_device_type': selected.get('device_type'),
                'serial': selected.get('serial') or selected.get('device_id'),
                'system_version': selected.get('system_version'),
                'evidence_hashes': selected.get('evidence_hashes', {}),
                'status': selected.get('status', 'PENDING_P0_RUNTIME_CAPTURE'),
                'blocked_reasons': ['awaiting iOS baseline and Harmony package evidence']
                if cases is None else [],
            },
        },
        'visual_blocked_reasons': results.get('visual_blocked_reasons', []),
        'results': results.get('results', []),
    }


def _review_rechecks(root, pending, review_inputs, receipts):
    """Annotate eligible work without treating raw attempts as accepted judgments."""
    sources = []
    rejected = []
    for receipt_path, report in receipts:
        try:
            receipt = _read(receipt_path)
            if not isinstance(receipt, dict):
                raise ValueError('expected an appearance review receipt object')
            require_review_provider(receipt)
            if sha256(report.read_bytes()) != digest(receipt.get('report_sha256')):
                raise ValueError('review report SHA-256 mismatch')
            sources.append((receipt_path, receipt, report))
        except (OSError, TypeError, ValueError) as exc:
            rejected.append({'path': str(receipt_path.relative_to(root)), 'reason': str(exc)})

    current = {row['comparison_id']: review_inputs[row['comparison_id']] for row in pending
               if row['reason'] == 'no_matching_verified_review'}
    original = {name: {**binding, 'source_context_sha256': []} for name, binding in current.items()}
    route_models = FLASH_RECHECK_MODELS if APPEARANCE_REVIEW_PROVIDER is None else frozenset()
    parent_groups = labeled_recheck_ids(sources, original, route_models)
    attempts = attempted_labeled_rechecks(sources, current)
    for row in pending:
        name = row['comparison_id']
        if name in parent_groups:
            row['labeled_recheck'] = {'status': 'ATTEMPTED' if name in attempts else 'READY',
                                     'recovery_for': parent_groups[name]}
    return rejected


def _preflight_native_viewport(root, approved, ready, *, repair_geometry=None, on_failure=None):
    """Use every signed frame in a formal pair to decide whether review needs to wait."""
    formal = {name: capture for name, capture in ready.items() if approved[name]['arrival_mode'] == 'formal'}
    if not formal:
        return {}, {}
    custom_tab_bar_ids = mounted_floating_tab_ids(root)
    failures, gaps = {}, {}
    for name, capture in formal.items():
        pair = approved[name]
        observed = _index(capture['frames'], 'comparison_id')
        findings = []
        measurements = {}
        comparison_id = None
        try:
            for expected in pair['comparisons']:
                comparison_id = expected['comparison_id']
                geometry = {} if repair_geometry is not None else None
                confirmed = required_viewport_failures(
                    root, pair, expected, observed[comparison_id],
                    custom_tab_bar_ids=custom_tab_bar_ids, repair_geometry=geometry, native_search_hint=True,
                    tab_occlusion_contract=TAB_OCCLUSION_CONTRACT,
                )
                if confirmed and geometry is not None:
                    measurements[comparison_id] = geometry
                findings.extend({**finding, 'comparison_id': comparison_id} for finding in confirmed)
        except (AttributeError, OSError, TypeError, KeyError, ValueError) as exc:
            gaps[name] = f'required viewport evidence invalid for {comparison_id}: {exc}'
        else:
            if findings:
                failures[name] = {'kind': VIEWPORT_FAILURE_KIND, 'findings': findings, 'native_search_hint': True}
                if on_failure is not None:
                    on_failure()
                if repair_geometry is not None:
                    repair_geometry[name] = measurements
    return failures, gaps


def _recheck_capture_source(root, scope):
    if digest(scope['source_sha256']) != digest(source_digest(root)):
        raise ValueError('target source changed during visual evidence preflight')


def repair_preflight(root, scope_path, capture_path, representative, alignment_path=None):
    """Check the arrived representatives with the same native measurements as CHECK-3."""
    start = monotonic()
    scope = _read(scope_path)
    if scope != build_scope_from_inventory(root, None) or scope.get('status') != 'READY':
        raise ValueError('repair preflight requires the current approved visual scope')
    approved = _index(scope.get('pairs'), 'pair_id')
    selected = set(representative)
    if not selected or len(selected) != len(representative) or not selected <= approved.keys():
        raise ValueError('select unique approved representative pair IDs')
    capture = _read(capture_path)
    scope_hash = sha256(scope_path.read_bytes())
    if capture.get('capture_contract') != 'native-arrival-v1' or capture.get('scope_sha256') != scope_hash:
        raise ValueError('repair preflight requires the same native capture index')
    captured = _index(capture.get('pairs'), 'pair_id')
    if captured.keys() - approved.keys():
        raise ValueError('repair preflight includes captures outside the approved visual scope')
    alignment = _alignment(root, scope, alignment_path)
    profile = (alignment[1].get('visual_standard') or {}) if alignment else {}
    forms = profile.get('form_layout', {})
    layout = profile.get('global_layout', {})
    tab_ids = mounted_floating_tab_ids(root) if layout else ()
    probes = {name: pair for name, pair in approved.items() if name in selected}
    ready, gaps, duplicate_groups = preflight_capture(
        root, scope_path, {**scope, 'pairs': list(probes.values())}, captured, bound=True,
        expected_hap=digest(capture['expected_hap_sha256']) if capture.get('expected_hap_sha256') else None,
    )
    for name in conflicting_state_pairs(duplicate_groups):
        gaps[name] = 'distinct representative states share the same target frame'
        ready.pop(name, None)
    first_failure = None

    def mark_first_failure():
        nonlocal first_failure
        if first_failure is None:
            first_failure = round(monotonic() - start, 6)

    failures, viewport_gaps = _preflight_native_viewport(root, probes, ready, on_failure=mark_first_failure)
    gaps.update(viewport_gaps)
    findings = {}
    for name, current in ready.items():
        pair = probes[name]
        observations = []
        frames = _index(current['frames'], 'comparison_id')
        for cid, frame in frames.items():
            evidence = {
                'ios_tree': {'path': pair['baseline']['ui_json_path'], 'sha256': pair['baseline']['ui_json_sha256']},
                'harmony_tree': _project_evidence(frame['harmony_xml']),
                'harmony_image': _project_evidence(frame['harmony_png']),
                'arrival': _project_evidence(current['arrival_receipt']),
            }
            observations.extend(check3_items.viewport_items([
                row for row in failures.get(name, {}).get('findings', []) if row['comparison_id'] == cid
            ], evidence))
            try:
                if cid in forms:
                    from .ios_global_layout import assess_form_layout
                    result = assess_form_layout(forms[cid], {'form_outlines': {}},
                                                _checked_json(root, frame['harmony_xml']),
                                                _checked_ref(root, frame['harmony_png'])[1], pair)
                    observations.extend(row for row in check3_items.form_items(cid, result, evidence)
                                        if row['property'] != 'outline')
                    if not result.get('frames'):
                        gaps[name] = result.get('reason') or 'Form measurement evidence unavailable'
                if cid in layout and pair.get('target_observation'):
                    from .ios_global_layout import button_layout
                    source = json.loads(checked_artifact(_project_file(root, pair['baseline']['ui_json_path']),
                                                        pair['baseline']['ui_json_sha256']))
                    result = button_layout(source, _checked_json(root, frame['harmony_xml']),
                                           pair['target_observation'], tab_ids,
                                           identity_method=profile.get('control_frame_identity'))
                    observations.extend(check3_items.control_frame_items(cid, result, evidence))
                    if not result.get('measurements') and result['status'] == 'UNRESOLVED':
                        gaps[name] = result.get('reason') or 'whole control geometry evidence unavailable'
            except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
                gaps[name] = f'required size evidence unavailable for {cid}: {exc}'
            if first_failure is None and any(item['disposition'] == 'FAIL' for item in observations):
                mark_first_failure()
        findings[name] = observations
    _recheck_capture_source(root, scope)
    return {'schema_version': 1, 'status': 'STOP_REPAIR' if first_failure is not None else
            'NEEDS_EVIDENCE' if gaps else 'CONTINUE', 'diagnostic_replay': True,
            'scope_sha256': scope_hash, 'required_pairs': len(approved), 'captured_pairs': len(captured),
            'representative_pairs': list(probes), 'checked_pairs': list(findings),
            'unassessed_pairs': [name for name in approved if name not in findings or name in gaps],
            'gaps': gaps, 'findings': findings, 'appearance_calls': 0,
            'first_failure_seconds': first_failure, 'elapsed_seconds': round(monotonic() - start, 6)}


def _repair_owner(unit):
    owner = {key: unit[key] for key in ('unit_id', 'output', 'source_refs', 'generation_owner', 'integration_owner')
             if key in unit}
    if isinstance(integration := unit.get('integration'), dict):
        owner['host_inspection'] = {
            'access': 'inspect_only',
            **{key: integration[key] for key in ('host_file', 'host_builder', 'child_symbol', 'source_ref')
               if key in integration},
        }
    return owner


def _project_evidence(ref):
    return {'path': (Path('spec') / ref['path']).as_posix(), 'sha256': digest(ref['sha256'])}


def mechanical_repair_groups(approved, ready, mechanical_failures, *, repair_geometry=None, inventory_units=None):
    """Group already verified failure measurements without grouping verdicts."""
    groups = {}
    for row in sorted(mechanical_failures, key=lambda item: item['pair_id']):
        pair_id = row['pair_id']
        pair = approved[pair_id]
        frames = _index(ready[pair_id]['frames'], 'comparison_id')
        failure = row['viewport_failure']
        findings_by_frame = {frame['comparison_id']: [] for frame in pair['comparisons']}
        for finding in failure['findings']:
            measurements = {key: value for key, value in finding.items() if key != 'comparison_id'}
            findings_by_frame[finding['comparison_id']].append(json.dumps(measurements, sort_keys=True))
        # Preserve the positions of all frozen comparisons, including those with no failures.
        signature = (failure['kind'], tuple(tuple(sorted(findings)) for findings in findings_by_frame.values()))
        if signature not in groups:
            groups[signature] = {
                'kind': failure['kind'],
                'frame_findings': [[json.loads(finding) for finding in slot] for slot in signature[1]],
                'members': [],
            }
        baseline = pair['baseline']
        comparisons = []
        for expected in pair['comparisons']:
            comparison_id = expected['comparison_id']
            frame = frames[comparison_id]
            comparisons.append({
                'comparison_id': comparison_id,
                'ios_region_px': expected.get('ios_region_px'),
                'ios_png_sha256': digest(baseline['png_sha256']),
                'ios_ui_sha256': digest(baseline['ui_json_sha256']),
                'harmony_png_sha256': digest(frame['harmony_png']['sha256']),
                'harmony_ui_sha256': digest(frame['harmony_xml']['sha256']),
            })
        member = {
            'pair_id': pair_id,
            'page_id': pair['page_id'],
            'state_id': pair['state_id'],
            'implementation_units': pair['implementation_units'],
            'comparisons': comparisons,
        }
        if repair_geometry is not None:
            unit_ids = dict.fromkeys([pair['unit_id'], *pair['implementation_units']])
            member['repair_context'] = {
                'verification_owner': pair['unit_id'],
                'approved_units': [_repair_owner(inventory_units[unit_id]) for unit_id in unit_ids
                                   if unit_id in inventory_units],
                'evidence': {
                    'source_image': {'path': baseline['png_path'], 'sha256': digest(baseline['png_sha256'])},
                    'source_tree': {'path': baseline['ui_json_path'], 'sha256': digest(baseline['ui_json_sha256'])},
                    'target_arrival': _project_evidence(ready[pair_id]['arrival_receipt']),
                },
            }
            for row in comparisons:
                comparison_id = row['comparison_id']
                frame = frames[comparison_id]
                row.update(target_image=_project_evidence(frame['harmony_png']),
                           target_tree=_project_evidence(frame['harmony_xml']))
                if geometry := repair_geometry[pair_id].get(comparison_id):
                    row['repair_geometry'] = geometry
        groups[signature]['members'].append(member)
    return list(groups.values())


def review_worklist(root, scope_path, capture_path, prior_paths=(), *, review_inputs=None, receipts=(),
                    alignment_path=None, alignment_focus=None, review_selection=None, defer_viewport=False,
                    specialty_report=None):
    """Plan reviews against the current captures and explicitly supplied prior reports."""
    if review_inputs is not None and not isinstance(review_inputs, dict):
        raise ValueError('current review inputs must be keyed by comparison ID')
    scope = _read(scope_path)
    if scope != build_scope_from_inventory(root, None):
        raise ValueError('visual scope is stale or differs from the approved inventory')
    alignment = _alignment(root, scope, alignment_path)
    if alignment_focus is not None and (
        alignment is None or not any(task['kind'] == alignment_focus for task in alignment[1]['tasks'])
    ):
        raise ValueError('alignment focus must select an obligation in the approved plan')
    scope_hash = sha256(scope_path.read_bytes())
    capture = _read(capture_path)
    if capture.get('capture_contract') != 'native-arrival-v1' or capture.get('scope_sha256') != scope_hash:
        raise ValueError('review worklist requires a native capture index for the current approved scope')
    approved = _index(scope.get('pairs'), 'pair_id')
    captured = _index(capture.get('pairs'), 'pair_id')
    if not approved or captured.keys() - approved.keys():
        raise ValueError('capture IDs fall outside the approved visual scope')
    expected_hap = capture.get('expected_hap_sha256')
    ready, gaps, _ = preflight_capture(root, scope_path, scope, captured, bound=True,
                                       expected_hap=digest(expected_hap) if expected_hap is not None else None)
    repair_geometry = {}
    viewport_failures, viewport_gaps = _preflight_native_viewport(root, approved, ready,
                                                                repair_geometry=repair_geometry)

    candidates = {}
    rejected_reports = []
    reports = [(path, None) for path in prior_paths]
    try:
        archived = current_comparison_report(root, scope_path.read_bytes()) if review_inputs is not None and not prior_paths else None
        if archived is not None:
            reports.insert(0, archived)
    except (AttributeError, OSError, TypeError, KeyError, ValueError) as exc:
        rejected_reports.append({'path': 'current visual archive', 'reason': str(exc)})
    for path, report in reports:
        try:
            if report is None:
                report = _read(path)
            if report.get('schema_version') != 2 or report.get('status') not in ('ASSEMBLED', 'BLOCKED'):
                raise ValueError('expected a Stage 1 assembled visual report')
            if report.get('diagnostic_replay'):
                raise ValueError('read-only alignment replay cannot be reused as acceptance evidence')
            geometry_contract = report.get('icon_geometry_contract')
            if geometry_contract not in (None, ICON_GEOMETRY_CONTRACT):
                raise ValueError('unsupported icon geometry contract')
            completed = [frame for pair in _index(report.get('pairs'), 'pair_id').values()
                         for frame in pair.get('comparisons', [])]
            partial = report.get('partial_comparisons', [])
            if not isinstance(partial, list) or (partial and report['status'] != 'BLOCKED'):
                raise ValueError('partial comparisons require a blocked assembly')
            comparisons = _index([*completed, *partial], 'comparison_id')
            for name, frame in comparisons.items():
                candidates.setdefault(name, []).append((frame, geometry_contract))
        except (AttributeError, OSError, TypeError, KeyError, ValueError) as exc:
            rejected_reports.append({'path': str(path), 'reason': str(exc)})

    reused, pending, mechanical = [], [], []
    profile = alignment[1].get('visual_standard') if alignment else None
    formal_items = bool(alignment and 'item_policy' in alignment[1])
    if specialty_report is not None:
        if (not profile or specialty_report.get('scope_sha256') != scope_hash
                or specialty_report.get('alignment_plan') != alignment[0]
                or specialty_report.get('icon_geometry_contract') not in (None, ICON_GEOMETRY_CONTRACT)
                or specialty_report.get('diagnostic_replay')):
            raise ValueError('specialty review requires a formal assembly bound to the current scope and approved profile')
        specialty_pairs = _index(specialty_report['pairs'], 'pair_id')
    recipes_by_owner = {unit['unit_id']: unit['native_style_recipes'] for unit in scope.get('units', ())
                        if unit.get('native_style_recipes')}
    layout_tab_ids = mounted_floating_tab_ids(root) if profile and profile.get('global_layout') else ()
    appearance_eligible = set()
    deferred_review = []
    failed_comparisons = appearance_withheld = 0
    for pair_id, pair in approved.items():
        if failure := viewport_failures.get(pair_id):
            failed_ids = {row['comparison_id'] for row in failure['findings']}
            failed_comparisons += len(failed_ids)
            mechanical.append({
                'pair_id': pair_id, 'verdict': 'FAIL', 'severity': 'normal', 'viewport_failure': failure,
                'deferred_comparisons': [
                    frame['comparison_id'] for frame in pair['comparisons']
                    if defer_viewport or (not profile and frame['comparison_id'] not in failed_ids)
                ],
            })
            if defer_viewport:
                deferred_review.extend({'pair_id': pair_id, 'comparison_id': frame['comparison_id'],
                                        'reason': 'confirmed_viewport_failure', 'next_action': 'fix_viewport'}
                                       for frame in pair['comparisons'])
            if not profile or defer_viewport:
                continue
        baseline = pair['baseline']
        observed = _index(ready[pair_id]['frames'], 'comparison_id') if pair_id in ready else {}
        for frame in pair['comparisons']:
            name = frame['comparison_id']
            item = {'pair_id': pair_id, 'comparison_id': name}
            if alignment and (policy := alignment[1].get('item_policy')):
                item['item_selectors'] = [
                    {key: rule[key] for key in ('anchor', 'property', 'ios_label', 'target_id')}
                    for rule in policy['rules']
                    if rule['page_id'] == pair['page_id'] and pair['state_id'] in rule['states']
                ]
            recipes = {owner: recipes_by_owner[owner] for owner in pair['implementation_units']
                       if owner in recipes_by_owner}
            if recipes:
                item['native_style_recipes'] = recipes
            tasks = for_comparison(alignment[1], pair, frame) if alignment else []
            style_sections = style_sections_for_comparison(alignment[1], name) if alignment else []
            if style_sections:
                item['style_sections'] = style_sections
            if profile:
                item['visual_standard'] = {
                    'plan': {**alignment[0], 'path': f"spec/{alignment[0]['path']}"},
                    'receipt': profile['receipt'], 'status_bar_required': True,
                    'icon_inventory': profile['icons'].get(name),
                    'editor_sample': profile['editor'].get(name),
                    'regional_geometry': {key: row for key, row in profile['regional_geometry'].items()
                                          if row['comparison_id'] == name},
                    'tab_material_required': name in profile['material_comparisons'],
                }
                if area := profile.get('safe_area_states', {}).get(name):
                    item['visual_standard']['safe_area'] = area
                if form := profile.get('form_layout', {}).get(name):
                    item['visual_standard']['form_layout'] = form
                if rule := profile.get('rolling_calendar', {}).get(name):
                    item['visual_standard']['rolling_calendar'] = rule
                if rule := profile.get('material_calibration', {}).get(name):
                    item['visual_standard']['material_calibration'] = rule
                styles = {owner: profile.get('text_style_fidelity', {}).get(owner)
                          for owner in pair['implementation_units']}
                if any(styles.values()):
                    item['visual_standard']['source_text_styles'] = {key: value for key, value in styles.items() if value}
                if samples := profile.get('sampled_text_colors', {}).get(name):
                    item['visual_standard']['sampled_text_colors'] = samples
                if glass := profile.get('glass_buttons', {}).get(name):
                    item['visual_standard']['glass_buttons'] = glass
            if tasks:
                item['alignment_obligations'] = [row['id'] for row in tasks]
            if styles := [row for row in tasks if row['kind'] == 'confirmation_surface']:
                item['confirmation_styles'] = [
                    {'id': row['id'], 'style': row['style'], 'method': row['method']} for row in styles
                ]
            if pair_id in viewport_gaps:
                pending.append({**item, 'reason': 'viewport_evidence_invalid', 'detail': viewport_gaps[pair_id],
                                'next_action': 'restore_capture_evidence'})
                continue
            if name not in observed:
                pending.append({**item, 'reason': 'capture_blocked', 'detail': gaps[pair_id],
                                'next_action': 'restore_capture_evidence'})
                continue
            current = observed[name]
            if profile and name in profile.get('global_layout', {}):
                from .ios_global_layout import button_layout

                standard_item = item['visual_standard']
                standard_item['bottom_safe_area_required'] = True
                standard_item['shared_tab_tint_required'] = bool(
                    profile['global_layout'][name]['floating_tab'] and profile.get('shared_tab_backdrop_tint')
                )
                try:
                    source_tree = json.loads(checked_artifact(
                        _project_file(root, baseline['ui_json_path']), baseline['ui_json_sha256'],
                    ))
                    target_tree = _checked_json(root, current['harmony_xml'])
                    standard_item['control_frames'] = button_layout(
                        source_tree, target_tree, pair['target_observation'], layout_tab_ids,
                        identity_method=profile.get('control_frame_identity'),
                    )
                except (KeyError, OSError, ValueError) as exc:
                    standard_item['control_frames'] = {'status': 'UNRESOLVED', 'reason': str(exc)}
            context = appearance_binding(baseline, current)
            if context is not None:
                item['appearance_context'] = context
            if issue := appearance_context_issue(context):
                pending.append({**item, 'reason': issue, 'next_action': 'restore_capture_evidence'})
                appearance_withheld += 1
                continue
            appearance_eligible.add(name)
            if review_selection is not None and review_selection[0] == name:
                from .visual_review_runner import comparison_identity, task_from_worklist

                arrival = _checked_json(root, ready[pair_id]['arrival_receipt'])
                installed = _checked_json(root, arrival['install_receipt'])
                identity = comparison_identity(pair, frame, current, arrival, installed,
                                               alignment[0] if alignment else None)
                request = None
                if specialty_report is not None:
                    previous = _index(specialty_pairs[pair_id]['comparisons'], 'comparison_id')[name]
                    if any(previous.get(key) != current[key] for key in ('harmony_png', 'harmony_xml')):
                        raise ValueError('specialty review originals differ from the verified current capture')
                    specialty = {}
                    _comparison(root, pair, frame, previous, native_frame=current, alignment=alignment,
                                approved_scope=scope, identity=(identity['hap_sha256'], identity['device_id'],
                                                               identity['capture_run_id']),
                                arrival=arrival, item_ledgers={} if formal_items else None,
                                formal_items=formal_items, specialty_proof=specialty,
                                icon_geometry_contract=specialty_report.get('icon_geometry_contract'))
                    request = specialty['request']
                    if not request:
                        return {'status': 'REUSED', 'comparison_id': name, 'required_specialties': {},
                                'specialty_assessment': specialty['assessment'],
                                'appearance_supplements': previous.get('appearance_supplements', [])}
                    if ('status_bar' in request and request['status_bar']['harmony_band_px'] is None):
                        raise ValueError('status-bar specialty needs verified native status-strip bounds')
                refs = [row['spec'] for row in style_sections]
                if alignment:
                    refs.append(alignment[0])
                if profile:
                    if profile['receipt']:
                        refs.append(profile['receipt'])
                    if absence := profile['icons'].get(name, {}).get('absence_ref'):
                        refs.append(absence)
                    refs.extend(row['approval'] for row in profile['regional_geometry'].values()
                                if row['comparison_id'] == name)
                    refs.extend(row['approval'] for row in profile.get('glass_buttons', {}).get(name, ()))
                contexts = {}
                for ref in refs:
                    path = ref['path'].removeprefix('spec/')
                    archived = contexts.setdefault(path, {'path': path, 'sha256': digest(ref['sha256'])})
                    if 'lines' in ref:
                        archived.setdefault('lines', []).append(ref['lines'])
                _recheck_capture_source(root, scope)
                return task_from_worklist(root, identity, item, contexts.values(), *review_selection[1:],
                                          specialties=request)
            binding = (review_inputs or {}).get(name)
            if not isinstance(binding, dict) or not binding.get('rule_version'):
                pending.append({**item, 'reason': 'current_review_inputs_missing',
                                'next_action': 'bind_review_inputs'})
                continue
            if (binding.get('ios_sha256') != digest(baseline['png_sha256'])
                    or binding.get('harmony_sha256') != digest(current['harmony_png']['sha256'])
                    or binding.get('control_tree_sha256') not in (
                        [], [digest(baseline['ui_json_sha256']), digest(current['harmony_xml']['sha256'])])
                    or binding.get('ios_region_px') != frame.get('ios_region_px')
                    or binding.get('appearance_context') != context
                    or not isinstance(binding.get('source_context_sha256'), list)
                    or any(value not in binding['source_context_sha256'] for value in style_context_hashes(style_sections))):
                pending.append({**item, 'reason': 'current_review_inputs_differ_from_capture',
                                'next_action': 'bind_review_inputs'})
                continue
            accepted = {}
            verified_appearances = {}
            incomplete_appearance = False
            replayed_relationships = {}
            pending_specialties = {}
            for prior, geometry_contract in candidates.get(name, []):
                appearance_proof = {}
                needs_appearance = False
                try:
                    appearance = _checked_json(root, prior['appearance_report'])
                    receipt = _checked_json(root, appearance['review_receipt'])
                    if receipt['review_inputs'][name] != binding:
                        continue
                    if formal_items:
                        needs_appearance = (check3_items.appearance_coverage_incomplete(appearance)
                                            or any(row['observation'] == 'unobserved'
                                                   for row in appearance['appearance_items']['observations']))
                    # Reuse the strict verifier on the fresh frame and existing evidence.
                    result = {**prior, 'harmony_png': current['harmony_png'], 'harmony_xml': current['harmony_xml']}
                    arrival = (_checked_json(root, ready[pair_id]['arrival_receipt'])
                               if ready[pair_id].get('arrival_receipt') else {})
                    identities = _checked_json(root, arrival['install_receipt']) if arrival else {}
                    identity = (digest(identities['hap_sha256']), identities['device_id'],
                                arrival.get('capture_run_id')) if arrival else None
                    specialty = {} if profile else None
                    verdict = _comparison(root, pair, frame, result, native_frame=current,
                                          appearance_proof=appearance_proof, alignment=alignment,
                                          approved_scope=scope if alignment else None, identity=identity, arrival=arrival,
                                          item_ledgers={} if formal_items else None, formal_items=formal_items,
                                          specialty_proof=specialty, icon_geometry_contract=geometry_contract)
                    if needs_appearance:
                        incomplete_appearance = True
                        ref = result['relationship_report']
                        replayed_relationships.setdefault(digest(ref['sha256']), ref)
                        continue
                    if specialty and specialty['request']:
                        pending_specialties.setdefault(check3_items.content_id(specialty['request']), specialty['request'])
                        continue
                    if verdict == 'BLOCKED':
                        raise ValueError('required structured evidence still needs review')
                    severity = result.get('severity', 'normal') if verdict == 'FAIL' else None
                    judgement = {'comparison_id': name, 'verdict': verdict,
                                 'appearance_report': result['appearance_report'],
                                 'relationship_report': result['relationship_report']}
                    if severity:
                        judgement['severity'] = severity
                    for field in ('appearance_supplements', 'alignment_runtime', 'safe_area_restore'):
                        if field in result:
                            judgement[field] = result[field]
                    accepted.setdefault((verdict, severity), judgement)
                except (AttributeError, OSError, TypeError, KeyError, ValueError):
                    pass
                if appearance_proof:
                    if needs_appearance:
                        incomplete_appearance = True
                        continue
                    try:
                        for task in (row for row in tasks if row['kind'] == 'tab_surface'):
                            features = tab_features(appearance.get('alignment_observations', {}).get(task['id']),
                                                    alignment[0])
                            if any(item['verdict'] == 'UNVERIFIED' for item in features.values()):
                                raise ValueError('tab appearance needs further observation')
                    except (AttributeError, TypeError, KeyError, ValueError):
                        continue
                    identity = appearance_proof['verdict'], appearance_proof['severity']
                    verified_appearances.setdefault(identity, appearance_proof)
            if len(accepted) > 1 or len(verified_appearances) > 1:
                pending.append({**item, 'reason': 'conflicting_reviews', 'next_action': 'review_appearance'})
            elif len(accepted) == 1:
                reused.append(next(iter(accepted.values())))
            elif pending_specialties:
                pending.append({**item, 'reason': 'specialty_evidence_missing', 'next_action': 'review_specialties',
                                'specialty_requests': list(pending_specialties.values())})
            elif verified_appearances:
                pending.append({**item, 'reason': 'relationship_review_required', 'next_action': 'replay_relationship',
                                'reusable_appearance': next(iter(verified_appearances.values()))})
            elif incomplete_appearance:
                pending.append({**item, 'reason': 'structured_appearance_incomplete', 'next_action': 'review_appearance',
                                **({'reusable_relationship': next(iter(replayed_relationships.values()))}
                                   if len(replayed_relationships) == 1 else {})})
            else:
                pending.append({**item, 'reason': 'no_matching_verified_review', 'next_action': 'review_appearance'})
    rejected_receipts = _review_rechecks(root, [item for item in pending if item['next_action'] == 'review_appearance'],
                                        review_inputs, receipts) if receipts else []
    if ready:
        _recheck_capture_source(root, scope)
    inventory_units = {}
    if mechanical:
        inventory = _project_file(root, scope['inventory_path'])
        frozen = json.loads(checked_artifact(inventory, scope['inventory_sha256']))
        inventory_units = {unit['unit_id']: unit for unit in frozen['units']}
    reviewable = sum(len(row['frames']) for row in ready.values())
    withheld = sum(len(ready[name]['frames']) for name in
                   (viewport_gaps.keys() if profile and not defer_viewport
                    else viewport_failures.keys() | viewport_gaps.keys()))
    pilot = {}
    if alignment:
        for task in alignment[1]['tasks']:
            if alignment_focus is not None and task['kind'] != alignment_focus:
                continue
            for binding in task['comparison_bindings']:
                pilot.setdefault(binding['comparison_id'], len(pilot))
        pending.sort(key=lambda item: pilot.get(item['comparison_id'], len(pilot)))
    focus = {}
    if alignment_focus:
        eligible = pilot.keys() & appearance_eligible
        focus = {'alignment_focus': alignment_focus,
                 'alignment_focus_status': 'READY' if scope['status'] == 'READY' and len(eligible) == len(pilot)
                 else 'BLOCKED',
                 'alignment_focus_required_comparisons': len(pilot),
                 'alignment_focus_eligible_comparisons': len(eligible)}
    if review_selection is not None:
        raise ValueError('comparison is outside the approved scope or lacks eligible native evidence')
    return {'schema_version': 1,
            'status': 'READY' if scope['status'] == 'READY' and not (gaps or viewport_gaps or appearance_withheld)
            else 'BLOCKED',
            'scope_sha256': scope_hash,
            'tab_occlusion_contract': TAB_OCCLUSION_CONTRACT,
            'required_comparisons': sum(len(pair['comparisons']) for pair in approved.values()),
            'reviewable_comparisons': reviewable,
            'appearance_eligible_comparisons': reviewable - withheld - appearance_withheld,
            'mechanical_failure_pairs': len(mechanical),
            'mechanical_failure_comparisons': failed_comparisons,
            'deferred_comparison_count': sum(len(row['deferred_comparisons']) for row in mechanical),
            'mechanical_failures': mechanical,
            **({'review_mode': 'repair-preflight', 'deferred_appearance': deferred_review}
               if defer_viewport else {}),
            'mechanical_repair_groups': mechanical_repair_groups(approved, ready, mechanical,
                                                                repair_geometry=repair_geometry,
                                                                inventory_units=inventory_units),
            'comparisons': reused,
            'pending': pending, 'rejected_prior_reports': rejected_reports,
            **({'alignment_plan': alignment[0], 'alignment_review_order': list(pilot)} if alignment else {}),
            **focus,
            **({'rejected_review_receipts': rejected_receipts} if receipts else {})}


def _comparison_evidence(pair, expected, captured):
    return {
        'comparison_id': expected['comparison_id'], 'ios_png_sha256': pair['baseline']['png_sha256'],
        'ios_region_px': expected.get('ios_region_px'),
        'harmony_png': captured['harmony_png'], 'harmony_xml': captured['harmony_xml'],
    }


def assemble(root, scope_path, capture_path, judgement_paths, *, alignment_path=None, icon_geometry_contract=None):
    scope = _read(scope_path)
    alignment = _alignment(root, scope, alignment_path)
    profile = alignment[1].get('visual_standard') if alignment else None
    item_policy = alignment[1].get('item_policy') if alignment else None
    if icon_geometry_contract is not None:
        raise ValueError('visible-icon-geometry-v2 is retired for new reports; omit --icon-geometry-contract '
                         'to retain the approved source-size and appearance rules')
    approved = _index(scope.get('pairs'), 'pair_id')
    payload = _read(capture_path)
    scope_hash = sha256(scope_path.read_bytes())
    if 'scope_sha256' in payload and digest(payload['scope_sha256']) != scope_hash:
        raise ValueError('capture index belongs to a different approved scope')
    native = payload.get('capture_contract') == 'native-arrival-v1'
    if native and (
        payload.get('scope_sha256') is None or scope != build_scope_from_inventory(root, None)
    ):
        raise ValueError('native capture requires the current approved visual scope')
    capture = _index(payload.get('pairs'), 'pair_id')
    judgements = _index([row for file in judgement_paths for row in _read(file).get('comparisons', [])],
                        'comparison_id')
    frames_in_scope = {frame['comparison_id'] for pair in approved.values() for frame in pair['comparisons']}
    if not approved or capture.keys() - approved.keys() or judgements.keys() - frames_in_scope:
        raise ValueError('capture or judgement IDs fall outside the approved visual scope')

    expected_hap = payload.get('expected_hap_sha256')
    ready, capture_gaps, groups = preflight_capture(
        root, scope_path, scope, capture, bound=native,
        expected_hap=digest(expected_hap) if expected_hap is not None else None)
    viewport_failures, viewport_gaps = _preflight_native_viewport(root, approved, ready) if native else ({}, {})

    rows = []
    gaps = []
    partial_comparisons = []
    for name, pair in approved.items():
        entry = {'pair_id': name, 'arrival_mode': pair['arrival_mode']}
        try:
            if name not in capture:
                raise ValueError(capture_gaps[name])
            captured = capture[name]
            if captured.get('blocked'):
                blocked = captured['blocked']
                entry.update(verdict='BLOCKED', reason=blocked['reason'], evidence=reference(root, blocked['evidence']))
            elif captured.get('arrival_failure'):
                failure = captured['arrival_failure']
                entry.update(verdict='FAIL', severity='critical', arrival_failure={
                    'evidence': reference(root, failure['evidence']),
                    'install_receipt': reference(root, failure['install_receipt']),
                    'summary': failure['summary'],
                })
            else:
                if name in capture_gaps:
                    raise ValueError(capture_gaps[name])
                if name in viewport_gaps:
                    raise ValueError(viewport_gaps[name])
                observed = _index(ready[name]['frames'], 'comparison_id')
                if not profile and (failure := viewport_failures.get(name)):
                    rows.append({
                        **entry, 'verdict': 'FAIL', 'severity': 'normal', 'viewport_failure': failure,
                        'arrival_receipt': ready[name]['arrival_receipt'],
                        'comparisons': [_comparison_evidence(pair, frame, observed[frame['comparison_id']])
                                        for frame in pair['comparisons']],
                    })
                    continue
                comparisons = []
                pair_gaps = []
                for expected in pair['comparisons']:
                    key = expected['comparison_id']
                    try:
                        image = observed[key]
                        context = appearance_binding(pair['baseline'], image)
                        if issue := appearance_context_issue(context):
                            pair_gaps.append({'pair_id': name, 'comparison_id': key, 'reason': issue,
                                              'appearance_context': context})
                            continue
                        if key not in judgements:
                            raise ValueError(f'appearance and relationship judgement missing for {key}')
                        judgement = judgements[key]
                        if judgement['verdict'] not in {'PASS', 'FAIL'}:
                            raise ValueError(f'comparison {key} has no resolved visual verdict')
                        result = {
                            **_comparison_evidence(pair, expected, image), 'verdict': judgement['verdict'],
                            'appearance_report': reference(root, judgement['appearance_report']),
                            'relationship_report': reference(root, judgement['relationship_report']),
                        }
                        if 'appearance_supplements' in judgement:
                            refs = judgement['appearance_supplements']
                            if not isinstance(refs, list) or not refs:
                                raise ValueError('appearance_supplements must list approved specialty review references')
                            result['appearance_supplements'] = [reference(root, ref) for ref in refs]
                        if context is not None:
                            result['appearance_context'] = context
                        if 'safe_area_restore' in judgement:
                            area = (profile or {}).get('safe_area_states', {}).get(key)
                            if not area or area['restore_predicate'] is None:
                                raise ValueError('restore evidence is outside the approved modal safe area scope')
                            result['safe_area_restore'] = reference(root, judgement['safe_area_restore'])
                        if result['verdict'] == 'FAIL':
                            result['severity'] = judgement['severity']
                        if 'alignment_runtime' in judgement:
                            if not alignment:
                                raise ValueError('native alignment evidence requires an approved plan')
                            surface_ids = {row['id'] for row in for_comparison(alignment[1], pair, expected)
                                           if row['kind'] in NATIVE_SURFACES}
                            witnesses = judgement['alignment_runtime']
                            if not isinstance(witnesses, dict) or not witnesses.keys() <= surface_ids:
                                raise ValueError('native alignment evidence falls outside the approved surface obligations')
                            result['alignment_runtime'] = {name: reference(root, ref) for name, ref in witnesses.items()}
                    except (OSError, TypeError, KeyError, ValueError) as exc:
                        pair_gaps.append({'pair_id': name, 'comparison_id': key, 'reason': str(exc)})
                        continue
                    comparisons.append(result)
                if pair_gaps:
                    gaps.extend(pair_gaps)
                    if item_policy is None:
                        partial_comparisons.extend(comparisons)
                        continue
                    existing = {row['comparison_id'] for row in comparisons}
                    for frame in pair['comparisons']:
                        cid = frame['comparison_id']
                        if cid not in existing:
                            comparisons.append({**_comparison_evidence(pair, frame, observed[cid]),
                                                'verdict': 'BLOCKED'})
                failed = [row for row in comparisons if row['verdict'] == 'FAIL']
                entry.update(verdict='FAIL' if failed else 'PASS', comparisons=comparisons,
                             arrival_receipt=ready[name]['arrival_receipt'])
                if failed:
                    entry['severity'] = 'critical' if any(row['severity'] == 'critical' for row in failed) else 'normal'
        except (OSError, TypeError, KeyError, ValueError) as exc:
            gaps.append({'pair_id': name, 'reason': str(exc)})
            continue
        rows.append(entry)
    if native and ready:
        _recheck_capture_source(root, scope)
    report = {
        'schema_version': 2, 'status': 'ASSEMBLED' if scope['status'] == 'READY' and not gaps else 'BLOCKED',
        'scope_sha256': scope_hash, 'pairs': rows, 'assembly_gaps': gaps,
        'shared_capture_groups': groups,
        **({'icon_geometry_contract': icon_geometry_contract} if icon_geometry_contract else {}),
        **({'background_state_contract': BACKGROUND_STATE_CONTRACT,
            'tab_occlusion_contract': TAB_OCCLUSION_CONTRACT} if native else {}),
        **({'alignment_plan': alignment[0]} if alignment else {}),
    }
    if partial_comparisons:
        report['partial_comparisons'] = partial_comparisons
    return report


def alignment_replay(root, scope_path, report_path, destination, alignment_path):
    """Recompute only the approved measurements, preserving historical evidence."""
    scope_raw, report_raw = scope_path.read_bytes(), report_path.read_bytes()
    scope, report = json.loads(scope_raw), json.loads(report_raw)
    if report.get('alignment_plan') or report.get('diagnostic_replay'):
        raise ValueError('alignment replay needs an original comparison report')
    ref, plan = _alignment(root, scope, alignment_path)
    original = assess_visual(root, scope_raw, report_raw)
    if not original['assessment_complete'] or not original['same_installation']:
        raise ValueError('alignment replay requires complete original same-installation evidence')
    approved = _index(scope['pairs'], 'pair_id')
    files, originals = {}, {}
    geometry, unresolved = [], []
    for row in report['pairs']:
        pair = approved[row['pair_id']]
        frames = _index(pair['comparisons'], 'comparison_id')
        if row.get('viewport_failure') or row.get('arrival_failure'):
            continue
        for item in row.get('comparisons', []):
            cid = item['comparison_id']
            old_ref = item['relationship_report']
            old = _checked_json(root, old_ref)
            baseline = pair['baseline']
            originals[cid] = {
                'ios_image': {'path': baseline['png_path'], 'sha256': baseline['png_sha256']},
                'ios_tree': {'path': baseline['ui_json_path'], 'sha256': baseline['ui_json_sha256']},
                'harmony_image': item['harmony_png'], 'harmony_tree': item['harmony_xml'], 'old_relationship': old_ref,
            }
            tasks = for_comparison(plan, pair, frames[cid])
            new = old
            if tasks:
                _, image = _checked_ref(root, item['harmony_png'])
                tree_path, _ = _checked_ref(root, item['harmony_xml'])
                new = compare_relationships(
                    root, pair, frames[cid], tree_path, item['harmony_xml']['sha256'],
                    schema_version=old['schema_version'], alignment=(ref, tasks), alignment_image=image,
                    **relationship_replay_options(old, image, scope))
                name = f'{sha256(cid.encode())}.relationship.json'
                raw = json_bytes(new)
                files[name] = raw
                item['relationship_report'] = {'path': (destination / name).relative_to(root / 'spec').as_posix(),
                                               'sha256': sha256(raw)}
            by_index = {i: m for m in new.get('check3_alignment', {}).get('measurements', [])
                        for i in m['original_indices']}
            for i, finding in enumerate(old['findings']):
                measurement = by_index.get(i)
                geometry.append({'comparison_id': cid, 'original_index': i, 'original': finding,
                                 'candidate_report': item['relationship_report'],
                                 'disposition': measurement['status'] if measurement else 'UNCHANGED',
                                 **({'measurement': measurement} if measurement else {})})
            unresolved.extend({'comparison_id': cid, 'original_index': index, 'original': finding}
                              for index, finding in enumerate(old.get('unresolved', [])))
    report.update(alignment_plan=ref, diagnostic_replay=True)
    ledger = {'original_report_sha256': sha256(report_raw), 'original_scope_sha256': sha256(scope_raw),
              'original_assessment': {key: original[key] for key in ('status', 'required_pairs', 'passed_pairs')},
              'formal_acceptance': 'unchanged', 'originals': originals, 'geometry': geometry,
              'original_unresolved': unresolved}
    destination.parent.mkdir(parents=True, exist_ok=True)
    save_directory(destination, {**files, 'comparison-report.json': json_bytes(report), 'ledger.json': json_bytes(ledger)})
    return {'status': 'READY', 'original_pairs': original['required_pairs'], 'original_geometry': len(geometry),
            'original_unresolved': len(unresolved),
            'comparison_report': (destination / 'comparison-report.json').relative_to(root).as_posix(),
            'ledger': (destination / 'ledger.json').relative_to(root).as_posix()}


def main(argv: list[str] | None = None) -> int:
    from .visual_review_runner import MODES, review

    parser = argparse.ArgumentParser()
    parser.add_argument('command', nargs='?', default='summary',
                        choices=('summary', 'assemble', 'affected', 'capture-index', 'review-worklist',
                                 'review-appearance', 'alignment-replay', 'repair-preflight', 'diagnose-items', 'progress'))
    parser.add_argument('--scope', required=True)
    parser.add_argument('--cases')
    parser.add_argument('--capture')
    parser.add_argument('--base-capture', help='current capture index to update with explicit arrivals on the same installation')
    parser.add_argument('--expected-hap-sha256', help='require capture to use the verified signed application package')
    parser.add_argument('--arrival', action='append', help='native arrival receipt path relative to spec/')
    parser.add_argument('--judgements', nargs='*')
    parser.add_argument('--prior-report', action='append', help='previous assembled visual report')
    parser.add_argument('--alignment-plan', help='approved CHECK-3 supplement path relative to spec/')
    parser.add_argument('--alignment-focus', choices=METHODS,
                        help='prioritize one approved obligation kind in the review worklist')
    parser.add_argument('--original-report', help='original assembled report for alignment-replay')
    parser.add_argument('--representative-pair', action='append', help='approved repair preflight pair ID')
    parser.add_argument('--previous-root', help='frozen previous project root for progress')
    parser.add_argument('--previous-scope', help='previous project-relative approved visual scope')
    parser.add_argument('--previous-report', help='previous project-relative assembled comparison report')
    parser.add_argument('--review-receipt', action='append', help='appearance-group .receipt.json for targeted follow-up')
    parser.add_argument('--review-inputs', help='current appearance review bindings keyed by comparison ID')
    parser.add_argument('--review-mode', choices=MODES, help='explicit appearance engine and reuse mode')
    parser.add_argument('--review-comparison', help='comparison ID to preview or review from the native worklist')
    parser.add_argument('--specialty-only', action='store_true',
                        help='review only missing specialties in the assembly supplied by --original-report')
    parser.add_argument('--icon-geometry-contract', choices=(ICON_GEOMETRY_CONTRACT,),
                        help='retired new-report option, retained to reject stale invocations explicitly')
    parser.add_argument('--review-model', help='explicit OpenAI Codex model for the remote modes')
    parser.add_argument('--approve-review', help='exact task SHA-256 from the inspected network preview')
    parser.add_argument('--defer-viewport-failures', action='store_true',
                        help='repair worklist only: postpone appearance review for confirmed viewport failures')
    parser.add_argument('--project-root')
    parser.add_argument('--carry-from')
    parser.add_argument('--out')
    parser.add_argument('--geometry-tolerance', type=float, default=4.0)
    args = parser.parse_args(argv)
    root = Path(args.project_root).resolve() if args.project_root else None
    scope_path = _project_file(root, args.scope) if root else Path(args.scope)
    if args.base_capture and args.command != 'capture-index':
        parser.error('--base-capture requires capture-index')
    if args.expected_hap_sha256 and args.command != 'capture-index':
        parser.error('--expected-hap-sha256 requires capture-index')
    if (args.prior_report or args.review_inputs or args.review_receipt) and args.command != 'review-worklist':
        parser.error('--prior-report, --review-receipt and --review-inputs require review-worklist')
    if args.alignment_focus and args.command != 'review-worklist':
        parser.error('--alignment-focus requires review-worklist')
    if args.specialty_only and (args.command != 'review-appearance' or not args.original_report):
        parser.error('--specialty-only requires review-appearance and --original-report')
    if args.icon_geometry_contract and args.command != 'assemble':
        parser.error('--icon-geometry-contract requires assemble')
    if args.defer_viewport_failures and args.command != 'review-worklist':
        parser.error('--defer-viewport-failures requires review-worklist')
    if args.representative_pair and args.command != 'repair-preflight':
        parser.error('--representative-pair requires repair-preflight')
    if any((args.previous_root, args.previous_scope, args.previous_report)) and args.command != 'progress':
        parser.error('previous visual inputs require progress')
    if args.command in {'repair-preflight', 'diagnose-items', 'progress'}:
        if not root:
            parser.error(f'{args.command} requires --project-root')
        try:
            inputs = [scope_path]
            if args.command == 'repair-preflight':
                if not (args.capture and args.representative_pair):
                    parser.error('repair-preflight requires --capture and --representative-pair')
                capture = _project_file(root, args.capture)
                inputs.append(capture)
                result = repair_preflight(root, scope_path, capture, args.representative_pair, args.alignment_plan)
                code = 0 if result['status'] == 'CONTINUE' else 2
            else:
                if not args.original_report:
                    parser.error(f'{args.command} requires --original-report')
                report = _project_file(root, args.original_report)
                inputs.append(report)
                current = assess_visual(root, scope_path.read_bytes(), report.read_bytes(), include_items=True)
                if args.command == 'diagnose-items':
                    result = {**current, 'diagnostic_replay': True}
                else:
                    if not all((args.previous_root, args.previous_scope, args.previous_report)):
                        parser.error('progress requires a previous project root, scope and report')
                    old_root = Path(args.previous_root).resolve(strict=True)
                    old_scope = _project_file(old_root, args.previous_scope)
                    old_report = _project_file(old_root, args.previous_report)
                    inputs.extend((old_scope, old_report))
                    previous = assess_visual(old_root, old_scope.read_bytes(), old_report.read_bytes(), include_items=True)
                    installations = [{row.get('hap_sha256') for row in run['pairs'] if row.get('hap_sha256')}
                                     for run in (previous, current)]
                    if (any(not run['same_installation'] for run in (previous, current))
                            or any(len(ids) != 1 for ids in installations) or installations[0] == installations[1]):
                        raise ValueError('progress requires two distinct independently verified installations')
                    result = {
                        **check3_items.compare_rounds(previous['item_diagnostics'], current['item_diagnostics']),
                        'diagnostic_replay': True, 'status': 'COMPARED',
                        'before': {key: previous[key] for key in ('scope_sha256', 'report_sha256', 'pairs', 'status')},
                        'after': {key: current[key] for key in ('scope_sha256', 'report_sha256', 'pairs', 'status')},
                    }
                code = 0 if result.get('status') != 'BLOCKED' else 2
            data = json_bytes(result)
            if args.out:
                output = _project_file(root, args.out)
                if output in inputs or output.exists():
                    raise ValueError('diagnostic output must use a fresh path')
                output.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(output, data)
            else:
                print(data.decode(), end='')
            return code
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}, ensure_ascii=False))
            return 2
    if any((args.review_mode, args.review_comparison, args.review_model, args.approve_review)) and (
            args.command != 'review-appearance'):
        parser.error('appearance runner options require review-appearance')
    if args.command == 'review-appearance':
        if not (root and args.capture and args.review_mode and args.review_comparison):
            parser.error('review-appearance requires --project-root, --capture, --review-mode and --review-comparison')
        try:
            task = review_worklist(root, scope_path, _project_file(root, args.capture),
                                   alignment_path=args.alignment_plan,
                                   review_selection=(args.review_comparison, args.review_mode, args.review_model),
                                   specialty_report=_read(_project_file(root, args.original_report))
                                   if args.specialty_only else None)
            result = task if task.get('status') == 'REUSED' else review(root, task, args.out, args.approve_review)
        except (OSError, TypeError, KeyError, ValueError) as exc:
            result = {'status': 'BLOCKED', 'error': str(exc)}
        print(json_bytes(result).decode(), end='')
        return 0 if result['status'] in {'PREVIEW', 'PASS', 'FAIL', 'REUSED'} else 2
    if args.command == 'alignment-replay':
        if not (root and args.original_report and args.alignment_plan and args.out):
            parser.error('alignment-replay needs --project-root, --original-report, --alignment-plan and --out')
        try:
            out = _project_file(root, args.out)
            if not out.is_relative_to(root / 'spec') or out.exists():
                raise ValueError('alignment-replay requires a fresh directory under spec/')
            result = alignment_replay(root, scope_path, _project_file(root, args.original_report), out,
                                      args.alignment_plan)
            print(json_bytes(result).decode(), end='')
            return 0
        except (OSError, TypeError, KeyError, ValueError) as exc:
            print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}, ensure_ascii=False))
            return 2
    if args.command == 'review-worklist':
        if not root or not args.capture:
            parser.error('review-worklist requires --project-root and --capture')
        if (args.prior_report or args.review_receipt) and not args.review_inputs:
            parser.error('--prior-report and --review-receipt require current --review-inputs')
        try:
            capture_path = _project_file(root, args.capture)
            prior_paths = [_project_file(root, path) for path in args.prior_report or []]
            binding_path = _project_file(root, args.review_inputs) if args.review_inputs else None
            output = _project_file(root, args.out) if args.out else None
            receipts = []
            for path in args.review_receipt or []:
                receipt = _project_file(root, path)
                suffix = '.receipt.json'
                if not receipt.name.endswith(suffix):
                    raise ValueError('expected a .receipt.json file with its adjacent appearance report')
                report = _project_file(root, str(receipt.with_name(receipt.name.removesuffix(suffix) + '.json')))
                receipts.append((receipt, report))
            if output is not None and (output in {scope_path, capture_path, binding_path, *prior_paths}
                                       or any(output in pair for pair in receipts)):
                raise ValueError('write the worklist to a new file')
            result = review_worklist(root, scope_path, capture_path, prior_paths,
                                     review_inputs=_read(binding_path) if binding_path else None, receipts=receipts,
                                     alignment_path=args.alignment_plan, alignment_focus=args.alignment_focus,
                                     defer_viewport=args.defer_viewport_failures)
            encoded = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
            if output is not None:
                output.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(output, encoded.encode('utf-8'))
            else:
                print(encoded, end='')
            return 0 if result.get('alignment_focus_status', result['status']) == 'READY' else 2
        except (OSError, TypeError, KeyError, ValueError) as exc:
            print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}, ensure_ascii=False))
            return 2
    if args.command == 'capture-index':
        if not root or not args.arrival:
            parser.error('capture-index requires --project-root and at least one --arrival')
        try:
            base = _project_file(root, args.base_capture) if args.base_capture else None
            output = _project_file(root, args.out) if args.out else None
            if base is not None and base == output:
                raise ValueError('write the updated capture index to a new file')
            result = capture_index(root, scope_path, args.arrival, base_index=base,
                                   expected_hap=args.expected_hap_sha256)
            encoded = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
            if output is not None:
                output.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(output, encoded.encode('utf-8'))
            else:
                print(encoded, end='')
            return 0 if result['status'] == 'READY' else 2
        except (OSError, TypeError, KeyError, ValueError) as exc:
            print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}, ensure_ascii=False))
            return 2
    if args.command == 'assemble' and root and _read(scope_path).get('schema_version') == 2:
        if args.carry_from:
            parser.error('iOS comparison reuse requires a separately validated repair round')
        if not args.capture:
            parser.error('assemble requires --capture')
        try:
            result = assemble(root, scope_path, _project_file(root, args.capture),
                              [_project_file(root, path) for path in args.judgements or []],
                              alignment_path=args.alignment_plan, icon_geometry_contract=args.icon_geometry_contract)
        except (OSError, TypeError, KeyError, ValueError) as exc:
            print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}, ensure_ascii=False))
            return 2
        encoded = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
        if args.out:
            output = _project_file(root, args.out)
            output.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(output, encoded.encode('utf-8'))
        else:
            print(encoded, end='')
        return 0 if result['status'] == 'ASSEMBLED' else 2
    cases = None
    if args.cases:
        payload = _read(args.cases)
        cases = payload.get('cases', []) if isinstance(payload, dict) else payload
    elif args.capture:
        # Capture/judgement assembly is owned by the bundled command. The
        # Python fallback still emits a truthful scope summary until those
        # artifacts are supplied in the compact `cases` schema.
        cases = []
    result = summarize(args.scope, cases, geometry_tolerance=args.geometry_tolerance)
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(encoded, encoding='utf-8')
    else:
        print(encoded)
    return 0 if result['status'] in ('PASS', 'CAPTURE_PENDING') else 2
