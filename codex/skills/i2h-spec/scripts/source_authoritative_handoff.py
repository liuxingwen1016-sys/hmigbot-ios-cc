"""Explicitly authorized conversion readiness; never strict runtime acceptance."""
from copy import deepcopy
from hashlib import sha256
import argparse
import json
from pathlib import Path
import re

MODE = 'source-authoritative'
STATUS = 'SOURCE_READY_RUNTIME_PENDING'
HANDOFF = 'spec/.i2h/source-authoritative-handoff.json'
POLICY = 'spec/.i2h/migration-policy.json'
SHA = re.compile(r'[a-f0-9]{64}')


def _encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()


def _read(path):
    def unique(items):
        out={}
        for key,value in items:
            if key in out:raise ValueError('duplicate handoff/input key: '+key)
            out[key]=value
        return out
    return json.loads(Path(path).read_bytes(),object_pairs_hook=unique)


def _path(root, relative):
    if not isinstance(relative,str) or not relative or Path(relative).is_absolute() or '..' in Path(relative).parts:
        raise ValueError('handoff evidence requires a project-relative path')
    path=(root/relative).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('handoff evidence escapes its project')
    return path


def _ref(root, relative):
    path=_path(root,relative)
    return {'path':path.relative_to(root).as_posix(),'sha256':sha256(path.read_bytes()).hexdigest()}


def _verify(root, reference):
    if (not isinstance(reference,dict) or set(reference)!={'path','sha256'}
            or not isinstance(reference['sha256'],str) or not SHA.fullmatch(reference['sha256'])):
        raise ValueError('invalid exact handoff evidence reference')
    if _ref(root,reference['path'])!=reference:raise ValueError('stale handoff evidence: '+reference['path'])
    return _path(root,reference['path'])


def authorization(root):
    """Require the current project policy and its exact issue-specific approval."""
    root=Path(root).resolve(strict=True);policy=_read(_path(root,POLICY))
    authority=policy.get('authority',{});acceptance=policy.get('acceptance',{});reporting=policy.get('reporting',{})
    if (type(policy.get('schema_version')) is not int or policy['schema_version']!=1 or policy.get('status')!='active_user_instruction'
            or not str(policy.get('approval_source','')).startswith('explicit-user:')
            or authority.get('conversion_basis')!='reviewed_current_ios_source'
            or authority.get('runtime_source_mismatch')!='record_and_continue'
            or authority.get('runtime_unknown_remains_unknown') is not True
            or policy.get('source_and_upstream_read_only') is not True
            or acceptance.get('source_based_progress_is_runtime_pass') is not False
            or acceptance.get('preserve_original_gate_results') is not True
            or reporting.get('final_conversion_report_must_include_ledger') is not True):
        raise ValueError('source-authoritative policy is absent or does not preserve runtime acceptance')
    approved=policy.get('current_tool_approval');approval=_read(_verify(root,approved))
    issue=approval.get('issue_id')
    if (type(approval.get('schema_version')) is not int or approval['schema_version']!=1 or not isinstance(issue,str) or not issue.strip()
            or approval.get('status')!='approved'
            or not str(approval.get('approval_source','')).startswith('explicit-user:')
            or not isinstance(approval.get('local_scope'),str) or not approval['local_scope'].strip()
            or approval.get('original_ios_read_only') is not True):
        raise ValueError('current issue has no explicit approved tool-repair receipt')
    report_ref=approval.get('approved_report');report=_read(_verify(root,report_ref))
    review=policy.get('current_tool_review')
    if (not isinstance(review,str) or Path(review).with_suffix('.json').as_posix()!=report_ref['path']
            or type(report.get('schema_version')) is not int or report['schema_version']!=1
            or report.get('id')!=issue or report.get('category')!='tool_capability_gap'
            or MODE not in json.dumps(report.get('proposed_fix',{}),ensure_ascii=False)):
        raise ValueError('approval does not bind the current source-first capability report')
    return {'mode':MODE,'issue_id':issue,'policy':_ref(root,POLICY),'approval':approved,
            'approved_report':report_ref,'review':_ref(root,review),
            'difference_ledger':_ref(root,reporting['machine_difference_ledger']),
            'difference_report':_ref(root,reporting['human_difference_ledger'])}


def source_inputs(root, inventory, manifest):
    """Check complete selected-source and compiler provenance without rescanning."""
    root=Path(root).resolve(strict=True);source=Path(inventory['project_root']).resolve(strict=True)
    target=inventory.get('target_input_sha256');selection=inventory.get('resources',{}).get('source_build_membership')
    if (not isinstance(target,str) or not SHA.fullmatch(target) or not isinstance(selection,dict)
            or type(selection.get('schema_version')) is not int or selection['schema_version']!=2 or selection.get('evidence_scope')!='observed_compiler_inputs'
            or selection.get('target_input_sha256',target)!=target
            or any(not isinstance(selection.get(k),str) or not selection[k].strip()
                   for k in ('project','target','architecture','configuration_destination'))):
        raise ValueError('source readiness needs the exact complete selected compiler context')
    members=[]
    for key in ('swift_source_files','clang_source_files'):
        values=selection.get(key)
        if not isinstance(values,list) or any(not isinstance(v,str) or not v for v in values) or len(values)!=len(set(values)):
            raise ValueError('selected compiler source membership is incomplete')
        members+=values
    projection=selection.get('swift_branch_projection')
    if not isinstance(projection,dict) or set(projection)!=set(selection['swift_source_files']):
        raise ValueError('selected Swift branch context is incomplete')
    rows=inventory.get('resources',{}).get('source_files')
    if not isinstance(rows,list) or not rows:raise ValueError('complete source inventory fingerprints are required')
    by_source={r.get('path'):r for r in rows}
    if len(by_source)!=len(rows) or set(members)-set(by_source):
        raise ValueError('compiler members are absent from the complete source fingerprint set')
    fingerprints={}
    def collect(value):
        if isinstance(value,list):
            for row in value:collect(row)
        elif isinstance(value,dict):
            if isinstance(value.get('contents_sha256'),str) and isinstance(value.get('path'),str):
                collect({'path':value['path']+'/Contents.json','sha256':value['contents_sha256']})
            name=next((value[k] for k in ('path','file','source') if isinstance(value.get(k),str)),None)
            checksum=value.get('sha256')
            if name and isinstance(checksum,str) and SHA.fullmatch(checksum):
                if name in fingerprints and fingerprints[name]!=checksum:raise ValueError('contradictory source fingerprints')
                actual=_ref(source,name)
                if actual['sha256']!=checksum:raise ValueError('current source/resource changed: '+name)
                fingerprints[name]=checksum
            for row in value.values():
                if isinstance(row,(dict,list)):collect(row)
    for key in ('source_files','interface_builder','catalogs','localization_sources','fonts','font_registrations','themes','standalone_assets'):
        collect(inventory.get('resources',{}).get(key,[]))
    for page in manifest['pages']:
        if page['source']['path'] not in set(members):raise ValueError('native subject is not a selected compiler member')
    compiler=[]
    for key in ('file_list','build_log'):
        ref=selection.get(key)
        if not isinstance(ref,dict) or not isinstance(ref.get('path'),str) or not isinstance(ref.get('sha256'),str):
            raise ValueError('compiler '+key+' provenance is missing')
        path=Path(ref['path']).expanduser()
        if not path.is_absolute():path=root/path
        if sha256(path.read_bytes()).hexdigest()!=ref['sha256']:raise ValueError('compiler evidence changed: '+key)
        compiler.append(deepcopy(ref))
    return {'target_input_sha256':target,'build_scope_sha256':sha256(_encoded(selection)).hexdigest(),
            'source_fingerprints':fingerprints,'compiler_evidence':compiler}


def _pending(root, manifest, report, auth):
    out={key:[] for key in ('native_facts','safe_area','form_layout','observations','source_obligations','failures')}
    for page in manifest['pages']:
        ident=page['id'];contract=report['page_contracts'][ident]['contract']
        for name,fact in sorted(contract['native_facts'].items()):
            if fact['status']=='unknown':out['native_facts'].append({'page_id':ident,'dimension':name,'record':deepcopy(fact)})
        for key in ('safe_area','form_layout'):
            for row in contract.get(key,{}).get('states',[]):
                if row.get('status')=='unknown':out[key].append({'page_id':ident,'state_id':row['id'],'record':deepcopy(row)})
        for row in page['observations']:
            if row['status']!='observed':out['observations'].append({'page_id':ident,'record':deepcopy(row)})
    for subject in report.get('source_surface',{}).get('subjects',[]):
        for duty in subject['review'].get('conditional_source_duties',[]):
            if duty['status']=='configured_without_visible_trigger':
                out['source_obligations'].append({'page_id':subject['page_id'],'duty':deepcopy(duty),
                    'pending':['mount_visibility'],'runtime_verified':False})
    original=_read(_verify(root,auth['approved_report'])).get('observed_gate')
    if original is not None:
        _verify(root,original['output'])
        out['failures'].append({'kind':'original_strict_gate','record':deepcopy(original)})
    receipts=[]
    folder=root/'spec/execution/ios-runtime-jobs'
    for path in sorted(folder.glob('*/result.json')) if folder.is_dir() else []:
        reference=_ref(root,path.relative_to(root).as_posix());receipts.append(reference)
        value=_read(path)
        if value.get('status') not in {'PASS','captured','complete'}:
            out['failures'].append({'kind':'capture_job','reference':reference,'record':value})
    return out,receipts


def build(root):
    """Build the complete deterministic source handoff, with pending intact."""
    root=Path(root).resolve(strict=True);auth=authorization(root)
    from spec_authoring import MANIFEST,EVIDENCE,check
    manifest=_read(_path(root,MANIFEST));report=check(root,root/MANIFEST,source_authoritative=True)
    inventory=_read(_path(root,EVIDENCE));scope=source_inputs(root,inventory,manifest)
    pending,receipts=_pending(root,manifest,report,auth)
    specs=[_ref(root,row['spec']['path']) for row in [*manifest['pages'],*manifest['features']]]
    specs += [_ref(root,'spec/baseline/'+name) for name in ('ui-manifest.md','feature-index.md','feature-base.md')]
    observations=[{'page_id':p['id'],'states':deepcopy(p['observations'])} for p in manifest['pages']]
    runtime_meta=[]
    for page in manifest['pages']:
        folder=root/'spec/baseline/ui-snapshots'/page['id']
        for path in sorted(folder.glob('*meta.json')) if folder.is_dir() else []:
            runtime_meta.append(_ref(root,path.relative_to(root).as_posix()))
    differences=_read(_verify(root,auth['difference_ledger']))
    ids=[row.get('id') for row in differences.get('items',[])]
    if any(not isinstance(i,str) or not i for i in ids) or len(ids)!=len(set(ids)):
        raise ValueError('difference ledger must preserve unique explicit IDs')
    from spec_authoring import _features
    feature_acceptance=[{'feature_id':f['id'],'acceptance':deepcopy(f['acceptance'])} for f in _features(root)]
    return {'schema_version':1,'mode':MODE,'status':STATUS,'source_ready':True,'runtime_verified':False,
        'target_input_sha256':scope['target_input_sha256'],'authorization':auth,
        'inputs':{**scope,'author':_ref(root,MANIFEST),'inventory':_ref(root,EVIDENCE),
            'semantics':_ref(root,'spec/.i2h/ios-page-semantics.json'),'specs':specs,
            'pages':[{'page_id':p['id'],'source':deepcopy(p['source']),'spec':p['spec']} for p in manifest['pages']],
            'feature_acceptance':feature_acceptance,'actions_sha256':sha256(_encoded(report['actions'])).hexdigest(),
            'source_surface_sha256':sha256(_encoded(report.get('source_surface'))).hexdigest(),
            'observations':observations,'runtime_metadata':runtime_meta,'capture_receipts':receipts,
            'difference_ids':ids,'difference_ledger':auth['difference_ledger'],'difference_report':auth['difference_report']},
        'pending':pending,'pending_sha256':sha256(_encoded(pending)).hexdigest(),
        'acceptance_boundary':'Conversion source-ready only; strict/native/target runtime acceptance is not complete.'}


def write(root):
    root=Path(root).resolve(strict=True);payload=build(root)
    from runtime_view import atomic_json
    atomic_json(root/HANDOFF,payload)
    return payload


def load(root):
    root=Path(root).resolve(strict=True);stored=_read(_path(root,HANDOFF));current=build(root)
    if _encoded(stored)!=_encoded(current):raise ValueError('source-authoritative handoff is stale or altered; preserve pending and rebuild explicitly')
    return stored


def conversion_check(root, manifest=None):
    root=Path(root).resolve(strict=True)
    from spec_authoring import MANIFEST,check
    path=root/HANDOFF
    if not path.exists() and not path.is_symlink():return check(root,Path(manifest) if manifest else root/MANIFEST)
    payload=load(root)
    report=check(root,Path(manifest) if manifest else root/MANIFEST,source_authoritative=True)
    return {**report,'source_authoritative_handoff':_ref(root,HANDOFF),
            'source_authoritative_pending':deepcopy(payload['pending'])}


def bind_inventory(report, inventory):
    if not isinstance(report,dict) or not isinstance(inventory,dict):
        raise ValueError('source-first report/inventory must be objects')
    if 'source_authoritative_handoff' not in report:
        if report.get('status')==STATUS or any(k in inventory for k in ('source_authoritative_handoff','source_authoritative_pending')):
            raise ValueError('source-first typed binding is incomplete')
        return inventory
    if report.get('status')!=STATUS or 'source_authoritative_pending' not in report:
        raise ValueError('source-first report has no complete pending binding')
    inventory['source_authoritative_handoff']=deepcopy(report['source_authoritative_handoff'])
    inventory['source_authoritative_pending']=deepcopy(report['source_authoritative_pending'])
    return inventory


def validate_inventory(root, inventory):
    if not isinstance(inventory,dict):raise ValueError('source-first inventory must be an object')
    root=Path(root).resolve(strict=True);path=root/HANDOFF
    if not path.exists() and not path.is_symlink():
        if any(k in inventory for k in ('source_authoritative_handoff','source_authoritative_pending')):
            raise ValueError('typed source-first inventory has no current handoff')
        return None
    payload=load(root)
    if (inventory.get('source_authoritative_handoff')!=_ref(root,HANDOFF)
            or _encoded(inventory.get('source_authoritative_pending'))!=_encoded(payload['pending'])):
        raise ValueError('source-first inventory dropped or altered the current handoff/pending binding')
    return payload


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('write','check'))
    parser.add_argument('--project-root',type=Path,default=Path.cwd())
    args=parser.parse_args(argv)
    try:
        value=write(args.project_root) if args.command=='write' else load(args.project_root)
        print(json.dumps(value,ensure_ascii=False,indent=2))
    except (OSError,KeyError,TypeError,ValueError) as error:
        parser.exit(2,'Source-authoritative handoff BLOCKED: '+str(error)+'\n')
    return 0


if __name__=='__main__':raise SystemExit(main())
