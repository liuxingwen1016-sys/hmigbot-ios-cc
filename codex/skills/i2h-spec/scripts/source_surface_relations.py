"""Bounded schema-2 source relations; no registry writes or scope approvals.

The original schema-1/direct core is untouched. This module lazily reuses its
owning-declaration lexer and full-selector parser rather than another parser.
Feature ownership is a separate, explicit second phase after source loading.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re


def _core():
    import source_surface_applicability
    return source_surface_applicability


def _unsupported(code, detail, subjects=()):
    core = _core()
    handler = getattr(core, '_capability_error', None)
    if handler:
        handler(code, detail, list(subjects))
    core._error('unsupported ' + code + ': ' + detail)


def _refs(values):
    seen, result = set(), []
    for value in values:
        key = _core().encoded(value)
        if key not in seen:
            result.append(deepcopy(value));seen.add(key)
    return result


def _build(build_scope, expected):
    c = _core()
    if (not isinstance(build_scope, dict) or build_scope.get('schema_version') != 2
            or build_scope.get('evidence_scope') != 'observed_compiler_inputs'
            or any(not c._text(build_scope.get(k)) for k in
                   ('project', 'target', 'architecture', 'configuration_destination'))
            or not isinstance(build_scope.get('target_input_sha256'), str)
            or not c.SHA.fullmatch(build_scope['target_input_sha256'])):
        c._error('relation requires the current complete selected compiler context')
    for key in ('clang_source_files', 'swift_source_files'):
        c._strings(build_scope.get(key), 'selected ' + key)
    projection = build_scope.get('swift_branch_projection')
    if not isinstance(projection, dict) or set(projection) != set(build_scope['swift_source_files']):
        c._error('relation needs the complete selected Swift branch projection')
    if expected != sha256(c.encoded(build_scope)).hexdigest():
        c._error('relation build scope fingerprint is stale')
    return set(build_scope['clang_source_files']) | set(build_scope['swift_source_files'])


def _selected(source, row, selected):
    c = _core()
    if not isinstance(row, dict) or not c._text(row.get('view_name')):
        c._error('relation needs a named owning declaration')
    c._source(source, row['source'])
    if row['source']['path'] not in selected:
        c._error('relation declaration is not a selected compiler source member')


def _selector(value):
    if (not isinstance(value, str) or not re.fullmatch(
            r'[+-]?[A-Za-z_]\w*(?::(?:[A-Za-z_]\w*:)*)?|[A-Za-z_]\w*\((?:(?:[A-Za-z_]\w*):)*\)', value)):
        _core()._error('relation needs a complete supported selector')
    return value.lstrip('+-').split('(', 1)[0].split(':', 1)[0]


def _method(source, row, selector, anchor=None):
    c = _core();base = _selector(selector)
    language = 'swift' if Path(row['source']['path']).suffix == '.swift' else 'objc'
    code, direct = c._owning_code(source, row, re.escape(base))
    from ios_declaration_scope import lex_swift
    raw = lex_swift(c._path(source, row['source']['path']).read_text(encoding='utf-8')).uncommented
    method = c._select_method(c._method_records(code, raw, base, direct, language), selector, language)
    if anchor is not None:
        c._source(source, anchor)
        if not c._inside(anchor, row['source']):
            c._error('method evidence is outside its exact owning declaration')
        first, last = anchor['lines']
        fragment = '\n'.join(code.splitlines()[first-1:last]).strip()
        original = '\n'.join(raw.splitlines()[first-1:last]).strip()
        prefix = r'(?:[A-Za-z_@]\w*\s+)*func\b' if language == 'swift' else r'[-+]\s*\('
        opening = fragment.find('{')
        pairs = lex_swift(fragment).pairs
        if (not re.match(prefix, fragment) or opening < 0
                or pairs.get(opening) != len(fragment)-1):
            c._error('entry evidence must cover exactly one complete method, not a class or sibling')
        local = c._select_method(c._method_records(fragment, original, base, lambda _: True, language), selector, language)
        if local != method:
            c._error('entry evidence differs from the exact owning method')
    _guard(method['body'])
    return method, code, raw, direct, language


def _guard(code):
    if re.search(r'^\s*#\s*(?:if|ifdef|ifndef|elif|else|endif)\b', code, re.M):
        _unsupported('RELATION_COMPILER_CONDITION', 'Selected relation method has unresolved preprocessor scope')
    if re.search(r'\b(?:NSSelectorFromString|performSelector\w*|objc_msgSend|method_exchangeImplementations)\b', code):
        _unsupported('RELATION_DYNAMIC_DISPATCH', 'Dynamic selector/runtime dispatch needs explicit further evidence')


def _inherit_header(source, parent, child, anchor):
    c = _core();text = c._code(c._source(source, anchor))
    if anchor['path'] not in {child['source']['path'], *child.get('supporting_paths', [])}:
        c._error('inheritance link is outside the owning implementation/header')
    p, q = (re.escape(x['view_name'].rsplit('.', 1)[-1]) for x in (parent, child))
    matches = re.findall(rf'@interface\s+{q}\s*:\s*({p})\b|\bclass\s+{q}\s*:\s*({p})\b', text)
    if len(matches) != 1:
        c._error('inheritance link does not name its exact immediate parent and child')


def validate_transitive_proof(source, subjects, proof, *, build_scope):
    """Validate an ordered direct-link chain, checking every effective override."""
    source = Path(source).resolve(strict=True);c = _core()
    c._fields(proof, {'kind', 'selector', 'links', 'build_scope_sha256'}, 'transitive proof')
    if proof['kind'] != 'inherits_chain' or not isinstance(proof['links'], list) or not proof['links']:
        c._error('a nonempty ordered inheritance chain is required')
    selected = _build(build_scope, proof['build_scope_sha256'])
    chain, refs, effective, language = [], [], None, None
    for link in proof['links']:
        c._fields(link, {'parent_page_id', 'child_page_id', 'source'}, 'inheritance link')
        p, q = link['parent_page_id'], link['child_page_id']
        if p not in subjects or q not in subjects or p == q or (chain and p != chain[-1]) or q in chain:
            c._error('inheritance chain is broken, circular or names an unknown subject')
        parent, child = subjects[p], subjects[q]
        for row in (parent, child):_selected(source, row, selected)
        _inherit_header(source, parent, child, link['source'])
        if not chain:
            chain.append(p)
            effective, _, _, _, language = _method(source, parent, proof['selector'])
        child_language = 'swift' if Path(child['source']['path']).suffix == '.swift' else 'objc'
        if child_language != language:
            _unsupported('RELATION_MIXED_LANGUAGE', 'Mixed-language chain requires compiler dispatch evidence', [p, q])
        base = _selector(proof['selector'])
        code, direct = c._owning_code(source, child, re.escape(base))
        from ios_declaration_scope import lex_swift
        raw = lex_swift(c._path(source, child['source']['path']).read_text(encoding='utf-8')).uncommented
        methods = [m for m in c._method_records(code, raw, base, direct, language)
                   if m['identity'] == effective['identity'] and m['kind'] == effective['kind']]
        if len(methods) > 1:
            c._error('ambiguous complete overriding selector in inheritance chain')
        for method in methods:
            _guard(method['body'])
            if effective['identity'] not in c._call_targets(method['body'], method['raw'], base, 'super', language, direct_only=True):
                c._error('inheritance override bypasses its exact super selector')
        if methods:effective = methods[0]
        chain.append(q);refs.extend([parent['source'], child['source'], link['source']])
    return {'kind': 'inherits_chain', 'selector': proof['selector'], 'source_chain': chain,
            'subject_page_id': chain[0], 'consumer_page_id': chain[-1], 'source_refs': _refs(refs),
            'build_scope_sha256': proof['build_scope_sha256'], 'runtime_verified': False,
            'verification_status': 'source_relation_only_not_scope_or_implementation_pass'}


def _ib(source, evidence):
    c = _core();c._fields(evidence, {'status', 'reason', 'sources'}, 'IB scope evidence')
    if evidence['status'] not in {'not_applicable', 'none_in_selected_scope', 'reviewed'} or not c._text(evidence['reason']):
        c._error('IB/configuration evidence remains unresolved')
    if not isinstance(evidence['sources'], list) or not evidence['sources']:
        c._error('IB scope requires concrete current source evidence')
    for anchor in evidence['sources']:c._source(source, anchor)
    if evidence['status'] == 'reviewed':
        _unsupported('RELATION_IB_CONNECTION', 'Resolved IB connections need a dedicated typed connection proof')


def _ownership(source, duty, subject, feature_acceptance, actions):
    c = _core();feature = duty['feature_id']
    if not isinstance(feature, str) or not re.fullmatch(r'F\d{3}', feature):
        c._error('relation duty needs its actual Feature owner')
    c._strings(duty['acceptance'], 'retained acceptance', nonempty=True)
    c._strings(duty['actions'], 'retained actions')
    if any(not re.fullmatch(re.escape(feature)+r'-AC\d{2,}', value) for value in duty['acceptance']):
        c._error('retained acceptance names another Feature owner')
    if any(not re.fullmatch(re.escape(feature)+r'-A\d{2,}', value) for value in duty['actions']):
        c._error('retained action names another Feature owner')
    if (feature_acceptance is None) != (actions is None):
        c._error('ownership phase needs both actual Feature AC and original action contexts')
    if feature_acceptance is None:return False
    if feature not in feature_acceptance or set(duty['acceptance']) - set(feature_acceptance[feature]):
        c._error('retained Feature acceptance is missing')
    for ident in duty['actions']:
        definition = actions['definitions'].get(ident)
        if definition is None:c._error('retained action definition is missing')
        anchor = definition['source']
        span = {'path': anchor['path'], 'lines': [anchor['line'], anchor['end_line']], 'sha256': anchor['sha256']}
        c._source(source, span)
        if not any(c._inside(span, ref) for ref in [subject['source'], *duty['related_sources']]):
            c._error('retained action source is outside the owning relation scope')
    return True


def _duty(source, subject, duty, feature_acceptance, actions, selected):
    c = _core();_selected(source, subject, selected);c._source(source, duty['source'])
    if not c._inside(duty['source'], subject['source']):
        c._error('relation duty is outside its owning source declaration')
    if not c._text(duty['id']) or not isinstance(duty['related_sources'], list):
        c._error('relation duty needs an ID and explicit related sources')
    for ref in duty['related_sources']:c._source(source, ref)
    return _ownership(source, duty, subject, feature_acceptance, actions)


class _EntryGraph:
    """Selected finite local call graph; source reachability is not execution."""
    def __init__(self, source, subjects, selected):
        self.source, self.subjects, self.selected = source, subjects, selected
        self.cache, self.dependencies = {}, []

    def owner(self, ident):
        if ident not in self.subjects:_core()._error('unknown entry scope declaration')
        row = self.subjects[ident];_selected(self.source, row, self.selected)
        return row

    def methods(self, ident):
        """Index names, not every method body or an all-selector extension proof."""
        if ident in self.cache:return self.cache[ident]
        c = _core();row = self.owner(ident)
        from ios_declaration_scope import SwiftSource, lex_swift
        text = c._path(self.source, row['source']['path']).read_text(encoding='utf-8')
        raw = lex_swift(text).uncommented
        language = 'swift' if row['source']['path'].endswith('.swift') else 'objc'
        extensions = set()
        if language == 'swift':
            parsed = SwiftSource(text)
            declarations = [d for d in parsed.declarations if d['kind'] == 'class'
                and d['name'] == row['view_name'].rsplit('.', 1)[-1]
                and d['line'] == row['source']['lines'][0] and d['end_line'] is not None
                and d['end_line'] <= row['source']['lines'][1]]
            if len(declarations) != 1:
                c._error('unsupported or ambiguous Swift entry owning declaration')
            declaration, = declarations
            if parsed.scope_diagnostics(declaration):
                _unsupported('RELATION_ENTRY_COMPILER_SCOPE',
                    'Unresolved lexical/compiler scope in ' + row['source']['path'], [ident])
            # Reuse the shared parser's exact ownership; extensions remain masked
            # in primary code but their names must stay visible to call resolution.
            owned = parsed.owned_text(declaration, code=True)
            code = list(re.sub(r'[^\r\n]', ' ', parsed.lex.code))
            first, last = declaration['start_offset'], declaration['end_offset']
            code[first:last] = owned[first:last];code = ''.join(code)
            direct = lambda offset: first <= offset < last and parsed.is_direct_member(offset, declaration)
            for extension in parsed.declarations:
                if (extension['kind'] == 'extension'
                        and extension['qualified_name'] == declaration['qualified_name']):
                    if extension['end_offset'] is None or parsed.scope_diagnostics(extension):
                        _unsupported('RELATION_ENTRY_EXTENSION_SCOPE',
                            'Unresolved same-file extension in ' + row['source']['path'], [ident])
                    for match in re.finditer(r'\bfunc\s+([A-Za-z_]\w*)', parsed.lex.code):
                        if (extension['start_offset'] <= match.start() < extension['end_offset']
                                and parsed.is_direct_member(match.start(), extension)):
                            extensions.add(match[1])
            names = {m[1] for m in re.finditer(r'\bfunc\s+([A-Za-z_]\w*)', code) if direct(m.start())}
        else:
            code, direct = c._owning_code(self.source, row, r'[A-Za-z_]\w*')
            names = {m[1] for m in re.finditer(r'[-+]\s*\([^)]*\)\s*([A-Za-z_]\w*)', code)
                     if direct(m.start())}
        parent = None
        for path in row.get('supporting_paths', []):
            header = c._code(c._path(self.source, path).read_text(encoding='utf-8'))
            found = re.findall(r'@interface\s+'+re.escape(row['view_name'])+r'\s*:\s*([A-Za-z_]\w*)', header)
            for name in found:
                candidates = [key for key, item in self.subjects.items() if item['view_name'] == name]
                if len(candidates) > 1:c._error('ambiguous immediate parent in entry scope')
                if candidates:
                    if parent is not None and parent != candidates[0]:c._error('conflicting entry parents')
                    parent = candidates[0]
                    self.dependencies.append({'path': path, 'lines': [1, len(header.splitlines())],
                        'sha256': sha256(c._path(self.source, path).read_bytes()).hexdigest()})
        if language == 'swift':
            match = re.search(r'\bclass\s+'+re.escape(row['view_name'])+r'\s*:\s*([A-Za-z_]\w*)', code)
            if match:
                candidates = [key for key, item in self.subjects.items() if item['view_name'] == match[1]]
                if len(candidates) > 1:c._error('ambiguous Swift entry parent')
                parent = candidates[0] if candidates else None
        self.cache[ident] = dict(names=names | extensions, parent=parent, language=language,
            code=code, raw=raw, direct=direct, records={})
        self.dependencies.append(row['source'])
        return self.cache[ident]

    def ancestors(self, ident):
        result = []
        while ident is not None:
            if ident in result:_core()._error('cyclic source entry inheritance')
            result.append(ident);ident = self.methods(ident)['parent']
        return result

    def records(self, ident, base):
        """Validate only selectors actually queried by the selected graph."""
        c = _core();context = self.methods(ident)
        if base not in context['records']:
            try:
                code, direct = c._owning_code(self.source, self.owner(ident), re.escape(base))
                records = c._method_records(code, context['raw'], base, direct, context['language'])
            except ValueError as error:
                if 'unsupported' not in str(error):raise
                _unsupported('RELATION_ENTRY_SELECTOR_SCOPE',
                    ident + '.' + base + ': ' + str(error), [ident])
            context['records'][base] = records
        return context['records'][base]

    def parameters(self, ident, method):
        """Retain internal parameter names before interpreting Swift bare calls."""
        c = _core();context = self.methods(ident)
        if context['language'] != 'swift':return set()
        from ios_declaration_scope import lex_swift
        code, raw = context['code'], context['raw'];pairs = lex_swift(code).pairs
        base = _selector(method['identity']);matches = []
        for match in re.finditer(r'\bfunc\s+'+re.escape(base)+r'\b', code):
            if not context['direct'](match.start()):continue
            opening = c._skip_space(code, match.end())
            if opening not in pairs or code[opening] != '(':
                _unsupported('RELATION_SWIFT_PARAMETERS', 'Unsupported selected parameter scope', [ident])
            closing = pairs[opening]
            labels = c._swift_labels(code[opening+1:closing], raw[opening+1:closing], declaration=True)
            identity = base + '(' + ''.join(label+':' for label in labels) + ')'
            if identity == method['identity']:
                names = set()
                for part, _ in c._parts(code[opening+1:closing], raw[opening+1:closing]):
                    names.add(part.partition(':')[0].split()[-1])
                matches.append(names)
        if len(matches) != 1:
            _unsupported('RELATION_SWIFT_PARAMETERS', 'Ambiguous selected parameter declaration', [ident])
        return matches[0]

    def implicit_targets(self, ident, method, base, parameters):
        """Complete-label bare calls only; local/parameter shadow is unsupported."""
        c = _core()
        from ios_declaration_scope import lex_swift
        code, raw = method['body'], method['raw'];pairs = lex_swift(code).pairs
        targets = []
        syntax = r'(?<![\w])(?P<receiver>(?:self|super)\s*\.\s*)?'+re.escape(base)+r'\s*(?P<opening>[(\{])'
        for match in re.finditer(syntax, code):
            if not match['receiver'] and re.search(r'\.\s*$', code[:match.start()]):continue
            opening = match.end()-1
            if match['opening'] == '{':
                _unsupported('RELATION_SWIFT_TRAILING_CLOSURE',
                    ident + '.' + method['identity'] + ': trailing-closure local call needs further evidence', [ident])
            if opening in pairs:
                for part, _ in c._parts(code[opening+1:pairs[opening]], raw[opening+1:pairs[opening]]):
                    if re.fullmatch(r'\s*[A-Za-z_]\w*\s*:\s*', part):
                        _unsupported('RELATION_SWIFT_METHOD_REFERENCE',
                            ident + '.' + method['identity'] + ': argument-label method reference is not an invocation', [ident])
        pattern = r'(?<![\w.])'+re.escape(base)+r'\s*\('
        for match in re.finditer(pattern, code):
            if re.search(r'\.\s*$', code[:match.start()]):continue
            if re.search(r'\bfunc\s*$', code[:match.start()]):continue
            # A reference inside #selector is registration, not a call. The
            # sought selector is separately rejected as unresolved trigger.
            selector_ranges = [(p.start(), pairs.get(code.find('(',p.start()),-1))
                for p in re.finditer(r'#selector\s*\(', code)]
            if any(start <= match.start() <= stop for start,stop in selector_ranges):continue
            local = re.search(r'\b(?:let|var|func)\s+(?:\([^)]*\b'+re.escape(base)+
                r'\b[^)]*\)|'+re.escape(base)+r'\b)', code)
            closure = any(re.search(r'\b'+re.escape(base)+r'\b', p[1])
                for p in re.finditer(r'\{([^{}]*?)\bin\b', code))
            if base in parameters or local or closure:
                _unsupported('RELATION_SWIFT_SHADOW',
                    ident + '.' + method['identity'] + ': bare ' + base + ' is shadowed or ambiguous', [ident])
            opening = code.find('(', match.start(), match.end())
            if opening not in pairs:
                _unsupported('RELATION_SWIFT_ARGUMENTS', 'Unresolved bare-call arguments', [ident])
            closing = pairs[opening]
            try:
                labels = c._swift_labels(code[opening+1:closing], raw[opening+1:closing], declaration=False)
            except ValueError as error:
                _unsupported('RELATION_SWIFT_ARGUMENTS', str(error), [ident])
            targets.append(base+'('+''.join(label+':' for label in labels)+')')
        if re.search(r'\b(?:let|var)\s+\w+\s*=\s*(?:self\s*\??\s*\.\s*)?'+re.escape(base)+r'\b(?!\s*\()', code):
            _unsupported('RELATION_SWIFT_METHOD_REFERENCE',
                ident + '.' + method['identity'] + ': unresolved local method reference ' + base, [ident])
        if re.search(r'(?<![\w.])'+re.escape(base)+r'\s*<', code):
            _unsupported('RELATION_SWIFT_GENERIC_CALL', 'Generic local call needs further evidence', [ident])
        return targets

    def walk(self, ident, method, sought, receiver_owner=None, *, sought_owner=None, _visited=None):
        c = _core();receiver_owner = receiver_owner or ident
        # This visited set belongs to ONE entry and sought relation. A back edge
        # skips repeated graph expansion, not remaining sibling edges or future
        # entry roots. It makes no claim about recursion terminating at runtime.
        visited = set() if _visited is None else _visited
        key = ident, method['identity'], method['kind'], receiver_owner, sought_owner, sought
        if key in visited:return False
        visited.add(key)
        _guard(method['body'])
        self_owners = self.ancestors(receiver_owner)
        super_owners = self.ancestors(ident)[1:]
        language = self.methods(ident)['language']
        if language == 'swift' and re.search(r'\bfunc\s+[A-Za-z_]\w*', method['body']):
            _unsupported('RELATION_SWIFT_LOCAL_FUNCTION',
                ident + '.' + method['identity'] + ': local function scope needs further evidence', [ident])
        sought_base = _selector(sought);sought_identity = sought.lstrip('+-')
        if re.search(r'(?:@selector|#selector)\s*\(\s*(?:self\s*\.\s*)?'+re.escape(sought_base)+r'\b', method['raw']):
            _unsupported('RELATION_SELECTOR_REFERENCE', 'Selector registration cannot establish an absent caller', [ident])
        parameters = self.parameters(ident, method)
        code, raw = method['body'], method['raw']
        if language == 'swift':
            # Preserve lexical offsets while accepting self?. and self!. calls.
            def optional_self(match):
                return 'self' + ' '*(len(match[0])-5) + '.'
            code = re.sub(r'\bself\s*[?!]\s*\.', optional_self, code)
            raw = re.sub(r'\bself\s*[?!]\s*\.', optional_self, raw)
            # Unrelated #selector registrations are not local invocations.
            # Registration of sought itself was rejected above; do not turn
            # another selector's argument-label reference into an executed call.
            from ios_declaration_scope import lex_swift
            pairs = lex_swift(code).pairs
            for registration in list(re.finditer(r'#selector\s*\(', code)):
                opening = code.find('(', registration.start())
                if opening not in pairs:
                    _unsupported('RELATION_SELECTOR_REFERENCE', 'Unresolved selector registration', [ident])
                start, stop = registration.start(), pairs[opening]+1
                code = code[:start] + re.sub(r'[^\r\n]', ' ', code[start:stop]) + code[stop:]
                raw = raw[:start] + re.sub(r'[^\r\n]', ' ', raw[start:stop]) + raw[stop:]
        invocation_method = {**method, 'body': code, 'raw': raw}
        found = False
        for receiver, search in (('self', self_owners), ('super', super_owners)):
            bases = {name for owner in search for name in self.methods(owner)['names']}
            for base in sorted(bases):
                targets = c._call_targets(code, raw, base, receiver, language, direct_only=False)
                invoked = set(targets)
                if language == 'swift' and receiver == 'self':
                    targets.extend(self.implicit_targets(ident, invocation_method, base, parameters))
                if language == 'objc' and re.search(r'\b'+receiver+r'\s*\.\s*'+re.escape(base)+r'\b', code):
                    targets.append(base)
                for target in targets:
                    resolved = None
                    for owner in search:
                        if base not in self.methods(owner)['names']:continue
                        matches = [m for m in self.records(owner, base)
                            if m['identity'] == target and m['kind'] == method['kind']]
                        if len(matches) > 1:c._error('ambiguous local entry overload')
                        if matches:
                            resolved = owner, matches[0];break
                    if resolved is None:
                        # Dot-property syntax does not invoke a same-basename
                        # delegate overload. With no indexed zero-argument
                        # getter body there is no local edge to expand; this
                        # does not infer the behavior of external accessors.
                        if language == 'objc' and target == base and target not in invoked:
                            continue
                        _unsupported('RELATION_SELECTOR_DISPATCH',
                            ident + '.' + method['identity'] + ': unresolved local ' + target, [ident])
                    owner, selected = resolved
                    if selected['identity'] == sought_identity and (sought_owner is None or owner == sought_owner):
                        found = True
                    else:
                        found = self.walk(owner, selected, sought, receiver_owner,
                            sought_owner=sought_owner, _visited=visited) or found
        return found


def validate_conditional_duties(source, subject, duties, *, subjects, build_scope,
                                feature_acceptance=None, actions=None):
    """Retain partial-source obligations at explicit selected entry scopes only."""
    source = Path(source).resolve(strict=True);c = _core();c._unique(duties, 'id', 'conditional duties')
    output = []
    for duty in duties:
        c._fields(duty, {'id', 'source', 'selector', 'status', 'detail', 'feature_id', 'acceptance', 'actions',
                          'related_sources', 'build_scope_sha256', 'entry_scope'}, 'conditional source duty')
        if duty['status'] not in {'not_called', 'configured_without_visible_trigger'} or not c._text(duty['detail']):
            c._error('conditional duty needs an explicit supported state and detail')
        selected = _build(build_scope, duty['build_scope_sha256'])
        owned = _duty(source, subject, duty, feature_acceptance, actions, selected)
        target, *_ = _method(source, subject, duty['selector'], duty['source'])
        scope = duty['entry_scope']
        c._fields(scope, {'id', 'entries', 'reviewed_methods', 'unresolved_evidence', 'ib_evidence', 'visibility'}, 'entry scope')
        if (not c._text(scope['id']) or not isinstance(scope['entries'], list) or not scope['entries']
                or not isinstance(scope['reviewed_methods'], list) or scope['unresolved_evidence'] != []):
            c._error('selected entry/condition evidence is incomplete')
        _ib(source, scope['ib_evidence'])
        c._fields(scope['visibility'], {'status', 'reason'}, 'mount visibility')
        if scope['visibility']['status'] != 'not_proven' or not c._text(scope['visibility']['reason']):
            c._error('conditional source duty cannot assert a visible trigger/runtime pass')
        graph = _EntryGraph(source, subjects, selected);found = False;refs = [duty['source'], subject['source']]
        for entry in [*scope['entries'], *scope['reviewed_methods']]:
            c._fields(entry, {'subject_id', 'selector', 'source'}, 'reviewed entry method')
            row = graph.owner(entry['subject_id'])
            if subject.get('page_id') not in graph.ancestors(entry['subject_id']):
                c._error('selected conditional entry is unrelated to the duty source owner')
            method, *_ = _method(source, row, entry['selector'], entry['source'])
            called = graph.walk(entry['subject_id'], method, target['identity'], sought_owner=subject['page_id'])
            found = called or found;refs.append(entry['source'])
        if (duty['status'] == 'not_called') == found:
            c._error('conditional state contradicts the actual selected entry call closure')
        pending = ['mount_visibility'] if found else []
        if not owned:pending.append('feature_ownership')
        output.append({**deepcopy(duty), 'scope': 'selected_entry_only', 'actual_call_present': found,
            'source_refs': _refs([*refs, *graph.dependencies, *duty['related_sources'], *scope['ib_evidence']['sources']]),
            'ownership_validated': owned, 'pending': pending, 'runtime_verified': False,
            'verification_status': 'conditional_source_obligation_not_scope_or_implementation_pass'})
    return output


def validate_feature_consumer(source, subjects, duty, *, build_scope,
                              feature_acceptance=None, actions=None):
    """Prove a selected nonpage class API call; never manufacture a UI consumer."""
    source = Path(source).resolve(strict=True);c = _core()
    c._fields(duty, {'id', 'kind', 'source', 'related_sources', 'feature_id', 'acceptance', 'actions',
                    'callee', 'caller', 'build_scope_sha256', 'unresolved_evidence', 'ib_evidence'}, 'Feature API duty')
    if duty['kind'] != 'feature_api' or duty['unresolved_evidence'] != []:
        c._error('Feature API evidence is incomplete or has unresolved conditions')
    _ib(source, duty['ib_evidence']);selected = _build(build_scope, duty['build_scope_sha256'])
    callee, caller = duty['callee'], duty['caller']
    c._fields(callee, {'subject_id', 'selector'}, 'API callee')
    c._fields(caller, {'symbol', 'source', 'entry_selector', 'entry_source', 'call_source'}, 'nonpage API caller')
    if callee['subject_id'] not in subjects or not c._text(caller['symbol']):
        c._error('API needs a real source subject and named nonpage owning caller')
    subject = subjects[callee['subject_id']]
    owned = _duty(source, subject, duty, feature_acceptance, actions, selected)
    target, *_ = _method(source, subject, callee['selector'], duty['source'])
    if target['kind'] not in {'+', 'class', 'static'}:
        c._error('explicit class API call cannot prove an instance method')
    row = {'view_name': caller['symbol'], 'source': caller['source'], 'supporting_paths': []}
    _selected(source, row, selected)
    _, code, raw, _, language = _method(source, row, caller['entry_selector'], caller['entry_source'])
    if language != ('swift' if subject['source']['path'].endswith('.swift') else 'objc'):
        _unsupported('RELATION_MIXED_LANGUAGE_API', 'Mixed-language class calls need compiler symbol evidence')
    c._source(source, caller['call_source'])
    if not c._inside(caller['call_source'], caller['entry_source']):
        c._error('API call is outside the exact selected caller entry method')
    first, last = caller['call_source']['lines']
    fragment = '\n'.join(code.splitlines()[first-1:last]);original = '\n'.join(raw.splitlines()[first-1:last])
    targets = c._call_targets(fragment, original, _selector(callee['selector']), subject['view_name'], language, direct_only=False)
    if target['identity'] not in targets:
        c._error('caller has no actual exact class API selector at the reviewed source span')
    if owned:
        for ident in duty['actions']:
            if not any(use['document'] == duty['feature_id'] and use['action_id'] == ident
                       and set(use['acceptance']) & set(duty['acceptance']) for use in actions['uses']):
                c._error('Feature API action lacks its actual owning Feature action-use')
    return {**deepcopy(duty), 'source_refs': _refs([subject['source'], duty['source'], caller['source'],
        caller['entry_source'], caller['call_source'], *duty['related_sources'], *duty['ib_evidence']['sources']]),
        'ui_consumer_page_ids': [], 'ownership_validated': owned,
        'pending': [] if owned else ['feature_ownership'], 'runtime_verified': False,
        'verification_status': 'source_feature_api_not_scope_or_implementation_pass'}
