"""Cross-stage repair claims in the existing project dispatch history."""
from __future__ import annotations

import json
import re

from .ios_ui_dispatch import append_event, dispatch_root, events, json_bytes, locked, sha256
from .ios_ui_delivery_gate import _project_file

LIMIT = 2
SHA = re.compile('[a-f0-9]{64}')
IDENTITY = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,191}')
UNRESOLVED = {'unknown', 'undetermined', 'unresolved', 'pending', 'uncertain'}


def cause_key(cause):
    if (not isinstance(cause, dict) or set(cause) != {'owner', 'action', 'mechanism'}
            or any(not isinstance(value, str) or not IDENTITY.fullmatch(value)
                   or value.lower() in UNRESOLVED for value in cause.values())):
        raise ValueError('repair requires a confirmed stable owner, action and failure mechanism')
    return sha256(json_bytes(cause))


def _aliases(records, key):
    family = {key}
    for _ in range(len(records)):
        next_family = family | {
            value for row in records if row['event'] == 'root_repair_merge'
            and family.intersection(row['result']['keys']) for value in row['result']['keys']
        }
        if next_family == family:
            break
        family = next_family
    return family


def root_history(records, key):
    aliases = _aliases(records, key)
    claims = {}
    for row in records:
        if row['event'] == 'root_repair_legacy':
            results = row['result']['attempts']
        elif row['event'] in {'root_repair_claim', 'stage1_visual_repair'}:
            results = [row['result']]
        else:
            continue
        for result in results:
            if result.get('root_key') in aliases:
                claims[result['repair_attempt_id']] = result
    return sorted(claims.values(), key=lambda item: 'legacy_task_id' not in item)


def adopt_legacy_tasks(root, folder, records, cause, task_ids):
    """Carry over explicitly matched pre-upgrade task ledgers without resetting their spent rounds."""
    if not task_ids:
        return records
    key = cause_key(cause)
    if not isinstance(task_ids, list) or any(not isinstance(task, str) or not task.strip() for task in task_ids):
        raise ValueError('legacy_task_ids must list confirmed task IDs for this root')
    known = {item['repair_attempt_id'] for item in root_history(records, key)}
    new = {}
    for task_id in task_ids:
        task_hash = sha256(task_id.encode())
        ledger_path = _project_file(root, f'.migbot/execution-ledger/{task_hash}/ledger.json')
        ledger = json.loads(ledger_path.read_bytes())
        if (ledger.get('schema_version'), ledger.get('project'), ledger.get('task_id')) != (2, str(root), task_id):
            raise ValueError('legacy repair task ledger does not belong to this project and task')
        for index, attempt in enumerate(ledger['attempts'], 1):
            if attempt.get('repair_attempt_id'):
                continue
            token = sha256(json_bytes(['legacy-task', task_hash, index]))
            if token not in known:
                new[token] = {
                    'root_key': key, 'repair_attempt_id': token, 'legacy_task_id': task_id,
                    'task_attempt': index, 'state': attempt.get('status'),
                    'context': {'ledger': ledger_path.relative_to(root).as_posix()},
                }
    if new:
        append_event(folder, records, {'event': 'root_repair_legacy', 'lane': key,
                                       'result': {'attempts': list(new.values())}})
        return events(folder)
    return records


def plan_claim(records, cause, basis, context, stage):
    key = cause_key(cause)
    if not isinstance(basis, str) or not SHA.fullmatch(basis):
        raise ValueError('repair basis must bind an existing failure evidence SHA-256')
    history = root_history(records, key)
    for attempt in history:
        if attempt.get('failure_sha256') == basis:
            return {**attempt, 'disposition': 'RESUME'}
    if len(history) >= LIMIT:
        return {'status': 'BLOCKED', 'reason': 'root_repair_budget_exhausted', 'root_key': key,
                'used': len(history), 'limit': LIMIT, 'attempts': history, 'current': context,
                'recovery': 'keep the original evidence and re-evaluate with a new verified PASS'}
    return {
        'status': 'PASS', 'disposition': 'START', 'root_key': key, 'cause': cause,
        'root_attempt': len(history) + 1, 'limit': LIMIT, 'stage': stage,
        'failure_sha256': basis, 'context': context,
        'repair_attempt_id': sha256(json_bytes([key, basis])),
    }


def claim_root(root, cause, basis, context, stage, *, legacy_task_ids=None):
    folder = dispatch_root(root)
    with locked(folder):
        records = adopt_legacy_tasks(root, folder, events(folder), cause, legacy_task_ids)
        result = plan_claim(records, cause, basis, context, stage)
        if result.get('disposition') == 'START':
            append_event(folder, records, {'event': 'root_repair_claim', 'lane': result['root_key'], 'result': result})
        return result


def merge_roots(root, causes):
    keys = sorted({cause_key(cause) for cause in causes})
    if len(keys) < 2:
        raise ValueError('merge requires two confirmed root identities')
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        if not set(keys) <= _aliases(records, keys[0]):
            append_event(folder, records, {'event': 'root_repair_merge', 'lane': keys[0], 'result': {'keys': keys}})
            records = events(folder)
        return {'status': 'PASS', 'keys': keys, 'attempts': root_history(records, keys[0]), 'limit': LIMIT}


def start_claim(root, token, task_id):
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        claim = next((row['result'] for row in records
                      if row['event'] in {'root_repair_claim', 'stage1_visual_repair'}
                      and row['result'].get('repair_attempt_id') == token), None)
        if claim is None:
            raise ValueError('repair dispatch requires a recorded root repair claim')
        existing = [row for row in records if row['event'] == 'root_repair_started'
                    and row['result']['repair_attempt_id'] == token]
        if existing:
            return {'status': 'BLOCKED', 'reason': 'repair_claim_already_dispatched',
                    'repair_attempt_id': token, 'task_id': existing[0]['result']['task_id']}
        allowed = {item['repair_attempt_id'] for item in root_history(records, claim['root_key'])[:LIMIT]}
        if token not in allowed:
            return {'status': 'BLOCKED', 'reason': 'root_repair_budget_exhausted', 'repair_attempt_id': token}
        result = {'status': 'PASS', 'repair_attempt_id': token, 'task_id': task_id}
        append_event(folder, records, {'event': 'root_repair_started', 'lane': claim['root_key'], 'result': result})
        return result
