"""Optional, explicit relative host chains; no SDK-specific traversal catalogue.

Plan validates the source host and link identities. Execute checks each declared
constructor/BuilderParam edge using the existing readers. A relative structural
proof never claims that the application's root factory or runtime was exercised.
"""
from pathlib import Path, PurePosixPath
import re

from .ios_ui_delivery_gate import IDENTIFIER, _code, _component_bodies, _method, _native_live_body, _project_file
from .ui_safearea_foreground import _arguments, local_imports, closing_delimiter
from .ui_navigation_wiring import reachable_render_calls, _BUILDER, _content_callback_builder

NODE_FIELDS = {'file','symbol','member','kind'}


def _node(value):
    if not isinstance(value,dict) or set(value)!=NODE_FIELDS:
        raise ValueError('host chain node needs exact file/symbol/member/kind')
    path=value['file']
    if (not isinstance(path,str) or not path or PurePosixPath(path).is_absolute()
            or '..' in PurePosixPath(path).parts or '\\' in path or ':' in path
            or PurePosixPath(path).as_posix()!=path
            or PurePosixPath(path).suffix!='.ets' or any(ord(c)<32 for c in path)):
        raise ValueError('host chain file must be a bounded project-relative ETS path')
    if any(not isinstance(value[n],str) or re.fullmatch(IDENTIFIER,value[n]) is None for n in ('symbol','member')):
        raise ValueError('host chain requires concrete owner and member identities')
    if not isinstance(value['kind'],str) or value['kind'] not in {'builder','parameter'}:
        raise ValueError('host chain node kind must be builder or parameter')
    return value


def validate_chain(slot,output):
    if not isinstance(slot,dict) or not isinstance(output,dict):
        raise ValueError('host chain needs a concrete integration and output')
    chain=slot.get('host_chain')
    if (not isinstance(chain,dict) or set(chain)!={'schema_version','links'}
            or type(chain['schema_version']) is not int or chain['schema_version']!=1
            or not isinstance(chain['links'],list) or not 1<=len(chain['links'])<=16):
        raise ValueError('host_chain requires schema_version=1 and 1..16 explicit links')
    if not isinstance(slot.get('host_builder'),str):
        raise ValueError('host chain needs its concrete source host builder')
    owner,_,builder=slot['host_builder'].rpartition('.')
    current={'file':slot.get('host_file'),'symbol':owner or slot.get('host_symbol'),
             'member':builder,'kind':'builder'}
    _node(current)
    seen={tuple(current[k] for k in sorted(NODE_FIELDS))}
    for link in chain['links']:
        if not isinstance(link,dict):
            raise ValueError('host chain links must be objects')
        if link.get('kind')=='parameter':
            if set(link)!={'kind','consumer','parameter','binder','provider'}:
                raise ValueError('parameter link needs consumer/parameter/binder/provider')
            consumer,binder,provider=(_node(link[k]) for k in ('consumer','binder','provider'))
            if consumer!=current or binder['kind']!='builder':
                raise ValueError('host chain consumer is disconnected from the previous provider')
            if (not isinstance(link['parameter'],str) or re.fullmatch(IDENTIFIER,link['parameter']) is None
                    or consumer['kind']=='parameter' and link['parameter']!=consumer['member']):
                raise ValueError('host chain parameter identity mismatch')
            if (provider['file'],provider['symbol'])!=(binder['file'],binder['symbol']):
                raise ValueError('this-bound callback provider must belong to its real binder owner')
            current=provider
        elif link.get('kind')=='render':
            if set(link)!={'kind','from','to'}:
                raise ValueError('render link needs exact from/to nodes')
            start,end=(_node(link[k]) for k in ('from','to'))
            if start!=current or start['kind']!='builder' or end['kind']!='builder' or end['member']!='build':
                raise ValueError('render chain is disconnected or does not enter the real component build')
            current=end
        else:
            raise ValueError('unsupported host chain link kind')
        identity=tuple(current[k] for k in sorted(NODE_FIELDS))
        if identity in seen:
            raise ValueError('cyclic host chain')
        seen.add(identity)
    expected={'file':output.get('file'),'symbol':output.get('symbol'),
              'member':output.get('builder','build'),'kind':'builder'}
    if current!=expected or slot.get('child_symbol')!=output.get('symbol'):
        raise ValueError('host chain must terminate at the exact approved child owner')
    return chain


def _parameter(component,name):
    return re.search(rf'@BuilderParam\s+(?:(?:private|protected|public)\s+)?{re.escape(name)}\s*:',component) is not None


def _live(component):
    return _native_live_body(component)


def _calls(component,member):
    return list(reachable_render_calls(_live(component),member))


def _properties(arguments):
    fields={}
    parts=list(_arguments(arguments))
    if len(parts)!=1 or not parts[0].startswith('{') or not parts[0].endswith('}'):
        return None
    for item in _arguments(parts[0][1:-1]):
        key,sep,value=item.partition(':')
        if item.strip() and not sep:
            return None  # A spread/shorthand is not proof that a required slot is absent.
        if sep:
            key=key.strip().strip('\"\'')
            if key in fields:
                raise ValueError('duplicate constructor parameter in host chain')
            fields[key]=value.strip()
    if '' in fields:
        return None
    return fields


def _forward(value,member):
    """Literal member reference or a single actual forwarding call; no event body."""
    value=value.strip()
    if re.fullmatch(rf'this\s*\.\s*{re.escape(member)}',value):
        return True,False
    if re.fullmatch(r'this\s*\.\s*[A-Za-z_$][\w$]*',value):
        raise ValueError('constructor callback names a different member')
    arrow=re.match(r'^\(([^()]*)\)\s*(?::\s*void\s*)?=>\s*',value)
    if not arrow:
        return False,True
    body=value[arrow.end():].strip()
    if body.startswith('{') and body.endswith('}'):
        body=body[1:-1].strip()
    body=re.sub(r'^return\s+','',body).strip().removesuffix(';').strip()
    head=re.match(r'this\s*\.\s*([A-Za-z_$][\w$]*)\s*\(',body)
    if not head or closing_delimiter(body,head.end(),'(',')')!=len(body)-1:
        return False,True
    if head[1]!=member:
        raise ValueError('constructor callback delegates to a different member')
    names=[p.split(':',1)[0].strip() for p in _arguments(arrow[1]) if p.strip()]
    arguments=[p.strip() for p in _arguments(body[head.end():-1]) if p.strip()]
    if names and not arguments:
        raise ValueError('required callback input was discarded')
    return True,names!=arguments


def inspect_chain(root,slot,output):
    chain=validate_chain(slot,output)
    root=Path(root).resolve()
    sources,components,imports={},{},{}
    pending=[]
    def component(node):
        file=_project_file(root,node['file'])
        if file not in sources:
            sources[file]=file.read_text(encoding='utf-8')
            components[file]=_component_bodies(_code(sources[file]))
            imports[file]=local_imports(root,file,sources[file])
        body=components[file].get(node['symbol'])
        if body is None:
            raise ValueError('declared host chain owner is not present: '+node['symbol'])
        if node['kind']=='parameter':
            if not _parameter(body,node['member']):
                raise ValueError('declared BuilderParam is absent on its real owner')
        elif (not (_method(body,node['member']) or '').strip()
              or node['member']!='build' and node['member'] not in set(_BUILDER.findall(body))):
            raise ValueError('declared rendering builder is absent, empty or an ordinary method')
        return file,body
    def constructors(start,target):
        file,body=component(start)
        component(target)
        found=[]
        for name,args,_ in _calls(body,start['member']):
            resolved=imports[file].get(name,(file,name))
            if resolved==(_project_file(root,target['file']),target['symbol']):
                found.append(args)
        if not found:
            raise ValueError('declared constructor is not on the real rendering path')
        if len(found)>1:
            pending.append({'reason':'multiple_constructor_instances','owner':start})
        scope=_method(_live(body),start['member']) or ''
        if re.search(r'\b(?:if|switch|ForEach|LazyForEach|Repeat)\b',scope):
            pending.append({'reason':'conditional_state_selection_requires_execution','owner':start})
        return found
    first={'file':slot['host_file'],'symbol':slot['host_builder'].rpartition('.')[0] or slot.get('host_symbol'),
           'member':slot['host_builder'].rpartition('.')[2],'kind':'builder'}
    _,root_body=component(first)
    root_calls=_calls(root_body,'build')
    if first['member']!='build' and not any(name=='this.'+first['member'] for name,_,_ in root_calls):
        raise ValueError('source host content builder is not consumed by its build path')
    if slot.get('mount') in {'bindSheet','bindContentCover'}:
        actual=any(modifier==slot['mount'] and _content_callback_builder(name,modifier,args,_live(root_body),
                   set(_BUILDER.findall(root_body)))==first['member']
                   for name,_,mods in root_calls for modifier,args in mods)
        if not actual:
            raise ValueError('source host no longer binds its declared modal content builder')
    previous=None
    for index,link in enumerate(chain['links']):
        if link['kind']=='render':
            constructors(link['from'],link['to'])
        else:
            consumer,binder,provider=(link[k] for k in ('consumer','binder','provider'))
            _,consumer_body=component(consumer)
            component(provider)
            if not _parameter(consumer_body,link['parameter']):
                raise ValueError('consumer does not declare its claimed BuilderParam')
            if consumer['kind']=='builder':
                if not any(name=='this.'+link['parameter'] for name,_,_ in _calls(consumer_body,consumer['member'])):
                    raise ValueError('BuilderParam is not consumed on the actual rendering path')
            elif previous is None or previous.get('provider')!=consumer:
                raise ValueError('forwarded parameter has no preceding proven consumer')
            values=constructors(binder,{**consumer,'member':'build','kind':'builder'})
            matched=0
            for args in values:
                fields=_properties(args)
                if fields is None:
                    pending.append({'reason':'dynamic_constructor_parameters','link':index})
                    continue
                if link['parameter'] not in fields:
                    raise ValueError('actual constructor omitted the required BuilderParam')
                value=fields[link['parameter']]
                if value in {'undefined','null','false','true','0',''}:
                    raise ValueError('required BuilderParam is not an actual callback')
                found,uncertain=_forward(value,provider['member'])
                if not found:
                    pending.append({'reason':'callback_delegation_requires_execution','link':index})
                else:
                    matched+=1
                    if uncertain:pending.append({'reason':'transformed_callback_input','link':index})
            if not matched and not pending:
                raise ValueError('required callback was not supplied')
        previous=link
    return {'schema_version':1,'scope':'RELATIVE_SOURCE_HOST_CHAIN','status':'UNRESOLVED' if pending else 'BOUND',
            'pending':pending,'dependency_files':[p.relative_to(root).as_posix() for p in sorted(sources)],
            'runtime_verified':False,'app_root_verified':False}
