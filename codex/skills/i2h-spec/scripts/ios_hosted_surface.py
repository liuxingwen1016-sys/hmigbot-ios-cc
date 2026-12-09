"""Read-only, single-hop UIKit indexed-pager projections.

The core owns complete native identities/review/decision/build scope. This
module verifies their hosted adjunct; it never writes/aliases raw evidence,
promotes unknown native facts, or owns a child window. Unsupported shapes fail.
"""
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import struct


def _core():
    import source_surface_applicability
    return source_surface_applicability


def _fail(message):
    raise ValueError('hosted surface: ' + message)


def _fields(value, names, label):
    _core()._fields(value, set(names.split()), label)


def _digest(value):
    return sha256(_core().encoded(value)).hexdigest()


def _int(value):
    return type(value) is int and value > 0


def _method(source, row, selector):
    core = _core()
    if Path(row['source']['path']).suffix != '.m':
        _fail('only explicit Objective-C .m indexed pagers are supported')
    code, direct = core._owning_code(source, row, selector)
    if re.search(r'^\s*#\s*(if|define|include)', code, re.M):
        _fail('conditional or macro-defined pager proof is unsupported')
    from ios_declaration_scope import lex_swift
    raw = lex_swift(core._path(source, row['source']['path']).read_text()).uncommented
    method = core._select_method(core._method_records(code, raw, selector.split(':')[0], direct, 'objc'), '-' + selector, 'objc')
    return method, code


def _one(pattern, body, label, *, direct=True):
    matches = list(re.finditer(pattern, body, re.S))
    if len(matches) != 1:
        _fail('missing or ambiguous ' + label)
    match, = matches
    if direct and body[:match.start()].count('{') != body[:match.start()].count('}'):
        _fail(label + ' is not an unconditional direct method statement')
    if direct:
        before = body[:match.start()].rstrip()
        if (before and before[-1] not in ';}') or re.search(r'\b(return|goto|throw)\b', before):
            _fail(label + ' has unsupported conditional/early-exit flow')
    return match


def validate_mount(source, subject, carrier, hosting, carrier_contract):
    """Verify current primary declarations, real parent slot and fixed pager code.

    Inputs subject/carrier are already canonical core identity rows. No dynamic
    factory, arbitrary flow analysis, extension, inherited setup or multi-hop.
    """
    source = Path(source).resolve(); core = _core()
    _fields(hosting, 'schema_version carrier_page_id host_node_id slot_node_id child_index mount_proof bindings', 'hosting')
    if (type(hosting['schema_version']) is not int or hosting['schema_version'] != 1
            or subject.get('mode') != 'hosted_surface' or carrier.get('mode') != 'self_surface'
            or subject['page_id'] == carrier['page_id'] or hosting['carrier_page_id'] != carrier['page_id']):
        _fail('requires a distinct single-hop self_surface carrier; cycles/multihop are unsupported')
    _fields(carrier_contract, 'contract safe_area_states', 'carrier contract projection')
    raw_contract = carrier_contract['contract']
    if raw_contract.get('page_id') != carrier['page_id'] or raw_contract.get('source') != carrier['source']:
        _fail('carrier contract identity differs from canonical source')
    nodes = core._unique(raw_contract.get('components'), 'id', 'carrier components')
    host = nodes.get(hosting['host_node_id']); slot = nodes.get(hosting['slot_node_id'])
    if not host or not slot or slot.get('parent') != host['id']:
        _fail('host node and direct child slot must exist in current carrier contract')
    m = hosting['mount_proof']
    _fields(m, 'kind parent_source child_source pager_property children_property segment_property setup_selector selection_selector completion_selector ordered_children initial_index segment_labels localization', 'indexed mount')
    if m['kind'] != 'uikit_indexed_pager' or m['parent_source'] != carrier['source'] or m['child_source'] != subject['source']:
        _fail('mount primary identities do not match current subject/carrier')
    core._source(source, subject['source']); core._source(source, carrier['source'])
    core._owning_code(source, subject, 'viewDidLoad')
    for key in ('pager_property', 'children_property', 'segment_property', 'setup_selector'):
        if not isinstance(m[key], str) or not core.IDENT.fullmatch(m[key]):
            _fail('unsupported pager property/setup selector')
    children = m['ordered_children']
    if not isinstance(children, list) or len(children) < 2:
        _fail('indexed pager requires an explicit static child array')
    for c in children:
        _fields(c, 'property class', 'ordered child')
        if any(not isinstance(c[k], str) or not core.IDENT.fullmatch(c[k]) for k in ('property', 'class')):
            _fail('child must use an explicit property and class')
    if len({c['property'] for c in children}) != len(children) or len({c['class'] for c in children}) != len(children):
        _fail('duplicate child property/class is ambiguous')
    index, initial = hosting['child_index'], m['initial_index']
    if (type(index) is not int or type(initial) is not int or not 0 <= index < len(children)
            or not 0 <= initial < len(children) or children[index]['class'] != subject['view_name']):
        _fail('child index/class differs from current source subject')
    if (not core._inside(host['source'], carrier['source']) or not core._inside(slot['source'], carrier['source'])
            or slot.get('condition') != f'visiblePageIndex=={index}'
            or subject['view_name'] not in slot.get('source_kind', '')):
        _fail('slot source/selection/class does not bind this child index')
    core._source(source, host['source']); core._source(source, slot['source'])
    setup, owned = _method(source, carrier, m['setup_selector'])
    entry, _ = _method(source, carrier, 'viewDidLoad')
    _one(r'\[self\s+' + re.escape(m['setup_selector']) + r'\s*\]\s*;', entry['body'], 'viewDidLoad setup invocation')
    p, a, s = (re.escape(m[k]) for k in ('pager_property', 'children_property', 'segment_property'))
    for c in children:
        prop, cls = map(re.escape, (c['property'], c['class']))
        _one(r'self\.' + prop + r'\s*=\s*\[\[\s*' + cls + r'\s+alloc\s*\]\s*init\s*\]\s*;', setup['body'], 'child allocation')
        if len(re.findall(r'self\.' + prop + r'\s*=', owned)) != 1:
            _fail('reassigned child property is unsupported')
    selected_child = children[index]
    _one(r'self\.' + re.escape(selected_child['property']) + r'\s*=\s*\[\[\s*'
         + re.escape(selected_child['class']) + r'\s+alloc\s*\]\s*init\s*\]\s*;',
         core._code(core._source(source, slot['source'])), 'slot allocation source span', direct=False)
    _one(r'self\.' + p + r'\s*=\s*\[\[UIPageViewController\s+alloc\]\s*initWithTransitionStyle:\s*UIPageViewControllerTransitionStyleScroll\s+navigationOrientation:\s*UIPageViewControllerNavigationOrientationHorizontal\s+options:\s*nil\s*\]\s*;', setup['body'], 'horizontal scroll pager allocation')
    for field in ('dataSource', 'delegate'):
        _one(r'self\.' + p + r'\.' + field + r'\s*=\s*self\s*;', setup['body'], 'pager ' + field)
    ordered = r'\s*,\s*'.join('self\\.' + re.escape(c['property']) for c in children)
    _one(r'self\.' + a + r'\s*=\s*@\[\s*' + ordered + r'\s*\]\s*;', setup['body'], 'ordered child array')
    for prop in (p, a):
        if len(re.findall(r'self\.' + prop + r'\s*=', owned)) != 1:
            _fail('pager/child array reassignment is unsupported')
    first = re.escape(children[initial]['property'])
    initial_call = _one(r'\[self\.' + p + r'\s+setViewControllers:\s*@\[self\.' + first + r'\]\s+direction:\s*UIPageViewControllerNavigationDirectionForward\s+animated:\s*NO\s+completion:\s*nil\s*\]\s*;', setup['body'], 'initial child mount')
    containment = [r'\[self\s+addChildViewController:\s*self\.' + p + r'\s*\]\s*;',
                   r'\[self\.view\s+addSubview:\s*self\.' + p + r'\.view\s*\]\s*;',
                   r'\[self\.' + p + r'\s+didMoveToParentViewController:\s*self\s*\]\s*;']
    positions = [initial_call.start()] + [_one(x, setup['body'], 'pager containment').start() for x in containment]
    if positions != sorted(positions): _fail('pager containment order is invalid')
    host_code = core._code(core._source(source, host['source']))
    for pattern in containment: _one(pattern, host_code, 'host containment source span', direct=False)
    labels = m['segment_labels']; core._strings(labels, 'segment labels', nonempty=True)
    if len(labels) != len(children): _fail('segment/child count differs')
    segment = _one(r'self\.' + s + r'\s*=\s*\[\[UISegmentedControl\s+alloc\]\s*initWithItems:\s*@\[(.*?)\]\s*\]\s*;', setup['raw'], 'static segment items')
    keys = re.findall(r'NSLocalizedString\s*\(\s*@"([A-Za-z_]\w*)"\s*,\s*nil\s*\)', segment[1])
    residue = re.sub(r'NSLocalizedString\s*\(\s*@"[A-Za-z_]\w*"\s*,\s*nil\s*\)', '', segment[1])
    if len(keys) != len(labels) or residue.strip(' \r\n\t,'):
        _fail('only a static localized segment array is supported')
    local = core._source(source, m['localization'])
    for key, label in zip(keys, labels):
        if len(re.findall(r'"' + re.escape(key) + r'"\s*=\s*"' + re.escape(label) + r'"\s*;', local)) != 1:
            _fail('segment label does not match current localized source')
    _one(r'self\.' + s + r'\.selectedSegmentIndex\s*=\s*' + str(initial) + r'\s*;', setup['body'], 'initial selected segment')
    selection = m['selection_selector']; completion = m['completion_selector']
    if selection != 'segmentedControlValueChanged:' or completion != 'pageViewController:didFinishAnimating:previousViewControllers:transitionCompleted:':
        _fail('unsupported indexed-pager selection/delegate signature')
    _one(r'\[self\.' + s + r'\s+addTarget:\s*self\s+action:\s*@selector\(segmentedControlValueChanged:\)\s+forControlEvents:\s*UIControlEventValueChanged\s*\]\s*;', setup['body'], 'segment target action')
    selected, _ = _method(source, carrier, selection)
    compact = lambda value: re.sub(r'\s+', '', value)
    wanted = ('NSInteger selectedIndex=sender.selectedSegmentIndex;'
              'if(selectedIndex>=0&&selectedIndex<self.' + m['children_property'] + '.count){'
              'UIViewController*selectedViewController=self.' + m['children_property'] + '[selectedIndex];'
              'UIPageViewControllerNavigationDirection direction=(selectedIndex>[self.' + m['children_property'] + ' indexOfObject:self.' + m['pager_property'] + '.viewControllers.firstObject])?UIPageViewControllerNavigationDirectionForward:UIPageViewControllerNavigationDirectionReverse;'
              '[self.' + m['pager_property'] + ' setViewControllers:@[selectedViewController] direction:direction animated:YES completion:nil];}')
    if compact(selected['body']) != compact(wanted): _fail('unsupported or incomplete bounded indexed selection implementation')
    completed, _ = _method(source, carrier, completion)
    wanted = ('if(completed){UIViewController*currentViewController=pageViewController.viewControllers.firstObject;'
              'NSInteger currentIndex=[self.' + m['children_property'] + ' indexOfObject:currentViewController];'
              'self.' + m['segment_property'] + '.selectedSegmentIndex=currentIndex;}')
    if compact(completed['body']) != compact(wanted): _fail('completed transition must synchronize the actual current child')
    for direction, sign, guard in [('Before', '-', 'currentIndex>0'), ('After', '+', 'currentIndex<self.' + m['children_property'] + '.count-1')]:
        selector = f'pageViewController:viewController{direction}ViewController:'
        method, _ = _method(source, carrier, selector)
        wanted = ('NSInteger currentIndex=[self.' + m['children_property'] + ' indexOfObject:viewController];if(' + guard + '){return self.' + m['children_property'] + '[currentIndex' + sign + '1];}return nil;')
        if compact(method['body']) != compact(wanted): _fail('unsupported pager adjacency/boundary implementation')
    if len(re.findall(r'\bsetViewControllers\s*:', owned)) != 2:
        _fail('additional pager selection writes are unsupported')
    return {'mount_sha256': _digest(m), 'child_index': index, 'segment_labels': deepcopy(labels),
            'host_node_id': host['id'], 'slot_node_id': slot['id']}


def parse_host_tree(debug_description):
    """Read only Element subtree; preserve line/indent ancestry and Selected."""
    from runtime_view import _DEBUG_NODE_RE, _DEBUG_NODE_WITHOUT_FRAME_RE, _debug_attribute
    if not isinstance(debug_description, str): _fail('native debug_description is required')
    lines = debug_description.splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == 'Element subtree:']
    if len(starts) != 1: _fail('one complete Element subtree is required')
    nodes, stack, addresses = {}, [], set()
    for offset in range(starts[0] + 1, len(lines)):
        line = lines[offset]
        if line.startswith(('Path to element:', 'Query chain:')): break
        if not line.strip(): continue
        match = _DEBUG_NODE_RE.match(line); has_frame = match is not None
        match = match or _DEBUG_NODE_WITHOUT_FRAME_RE.match(line)
        if not match: _fail('unsupported native subtree line')
        indent = len(match['indent'])
        if '\t' in match['indent']: _fail('ambiguous tab indentation')
        while stack and nodes[stack[-1]]['indent'] >= indent: stack.pop()
        parent = stack[-1] if stack else None
        addr = re.search(r',\s*(0x[\da-fA-F]+),', line)
        if addr:
            if addr[1] in addresses: _fail('duplicate native address/ancestor cycle')
            addresses.add(addr[1])
        attrs = match['attributes']; ident = offset + 1
        node = {'line': ident, 'role': match['role'].strip(), 'parent': parent, 'children': [], 'indent': indent,
                'label': _debug_attribute(attrs, 'label'), 'identifier': _debug_attribute(attrs, 'identifier'),
                'selected': bool(re.search(r'(?:^|,)\s*Selected\s*(?:,|$)', attrs)),
                'hidden': bool(re.search(r'\b(?:hidden|isHidden)\s*[:=]\s*(?:1|true|YES)\b', attrs))}
        if has_frame:
            box = [float(match[k]) for k in ('x', 'y', 'w', 'h')]
            if any(not math.isfinite(v) for v in box) or box[2] < 0 or box[3] < 0: _fail('invalid native frame')
            node['frame'] = box
        nodes[ident] = node
        if parent: nodes[parent]['children'].append(ident)
        stack.append(ident)
    roots = [n for n in nodes.values() if n['parent'] is None]
    if len(roots) != 1 or roots[0]['role'] != 'Application': _fail('ambiguous native application root')
    return nodes


def _ancestors(nodes, line):
    seen, result = set(), []
    while line is not None:
        if line not in nodes or line in seen: _fail('invalid/cyclic native ancestry')
        seen.add(line); result.append(line); line = nodes[line]['parent']
    return result


def _intersection(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    return [x, y, max(0, min(a[0]+a[2], b[0]+b[2])-x), max(0, min(a[1]+a[3], b[1]+b[3])-y)]


def _visible(nodes, line, window):
    clip = nodes[window].get('frame')
    if not clip: _fail('window has no frame')
    chain = _ancestors(nodes, line)
    if window not in chain: return None
    for item in reversed(chain[:chain.index(window)+1]):
        node = nodes[item]
        if node['hidden']: return None
        if 'frame' not in node: _fail('unframed ancestor cannot establish visibility')
        clip = _intersection(clip, node['frame'])
        if clip[2] <= 0 or clip[3] <= 0: return None
    return clip


def validate_visibility(debug_description, visibility, child_index):
    """Selected + unique content subtree, clipping through every ancestor."""
    _fields(visibility, 'window_line segment_line pager_line content_line segment_labels witnesses', 'host visibility')
    nodes = parse_host_tree(debug_description)
    for field in ('window_line', 'segment_line', 'pager_line', 'content_line'):
        if not _int(visibility[field]) or visibility[field] not in nodes: _fail('visibility line is missing')
    w, s, p, c = (visibility[k] for k in ('window_line', 'segment_line', 'pager_line', 'content_line'))
    if (nodes[w]['role'] != 'Window (Main)' or nodes[s]['role'] != 'SegmentedControl'
            or nodes[p]['role'] != 'Other' or nodes[c]['role'] not in {'Table', 'CollectionView'}):
        _fail('window/segment/pager/content roles do not match supported UIKit mount')
    windows = [n for n in nodes.values() if n['role'].startswith('Window')]
    if len(windows) != 1: _fail('ambiguous/overlaid native windows')
    if p not in _ancestors(nodes, c) or p in _ancestors(nodes, s): _fail('selected control and child have wrong pager ancestry')
    for line in (s, p, c):
        if not _visible(nodes, line, w): _fail('selected control/pager/content is not visible')
    buttons = [nodes[x] for x in nodes[s]['children']]
    labels = visibility['segment_labels']; _core()._strings(labels, 'visible segment labels', nonempty=True)
    if (type(child_index) is not int or not 0 <= child_index < len(labels)
            or [n['label'] for n in buttons] != labels or any(n['role'] != 'Button' for n in buttons)
            or [i for i, n in enumerate(buttons) if n['selected']] != [child_index]
            or any(not _visible(nodes, n['line'], w) for n in buttons)):
        _fail('exactly the indexed current segment must be visibly selected')
    contents = [n['line'] for n in nodes.values() if n['role'] in {'Table', 'CollectionView'}
                and _visible(nodes, n['line'], w)]
    if contents != [c]: _fail('missing/duplicate/transient visible child subtree')
    if any(n['role'] in {'Alert', 'Sheet', 'Popover'} and _visible(nodes, n['line'], w) for n in nodes.values()):
        _fail('overlaid modal content is unsupported')
    witnesses = visibility['witnesses']
    if not isinstance(witnesses, list) or not witnesses: _fail('child-specific visible witnesses are required')
    used = []
    for witness in witnesses:
        _fields(witness, 'line role attribute text', 'child witness')
        line = witness['line']; key = witness['attribute']
        if not _int(line) or line not in nodes or line in used or key not in {'identifier', 'label'} or not _core()._text(witness['text']):
            _fail('invalid/duplicate child witness')
        node = nodes[line]
        if (node['role'] != witness['role'] or node.get(key) != witness['text']
                or c not in _ancestors(nodes, line) or not _visible(nodes, line, w)):
            _fail('witness is not in this visible clipped child subtree')
        matches = [n['line'] for n in nodes.values() if n['role'] == witness['role'] and n.get(key) == witness['text']
                   and c in _ancestors(nodes, n['line']) and _visible(nodes, n['line'], w)]
        if matches != [line]: _fail('ambiguous visible witness')
        used.append(line)
    return {'selected_label': labels[child_index], 'witness_lines': used,
            'viewport_pt': deepcopy(nodes[w]['frame']), 'slot_clip_pt': _visible(nodes, p, w),
            'content_clip_pt': _visible(nodes, c, w)}


ARTIFACTS = {'image': 'ios-runtime.png', 'tree': 'ios-accessibility.json', 'capture': 'capture.json',
             'manifest': 'manifest.json', 'runtime_evidence': 'runtime-evidence.json',
             'foreground_receipt': 'foreground-receipt.json', 'foreground_ack': 'foreground-capture-ack.json'}


def inspect_carrier(root, carrier_page_id, state_id, artifacts):
    """Revalidate the canonical full carrier originals and foreground identity."""
    root = Path(root).resolve(); core = _core()
    if not core.PAGE.fullmatch(carrier_page_id) or not core._text(state_id) or Path(state_id).name != state_id:
        _fail('invalid canonical carrier/state identity')
    _fields(artifacts, ' '.join(ARTIFACTS), 'full carrier artifacts')
    folder = root / 'spec/baseline/ui-snapshots' / carrier_page_id / 'states' / state_id
    paths = {}
    for key, filename in ARTIFACTS.items():
        path = core._ref(root, artifacts[key])
        if path != (folder / filename).resolve(): _fail('carrier artifact alias or cross-state/cropped evidence path')
        paths[key] = path
    from lib.stage1_visual_scope import baseline, read_snapshot_meta, _evidence_for_state, _check_fixture_capture
    meta = read_snapshot_meta(folder.parent.parent)
    indexed = _evidence_for_state(meta, state_id)
    capture = baseline(root, {'page_id': carrier_page_id, 'state_id': state_id,
                              'fixture_capture_sha256': indexed.get('fixture_capture_sha256')})
    if (capture.get('evidence_kind') != 'ios-accessibility-json'
            or str(capture.get('png_sha256')).removeprefix('sha256:') != artifacts['image']['sha256']
            or str(capture.get('ui_json_sha256')).removeprefix('sha256:') != artifacts['tree']['sha256']):
        _fail('full native carrier baseline does not match the binding')
    _check_fixture_capture(folder, indexed, artifacts['manifest']['sha256'], page_id=carrier_page_id, state_id=state_id)
    documents = {key: core._json(path) for key, path in paths.items() if key != 'image'}
    m, e, cap = (documents[k] for k in ('manifest', 'runtime_evidence', 'capture'))
    identity = cap.get('evidence_identity')
    if not isinstance(identity, dict) or identity != e.get('evidence_identity') or any(m.get('identity', {}).get(k) != v for k, v in identity.items()):
        _fail('raw capture identity is inconsistent')
    for key in ('page_id', 'state_id'):
        expected = carrier_page_id if key == 'page_id' else state_id
        if identity.get(key) != expected or any(doc.get(key) != expected for doc in documents.values()):
            _fail('raw carrier identity must never be rewritten to the child')
    if e.get('capture_sha256') != artifacts['capture']['sha256'] or m.get('runtime_evidence') != e:
        _fail('capture/normalized/manifest provenance mismatch')
    receipt, ack, tree = (documents[k] for k in ('foreground_receipt', 'foreground_ack', 'tree'))
    bundle = cap.get('app', {}).get('bundle_id'); build = identity.get('build_sha256')
    binding = cap.get('build_binding', {})
    if (not bundle or not isinstance(build, str) or not core.SHA.fullmatch(build)
            or binding != m.get('build_binding') or binding.get('binding_stable') is not True
            or any(binding.get(key) != build for key in ('requested_bundle_sha256', 'actual_installed_bundle_sha256'))
            or any(binding.get(key, {}).get('bundle_sha256') != build or binding.get(key, {}).get('bundle_id') != bundle
                   for key in ('before_screenshot', 'after_screenshot'))):
        _fail('unstable or mixed carrier build identity')
    if (receipt.get('schema') != 'hmigbot-ios-foreground-receipt/1' or receipt.get('ready') is not True
            or receipt.get('state') != 'runningForeground' or receipt.get('bundle_id') != bundle
            or ack.get('schema') != 'hmigbot-ios-foreground-ack/1' or ack.get('bundle_id') != bundle
            or ack.get('screenshot_sha256') != artifacts['image']['sha256']
            or tree.get('foreground_state') != 'runningForeground' or tree.get('foreground_bundle_id') != bundle):
        _fail('foreground receipt/ACK/tree handshake mismatch')
    png = paths['image'].read_bytes()
    if len(png) < 24 or png[:8] != b'\x89PNG\r\n\x1a\n' or png[12:16] != b'IHDR': _fail('complete native PNG is required')
    width, height = struct.unpack('>II', png[16:24])
    nodes = parse_host_tree(tree.get('debug_description'))
    windows = [n for n in nodes.values() if n['role'] == 'Window (Main)']
    if len(windows) != 1 or not windows[0].get('frame'): _fail('one framed native window is required')
    frame = windows[0]['frame']
    if frame[:2] != [0, 0] or frame[2] <= 0 or frame[3] <= 0 or abs(width/frame[2] - height/frame[3]) > 0.001:
        _fail('PNG must show the whole carrier viewport, not a crop')
    return {'page_id': carrier_page_id, 'state_id': state_id, 'original_identity': deepcopy(identity),
            'artifacts': deepcopy(artifacts), 'debug_description': tree['debug_description'],
            'viewport_pt': frame, 'image_size_px': [width, height]}


def validate_hosting(root, source, subject, carrier, hosting, decision, *, reviewer, decider, carrier_contract):
    """Core has verified independent review/common identity; verify hosted part."""
    core = _core(); root = Path(root).resolve()
    _fields(decision, 'operation hosting_sha256 binding_ids', 'hosted scope decision')
    if (not core._text(reviewer) or not core._text(decider) or reviewer == decider
            or decision['operation'] != 'retain_hosted_ui' or decision['hosting_sha256'] != _digest(hosting)):
        _fail('independent review and exact explicit hosted scope decision are required')
    mount = validate_mount(source, subject, carrier, hosting, carrier_contract)
    bindings = core._unique(hosting['bindings'], 'id', 'hosted bindings')
    if not bindings or decision['binding_ids'] != list(bindings): _fail('decision must retain each exact hosted binding in order')
    results, subjects, states = [], set(), set()
    for ident, b in bindings.items():
        _fields(b, 'id subject_state_id carrier_state_id artifacts visibility image_review_ref', 'hosted binding')
        for key in ('subject_state_id', 'carrier_state_id'):
            if not core._text(b[key]): _fail('explicit subject and carrier state IDs are required')
        if b['subject_state_id'] in subjects or b['carrier_state_id'] in states: _fail('duplicate hosted state mapping')
        subjects.add(b['subject_state_id']); states.add(b['carrier_state_id'])
        original = inspect_carrier(root, carrier['page_id'], b['carrier_state_id'], b['artifacts'])
        visible = validate_visibility(original['debug_description'], b['visibility'], hosting['child_index'])
        if b['visibility']['segment_labels'] != mount['segment_labels']: _fail('native segment order differs from source/localization')
        review = core._json(core._ref(root, b['image_review_ref']))
        _fields(review, 'schema_version reviewer subject_page_id subject_state_id carrier_page_id carrier_state_id artifacts mount_sha256 visibility_sha256 selected_label witness_lines unobscured_content_detail stable_selection_detail', 'full native image review')
        expected = {'schema_version': 1, 'reviewer': reviewer, 'subject_page_id': subject['page_id'],
                    'subject_state_id': b['subject_state_id'], 'carrier_page_id': carrier['page_id'],
                    'carrier_state_id': b['carrier_state_id'], 'artifacts': b['artifacts'],
                    'mount_sha256': mount['mount_sha256'], 'visibility_sha256': _digest(b['visibility']),
                    'selected_label': visible['selected_label'], 'witness_lines': visible['witness_lines']}
        if (type(review['schema_version']) is not int or any(review[k] != value for k, value in expected.items())
                or any(not core._text(review[k]) for k in ('unobscured_content_detail', 'stable_selection_detail'))):
            _fail('independent full-image/visible-subtree review does not bind this exact projection')
        safe_rows = carrier_contract['safe_area_states']
        safe = [row for row in safe_rows.values() if row.get('observation_state', row.get('id')) == b['carrier_state_id']]
        if len(safe) != 1 or safe[0].get('status') != 'observed': _fail('current carrier safe-area state must be fully verified')
        safe = safe[0]
        if safe.get('ios_originals') != {k: b['artifacts'][k] for k in ('image', 'tree')}:
            _fail('carrier safe-area state refers to different originals')
        projection = {'kind': 'hosted_projection', 'binding_id': ident,
                      'subject_page_id': subject['page_id'], 'subject_state_id': b['subject_state_id'],
                      'subject_source': deepcopy(subject['source']),
                      'carrier_page_id': carrier['page_id'], 'carrier_state_id': b['carrier_state_id'],
                      'original_identity': original['original_identity'], 'artifacts': original['artifacts'],
                      'image_review_ref': deepcopy(b['image_review_ref']), 'mount_sha256': mount['mount_sha256'],
                      'visibility_sha256': _digest(b['visibility']), 'visibility': visible,
                      'carrier_safe_area_id': safe['id'], 'carrier_safe_area': deepcopy(safe),
                      'host_context': {k: deepcopy(hosting[k]) for k in ('host_node_id', 'slot_node_id', 'child_index')}}
        projection['projection_sha256'] = _digest(projection)
        results.append(projection)
    return {'hosting_sha256': _digest(hosting), 'mount_sha256': mount['mount_sha256'], 'hosted_observations': results}


def validate_host_slot_context(context, projection, carrier_safe_area, child_components, *, native_form=False):
    """Resolve checked carrier geometry authority plus child-local protection.

    Does not promote a native fact or produce a child window_fullscreen record.
    Caller validates ordinary child UI/state/AC and selected state completeness.
    """
    _fields(context, 'schema_version binding_id carrier_safe_area_state window_owner host_node_id slot_node_id foreground_id protected_controls source first_package', 'host slot safe-area context')
    core = _core()
    if projection.get('projection_sha256') != _digest({k: v for k, v in projection.items() if k != 'projection_sha256'}):
        _fail('hosted projection payload was altered after validation')
    if native_form: _fail('hosted native Form geometry is unsupported; preserve BLOCKED')
    if (projection.get('kind') != 'hosted_projection' or type(context['schema_version']) is not int
            or context['schema_version'] != 1 or context['binding_id'] != projection['binding_id']
            or context['carrier_safe_area_state'] != projection['carrier_safe_area_id']
            or carrier_safe_area != projection['carrier_safe_area'] or carrier_safe_area.get('status') != 'observed'
            or context['window_owner'] != carrier_safe_area['window_owner']
            or context['window_owner'] == projection['subject_page_id']
            or context['source'] != projection['subject_source'] or type(context['first_package']) is not bool):
        _fail('hosted context differs from the verified carrier/source/binding authority')
    for key in ('host_node_id', 'slot_node_id'):
        if context[key] != projection['host_context'][key]: _fail('wrong hosted parent slot')
    core._strings(child_components, 'child component IDs', nonempty=True)
    core._strings(context['protected_controls'], 'child protected controls', nonempty=True)
    if context['foreground_id'] not in child_components or not set(context['protected_controls']) <= set(child_components):
        _fail('child slot protection must reference actual child components')
    return {'kind': 'hosted_slot_context', 'source': deepcopy(context['source']),
            'binding_id': context['binding_id'], 'projection_sha256': projection['projection_sha256'],
            'carrier_page_id': projection['carrier_page_id'], 'carrier_safe_area_id': projection['carrier_safe_area_id'],
            'window_owner': carrier_safe_area['window_owner'], 'owns_window': False,
            'carrier_window_mode': carrier_safe_area['mode'],
            'background': deepcopy(carrier_safe_area['background']), 'tab': deepcopy(carrier_safe_area['tab']),
            'theme': carrier_safe_area['theme'], 'layer': carrier_safe_area['layer'],
            'first_package': context['first_package'], 'foreground_extension': None,
            'foreground': {'id': context['foreground_id'], 'protected_controls': deepcopy(context['protected_controls']), 'extension': None},
            'hosted_context': {**deepcopy(projection['host_context']), 'slot_clip_pt': deepcopy(projection['visibility']['slot_clip_pt'])}}
