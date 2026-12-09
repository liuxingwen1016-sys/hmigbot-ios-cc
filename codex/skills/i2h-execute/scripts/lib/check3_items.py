"""Versioned CHECK-3 item decisions after native and appearance evidence replay."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json

CONTRACT = 'check3-items-v1'
KINDS = {'platform_native', 'app_layout', 'asset', 'clipping', 'state', 'interaction', 'app_style', 'evidence'}
DISPOSITIONS = {'PASS', 'FAIL', 'UNRESOLVED', 'PLATFORM_DIFFERENCE'}
RULES = {
    'toggle.thumb_shape': ('toggle', {'circle', 'rounded_rect'}),
    'status_bar.indicator_style': ('status_bar', {'system_glyphs'}),
}
FORM_AXES = ('left', 'top', 'right', 'bottom', 'width', 'height')


def content_id(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 500 and value == value.strip()


def _strings(values):
    return (isinstance(values, list) and bool(values) and all(_text(value) for value in values)
            and len(values) == len(set(values)))


def policy(value, frames):
    """Validate a policy which takes effect only through the alignment approval."""
    if (not isinstance(value, dict) or value.keys() != {'contract', 'rules', 'strict'}
            or value['contract'] != CONTRACT or not isinstance(value['rules'], list)
            or not isinstance(value['strict'], list)):
        raise ValueError('invalid CHECK-3 item policy')
    states = {(row['page_id'], row['state_id']) for row, _ in frames.values()}
    seen = set()
    for row in value['rules']:
        if (not isinstance(row, dict)
                or row.keys() != {'property', 'anchor', 'ios_label', 'target_id', 'page_id', 'states', 'themes',
                                  'ios_values', 'harmony_values', 'layer', 'ios_versions', 'harmony_versions'}
                or row['property'] not in RULES
                or not all(_text(row[key]) for key in ('anchor', 'ios_label', 'target_id', 'page_id'))
                or row['layer'] not in {'active', 'background'}
                or not all(_strings(row[key]) for key in ('states', 'themes', 'ios_values', 'harmony_values',
                                                         'ios_versions', 'harmony_versions'))
                or set(row['themes']) - {'light', 'dark'}
                or set(row['ios_values'] + row['harmony_values']) - RULES[row['property']][1]
                or any((row['page_id'], state) not in states for state in row['states'])):
            raise ValueError('CHECK-3 platform rule requires an approved component, attribute and explicit applicability')
        for state in row['states']:
            for theme in row['themes']:
                key = row['page_id'], state, theme, row['anchor'], row['property']
                if key in seen:
                    raise ValueError('overlapping CHECK-3 platform rules')
                seen.add(key)
    for row in value['strict']:
        if (not isinstance(row, dict) or row.keys() != {'page_id', 'anchor', 'property'}
                or not all(_text(row[key]) for key in row) or row['page_id'] not in {page for page, _ in states}):
            raise ValueError('invalid project-specific CHECK-3 requirement')
    return value


def checked_observations(value):
    """Model output describes differences and evidence gaps; it cannot grant a waiver."""
    if (not isinstance(value, dict) or value.keys() != {'contract', 'coverage', 'observations'}
            or value['contract'] != CONTRACT or value['coverage'] not in {'complete', 'partial'}
            or not isinstance(value['observations'], list) or len(value['observations']) > 256):
        raise ValueError('invalid CHECK-3 appearance item contract')
    seen = set()
    for row in value['observations']:
        base = {'anchor', 'property', 'kind', 'observation', 'reason'}
        if (not isinstance(row, dict) or row.keys() - (base | {'values'}) or base - row.keys()
                or not all(_text(row[key]) for key in base) or row['kind'] not in KINDS
                or row['observation'] not in {'match', 'different', 'unobserved'}
                or (row['kind'] == 'clipping') != (row['property'] == 'clipping')):
            raise ValueError('invalid CHECK-3 appearance observation')
        key = row['anchor'], row['property']
        if key in seen:
            raise ValueError('duplicate CHECK-3 appearance observation')
        seen.add(key)
        if 'values' in row and (not isinstance(row['values'], dict)
                                or row['values'].keys() != {'ios', 'harmony'}
                                or not all(_text(item) for item in row['values'].values())):
            raise ValueError('appearance values must be specific to both platforms')
    return value


def check(cid, anchor, attribute, rule, disposition, *, kind, reason, evidence, measurement=None,
          rule_version=None, approval=None):
    if disposition not in DISPOSITIONS:
        raise ValueError('unsupported CHECK-3 item disposition')
    return {'comparison_id': cid, 'anchor': anchor, 'property': attribute, 'rule': rule,
            'disposition': disposition, 'kind': kind, 'reason': reason, 'evidence': evidence,
            **({'measurement': measurement} if measurement is not None else {}),
            **({'rule_version': rule_version} if rule_version is not None else {}),
            **({'approval': approval} if approval is not None else {})}


def key(item):
    return tuple(item[field] for field in ('comparison_id', 'anchor', 'property', 'rule'))


def tally(items):
    counts = Counter(row['disposition'] for row in items)
    return {'blocking_failures': counts['FAIL'], 'platform_differences': counts['PLATFORM_DIFFERENCE'],
            'unresolved_required': counts['UNRESOLVED'], 'passed_checks': counts['PASS']}


def verdict(items):
    counts = tally(items)
    return ('FAIL' if counts['blocking_failures'] else
            'BLOCKED' if counts['unresolved_required'] or not items else 'PASS')


def viewport_items(findings, evidence, disposition='FAIL', rule_version=None):
    return [
        check(row['comparison_id'], f"{row.get('role', 'viewport')}:{row.get('label', '')}",
              'clipping' if row['code'] == 'target_control_clipped' else row['code'], 'viewport',
              disposition, kind='clipping' if row['code'] == 'target_control_clipped' else 'app_layout',
              reason=row['code'], evidence=evidence, measurement=row, rule_version=rule_version)
        for row in findings
    ]


def _native_witness(rule, pair, context, ios_tree, target_tree, standard):
    from .ios_ui_relationships import _window_contract, collect_ios

    if not context or set(context) != {'ios', 'harmony'}:
        return False
    theme = context['ios'].get('color_scheme')
    if (theme not in rule['themes'] or context['harmony'].get('color_scheme') != theme
            or ('any' not in rule['ios_versions']
                and (pair['baseline'].get('device') or {}).get('os_version') not in rule['ios_versions'])
            or 'any' not in rule['harmony_versions']):
        # Current arrival records do not attest the target OS version.
        return False
    if rule['property'] == 'status_bar.indicator_style':
        # The independent status bar check proves system ownership and readable foreground.
        # It also checks the application background, so an allowance cannot hide a white strip.
        return (rule['layer'] == 'active' and rule['target_id'] == 'StatusBarBox'
                and (standard or {}).get('status_bar') == 'PASS')
    bundle = (pair.get('target_observation') or {}).get('bundle')
    if not bundle:
        return False
    native = _window_contract()
    window = native.focused_window(target_tree, bundle)
    if not window:
        return False
    records = native._visible_window_records(window, bundle, window['attributes'].get('hostWindowId'))
    active = native._active_modal_index(records)
    modal = set(native._subtree(records, active)) if active is not None else set()
    if rule['layer'] == 'background' and active is None:
        return False
    allowed = (modal if active is not None and rule['layer'] == 'active'
               else set(range(len(records))) - modal)
    targets = [index for index, row in enumerate(records) if row['attributes'].get('id') == rule['target_id']]
    if len(targets) != 1 or targets[0] not in allowed:
        return False
    target = records[targets[0]]['attributes']
    if (target.get('type') != 'Toggle' or 'thumbColor' in target or 'thumbShape' in target
            or not target.get('bounds') or target.get('bounds') != target.get('origBounds')):
        return False
    _, anchors = collect_ios(ios_tree)
    return sum(node.role == 'toggle' and node.label == rule['ios_label'] for node in anchors) == 1


def _local_approval(anchor, attribute, standard, surfaces):
    if anchor == 'editor_sample':
        for row in (standard or {}).get('editor_features', ()):
            if row['feature'] == attribute and row['status'] == 'PASS_PLATFORM_ADAPTATION':
                return row['approval']
    for row in (standard or {}).get('glass_button_surfaces', ()):
        if (anchor == f"button:{row['target_id']}" and row.get('disposition') == 'PASS_PLATFORM_ADAPTATION'
                and attribute in row['allowed_differences']):
            return row['approval']
    for row in surfaces:
        if (anchor == row['obligation_id'] and row['status'] == 'PASS'
                and attribute in row.get('accepted_local_differences', ())):
            return row['runtime']
    return None


def appearance_coverage_incomplete(appearance):
    observed = appearance.get('appearance_items')
    return (observed is None or observed['coverage'] != 'complete' or appearance['verdict'] == 'UNRESOLVED'
            or (appearance['verdict'] == 'FAIL'
                and not any(row['observation'] == 'different' for row in observed['observations'])))


def appearance_items(cid, appearance, pair, *, original_refs, scope_policy=None, context=None,
                     ios_tree=None, target_tree=None, standard=None, surfaces=(), strict_style=False):
    observed = appearance.get('appearance_items')
    if observed is None:
        disposition = 'UNRESOLVED' if scope_policy else {'PASS': 'PASS', 'FAIL': 'FAIL'}.get(
            appearance.get('verdict'), 'UNRESOLVED')
        return [check(cid, 'screen', 'coverage', 'legacy_appearance', disposition, kind='evidence',
                      reason=('required structured observations missing' if scope_policy
                              else 'historical whole-screen appearance'), evidence=original_refs)]
    evidence = {**original_refs, 'review_receipt': appearance['review_receipt']}
    observed = checked_observations(observed)
    rows = []
    for raw in observed['observations']:
        anchor, attribute, kind = raw['anchor'], raw['property'], raw['kind']
        disposition = {'match': 'PASS', 'different': 'FAIL', 'unobserved': 'UNRESOLVED'}[raw['observation']]
        approval = None
        if kind == 'platform_native' and disposition == 'FAIL' and scope_policy:
            blocked = {'page_id': pair['page_id'], 'anchor': anchor, 'property': attribute} in scope_policy['strict']
            for rule in scope_policy['rules'] if not (blocked or strict_style) else ():
                if (rule['page_id'], rule['anchor'], rule['property']) != (pair['page_id'], anchor, attribute):
                    continue
                if pair['state_id'] not in rule['states']:
                    continue
                theme = (context or {}).get('ios', {}).get('color_scheme')
                if theme and theme not in rule['themes']:
                    continue
                values = raw.get('values', {})
                if values and (values['ios'] not in rule['ios_values'] or values['harmony'] not in rule['harmony_values']):
                    continue
                if not values or not _native_witness(rule, pair, context, ios_tree, target_tree, standard):
                    disposition = 'UNRESOLVED'
                    continue
                disposition = 'PLATFORM_DIFFERENCE'
                approval = {'contract': CONTRACT, 'rule_sha256': content_id(rule), 'rule': rule}
                break
            if not blocked and disposition == 'FAIL':
                approval = _local_approval(anchor, attribute, standard, surfaces)
                if approval:
                    disposition = 'PLATFORM_DIFFERENCE'
        rows.append(check(cid, anchor, attribute, 'viewport' if kind == 'clipping' else 'appearance', disposition,
                          kind=kind, reason=raw['reason'], evidence=evidence, measurement=raw.get('values'),
                          rule_version=CONTRACT, approval=approval))
    incomplete = appearance_coverage_incomplete(appearance)
    rows.append(check(cid, 'screen', 'coverage', 'appearance', 'UNRESOLVED' if incomplete else 'PASS',
                      kind='evidence', reason='partial appearance observation' if incomplete else 'paired images reviewed',
                      evidence=evidence, rule_version=CONTRACT))
    return rows


def merge_viewport(items, geometry):
    failures = [item for item in geometry if item['disposition'] == 'FAIL']
    by_key = Counter(key(item) for item in failures)
    matching = {key(item): item for item in failures if by_key[key(item)] == 1}
    kept = []
    for row in items:
        machine = matching.get(key(row))
        if machine is None or row['disposition'] != 'FAIL':
            kept.append(row)
        else:
            machine['evidence'] = {**machine['evidence'], 'appearance_observation': row['evidence']}
    return [*kept, *geometry]


def form_items(cid, form, evidence, *, method=None):
    """Expose frame geometry independently of the still-required outline review."""
    items = []
    tolerance = form.get('tolerance_pt')
    if type(tolerance) not in (float, int) or tolerance != 4.0:
        return items
    for row in form.get('frames', ()):
        if 'delta_edges_pt' in row:
            deltas = [*row['delta_edges_pt'], *row['delta_size_pt']]
            for axis, delta in zip(FORM_AXES, deltas, strict=True):
                items.append(check(cid, row['id'], axis, 'form_frame', 'PASS' if abs(delta) <= tolerance else 'FAIL',
                                   kind='app_layout', reason='native Form frame projection', evidence=evidence,
                                   rule_version=method or 'form-frame-projection-v1',
                                   measurement={'delta_pt': delta, 'tolerance_pt': tolerance,
                                                'source_box_pt': row['ios_box_pt']}))
        if row['status'] != 'PASS' and 'delta_edges_pt' not in row:
            items.append(check(cid, row['id'], 'identity', 'form_frame', row['status'], kind='evidence',
                               reason=row.get('reason', 'Form identity not confirmed'), evidence=evidence))
        if row.get('role') == 'section' and 'outline' in row:
            outline = row['outline']
            items.append(check(cid, row['id'], 'outline', 'form_outline',
                               outline if outline in {'PASS', 'FAIL'} else 'UNRESOLVED',
                               kind='app_style', reason='approved Form section outline', evidence=evidence))
        if (row['status'] == 'FAIL' and 'delta_edges_pt' in row and row.get('outline') != 'FAIL'
                and all(abs(value) <= tolerance for value in deltas)):
            items.append(check(cid, row['id'], 'viewport', 'form_frame', 'FAIL', kind='clipping',
                               reason='Form node is outside or clipped by the native viewport', evidence=evidence))
    for row in form.get('layout_metrics', ()):
        items.append(check(cid, row['id'], 'layout_links', 'form_frame', row['status'], kind='app_layout',
                           reason=row.get('reason', 'approved relative Form layout'), evidence=evidence,
                           measurement=row, rule_version='form-relative-layout-v1'))
    return items


def control_frame_items(cid, layout, evidence):
    tolerance = layout.get('tolerance_pt')
    if tolerance != 4.0:
        return []
    rows = []
    for row in layout['measurements']:
        for axis, delta in row['delta_pt'].items():
            rows.append(check(cid, f"{row['layer']}:button:{row['label']}", axis, 'control_frame',
                              'PASS' if abs(delta) <= tolerance else 'FAIL', kind='app_layout',
                              reason='same-layer native control projection', evidence=evidence,
                              rule_version=row.get('identity', 'unique-label-v1'),
                              measurement={'delta_pt': delta, 'tolerance_pt': tolerance,
                                           'source_box_pt': row['ios_pt']}))
    for row in layout['unresolved']:
        rows.append(check(cid, f"{row['layer']}:button:{row['label']}", 'identity', 'control_frame',
                          'UNRESOLVED', kind='evidence', reason=row['reason'], evidence=evidence))
    return rows


def _anchor(row, fallback):
    if 'id' in row:
        return row['id']
    if 'label' in row:
        return f"{row.get('role', 'control')}:{row['label']}"
    # Preserve the measured participants and axis for pairwise relationships.
    parts = {name: row[name] for name in ('left', 'right', 'first', 'second', 'from', 'to',
                                         'a', 'b', 'axis', 'anchor', 'anchors') if name in row}
    return content_id(parts)[:24] if parts else fallback


def mechanical_items(cid, relationship, relationship_verdict, standard, surfaces, evidence):
    items = []
    accepted = {row['original_index']: row for row in (standard or {}).get('accepted_geometry', ())}
    for index, row in enumerate(relationship['findings']):
        disposition = accepted.get(index)
        items.append(check(cid, _anchor(row, 'relationship'), row['code'], 'relationships',
                           'PLATFORM_DIFFERENCE' if disposition else 'FAIL', kind='app_layout',
                           reason=row['code'], evidence=evidence, measurement=row,
                           rule_version=relationship.get('schema_version'),
                           approval=(disposition or {}).get('approval')))
    for row in relationship.get('unlabeled_button_geometry', {}).get('findings', ()):
        items.append(check(cid, _anchor(row, 'button'), row['code'], 'unlabeled_button',
                           'FAIL', kind='app_layout', reason=row['code'], evidence=evidence, measurement=row))
    for field in ('unresolved', 'unresolved_horizontal_text_alignment'):
        for row in relationship.get(field, ()):
            detail = row if isinstance(row, dict) else {'label': str(row)}
            items.append(check(cid, _anchor(detail, 'relationship'), field, 'relationships', 'UNRESOLVED',
                               kind='evidence', reason='native relationship requires identity or usable geometry',
                               evidence=evidence, measurement=detail))
    for row in relationship.get('check3_alignment', {}).get('measurements', ()):
        if row.get('status') in {'PASS', 'FAIL', 'UNRESOLVED'}:
            items.append(check(cid, _anchor(row, 'alignment'), row.get('method', 'measurement'), 'alignment',
                               row['status'], kind='app_layout', reason=row.get('reason') or 'approved alignment',
                               evidence=evidence, measurement=row))
    if relationship_verdict != 'FAIL' or not any(row['disposition'] == 'FAIL' for row in items):
        items.append(check(cid, 'screen', 'required_relationships', 'relationships',
                           relationship_verdict if relationship_verdict in DISPOSITIONS else 'UNRESOLVED',
                           kind='app_layout', reason='required native relationships', evidence=evidence))
    for row in surfaces:
        result = row['status']
        items.append(check(cid, row['obligation_id'], 'surface', 'approved_surface',
                           result if result in DISPOSITIONS else 'UNRESOLVED', kind='app_style',
                           reason=row.get('reason') or 'approved surface', evidence=evidence, measurement=row))
    if not standard:
        return items
    for feature in standard.get('editor_features', ()):
        if feature['status'] == 'PASS_PLATFORM_ADAPTATION':
            items.append(check(cid, 'editor_sample', feature['feature'], 'approved_sample',
                               'PLATFORM_DIFFERENCE', kind='platform_native', reason='current approved local sample',
                               evidence=evidence, approval=feature['approval']))
    if form := standard.get('form_layout'):
        rows = form_items(cid, form, evidence)
        items.extend(rows or [_standard_item(cid, 'form_layout', form, evidence)])
    if controls := standard.get('control_frames'):
        items.extend(control_frame_items(cid, controls, evidence)
                     or [_standard_item(cid, 'control_frames', controls, evidence)])
    for name in ('status_bar', 'tab_material', 'calendar_equivalence', 'editor_date_equivalence',
                 'tab_material_calibration', 'bottom_safe_area', 'shared_tab_tint',
                 'safe_area', 'tab_backdrop_tint'):
        if name in standard:
            value = standard[name]
            for entry in value if isinstance(value, list) else (value,):
                items.append(_standard_item(cid, name, entry, evidence))
    if 'icon_measurements' in standard:
        items.extend(_standard_item(cid, 'icon', row, evidence, kind='asset')
                     for row in standard['icon_measurements'])
    elif 'icons' in standard:
        items.append(_standard_item(cid, 'icons', standard['icons'], evidence, kind='asset'))
    for name in ('sampled_text_colors', 'glass_button_surfaces'):
        items.extend(_standard_item(cid, name, row, evidence) for row in standard.get(name, ()))
    return items


def _standard_item(cid, name, value, evidence, *, kind='app_style'):
    row = value if isinstance(value, dict) else {'status': value}
    status = row['status']
    adaptation = row.get('platform_adaptation') if name == 'icon' and status == 'PASS' else None
    if adaptation:
        status = 'PLATFORM_DIFFERENCE'
    return check(cid, _anchor(row, 'screen'), name, 'visual_standard',
                 status if status in DISPOSITIONS else 'UNRESOLVED', kind=kind,
                 reason=row.get('reason') or 'approved visual standard', evidence=evidence, measurement=row,
                 rule_version=row.get('geometry_contract'), approval=adaptation)


def compare_rounds(previous, current):
    """Compare independently replayed ledgers, never equating a missing row to a repair."""
    groups = {name: [] for name in ('fixed', 'new', 'persisting', 'missing_evidence', 'not_comparable', 'rule_changed')}
    for cid in sorted(previous.keys() | current.keys()):
        before, after = previous.get(cid), current.get(cid)
        if before is None or after is None or before['baseline'] is None or after['baseline'] is None:
            groups['missing_evidence'].append({'comparison_id': cid, 'before': before, 'after': after})
            continue
        if before['baseline'] != after['baseline']:
            groups['not_comparable'].append({'comparison_id': cid, 'reason': 'approved baseline, state or device changed',
                                             'before': before, 'after': after})
            continue
        if before['rule_binding'] != after['rule_binding']:
            groups['rule_changed'].append({'comparison_id': cid, 'before': before, 'after': after})
            continue
        rows = {}
        for side, ledger in (('before', before), ('after', after)):
            for item in ledger['items']:
                rows.setdefault(key(item), {}).setdefault(side, []).append(item)
        for identity, aligned in sorted(rows.items()):
            old, new = aligned.get('before', []), aligned.get('after', [])
            if all(item['disposition'] == 'PASS' for item in old + new):
                continue
            bundle = {'key': identity, **aligned}
            if len(old) > 1 or len(new) > 1:
                name = 'not_comparable'
            elif not new or new[0]['disposition'] == 'UNRESOLVED':
                name = 'missing_evidence'
            elif not old:
                name = 'new' if new[0]['disposition'] == 'FAIL' else 'missing_evidence'
            elif (old[0].get('rule_version'), old[0].get('approval')) != (
                    new[0].get('rule_version'), new[0].get('approval')):
                name = 'rule_changed'
            elif any((old[0].get('measurement') or {}).get(field) !=
                     (new[0].get('measurement') or {}).get(field)
                     for field in ('tolerance_pt', 'source_box_pt')):
                name = 'not_comparable'
            elif new[0]['disposition'] == 'FAIL':
                name = 'persisting' if old[0]['disposition'] == 'FAIL' else 'new'
            elif old[0]['disposition'] == 'FAIL' and new[0]['disposition'] == 'PASS':
                name = 'fixed'
            elif old[0]['disposition'] == 'UNRESOLVED':
                name = 'missing_evidence'
            else:
                continue
            groups[name].append(bundle)
    return {'contract': CONTRACT, 'counts': {name: len(items) for name, items in groups.items()}, **groups}
