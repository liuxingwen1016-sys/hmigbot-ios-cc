from __future__ import annotations
import json,re
from pathlib import Path
from .stage1_contract import digest, source_digest, source_input_files


_NAME = r"[A-Za-z_$][\w$]*"
_ACTION_CALL = re.compile(rf"\s*(?P<returned>return\s+)?this\s*\.\s*(?P<member>{_NAME})"
                          rf"(?:\s*\.\s*(?P<method>{_NAME}))?\s*\([^(){{}}]*\)")


def _calls_in_order(body):
    """Follow direct statement calls without inferring which branch executes."""
    offset = 0
    while match := _ACTION_CALL.match(body, offset):
        tail = re.match(r"[ \t]*(?:;|\r?\n|$)", body[match.end():])
        if tail is None:
            break
        yield tuple(name for name in (match["member"], match["method"]) if name)
        if match["returned"]:
            break
        offset = match.end() + tail.end()


def _action_problem(root, sources, request):
    # These helpers also serve the approved UI delivery gate.
    from .ios_ui_delivery_gate import _block, _code, _component_bodies
    from .ui_safearea_foreground import local_imports

    file, symbol, effect = (request.get(key) for key in ("owner_file", "owner_symbol", "effect_call"))
    if not all(isinstance(value, str) and value for value in (file, symbol, effect)):
        return "action contract requires an owner file, owner symbol and effect call"
    if file not in sources:
        return "action owner file is missing from production source"
    effect = re.sub(r"\s+", "", effect.strip().removesuffix("("))
    if not re.fullmatch(rf"this\.{_NAME}(?:\.{_NAME})?", effect):
        return "effect call must identify one explicit this.method or this.field.method"
    owner, _, handler = symbol.rpartition(".")
    code = {}

    def top_level_matches(pattern, body):
        return [match for match in re.finditer(pattern, body)
                if body.count("{", 0, match.start()) == body.count("}", 0, match.start())]

    def method(body, name):
        declarations = top_level_matches(
            rf"(?<![\w.$]){re.escape(name)}\s*\([^)]*\)\s*(?::\s*[\w.<>,\[\] |]+)?\s*\{{", body
        )
        return _block(body, declarations[0].end()) if len(declarations) == 1 else None

    def component(ref, name):
        if ref not in code:
            code[ref] = _code(sources[ref])
        bodies = _component_bodies(code[ref])
        if not name and len(bodies) == 1:
            name = next(iter(bodies))
        if not name or len(re.findall(rf"\b(?:struct|class)\s+{re.escape(name)}(?![\w$])", code[ref])) != 1:
            return None
        return bodies.get(name)

    body = component(file, owner)
    if body is None or method(body, handler) is None:
        return "action owner or handler declaration is missing or ambiguous"
    build = method(body, "build") or ""
    target = re.escape(handler)
    invocation = rf"this\s*\.\s*{target}\s*\([^()]*\)"
    binding = rf"\.\s*onClick\s*\(\s*\([^()]*\)\s*=>\s*(?:\{{\s*{invocation}\s*;?\s*\}}|{invocation})\s*\)"
    if re.search(r"\b(?:if|switch|while|for)\s*\(", build) or not re.search(binding, build):
        return "handler is missing an explicit onClick binding in the owning build"
    wanted = tuple(effect.split(".")[1:])

    def trace(ref, name, method_body, called_method, hops, visited):
        node = (ref, name, called_method)
        if node in visited:
            return False
        statement = method(method_body, called_method) or ""
        for steps in _calls_in_order(statement):
            if steps == wanted:
                return True
            if hops == 0:
                continue
            if len(steps) == 1:
                if trace(ref, name, method_body, steps[0], hops - 1, visited | {node}):
                    return True
                continue
            field, called = steps
            fields = top_level_matches(rf"(?m)^[ \t]*(?:(?:public|private|protected|readonly)\s+)*"
                                       rf"{re.escape(field)}\s*:\s*({_NAME})\b", method_body)
            if len(fields) != 1:
                continue
            controller = fields[0][1]
            imported = local_imports(root, root / ref, sources[ref]).get(controller)
            next_ref, next_name = (imported[0].relative_to(root).as_posix(), imported[1]) if imported else (ref, controller)
            if next_ref in sources and (next_body := component(next_ref, next_name)) is not None:
                if trace(next_ref, next_name, next_body, called, hops - 1, visited | {node}):
                    return True
        return False

    return None if trace(file, owner, body, handler, 2, set()) else (
        "effect is unresolved within two calls through this methods and explicitly typed local controllers"
    )

def _strip(text):
    text=re.sub(r'//.*?$|/\*.*?\*/','',text,flags=re.M|re.S)
    return re.sub(r"(['\"])(?:\\.|(?!\1).)*\1", "''", text, flags=re.S)

def _method(text, symbol):
    name=symbol.split('.')[-1]
    # Match a declaration, never a `this.foo()` call in an earlier method.
    m=re.search(r'(?<![\w.])'+re.escape(name)+r'\s*\([^)]*\)\s*\{',text)
    if not m:return ''
    i=m.end(); depth=1
    while i<len(text) and depth:
        if text[i]=='{':depth+=1
        elif text[i]=='}':depth-=1
        i+=1
    return text[m.end():i-1]

def check_requirements(root: Path | str, contract_path: Path | str) -> dict:
    root = Path(root).resolve()
    cp = Path(contract_path)
    contract = json.loads(cp.read_text(encoding='utf-8'))
    if not isinstance(contract, dict) or 'units' in contract:
        raise ValueError('expected a Stage 1 wiring contract. UI delivery inventories require approval')
    errors=[]
    ledger=root/'spec/decision-ledger.md'
    if ledger.exists():
        m=re.search(r'contract_sha256.{0,100}?([0-9a-f]{64})',ledger.read_text(encoding='utf-8'),re.I)
        if m and m.group(1) != digest(cp).split(':', 1)[-1]:
            errors.append({'id':'frozen','reason':'frozen contract digest does not match current contract'})
    sources = {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8", errors="ignore")
               for p in source_input_files(root) if p.suffix in {".ets", ".ts"}}
    files = {ref: _strip(source) for ref, source in sources.items()}
    for req in contract.get('required_mounts',[]):
        rid=req.get('id','mount'); owner=req.get('owner_file'); comp=req.get('component_file')
        text=files.get(owner,''); ctext=files.get(comp,'')
        ok=True; reason=''
        if not text or not ctext: ok=False; reason='source file missing'
        # Component must be imported under the binding used by its call.
        symbol=req.get('component_symbol','').split('.')[-1]; bound=symbol
        im=re.search(r'import\s*\{([^}]*)\}\s*from\s*[\'\"](?:\./)?[^\'\"]*[\'\"]',text)
        imports=[]
        if im:
            for item in im.group(1).split(','):
                parts=item.strip().split()
                if parts: imports.append((parts[0],parts[-1] if len(parts)>=3 and parts[-2]=='as' else parts[0]))
            for original,alias in imports:
                if original==symbol: bound=alias
        owner_method=_method(text,req.get('owner_symbol',''))
        if not imports or not any(original==symbol for original,alias in imports): ok=False; reason='required component import is not bound'
        if not re.search(r'\b'+re.escape(bound)+r'\s*\(',owner_method): ok=False; reason='required component is not mounted from reachable builder'
        # Invocation of a builder itself must be present in the parent render body.
        builder=req.get('owner_symbol','').split('.')[-1]
        if builder and not re.search(r'\bthis\s*\.\s*'+re.escape(builder)+r'\s*\(',text): ok=False; reason='required builder is not called'
        if not ok: errors.append({'id':rid,'reason':reason or 'required mount unresolved'})
    for req in contract.get('required_actions',[]):
        if reason := _action_problem(root, sources, req):
            errors.append({"id": req.get("id", "action"), "reason": reason})
    return {'status':'PASS' if not errors else 'FAIL','errors':errors,'source_sha256':source_digest(root)}

def assert_case(layout: dict, case: dict):
    def walk(node, visible=True):
        attrs=node.get('attributes',{}); now=visible and str(attrs.get('visible','true')).lower()!='false'
        yield node,now
        for child in node.get('children',[]): yield from walk(child,now)
    nodes=list(walk(layout)); visible=[n for n,v in nodes if v]
    # A tab label is navigation chrome, not proof that the selected page
    # content rendered. Exclude text beneath TabBar for content assertions.
    def content_nodes(node, visible=True, inside_tab=False):
        attrs=node.get('attributes', {})
        visible = visible and str(attrs.get('visible', 'true')).lower() != 'false'
        in_tab = inside_tab or attrs.get('type') == 'TabBar'
        if visible and not in_tab:
            yield node
        for child in node.get('children', []):
            yield from content_nodes(child, visible, in_tab)
    texts={str(n.get('attributes',{}).get('text','')) for n in content_nodes(layout)}
    for wanted in case.get('content_text',[]):
        if wanted not in texts: raise ValueError(f'content not visible: {wanted}')
    selected=case.get('selected_tab')
    if selected:
        def subtree_text(node):
            vals=[str(node.get('attributes',{}).get('text',''))]
            for ch in node.get('children',[]): vals += subtree_text(ch)
            return vals
        if not any(n.get('attributes',{}).get('selected') in (True,'true','1') and selected in subtree_text(n) for n,v in nodes if v): raise ValueError('wrong selected tab')
    has_tab=any(n.get('attributes',{}).get('type')=='TabBar' for n in visible)
    if case.get('no_tab_bar') and has_tab: raise ValueError('tab bar unexpectedly present')

def main(argv=None):
    import argparse
    ap=argparse.ArgumentParser(); ap.add_argument('--project-root',required=True); ap.add_argument('--contract',required=True); ap.add_argument('--output')
    ns=ap.parse_args(argv); result=check_requirements(ns.project_root,ns.contract); print(json.dumps(result,ensure_ascii=False,indent=2)); return 0 if result['status']=='PASS' else 1
