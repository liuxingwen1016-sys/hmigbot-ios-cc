"""Formal, source-bound free implementation plans and executor-owned receipts.

Uses the existing dispatch archive/lock/event chain. This is a local provenance
contract, not protection against a user who can rewrite the entire tool/archive.
Host business tests and builds never establish device or visual acceptance.
"""
from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4
from zipfile import ZipFile, BadZipFile
from io import BytesIO

from .ios_ui_dispatch import (append_event, checked_artifact, digest, dispatch_root, events,
    json_bytes, locked, project_relative, read_prepared, save_directory, select_unit, sha256, store_artifact)
from .ios_ui_delivery_gate import _project_file, _component_bodies, _code, _method, _host_is_bound, host_slots
from .ios_stage1_scope import load_inventory_bytes
from .stage1_contract import source_digest

POLICY = 'contract-driven-v1'
HERE = Path(__file__).resolve().parent
UNIT_RUNNER = HERE / 'contract_unit.mjs'


def _executors():
    return {p.name: sha256(p.read_bytes()) for p in (Path(__file__), UNIT_RUNNER, HERE/'contract_device.py',HERE/'ui_host_chain.py')}


def _file(root, name):
    if not isinstance(name, str) or Path(name).is_absolute() or '..' in Path(name).parts:
        raise ValueError('contract artifacts require a bounded relative path')
    return _project_file(root, name)


def _ref(root, path):
    return {'path': project_relative(root, path), 'sha256': sha256(path.read_bytes())}


def _read_ref(root, ref):
    if not isinstance(ref, dict) or set(ref) != {'path', 'sha256'}:
        raise ValueError('exact artifact reference required')
    return json.loads(checked_artifact(_file(root, ref['path']), ref['sha256']))


def _context(root, records, dispatch_id):
    prepared, packet, _ = read_prepared(root, records, dispatch_id)
    path, inventory, raw = load_inventory_bytes(root, None)
    identity = packet['inventory_source']
    if (_file(root, identity['path']) != path or digest(identity['sha256']) != sha256(raw)):
        raise ValueError('contract dispatch belongs to a different approved inventory')
    unit = select_unit(inventory, prepared['unit_id'])
    page = unit.get('page_ui_contract', {})
    if page != packet.get('page_ui_contract') or page.get('implementation_policy') != POLICY:
        raise ValueError('contract-driven-v1 must be explicitly bound by the approved Spec and Plan')
    expected = page['source_expectations']
    if sha256(json_bytes(expected)) != page['source_expectations_sha256']:
        raise ValueError('source expectations were changed')
    for item in packet['required_inputs']:
        checked_artifact(_file(root, item['object']), item['sha256'])
        if item['kind'] in {'ios_source', 'ios_source_proof'}:
            from .ios_inventory_resolution import inventory_source_root
            source_root = inventory_source_root(root, inventory)
            checked_artifact(_file(source_root, item['path']), item['sha256'])
    return prepared, packet, unit, inventory


def _bindings(root, unit, inventory, prepared, packet, value):
    required = {'schema_version', 'dispatch_id', 'packet_sha256', 'entry', 'files',
                'coverage', 'ui_bindings', 'business', 'strategy'}
    if (not isinstance(value, dict) or set(value) != required or type(value['schema_version']) is not int
            or value['schema_version'] != 1 or value['dispatch_id'] != prepared['dispatch_id']
            or value['packet_sha256'] != prepared['packet_sha256']):
        raise ValueError('target binding cannot contain verdicts, expectations or a foreign dispatch')
    output = unit['output']
    if value['entry'] != {k: output[k] for k in ('file', 'symbol', 'builder')}:
        raise ValueError('target binding names a different approved owner')
    if not isinstance(value['strategy'], str) or not value['strategy'].strip():
        raise ValueError('explain the chosen implementation strategy')
    refs = value['files']
    if (not isinstance(refs, list) or not refs or any(not isinstance(r, dict) for r in refs)
            or len({r.get('path') for r in refs}) != len(refs)):
        raise ValueError('target files must be a nonempty unique snapshot')
    other_outputs = {u['output']['file'] for u in inventory['units'] if u['unit_id'] != unit['unit_id']}
    names, paths = set(), set()
    for ref in refs:
        if set(ref) != {'path', 'sha256'}:
            raise ValueError('target file needs an exact path and digest')
        path = _file(root, ref['path'])
        if (not path.is_file() or ref['path'] in other_outputs
                or path.suffix not in {'.ets', '.ts', '.mjs', '.js', '.json', '.json5'}
                or Path(ref['path']).parts[0] in {'spec', '.migbot', '.agents', '.git', '.codex'}):
            raise ValueError('target snapshot violates product ownership')
        if path in paths:
            raise ValueError('aliased or duplicate target product path')
        paths.add(path)
        checked_artifact(path, ref['sha256'])
        names.add(ref['path'])
    if output['file'] not in names:
        raise ValueError('approved output missing from target files')
    component = _component_bodies(_code(_file(root, output['file']).read_text())).get(output['symbol'])
    if component is None or not (_method(component, output['builder']) or '').strip():
        raise ValueError('approved owner or its rendering entry is absent or empty')
    pending = []
    for slot in host_slots(unit):
        host = _file(root, slot['host_file'])
        if not host.is_file():
            raise ValueError('declared host is absent')
        if 'host_chain' in slot:
            from .ui_host_chain import inspect_chain
            chain=inspect_chain(root,slot,output)
            if chain['status']=='UNRESOLVED':
                pending.append({'kind':'host_chain','host':slot,'status':'UNRESOLVED',
                                'details':chain['pending'],'app_root_verified':False})
            continue
        if not _host_is_bound(root, _file(root, output['file']), slot, output['symbol']):
            masked = _code(host.read_text())
            if output['symbol'] not in masked:
                raise ValueError('output is not imported or mounted by the declared host')
            pending.append({'kind': 'host_reachability', 'host': slot,
                            'status': 'UNRESOLVED', 'reason': 'static binding is inconclusive'})
    coverage = value['coverage']
    obligations = packet['page_ui_contract']['source_expectations']['obligations']
    if not isinstance(coverage, dict) or set(coverage) != set(obligations):
        raise ValueError('target mapping must cover every source obligation exactly')
    for ident, anchors in coverage.items():
        if not isinstance(anchors, list) or not anchors:
            raise ValueError('empty implementation mapping: ' + ident)
        for anchor in anchors:
            if (not isinstance(anchor, dict) or set(anchor) != {'file', 'lines'}
                    or anchor['file'] not in names or not isinstance(anchor['lines'], list)
                    or len(anchor['lines']) != 2 or any(type(n) is not int for n in anchor['lines'])
                    or not 1 <= anchor['lines'][0] <= anchor['lines'][1]
                        <= len(_file(root, anchor['file']).read_text().splitlines())):
                raise ValueError('invalid target source span: ' + ident)
    ui = value['ui_bindings']
    if not isinstance(ui, dict) or set(ui) != {'actions', 'observations'}:
        raise ValueError('UI bindings separate action and observation locations from source expectations')
    for name, group in ui.items():
        if not isinstance(group, dict):
            raise ValueError('UI binding groups must be objects')
        for locator in group.values():
            allowed = {'selector', 'operation'} if name == 'actions' else {'selector', 'attribute'}
            if (not isinstance(locator, dict) or set(locator) - allowed or 'selector' not in locator
                    or not isinstance(locator['selector'], dict) or not locator['selector']
                    or set(locator['selector']) - {'id', 'text', 'type'}
                    or any(not isinstance(v, str) or not v for v in locator['selector'].values())):
                raise ValueError('UI locations may contain only actual native selectors')
            if name == 'actions' and 'operation' in locator and locator['operation'] not in {'click','long_press','input_text','back','observe'}:
                raise ValueError('unsupported native action binding')
            if name == 'observations' and 'attribute' in locator and locator['attribute'] not in {'text','exists','checked','enabled'}:
                raise ValueError('unsupported native observation binding')
    for scenario in packet['page_ui_contract']['source_expectations']['scenarios']:
        for step in scenario['steps']:
            if step['action'] not in ui['actions'] or set(step.get('ui_expect',step['expect'])) - ui['observations'].keys():
                raise ValueError('source scenario lacks an action or observation locator')
    business = value['business']
    if business is not None and (not isinstance(business, dict) or set(business) != {'module', 'adapter'}
            or any(name not in names for name in business.values())
            or not business['adapter'].endswith('.mjs')):
        raise ValueError('host test must bind the real product module and a snapshotted adapter')
    return pending


def _host_dependencies(root,unit):
    from .ui_host_chain import inspect_chain
    return sorted({name for slot in host_slots(unit) if 'host_chain' in slot
                   for name in inspect_chain(root,slot,unit['output'])['dependency_files']})


def prepare_plan(root, dispatch_id, bindings_path):
    root = root.resolve()
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        prepared, packet, unit, inventory = _context(root, records, dispatch_id)
        raw = _file(root, str(bindings_path)).read_bytes()
        value = json.loads(raw)
        pending = _bindings(root, unit, inventory, prepared, packet, value)
        objects=[]
        for item in value['files']:
            product=_file(root,item['path'])
            snapshot=store_artifact(folder,item['sha256'],checked_artifact(product,item['sha256']),product.suffix)
            objects.append({**item,'object':project_relative(root,snapshot)})
        host_objects=[]
        for name in _host_dependencies(root,unit):
            path=_file(root,name);data=path.read_bytes();expected_hash=sha256(data)
            saved=store_artifact(folder,expected_hash,data,path.suffix)
            host_objects.append({'path':name,'sha256':expected_hash,'object':project_relative(root,saved)})
        expected = packet['page_ui_contract']['source_expectations']
        plan = {'schema_version': 1, 'kind': 'contract-conversion-plan',
                'implementation_policy': POLICY, 'dispatch_id': dispatch_id,
                'packet_sha256': prepared['packet_sha256'], 'inventory': packet['inventory_source'],
                'source_expectations': expected,
                'source_expectations_sha256': packet['page_ui_contract']['source_expectations_sha256'],
                'required_states': packet['required_states'], 'bindings_sha256': sha256(raw),
                'target_objects':objects,
                **({'host_objects':host_objects} if host_objects else {}),
                'target_source_sha256': source_digest(root), 'pending': pending,
                'executor_sha256': _executors(), 'expected_bundle_id': packet.get('expected_bundle_id'),
                'runtime': 'NOT_RUN', 'visual': 'NOT_RUN', 'acceptance_complete': False}
        data = json_bytes(plan)
        destination = folder / dispatch_id / 'contract-plans' / sha256(data)
        if not destination.exists():
            destination.parent.mkdir(exist_ok=True)
            save_directory(destination, {'plan.json': data, 'bindings.json': raw})
            append_event(folder, records, {'event': 'contract_plan', 'dispatch_id': dispatch_id,
                'plan': _ref(root, destination / 'plan.json')})
        return {'status': 'BOUND_FOR_EXECUTION', 'plan': _ref(root, destination / 'plan.json'),
                'source_expectations_sha256': plan['source_expectations_sha256'], 'pending': pending,
                'runtime': 'NOT_RUN', 'visual': 'NOT_RUN', 'acceptance_complete': False}


def _plan(root, records, path):
    ref = _ref(root, _file(root, str(path)))
    if not any(r.get('event') == 'contract_plan' and r.get('plan') == ref for r in records):
        raise ValueError('contract plan was not issued by the formal dispatch chain')
    plan = _read_ref(root, ref)
    prepared, packet, unit, inventory = _context(root, records, plan['dispatch_id'])
    binding_path = _file(root, ref['path']).parent / 'bindings.json'
    value = json.loads(checked_artifact(binding_path, plan['bindings_sha256']))
    pending = _bindings(root, unit, inventory, prepared, packet, value)
    if [{k:r[k] for k in ('path','sha256')} for r in plan['target_objects']] != value['files']:
        raise ValueError('target snapshot differs from its bindings')
    for item in plan['target_objects']:
        checked_artifact(_file(root,item['object']),item['sha256'])
    expected_hosts=_host_dependencies(root,unit)
    if [r['path'] for r in plan.get('host_objects',[])]!=expected_hosts:
        raise ValueError('host dependency snapshot differs from its approved chain')
    for item in plan.get('host_objects',[]):
        checked_artifact(_file(root,item['path']),item['sha256'])
        checked_artifact(_file(root,item['object']),item['sha256'])
    if (plan['packet_sha256'] != prepared['packet_sha256']
            or plan['source_expectations'] != packet['page_ui_contract']['source_expectations']
            or plan['source_expectations_sha256'] != packet['page_ui_contract']['source_expectations_sha256']
            or plan['target_source_sha256'] != source_digest(root) or plan['pending'] != pending
            or plan['required_states'] != packet['required_states']
            or plan['executor_sha256'] != _executors()):
        raise ValueError('source, target, expectations, scope or executor changed after plan issuance')
    return ref, plan, value, unit


def _node():
    node = Path('/Applications/DevEco-Studio.app/Contents/tools/node/bin/node')
    selected = node if node.is_file() else Path(shutil.which('node') or '/nonexistent')
    if not selected.is_file():
        raise ValueError('Node runtime unavailable')
    return selected.resolve()


def _strict_equal(first, second):
    # Python True == 1 must not turn a failed source assertion into a PASS.
    if isinstance(first,bool) or isinstance(second,bool):
        return type(first) is type(second) and first == second
    if type(first) in {int,float} and type(second) in {int,float}:
        return math.isfinite(first) and math.isfinite(second) and first == second
    if type(first) is not type(second):
        return False
    if isinstance(first,dict):
        return first.keys() == second.keys() and all(_strict_equal(v,second[k]) for k,v in first.items())
    if isinstance(first,list):
        return len(first) == len(second) and all(_strict_equal(a,b) for a,b in zip(first,second))
    return first == second


def _business_result(stdout, scenarios, exit_code):
    actual = json.loads(stdout)
    expected = [(s['id'], step) for s in scenarios for step in s['steps']]
    if not isinstance(actual, list) or len(actual) != len(expected) or not expected:
        raise ValueError('host executor omitted, duplicated or invented observations')
    results = []
    for row, (scenario, step) in zip(actual, expected):
        if (not isinstance(row, dict) or set(row) != {'scenario', 'step', 'observed'}
                or row['scenario'] != scenario or row['step'] != step['id']
                or not isinstance(row['observed'], dict)):
            raise ValueError('host executor returned a foreign observation')
        mismatches = {k: {'expected': v, 'observed': row['observed'].get(k)}
                      for k, v in step['expect'].items()
                      if k not in row['observed'] or not _strict_equal(v, row['observed'][k])}
        results.append({**row, 'requirements': step['requirements'], 'expected': step['expect'],
                        'status': 'FAIL' if mismatches else 'PASS', 'mismatches': mismatches})
    return {'status': 'PASS' if exit_code == 0 and all(r['status'] == 'PASS' for r in results) else 'FAIL',
            'assertions': len(results), 'results': results}


def archive_hap(root,work,origin):
    raw=origin.read_bytes()
    with ZipFile(BytesIO(raw)) as archive:
        if not any(n.endswith('.abc') for n in archive.namelist()) or archive.testzip() is not None:
            raise ValueError('HAP has no compiled ArkTS product or is corrupt')
    snapshot=work/'compiled.hap'
    snapshot.write_bytes(raw)
    return _ref(root,snapshot)


def readiness(executions, blockers=()):
    if blockers or any(r['status']=='FAIL' for r in executions):
        return 'REPAIR_REQUIRED'
    latest={r['kind']:r for r in executions}
    if any(r['status']=='BLOCKED' for r in latest.values()):
        return 'EVIDENCE_BLOCKED'
    kinds={r['kind'] for r in latest.values() if r['status']=='PASS'}
    if 'app-build' in kinds:
        return 'CODE_READY_RUNTIME_PENDING' if kinds & {'host-unit','native-ui'} else 'BUILD_VERIFIED_RUNTIME_PENDING'
    if 'sdk-fixture' in kinds:
        return 'SDK_FIXTURE_VERIFIED_RUNTIME_PENDING'
    return 'BOUND_FOR_EXECUTION'


def run(root, plan_path, kind, *, timeout=120, hap=None, handoff=None, hdc='hdc', ui_preview=False):
    if kind not in {'host-unit', 'sdk-fixture', 'app-build', 'native-ui'}:
        raise ValueError('unsupported execution kind')
    if type(timeout) not in {int,float} or not math.isfinite(timeout) or not 1 <= timeout <= 900:
        raise ValueError('execution timeout must be between 1 and 900 seconds')
    root = root.resolve()
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        ref, plan, bindings, unit = _plan(root, records, plan_path)
        from .ui_design_review import unit_status
        design = unit_status(root, records, plan['dispatch_id'])
        if ui_preview and kind != 'app-build':
            raise ValueError('ui-preview only permits the minimum app build needed to display current UI')
        if design['policy'] and design['status'] != 'DESIGN_REVIEWED' and not ui_preview:
            raise ValueError('UI design review is pending, failed or stale; implement/review UI before normal execution')
        previous = []
        for event in records:
            if event.get('event') != 'contract_execute' or not event.get('dispatch_id','').startswith(unit['unit_id']+'.attempt-'):
                continue
            receipt = _read_ref(root,event['receipt'])
            if receipt['execution_kind'] == kind:
                previous.append((event,receipt))
        if previous and previous[-1][1]['status'] in {'FAIL','BLOCKED'}:
            prior_event, prior = previous[-1]
            if prior['status']=='FAIL' and prior['target_source_sha256'] == plan['target_source_sha256'] and kind != 'native-ui':
                raise ValueError('unchanged failed inputs: repair the confirmed defect before another execution')
            from .root_repair import plan_claim
            mechanism = ('source-assertion-failed' if kind == 'host-unit' else kind+'-execution-failed') if prior['status']=='FAIL' else kind+'-execution-blocked'
            cause = {'owner':unit['unit_id'], 'action':kind, 'mechanism':mechanism}
            claim = plan_claim(records,cause,prior_event['receipt']['sha256'],
                               {'plan':ref,'failure':prior_event['receipt']},'i2h-execute')
            if claim['status'] != 'PASS':
                raise ValueError('root_repair_budget_exhausted: keep failed evidence and stop automatic retries')
            if claim.get('disposition') == 'START':
                append_event(folder,records,{'event':'root_repair_claim','lane':claim['root_key'],'result':claim})
                records = events(folder)
        work = folder / plan['dispatch_id'] / 'contract-runs' / uuid4().hex
        work.parent.mkdir(exist_ok=True)
        work.mkdir()
        before = source_digest(root)
        files = {}
        toolchain = []
        if kind == 'native-ui':
            if not handoff:
                raise ValueError('native UI execution requires an existing signed host installation handoff')
            from .contract_device import execute, dependencies
            detail = execute(root, work, plan, bindings, handoff, hdc, timeout)
            toolchain = [{'path':str(p), 'sha256':sha256(p.read_bytes())} for p in dependencies()]
            if detail.get('hdc_executable'):
                toolchain.append(detail['hdc_executable'])
            command = ['existing-HDevice-and-ScenarioRecorder', '--signed-handoff', handoff]
            exit_code = 0 if detail['status'] == 'PASS' else 2
            status, scope, artifact = detail['status'], detail['scope'], None
            files = {p.name:p.read_bytes() for p in work.iterdir() if p.is_file()}
        elif kind == 'host-unit':
            node = _node()
            toolchain.append({'path': str(node), 'sha256': sha256(node.read_bytes())})
            business = bindings['business']
            scenarios = plan['source_expectations']['scenarios']
            if business is None or not scenarios:
                raise ValueError('source scenarios and an actual target business module are required')
            job = {'root': str(root), **business, 'scenarios': scenarios}
            (work / 'job.json').write_bytes(json_bytes(job))
            command = [str(node), str(UNIT_RUNNER), str(work / 'job.json')]
            toolchain.append({'path': str(UNIT_RUNNER), 'sha256': sha256(UNIT_RUNNER.read_bytes())})
            status, exit_code, detail = 'FAIL', None, None
            try:
                result = subprocess.run(command, cwd=root, capture_output=True, timeout=timeout)
                stdout, stderr, exit_code = result.stdout, result.stderr, result.returncode
                detail = _business_result(stdout, scenarios, exit_code)
                status = detail['status']
            except (subprocess.TimeoutExpired, OSError, ValueError, TypeError) as exc:
                stdout = getattr(exc, 'stdout', b'') or b''
                stderr = str(exc).encode()
                detail = {'status': 'FAIL', 'reason': type(exc).__name__, 'assertions': 0}
            files.update({'stdout.log': stdout, 'stderr.log': stderr, 'job.json': json_bytes(job)})
            scope = 'ACTUAL_TARGET_BUSINESS_MODULE_ON_HOST_NOT_UI_DEVICE'
            artifact = None
        else:
            # Fixed real toolchain invocation, not a caller-provided successful shell command.
            if not hap:
                raise ValueError('the current entry/default unsigned HAP path is required')
            artifact_path=_file(root,hap)
            expected_hap=root/'entry/build/default/outputs/default/entry-default-unsigned.hap'
            if artifact_path != expected_hap:
                raise ValueError('HAP path must match the actual entry/default assembleHap output')
            hvigor = Path('/Applications/DevEco-Studio.app/Contents/tools/hvigor/bin/hvigorw.js').resolve()
            if not hvigor.is_file():
                raise ValueError('real DevEco Hvigor and an expected HAP path are required')
            toolchain.append({'path': str(hvigor), 'sha256': sha256(hvigor.read_bytes())})
            node = _node()
            toolchain.append({'path': str(node), 'sha256': sha256(node.read_bytes())})
            command = [str(node), str(hvigor), 'assembleHap', '--mode', 'module', '-p', 'module=entry']
            from host_build_checkpoint import checkpoint
            checkpoint_result = checkpoint(root, work / 'build.log', command, timeout)
            exit_code = checkpoint_result['exit_code']
            files['build.log'] = (work / 'build.log').read_bytes()
            files['build-checkpoint.json'] = json_bytes(checkpoint_result)
            artifact = None
            try:
                artifact=archive_hap(root,work,artifact_path)
                files['compiled.hap']=(work/'compiled.hap').read_bytes()
            except (OSError, BadZipFile, ValueError):
                pass
            status = ('PASS' if artifact is not None else 'BLOCKED') if checkpoint_result['status']=='PASS' else checkpoint_result['status']
            detail = checkpoint_result
            scope = ('SYNTHETIC_SDK_FIXTURE_NOT_MIGRATED_APPLICATION' if kind == 'sdk-fixture'
                     else 'CURRENT_PROJECT_APP_BUILD_NOT_DEVICE_OR_VISUAL_ACCEPTANCE')
        if before != source_digest(root):
            status = 'FAIL'
            detail = {**detail, 'reason': 'production_inputs_changed_during_execution'}
        receipt = {'schema_version': 1, 'kind': 'contract-execution', 'execution_kind': kind,
                   'scope': scope, 'status': status, 'plan': ref, 'command': command,
                   'exit_code': exit_code, 'target_source_sha256': before,
                   'source_expectations_sha256': plan['source_expectations_sha256'],
                   'executor_sha256': plan['executor_sha256'], 'toolchain': toolchain,
                   'artifacts': {n: sha256(data) for n, data in files.items()},
                   'build_artifact_origin':hap if kind in {'app-build','sdk-fixture'} else None,
                   'build_artifact': artifact, 'detail': detail,
                   'runtime': 'SOURCE_SCENARIOS_EXECUTED' if kind == 'native-ui' else 'NOT_RUN',
                   'visual': 'NOT_VERIFIED', 'acceptance_complete': False,
                   'execution_purpose': 'UI_PREVIEW_ONLY' if ui_preview else 'NORMAL', 'ui_design_at_execution': design}
        # Write into the allocated execution folder, retaining failed/timeout observations too.
        for name, data in files.items():
            (work / name).write_bytes(data)
        (work / 'receipt.json').write_bytes(json_bytes(receipt))
        issued = _ref(root, work / 'receipt.json')
        append_event(folder, records, {'event': 'contract_execute', 'dispatch_id': plan['dispatch_id'],
                                     'plan': ref, 'receipt': issued})
        return {'status': status, 'scope': scope, 'receipt': issued,
                'runtime': receipt['runtime'], 'visual': receipt['visual'], 'acceptance_complete': False}


def assess(root, plan_path):
    root = root.resolve()
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        ref, plan, bindings, unit = _plan(root, records, plan_path)
        executions = []
        for event in records:
            if event.get('event') != 'contract_execute' or event.get('plan') != ref:
                continue
            receipt = _read_ref(root, event['receipt'])
            if (receipt.get('plan') != ref or receipt.get('target_source_sha256') != plan['target_source_sha256']
                    or receipt.get('source_expectations_sha256') != plan['source_expectations_sha256']
                    or receipt.get('executor_sha256') != plan['executor_sha256']):
                raise ValueError('execution receipt has foreign source, product or scope')
            directory = _file(root, event['receipt']['path']).parent
            for name, expected in receipt['artifacts'].items():
                if Path(name).name != name:
                    raise ValueError('invalid execution artifact')
                checked_artifact(directory / name, expected)
            for tool in receipt['toolchain']:
                checked_artifact(Path(tool['path']), tool['sha256'])
            if receipt['build_artifact']:
                checked_artifact(_file(root, receipt['build_artifact']['path']), receipt['build_artifact']['sha256'])
            if receipt['execution_kind'] == 'host-unit':
                try:
                    result = _business_result((directory / 'stdout.log').read_bytes(),
                                             plan['source_expectations']['scenarios'], receipt['exit_code'])
                except (ValueError, TypeError):
                    if receipt['status'] != 'FAIL':
                        raise ValueError('invalid host output cannot be a passing receipt')
                else:
                    interrupted = receipt['status'] == 'FAIL' and receipt['detail'].get('reason') in {
                        'TimeoutExpired','OSError','ValueError','TypeError','JSONDecodeError'}
                    if not interrupted and (result != receipt['detail'] or result['status'] != receipt['status']):
                        raise ValueError('host assertions disagree with archived observations')
            elif receipt['execution_kind'] in {'sdk-fixture', 'app-build'}:
                from host_build_checkpoint import replay_build
                replay = replay_build(root, directory / 'build-checkpoint.json')
                if receipt['status'] == 'PASS' and (replay['status'] != 'PASS' or not receipt['build_artifact']):
                    raise ValueError('build verdict disagrees with real checkpoint and HAP')
            elif receipt['execution_kind'] == 'native-ui':
                from .contract_device import replay
                if replay(root, directory, plan, bindings, receipt['detail']) != receipt['status']:
                    raise ValueError('native execution disagrees with original device evidence')
            else:
                raise ValueError('untrusted execution kind')
            executions.append({'receipt': event['receipt'], 'kind': receipt['execution_kind'],
                               'status': receipt['status'], 'scope': receipt['scope']})
        # Preserve raw G0 findings, and distinguish shape inference from confirmed defects.
        from .ios_ui_dispatch import read_completed
        completed = read_completed(root, records, plan['dispatch_id'])
        original = deepcopy(completed['failure_findings']) if completed else []
        pending_shape = [r for r in original if r['code'] == 'page_ui_contract_unbound']
        blockers = [r for r in original if r['code'] != 'page_ui_contract_unbound']
        kinds = {r['kind'] for r in executions if r['status'] == 'PASS'}
        status = readiness(executions,blockers)
        from .ui_design_review import unit_status
        design = unit_status(root, records, plan['dispatch_id'])
        return {'schema_version': 1, 'kind': 'contract-conversion-assessment', 'status': status, 'ui_design': design,
                'plan': ref, 'required_states': plan['required_states'],
                'source_expectations_sha256': plan['source_expectations_sha256'],
                'obligations': sorted(plan['source_expectations']['obligations']),
                'native_pending': plan['source_expectations']['native_pending'],
                'pending': plan['pending'], 'execution_receipts': executions,
                'original_g0_status': completed['status'] if completed else 'NOT_RUN',
                'original_machine_findings': original, 'confirmed_blockers': blockers,
                'static_inference_pending': pending_shape,
                'runtime': 'SOURCE_SCENARIOS_PASSED' if 'native-ui' in kinds else 'NOT_RUN',
                'visual': 'NOT_VERIFIED', 'acceptance_complete': False,
                'g1_policy_changed': False, 'full_verify_policy_changed': False}


def next_steps(root):
    """Normal Stage-1 scheduling consumes explicit contracts without washing G1."""
    root = root.resolve()
    from .ios_inventory_resolution import INPUTS_INDEX, CANONICAL_INVENTORY
    if not any((root/name).exists() or (root/name).is_symlink() for name in (INPUTS_INDEX,CANONICAL_INVENTORY)):
        return None  # A legacy/empty project keeps its existing incomplete JSON result.
    folder = dispatch_root(root)
    with locked(folder):
        records = events(folder)
        try:
            _, inventory, raw_inventory = load_inventory_bytes(root, None)
        except (OSError,ValueError,KeyError,TypeError):
            # The original strict G1/summary reports the invalid authority. Do not
            # introduce a contract strategy or grant an action without approval.
            return None
    selected = [u for u in inventory['units'] if u.get('required') is not False]
    if not any(u.get('page_ui_contract', {}).get('implementation_policy') == POLICY for u in selected):
        return None
    units = []
    for unit in selected:
        name = unit['unit_id']
        if unit.get('page_ui_contract', {}).get('implementation_policy') != POLICY:
            from .ios_ui_dispatch import attempts_for_inventory, current_g0
            attempts, _ = attempts_for_inventory(root, records, sha256(raw_inventory))
            current = current_g0(root, records, attempts.get(name, []))
            units.append({'unit_id': name, 'policy': 'legacy', 'status': current['status'] if current else 'NOT_RUN',
                          'next_action': 'legacy_g1', 'can_execute': bool(current and current['status'] in {'PASS','SOURCE_ONLY'})})
            continue
        plans = [r for r in records if r.get('event') == 'contract_plan'
                 and r.get('dispatch_id', '').startswith(name + '.attempt-')]
        if not plans:
            units.append({'unit_id': name, 'status': 'NOT_RUN', 'next_action': 'implement_and_bind_contract',
                          'can_execute': False})
            continue
        try:
            result = assess(root, plans[-1]['plan']['path'])
        except (OSError, ValueError, TypeError, KeyError) as exc:
            units.append({'unit_id': name, 'status': 'STALE', 'next_action': 'rebind_current_contract',
                          'can_execute': False, 'detail': str(exc)})
            continue
        kinds = {r['kind'] for r in result['execution_receipts'] if r['status'] == 'PASS'}
        design = result['ui_design']
        if result['status'] == 'REPAIR_REQUIRED':
            action = 'repair_confirmed_contract_defect'
        elif design['policy'] and design['status'] != 'DESIGN_REVIEWED':
            action = 'implement_or_review_ui_design'
        elif result['status']=='EVIDENCE_BLOCKED':
            action = 'resolve_contract_environment_or_evidence'
        elif 'app-build' not in kinds:
            action = 'build_current_contract_hap'
        elif not kinds & {'host-unit','native-ui'}:
            action = 'run_source_bound_native_or_business_checks'
        else:
            action = 'run_signed_runtime_and_visual_verification'
        units.append({'unit_id': name, 'status': result['status'], 'next_action': action,
                      'plan': result['plan'], 'can_execute': (result['status'] not in {'REPAIR_REQUIRED','EVIDENCE_BLOCKED'}
                        and (not design['policy'] or design['status'] == 'DESIGN_REVIEWED')),
                      'runtime': 'NOT_RUN', 'visual': 'NOT_RUN',
                      'original_g0_status': result['original_g0_status']})
    actionable = next((row for row in units if row['next_action'] not in {
        'legacy_g1', 'run_signed_runtime_and_visual_verification'}), None)
    action = actionable['next_action'] if actionable else 'run_signed_runtime_and_visual_verification'
    return {'schema_version': 1, 'scope': 'CONVERSION_ONLY', 'status': 'PENDING',
            'next_action': action, 'units': units, 'required_units': len(selected),
            'runtime': 'NOT_RUN', 'visual': 'NOT_RUN', 'acceptance_complete': False,
            'all_contract_builds_verified': bool(units) and all(row['status'] in {
                'PASS', 'SOURCE_ONLY', 'CODE_READY_RUNTIME_PENDING', 'BUILD_VERIFIED_RUNTIME_PENDING'} for row in units)}
