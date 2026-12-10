"""Revalidate current iOS Stage-1 receipts without publishing new acceptance evidence."""
from __future__ import annotations

import json
import re

from .ios_alignment import active_plan
from .ios_stage1_acceptance import archive_g1
from .ios_stage1_progress import MAX_REPAIRS, latest_compile, latest_smoke, read_scope
from .ios_stage1_scope import acceptance_lane, build_scope_from_inventory
from .ios_stage1_visual_gate import assess_visual, checked_build, failed_recheck_receipt, visual_passed, visual_repair_claim
from .root_repair import adopt_legacy_tasks, plan_claim
from .ios_ui_delivery_gate import _project_file
from .ios_ui_dispatch import (
    append_event, checked_artifact, digest, dispatch_root, events, json_bytes, locked, project_relative, sha256,
)
from .stage1_contract import source_digest


DEFAULT_SCOPE = 'spec/execution/stage1-visual/scope.json'
ARCHIVE_ID = re.compile(r'[0-9a-f]{64}')
EVIDENCE_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError)


def finding(code, detail, cause='information_gap'):
    return {'code': code, 'detail': detail, 'root_cause': cause}


def select_visual_archive(root, scope_bytes, report_path, *, latest_only=False):
    folder = _project_file(dispatch_root(root), 'visual')
    selected_report = report_path.read_bytes() if report_path else None
    scope_hash = sha256(scope_bytes)
    latest_path = _project_file(folder, f'latest/{scope_hash}.json')
    if latest_path.is_file():
        pointer = latest_path.read_bytes()
        latest = json.loads(pointer)
        archive_id = latest['archive_id']
        if latest['scope_sha256'] != scope_hash or not ARCHIVE_ID.fullmatch(archive_id):
            raise ValueError('latest visual archive reference is invalid')
        archive = _project_file(folder, archive_id)
        checked_artifact(_project_file(archive, 'scope.json'), scope_hash)
        report = _project_file(archive, 'comparison-report.json').read_bytes()
        if selected_report is not None and report != selected_report:
            raise ValueError('--report does not match the latest visual archive for the current scope')
        return archive, report, (latest_path, sha256(pointer))
    if latest_only:
        return None
    candidates = []
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            if not path.is_dir() or not ARCHIVE_ID.fullmatch(path.name):
                continue
            archive = _project_file(folder, path.name)
            scope = _project_file(archive, 'scope.json')
            if not scope.is_file() or scope.read_bytes() != scope_bytes:
                continue
            report = _project_file(archive, 'comparison-report.json').read_bytes()
            if selected_report is None or report == selected_report:
                candidates.append((archive, report, None))
    if len(candidates) > 1:
        raise ValueError('multiple visual archives match this scope; select the intended comparison with --report')
    return candidates[0] if candidates else None


def current_comparison_report(root, scope_bytes):
    archive = select_visual_archive(root, scope_bytes, None, latest_only=True)
    if archive is None:
        return None
    directory, report, pointer = archive
    receipt = json.loads(checked_artifact(_project_file(directory, 'receipt.json'), directory.name))
    if receipt.get('report_sha256') != sha256(report):
        raise ValueError('archived comparison digest differs from the visual receipt')
    checked_artifact(*pointer)
    return directory / 'comparison-report.json', json.loads(report)


def read_visual(root, scope_bytes, report_path, *, comparison_details=None, failed_recheck=None):
    if failed_recheck is None:
        selection = select_visual_archive(root, scope_bytes, report_path)
    else:
        if report_path is not None or not ARCHIVE_ID.fullmatch(failed_recheck):
            raise ValueError('failed recheck requires its exact receipt SHA-256')
        parent = _project_file(dispatch_root(root), 'visual/failed-rechecks')
        path = _project_file(parent, failed_recheck)
        checked_artifact(_project_file(path, 'scope.json'), sha256(scope_bytes))
        selection = (path, _project_file(path, 'comparison-report.json').read_bytes(), None)
    if selection is None:
        return None, None, False
    archive, report_bytes, pointer = selection
    receipt = checked_artifact(_project_file(archive, 'receipt.json'), archive.name)
    # A legacy PASS reused for current verification must satisfy the new arrival
    # guard. Historical FAIL diagnostics remain replayable with their sealed rules.
    current = assess_visual(root, scope_bytes, report_bytes, comparison_details=comparison_details,
                            require_current_background=failed_recheck is not None or json.loads(receipt)['status'] == 'PASS')
    if failed_recheck is not None:
        current = failed_recheck_receipt(current)
    if json_bytes(current) != receipt:
        raise ValueError('archived visual receipt does not match replay of current evidence')
    if pointer is not None:
        checked_artifact(*pointer)
    report = json.loads(report_bytes)
    if current['status'] == 'PASS' and (alignment := active_plan(root)):
        if report.get('alignment_plan') != alignment[0]:
            raise ValueError('current visual acceptance must use the active CHECK-3 alignment plan')
    requires_smoke = any('carried_from_round' in pair for pair in report['pairs'])
    if report.get('carried') or report.get('accepted_differences'):
        requires_smoke = True
    return current, project_relative(root, archive), requires_smoke


def visual_round(root, scope, archive_path):
    if not archive_path:
        return None
    key = acceptance_lane(scope)
    name = archive_path.rsplit('/', 1)[-1]
    history = events(dispatch_root(root))
    return next((row['result'] for row in reversed(history) if row['event'] == 'stage1_visual'
                 and row['lane'] == key and row['result']['archive_id'] == name), None)


def summarize(root, scope_path, report_path=None, wiring_contract=None, build_path=None):
    before = source_digest(root)
    findings = []
    try:
        g1 = archive_g1(root, wiring_contract, read_only=True)
        findings.extend(g1['failure_findings'])
    except EVIDENCE_ERRORS as exc:
        g1 = {'status': 'BLOCKED', 'archive_path': None}
        findings.append(finding('g1_evidence_invalid', str(exc)))

    scope_hash = None
    visual, visual_archive, requires_smoke = None, None, False
    visual_status = 'NOT_RUN'
    round_receipt = None
    required_pairs = []
    try:
        scope = build_scope_from_inventory(root, None)
        required_pairs = scope['pairs']
        if not scope_path.is_file():
            findings.append(finding('visual_scope_missing', 'freeze the approved iOS visual scope first'))
        else:
            scope_bytes = scope_path.read_bytes()
            if json.loads(scope_bytes) != scope or scope.get('schema_version') != 2 or not required_pairs:
                raise ValueError('STALE or incomplete iOS visual scope; freeze it again against the current project')
            scope_hash = sha256(scope_bytes)
            visual, visual_archive, requires_smoke = read_visual(root, scope_bytes, report_path)
            if visual is None:
                findings.append(finding('visual_archive_missing', 'archive the selected comparison report first'))
            else:
                visual_status = visual['status']
                findings.extend(visual['failure_findings'])
                round_receipt = visual_round(root, scope, visual_archive)
                if requires_smoke:
                    visual_status = 'BLOCKED'
                    findings.append(finding('visual_carry_unverified', 'iOS summary requires fresh evidence for each pair '
                                            'until carried visual rounds and their final smoke can be validated'))
    except EVIDENCE_ERRORS as exc:
        visual_status = 'BLOCKED'
        findings.append(finding('visual_evidence_invalid', str(exc)))

    if g1.get('source_only_units'):
        visual_status = 'BLOCKED'
        findings.append(finding('source_only_runtime_missing', 'source-only structural receipts need real runtime comparisons'))

    observed_haps = {row['hap_sha256'] for row in visual['pairs'] if row.get('hap_sha256')} if visual else set()
    hap_hash = next(iter(observed_haps)) if len(observed_haps) == 1 else None
    build_status = 'PASS' if hap_hash else 'NOT_RUN'
    build_reference = None
    if build_path is not None:
        try:
            if not scope_hash or not build_path.is_relative_to(root / 'spec'):
                raise ValueError('build receipt requires the current scope and a path inside spec')
            build_reference = {'path': build_path.relative_to(root / 'spec').as_posix(),
                               'sha256': sha256(build_path.read_bytes())}
            build = checked_build(root, build_reference, scope_hash, before)
            hap_hash = digest(build['hap_sha256'])
            if observed_haps - {hap_hash}:
                raise ValueError('explicit build and archived visual checks use different HAPs')
            build_status = 'PASS'
        except EVIDENCE_ERRORS as exc:
            build_status = 'BLOCKED'
            hap_hash, build_reference = None, None
            findings.append(finding('build_evidence_invalid', str(exc)))
    compile_receipt = None
    smoke = None
    if scope_hash is not None:
        try:
            compile_receipt = latest_compile(root, scope, scope_hash)
            if compile_receipt:
                if not compile_receipt['current'] or compile_receipt['status'] != 'PASS':
                    build_status = compile_receipt['status'] if compile_receipt['current'] else 'STALE'
                    hap_hash, build_reference = None, None
                    findings.append(finding('recorded_compile_not_passed', 'register a current passing compile'))
                elif observed_haps - {compile_receipt['hap_sha256']} or hap_hash not in {None, compile_receipt['hap_sha256']}:
                    raise ValueError('archived visual, explicit build and recorded compile must use one HAP')
                elif build_status != 'BLOCKED':
                    build_status = 'PASS'
                    hap_hash = compile_receipt['hap_sha256']
                    build_reference = compile_receipt['build_receipt']
        except EVIDENCE_ERRORS as exc:
            build_status = 'BLOCKED'
            hap_hash, build_reference = None, None
            findings.append(finding('compile_evidence_invalid', str(exc)))
        if build_status == 'PASS':
            try:
                smoke = latest_smoke(root, scope, scope_hash, hap_hash)
                devices = {row['device_id'] for row in visual['pairs'] if row.get('device_id')} if visual else set()
                if smoke and devices - {smoke['device_id']}:
                    raise ValueError('visual and final smoke used different devices')
            except EVIDENCE_ERRORS as exc:
                smoke = None
                findings.append(finding('smoke_evidence_invalid', str(exc)))
    if not compile_receipt and build_path is None and not hap_hash:
        code = 'build_identity_mismatch' if observed_haps else 'build_evidence_missing'
        findings.append(finding(code, 'one current build and its HAP must bind the selected visual evidence'))
        if observed_haps:
            build_status = 'BLOCKED'

    if before != source_digest(root) or (scope_hash is not None and scope_hash != sha256(scope_path.read_bytes())):
        raise ValueError('target source or scope changed during Stage-1 summary')
    assessed = bool(visual and visual['assessment_complete']) and not requires_smoke
    from .ui_design_review import progress as design_progress
    design = design_progress(root)
    complete = (not (design and design['enabled'] and not design['design_complete']) and g1['status'] == build_status == visual_status == 'PASS'
                and visual is not None and visual_passed(visual, requires_smoke))
    phase = 'pending'
    if g1['status'] == 'PASS':
        phase = 'complete' if complete else 'assessed' if assessed else 'assembled'
    pairs = visual['pairs'] if visual else [
        {key: pair[key] for key in ('pair_id', 'page_id', 'state_id', 'arrival_mode')} | {'verdict': 'NOT_RUN'}
        for pair in required_pairs
    ]
    return {
        'schema_version': 2, 'policy_gate': 'execute.stage1-summary',
        'status': 'PASS' if complete else 'FAIL' if 'FAIL' in (visual_status, build_status) else 'BLOCKED',
        'phase': phase, 'stage1_complete': complete, 'ui_design': design, 'assessment_complete': assessed,
        'structural': g1['status'], 'build': build_status, 'visual': visual_status,
        'raw_visual': visual['status'] if visual else visual_status, 'visual_round': round_receipt,
        'accepted_differences': [],
        'smoke': 'PASS' if smoke else 'NOT_RUN' if requires_smoke or visual is None else 'NOT_REQUIRED',
        'smoke_required': requires_smoke, 'smoke_receipt': smoke, 'compile_receipt': compile_receipt,
        'source_sha256': before, 'scope_sha256': scope_hash, 'hap_sha256': hap_hash,
        'g1_archive_path': g1['archive_path'], 'visual_archive_path': visual_archive, 'build_receipt': build_reference,
        'required_units': g1.get('required_units'), 'required_pairs': len(required_pairs),
        'passed_pairs': sum(row['verdict'] == 'PASS' for row in pairs), 'pairs': pairs,
        'failure_findings': findings,
    }


def next_step(root, scope_path, report_path=None, wiring_contract=None, build_path=None):
    summary = summarize(root, scope_path, report_path, wiring_contract, build_path)
    from .contract_conversion import next_steps as contract_next_steps
    contract_progress = contract_next_steps(root)
    contract_usable = bool(contract_progress and any(
        row.get('can_execute') and row.get('policy') != 'legacy' for row in contract_progress['units'])
        and contract_progress['next_action'] != 'repair_confirmed_contract_defect')
    pending = [pair['pair_id'] for pair in summary['pairs'] if pair['verdict'] == 'NOT_RUN']
    blocked = [pair['pair_id'] for pair in summary['pairs'] if pair['verdict'] == 'BLOCKED']
    attempt = summary['visual_round']['attempt'] if summary['visual_round'] else 0
    claim = None
    failed = [pair for pair in summary['pairs'] if pair['verdict'] == 'FAIL']
    compile_receipt = summary['compile_receipt']
    repairs = []
    repair_scope = None
    if summary['stage1_complete']:
        action = 'complete'
    elif summary['structural'] != 'PASS' and not contract_usable:
        action = 'archive_g1' if summary['structural'] == 'NOT_RUN' else 'repair_g1'
    elif summary['scope_sha256'] is None:
        action = 'freeze_visual_scope'
    elif compile_receipt and compile_receipt['raw_status'] == 'FAIL' and compile_receipt['attempt'] >= MAX_REPAIRS:
        action = 'stop_with_compile_defects'
    elif summary['build'] == 'REPAIR_REQUIRED':
        action = 'repair_compile'
    elif summary['build'] == 'BLOCKED':
        action = 'resolve_build_blocker'
    elif summary['build'] != 'PASS':
        action = 'build_current_hap'
    elif summary['smoke_required']:
        action = 'run_final_smoke_on_current_hap' if summary['smoke'] != 'PASS' else 'resolve_visual_provenance'
    elif failed:
        repair_scope = 'all_failed_approved_pairs'
        scope, _ = read_scope(root, scope_path)
        if summary['visual_round']:
            round_archive = summary['visual_round']['archive_id']
            claim = visual_repair_claim(events(dispatch_root(root)), acceptance_lane(scope), round_archive)
        if claim:
            action, attempt = 'resume_visual_repair', claim['attempt']
        else:
            action = 'stop_with_visual_defects' if attempt >= MAX_REPAIRS else 'repair_visual'
        failed_ids = {pair['pair_id'] for pair in failed}
        repairs = sorted({unit for pair in scope['pairs'] if pair['pair_id'] in failed_ids
                          for unit in pair['implementation_units']})
    elif pending:
        action = 'capture_or_review_pending_pairs'
    else:
        action = 'resolve_visual_blockers'
    if (contract_usable and not summary['stage1_complete']
            and action in {'freeze_visual_scope', 'build_current_hap', 'resolve_build_blocker'}
            and not failed and summary['build'] not in {'FAIL', 'REPAIR_REQUIRED'}):
        # An approved free implementation may continue actual conversion/build/testing
        # while original G0/G1 remain visible. This does not complete Stage 1 or Verify.
        action = contract_progress['next_action']
    design = summary.get('ui_design')
    if (design and design['enabled'] and not design['design_complete']
            and not failed and action not in {'repair_compile', 'stop_with_compile_defects', 'resolve_build_blocker', 'repair_confirmed_contract_defect'}):
        action = 'implement_or_review_ui_design'
    return {**summary, **({'conversion_progress': contract_progress} if contract_progress else {}),
            **({'execution_admission': 'ACTION_AVAILABLE'} if contract_usable and action in {
                'build_current_contract_hap', 'run_source_bound_native_or_business_checks',
                'run_signed_runtime_and_visual_verification'} else {}),
            'policy_gate': 'execute.stage1-next', 'next_action': action,
            'repair_scope': repair_scope, 'repair_units': repairs, 'failed_pairs': failed,
            'visual_repair_limit': MAX_REPAIRS, 'visual_repairs_remaining': MAX_REPAIRS - attempt,
            'visual_repair_claim': claim,
            'pending_pairs': pending, 'blocked_pairs': blocked}


def claim_repair(root, scope_path, task=None, stage='i2h-execute'):
    step = next_step(root, scope_path)
    history = step['visual_round']
    if history is None or step['next_action'] not in ('repair_visual', 'resume_visual_repair'):
        raise ValueError('current evidence does not admit another visual repair')
    scope, scope_hash = read_scope(root, scope_path)
    lane = acceptance_lane(scope)
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        latest = next((row['result'] for row in reversed(records) if row['event'] == 'stage1_visual'
                       and row['lane'] == lane), None)
        if latest != history or latest['scope_sha256'] != scope_hash or source_digest(root) != history['source_sha256']:
            raise ValueError('source or latest visual evidence changed before repair claim')
        claim = visual_repair_claim(records, lane, latest['archive_id'])
        if claim:
            if task is not None and (not claim.get('repair_attempt_id') or claim.get('cause') != task['cause']):
                raise ValueError('the current scope repair was already reserved for a different task')
            return {'status': 'PASS', 'disposition': 'RESUME', **claim}
        claim = {'archive_id': latest['archive_id'], 'source_sha256': latest['source_sha256'],
                 'attempt': latest['attempt'] + 1, 'limit': MAX_REPAIRS, 'repair_units': step['repair_units']}
        if task is not None:
            report = current_comparison_report(root, scope_path.read_bytes())
            basis = sha256(report[0].read_bytes()) if report else None
            failed = {row['pair_id'] for row in step['failed_pairs']}
            if (task.get('status') != 'READY' or task['basis_sha256'] != basis
                    or task['cause']['owner'] not in step['repair_units']
                    or not task['pair_ids'] or not set(task['pair_ids']) <= failed):
                raise ValueError('repair task is outside the current failed comparison and approved implementation units')
            records = adopt_legacy_tasks(root, folder, records, task['cause'], task.get('legacy_task_ids'))
            token = plan_claim(records, task['cause'], basis, {
                'source_sha256': step['source_sha256'], 'hap_sha256': step['hap_sha256'],
                'pair_ids': task['pair_ids'], 'archive': step['visual_archive_path'],
                'recheck': task['recheck'],
            }, stage)
            if token['status'] != 'PASS':
                return token
            claim.update({key: value for key, value in token.items() if key not in {'status', 'disposition'}})
        append_event(folder, records, {'event': 'stage1_visual_repair', 'lane': lane, 'result': claim})
        return {'status': 'PASS', 'disposition': 'START', **claim}
