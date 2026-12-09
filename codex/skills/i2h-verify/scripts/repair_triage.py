#!/usr/bin/env python3
"""Report-only repair triage for i2h verification findings.

The script projects existing findings onto the current plan.  It never edits
the acceptance result or writes a repair queue, so a missing owner cannot
silently shrink verification scope.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from hashlib import sha256
import importlib
import json
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from typing import Any
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'i2h-plan/scripts'))
from native_scenario_evidence import classify_failure


SCHEMA_VERSION = 1
EXECUTE = Path(__file__).resolve().parents[2] / 'i2h-execute/scripts'
REPAIR_ROUTES = {
    'PRODUCT_FAIL': 'application_owner', 'RUNNER_DEFECT': 'runner_owner',
    'FIXTURE_DEFECT': 'fixture_owner', 'EVIDENCE_STALE': 'evidence_producer',
    'ENVIRONMENT_BLOCKED': 'environment_recovery', 'EVIDENCE_GAP': 'evidence_producer',
    'UNDETERMINED': 'read_only_triage',
}


def _load(path: Path) -> tuple[Any, str, bytes]:
    raw = path.read_bytes()
    return json.loads(raw), sha256(raw).hexdigest(), raw


def _rows(value: Any, label: str) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        plan_items = value.get("plan_items")
        if isinstance(plan_items, dict):
            return [
                {**item, "id": ident}
                for ident, item in plan_items.items()
                if isinstance(item, dict)
            ]
        for key in ("findings", "issues", "comparisons", "checks"):
            rows = value.get(key)
            if isinstance(rows, list):
                return [item for item in rows if isinstance(item, dict)]
    raise ValueError(f"{label} must be a list or an object containing findings")


def _index(rows, key):
    if not isinstance(rows, list):
        raise ValueError(f"expected a list keyed by {key}")
    result = {}
    for row in rows:
        ident = row.get(key) if isinstance(row, dict) else None
        if not isinstance(ident, str) or not ident or ident in result:
            raise ValueError(f"invalid or repeated {key}")
        result[ident] = row
    return result


def _check_plan_digest(expected, actual, label):
    if not isinstance(expected, str) or expected.removeprefix("sha256:") != actual:
        raise ValueError(f"{label} does not match the report digest")


@contextmanager
def _execute_visual():
    expected = EXECUTE / 'lib/ios_stage1_visual_gate.py'
    for name, path in (('lib', EXECUTE / 'lib/__init__.py'),
                       ('host_build_checkpoint', EXECUTE / 'host_build_checkpoint.py')):
        loaded = sys.modules.get(name)
        if loaded is not None and Path(getattr(loaded, '__file__', '') or '').resolve() != path:
            raise ValueError(f'{name} belongs to another visual replay installation')
    original_path = sys.path[:]
    sys.path.insert(0, str(EXECUTE))
    try:
        module = importlib.import_module('lib.ios_stage1_visual_gate')
        if Path(module.__file__).resolve() != expected:
            raise ValueError('visual replay helper belongs to another installation')
        # The replay also imports host checkpoint helpers while reading receipts.
        yield module
    finally:
        sys.path[:] = original_path


def _assembled_visual(report):
    return (isinstance(report, dict) and report.get('schema_version') == 2
            and report.get('status') in ('ASSEMBLED', 'BLOCKED')
            and {'pairs', 'scope_sha256', 'assembly_gaps'} <= report.keys())


def _visual_assessment(report):
    return isinstance(report, dict) and report.get('policy_gate') == 'execute.stage1-visual'


def _is_behavior_report(report):
    return isinstance(report, dict) and {'criteria', 'scenarios', 'plan_sha256'} <= report.keys()


def _spec_project(path):
    return next((parent.parent for parent in path.resolve().parents if parent.name == 'spec'), None) if path else None


def _behavior_plan_path(root, report):
    name = Path(report['plan_path'])
    path = (root / name).resolve(strict=True)
    if name.is_absolute() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError('behavior report must reference its approved Plan inside the project')
    return path


def _behavior_inputs(report):
    paths = [Path(report['signed_hap']), *(Path(run['path']) for run in report['runs'])]
    if baseline := report['scope'].get('baseline'):
        paths.append(Path(baseline['path']))
    if hypium := report.get('hypium_evidence'):
        run = Path(hypium['run']['path'])
        paths.extend((run, run.with_name('hypium.log'), Path(hypium['signed_test_hap'])))
    return paths


def _check_output(destination, *sources):
    for source in (path for path in sources if path is not None):
        if source.resolve() == destination.resolve() or (destination.exists() and source.samefile(destination)):
            raise ValueError('output must be separate from the input evidence')


def _output_state(destination):
    try:
        info = destination.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('output must be a new file or a regular triage report without links')
    try:
        current, digest, _ = _load(destination)
    except (UnicodeError, ValueError) as exc:
        raise ValueError('output would replace a file other than a triage report') from exc
    if (not isinstance(current, dict) or type(current.get('schema_version')) is not int
            or current['schema_version'] != SCHEMA_VERSION or current.get('status') != 'triaged'
            or current.get('report_only') is not True or current.get('acceptance') != 'unchanged'
            or not isinstance(current.get('findings'), list) or not isinstance(current.get('counts'), dict)
            or set(current['counts']) != {'P0', 'P1', 'P2'}):
        raise ValueError('output would replace a file other than a triage report')
    return (info.st_dev, info.st_ino, digest)


def _comparison_source(assessment_path, explicit_path, digest):
    names = ('comparison-report.json', 'visual-report.json')
    candidates = [explicit_path] if explicit_path else [assessment_path.with_name(name) for name in names]
    for candidate in candidates:
        if candidate.is_file():
            raw = candidate.read_bytes()
            if sha256(raw).hexdigest() == digest:
                return candidate, json.loads(raw), raw
    raise ValueError('assessment requires its original comparison report with matching SHA-256')


def _comparison_issue(pair, scope):
    verdict = pair['verdict']
    if verdict in ('BLOCKED', 'NOT_RUN') or (verdict == 'FAIL' and pair.get('arrival_failure')):
        return None
    if 'arrival_mode' in scope and pair.get('arrival_mode') != scope['arrival_mode']:
        return 'arrival mode does not match approved scope'
    if 'comparisons' not in scope:
        return None
    try:
        with _execute_visual() as gate:
            frames, _ = gate.comparison_frames(scope, pair)
            if 'viewport_failure' in pair:
                if (pair.get('arrival_mode'), verdict, pair.get('severity')) != ('formal', 'FAIL', 'normal'):
                    return 'viewport-only verdict requires a formal FAIL'
            else:
                gate.check_comparison_rollup(verdict, (row['verdict'] for row in frames.values()))
    except (KeyError, TypeError, ValueError) as exc:
        return str(exc)
    return None


def _visual_report(report, plan, plan_digest, assessed=None):
    pairs = _index(report["pairs"], "pair_id")
    replayed = _index(assessed['pairs'], 'pair_id') if assessed is not None else {}
    tasks = []
    scope_pairs = {}
    if plan is not None:
        _check_plan_digest(report["scope_sha256"], plan_digest, "visual scope")
        scope_pairs = _index(plan.get("pairs"), "pair_id")
        units = _index(plan.get("units"), "unit_id")
        if pairs.keys() - scope_pairs.keys():
            raise ValueError("visual report refers to a pair outside its scope")
        by_id = {ident: {"id": ident, "pair_ids": []} for ident in units}
        for ident, pair in scope_pairs.items():
            related = pair.get("implementation_units")
            if not isinstance(related, list) or not related or any(
                not isinstance(x, str) or x not in units for x in related
            ):
                raise ValueError(f"invalid implementation units for {ident}")
            for unit_id in related:
                by_id[unit_id]["pair_ids"].append(ident)
        tasks = list(by_id.values())
    findings = []
    for ident in scope_pairs or pairs:
        pair = pairs.get(ident, {"pair_id": ident, "verdict": "NOT_RUN"})
        scope = scope_pairs.get(ident, {})
        status = pair.get('verdict')
        native = replayed.get(ident)
        if native is not None:
            status = native['verdict']
        if status not in ("PASS", "FAIL", "NOT_RUN", "BLOCKED"):
            raise ValueError(f"unknown visual verdict for {ident}")
        issue = _comparison_issue(pair, scope) if scope and native is None else None
        if status == 'PASS' and plan is None and _assembled_visual(report):
            issue = 'approved visual scope is required to evaluate the reported PASS'
        if issue:
            status = 'NOT_RUN'
        if status != "PASS":
            finding = {**pair, 'id': ident, 'status': status, 'verdict': status, 'finding_kind': 'visual_pair',
                       **{key: scope[key] for key in ('page_id', 'state_id') if key in scope}}
            finding.pop('visual_replay', None)
            if status != pair.get('verdict'):
                finding['reported_verdict'] = pair.get('verdict')
                finding.pop('severity', None)
            if native is not None:
                finding['visual_replay'] = native
                if 'reason' in native:
                    finding['reason'] = native['reason']
            if issue:
                finding['reason'] = issue
            findings.append(finding)
    return findings, tasks


def _behavior_report(report, plan, plan_digest, requirements=None):
    criteria = _index(report["criteria"], "requirement_id")
    scenarios = _index(report["scenarios"], "scenario")
    tasks = []
    if plan is not None:
        _check_plan_digest(report["plan_sha256"], plan_digest, "acceptance plan")
        approved = _index(plan.get("criteria"), "requirement_id")
        allowed = plan.get("planned_cases", [])
        if (criteria.keys() != approved.keys()
                or not isinstance(allowed, list) or (plan.get("schema_version") == 3 and list(scenarios) != allowed)
                or any(row.get("criterion_sha256") != approved[key].get("criterion_sha256")
                       for key, row in criteria.items())):
            raise ValueError("behavior rows do not match their approved criteria and scenarios")
        tasks = [{"id": ident, "ac_id": ident} for ident in approved]
        tasks.extend({"id": f"scenario:{name}", "scenario": name} for name in allowed)
    findings = []
    for ident, criterion in criteria.items():
        status = criterion.get("status")
        if status not in ("DIRECT_EVIDENCE", "NO_BINDING", "UNVERIFIED"):
            raise ValueError(f"unknown behavior criterion status for {ident}")
        if status != "DIRECT_EVIDENCE":
            finding = {**criterion, "id": ident, "ac_id": ident, "finding_kind": "behavior_criterion"}
            if requirements is not None:
                requirement = requirements[ident]
                if (requirement['digest'], requirement['source_file']) != (
                    criterion['requirement_sha256'], criterion['source_file'],
                ):
                    raise ValueError(f'current source requirement changed during behavior replay: {ident}')
                finding['requirement'] = {
                    key: requirement[key] for key in ('feature_id', 'statement', 'continuation')
                }
            findings.append(finding)
    for name, scenario in scenarios.items():
        status = scenario.get("status")
        if status not in ("PASS", "FAIL", "NOT_RUN", "BLOCKED", "DEFERRED", "ERROR", "SKIP"):
            raise ValueError(f"unknown behavior scenario status for {name}")
        if status != "PASS":
            findings.append({**scenario, "id": f"scenario:{name}", "finding_kind": "behavior_scenario"})
    return findings, tasks


def _report_inputs(report, plan, plan_digest, *, assessed=None, requirements=None):
    if isinstance(report, dict):
        if {"pairs", "scope_sha256"} <= report.keys():
            return _visual_report(report, plan, plan_digest, assessed)
        if _is_behavior_report(report):
            return _behavior_report(report, plan, plan_digest, requirements)
    return _rows(report, "findings"), _rows(plan, "plan") if plan is not None else []


def repair_priority(finding: dict[str, Any]) -> str:
    category = str(finding.get("category", "")).lower()
    rule = str(finding.get("rule", "")).upper()
    severity = str(finding.get("severity", "")).lower()
    if severity in {"blocking", "critical"} or category in {
        "crash", "startup_failure", "control_missing", "missing_control",
        "application_error_dialog",
    } or rule in {"CRASH", "UI.CRASH", "UI.STARTUP_FAILURE", "UI.MISSING_REQUIRED_CONTROL"}:
        return "P0"
    if category in {"content_mismatch", "state_mismatch", "route_mismatch", "persistence"}:
        return "P1"
    if category in {"color_mismatch", "style_mismatch", "config_difference"}:
        return "P2"
    if category == "layout_mismatch" and severity in {"low", "minor"}:
        return "P2"
    return "P1"


def _ids(finding: dict[str, Any], *names: str) -> set[str]:
    result: set[str] = set()
    for name in names:
        value = finding.get(name)
        if isinstance(value, str) and value:
            result.add(value)
        elif isinstance(value, list):
            result.update(item for item in value if isinstance(item, str) and item)
    return result


def _visual_issues(pair, frames):
    """Project independently replayed observations onto owners and recheck actions."""
    issues = []
    for frame in frames:
        name = frame.get('comparison_id')
        appearance = frame.get('appearance', {})
        check_items = frame.get('items', ())
        typed = [row for row in check_items if row['rule'] in (
            'appearance', 'visual_standard', 'form_frame', 'form_outline', 'control_frame', 'approved_surface')]
        for row in typed:
            disposition = row['disposition']
            if disposition not in {'FAIL', 'UNRESOLVED'}:
                continue
            need_evidence = disposition == 'UNRESOLVED'
            issues.append({'comparison_id': name, 'kind': 'visual_check_item', 'item': row,
                           'category': 'EVIDENCE_GAP' if need_evidence else 'PRODUCT_FAIL',
                           'action': 'capture',
                           'when': 'after_evidence_recovery' if need_evidence else 'after_application_change'})
        if appearance.get('verdict') == 'FAIL' and not any(row['rule'] == 'appearance' for row in typed):
            issues.append({'comparison_id': name, 'kind': 'appearance_difference', 'category': 'PRODUCT_FAIL',
                           'action': 'capture', 'when': 'after_application_change'})
        relationship = frame.get('relationship', {})
        evidence = relationship.get('repair_evidence', {})
        alignment = relationship.get('check3_alignment', {})
        undetermined = []
        for item in alignment.get('measurements', []):
            if item['status'] == 'UNRESOLVED':
                undetermined.extend(alignment['original_findings'][index] for index in item['original_indices'])
                issues.append({'comparison_id': name, 'kind': 'unverified_geometry', 'category': 'EVIDENCE_GAP',
                               'geometry': item, 'action': 'replay_relationship', 'when': 'after_geometry_evidence'})
        for measurement in evidence.get('measurements', ()):
            if measurement in undetermined:
                continue
            issues.append({'comparison_id': name, 'kind': 'measured_relationship', 'category': 'PRODUCT_FAIL',
                           'measurement': measurement, 'action': 'capture', 'when': 'after_application_change'})
        for index, anchor in enumerate(evidence.get('unresolved', ())):
            witness = evidence.get('locator_witnesses', {}).get(index)
            if witness is not None:
                issues.append({'comparison_id': name, 'kind': 'confirmed_locator_gap', 'category': 'RUNNER_DEFECT',
                               'anchor': anchor, 'witness': witness,
                               'action': 'replay_relationship', 'when': 'after_matching_rule_change'})
            else:
                issues.append({'comparison_id': name, 'kind': 'unresolved_anchor', 'category': 'UNDETERMINED',
                               'anchor': anchor, 'action': 'replay_relationship', 'when': 'after_identity_evidence'})
        for gap in (*evidence.get('geometry_gaps', ()), *evidence.get('unnamed_button_gaps', ())):
            issues.append({'comparison_id': name, 'kind': 'unverified_geometry', 'category': 'UNDETERMINED',
                           'geometry': gap, 'action': 'replay_relationship', 'when': 'after_geometry_evidence'})
        if relationship.get('verdict') == 'UNRESOLVED' and evidence.get('matched_anchors') == 0 and not evidence.get('unresolved'):
            issues.append({'comparison_id': name, 'kind': 'no_replayable_anchors', 'category': 'UNDETERMINED',
                           'action': 'replay_relationship', 'when': 'after_identity_evidence'})
        visual_standard = frame.get('visual_standard', {})
        if calendar := visual_standard.get('calendar_equivalence'):
            visual_standard = {**visual_standard, 'calendar_default': calendar['status']}
        if calibration := visual_standard.get('tab_material_calibration'):
            visual_standard = {**visual_standard, 'tab_backdrop_contrast': calibration['status']}
        for feature in (() if typed else ('status_bar', 'icons', 'tab_material', 'calendar_default', 'tab_backdrop_contrast')):
            if visual_standard.get(feature) == 'FAIL':
                issues.append({'comparison_id': name, 'kind': feature + '_standard_difference',
                               'category': 'PRODUCT_FAIL', 'action': 'capture', 'when': 'after_application_change'})
            elif visual_standard.get(feature) == 'UNRESOLVED':
                issues.append({'comparison_id': name, 'kind': feature + '_standard_evidence',
                               'category': 'EVIDENCE_GAP', 'action': 'capture', 'when': 'after_evidence_recovery'})

    for measurement in pair.get('viewport_findings', ()):
        issues.append({'comparison_id': measurement['comparison_id'], 'kind': 'viewport_difference',
                       'category': 'PRODUCT_FAIL', 'measurement': measurement,
                       'action': 'capture', 'when': 'after_application_change'})
    if pair['verdict'] in {'NOT_RUN', 'BLOCKED'}:
        issues.append({'kind': 'current_evidence_required', 'category': 'EVIDENCE_GAP',
                       'reason': pair.get('reason'), 'action': 'capture', 'when': 'after_evidence_recovery'})
    elif not issues and pair['verdict'] == 'FAIL':
        issues.append({'kind': 'arrival_or_comparison_unresolved', 'category': 'UNDETERMINED',
                       'reason': pair.get('reason'), 'action': 'capture', 'when': 'after_cause_review'})
    for index, issue in enumerate(issues, 1):
        issue['id'] = f"{pair['pair_id']}:{index}"
        issue['repair_route'] = REPAIR_ROUTES[issue['category']]
    return issues


def _visual_recheck(assessed, findings):
    groups = {}
    rechecks = {}
    for finding in findings:
        if 'visual_issues' not in finding:
            continue
        pair_id = finding['id']
        owners = finding['impact']['associated_plan_items']
        for issue in finding['visual_issues']:
            name = issue.get('comparison_id')
            action, when = issue['action'], issue['when']
            rechecks.setdefault((pair_id, name, action, when), []).append(issue['id'])
            measurement = issue.get('measurement', {})
            delta = measurement.get('delta')
            if (issue['kind'] == 'measured_relationship' and finding['impact']['scope'] == 'associated'
                    and len(owners) == 1 and type(delta) in (int, float)):
                key = (owners[0], measurement['code'], measurement.get('axis'), delta)
                member = {'issue_id': issue['id'], 'pair_id': pair_id, 'comparison_id': name}
                groups.setdefault(key, []).append(member)

    installations = {(row['hap_sha256'], row['device_id']) for row in assessed['pairs']
                     if row.get('hap_sha256') and row.get('device_id')}
    binding = {}
    if assessed.get('same_installation') and len(installations) == 1:
        hap, device = next(iter(installations))
        binding = {'hap_sha256': hap, 'device_id': device}
    return {
        'scope_sha256': assessed.get('scope_sha256'),
        'comparison_report_sha256': assessed.get('report_sha256'),
        'installation': binding or None,
        'same_installation_required_for_partial_capture': True,
        'required_pairs': assessed.get('required_pairs'),
        'passed_pairs': assessed.get('passed_pairs'),
        'actions': [{'pair_id': pair_id, 'comparison_id': name, 'action': action, 'when': when, 'issue_ids': ids}
                    for (pair_id, name, action, when), ids in rechecks.items()],
        'repair_candidates': [
            {'basis': 'same_measurement_and_approved_owner', 'owner': owner, 'rule': rule,
             'axis': axis, 'delta': delta, 'members': members}
            for (owner, rule, axis, delta), members in groups.items() if len(members) > 1
        ],
    }


def visual_repair_tasks(result, scope, comparison, scope_path, comparison_path, comparison_sha256, *,
                        alignment=None, assessed=None):
    """Use confirmed measured differences to prepare restricted owner work."""
    units = {unit['unit_id']: unit for unit in scope['units']}
    comparisons = {frame['comparison_id']: frame for pair in comparison['pairs']
                   for frame in pair.get('comparisons', [])}
    groups = {}
    unresolved = []
    if alignment:
        observations = {(row['comparison_id'], row['obligation_id']): row
                        for pair in assessed['pairs'] for row in pair.get('alignment_observations', [])}
        for obligation in alignment['tasks']:
            if obligation['kind'] != 'tab_surface':
                continue
            members = []
            for binding in obligation['comparison_bindings']:
                ident = binding['comparison_id']
                observed = observations.get((ident, obligation['id']),
                                            {'status': 'UNRESOLVED', 'reason': 'waiting for a bound capture'})
                if observed['status'] != 'PASS':
                    members.append({'comparison_id': ident, 'pair_id': binding['pair_id'],
                                    'originals': comparisons.get(ident, {}), 'observation': observed})
            if members:
                owner = obligation['owner_unit']
                mechanism = obligation['method']
                groups[(owner, mechanism)] = {
                    'status': 'READY' if any(m['observation']['status'] == 'FAIL' for m in members)
                    else 'NEEDS_EVIDENCE',
                    'cause': {'owner': owner, 'action': 'render', 'mechanism': mechanism},
                    'basis_sha256': comparison_sha256, 'scope': str(scope_path),
                    'evidence': {'path': str(comparison_path), 'sha256': comparison_sha256},
                    'write_scope': [obligation['output']['file']], 'recheck': 'current_hap_strict_comparisons',
                    'alignment_plan': assessed['alignment_plan'], 'obligation_id': obligation['id'],
                    'members': members,
                }
    for finding in result['findings']:
        owners = finding['impact']['associated_plan_items']
        for issue in finding.get('visual_issues', []):
            measurement = issue.get('measurement', {})
            ident = issue.get('comparison_id')
            frame = comparisons.get(ident)
            file = units[owners[0]].get('output', {}).get('file') if len(owners) == 1 and owners[0] in units else None
            if not (file and frame and issue['kind'] in {'measured_relationship', 'viewport_difference'}
                    and isinstance(measurement.get('code'), str)):
                unresolved.append({'issue_id': issue['id'], 'pair_id': finding['id'],
                                   'comparison_id': ident, 'action': issue['action'], 'when': issue['when']})
                continue
            mechanism = f"{measurement['code']}.{measurement.get('axis') or 'geometry'}"
            key = (owners[0], mechanism)
            task = groups.setdefault(key, {
                'status': 'READY', 'cause': {'owner': owners[0], 'action': 'render', 'mechanism': mechanism},
                'basis_sha256': comparison_sha256, 'scope': str(scope_path),
                'evidence': {'path': str(comparison_path), 'sha256': comparison_sha256},
                'write_scope': [file], 'recheck': 'current_hap_strict_comparisons', 'members': [],
            })
            task['members'].append({'issue_id': issue['id'], 'pair_id': finding['id'], 'comparison_id': ident,
                                    'originals': {key: frame[key] for key in (
                                        'ios_png_sha256', 'ios_ui_json_sha256', 'harmony_png', 'harmony_xml',
                                        'appearance_report', 'relationship_report',
                                    ) if key in frame}})
    tasks = sorted(groups.values(), key=lambda group: ('obligation_id' not in group,
                                                        -len(group['members']), group['cause']['owner']))
    for task in tasks:
        task['pair_ids'] = sorted({member['pair_id'] for member in task['members']})
        task['comparison_ids'] = sorted({member['comparison_id'] for member in task['members']})
        cause = task['cause']
        # Same serialization as the dispatch history.
        body = json.dumps(cause, ensure_ascii=False, sort_keys=True, indent=2) + '\n'
        task['budget_key'] = sha256(body.encode()).hexdigest()
    return {'tasks': tasks, 'needs_cause_or_evidence': unresolved}


def triage(findings: list[dict[str, Any]], plan: list[dict[str, Any]] | None = None, *,
           assessed=None, comparison_details=None) -> dict[str, Any]:
    plan = plan or []
    replayed = _index(assessed['pairs'], 'pair_id') if assessed is not None else {}
    plan_rows = []
    for row in plan:
        ident = row.get("id") or row.get("item_id") or row.get("task_id")
        if not isinstance(ident, str) or not ident:
            continue
        plan_rows.append({**row, "id": ident})

    enriched = []
    for index, original in enumerate(findings, 1):
        finding = dict(original)
        finding.pop('comparison_details', None)
        finding.pop('visual_issues', None)
        finding_id = str(finding.get("id") or finding.get("finding_id") or f"finding-{index:04d}")
        finding["id"] = finding_id
        finding["repair_priority"] = repair_priority(finding)
        native = replayed.get(finding_id)
        if finding.get('finding_kind') == 'visual_pair' and native:
            details = (comparison_details or {}).get(finding_id, [])
            issues = _visual_issues(native, details)
            finding['visual_issues'] = issues
            if details:
                summary = []
                for detail in details:
                    frame = dict(detail)
                    if 'relationship' in frame:
                        frame['relationship'] = dict(frame['relationship'])
                        frame['relationship'].pop('repair_evidence', None)
                    summary.append(frame)
                finding['comparison_details'] = summary
            categories = {issue['category'] for issue in issues}
            category = next(iter(categories)) if len(categories) == 1 else 'UNDETERMINED'
            cause = {'category': category,
                     'basis': 'replayed_visual_issues' if len(categories) == 1 else 'multiple_visual_causes',
                     'recovery': 'Follow the individual visual issue actions and recheck the approved state.'}
        elif (finding.get("finding_kind"), finding.get("status")) in {
            ("behavior_criterion", "NO_BINDING"), ("behavior_scenario", "NOT_RUN"), ("visual_pair", "NOT_RUN"),
        }:
            cause = {"category": "EVIDENCE_GAP", "basis": "reported_evidence_missing",
                     "recovery": "Collect the missing evidence in the approved scope and replay the same requirement."}
        else:
            cause = classify_failure(finding, fixture=finding.get('fixture_setup'))
        if cause is not None:
            finding['root_cause'] = cause
            finding['repair_route'] = REPAIR_ROUTES[cause['category']]
        owner = finding.get("owner") or finding.get("owner_task") or finding.get("owner_stage")
        page_ids = _ids(finding, "page_id", "page_ids")
        feature_ids = _ids(finding, "feature_id", "feature_ids", "ac_id", "ac_ids")
        pair_ids = _ids(finding, "pair_id")
        scenario = finding.get("scenario") if finding.get("finding_kind") == "behavior_scenario" else None
        associated = []
        for task in plan_rows:
            task_owner = task.get("owner") or task.get("owner_stage")
            task_pages = _ids(task, "page_id", "page_ids")
            task_features = _ids(task, "feature_id", "feature_ids", "ac_id", "ac_ids")
            if ((owner and owner == task_owner) or page_ids & task_pages or feature_ids & task_features
                    or pair_ids & _ids(task, "pair_ids") or (scenario and scenario == task.get("scenario"))):
                associated.append(task["id"])
        if associated:
            scope = "associated"
            reason = "matched plan identity"
        else:
            scope = "full_ui"
            reason = "unknown ownership or missing stable scope; expand recheck"
            associated = [task["id"] for task in plan_rows]
        finding["impact"] = {
            "scope": scope,
            "reason": reason,
            "associated_plan_items": sorted(set(associated)),
            "acceptance_changed": False,
        }
        enriched.append(finding)

    enriched.sort(key=lambda item: (item["repair_priority"], item["id"]))
    counts = {level: sum(item["repair_priority"] == level for item in enriched) for level in ("P0", "P1", "P2")}
    result = {
        "schema_version": SCHEMA_VERSION,
        "status": "triaged",
        "report_only": True,
        "acceptance": "unchanged",
        "counts": counts,
        "findings": enriched,
    }
    if assessed is not None and comparison_details is not None:
        result['visual_recheck'] = _visual_recheck(assessed, enriched)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--findings", required=True, type=Path, help="Verify JSON report, visual assessment or findings array")
    parser.add_argument("--plan", type=Path, help="Optional compatible visual scope, acceptance plan or plan item list")
    parser.add_argument('--comparison-report', type=Path, help='Original comparison report for a visual assessment')
    parser.add_argument('--project-root', type=Path, help='Project for read-only visual or behavior replay')
    parser.add_argument("--output-json", required=True)
    args = parser.parse_args(argv)
    destination = Path(args.output_json)
    stage = None
    try:
        report, report_digest, report_bytes = _load(args.findings)
        assessment = report if _visual_assessment(report) else None
        behavior = _is_behavior_report(report)
        plan_path = args.plan
        comparison_path = None
        behavior_root = linked_plan = None
        if assessment is not None:
            plan_path = plan_path or args.findings.with_name('scope.json')
            comparison_path, report, report_bytes = _comparison_source(
                args.findings, args.comparison_report, assessment.get('report_sha256'))
        elif args.comparison_report is not None:
            raise ValueError('--comparison-report requires a formal visual assessment')

        if behavior:
            behavior_root = args.project_root or _spec_project(args.findings) or _spec_project(plan_path)
            if behavior_root is not None:
                behavior_root = behavior_root.resolve(strict=True)
                linked_plan = _behavior_plan_path(behavior_root, report)
                plan_path = plan_path or linked_plan

        _check_output(destination, args.findings, plan_path, comparison_path, linked_plan)
        output_state = _output_state(destination)
        raw_plan, plan_digest, plan_bytes = _load(plan_path) if plan_path is not None else (None, None, None)
        assessed = None
        alignment = None
        comparison_details = {}
        requirements = None
        if assessment is not None or (_assembled_visual(report) and plan_path is not None):
            root = args.project_root or _spec_project(plan_path)
            if assessment is not None:
                _check_plan_digest(assessment.get('scope_sha256'), plan_digest, 'visual assessment scope')
                if root is None:
                    raise ValueError('visual assessment requires its project root for replay')
            if root is not None:
                with _execute_visual() as gate:
                    assessed = gate.assess_visual(root.resolve(strict=True), plan_bytes, report_bytes,
                                                  comparison_details=comparison_details, repair_details=True)
                    if 'alignment_plan' in assessed:
                        alignment = gate.checked_plan(root.resolve(strict=True), assessed['alignment_plan'])
                    if assessment is not None:
                        recorded = {key: value for key, value in assessment.items()
                                    if key not in ('archive_path', 'report_only')}
                        if gate.json_bytes(recorded) != gate.json_bytes(assessed):
                            reason = next((pair['reason'] for pair in assessed['pairs']
                                           if pair['verdict'] == 'NOT_RUN' and pair.get('reason')), None)
                            message = 'formal visual assessment differs from replay of the original evidence'
                            raise ValueError(f'{message} ({reason})' if reason else message)
        elif behavior_root is not None:
            from acceptance_plan import current_requirements, replay_behavior

            _check_plan_digest(report['plan_sha256'], plan_digest, 'acceptance plan')
            replayed = replay_behavior(behavior_root, report, require_pass=False)
            if replayed.get('plan_status') != 'APPROVED':
                raise ValueError('behavior triage requires the current approved acceptance Plan')
            if replayed != report:
                raise ValueError('behavior report differs from replay of the original evidence')
            requirements = current_requirements(behavior_root)
            spec_files = {behavior_root / row['source_file'] for row in requirements.values()}
            _check_output(destination, *_behavior_inputs(replayed), *spec_files)
        elif args.project_root is not None:
            raise ValueError('--project-root requires a visual or behavior report and its scope')
        findings, plan = _report_inputs(report, raw_plan, plan_digest, assessed=assessed, requirements=requirements)
        result = triage(findings, plan, assessed=assessed, comparison_details=comparison_details)
        if behavior:
            result['behavior_replay'] = {
                'status': 'REPLAYED', 'result': report['status'], 'counts': report['counts'],
            } if requirements is not None else {'status': 'DETACHED'}
        result["sources"] = {"findings": {"path": str(args.findings.resolve()), "sha256": report_digest}}
        if plan_path is not None:
            result["sources"]["plan"] = {"path": str(plan_path.resolve()), "sha256": plan_digest}
        if comparison_path is not None:
            result["sources"]["comparison_report"] = {"path": str(comparison_path.resolve()),
                                                      "sha256": sha256(report_bytes).hexdigest()}
            if assessed is not None:
                result['repair_tasks'] = visual_repair_tasks(
                    result, raw_plan, report, plan_path.resolve(), comparison_path.resolve(),
                    result['sources']['comparison_report']['sha256'], alignment=alignment, assessed=assessed)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent, prefix=".repair-triage-", mode="w",
                                encoding="utf-8", delete=False) as stream:
            stage = Path(stream.name)
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        if output_state is None:
            destination.hardlink_to(stage)
        else:
            if _output_state(destination) != output_state:
                raise ValueError('triage output changed during replay')
            stage.replace(destination)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError) as exc:
        parser.error(str(exc))
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)
    print(json.dumps({"output": str(destination), "status": result["status"], "counts": result["counts"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
