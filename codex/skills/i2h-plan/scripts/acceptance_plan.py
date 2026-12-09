#!/usr/bin/env python3
"""Bind Plan acceptance assertions to source ACs and evaluate current UITest evidence."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys
import tempfile
from zipfile import BadZipFile, ZipFile

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from generate_execute_coverage import build
from hypium_evidence import parse_hypium
from native_scenario_evidence import (CONTRACT, CAUSES, validate_steps, classify_failure, checked_layout,
                                     active_layout_attributes, focused_window, match_adjacent_siblings)
from native_file_evidence import valid_predicate as valid_file_predicate, evaluate as evaluate_file
from native_inspector_evidence import valid_predicate as valid_inspector_predicate, evaluate as evaluate_inspector
from native_visual_evidence import valid_predicate as valid_visual_predicate, evaluate as evaluate_visual
from native_file_evidence import _ref as read_native_reference
from native_form_refresh import CONTRACT as FORM_REFRESH, valid_binding as valid_host_binding, evaluate as evaluate_host
from native_form_refresh import SNAPSHOT_ONLY, evaluate_snapshot_only
from native_app_transition import CONTRACT as APP_TRANSITION, evaluate as evaluate_app_transition
from native_fixture_flow import CONTRACT as FIXTURE_FLOW, evaluate as evaluate_fixture_flow
from native_launcher_shortcut import CONTRACT as LAUNCHER_SHORTCUT, evaluate as evaluate_launcher_shortcut
from native_rdb_flow import CONTRACT as RDB_FLOW, evaluate as evaluate_rdb_flow
from native_rdb_flow import VIBRATION_CONTRACT, evaluate_vibration
from native_rdb_flow import STAGE_VIBRATION_CONTRACT, evaluate_stage_vibration
from native_photo_picker import CONTRACT as PHOTO_PICKER, evaluate as evaluate_photo_picker
from native_system_appearance import CONTRACT as SYSTEM_APPEARANCE, evaluate as evaluate_system_appearance
from native_motion_evidence import CONTRACT as BOUNDED_ANNULAR_MOTION, evaluate as evaluate_motion
from native_motion_evidence import COUNTDOWN_CONTRACT, evaluate_countdown
from native_camera_lifecycle import CONTRACT as CAMERA_RELEASE, evaluate as evaluate_camera_release
from native_first_install_camera import CONTRACT as FIRST_INSTALL_CAMERA, evaluate as evaluate_first_camera
from native_first_install_notification import CONTRACT as FIRST_INSTALL_NOTIFICATION, evaluate as evaluate_first_install
from native_isolated_hypium import CONTRACT as ISOLATED_HYPIUM, evaluate as evaluate_isolated_hypium


DEFAULT_PLAN = 'spec/baseline/plans/acceptance-plan.json'
PLAN_MARKER = 'spec/baseline/plans/complete.txt'
BEHAVIOR_REPORT = 'spec/verify/check5/behavior-summary.json'
APPROVED_SCOPE = 'approved_acceptance_plan'
LEGACY_SCOPE = 'legacy_runner_receipt_and_bound_scenarios'
PREVIOUS_SCOPE = 'runner_receipt_and_bound_scenarios'
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]*')
STEP = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')
LAYOUT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.json')
SHA256 = re.compile(r'[0-9a-f]{64}')
CONTROL_TYPE = re.compile(r'[A-Za-z_][\w.-]{0,63}')
ATTRIBUTES = {'id', 'type', 'text', 'enabled', 'clickable', 'selected', 'checked', 'content', 'backgroundColor'}
CASE_STATUSES = {'PASS', 'FAIL', 'BLOCKED', 'DEFERRED', 'ERROR', 'SKIP'}
RUN_CONTEXT = ('version_code', 'runner_sha256', 'fixture_sha256', 'database', 'capture_profile', 'evidence_contract')
RESUME_CONTEXT = (*RUN_CONTEXT, 'bundle', 'device', 'hap_sha256', 'visual_scope_sha256', 'requested_case')
PREFLIGHT_EXAMPLES = 8


@dataclass
class Run:
    path: Path
    digest: str
    data: dict

    def reference(self) -> dict:
        return {'path': str(self.path), 'sha256': self.digest}


class BehaviorReplayMismatch(ValueError):
    """A rebuilt native proof differs from an archived behavior report."""

    def __init__(self, issues):
        self.issues = issues
        first = issues[0]
        kind = first['evidence_kind'].replace('_', ' ')
        message = f'{kind} evidence changed since behavior report generation'
        if 'requirement_id' in first:
            finding = first['replayed_issues'][0] if first['replayed_issues'] else {}
            summary = finding.get('detail') or finding.get('code') or first['difference']
            message += f" ({first['requirement_id']} {summary})"
        super().__init__(message)


def read(path: Path) -> dict:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError(f'expected JSON object: {path}')
    return value


def current_requirements(root: Path) -> dict[str, dict]:
    index, _ = build(root, include_continuations=True)
    rows = {row['requirement_id']: row for row in index['requirements']}
    if not rows or len(rows) != len(index['requirements']):
        raise ValueError('acceptance criteria must have unique, nonempty IDs')
    return rows


def valid_name(value, pattern=ID) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def valid_scenario_list(values) -> bool:
    return (isinstance(values, list) and bool(values) and all(map(valid_name, values))
            and len(set(values)) == len(values))


def configured_scenario_scope(root: Path) -> list[str] | None:
    """Read the approved target scenario order from a separate pinned input."""
    root = root.resolve()
    config_path = root / '.migbot/config.json'
    if not config_path.is_file():
        return None
    config = read(config_path)
    if 'prior_behavior_approval' not in config:
        return None
    approval = config['prior_behavior_approval']
    if (not isinstance(approval, dict) or not isinstance(approval.get('path'), str)
            or not approval['path'].strip() or not valid_name(approval.get('sha256'), SHA256)):
        raise ValueError('prior_behavior_approval requires a project-relative path and SHA-256')
    relative = Path(approval['path'])
    path = (root / relative).resolve()
    if (relative.is_absolute() or '..' in relative.parts or not path.is_relative_to(root)
            or path == (root / DEFAULT_PLAN).resolve()):
        raise ValueError('prior_behavior_approval must be a separate project-relative snapshot')
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != approval['sha256']:
        raise ValueError('prior_behavior_approval SHA-256 changed')
    snapshot = json.loads(raw)
    scenarios = snapshot.get('planned_cases') if isinstance(snapshot, dict) else None
    if not valid_scenario_list(scenarios):
        raise ValueError('prior_behavior_approval requires an ordered planned_cases list')
    return scenarios


def require_scenario_scope(plan: dict, expected: list[str] | None) -> None:
    if expected is None:
        return
    if plan.get('schema_version') != 3:
        raise ValueError('approved device scenario scope requires schema_version 3')
    actual = plan.get('planned_cases')
    if actual == expected and plan.get('schema_version') == 3:
        return
    supplied = actual if valid_scenario_list(actual) else []
    missing = [name for name in expected if name not in supplied]
    added = [name for name in supplied if name not in expected]
    if not missing and not added:
        raise ValueError('approved device scenario order changed')
    raise ValueError(f'approved device scenario scope changed ({len(expected)} expected, '
                     f'{len(supplied)} supplied). Missing: {missing}. Unexpected: {added}.')


def scenario_scope_protection(root: Path) -> dict:
    expected = configured_scenario_scope(root)
    if expected is None:
        return {'status': 'NOT_CONFIGURED', 'scenario_total': None,
                'recovery': 'Bind the separately approved target planned_cases snapshot using prior_behavior_approval.'}
    approval = read(root / '.migbot/config.json')['prior_behavior_approval']
    return {'status': 'ACTIVE', 'scenario_total': len(expected),
            'path': approval['path'], 'sha256': approval['sha256']}


def activate_protection(root: Path, snapshot: str, expected_sha256: str, requirements: dict,
                        *, require_observed_visual=False) -> dict:
    """Explicit phase-boundary adoption of an already approved, separately supplied scope."""
    relative = Path(snapshot)
    path = (root / relative).resolve(strict=True)
    canonical = root / DEFAULT_PLAN
    if (relative.is_absolute() or '..' in relative.parts or not path.is_relative_to(root)
            or path == canonical.resolve() or not valid_name(expected_sha256, SHA256)):
        raise ValueError('supply a separate project-relative approved snapshot and SHA-256')
    if sha256(path.read_bytes()).hexdigest() != expected_sha256:
        raise ValueError('approved snapshot digest changed; configuration not modified')
    expected = read(path).get('planned_cases')
    if not valid_scenario_list(expected):
        raise ValueError('approved snapshot needs an ordered planned_cases list')
    raw = canonical.read_bytes()
    if not approved_plan(root, canonical, sha256(raw).hexdigest()):
        raise ValueError('activate only at an approved Plan phase boundary')
    plan = json.loads(raw)
    validate_sealed_plan(plan, requirements)
    require_scenario_scope(plan, expected)
    config_path = root / '.migbot/config.json'
    if (config_path.is_symlink() or not config_path.resolve().is_relative_to(root)
            or config_path.resolve() == path):
        raise ValueError('unsafe project config path')
    config = read(config_path) if config_path.is_file() else {}
    # No Plan, marker, approval or scope input is rewritten by this adoption.
    config.update(prior_behavior_approval={'path': relative.as_posix(), 'sha256': expected_sha256},
                  native_scenario_evidence=CONTRACT)
    if require_observed_visual:
        config['native_visual_observation'] = 'native-page-state-v2'
    write(root, '.migbot/config.json', config)
    return {'scope_protection': scenario_scope_protection(root), 'native_scenario_evidence': CONTRACT,
            'plan_unchanged': True, 'next': 'Run Plan preflight and the original resume gate before execution.'}


def valid_resume_link(link) -> bool:
    """A checkpoint may itself continue an earlier chain; its own link must stay well formed.

    A lone receipt that continues nothing is still refused, because ``admit_runs``
    only accepts a link whose original checkpoint is the run immediately before it.
    """
    if link is None:
        return True
    return (isinstance(link, dict) and set(link) == {'path', 'sha256', 'prior_passes'}
            and isinstance(link['path'], str) and bool(link['path'].strip())
            and valid_name(link['sha256'], SHA256)
            and isinstance(link['prior_passes'], list) and bool(link['prior_passes'])
            and all(map(valid_name, link['prior_passes']))
            and len(set(link['prior_passes'])) == len(link['prior_passes']))


def resume_prefix(previous: dict, current: dict, planned: list[str]) -> list[str]:
    """Validate a completed prefix at an explicit clean scene boundary.

    A checkpoint keeps the per-scenario fixture receipts of the scenarios it
    completed, so those explicit PASS records are accepted; a fixture for an
    unknown, unfinished or failed scenario still disqualifies the boundary.
    """
    if not all(valid_name(current.get(key), SHA256)
               for key in ('runner_sha256', 'fixture_sha256', 'hap_sha256', 'visual_scope_sha256')):
        raise ValueError('resume requires runner, fixture, signed package and approved scope digests')
    if any(previous.get(key) != current.get(key) for key in RESUME_CONTEXT):
        raise ValueError('resume receipt context differs from this run')
    cases = previous.get('cases')
    if previous.get('planned_cases') != planned or not isinstance(cases, dict):
        raise ValueError('resume receipt does not cover the same planned scenarios')
    completed = list(cases)
    if (not completed or len(completed) >= len(planned) or completed != planned[:len(completed)]
            or previous.get('status') != 'PAUSED_AT_SCENARIO_BOUNDARY'
            or previous.get('next_scenario') != planned[len(completed)]
            or not valid_resume_link(previous.get('resume_from'))
            or previous.get('fixture_setup', {}).get('status') != 'PASS'
            or not all(isinstance(case, dict) and case.get('status') == 'PASS' for case in cases.values())):
        raise ValueError('resume requires a passing prefix paused before the next scenario')
    setups = previous.get('case_fixture_setup', {})
    if (not isinstance(setups, dict) or set(setups) - set(completed)
            or any(not isinstance(setup, dict) or setup.get('status') != 'PASS'
                   for setup in setups.values())):
        raise ValueError('resume accepts only passing fixtures of scenarios it already completed')
    return completed


def valid_selectors(values, *, protected_hint=False) -> bool:
    return isinstance(values, list) and all(
        isinstance(row, dict) and row
        and (row.keys() <= ATTRIBUTES or (
            protected_hint and row.keys() <= ATTRIBUTES | {'hint'}
            and row.get('type') == 'SearchField' and isinstance(row.get('hint'), str)
            and bool(row['hint'].strip())))
        and all(isinstance(value, str) for value in row.values())
        for row in values
    )


def valid_descendants(values) -> bool:
    return isinstance(values, list) and all(
        isinstance(row, dict) and row.keys() == {'ancestor', 'descendant'}
        and valid_selectors([row['ancestor'], row['descendant']]) for row in values
    )


def bound_scenarios(entry: dict) -> set[str]:
    if entry['scenario'] is None:
        return set()
    return {entry['scenario'], *(row.get('scenario', entry['scenario']) for row in entry['assertions'])}


def criterion_text(row: dict) -> tuple[str, tuple[str, ...]]:
    return row['statement'], tuple(row['continuation'])


def seal(requirements: dict[str, dict], draft: dict, *, version: int | None = None) -> dict:
    if draft.get('schema_version') != 1 or not isinstance(draft.get('bindings'), list):
        raise ValueError('expected schema-1 acceptance bindings')
    has_scope = 'planned_cases' in draft
    if version is None:
        version = 3 if has_scope else 2
    if version not in (1, 2, 3) or (version == 3) != has_scope:
        raise ValueError('only schema-3 acceptance plans declare the full scenario scope')
    scope = draft.get('planned_cases')
    if has_scope and not valid_scenario_list(scope):
        raise ValueError('planned_cases must be a nonempty ordered list of unique scenario IDs')

    by_id = {}
    for binding in draft['bindings']:
        ac = binding.get('requirement_id') if isinstance(binding, dict) else None
        if not isinstance(ac, str) or ac not in requirements or ac in by_id:
            raise ValueError(f'unknown or duplicate AC: {ac}')
        if 'native_host' in binding:
            if version != 3 or binding.keys() != {'requirement_id', 'native_host'} or not valid_host_binding(binding['native_host']):
                raise ValueError(f'{ac}: native_host needs a standalone schema-3 protected session receipt and digest')
            by_id[ac] = {'scenario': None, 'assertions': [], 'native_host': binding['native_host']}
            continue
        hypium_test = {}
        if 'hypium' in binding:
            if not valid_hypium_test(binding['hypium']):
                raise ValueError(f'{ac}: expected a Hypium suite and test')
            hypium_test = {'hypium': binding['hypium']}
            if set(binding) == {'requirement_id', 'hypium'}:
                by_id[ac] = {'scenario': None, 'assertions': [], **hypium_test}
                continue
        scenario = binding.get('scenario')
        assertions = binding.get('assertions')
        if not valid_name(scenario) or not isinstance(assertions, list) or not assertions:
            raise ValueError(f'{ac}: expected named scenario and one or more assertions')
        for assertion in assertions:
            if not isinstance(assertion, dict) or assertion.keys() - {
                'scenario', 'step', 'layout', 'present', 'absent', 'descendants', 'adjacent_siblings',
                'fully_visible', 'obstructions', 'within', 'layout_from_step', 'native_file', 'native_inspector', 'native_visual',
            }:
                raise ValueError(f'{ac}: invalid assertion keys')
            if 'native_file' in assertion and (assertion.get('layout_from_step') is not True
                    or not valid_file_predicate(assertion['native_file'])):
                raise ValueError(f'{ac}: native_file requires an explicit file predicate and native step binding')
            if 'native_inspector' in assertion and (assertion.get('layout_from_step') is not True
                    or not valid_inspector_predicate(assertion['native_inspector'])):
                raise ValueError(f'{ac}: native_inspector requires an explicit runtime-property predicate and native step binding')
            if 'native_visual' in assertion and (version != 3 or assertion.get('layout_from_step') is not True
                    or not valid_visual_predicate(assertion['native_visual'])):
                raise ValueError(f'{ac}: native_visual requires a claim digest, schema-3 scope and native step binding')
            if 'adjacent_siblings' in assertion:
                adjacency = assertion['adjacent_siblings']
                if (version != 3 or assertion.get('layout_from_step') is not True
                        or not isinstance(adjacency, list) or not 1 <= len(adjacency) <= 16
                        or not all(isinstance(pair, dict) and pair.keys() == {'before', 'after'}
                                   and pair['before'] != pair['after']
                                   and valid_selectors([pair['before'], pair['after']]) for pair in adjacency)):
                    raise ValueError(f'{ac}: adjacent_siblings requires ordered selectors and a schema-3 native step')
            present = assertion.get('present')
            descendants = assertion.get('descendants', [])
            fully_visible = assertion.get('fully_visible', [])
            within = assertion.get('within', [])
            valid_within = isinstance(within, list) and all(
                isinstance(group, dict) and group.keys() == {'ancestor', 'present'}
                and valid_selectors([group['ancestor']]) and valid_selectors(group['present'])
                and bool(group['present']) for group in within
            )
            valid_layout = (assertion.get('layout_from_step') is True and 'layout' not in assertion
                            or 'layout_from_step' not in assertion and valid_name(assertion.get('layout'), LAYOUT))
            protected_hint = version == 3 and assertion.get('layout_from_step') is True
            if (not valid_name(assertion.get('scenario', scenario))
                    or not valid_name(assertion.get('step'), STEP) or not valid_layout
                    or not (present or descendants or fully_visible or within or assertion.get('adjacent_siblings'))
                    or not valid_selectors(present, protected_hint=protected_hint)
                    or not valid_within
                    or not valid_selectors(fully_visible, protected_hint=protected_hint)
                    or not valid_selectors(assertion.get('obstructions', []))
                    or ('obstructions' in assertion and not (fully_visible or assertion.get('adjacent_siblings')))
                    or not valid_selectors(assertion.get('absent', [])) or not valid_descendants(descendants)):
                raise ValueError(f'{ac}: each assertion requires a step, raw layout and a visible control')
        by_id[ac] = {'scenario': scenario, 'assertions': assertions, **hypium_test}

    criteria = []
    for ac, item in sorted(requirements.items()):
        row = {'requirement_id': ac, 'requirement_sha256': item['digest'], 'source_file': item['source_file'],
               **by_id.get(ac, {'scenario': None, 'assertions': []})}
        if version >= 2:
            canonical = json.dumps(criterion_text(item), ensure_ascii=False, separators=(',', ':'))
            row['criterion_sha256'] = sha256(canonical.encode('utf-8')).hexdigest()
        criteria.append(row)
    plan = {'schema_version': version, 'criteria': criteria}
    if has_scope:
        bound = set().union(*(bound_scenarios(entry) for entry in criteria))
        missing = bound - set(scope)
        if missing:
            raise ValueError(f'planned_cases omits bound scenarios: {", ".join(sorted(missing))}')
        plan['planned_cases'] = scope
    return plan


def compare_draft(previous: dict[str, dict], current: dict[str, dict], draft: dict,
                  current_draft: dict | None = None) -> dict:
    """Compare historical binding assertions with current spec text without copying them."""
    if not isinstance(draft, dict) or (current_draft is not None and not isinstance(current_draft, dict)):
        raise ValueError('expected acceptance draft objects')
    seal(previous, draft)
    if current_draft is not None:
        seal(current, current_draft)
    current_bound = {row['requirement_id'] for row in (current_draft or {}).get('bindings', [])}

    by_text = {}
    for name, row in current.items():
        by_text.setdefault(criterion_text(row), []).append(name)

    def source(row):
        if row is None:
            return None
        return {key: row[key] for key in ('source_file', 'statement', 'digest', 'continuation')}

    rows = []
    for binding in draft['bindings']:
        name = binding['requirement_id']
        old, new = previous[name], current.get(name)
        if new is None:
            status = 'ID_MISSING'
        elif criterion_text(old) != criterion_text(new):
            status = 'TEXT_CHANGED'
        else:
            status = 'AC_UNCHANGED'
        rows.append({'requirement_id': name, 'status': status, 'historical_ac': source(old),
                     'current_ac': source(new),
                     'current_draft_has_binding': name in current_bound if current_draft is not None else None,
                     'historical_binding': binding,
                     'same_text_other_ids': sorted(set(by_text.get(criterion_text(old), ())) - {name})})
    return {'schema_version': 1, 'plan_status': 'DRAFT_COMPARISON',
            'criterion_counts': {'historical': len(previous), 'current': len(current),
                                 'current_bound': len(current_bound) if current_draft is not None else None,
                                 'current_unbound': len(current) - len(current_bound) if current_draft is not None else None},
            'binding_counts': dict(Counter(row['status'] for row in rows)), 'bindings': rows}


def controls(tree: dict):
    attributes = tree['attributes']
    if attributes.get('visible') == 'true':
        yield attributes
    for child in tree['children']:
        yield from controls(child)


def has_descendant(tree: dict, relationship: dict) -> bool:
    ancestor = relationship['ancestor']
    descendant = relationship['descendant']

    def visit(node, matched_ancestor=False):
        attrs = node['attributes']
        if attrs.get('visible') == 'true':
            if matched_ancestor and all(attrs.get(key) == value for key, value in descendant.items()):
                return True
            matched_ancestor = matched_ancestor or all(attrs.get(key) == value for key, value in ancestor.items())
        return any(visit(child, matched_ancestor) for child in node['children'])

    return visit(tree)


def has_grouped_controls(tree: dict, group: dict) -> bool:
    """Require all fields inside one visible instance of the containing control."""
    def visible_descendants(node):
        attrs = node['attributes']
        if attrs.get('visible') == 'false':
            return
        if attrs.get('visible') == 'true':
            yield attrs
        for child in node['children']:
            yield from visible_descendants(child)

    def visit(node):
        attrs = node['attributes']
        if attrs.get('visible') == 'false':
            return False
        if attrs.get('visible') == 'true' and all(
            attrs.get(key) == value for key, value in group['ancestor'].items()
        ):
            descendants = [attrs for child in node['children'] for attrs in visible_descendants(child)]
            if all(any(all(item.get(key) == value for key, value in selector.items())
                       for item in descendants) for selector in group['present']):
                return True
        return any(visit(child) for child in node['children'])

    return visit(tree)


def asserted_layout(directory: Path, assertion: dict, *, layout_ref=None, bundle=None) -> tuple[dict | None, str | None]:
    value = layout_ref['layout'] if layout_ref is not None else assertion['layout']
    path = (directory / value).resolve()
    if not path.is_relative_to(directory) or (layout_ref is None and path.parent != directory) or not path.is_file():
        return None, 'LAYOUT_MISSING'
    try:
        if layout_ref is not None:
            tree = checked_layout(directory, layout_ref, bundle)
            digest = layout_ref['layout_sha256']
        else:
            raw = path.read_bytes()
            tree = json.loads(raw)
            digest = sha256(raw).hexdigest()
        nodes = list(controls(tree))
        hint_selectors = [selector for selector in (*assertion['present'], *assertion.get('fully_visible', []))
                          if 'hint' in selector]
        if hint_selectors and layout_ref is None:
            return None, 'NATIVE_STEP_BINDING_REQUIRED'
        active = active_layout_attributes(tree, bundle) if hint_selectors else []
        relationships_match = all(has_descendant(tree, pair) for pair in assertion.get('descendants', [])) and all(
            has_grouped_controls(tree, group) for group in assertion.get('within', [])
        )
        adjacent = []
        if 'adjacent_siblings' in assertion:
            if layout_ref is None:
                return None, 'NATIVE_STEP_BINDING_REQUIRED'
            adjacent = match_adjacent_siblings(focused_window(tree, bundle), assertion['adjacent_siblings'])
            if adjacent is None:
                return None, 'ADJACENT_SIBLINGS_NOT_OBSERVED'
    except OSError:
        return None, 'LAYOUT_UNREADABLE'
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None, 'LAYOUT_INVALID'

    def matching_nodes(selector):
        if 'hint' in selector:
            matches = [node for node in active if all(node.get(key) == value for key, value in selector.items())]
            return matches if len(matches) == 1 else []
        return [node for node in nodes if all(node.get(key) == value for key, value in selector.items())]

    if (not relationships_match or not all(map(matching_nodes, assertion['present']))
            or any(map(matching_nodes, assertion.get('absent', [])))):
        return None, 'LAYOUT_ASSERTION_FAILED'
    if assertion.get('fully_visible') or adjacent:
        verify_scripts = Path(__file__).resolve().parents[2] / 'i2h-verify/scripts'
        if str(verify_scripts) not in sys.path:
            sys.path.insert(0, str(verify_scripts))
        from uitest_action import control_fits_viewport

        overlays = matching_nodes({'type': 'TabBar'})
        for selector in assertion.get('obstructions', []):
            matches = matching_nodes(selector)
            if not matches:
                return None, 'OBSTRUCTION_NOT_OBSERVED'
            overlays.extend(matches)
        geometry = focused_window(tree, bundle)['attributes'] if layout_ref is not None else tree['attributes']
        for selector in assertion.get('fully_visible', []):
            matches = matching_nodes(selector)
            if len(matches) != 1 or not control_fits_viewport(matches[0], geometry, overlays):
                return None, 'CONTROL_NOT_FULLY_VISIBLE'
        if any(not control_fits_viewport(node, geometry, overlays) for pair in adjacent for node in pair):
            return None, 'CONTROL_NOT_FULLY_VISIBLE'
    return {'path': path.relative_to(directory).as_posix(), 'sha256': digest, 'step': assertion['step']}, None


def check_criterion(entry: dict, latest: dict) -> dict:
    scenario = entry['scenario']
    if scenario is None:
        return {**entry, 'status': 'NO_BINDING'}
    item = {**entry, 'status': 'UNVERIFIED'}
    case, run = latest.get(scenario, (None, None))
    if case is None or case['status'] != 'PASS':
        item['issues'] = [{'code': 'SCENARIO_NOT_PASSED', 'status': case['status'] if case else 'NOT_RUN'}]
        return item
    layouts, issues = [], []
    for assertion in entry['assertions']:
        step = assertion['step']
        assertion_scenario = assertion.get('scenario', scenario)
        matched_case, matched_run = latest.get(assertion_scenario, (None, None))
        steps = matched_case.get('passed_steps') if matched_case else None
        if matched_case is None or matched_case['status'] != 'PASS':
            issues.append({'code': 'SCENARIO_NOT_PASSED', 'scenario': assertion_scenario,
                           'status': matched_case['status'] if matched_case else 'NOT_RUN', 'step': step})
            continue
        if not isinstance(steps, list) or step not in steps:
            evidence, problem = None, 'STEP_MISSING'
        elif assertion.get('layout_from_step'):
            if matched_run.data.get('evidence_contract') != CONTRACT:
                evidence, problem = None, 'NATIVE_STEP_BINDING_REQUIRED'
            else:
                evidence, problem = asserted_layout(matched_run.path.parent, assertion,
                    layout_ref=matched_case['evidence'][step], bundle=matched_run.data['bundle'])
        else:
            evidence, problem = asserted_layout(matched_run.path.parent, assertion)
        file_proof = None
        if problem is None and 'native_file' in assertion:
            try:
                file_proof, problem = evaluate_file(matched_run, assertion_scenario, step, assertion['native_file'])
                if problem is None:
                    evidence = {**evidence, 'native_file': file_proof}
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
                problem = 'NATIVE_FILE_EVIDENCE_INVALID'
        inspector_proof = None
        if problem is None and 'native_inspector' in assertion:
            try:
                inspector_proof, problem = evaluate_inspector(matched_run, assertion_scenario, step, assertion['native_inspector'])
                if problem is None:
                    evidence = {**evidence, 'native_inspector': inspector_proof}
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
                problem = 'NATIVE_INSPECTOR_EVIDENCE_INVALID'
        visual_proof = None
        if problem is None and 'native_visual' in assertion:
            try:
                visual_proof, problem = evaluate_visual(matched_run, assertion_scenario, step, assertion['native_visual'], entry)
                if problem is None:
                    evidence = {**evidence, 'native_visual': visual_proof}
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
                problem = 'NATIVE_VISUAL_EVIDENCE_INVALID'
        context = {} if assertion_scenario == scenario else {
            'scenario': assertion_scenario, 'run': matched_run.reference()}
        if problem:
            issues.append({'code': problem, 'step': step, 'layout': assertion.get('layout', f'step:{step}'),
                           **({'native_file': file_proof} if file_proof is not None else {}),
                           **({'native_inspector': inspector_proof} if inspector_proof is not None else {}),
                           **({'native_visual': visual_proof} if visual_proof is not None else {}), **context})
        else:
            layouts.append({**evidence, **context})
    if issues:
        item.update(issues=issues, run=run.reference())
    else:
        item.update(status='DIRECT_EVIDENCE', evidence=layouts, run=run.reference())
    return item


def hash_package(hap: Path) -> str:
    package_digest = sha256()
    with hap.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            package_digest.update(chunk)
    return package_digest.hexdigest()


def verify_package_inputs(run: Run, hap: Path, verified: dict[str, str]) -> None:
    """Bind deterministic scenario inputs to the actual signed package."""
    for scenario, case in run.data['cases'].items():
        evidence = case.get('package_input')
        if evidence is None:
            continue
        member = evidence['member']
        if member not in verified:
            try:
                with ZipFile(hap) as package:
                    info, = (info for info in package.infolist()
                             if info.filename == member and not info.is_dir())
                    digest = sha256()
                    with package.open(info) as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                            digest.update(chunk)
                    verified[member] = digest.hexdigest()
            except (BadZipFile, NotImplementedError, RuntimeError, ValueError) as error:
                raise ValueError(f'invalid signed package input: {scenario}: {member}') from error
        if verified[member] != evidence['sha256']:
            raise ValueError(f'signed package input digest mismatch: {scenario}: {member}')


def valid_hypium_test(test) -> bool:
    return isinstance(test, dict) and set(test) == {'suite', 'test'} and all(
        valid_name(value, STEP) for value in test.values())


def read_hypium_run(receipt_path: Path, app_hash: str, test_hap: Path, device: str) -> tuple[str, dict]:
    receipt_path, test_hap = receipt_path.resolve(strict=True), test_hap.resolve(strict=True)
    raw = receipt_path.read_bytes()
    receipt = json.loads(raw)
    test_hash = hash_package(test_hap)
    if not isinstance(receipt, dict):
        raise ValueError('expected native Hypium receipt')
    if (receipt.get('app_hap_sha256'), receipt.get('test_hap_sha256'), receipt.get('device')) != (
        app_hash, test_hash, device
    ) or type(receipt.get('exit_code')) is not int or receipt['exit_code'] != 0:
        raise ValueError('Hypium receipt does not match the packages, device or successful command exit')
    log = (receipt_path.parent / 'hypium.log').read_bytes()
    log_digest = sha256(log).hexdigest()
    if receipt.get('log_sha256') != log_digest:
        raise ValueError('Hypium log digest mismatch')
    return log.decode('utf-8'), {
        'run': {'path': str(receipt_path), 'sha256': sha256(raw).hexdigest()},
        'signed_test_hap': str(test_hap), 'test_hap_sha256': test_hash, 'log_sha256': log_digest,
    }


def load_hypium(receipt_path: Path, app_hash: str, test_hap: Path, device: str) -> tuple[dict, dict]:
    log, evidence = read_hypium_run(receipt_path, app_hash, test_hap, device)
    parsed = parse_hypium(log)
    outcomes = {(row['suite'], row['test']): row['status'] for row in parsed['cases']}
    return outcomes, {**evidence, 'test_counts': parsed['counts']}


def hypium_result(test: dict, outcomes: dict) -> dict:
    outcome = outcomes.get((test['suite'], test['test']), 'NOT_RUN')
    return {'test_status': outcome, 'status': 'DIRECT_EVIDENCE' if outcome == 'PASS' else 'UNVERIFIED'}


def evaluate_criterion(entry: dict, latest: dict, outcomes: dict, host_context: tuple | None = None,
                       *, requirement: dict | None = None, plan_entries: dict | None = None,
                       requirements: dict | None = None) -> dict:
    if 'native_host' in entry:
        if host_context is None:
            return {**entry, 'status': 'UNVERIFIED', 'issues': [{'code': 'NATIVE_HOST_CONTEXT_REQUIRED'}]}
        try:
            root, hap, hap_hash, device = host_context
            envelope, reference = read_native_reference(root, entry['native_host'])
            contract = envelope.get('contract')
            if contract == FORM_REFRESH:
                proof = evaluate_host(*host_context, entry)
            elif contract == SNAPSHOT_ONLY:
                proof = evaluate_snapshot_only(root, hap, hap_hash, device, entry, envelope, reference)
            elif contract == APP_TRANSITION:
                proof = evaluate_app_transition(root, hap_hash, device, entry, envelope, reference)
            elif contract == FIXTURE_FLOW:
                proof = evaluate_fixture_flow(root, hap_hash, device, entry, envelope, reference)
            elif contract == LAUNCHER_SHORTCUT:
                proof = evaluate_launcher_shortcut(root, hap, hap_hash, device, entry, envelope, reference)
            elif contract == RDB_FLOW:
                proof = evaluate_rdb_flow(root, hap_hash, device, entry, envelope, reference)
            elif contract == VIBRATION_CONTRACT:
                proof = evaluate_vibration(root, hap_hash, device, entry, envelope, reference)
            elif contract == STAGE_VIBRATION_CONTRACT:
                proof = evaluate_stage_vibration(root, hap_hash, device, entry, envelope, reference)
            elif contract == PHOTO_PICKER:
                proof = evaluate_photo_picker(root, hap_hash, device, entry, envelope, reference)
            elif contract == SYSTEM_APPEARANCE:
                proof = evaluate_system_appearance(root, hap, hap_hash, device, entry, envelope, reference)
            elif contract == BOUNDED_ANNULAR_MOTION:
                proof = evaluate_motion(root, hap_hash, device, entry, requirement, envelope, reference)
            elif contract == COUNTDOWN_CONTRACT:
                proof = evaluate_countdown(root, hap_hash, device, entry, requirement, envelope, reference,
                                           plan_entries or {}, requirements or {})
            elif contract == CAMERA_RELEASE:
                proof = evaluate_camera_release(root, hap_hash, device, entry, envelope, reference)
            elif contract == FIRST_INSTALL_CAMERA:
                proof = evaluate_first_camera(root, hap_hash, device, entry, envelope, reference)
            elif contract == FIRST_INSTALL_NOTIFICATION:
                proof = evaluate_first_install(root, hap_hash, device, entry, envelope, reference)
            elif contract == ISOLATED_HYPIUM:
                proof = evaluate_isolated_hypium(root, hap_hash, device, entry, envelope, reference)
            else:
                raise ValueError('unsupported protected native host evidence contract')
            return {**entry, 'status': 'DIRECT_EVIDENCE', 'native_host_evidence': proof}
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError,
                BadZipFile, NotImplementedError, RuntimeError, ImportError) as exc:
            return {**entry, 'status': 'UNVERIFIED', 'issues': [
                {'code': 'NATIVE_HOST_EVIDENCE_INVALID', 'detail': str(exc)}]}
    if 'hypium' not in entry:
        return check_criterion(entry, latest)
    result = hypium_result(entry['hypium'], outcomes)
    if entry['scenario'] is None:
        return {**entry, **result}
    ui = check_criterion(entry, latest)
    if ui['status'] != 'DIRECT_EVIDENCE':
        result['status'] = 'UNVERIFIED'
    return {**ui, **result}


def evaluate_hypium(requirements: dict, draft: dict, receipt_path: Path,
                    app_hap: Path, test_hap: Path, device: str) -> dict:
    app_hash = hash_package(app_hap)
    outcomes, evidence = load_hypium(receipt_path, app_hash, test_hap, device)
    if draft.get('schema_version') != 1 or not isinstance(draft.get('bindings'), list):
        raise ValueError('expected schema-1 Hypium bindings')
    selected = {}
    for row in draft['bindings']:
        ac = row.get('requirement_id') if isinstance(row, dict) else None
        if not isinstance(ac, str) or ac not in requirements or ac in selected or not all(
            valid_name(row.get(key), STEP) for key in ('suite', 'test')
        ):
            raise ValueError(f'invalid or duplicate Hypium binding: {ac}')
        selected[ac] = {'suite': row['suite'], 'test': row['test'], **hypium_result(row, outcomes)}
    rows = [
        {'requirement_id': ac, 'requirement_sha256': spec['digest'], 'source_file': spec['source_file'],
         **selected.get(ac, {'status': 'NO_BINDING'})}
        for ac, spec in sorted(requirements.items())
    ]
    return {'schema_version': 1, 'plan_status': 'DRAFT', 'device': device,
            'app_hap_sha256': app_hash, **evidence, 'counts': dict(Counter(row['status'] for row in rows)),
            'criteria': rows}


def valid_failure_diagnostic(case: dict) -> bool:
    diagnostic = case['failure_diagnostic']
    if (case['status'] not in {'FAIL', 'BLOCKED', 'ERROR'} or not isinstance(diagnostic, dict)
            or not valid_name(diagnostic.get('stage'))
            or ('code' in diagnostic and not valid_name(diagnostic['code'], STEP))):
        return False
    extra_fields = set(diagnostic) - {'stage', 'code'}
    if not extra_fields:
        return True
    if (extra_fields != {'device_model', 'reference'} or case['status'] != 'BLOCKED'
            or diagnostic['stage'] != 'device_preflight' or not valid_name(case.get('device_capability'))):
        return False
    model, reference = diagnostic['device_model'], diagnostic['reference']
    return (isinstance(model, str) and bool(model.strip()) and isinstance(reference, str)
            and re.fullmatch(r'https://[^/\s]+/\S+', reference) is not None)


def valid_checkpoint_observation(row) -> bool:
    if not isinstance(row, dict) or row.keys() != {'type', 'bounds', 'enabled', 'clickable', 'modal_ancestors'}:
        return False
    kind, bounds, ancestors = row['type'], row['bounds'], row['modal_ancestors']
    if kind is not None and not valid_name(kind, CONTROL_TYPE):
        return False
    if bounds is not None and (
        not isinstance(bounds, list) or len(bounds) != 4
        or not all(type(point) is int and -sys.maxsize - 1 <= point <= sys.maxsize for point in bounds)
        or bounds[0] >= bounds[2] or bounds[1] >= bounds[3]
    ):
        return False
    return (
        all(row[key] is None or type(row[key]) is bool for key in ('enabled', 'clickable'))
        and isinstance(ancestors, list) and len(ancestors) <= 4
        and all(isinstance(ancestor, dict) and ancestor.keys() == {'type', 'index'}
                and valid_name(ancestor['type'], CONTROL_TYPE)
                and type(ancestor['index']) is int and 0 < ancestor['index'] <= sys.maxsize
                for ancestor in ancestors)
    )


def valid_checkpoint_diagnostic(case: dict) -> bool:
    diagnostic = case['checkpoint_diagnostic']
    if (case['status'] not in ('FAIL', 'ERROR') or not isinstance(diagnostic, dict)
            or diagnostic.keys() != {'stage', 'matched', 'missing_ids', 'truncated_ids'}
            or diagnostic['stage'] not in ('readiness_poll', 'post_image_confirmation')):
        return False
    matched, missing, truncated = (diagnostic[key] for key in ('matched', 'missing_ids', 'truncated_ids'))
    if (not isinstance(matched, dict) or not isinstance(missing, list) or not isinstance(truncated, list)
            or not 0 < len(matched) + len(missing) <= 16 or len(truncated) > len(matched)):
        return False
    watched = [*matched, *missing]
    if not all(isinstance(name, str) and 0 < len(name) <= 128 and name.strip()
               for name in [*watched, *truncated]):
        return False
    return (
        len(set(watched)) == len(watched) and len(set(truncated)) == len(truncated)
        and all(isinstance(rows, list) and 0 < len(rows) <= 3 and all(map(valid_checkpoint_observation, rows))
                for rows in matched.values())
        and all(name in matched and len(matched[name]) == 3 for name in truncated)
    )


def load_run(path: Path) -> Run:
    path = path.resolve(strict=True)
    raw = path.read_bytes()
    run = json.loads(raw)
    if not isinstance(run, dict):
        raise ValueError(f'expected runner receipt: {path}')
    planned, cases = run.get('planned_cases'), run.get('cases')
    if not valid_scenario_list(planned) or not isinstance(cases, dict) or cases.keys() - set(planned):
        raise ValueError(f'invalid scenario denominator: {path}')
    if not all(isinstance(case, dict) and isinstance(case.get('status'), str) for case in cases.values()):
        raise ValueError(f'invalid scenario result: {path}')
    for scenario, case in cases.items():
        if 'root_cause' in case:
            cause = case['root_cause']
            if (case['status'] == 'PASS' or not isinstance(cause, dict)
                    or set(cause) != {'category', 'reason'} or cause.get('category') not in CAUSES
                    or not isinstance(cause.get('reason'), str) or not cause['reason'].strip()):
                raise ValueError(f'invalid reported root cause: {scenario}: {path}')
        if 'package_input' in case:
            evidence = case['package_input']
            member = evidence.get('member') if isinstance(evidence, dict) else None
            if (not isinstance(member, str) or set(evidence) != {'member', 'sha256'}
                    or not all(valid_name(part, STEP) for part in member.split('/'))
                    or not valid_name(evidence['sha256'], SHA256)):
                raise ValueError(f'invalid package input receipt: {scenario}: {path}')
        if 'failure_diagnostic' in case and not valid_failure_diagnostic(case):
            raise ValueError(f'invalid failure diagnostic: {scenario}: {path}')
        if 'checkpoint_diagnostic' in case and not valid_checkpoint_diagnostic(case):
            raise ValueError(f'invalid checkpoint diagnostic: {scenario}: {path}')
    validate_steps(path.parent, run)
    if 'fixture_setup' in run:
        setup = run['fixture_setup']
        if (not isinstance(setup, dict) or setup.get('status') not in ('PASS', 'FAIL')
                or (setup['status'] == 'FAIL' and
                    (cases or not isinstance(setup.get('reason'), str) or not setup['reason'].strip()))):
            raise ValueError(f'invalid fixture setup receipt: {path}')
    setups = run.get('case_fixture_setup', {})
    if not isinstance(setups, dict) or setups.keys() - set(planned):
        raise ValueError(f'invalid scenario fixture scope: {path}')
    for scenario, setup in setups.items():
        if (not isinstance(setup, dict) or setup.get('status') not in ('PASS', 'FAIL')
                or (setup['status'] == 'FAIL' and (
                    scenario in cases or not isinstance(setup.get('reason'), str)
                    or not setup['reason'].strip()))):
            raise ValueError(f'invalid scenario fixture setup: {scenario}: {path}')
    return Run(path, sha256(raw).hexdigest(), run)


def admit_runs(paths: list[Path], hap_hash: str, device: str, *, hap: Path | None = None) -> list[Run]:
    runs = [load_run(path) for path in paths]
    verified_inputs: dict[str, str] = {}
    for index, run in enumerate(runs):
        if (run.data.get('hap_sha256'), run.data.get('device')) != (hap_hash, device):
            raise ValueError(f'device or signed package mismatch: {run.path}')
        if hap is not None:
            verify_package_inputs(run, hap, verified_inputs)
        if 'resume_from' in run.data:
            link = run.data['resume_from']
            if not isinstance(link, dict) or not index:
                raise ValueError('resumed receipt requires its original checkpoint first')
            parent = runs[index - 1]
            completed = resume_prefix(parent.data, run.data, parent.data['planned_cases'])
            if (link != {**parent.reference(), 'prior_passes': completed}
                    or run.data['planned_cases'] != parent.data['planned_cases'][len(completed):]):
                raise ValueError('resumed receipt does not match its checkpoint and remaining scenarios')
            if run.data['cases'] and run.data.get('fixture_setup', {}).get('status') != 'PASS':
                raise ValueError('resumed scenarios require a successful fixture recheck')
    if len({run.digest for run in runs}) != len(runs):
        raise ValueError('duplicate runner receipt')
    return runs


def latest_results(runs: list[Run]) -> dict:
    latest = {}
    for run in runs:
        for scenario in run.data['planned_cases']:
            latest[scenario] = (run.data['cases'].get(scenario), run)
    return latest


def draft_from_sealed(plan: dict) -> dict:
    declared = [row for row in plan['criteria'] if isinstance(row, dict) and row.get('scenario') is not None]
    bindings = [{key: row[key] for key in ('requirement_id', 'scenario', 'assertions', 'hypium') if key in row}
                for row in declared]
    bindings.extend({'requirement_id': row['requirement_id'], 'hypium': row['hypium']}
                    for row in plan['criteria'] if isinstance(row, dict) and 'hypium' in row
                    and row.get('scenario') is None)
    bindings.extend({'requirement_id': row['requirement_id'], 'native_host': row['native_host']}
                    for row in plan['criteria'] if isinstance(row, dict) and 'native_host' in row
                    and row.get('scenario') is None)
    draft = {'schema_version': 1, 'bindings': bindings}
    if plan['schema_version'] == 3:
        draft['planned_cases'] = plan.get('planned_cases')
    return draft


def validate_sealed_plan(plan: dict, requirements: dict[str, dict]) -> None:
    version = plan.get('schema_version') if isinstance(plan, dict) else None
    if type(version) is not int or version not in (1, 2, 3) or not isinstance(plan.get('criteria'), list):
        raise ValueError('expected sealed schema-1, schema-2 or schema-3 acceptance plan')
    if seal(requirements, draft_from_sealed(plan), version=version) != plan:
        raise ValueError('acceptance plan is stale or does not cover the current source criteria')


def evaluate_runs(plan: dict, requirements: dict[str, dict], runs: list[Run], hap_hash: str, device: str,
                  hypium_outcomes: dict | None = None, *, host_context: tuple[Path, Path] | None = None) -> dict:
    validate_sealed_plan(plan, requirements)
    if any(len(bound_scenarios(entry)) > 1 for entry in plan['criteria']):
        require_same_run_context(runs)
    latest = latest_results(runs)
    context = (*host_context, hap_hash, device) if host_context else None
    entries = {entry['requirement_id']: entry for entry in plan['criteria']}
    rows = [evaluate_criterion(entry, latest, hypium_outcomes or {}, context,
                               requirement=requirements[entry['requirement_id']], plan_entries=entries,
                               requirements=requirements) for entry in plan['criteria']]
    return {'schema_version': 1, 'device': device, 'hap_sha256': hap_hash, 'criteria': rows,
            'counts': dict(Counter(row['status'] for row in rows))}


def evaluate(plan: dict, requirements: dict[str, dict], runs: list[Path], hap: Path, device: str,
             hypium_run: Path | None = None, signed_test_hap: Path | None = None, *, root: Path | None = None) -> dict:
    hap_hash = hash_package(hap)
    outcomes, evidence = optional_hypium(hypium_run, hap_hash, signed_test_hap, device)
    report = evaluate_runs(plan, requirements, admit_runs(runs, hap_hash, device, hap=hap), hap_hash, device, outcomes,
                           host_context=(root, hap) if root is not None else None)
    if evidence is not None:
        report['hypium_evidence'] = evidence
    return report


def optional_hypium(run: Path | None, hap_hash: str, test_hap: Path | None, device: str):
    if (run is None) != (test_hap is None):
        raise ValueError('Hypium evidence requires both the run and the signed test HAP')
    if run is None:
        return {}, None
    return load_hypium(run, hap_hash, test_hap, device)


def approved_plan(root: Path, path: Path, digest: str) -> bool:
    runtime = Path(__file__).resolve().parents[3]
    for helpers in (runtime / 'bin/scripts/pipeline', runtime.parent / '.migbot/bin/scripts/pipeline'):
        if (helpers / 'marker_contract.py').is_file():
            sys.path.insert(0, str(helpers))
            break
    else:
        raise ValueError('installed plan marker helper is missing')
    from marker_contract import read_marker, validate_marker

    marker = root / PLAN_MARKER
    if not validate_marker(marker, 'i2h-plan', allow_legacy=False, root=root)['valid']:
        return False
    reference = {'path': path.relative_to(root).as_posix(), 'sha256': digest}
    return reference in read_marker(marker)['artifacts']


def require_same_run_context(runs: list[Run]) -> None:
    if len(runs) < 2:
        return
    initial = runs[0].data
    if not all(valid_name(initial.get(key), SHA256) for key in ('runner_sha256', 'fixture_sha256')):
        raise ValueError('combining receipts requires runner_sha256 and fixture_sha256')
    if any(run.data.get(key) != initial.get(key) for run in runs[1:] for key in RUN_CONTEXT):
        raise ValueError('runner or fixture context mismatch')


def behavior_report(plan: dict, requirements: dict[str, dict], runs: list[Run], baseline: Run | None,
                    requested: list[str], hap_hash: str, device: str,
                    hypium_outcomes: dict | None = None, *, host_context: tuple[Path, Path] | None = None) -> dict:
    if requested and (len(set(requested)) != len(requested) or set(requested) != set(runs[-1].data['planned_cases'])):
        raise ValueError('requested recheck scenarios must match the latest runner receipt')
    require_same_run_context(runs)
    acceptance = evaluate_runs(plan, requirements, runs, hap_hash, device, hypium_outcomes, host_context=host_context)
    if plan['schema_version'] == 3:
        scope = plan['planned_cases']
        if baseline is not None and baseline.data['planned_cases'] != scope:
            raise ValueError('baseline scenario list differs from the approved acceptance plan')
        scope_basis = APPROVED_SCOPE
    else:
        baseline = baseline or runs[0]
        inherited = baseline.data['planned_cases']
        bound = set().union(*(bound_scenarios(entry) for entry in plan['criteria']))
        scope = inherited + sorted(bound - set(inherited))
        scope_basis = LEGACY_SCOPE
    scope_set = set(scope)
    for run in runs:
        if set(run.data['planned_cases']) - scope_set:
            raise ValueError(f'runner scenarios exceed the verification scope: {run.path}')
        if any(case['status'] not in CASE_STATUSES for case in run.data['cases'].values()):
            raise ValueError(f'unknown scenario status: {run.path}')
    latest = latest_results(runs)
    rows = []
    for scenario in scope:
        case, run = latest.get(scenario, (None, None))
        row = {'scenario': scenario, 'status': case['status'] if case is not None else 'NOT_RUN'}
        if case is not None and isinstance(case.get('reason'), str):
            row['reason'] = case['reason']
        if case is not None and 'failure_diagnostic' in case:
            row['failure_diagnostic'] = case['failure_diagnostic']
        if case is not None and 'checkpoint_diagnostic' in case:
            row['checkpoint_diagnostic'] = case['checkpoint_diagnostic']
        if case is not None and 'package_input' in case:
            row['package_input'] = case['package_input']
        if case is not None and case['status'] == 'BLOCKED':
            capability = case.get('device_capability')
            if valid_name(capability):
                row['device_capability'] = capability
        if case is not None and case['status'] in {'FAIL', 'ERROR'}:
            recovery = case.get('fixture_recovery')
            if isinstance(recovery, dict) and recovery.get('status') in ('PASS', 'FAIL'):
                row['fixture_recovery'] = {'status': recovery['status']}
                if isinstance(recovery.get('reason'), str):
                    row['fixture_recovery']['reason'] = recovery['reason']
        if case is not None and case['status'] == 'ERROR':
            windows = case.get('focused_windows')
            if isinstance(windows, list) and all(
                isinstance(window, dict) and all(isinstance(window.get(key), str) for key in ('bundle', 'page'))
                for window in windows
            ):
                row['focused_windows'] = [{key: window[key] for key in ('bundle', 'page')} for window in windows]
            timeout = case.get('device_timeout')
            seconds = timeout.get('seconds') if isinstance(timeout, dict) else None
            if type(seconds) in (int, float) and 0 < seconds <= sys.float_info.max and math.isfinite(seconds):
                row['device_timeout'] = {'seconds': seconds}
        if run is not None:
            row['run'] = run.reference()
            setup = run.data.get('case_fixture_setup', {}).get(scenario)
            if setup is not None:
                row['fixture_setup'] = {'status': setup['status']}
                if setup['status'] == 'FAIL':
                    row['fixture_setup']['reason'] = setup['reason']
        cause = classify_failure(case, fixture=row.get('fixture_setup'))
        if cause is not None:
            row['root_cause'] = cause
        if case is not None:
            steps = case.get('passed_steps', [])
            refs = case.get('evidence', {})
            missing = [name for name in steps if not isinstance(refs, dict) or not refs.get(name)]
            row['step_evidence'] = {'contract': run.data.get('evidence_contract', 'legacy'),
                                    'observed_steps': len(steps), 'missing_count': len(missing),
                                    'missing_examples': missing[:PREFLIGHT_EXAMPLES]}
        rows.append(row)
    for criterion in acceptance['criteria']:
        # The approved plan owns assertions. The report preserves identity and
        # outcomes without repeating the full inputs to the evaluator.
        criterion.pop('assertions')
    counts = dict(Counter(row['status'] for row in rows))
    if counts.get('FAIL') or any(row.get('test_status') in {'FAIL', 'ERROR'} for row in acceptance['criteria']):
        status = 'FAIL'
    elif counts.get('PASS') == len(rows) and acceptance['counts'].get('DIRECT_EVIDENCE') == len(requirements):
        status = 'PASS'
    else:
        status = 'INCOMPLETE'
    scope_report = {'basis': scope_basis, 'requested_recheck': requested}
    if baseline is not None:
        scope_report['baseline'] = baseline.reference()
    report = {**acceptance, 'counts': {'criteria': acceptance['counts'], 'scenarios': counts},
            'status': status, 'scenario_total': len(rows), 'criterion_total': len(requirements),
            'scope': scope_report,
            'runner_context': {key: runs[0].data[key] for key in RUN_CONTEXT if key in runs[0].data},
            'runs': [run.reference() for run in runs], 'scenarios': rows}
    report['root_cause_counts'] = dict(Counter(row['root_cause']['category'] for row in rows if 'root_cause' in row))
    setup_runs = [{'run': run.reference(), 'status': setup['status'],
                   **({'reason': setup['reason']} if setup['status'] == 'FAIL' else {})}
                  for run in runs if (setup := run.data.get('fixture_setup')) is not None]
    if setup_runs:
        report['fixture_setup'] = setup_runs
    return report


def build_behavior(root: Path, requirements: dict, name: str | None, hap: Path, device: str,
                   receipt_paths: list[Path], baseline_path: Path | None, requested: list[str],
                   hypium_run: Path | None = None, signed_test_hap: Path | None = None) -> dict:
    canonical_path = (root / DEFAULT_PLAN).resolve()
    plan_path = (root / name).resolve() if name else canonical_path
    if root not in plan_path.parents:
        raise ValueError('acceptance plan must stay inside the project')
    raw_plan = plan_path.read_bytes() if name is not None or plan_path.exists() else None
    plan_digest = sha256(raw_plan).hexdigest() if raw_plan is not None else None
    is_approved = plan_digest is not None and approved_plan(root, plan_path, plan_digest)
    plan = json.loads(raw_plan) if is_approved else seal(requirements, {'schema_version': 1, 'bindings': []})
    require_scenario_scope(plan, configured_scenario_scope(root))
    if plan_path != canonical_path:
        if plan['schema_version'] == 3:
            raise ValueError(f'full scenario scope requires the canonical plan at {DEFAULT_PLAN}')
        if root in canonical_path.parents and canonical_path.is_file():
            canonical_raw = canonical_path.read_bytes()
            if approved_plan(root, canonical_path, sha256(canonical_raw).hexdigest()):
                canonical_plan = json.loads(canonical_raw)
                if isinstance(canonical_plan, dict) and canonical_plan.get('schema_version') == 3:
                    raise ValueError(f'cannot replace the approved scenario scope at {DEFAULT_PLAN}')
    hap_hash = hash_package(hap)
    runs = admit_runs(receipt_paths, hap_hash, device, hap=hap)
    config = read(root / '.migbot/config.json') if (root / '.migbot/config.json').is_file() else {}
    required_contract = config.get('native_scenario_evidence')
    if required_contract not in (None, CONTRACT):
        raise ValueError('unknown configured native scenario evidence contract')
    if required_contract and any(run.data.get('evidence_contract') != required_contract for run in runs):
        raise ValueError('native scenario evidence contract required; regenerate the runner with incremental step binding')
    if plan['schema_version'] != 3 and requested and baseline_path is None and len(runs) == 1:
        raise ValueError('scoped recheck requires the first full runner receipt as baseline')
    baseline = load_run(baseline_path) if baseline_path else None
    outcomes, evidence = optional_hypium(hypium_run, hap_hash, signed_test_hap, device)
    report = behavior_report(plan, requirements, runs, baseline, requested, hap_hash, device, outcomes,
                             host_context=(root, hap))
    if evidence is not None:
        report['hypium_evidence'] = evidence
    plan_status = 'APPROVED' if is_approved else 'UNAPPROVED' if plan_digest else 'MISSING'
    return {**report, 'plan_status': plan_status, 'plan_sha256': plan_digest,
            'scope_protection': scenario_scope_protection(root),
            'plan_path': plan_path.relative_to(root).as_posix(), 'signed_hap': str(hap.resolve())}


def _native_replay_differences(before, after, rows, family):
    missing = object()
    for identity in sorted(before.keys() | after.keys()):
        original, rebuilt = before.get(identity, missing), after.get(identity, missing)
        if original == rebuilt:
            continue
        issue = {'evidence_kind': family}
        row = rows.get(identity)
        if row is None:
            # The archived ID has no authority if it is absent from the rebuilt Plan.
            yield {**issue, 'difference': 'NO_CURRENT_CRITERION'}
            continue
        if rebuilt is missing:
            difference = 'PROOF_NOT_REPRODUCED'
        elif original is missing:
            difference = 'PROOF_ADDED'
        else:
            difference = 'PROOF_CHANGED'
        fields = ('code', 'detail', 'scenario', 'status', 'step', 'layout')
        replayed_issues = [{key: ' '.join(item[key].split())[:512] for key in fields if isinstance(item.get(key), str)}
                           for item in row.get('issues', ()) if isinstance(item.get('code'), str)]
        yield {**issue, 'requirement_id': row['requirement_id'], 'difference': difference,
               'replayed_status': row['status'], 'replayed_issues': replayed_issues}


def replay_behavior(root: Path, report: dict, *, require_pass: bool = True) -> dict:
    if not isinstance(report, dict) or (require_pass and report.get('status') != 'PASS'):
        raise ValueError('functional report is not PASS')
    evidence = report.get('hypium_evidence')
    scope = report['scope']
    baseline = scope.get('baseline')
    rebuilt = build_behavior(
        root, current_requirements(root), report['plan_path'], Path(report['signed_hap']), report['device'],
        [Path(run['path']) for run in report['runs']], Path(baseline['path']) if baseline else None,
        scope['requested_recheck'],
        Path(evidence['run']['path']) if evidence is not None else None,
        Path(evidence['signed_test_hap']) if evidence is not None else None,
    )
    if scope.get('basis') == PREVIOUS_SCOPE and rebuilt['scope']['basis'] == LEGACY_SCOPE:
        rebuilt['scope']['basis'] = PREVIOUS_SCOPE
    # Sidecars remain outside the immutable UI receipt. The behavior report pins
    # their hashes; replay must not silently accept a replaced sidecar or result.
    def native_proofs(value, key):
        return {row['requirement_id']: [(kind, e[key]) for kind in ('evidence', 'issues')
                                      for e in row.get(kind, []) if key in e]
                for row in value.get('criteria', [])
                if any(key in e for kind in ('evidence', 'issues') for e in row.get(kind, []))}
    def host_proofs(value):
        return {row['requirement_id']: row['native_host_evidence'] for row in value['criteria']
                if 'native_host_evidence' in row}
    current = {row['requirement_id']: row for row in rebuilt['criteria']}
    differences = []
    for key in ('native_file', 'native_inspector', 'native_visual'):
        differences.extend(_native_replay_differences(native_proofs(report, key), native_proofs(rebuilt, key),
                                                     current, key))
    differences.extend(_native_replay_differences(host_proofs(report), host_proofs(rebuilt), current, 'native_host'))
    if differences:
        raise BehaviorReplayMismatch(differences)
    return rebuilt


def preflight(root: Path, requirements: dict, draft: Path | None, receipt_paths: list[Path],
              hap: Path | None, device: str | None, hypium_run: Path | None, test_hap: Path | None) -> dict:
    """Summarize the plan and optionally replay supplied evidence without writing."""
    if draft is None:
        path = (root / DEFAULT_PLAN).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError('acceptance plan must stay inside the project')
        raw = path.read_bytes()
        if not approved_plan(root, path, sha256(raw).hexdigest()):
            raise ValueError('expected a current approved acceptance plan or an explicit --draft')
        plan = json.loads(raw)
        validate_sealed_plan(plan, requirements)
    else:
        plan = seal(requirements, read(draft))
    require_scenario_scope(plan, configured_scenario_scope(root))

    configured_scope = plan.get('planned_cases')
    linked_scenarios = set().union(*(bound_scenarios(row) for row in plan['criteria']))
    unlinked_scenarios = [name for name in configured_scope or () if name not in linked_scenarios]
    binding_types = {(True, False): 'uitest', (False, True): 'hypium', (True, True): 'mixed',
                     (False, False): 'unbound'}
    binding_counts = dict.fromkeys(binding_types.values(), 0)
    has_host = any('native_host' in row for row in plan['criteria'])
    if has_host:
        binding_counts['native_host'] = 0
    unbound = []
    for row in plan['criteria']:
        kind = 'native_host' if 'native_host' in row else binding_types[row['scenario'] is not None, 'hypium' in row]
        binding_counts[kind] += 1
        if kind == 'unbound' and len(unbound) < PREFLIGHT_EXAMPLES:
            unbound.append(row['requirement_id'])
    summary = {
        'plan_status': 'APPROVED' if draft is None else 'DRAFT',
        'criterion_total': len(requirements), 'binding_counts': binding_counts,
        'unbound_examples': unbound,
        'scenario_basis': 'planned_cases' if configured_scope is not None else None,
        'scenario_total': len(configured_scope) if configured_scope is not None else None,
        'scenarios_with_assertions': len(linked_scenarios),
        'unlinked_scenario_examples': unlinked_scenarios[:PREFLIGHT_EXAMPLES] if configured_scope is not None else None,
        'evidence': None,
        'scope_protection': scenario_scope_protection(root),
    }
    if not (receipt_paths or hypium_run is not None or test_hap is not None or (has_host and hap is not None)):
        if hap is not None or device is not None:
            raise ValueError('signed HAP and device require runtime receipts')
        return summary
    if hap is None or not device or not device.strip():
        raise ValueError('runtime preflight requires --signed-hap and --device')

    hap_hash = hash_package(hap)
    outcomes, hypium = optional_hypium(hypium_run, hap_hash, test_hap, device)
    runs = admit_runs(receipt_paths, hap_hash, device, hap=hap)
    if runs:
        report = behavior_report(plan, requirements, runs, None, [], hap_hash, device, outcomes, host_context=(root, hap))
        counts = report['counts']
        if configured_scope is None:
            summary.update(scenario_basis=LEGACY_SCOPE, scenario_total=report['scenario_total'])
    else:
        report = evaluate_runs(plan, requirements, [], hap_hash, device, outcomes, host_context=(root, hap))
        counts = {'criteria': report['counts'],
                  'scenarios': {'NOT_RUN': len(configured_scope)} if configured_scope is not None else None}

    examples = []
    for row in report['criteria']:
        if row['status'] != 'UNVERIFIED':
            continue
        issues = [{key: issue[key] for key in ('code', 'step', 'layout', 'scenario', 'status') if key in issue}
                  for issue in row.get('issues', ())[:PREFLIGHT_EXAMPLES]]
        test = {'hypium': row['hypium'], 'test_status': row['test_status']} if 'test_status' in row else {}
        examples.append({'requirement_id': row['requirement_id'], 'issues': issues, **test})
        if len(examples) == PREFLIGHT_EXAMPLES:
            break
    summary['evidence'] = {
        'hap_sha256': hap_hash, 'device': device, 'uitest_receipt_count': len(runs),
        'hypium_receipt_validated': hypium is not None,
        'counts': counts, 'unverified_examples': examples,
    }
    return summary


def write(root: Path, name: str, data: dict) -> None:
    output = (root / name).resolve()
    if root not in output.parents:
        raise ValueError('output path must stay inside the project')
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=output.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        temporary.replace(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, default=Path.cwd())
    modes = parser.add_subparsers(dest='mode', required=True)
    prepare = modes.add_parser('seal')
    prepare.add_argument('--draft', required=True, type=Path)
    modes.add_parser('scope-status', help='Read scope protection activation without requiring Spec or writing')
    activate = modes.add_parser('activate-protection', help='Explicitly adopt a separate approved scope at a phase boundary')
    activate.add_argument('--approved-snapshot', required=True)
    activate.add_argument('--sha256', required=True)
    activate.add_argument('--require-observed-visual', action='store_true',
                          help='Require approved target state predicates for native visual arrival')
    probe = modes.add_parser('preflight', help='Summarize a draft or the current approved Plan without writing')
    probe.add_argument('--draft', type=Path, help='default: inspect the canonical approved acceptance plan')
    probe.add_argument('--run', type=Path, action='append', default=[], help='UITest receipt, oldest first')
    probe.add_argument('--signed-hap', type=Path)
    probe.add_argument('--device')
    probe.add_argument('--hypium-run', type=Path)
    probe.add_argument('--signed-test-hap', type=Path)
    diff = modes.add_parser('compare-draft', help='Compare historical AC bindings against current source AC text')
    diff.add_argument('--previous-project-root', required=True, type=Path)
    diff.add_argument('--previous-draft', required=True, type=Path)
    diff.add_argument('--draft', type=Path, help='current draft for the bound/unbound counts')
    check = modes.add_parser('evaluate')
    hypium = modes.add_parser('evaluate-hypium', help='Preview AC bindings against a native Hypium run')
    hypium.add_argument('--draft', type=Path, required=True)
    hypium.add_argument('--run', type=Path, required=True)
    hypium.add_argument('--signed-hap', type=Path, required=True)
    hypium.add_argument('--signed-test-hap', type=Path, required=True)
    hypium.add_argument('--device', required=True)
    behavior = modes.add_parser('behavior', help='Report first functional Verify or a scoped recheck')
    for command in (check, behavior):
        command.add_argument('--plan', default=None, help=f'default: {DEFAULT_PLAN}')
        command.add_argument('--run', type=Path, action='append', required=True, help='receipt, oldest first')
        command.add_argument('--signed-hap', type=Path, required=True)
        command.add_argument('--device', required=True)
        command.add_argument('--hypium-run', type=Path, help='native Hypium receipt for logic bindings')
        command.add_argument('--signed-test-hap', type=Path, help='signed test package for the Hypium receipt')
    check.add_argument('--out', default='spec/verify/check5/acceptance-evidence.json')
    check.add_argument('--draft', type=Path, help='Preview unapproved bindings without writing Plan or Verify reports')
    behavior.add_argument('--baseline', type=Path, help='previous receipt providing the legacy scenario list')
    behavior.add_argument('--case', action='append', default=[], help='scenario planned in the latest recheck')
    args = parser.parse_args()
    try:
        root = args.project_root.resolve(strict=True)
        if args.mode == 'scope-status':
            print(json.dumps(scenario_scope_protection(root), ensure_ascii=False))
            return 0
        requirements = current_requirements(root)
        if args.mode == 'activate-protection':
            summary = activate_protection(root, args.approved_snapshot, args.sha256, requirements,
                                          require_observed_visual=args.require_observed_visual)
        elif args.mode == 'seal':
            plan = seal(requirements, read(args.draft))
            require_scenario_scope(plan, configured_scenario_scope(root))
            write(root, DEFAULT_PLAN, plan)
            summary = {'criteria': len(requirements),
                       'planned': sum(row['scenario'] is not None or 'hypium' in row or 'native_host' in row
                                      for row in plan['criteria']),
                       'scope_protection': scenario_scope_protection(root)}
            if 'planned_cases' in plan:
                summary['scenario_total'] = len(plan['planned_cases'])
        elif args.mode == 'compare-draft':
            historical = current_requirements(args.previous_project_root.resolve(strict=True))
            previous_raw = args.previous_draft.read_bytes()
            current_raw = args.draft.read_bytes() if args.draft else None
            report = compare_draft(historical, requirements, json.loads(previous_raw),
                                   json.loads(current_raw) if current_raw is not None else None)
            report['previous_draft_sha256'] = sha256(previous_raw).hexdigest()
            report['current_draft_sha256'] = sha256(current_raw).hexdigest() if current_raw is not None else None
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        elif args.mode == 'preflight':
            summary = preflight(root, requirements, args.draft, args.run, args.signed_hap, args.device,
                                args.hypium_run, args.signed_test_hap)
        elif args.mode == 'evaluate-hypium':
            report = evaluate_hypium(requirements, read(args.draft), args.run,
                                     args.signed_hap, args.signed_test_hap, args.device)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        elif args.mode == 'evaluate':
            if args.draft is not None:
                if args.plan is not None:
                    raise ValueError('--draft and --plan cannot be combined')
                draft = read(args.draft)
                plan = seal(requirements, draft)
                report = evaluate(plan, requirements, args.run, args.signed_hap, args.device,
                                  args.hypium_run, args.signed_test_hap, root=root)
                print(json.dumps({**report, 'plan_status': 'DRAFT'}, ensure_ascii=False, indent=2))
                return 0
            plan_path = (root / (args.plan or DEFAULT_PLAN)).resolve(strict=True)
            if root not in plan_path.parents:
                raise ValueError('acceptance plan must stay inside the project')
            if (root / args.out).resolve() == plan_path:
                raise ValueError('report path cannot overwrite the acceptance plan')
            raw_plan = plan_path.read_bytes()
            if args.hypium_run is not None or args.signed_test_hap is not None:
                raise ValueError('use evaluate --draft or behavior for mixed Hypium evidence')
            report = evaluate(json.loads(raw_plan), requirements, args.run, args.signed_hap, args.device, root=root)
            host_refs = [row['native_host']['path'] for row in report['criteria'] if 'native_host' in row]
            if any((root / args.out).resolve().is_relative_to((root / name).parent) for name in host_refs):
                raise ValueError('report path cannot overwrite native host inputs')
            write(root, args.out, {**report, 'plan_sha256': sha256(raw_plan).hexdigest()})
            summary = report['counts']
        else:
            report = build_behavior(root, requirements, args.plan, args.signed_hap, args.device,
                                    args.run, args.baseline, args.case, args.hypium_run, args.signed_test_hap)
            output = root / BEHAVIOR_REPORT
            inputs = [Path(run['path']) for run in report['runs']]
            if baseline := report['scope'].get('baseline'):
                inputs.append(Path(baseline['path']))
            inputs.extend((root / report['plan_path'], Path(report['signed_hap'])))
            if evidence := report.get('hypium_evidence'):
                receipt_path = Path(evidence['run']['path'])
                inputs.extend((receipt_path, receipt_path.with_name('hypium.log').resolve(),
                               Path(evidence['signed_test_hap'])))
            if output.resolve() != output or output in inputs:
                raise ValueError('report path cannot overwrite an input')
            write(root, BEHAVIOR_REPORT, report)
            summary = {key: report[key] for key in ('status', 'criterion_total', 'scenario_total', 'counts', 'plan_status')}
            summary['scope_basis'] = report['scope']['basis']
            summary['scope_protection'] = report['scope_protection']
            summary['root_cause_counts'] = report['root_cause_counts']
            summary['report_sha256'] = sha256(output.read_bytes()).hexdigest()
        print(json.dumps(summary, ensure_ascii=False))
        return int(args.mode == 'behavior' and summary['status'] != 'PASS')
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(2, f'acceptance plan: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
