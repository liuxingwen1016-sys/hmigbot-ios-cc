from __future__ import annotations
import json, hashlib
from pathlib import Path

from .host_verify_handoff import validate_installation_artifacts
from .ios_stage1_scope import build_scope_from_inventory, inventory_path
from .ios_ui_delivery_gate import _project_file
from .ios_ui_dispatch import checked_artifact, digest as normalize_digest
from .ios_ui_relationships import _window_contract
from .stage1_contract import digest, source_digest

def _load(path): return json.loads(Path(path).read_text(encoding='utf-8'))


def _capture_scope(root, path):
    raw = path.read_bytes()
    scope = json.loads(raw)
    config_path = root / '.migbot/config.json'
    config = _load(config_path) if config_path.is_file() else {}
    contract = config.get('native_visual_observation')
    if contract not in (None, 'native-page-state-v2'):
        raise ValueError('unsupported configured native visual observation contract')
    approval = inventory_path(root, None)
    paired_approval = approval.is_file() and bool(_load(approval).get('verification_states'))
    strict = scope.get('schema_version') == 2 or bool(scope.get('pairs')) or contract is not None or paired_approval
    if strict:
        if not path.resolve().is_relative_to(root):
            raise ValueError('capture scope must be inside the project')
        if not approval.is_file():
            raise ValueError('current approved inventory is required for paired capture')
        approved = build_scope_from_inventory(root, None)
        if scope != approved or scope.get('status') != 'READY' or not scope.get('pairs'):
            raise ValueError('capture scope differs from current approved inventory or is not ready')
    return scope, strict, contract, normalize_digest(digest(raw))


def prepare(root: Path | str, scope_path: Path | str) -> dict:
    root=Path(root).resolve(); scope_path=Path(scope_path)
    scope, strict, _, _ = _capture_scope(root, scope_path)
    run_id='run-' + hashlib.sha256((str(scope_path)+scope.get('source_sha256','')).encode()).hexdigest()[:12]
    capture_dir=f'spec/execution/stage1-visual/{run_id}'
    cases=[]
    if strict:
        for pair in scope['pairs']:
            cases.append({key: pair[key] for key in ('pair_id', 'unit_id', 'page_id', 'state_id')}
                         | {'status': 'PENDING', 'capture_dir': capture_dir})
    else:
        for unit in scope.get('units',[]):
            for page in unit.get('pages',[]):
                cases.append({'unit_id':unit.get('unit_id'),'page_id':page.get('page_id'),'state_id':page.get('state_id'),
                              'status':'PENDING','capture_dir':capture_dir})
    return {'schema_version':1,'status':'CAPTURE_PENDING','run_id':run_id,'capture_dir':capture_dir,
            'scope_manifest':str(scope_path.relative_to(root) if scope_path.is_relative_to(root) else scope_path),
            'source_sha256':scope.get('source_sha256'),'cases':cases}

def _obj(root, value):
    if isinstance(value, (str,Path)): return _load(root/ value if not Path(value).is_absolute() else Path(value))
    return value

def _receipt_ok(root, value, kind):
    if value is None: return False
    try: d=_obj(root,value)
    except Exception: return False
    if not isinstance(d,dict) or d.get('kind') != kind or d.get('status') != 'PASS': return False
    if d.get('source_sha256') != source_digest(root): return False
    hp=d.get('hap_path'); p=root/hp if isinstance(hp,str) else None
    return p is not None and p.is_file() and d.get('hap_sha256') == digest(p) and (kind!='install' or bool(d.get('device_id')))

def _capture_file(root, case, expected_dir, names):
    """Accept Harmony accessibility JSON while preserving harmony_xml callers."""
    for key in names:
        value = case.get(key)
        if isinstance(value, str) and value.startswith(expected_dir + '/') and (root / value).is_file():
            return key, value
    return None, None


def _run_artifact(root, capture_dir, row, keys):
    for key in keys:
        if key in row:
            path = _project_file(root, row[key])
            if path.is_relative_to(capture_dir) and path.is_file():
                return key, path
            break
    raise ValueError(f'capture artifact {keys[0]} must belong to the current run directory')


def _run_installation(root, case, source_hash, scope_hash, predicate):
    receipts = []
    for kind in ('build', 'install'):
        data = case.get(f'{kind}_receipt')
        receipt = data if isinstance(data, dict) else _load(_project_file(root, data))
        if (receipt.get('kind'), receipt.get('status'), normalize_digest(receipt.get('source_sha256')),
                normalize_digest(receipt.get('scope_sha256'))) != (kind, 'PASS', source_hash, scope_hash):
            raise ValueError(f'{kind} receipt does not confirm current source and approved scope')
        receipts.append(receipt)
    build, install = receipts
    hap = _project_file(root, build.get('hap_path'))
    hap_hash = normalize_digest(build.get('hap_sha256'))
    if _project_file(root, install.get('hap_path')) != hap or normalize_digest(install.get('hap_sha256')) != hap_hash:
        raise ValueError('build and installation do not refer to the same HAP')
    checked_artifact(hap, hap_hash)
    device = case.get('device_id')
    if not isinstance(device, str) or not device.strip() or install.get('device_id') != device:
        raise ValueError('capture device differs from the confirmed installation')
    if predicate is not None:
        validate_installation_artifacts(root, build, install, approved_bundle=predicate['bundle'])
    return hap_hash, device


def _replay_case(root, capture_dir, case, pair, contract):
    _, image_path = _run_artifact(root, capture_dir, case, ('harmony_png', 'target_png', 'harmony_screenshot'))
    tree_key, tree_path = _run_artifact(root, capture_dir, case,
                                      ('harmony_ui_json', 'harmony_accessibility_json', 'harmony_xml', 'target_ui_json'))
    _run_artifact(root, capture_dir, case, ('landing_evidence',))
    image = checked_artifact(image_path, case.get('harmony_png_sha256'))
    if not image.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')):
        raise ValueError('capture screenshot is not PNG or JPEG')
    raw_tree = checked_artifact(tree_path, case.get(f'{tree_key}_sha256'))
    tree = json.loads(raw_tree)
    if not isinstance(tree, dict) or not tree:
        raise ValueError('capture tree is not a native JSON object')
    predicate = pair.get('target_observation')
    observation = case.get('page_state_observation')
    labels = (pair['page_id'], pair['state_id'])
    if predicate is not None or observation is not None or contract is not None:
        if predicate is None or not isinstance(observation, dict):
            raise ValueError('native observation is missing the current approved predicate or captured result')
        if (case.get('declared_page_id'), case.get('declared_state_id')) != labels:
            raise ValueError('declared page/state differs from current approved pair')
        _, before_path = _run_artifact(root, capture_dir, case, ('pre_capture_tree',))
        before_observation = case.get('pre_capture_observation')
        if not isinstance(before_observation, dict):
            raise ValueError('approved capture case is missing the recorded pre-capture observation')
        before_tree = json.loads(checked_artifact(before_path, before_observation.get('layout_sha256')))
        native = _window_contract()
        before = native.observe_state(before_tree, predicate, include_active_layer=True)
        if before != {key: value for key, value in before_observation.items() if key != 'layout_sha256'}:
            raise ValueError('pre-capture observation differs from the captured tree')
        actual = native.observe_state(tree, predicate, include_active_layer=True)
        if before['active_layer'] != actual['active_layer']:
            raise ValueError('active native layer changed during screenshot')
        recorded = {key: value for key, value in observation.items() if key != 'layout_sha256'}
        if recorded != actual or normalize_digest(observation.get('layout_sha256')) != normalize_digest(digest(raw_tree)):
            raise ValueError('native observation differs from captured tree')
    elif (case.get('observed_page_id'), case.get('observed_state_id')) != labels:
        raise ValueError('observed page/state differs from current approved pair')


def _finalize_approved(root, scope_hash, scope, report, contract):
    source_hash = normalize_digest(scope['source_sha256'])
    if normalize_digest(report.get('source_sha256')) != source_hash:
        raise ValueError('strict capture report does not bind the current source')
    capture_dir = _project_file(root, report.get('capture_dir'))
    capture_root = root / 'spec/execution/stage1-visual'
    if capture_dir == capture_root or not capture_dir.is_relative_to(capture_root):
        raise ValueError('capture directory must belong to a project run under spec/execution/stage1-visual')
    run_id = report.get('run_id')
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError('capture report is missing its run ID')
    pairs = {pair['pair_id']: pair for pair in scope['pairs']}
    cases = report.get('cases')
    if not isinstance(cases, list) or not all(isinstance(case, dict) for case in cases):
        raise ValueError('capture cases must be an array of objects')
    seen, installations, findings = set(), set(), []
    for case in cases:
        if case.get('visibility') == 'preview_ready':
            del case['visibility']
        name = case.get('pair_id')
        try:
            if not isinstance(name, str) or name not in pairs or name in seen:
                raise ValueError('capture case must bind one unique approved pair_id')
            seen.add(name)
            pair = pairs[name]
            if (case.get('page_id'), case.get('state_id')) != (pair['page_id'], pair['state_id']):
                raise ValueError('capture page/state differs from current approved pair')
            if case.get('capture_run_id') != run_id or case.get('status') not in ('READY', 'PASS', 'DIFF'):
                raise ValueError('capture case has no successful arrival for this run')
            _replay_case(root, capture_dir, case, pair, contract)
            installations.add(_run_installation(root, case, source_hash, scope_hash, pair.get('target_observation')))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            case['arrival_issue'] = str(error)
            findings.append({'root_cause': 'information_gap', 'pair_id': name, 'detail': str(error)})
    if seen != pairs.keys():
        findings.append({'root_cause': 'information_gap', 'detail': 'missing approved capture pairs',
                         'pair_ids': sorted(pairs.keys() - seen)})
    if len(installations) != 1:
        findings.append({'root_cause': 'information_gap', 'detail': 'capture pairs must use one verified HAP and device'})
    if findings:
        return {**report, 'fix': 'none', 'status': 'visual_blocked', 'failure_findings': findings}
    status = 'DIFF' if any(case['status'] == 'DIFF' for case in cases) else 'PASS'
    return {**report, 'fix': 'none', 'status': status}


def finalize(root: Path | str, scope_path: Path | str, report: dict) -> dict:
    root=Path(root).resolve(); scope_path=Path(scope_path)
    scope, strict, contract, scope_hash = _capture_scope(root, scope_path)
    if strict:
        result = _finalize_approved(root, scope_hash, scope, report, contract)
        if result['status'] != 'visual_blocked' and _capture_scope(root, scope_path) != (scope, strict, contract, scope_hash):
            raise ValueError('approved capture scope changed during finalization')
        if result['status'] == 'PASS':
            for case in result['cases']:
                case['visibility'] = 'preview_ready'
        return result
    if report.get('source_sha256') and report['source_sha256'] != source_digest(root):
        raise ValueError('source changed since capture scope was prepared')
    report['fix']='none'
    cases=report.get('cases') or []
    if not cases:
        report['status']='visual_blocked'; report.setdefault('failure_findings',[{'root_cause':'information_gap','detail':'scope has no capture cases'}]); return report
    failed=False; any_diff=False
    for case in cases:
        if case.get('status') == 'DIFF': any_diff=True
        expected_dir=report.get('capture_dir','')
        png_key, png_value = _capture_file(root, case, expected_dir, ('harmony_png', 'target_png', 'harmony_screenshot'))
        ui_key, ui_value = _capture_file(root, case, expected_dir, ('harmony_ui_json', 'harmony_accessibility_json', 'harmony_xml', 'target_ui_json'))
        if png_key is None or ui_key is None:
            failed=True
        if case.get('capture_run_id') != report.get('run_id') or not case.get('device_id'):
            failed=True
        if case.get('page_state_observation') is not None:
            failed=True
            case['arrival_issue']='native observation requires a current approved capture scope'
        elif case.get('observed_page_id') != case.get('page_id') or case.get('observed_state_id') != case.get('state_id'):
            failed=True
        if not case.get('landing_evidence') or not _receipt_ok(root,case.get('build_receipt'),'build') or not _receipt_ok(root,case.get('install_receipt'),'install'):
            failed=True
        try:
            inst = _obj(root, case.get('install_receipt'))
            if case.get('device_id') != inst.get('device_id'): failed=True
        except Exception:
            failed=True
        if not any_diff and not failed:
            png=root/png_value; ui=root/ui_value
            case['harmony_png_sha256']=digest(png)
            case[f'{ui_key}_sha256']=digest(ui)
            case['visibility']='preview_ready'
    if any_diff and not failed: report['status']='DIFF'
    elif failed: report['status']='visual_blocked'; report.setdefault('failure_findings',[{'root_cause':'information_gap','detail':'capture evidence does not match current run'}])
    else: report['status']='PASS'
    return report

def main(argv=None):
    import argparse
    ap=argparse.ArgumentParser(); sub=ap.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare'); p.add_argument('--project-root',required=True); p.add_argument('--scope-manifest',required=True); p.add_argument('--out',required=True)
    f=sub.add_parser('finalize'); f.add_argument('--project-root',required=True); f.add_argument('--scope-manifest',required=True); f.add_argument('--report',required=True)
    ns=ap.parse_args(argv); root=Path(ns.project_root)
    if ns.command=='prepare':
        try:
            result=prepare(root,ns.scope_manifest)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            result={'status':'visual_blocked','fix':'none','failure_findings':[
                {'root_cause':'stale_capture_scope','detail':str(exc)}]}
    else:
        rp=Path(ns.report)
        report=_load(rp)
        try:
            result=finalize(root,ns.scope_manifest,report)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            # A changed source invalidates the capture scope, but the CLI must
            # still persist a blocked report so callers retain the evidence
            # paths and can diagnose the stale run without parsing stderr.
            result=report
            result['status']='visual_blocked'
            result['fix']='none'
            findings=result.setdefault('failure_findings',[])
            findings.append({'root_cause':'stale_capture_scope','detail':str(exc)})
        rp.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    if ns.command=='prepare': Path(ns.out).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    else: print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result.get('status') in ('PASS','CAPTURE_PENDING','DIFF') else 2
