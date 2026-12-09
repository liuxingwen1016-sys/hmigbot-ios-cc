"""Replay the signed Hypium runs and existing UT metrics for strict CHECK-4."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

from acceptance_plan import (DEFAULT_PLAN, approved_plan, current_requirements, hash_package,
                             read_hypium_run, validate_sealed_plan)
from native_file_evidence import _relative


CHECKPOINT = Path('spec/verify/ut/native-ut-checkpoint.json')
BINDING = 'native-ut-checkpoint-sha256:'


def _file(root, name):
    if not _relative(name):
        raise ValueError('UT evidence paths must be relative to the project')
    path = (root / name).resolve(strict=True)
    if not path.is_relative_to(root) or path.relative_to(root).as_posix() != name or not path.is_file():
        raise ValueError(f'invalid UT evidence file: {name}')
    return path


def _reference(root, reference):
    path = _file(root, reference['path'])
    if hash_package(path) != reference['sha256']:
        raise ValueError(f'UT evidence digest changed: {reference["path"]}')
    return path


def _design_scope(root, design, groups):
    """Reconcile the reported UT design with the active approved acceptance bindings."""
    plan_path = root / DEFAULT_PLAN
    if not plan_path.exists() and not plan_path.is_symlink():
        return None
    raw = _file(root, DEFAULT_PLAN).read_bytes()
    if not approved_plan(root, plan_path, hashlib.sha256(raw).hexdigest()):
        raise ValueError('CHECK-4 requires the current approved acceptance Plan')
    plan = json.loads(raw)
    requirements = current_requirements(root)
    validate_sealed_plan(plan, requirements)
    expected = {row['requirement_id']: row['hypium'] for row in plan['criteria'] if 'hypium' in row}
    logic_ids = set(design['logic_ac_ids'])
    by_case = {row['case_id']: row for row in design['cases']}
    suites = {name: {row['case_id']: row['suite'] for row in result['cases']}
              for name, result in groups.items()}
    unbound, suite_mismatches = [], []
    for ac, binding in sorted(expected.items()):
        case = by_case.get(binding['test'])
        if case is None or ac not in case['source_ac_ids']:
            unbound.append(ac)
            continue
        for group in case['required_groups']:
            observed = suites.get(group, {}).get(binding['test'])
            if observed is not None and observed != binding['suite']:
                suite_mismatches.append({'ac': ac, 'group': group, 'test': binding['test'],
                                         'expected': binding['suite'], 'observed': observed})
    issues = {'missing_approved_logic_ac_ids': sorted(expected.keys() - logic_ids),
              'unknown_logic_ac_ids': sorted(logic_ids - requirements.keys()),
              'unbound_approved_tests': unbound, 'suite_mismatches': suite_mismatches}
    return {'complete': not any(issues.values()), 'required_approved_logic_ac_ids': sorted(expected), **issues}


def replay(root, lines, host):
    """Recompute outcomes. A recorded failure can be replayed without complete design evidence."""
    if not host:
        raise ValueError('CHECK-4 requires the current validated host installation')
    raw = _file(root, CHECKPOINT.as_posix()).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if [line for line in lines if line.startswith(BINDING)] != [f'{BINDING} {digest}']:
        raise ValueError('Verify report does not bind the current native UT checkpoint')
    data = json.loads(raw)
    if type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise ValueError('unsupported native UT checkpoint schema')
    if not isinstance(data.get('groups'), list) or not data['groups']:
        raise ValueError('native UT checkpoint requires at least one actual run group')

    verifier = str(Path(__file__).resolve().parents[2] / 'arkts-ut-verifier/scripts')
    if verifier not in sys.path:
        sys.path.insert(0, verifier)
    from hypium_results import metrics, parse_log

    groups, runs, nonpassing = {}, {}, []
    totals = Counter()
    used_log_paths = set()
    log_owners = {}
    for group in data['groups']:
        group_id = group['group_id']
        if not isinstance(group_id, str) or not group_id.strip() or group_id in groups:
            raise ValueError('missing or duplicate native UT group ID')
        run = _reference(root, group['run'])
        log_name = run.with_name('hypium.log').relative_to(root).as_posix()
        _file(root, log_name)
        if log_name in used_log_paths:
            raise ValueError('each native UT group requires a separate original log')
        used_log_paths.add(log_name)
        test_hap = _reference(root, group['test_hap'])
        if test_hap.suffix != '.hap':
            raise ValueError('native UT group requires a test HAP')
        expected = json.loads(_reference(root, group['registered_ids']).read_bytes())
        if not isinstance(expected, list) or not expected:
            raise ValueError(f'empty native UT registration: {group_id}')
        log, evidence = read_hypium_run(run, host['hap_sha256'], test_hap, host['device'])
        log_digest = evidence['log_sha256']
        if log_digest in log_owners:
            raise ValueError(f'duplicate native UT log digest for groups {log_owners[log_digest]} and {group_id}')
        log_owners[log_digest] = group_id
        result = parse_log(log, expected, require_delegator=True)
        if result['status'] != 'valid':
            raise ValueError(f"invalid native UT run {group_id}: {'; '.join(result['diagnostics'])}")
        nonpassing.extend({'group_id': group_id, **case} for case in result['cases']
                          if case['status'] != 'GREEN')
        totals.update(result['raw'])
        groups[group_id] = result
        runs[group_id] = {'run': group['run'], 'test_hap': group['test_hap'],
                          'registered_ids': group['registered_ids'], 'log_sha256': log_digest}

    status = 'FAIL' if totals['Failure'] or totals['Error'] else 'PARTIAL'
    receipt = {'status': status, 'checkpoint_sha256': digest, 'hap_sha256': host['hap_sha256'],
               'device': host['device'], 'raw_counts': dict(totals), 'nonpassing_cases': nonpassing,
               'groups': runs}
    if 'metrics_input' in data:
        design = json.loads(_reference(root, data['metrics_input']).read_bytes())
        # Recompute the results from native logs. The metrics input cannot supply terminal events.
        computed = metrics({**design, 'groups': [{'group_id': name, 'result': result}
                                                  for name, result in groups.items()]})
        scope = _design_scope(root, design, groups)
        if scope is not None:
            receipt['approved_design_scope'] = scope
        receipt['metrics'] = computed
        if (not nonpassing and (scope is None or scope['complete']) and computed['raw_pass_rate_complete']
                and all(computed[name]['percent'] == 100 for name in (
                    'design_verification_rate', 'ac_completion_rate'))):
            receipt['status'] = 'PASS'
    return receipt
