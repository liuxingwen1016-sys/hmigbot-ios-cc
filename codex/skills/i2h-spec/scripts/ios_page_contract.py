"""Check the structured authoring block in an ordinary iOS page Spec."""
from hashlib import sha256
from pathlib import Path
import json
import math
import re
from importlib.util import module_from_spec, spec_from_file_location

from ios_declaration_scope import SwiftSource

BLOCK = "ios-page-contract"
ID = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")
IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
WRAPPERS = re.compile(r"@(?:StateObject|State|Binding|ObservedObject|EnvironmentObject|Environment|AppStorage|SceneStorage)\s*(?:\([^)]*\))?\s*(?:(?:private|public|internal)\s+)?(?:var|let)\s+(\w+)")
EVENTS = re.compile(r"\b(?:Button|NavigationLink|Toggle|Slider|Stepper|Picker|TextField|SecureField|TextEditor)\s*[(\{]|\.(?:onTapGesture|onLongPressGesture|onSubmit|onDelete|onMove|onChange|refreshable|gesture|swipeActions|searchable|sheet|fullScreenCover|popover|confirmationDialog|alert|toolbar|task|onAppear|onDisappear)\s*[(\{]|\b(?:addTarget|IBAction)\b")


def native_controls():
    # Load the same schema/generator as Execute without importing its lib package.
    path = Path(__file__).resolve().parents[2] / 'i2h-execute/scripts/lib/ios_native_controls.py'
    spec = spec_from_file_location('_i2h_native_controls', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def source_inputs(source, native, *, include_native_controls=True):
    ref_path = Path(native["file_path"])
    path = (source / ref_path).resolve(strict=True)
    if ref_path.is_absolute() or not path.is_relative_to(source):
        raise ValueError("native page source escapes its root")
    raw = path.read_bytes()
    text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    if sha256(text.encode()).hexdigest() != native["source_sha256"]:
        raise ValueError(f"stale source inventory for {ref_path}")
    start = native["declaration_line"]
    end = native.get("declaration_end_line") or start + max(native.get("line_count", 1), 1) - 1
    owned = "\n".join(text.splitlines()[start - 1:end])
    code = owned
    language = {".m": "objc", ".mm": "objcxx", ".storyboard": "interface_builder",
                ".xib": "interface_builder"}.get(ref_path.suffix, "swift")
    if language == "swift":
        compiler = native.get("ui_obligations", {}).get("compiler_membership", {})
        if branches := compiler.get("swift_branches"):
            from swift_build_views import selected_source
            text = selected_source(raw, branches)
        swift = SwiftSource(text)
        qualified_name = native.get("qualified_name") or native["view_name"]
        declaration = next((row for row in swift.declarations
                            if row["qualified_name"] == qualified_name and row["line"] == start), None)
        if declaration:
            code = swift.owned_text(declaration, code=True)
    frameworks = ({"swiftui"} if native["type"].startswith("SwiftUI") else {"uikit"})
    bridges = native.get("ui_obligations", {}).get("uikit_bridges", [])
    if frameworks == {"swiftui"} and (bridges or re.search(r"\b(?:UIViewRepresentable|UIViewControllerRepresentable|UIHostingController)\b", code)):
        frameworks.add("uikit")
    dimensions = {"entrypoints", "data_flow", "accessibility"}
    if "swiftui" in frameworks:
        dimensions |= {"modifier_order", "binding_flow", "environment", "task_lifetime"}
    if "uikit" in frameworks:
        dimensions |= {"controller_lifecycle", "layout_constraints", "event_connections", "delegates"}
    if language == "swift":
        dimensions |= {"optionality", "value_reference_semantics", "concurrency_model"}
    elif language in {"objc", "objcxx"}:
        dimensions |= {"nullability", "ownership", "dynamic_dispatch"}
    else:
        dimensions |= {"mounted_connections", "initial_scene"}
    result = {"source": {"path": ref_path.as_posix(), "lines": [start, end], "sha256": sha256(raw).hexdigest()},
              "languages": [language], "frameworks": sorted(frameworks),
              "dimensions": sorted(dimensions), "state_signals": sorted(set(WRAPPERS.findall(code))),
              "interaction_signal": bool(EVENTS.search(code))}
    if bridges:
        result["uikit_bridges"] = bridges
    if include_native_controls and language == 'swift' and 'swiftui' in frameworks:
        swift_source = SwiftSource(text)
        shadowed = set(re.findall(r'\b(?:struct|class|enum|typealias|func|let|var)\s+(\w+)', swift_source.lex.code))
        imported = bool(re.search(r'\bimport\s+SwiftUI\b', swift_source.lex.code))
        candidates = []
        for item in native_controls().catalogue():
            name = item['source_api'].split('.')[-1]
            prefix = r'(?:SwiftUI\.)?' if imported and name not in shadowed else r'SwiftUI\.'
            matches = list(re.finditer(rf'(?<![\w.]){prefix}{name}\s*(?=[({{])', code))
            if matches:
                candidates.append({**item, 'source_lines': sorted({code.count('\n', 0, m.start()) + 1 for m in matches})})
        result['native_control_candidates'] = candidates
        result['native_control_text_styles'] = native.get('ui_obligations', {}).get('text_style_fidelity', [])
    if native_ui := native.get("ui_obligations", {}).get("uikit_source"):
        references = native_ui["supporting_sources"]
        for reference in references:
            relative = Path(reference["path"])
            support = (source / relative).resolve()
            if relative.is_absolute() or not support.is_relative_to(source):
                raise ValueError(f"Objective-C source escapes the project: {relative}")
            if sha256(support.read_bytes()).hexdigest() != reference["sha256"]:
                raise ValueError(f"Objective-C supporting source changed since Spec: {relative}")
        result.update(supporting_sources=references, uikit_source=native_ui)
        result["interaction_signal"] = bool(
            native_ui["target_actions"] or any(
                connection["kind"] in {"action", "segue"}
                for view in native_ui["interface_builder"] for connection in view["connections"]))
    return result


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not re.match(r"(?i)^(?:todo|tbd|待补|待填)(?:\b|[:：]|$)", value.strip())


def _index(rows, name):
    if not isinstance(rows, list):
        raise ValueError(f"{name} must be an array")
    result = {}
    for row in rows:
        ident = row.get("id") if isinstance(row, dict) else None
        if not isinstance(ident, str) or not ID.fullmatch(ident) or ident in result:
            raise ValueError(f"{name} has an invalid or duplicate ID: {ident}")
        result[ident] = row
    return result


def _strings(values):
    return isinstance(values, list) and all(_text(value) for value in values)


def _binding(row, source_ref, label, *, supporting_sources=()):
    evidence = row.get("source")
    lines = evidence.get("lines") if isinstance(evidence, dict) else None
    if (not isinstance(lines, list) or len(lines) != 2 or any(type(n) is not int for n in lines)
            or not any(ref["lines"][0] <= lines[0] <= lines[1] <= ref["lines"][1]
                       and evidence == {**ref, "lines": lines} for ref in (source_ref, *supporting_sources))):
        raise ValueError(f"{label} is missing current evidence inside the owning declaration")


def _required_text(row, names, label):
    if any(not _text(row.get(name)) for name in names):
        raise ValueError(f"{label} needs {', '.join(names)}")


def _non_ui_facts(data, page_id, inputs):
    """Keep native-fact pending behavior for a verified non-viewport subject."""
    source, supporting = inputs["source"], inputs.get("supporting_sources", ())
    facts = data.get("native_facts")
    if not isinstance(facts, dict) or facts.keys() != set(inputs["dimensions"]):
        raise ValueError(f"{page_id} must address native facts: {', '.join(inputs['dimensions'])}")
    pending = []
    for name, fact in facts.items():
        if not isinstance(fact, dict) or fact.get("status") not in {"observed", "unknown", "not_applicable"}:
            raise ValueError(f"{page_id}: invalid status for {name}")
        _binding(fact, source, name, supporting_sources=supporting)
        _required_text(fact, ("detail",), name)
        if fact["status"] == "unknown":
            _required_text(fact, ("next_evidence",), name)
            pending.append(name)
    return sorted(pending)


def validate(data, page_id, inputs, acceptance):
    from ios_conversion_contract import enabled as contract_driven, validate as validate_conversion
    if (not isinstance(data, dict) or data.get("schema_version") != 2 or data.get("page_id") != page_id
            or data.get("source") != inputs["source"]):
        raise ValueError(f"{page_id} needs the current schema-2 source identity")
    if "source_surface" in inputs or "source_surface" in data:
        from source_surface_applicability import non_ui_contract
        if non_ui_contract(data, inputs):
            return _non_ui_facts(data, page_id, inputs)
    source = inputs["source"]
    supporting = inputs.get("supporting_sources", ())
    nodes, layouts = (_index(data.get(name), name) for name in ("components", "layout"))
    states, actions = (_index(data.get(name), name) for name in ("states", "interactions"))
    if not nodes or nodes.keys() != layouts.keys() or sum(node.get("parent") is None for node in nodes.values()) != 1:
        raise ValueError(f"{page_id} needs one root and exactly one layout per component")
    for ident, node in nodes.items():
        label = f"component {ident}"
        _binding(node, source, label, supporting_sources=supporting)
        _required_text(node, ("source_kind", "target_component", "condition", "content"), label)
        if 'native_control' in node:
            control = native_controls().validate_control(node['native_control'])
            if control['kind'] not in {c['kind'] for c in inputs.get('native_control_candidates', ())}:
                raise ValueError(f'{label}: native control API is not evidenced in the owning source')
            styles = [r for r in inputs.get('native_control_text_styles', ())
                      if r['control'] == control['source_api'].split('.')[-1]
                      and node['source']['lines'][0] <= r['line'] <= node['source']['lines'][1]]
            identities = {r.get('target_id', r['id']) for r in styles}
            known = any('values' in r.get(role, {}).get('color', {}) or 'value_pt' in r.get(role, {}).get('size', {})
                        for r in styles for role in ('text', 'placeholder'))
            if (known or 'source_style_id' in control) and control.get('source_style_id') not in identities:
                raise ValueError(f'{label}: native control needs its exact source text style identity')
            for style in control['style']:
                _binding(style, source, label + '/' + style['property'], supporting_sources=supporting)
            for binding in control.get('bindings', []):
                _binding(binding, source, label + '/' + binding['property'], supporting_sources=supporting)
            if not contract_driven(data) and node['target_component'] in {'Text', 'Button', 'TextInput', 'TextArea', 'Toggle', 'Slider', 'Row',
                                             'Select', 'DatePicker', 'Progress', 'LoadingProgress'}:
                raise ValueError(f'{label}: native_control needs its own named output component')
        if not IDENTIFIER.fullmatch(node["target_component"]):
            raise ValueError(f"{label} must name an ArkUI constructor or local builder")
        if "parent" not in node:
            raise ValueError(f"{label} needs an explicit parent or null")
        seen = {ident}
        parent = node["parent"]
        while parent is not None:
            if not isinstance(parent, str) or parent not in nodes or parent in seen:
                raise ValueError(f"{label} has an unknown or cyclic parent")
            seen.add(parent)
            parent = nodes[parent].get("parent")
        layout = layouts[ident]
        _binding(layout, source, f"layout {ident}", supporting_sources=supporting)
        _required_text(layout, ("axis", "alignment", "spacing", "size", "flex_and_clipping", "safe_area"), f"layout {ident}")
        if layout.get("basis") not in {"source", "container", "runtime_observation", "system_default"} or not _strings(layout.get("modifier_order")):
            raise ValueError(f"layout {ident} needs its measurement basis and ordered modifiers")
    names = set()
    for ident, state in states.items():
        label = f"state {ident}"
        _binding(state, source, label, supporting_sources=supporting)
        _required_text(state, ("source_name", "source_type", "source_owner", "initial_value", "lifetime",
                               "target_property", "target_type"), label)
        if not IDENTIFIER.fullmatch(state["target_property"]) or not _strings(state.get("readers")) or not state["readers"] or not _strings(state.get("writers")):
            raise ValueError(f"{label} needs a typed implementation property and real consumers")
        if state.get("initial_value_basis") not in {"source", "runtime_observation", "system_default"}:
            raise ValueError(f"{label} needs a source, observed or default initial value basis")
        if "preview" in state["initial_value"].casefold() and state["initial_value_basis"] == "source":
            raise ValueError(f"{label} uses a preview as the product initial value")
        if "entry" in state and (not isinstance(state["entry"], str)
                or state["entry"] not in {"build", "aboutToAppear", "aboutToDisappear", "onPageShow", "onPageHide"}):
            raise ValueError(f"{label} names an unsupported ArkUI lifecycle entry")
        names.add(state["source_name"])
    if missing := set(inputs["state_signals"]) - names:
        raise ValueError(f"{page_id} is missing source state: {', '.join(sorted(missing))}")
    for ident, action in actions.items():
        label = f"interaction {ident}"
        _binding(action, source, label, supporting_sources=supporting)
        _required_text(action, ("trigger", "precondition", "handler", "effect", "return_or_dismiss", "target_handler"), label)
        refs, affected = action.get("acceptance"), action.get("states")
        if (not isinstance(action.get("node"), str) or action["node"] not in nodes
                or not IDENTIFIER.fullmatch(action["target_handler"])
                or not _strings(affected) or set(affected) - states.keys()
                or not _strings(refs) or not refs or set(refs) - acceptance):
            raise ValueError(f"{label} needs its node, implementation handler and approved acceptance references")
        if action.get("entry", "build") not in {"build", "aboutToAppear", "aboutToDisappear", "onPageShow", "onPageHide"}:
            raise ValueError(f"{label} names an unsupported ArkUI lifecycle entry")
    for group, entries, signal in (("states", states, inputs["state_signals"]),
                                   ("interactions", actions, inputs["interaction_signal"])):
        if not entries and (signal or not _text(data.get("not_applicable", {}).get(group))):
            raise ValueError(f"{page_id}: empty {group} needs a source-backed not-applicable reason")
    facts = data.get("native_facts")
    if not isinstance(facts, dict) or facts.keys() != set(inputs["dimensions"]):
        raise ValueError(f"{page_id} must address native facts: {', '.join(inputs['dimensions'])}")
    pending = []
    for name, fact in facts.items():
        if not isinstance(fact, dict) or fact.get("status") not in {"observed", "unknown", "not_applicable"}:
            raise ValueError(f"{page_id}: invalid status for {name}")
        _binding(fact, source, name, supporting_sources=supporting)
        _required_text(fact, ("detail",), name)
        if fact["status"] == "unknown":
            _required_text(fact, ("next_evidence",), name)
            pending.append(name)
    if (facts.get("binding_flow", {}).get("status") == "not_applicable"
            and inputs["state_signals"]):
        raise ValueError(f"{page_id}: binding_flow must account for source state")
    validate_conversion(data, lambda row, label: _binding(row, source, label, supporting_sources=supporting))
    return sorted(pending)


def _ids(values):
    return (isinstance(values, list) and all(isinstance(value, str) and ID.fullmatch(value) for value in values)
            and len(set(values)) == len(values))


def safe_area_states(data, page, *, required=False, enforce_complete=True):
    """Resolve each described state against the author's current iOS originals."""
    if "source_surface" in page.get("page_contract_input", {}):
        from source_surface_applicability import non_ui_contract
        if non_ui_contract(data, page["page_contract_input"]):
            return {}
        return _hosted_safe_area_states(data, page)
    if 'safe_area' not in data and not required:
        return {}
    contract = data.get('safe_area')
    if not isinstance(contract, dict) or set(contract) != {'schema_version', 'states'} or contract['schema_version'] != 1:
        raise ValueError(f"{page['id']} needs a version-1 safe_area state contract")
    rows = _index(contract['states'], 'safe area states')
    if not rows:
        raise ValueError(f"{page['id']} needs at least one safe area state")
    observations = {row['state_id']: row for row in page['observations']}
    author = page['page_contract_input']
    states = {}
    for ident, row in rows.items():
        label = f"{page['id']}/{ident}"
        _binding(row, author['source'], label)
        if row.get('status') == 'unknown':
            _required_text(row, ('reason', 'next_evidence'), label)
            if enforce_complete:
                raise ValueError(f"{label}: unresolved safe area source evidence: {row['reason']}")
            continue
        observation = observations.get(row.get('observation_state') or ident)
        if row.get('status') != 'observed' or not observation or observation['status'] != 'observed':
            raise ValueError(f"{label} needs the full iOS screenshot and native tree for this state")
        if (row.get('theme') not in {'light', 'dark'} or row.get('layer') not in {'page', 'modal'}
                or row.get('mode') not in {'background_only', 'window_fullscreen'}
                or not _text(row.get('window_owner')) or type(row.get('first_package')) is not bool):
            raise ValueError(f"{label} needs theme, layer, window mode and first package selection")
        background, foreground = row.get('background'), row.get('foreground')
        if (not isinstance(background, dict) or set(background) != {'owner', 'id', 'source', 'edges'}
                or not all(_text(background[k]) for k in ('owner', 'id', 'source'))
                or not _ids(background['edges']) or set(background['edges']) - {'top', 'bottom', 'start', 'end'}):
            raise ValueError(f"{label} needs a source background, owning page, target layer and extension edges")
        if (not isinstance(foreground, dict) or set(foreground) != {'id', 'protected_controls', 'extension'}
                or not _text(foreground['id']) or foreground['id'] == background['id']
                or not _ids(foreground['protected_controls'])
                or (foreground['extension'] is not None and not _text(foreground['extension']))):
            raise ValueError(f"{label} needs a distinct foreground layer and protected control list")
        if (row['mode'] == 'window_fullscreen') != bool(foreground['extension']):
            raise ValueError(f"{label} needs a source reason for extending content into a fullscreen window")
        tab = row.get('tab')
        if not isinstance(tab, dict) or tab.get('visibility') not in {'interactive', 'background', 'hidden', 'absent'}:
            raise ValueError(f"{label} needs the observed Tab visibility")
        if tab['visibility'] in {'interactive', 'background'}:
            box = tab.get('ios_frame_pt')
            if (set(tab) != {'visibility', 'ios_frame_pt', 'capsule_id', 'action_ids', 'scroll_end'}
                    or not isinstance(box, list) or len(box) != 4
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in box)
                    or not (0 <= box[0] < box[2] and 0 <= box[1] < box[3])
                    or not _text(tab['capsule_id']) or not _ids(tab['action_ids']) or not tab['action_ids']
                    or not _text(tab['scroll_end'])):
                raise ValueError(f"{label} needs the visible Tab frame, touch IDs and scroll-end behavior")
        elif set(tab) != {'visibility'}:
            raise ValueError(f"{label} may not declare an interactive frame for a hidden or absent Tab")
        restore = row.get('restore_to')
        if row['layer'] == 'modal':
            if (not isinstance(restore, dict) or set(restore) != {'page_id', 'state_id'}
                    or not all(_text(name) for name in restore.values()) or tab['visibility'] == 'interactive'):
                raise ValueError(f"{label} needs a modal close target and the Tab's actual non-interactive layer")
        elif restore is not None or tab['visibility'] == 'background':
            raise ValueError(f"{label} declares a modal-only restore or underlay on an ordinary page")
        states[ident] = {**row, 'ios_originals': {key: observation[key] for key in ('image', 'tree')}}
    return states


def _hosted_safe_area_states(data, page):
    from ios_hosted_surface import validate_host_slot_context
    from source_surface_applicability import _fields, _error
    contract = data.get('safe_area')
    _fields(contract, {'schema_version', 'states'}, 'hosted safe_area')
    if type(contract['schema_version']) is not int or contract['schema_version'] != 1:
        _error('hosted safe_area requires schema 1')
    rows = _index(contract['states'], 'hosted safe area states')
    projections = _index([dict(p, id=p['subject_state_id']) for p in page.get('hosted_observations', [])], 'hosted observations')
    if not rows or set(rows) != set(projections):
        _error('hosted safe area must cover every exact verified child state')
    # No raw child observation is manufactured from a carrier original.
    native_form = any(row.get('trigger_id') == 'native_form' and row.get('forms') for row in page.get('style_candidates', []))
    if native_form:
        from source_surface_applicability import _capability_error
        _capability_error('TOOL.SOURCE_SURFACE.HOSTED_FORM_UNSUPPORTED',
            'hosted native Form requires a separate geometry contract; retain current BLOCKED', [page['id']])
    states = {}
    for ident, row in rows.items():
        _fields(row, {'id', 'source', 'status', 'host_slot_context'}, 'hosted safe area state')
        _binding(row, page['page_contract_input']['source'], ident)
        if row['status'] != 'hosted_observed':
            _error('hosted UI needs an explicit hosted_observed slot context')
        projection = {k: v for k, v in projections[ident].items() if k != 'id'}
        if projection['subject_page_id'] != page['id']:
            _error('hosted original belongs to a different child')
        context = validate_host_slot_context(row['host_slot_context'], projection,
            projection['carrier_safe_area'], [c['id'] for c in data['components']], native_form=native_form)
        states[ident] = {**context, 'id': ident, 'status': 'hosted_observed', 'mode': 'hosted_slot',
            'evidence_page_id': projection['carrier_page_id'], 'observation_state': projection['carrier_state_id'],
            'ios_originals': {k: projection['artifacts'][k] for k in ('image', 'tree')},
            'hosted_projection': projection}
    return states


def form_layout_states(data, page, *, required=False, enforce_complete=True):
    if "source_surface" in page.get("page_contract_input", {}):
        from source_surface_applicability import non_ui_contract
        if non_ui_contract(data, page["page_contract_input"]):
            return {}
        if 'form_layout' in data or any(row.get('trigger_id') == 'native_form' and row.get('forms') for row in page.get('style_candidates', [])):
            from source_surface_applicability import _capability_error
            _capability_error('TOOL.SOURCE_SURFACE.HOSTED_FORM_UNSUPPORTED',
                'hosted native Form requires a separate geometry contract; retain current BLOCKED', [page['id']])
        return {}
    forms = [form for row in page['style_candidates'] if row['trigger_id'] == 'native_form' for form in row['forms']]
    if 'form_layout' not in data and not (required and forms):
        return {}
    contract = data.get('form_layout')
    if (not forms or not isinstance(contract, dict) or contract.get('schema_version') != 1
            or set(contract) != {'schema_version', 'states'}):
        raise ValueError(f"{page['id']} needs a version-1 Form layout sourced from its native Form")
    observations = {row['state_id']: row for row in page['observations']}
    states = _index(contract['states'], 'Form layout states')
    if not states:
        raise ValueError(f"{page['id']} needs at least one Form layout state")
    conditional = {str(row['line']) for form in forms for row in form['rows']
                   if row['condition_lines'] and row['role'] != 'Section'}
    result = {}
    for state, layout in states.items():
        label = f"{page['id']}/{state}"
        if layout.get('status') == 'unknown':
            _required_text(layout, ('reason', 'next_evidence'), label)
            if enforce_complete:
                raise ValueError(f"{label}: unresolved Form layout source evidence: {layout['reason']}")
            continue
        observation = observations.get(layout.get('observation_state') or state)
        if layout.get('status') != 'observed' or not observation or observation['status'] != 'observed':
            raise ValueError(f'{label}: Form layout requires the same-state iOS image and tree')
        layer = layout.get('layer', 'active')
        if layer not in ('active', 'background'):
            raise ValueError(f'{label}: Form layout layer must be active or background')
        frames = _index(layout.get('frames'), 'Form frames')
        if sum(row.get('role') == 'form' for row in frames.values()) != len(forms):
            raise ValueError(f'{label}: Form layout needs one mounted surface per native Form')
        if any(not row['condition_lines'] for form in forms for row in form['rows'] if row['role'] == 'Section'
               ) and not any(row.get('role') == 'section' for row in frames.values()):
            raise ValueError(f'{label}: missing Form section frame')
        visibility = layout.get('conditional_rows', {})
        if (not isinstance(visibility, dict) or visibility.keys() != conditional
                or any(not isinstance(row, dict) or set(row) != {'id', 'visible'} or not _text(row['id'])
                       or type(row['visible']) is not bool or (row['id'] in frames) != row['visible']
                       for row in visibility.values())):
            raise ValueError(f'{label}: bind each conditional Form control to its visible or absent state')
        for ident, frame in frames.items():
            if frame.get('role') not in {'form', 'section', 'heading', 'row', 'control', 'separator'}:
                raise ValueError(f'{label}/{ident}: invalid Form frame role')
            source = frame.get('origin')
            if layer == 'background' and frame['role'] == 'form' and source != 'tree':
                raise ValueError(f'{label}/{ident}: a background Form needs an iOS native tree anchor')
            if source == 'tree' and type(frame.get('tree_line')) is int and frame['tree_line'] >= 1:
                continue
            box = frame.get('image_box_px')
            if (source != 'image' or not isinstance(box, list) or len(box) != 4
                    or any(type(num) is not int for num in box)
                    or not (0 <= box[0] < box[2] and 0 <= box[1] < box[3])):
                raise ValueError(f'{label}/{ident}: Form geometry needs a native tree line or original image box')
        if 'layout_links' in layout:
            links = _index(layout['layout_links'], 'Form layout links')
            for child, link in links.items():
                parent, after = link.get('parent'), link.get('after')
                if (child not in frames or not _text(parent) or parent not in frames or parent == child
                        or frames[parent]['role'] not in {'form', 'section', 'row'}
                        or frames[child]['role'] == 'form'):
                    raise ValueError(f'{label}/{child}: invalid Form layout parent')
                if after is not None and (not _text(after) or after == child or
                                          links.get(after, {}).get('parent') != parent):
                    raise ValueError(f'{label}/{child}: Form predecessor must be in the same layout group')
            for child in links:
                seen = set()
                current = child
                while current in links:
                    if current in seen:
                        raise ValueError(f'{label}/{child}: cyclic Form layout parents')
                    seen.add(current)
                    current = links[current]['parent']
        styles = layout.get('style_sources')
        fields = {'surface_outline', 'group_spacing', 'row_height', 'insets', 'separator'}
        if not isinstance(styles, dict) or styles.keys() != fields:
            raise ValueError(f'{label}: record the provenance of all Form surface and row style fields')
        for name, record in styles.items():
            if (not isinstance(record, dict) or record.get('origin') not in {'declared', 'inherited', 'system_default', 'tree', 'image'}
                    or not _text(record.get('detail'))):
                raise ValueError(f'{label}: Form {name} needs a source basis and detail')
            if record['origin'] in {'declared', 'inherited'}:
                _binding(record, page['page_contract_input']['source'], f'{label}: Form {name}')
        result[state] = {**layout, 'ios_originals': {key: observation[key] for key in ('image', 'tree')}}
    return result


def plan_binding(unit, owners, row):
    """Project the page's intended targets into existing UI delivery ownership."""
    data = row["contract"]
    from ios_conversion_contract import plan_fields
    page_id = unit["page_id"]

    def owner(target_page):
        selected = owners.get(target_page)
        output = selected.get("output") if selected else None
        file = output.get("file") if isinstance(output, dict) else None
        symbol = output.get("symbol") if isinstance(output, dict) else None
        if not isinstance(file, str) or not file.endswith(".ets") or not isinstance(symbol, str) or not IDENTIFIER.fullmatch(symbol):
            raise ValueError(f"{page_id} has no concrete approved output for {target_page}")
        return {"unit_id": selected["unit_id"], "file": file, "symbol": symbol}

    local = owner(page_id)
    reused = {}
    for action in data["interactions"]:
        key = action.get("handler_page", page_id), action["target_handler"]
        group = action.get("reuse_group")
        if key in reused and (not _text(group) or group != reused[key]):
            raise ValueError(f"{page_id} has multiple interactions claiming the same handler without an explicit reuse group")
        reused[key] = group
    areas = {}
    for ident, state in row.get('safe_area_states', {}).items():
        window, background = owner(state['window_owner']), owner(state['background']['owner'])
        areas[ident] = {
            **state, 'window_target': window, 'background_target': background, 'active_target': local,
            'foreground_avoidance': ('system' if state['mode'] == 'background_only' else 'shared_dynamic_once'),
        }
        if state['mode'] == 'hosted_slot':
            areas[ident].update(carrier_target=owner(state['carrier_page_id']), foreground_avoidance='host_slot')
    return {
        "schema_version": 2, "spec": row["spec"],
        **plan_fields(data),
        "nodes": [{"id": node["id"], "component": node["target_component"], "target": local,
                   **({'native_control': node['native_control'],
                       'native_control_template': native_controls().template_ref(node['native_control'])}
                      if 'native_control' in node else {})}
                  for node in data["components"]],
        "states": [{"id": state["id"], "property": state["target_property"], "type": state["target_type"],
                    "producer": owner(state.get("producer_page", page_id)), "consumer": local,
                    **({"entry": state["entry"]} if "entry" in state else {})}
                   for state in data["states"]],
        "interactions": [{"id": action["id"], "method": action["target_handler"], "node": action["node"],
                          "entry": action.get("entry", "build"),
                          "producer": owner(action.get("handler_page", page_id)), "consumer": local}
                         for action in data["interactions"]],
        **({"safe_area_states": areas} if areas else {}),
        **({"form_layout_states": row["form_layout_states"]} if row.get("form_layout_states") else {}),
    }


def plan_page_owners(units):
    owners = {}
    for unit in units:
        if not isinstance(unit, dict) or not isinstance(page_id := unit.get("page_id"), str):
            continue
        if page_id in owners:
            raise ValueError(f"page contract has multiple writer units for {page_id}")
        owners[page_id] = unit
    return owners
