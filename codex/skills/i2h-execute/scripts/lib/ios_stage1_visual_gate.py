"""Validate visual evidence for every frozen iOS verification pair."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import re

from .host_verify_handoff import validate_installation_artifacts
from . import check3_items as item_gate
from .ios_alignment import (
    NATIVE_SURFACES, TAB_FEATURES, active_plan, checked_plan, for_comparison,
    style_context_hashes, style_sections_for_comparison, validate_current_scope,
)
from .ios_stage1_scope import MAX_REPAIRS, acceptance_lane, build_scope_from_inventory
from .ios_ui_delivery_gate import _project_file
from .ios_ui_dispatch import (
    append_event, atomic_write, checked_artifact, digest, dispatch_root, events, json_bytes, locked,
    project_relative, save_directory, sha256,
)
from .ios_ui_relationships import (PICKER_CHILD_LABEL_CONTRACT, RELATIONSHIP_SCHEMA, TAB_GAP_COVERAGE_CONTRACT,
                                   TAB_OCCLUSION_CONTRACT, _window_contract, hdc_rect,
                                   compare_relationships, confirmation_background_rows, formal_viewport_findings)
from .ios_rendered_text import CONTRACT as RENDERED_TEXT_CONTRACT
from .ios_visible_row_gap import CONTRACT as LEGACY_ROW_GAP
from .stage1_contract import source_digest
from .stage1_visual_scope import _validated_appearance_context
from .ui_floating_tabbar import mounted_floating_tab_ids
from .visual_review_reuse import image_dimensions, platform_review_issue, require_review_provider

VIEWPORT_FAILURE_KIND = 'native-viewport-failure-v1'
BACKGROUND_STATE_CONTRACT = 'approved-visual-background-v1'


def appearance_binding(baseline, native_frame):
    """Bind observed appearance from the frozen source and native target frame."""
    context = {}
    for side, evidence in (('ios', baseline), ('harmony', native_frame)):
        if 'appearance_context' not in evidence:
            continue
        try:
            context[side] = _validated_appearance_context(evidence['appearance_context'])
        except ValueError as exc:
            raise ValueError(f'invalid {side} appearance context') from exc
    return context or None


def appearance_context_issue(context):
    if context is None:
        return None
    if len(context) != 2:
        return 'appearance_context_missing'
    if context['ios']['color_scheme'] != context['harmony']['color_scheme']:
        return 'appearance_context_mismatch'
    return None


def _checked_ref(root, ref):
    path = _project_file(root / 'spec', ref['path'])
    raw = checked_artifact(path, ref['sha256'])
    if not raw:
        raise ValueError(f'empty evidence: {path}')
    return path, raw


def _checked_json(root, ref):
    _, raw = _checked_ref(root, ref)
    return _json_object(raw)


def _spec_reference(ref):
    return {'path': f"spec/{ref['path']}", 'sha256': digest(ref['sha256'])}


def _frame_originals(source, target):
    return {
        'ios_image': {'path': source['png_path'], 'sha256': digest(source['png_sha256'])},
        'ios_tree': {'path': source['ui_json_path'], 'sha256': digest(source['ui_json_sha256'])},
        'harmony_image': _spec_reference(target['harmony_png']),
        'harmony_tree': _spec_reference(target['harmony_xml']),
    }


def _json_object(raw):
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('visual evidence must contain a JSON object')
    return value


def _index(rows, key):
    if not isinstance(rows, list):
        raise ValueError(f'{key} entries must be an array')
    result = {}
    for row in rows:
        name = row[key]
        if not isinstance(name, str) or not name or name in result:
            raise ValueError(f'duplicate or empty {key}')
        result[name] = row
    return result


def comparison_frames(expected, row):
    """Check exact coverage of the approved comparisons before consuming a pair verdict."""
    observed = _index(row['comparisons'], 'comparison_id')
    approved = _index(expected['comparisons'], 'comparison_id')
    if not approved or observed.keys() != approved.keys():
        raise ValueError('comparison coverage differs from approved scope')
    return observed, approved


def check_comparison_rollup(verdict, comparisons):
    results = set(comparisons)
    if (not results or results - {'PASS', 'FAIL'}
            or verdict != ('FAIL' if 'FAIL' in results else 'PASS')):
        raise ValueError('pair verdict does not match its comparisons')


def _receipt(root, ref, kind, scope_hash, source_hash):
    value = _checked_json(root, ref)
    if value.get('kind') != kind or value.get('status') != 'PASS':
        raise ValueError(f'{kind} receipt is not PASS')
    if digest(value.get('scope_sha256')) != scope_hash or digest(value.get('source_sha256')) != digest(source_hash):
        raise ValueError(f'{kind} receipt is bound to different scope or source')
    return value


def checked_build(root, ref, scope_hash, source_hash):
    build = _receipt(root, ref, 'build', scope_hash, source_hash)
    checked_artifact(_project_file(root, build['hap_path']), build['hap_sha256'])
    return build


def _arrival(root, expected, actual, scope_hash, source_hash, *, receipt=None, validate_background=True):
    if receipt is None:
        receipt = _checked_json(root, actual['arrival_receipt'])
    if (receipt.get('status'), receipt.get('pair_id'), receipt.get('arrival_mode')) != (
        'PASS', expected['pair_id'], expected['arrival_mode']
    ):
        raise ValueError('arrival receipt is bound to a different pair or mode')
    build = checked_build(root, receipt['build_receipt'], scope_hash, source_hash)
    install = _receipt(root, receipt['install_receipt'], 'install', scope_hash, source_hash)
    if digest(build['hap_sha256']) != digest(install.get('hap_sha256')) or not install.get('device_id'):
        raise ValueError('build and device installation do not bind the same HAP')
    if receipt.get('device_id') != install['device_id']:
        raise ValueError('arrival device does not match installation')
    config_path = root / '.migbot/config.json'
    config = _json_object(config_path.read_bytes()) if config_path.is_file() else {}
    predicate = expected.get('target_observation')
    observation = receipt.get('page_state_observation')
    if config.get('native_visual_observation') not in (None, 'native-page-state-v2'):
        raise ValueError('unsupported configured native visual observation contract')
    if config.get('native_visual_observation') and predicate is None:
        raise ValueError('approved target page/state observation predicate required')
    if predicate is not None or observation is not None:
        if predicate is None or not isinstance(observation, dict):
            raise ValueError('native page/state observation is not bound to the approved predicate')
        if (receipt.get('declared_page_id'), receipt.get('declared_state_id')) != (expected['page_id'], expected['state_id']):
            raise ValueError('declared page/state differs from the approved pair')
        validate_installation_artifacts(root, build, install, approved_bundle=predicate['bundle'])
        before_ref = receipt.get('pre_capture_tree')
        if not isinstance(before_ref, dict):
            raise ValueError('approved visual arrival requires the pre-capture native tree')
        native = _window_contract()
        background = confirmation_background_rows(root, expected) if validate_background else None
        before = {**native.observe_state(_checked_json(root, before_ref), predicate, include_active_layer=True,
                                         background_rows=background),
                  'layout_sha256': before_ref['sha256']}
        if before != receipt.get('pre_capture_observation'):
            raise ValueError('pre-capture observation differs from the captured tree')
        frames = receipt.get('frames')
        if not isinstance(frames, list) or not frames:
            raise ValueError('native page/state observation needs captured frames')
        if _index(frames, 'comparison_id').keys() != _index(expected['comparisons'], 'comparison_id').keys():
            raise ValueError('native arrival frames differ from approved comparisons')
        for frame in frames:
            tree_ref = frame['harmony_xml']
            tree = _checked_json(root, tree_ref)
            actual_observation = {**native.observe_state(tree, predicate, include_active_layer=True,
                                                         background_rows=background),
                                  'layout_sha256': tree_ref['sha256']}
            if actual_observation['active_layer'] != before['active_layer']:
                raise ValueError('active native layer changed during screenshot')
            if actual_observation != observation:
                raise ValueError('native page/state observation differs from actual captured tree')
            _, image = _checked_ref(root, frame['harmony_png'])
            if not image.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')):
                raise ValueError('arrival screenshot is not PNG or JPEG')
    if 'frames' in receipt:
        if observation is None and (receipt.get('observed_page_id'), receipt.get('observed_state_id')) != (
            expected['page_id'], expected['state_id']
        ):
            raise ValueError('arrival receipt does not confirm approved page/state')
        if not isinstance(receipt.get('capture_run_id'), str) or not receipt['capture_run_id'].strip():
            raise ValueError('arrival receipt is missing capture run identity')
        _checked_ref(root, receipt['landing_evidence'])
        if 'comparisons' in actual:
            frames = _index(receipt['frames'], 'comparison_id')
            comparisons = _index(actual['comparisons'], 'comparison_id')
            if frames.keys() != comparisons.keys() or any(
                captured[field] != comparisons[key][field]
                for key, captured in frames.items()
                for field in ('harmony_png', 'harmony_xml')
            ):
                raise ValueError('comparison frames differ from the native arrival receipt')
    return digest(build['hap_sha256']), install['device_id']


def _check_appearance_receipt(root, appearance, common, images=None, *, required_context=(), task_identity=None,
                              allow_specialty=False):
    ref = appearance.get('review_receipt')
    if ref is None:
        if required_context:
            raise ValueError('approved style requires a verified appearance review receipt')
        if 'appearance_context' in common:
            raise ValueError('appearance context requires a verified appearance review receipt')
        if any(field in appearance for field in ('alignment_observations', 'visual_standard', 'appearance_items')):
            raise ValueError('alignment observations require a verified paired-image appearance review receipt')
        return
    receipt = _checked_json(root, ref)
    from .visual_review_runner import CONTRACT, _validate_receipt

    task_bound = 'task' in receipt or receipt.get('schema') == CONTRACT
    if 'specialties' in receipt.get('task', {}) and not allow_specialty:
        raise ValueError('specialty-only evidence cannot replace the general appearance review')
    if not task_bound or receipt.get('task', {}).get('mode') != 'managed-offline':
        require_review_provider(receipt)
    report_path = ref['path']
    suffix = '.receipt.json'
    if not report_path.endswith(suffix) or receipt.get('verified') is not True or receipt.get('exit_code') != 0:
        raise ValueError('appearance review receipt did not verify a successful review')
    group = _checked_json(root, {
        'path': report_path.removesuffix(suffix) + '.json', 'sha256': receipt['report_sha256'],
    })
    name = common['comparison_id']
    item = _index(group.get('comparisons'), 'comparison_id').get(name)
    if item is None or any(item.get(key) != appearance.get(key) for key in
                           ('verdict', 'severity', 'notes', 'alignment_observations', 'visual_standard',
                            'appearance_items')):
        raise ValueError('appearance result differs from the verified review group')
    inputs = receipt['review_inputs'][name]
    if 'platform_dimensions' in inputs:
        if images is None or inputs['platform_dimensions'] != {
            side: image_dimensions(raw) for side, raw in images.items()
        }:
            raise ValueError('appearance receipt platform dimensions differ from the bound images')
        issue = platform_review_issue(item, inputs)
        if issue or appearance.get('platform_dimensions') != item.get('platform_dimensions'):
            raise ValueError(issue or 'appearance result differs from verified platform observations')
    for side in ('ios', 'harmony'):
        if digest(inputs.get(f'{side}_sha256')) != digest(common[f'{side}_png_sha256']):
            raise ValueError(f'appearance review receipt does not bind the current {side} image')
    if inputs.get('ios_region_px') != common.get('ios_region_px'):
        raise ValueError('appearance review receipt does not bind the approved iOS region')
    if inputs.get('appearance_context') != common.get('appearance_context'):
        raise ValueError('appearance review receipt does not bind the observed appearance context')
    if inputs.get('control_tree_sha256', []) not in ([], common.get('control_tree_sha256', [])):
        raise ValueError('appearance review receipt does not bind the current control trees')
    if ('visual_standard' in appearance
            and inputs.get('control_tree_sha256') != common.get('control_tree_sha256')):
        raise ValueError('visual standard review needs both original control tree bindings')
    if 'appearance_items' in appearance:
        if not task_bound or inputs.get('control_tree_sha256') != common.get('control_tree_sha256'):
            raise ValueError('structured appearance requires a verified task and both original control trees')
        item_gate.checked_observations(appearance['appearance_items'])
    context = appearance.get('review_context', [])
    if not isinstance(context, list):
        raise ValueError('appearance review context must be an array')
    hashes = []
    for reference in context:
        _checked_ref(root, reference)
        hashes.append(digest(reference['sha256']))
    if hashes != inputs.get('source_context_sha256', []):
        raise ValueError('appearance review receipt does not bind the archived context')
    if any(value not in hashes for value in required_context):
        raise ValueError('appearance review receipt omits the approved style Spec')
    if task_bound:
        if task_identity is None or images is None:
            raise ValueError('appearance runner requires a verified native arrival')
        _validate_receipt(root, receipt, item, images, task_identity, context)


def required_viewport_failures(root, scope_pair, scope_frame, harmony_frame, *, custom_tab_bar_ids=(),
                               repair_geometry=None, native_search_hint=False, tab_occlusion_contract=None):
    """Replay the required audit from the frozen source and checked native tree."""
    source = scope_pair['baseline']
    raw = checked_artifact(_project_file(root, source['ui_json_path']), source['ui_json_sha256'])
    region = scope_frame.get('ios_region_px')
    image = checked_artifact(_project_file(root, source['png_path']), source['png_sha256'])
    _, harmony_image = _checked_ref(root, harmony_frame['harmony_png'])
    image_dimensions(image)
    image_dimensions(harmony_image)
    tree = _checked_json(root, harmony_frame['harmony_xml'])
    if not tree.get('nodes') and not tree.get('children'):
        raise ValueError('target accessibility tree is empty')
    return formal_viewport_findings(
        _json_object(raw), tree, ios_region_px=region,
        source_image=image, custom_tab_bar_ids=custom_tab_bar_ids, repair_geometry=repair_geometry,
        native_search_hint=native_search_hint,
        expected_bundle=(scope_pair.get('target_observation') or {}).get('bundle'),
        tab_occlusion_contract=tab_occlusion_contract,
    )


def _selected_tab(tree, bundle, tab_ids):
    native = _window_contract()
    window = native.focused_window(tree, bundle)
    predicate = {'bundle': bundle, 'page_path': window['attributes']['pagePath'],
                 'present': [{'id': name} for name in tab_ids], 'absent': []}
    if native.observe_state(tree, predicate, include_active_layer=True)['active_layer'] is not None:
        raise ValueError('tab transition cannot use controls under an active modal')
    nodes = native.active_layout_attributes(tree, bundle)
    tabs = {}
    for name in tab_ids:
        matches = [node for node in nodes if node.get('id') == name]
        if len(matches) != 1:
            raise ValueError(f'tab control identity is missing or ambiguous: {name}')
        node = matches[0]
        if (str(node.get('clickable')).lower() != 'true' or str(node.get('enabled')).lower() != 'true'
                or str(node.get('selected')).lower() not in {'true', 'false'}):
            raise ValueError(f'tab lacks active native interaction or selection semantics: {name}')
        box = hdc_rect(node.get('bounds'))
        if not box or box != hdc_rect(node.get('origBounds')):
            raise ValueError(f'tab is clipped or lacks original bounds: {name}')
        tabs[name] = box, str(node['selected']).lower() == 'true'
    selected = [name for name, (_, state) in tabs.items() if state]
    if len(selected) != 1:
        raise ValueError('native tree must expose one selected tab')
    return selected[0], tabs


def tab_features(reviewed, plan_ref):
    if not isinstance(reviewed, dict) or reviewed.get('plan_sha256') != plan_ref['sha256']:
        raise ValueError('verified paired-image tab surface observations for this plan are missing')
    features = reviewed['features']
    if not isinstance(features, dict) or set(features) != set(TAB_FEATURES) or any(
            not isinstance(row, dict) or row.get('verdict') not in {'PASS', 'FAIL', 'UNVERIFIED'}
            or not isinstance(row.get('detail'), str) or not row['detail'].strip()
            for row in features.values()):
        raise ValueError('tab appearance needs a separate observed judgment for all four features')
    return features


def _tab_surface(root, task, reviewed, runtime, target_tree, observed, pair, identity, plan_ref):
    tint_proof = {}
    if tint := task.get('backdrop_tint'):
        from .ios_tab_tint import observed_tint

        result = observed_tint(target_tree, pair['target_observation']['bundle'], tint,
                               observed.get('appearance_context'))
        tint_proof['backdrop_tint'] = result
        if result['status'] != 'PASS':
            return {'status': result['status'], 'reason': result['reason'], **tint_proof}
    features = tab_features(reviewed, plan_ref)
    failures = [name for name, row in features.items() if row['verdict'] == 'FAIL']
    if failures:
        return {'status': 'FAIL', 'reason': 'paired images differ', 'features': failures, **tint_proof}
    if any(row['verdict'] == 'UNVERIFIED' for row in features.values()):
        raise ValueError('paired images leave a tab material or shape feature unverified')
    if not runtime or identity is None:
        raise ValueError('native rendering branch and tab transition evidence are missing')
    proof = _checked_json(root, runtime)
    hap, device, run = identity
    bundle = pair['target_observation']['bundle']
    image_hash = digest(observed['harmony_png']['sha256'])
    bindings = {'contract': 'native-tab-surface-v1', 'hap_sha256': hap, 'device_id': device,
                'capture_run_id': run, 'comparison_id': observed['comparison_id'],
                'harmony_image_sha256': image_hash}
    if any(proof.get(key) != value for key, value in bindings.items()):
        raise ValueError('tab witness does not bind the current signed installation, run and captured image')
    selected, _ = _selected_tab(target_tree, bundle, task['tab_ids'])
    before, tabs = _selected_tab(_checked_json(root, proof['before_tree']), bundle, task['tab_ids'])
    if before == selected:
        raise ValueError('native tab selection did not change')
    command = _checked_json(root, proof['click_command'])
    argv = command['argv']
    click = re.fullmatch(r'uitest uiInput click ([0-9]+) ([0-9]+)', argv[4]) if (
        isinstance(argv, list) and len(argv) == 5 and Path(argv[0]).name == 'hdc'
        and argv[1:4] == ['-t', device, 'shell']) else None
    if (not click or (command.get('status'), command.get('exit_code')) != ('TERMINAL', 0)
            or command.get('stdout', '').strip() != 'No Error' or command.get('stderr', '').strip()
            or sha256(command['stdout'].encode()) != digest(command.get('stdout_sha256'))):
        raise ValueError('tab witness requires a successful native click on this device')
    x, y = map(int, click.groups())
    left, top, right, bottom = tabs[selected][0]
    if not (left < x < right and top < y < bottom):
        raise ValueError('recorded click does not hit the newly selected tab')
    started, ended, before_at, after_at = map(datetime.fromisoformat, (
        command['started_at'], command['ended_at'], proof['before_observed_at'], proof['after_observed_at']))
    if not all(value.tzinfo for value in (started, ended, before_at, after_at)) or not before_at <= started <= ended <= after_at:
        raise ValueError('tab observations do not bracket the native click')
    _, log = _checked_ref(root, proof['branch_log'])
    lines = [line.partition('hmigbot.check3.tab_branch ')[2] for line in log.decode().splitlines()
             if 'hmigbot.check3.tab_branch ' in line]
    branch = reviewed.get('observed_render_branch')
    if (not isinstance(branch, str) or not branch.strip()
            or not any(json.loads(line) == {'capture_run_id': run, 'bundle': bundle,
                                            'branch': branch, 'selected_tab': selected} for line in lines)):
        raise ValueError('runtime log does not support the reviewed tab rendering branch')
    return {'status': 'PASS', 'render_branch': branch, 'before_tab': before, 'selected_tab': selected,
            'runtime': runtime, **tint_proof}


def relationship_replay_options(relationship, image, approved_scope):
    picker_scope = relationship.get('approved_form_picker_scope', {})
    if not isinstance(picker_scope, dict):
        raise ValueError('form Picker relationship evidence must be an object')
    rendered = relationship.get('rendered_text', {})
    if not isinstance(rendered, dict):
        raise ValueError('rendered text relationship evidence must be an object')
    gaps = relationship.get('native_gap_observations', {})
    if not isinstance(gaps, dict):
        raise ValueError('native gap observations must be an object')
    return dict(
        audit_viewport=relationship.get('audit_viewport') is True,
        audit_control_clipping=relationship.get('audit_control_clipping') is True,
        native_control_roles=relationship.get('native_control_roles') is True,
        native_search_hint=relationship.get('native_search_hint') is True,
        native_toggle_row_labels=relationship.get('native_toggle_row_labels', False),
        occupied_tab_gaps=relationship.get('tab_gap_coverage') == TAB_GAP_COVERAGE_CONTRACT,
        native_tab_context='native_tab_context' in relationship,
        native_symbol_anchors='native_symbol_anchors' in relationship,
        tab_bar_id=relationship.get('tab_bar_id'),
        respect_presentation=relationship.get('respect_presentation') is True,
        audit_presentation_overlap='cross_presentation_overlaps' in relationship,
        audit_status_bar='navigation_status_bar' in relationship,
        navigation_control_ids=relationship.get('navigation_control_ids', ()),
        native_presentation_matching=relationship.get('native_presentation_matching') is True,
        approved_source_navigation='source_navigation_scope' in relationship,
        native_confirmation_scope='native_confirmation_scope' in relationship,
        gap_measurement=gaps.get('contract'),
        gap_image=image if gaps.get('harmony_png_sha256') is not None else None,
        approved_form_picker_scope=approved_scope if 'approved_form_picker_scope' in relationship else None,
        form_picker_button_rows=picker_scope.get('button_rows') is True,
        form_picker_cell_spacing=picker_scope.get('vertical_cell_spacing') is True,
        picker_child_labels=picker_scope.get('child_labels') == PICKER_CHILD_LABEL_CONTRACT,
        harmony_rendered_image=image if 'rendered_text' in relationship else None,
        rendered_text_contract=rendered.get('contract', RENDERED_TEXT_CONTRACT),
        native_composed_anchors='native_composed_anchors' in relationship,
        unlabeled_button_geometry='unlabeled_button_geometry' in relationship,
    )


def _item_ledger(pair, frame, identity, alignment, items):
    source = pair['baseline']
    return {
        'baseline': {'state': pair['state_id'], 'page': pair['page_id'],
                     'predicate_sha256': item_gate.content_id(pair.get('target_observation')),
                     'source_sha256': [digest(source['png_sha256']), digest(source['ui_json_sha256'])],
                     'ios_region_px': frame.get('ios_region_px'), 'device': identity[1] if identity else None},
        'rule_binding': {'alignment': alignment[0]['sha256'] if alignment else None},
        'installation': {'hap_sha256': identity[0], 'device_id': identity[1]} if identity else None,
        'items': items, 'counts': item_gate.tally(items),
    }


def _viewport_item_version(occlusion, search_hint, toggle_labels=False):
    return item_gate.content_id({'projection': VIEWPORT_FAILURE_KIND, 'occlusion': occlusion,
                                 'search_hint': search_hint, 'toggle_labels': toggle_labels})


def _verified_appearance(root, reference, common, binding, images, styles, profile, alignment, task_identity,
                         *, allow_specialty=False):
    appearance = _checked_json(root, reference)
    for key, value in common.items():
        actual = appearance.get(key)
        if (digest(actual) if key.endswith('sha256') else actual) != (digest(value) if key.endswith('sha256') else value):
            raise ValueError(f'appearance report does not bind {key}')
    required_context = style_context_hashes(styles)
    if 'visual_standard' in appearance:
        if not profile:
            raise ValueError('visual standard review requires an approved profile')
        required_context.add(digest(alignment[0]['sha256']))
        if profile['receipt']:
            required_context.add(digest(profile['receipt']['sha256']))
        inventory = profile['icons'].get(common['comparison_id'], {})
        if 'absence_ref' in inventory:
            required_context.add(digest(inventory['absence_ref']['sha256']))
        for name in appearance['visual_standard'].get('regional_matches', []):
            row = profile['regional_geometry'].get(name)
            if not row or row['comparison_id'] != common['comparison_id']:
                raise ValueError('local geometry observation falls outside the approved comparison')
            required_context.add(digest(row['approval']['sha256']))
        if appearance['visual_standard'].get('glass_button_surfaces'):
            required_context.update(digest(row['approval']['sha256'])
                                    for row in profile.get('glass_buttons', {}).get(common['comparison_id'], ()))
    _check_appearance_receipt(root, appearance, binding, images, required_context=required_context,
                              task_identity=task_identity, allow_specialty=allow_specialty)
    return appearance


def _supplemented_appearance(root, base, refs, verified):
    from .ios_visual_standard import REVIEW_IDENTITY, merge_specialty_reviews, specialty_fields, specialty_identity

    _, _, _, _, profile, _, task_identity = verified
    if (not profile or task_identity is None or not isinstance(refs, list) or not refs
            or len({ref['sha256'] for ref in refs}) != len(refs)):
        raise ValueError('specialty supplements must uniquely bind a verified native capture and approved profile')
    expected = specialty_identity(task_identity)
    allowed = specialty_fields(profile, task_identity['comparison_id'])
    reviews = [base['visual_standard']] if 'visual_standard' in base else []
    alignment_obs = dict(base.get('alignment_observations', {}))
    for ref in refs:
        observed = _verified_appearance(root, ref, *verified, allow_specialty=True)
        review = observed.get('visual_standard')
        if (not isinstance(review, dict) or not review.keys() - set(REVIEW_IDENTITY)
                or review.keys() - allowed or any(review.get(key) != value for key, value in expected.items())):
            raise ValueError('supplement needs structured observations for this approved signed capture')
        reviews.append(review)
        for name, value in observed.get('alignment_observations', {}).items():
            if name in alignment_obs and alignment_obs[name] != value:
                raise ValueError(f'conflicting CHECK-3 alignment observation: {name}')
            alignment_obs[name] = value
    return {**base, 'visual_standard': merge_specialty_reviews(reviews),
            **({'alignment_observations': alignment_obs} if alignment_obs else {})}


def _comparison(root, scope_pair, scope_frame, observed, *, native_frame, viewport=None, custom_tab_bar_ids=(),
                approved_scope=None, details=None, repair_details=False, appearance_proof=None,
                alignment=None, identity=None, alignment_results=None, tab_occlusion_contract=None,
                standard_results=None, arrival=None, item_ledgers=None, formal_items=False, specialty_proof=None,
                icon_geometry_contract=None):
    source = scope_pair['baseline']
    context = appearance_binding(source, native_frame)
    if issue := appearance_context_issue(context):
        raise ValueError(issue)
    if observed.get('appearance_context') != context:
        raise ValueError('comparison does not bind the observed appearance context')
    source_image = checked_artifact(_project_file(root, source['png_path']), source['png_sha256'])
    source_tree = checked_artifact(_project_file(root, source['ui_json_path']), source['ui_json_sha256'])
    if digest(observed['ios_png_sha256']) != digest(source['png_sha256']):
        raise ValueError('comparison does not bind current iOS image')
    if observed.get('ios_region_px') != scope_frame.get('ios_region_px'):
        raise ValueError('comparison does not bind the approved iOS region')
    _, image = _checked_ref(root, observed['harmony_png'])
    if not image.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')):
        raise ValueError('target screenshot is not PNG or JPEG')
    target_tree_path, tree_bytes = _checked_ref(root, observed['harmony_xml'])
    tree = _json_object(tree_bytes)
    if not tree.get('nodes') and not tree.get('children'):
        raise ValueError('target accessibility tree is empty')
    verdict = observed['verdict']
    common = {
        'comparison_id': scope_frame['comparison_id'], 'ios_png_sha256': source['png_sha256'],
        'harmony_png_sha256': observed['harmony_png']['sha256'],
    }
    binding = {**common, 'ios_region_px': scope_frame.get('ios_region_px'),
               'control_tree_sha256': [digest(source['ui_json_sha256']), digest(observed['harmony_xml']['sha256'])]}
    if context is not None:
        binding['appearance_context'] = context
    styles = style_sections_for_comparison(alignment[1], common['comparison_id']) if alignment else []
    profile = alignment[1].get('visual_standard') if alignment else None
    task_identity = None
    if arrival and arrival.get('capture_run_id') and identity and native_frame:
        from .visual_review_runner import comparison_identity

        task_identity = comparison_identity(scope_pair, scope_frame, native_frame, arrival,
                                            {'hap_sha256': identity[0], 'device_id': identity[1]},
                                            alignment[0] if alignment else None)
    images = {'ios': source_image, 'harmony': image}
    verified = (common, binding, images, styles, profile, alignment, task_identity)
    appearance = _verified_appearance(root, observed['appearance_report'], *verified)
    supplements = observed.get('appearance_supplements')
    if supplements is not None:
        appearance = _supplemented_appearance(root, appearance, supplements, verified)
    if (appearance_proof is not None and 'review_receipt' in appearance
            and (appearance.get('verdict') == 'PASS' or
                 (appearance.get('verdict') == 'FAIL' and appearance.get('severity') in {'critical', 'normal'}))):
        appearance_proof.update(verdict=appearance['verdict'], severity=appearance.get('severity'),
                                appearance_report=observed['appearance_report'])
    relationship = _checked_json(root, observed['relationship_report'])
    if 'diagnostic_surface' in relationship:
        raise ValueError('foreground surface diagnostics cannot satisfy visual acceptance')
    if relationship.get('comparison_id') != scope_frame['comparison_id']:
        raise ValueError('relationship report does not bind comparison')
    for field, expected in [('ios_ui_sha256', source['ui_json_sha256']),
                            ('harmony_ui_sha256', observed['harmony_xml']['sha256'])]:
        if digest(relationship.get(field)) != digest(expected):
            raise ValueError(f'relationship report does not bind {field}')
    native_search_hint = relationship.get('native_search_hint') is True
    native_toggle_row_labels = relationship.get('native_toggle_row_labels', False)
    report_schema = relationship.get('schema_version')
    relationship_inputs = (root, scope_pair, scope_frame, target_tree_path, observed['harmony_xml']['sha256'])
    relationship_options = relationship_replay_options(relationship, image, approved_scope)
    proof = relationship.get('check3_alignment')
    tasks = []
    if alignment is not None:
        ref, plan = alignment
        tasks = for_comparison(plan, scope_pair, scope_frame)
        if bool(tasks) != (proof is not None) or (tasks and proof.get('plan') != ref):
            raise ValueError('relationship report does not replay the report-bound alignment obligations')
    elif proof is not None:
        raise ValueError('alignment relationship evidence requires an approved plan in the comparison report')
    if tasks:
        relationship_options.update(alignment=(ref, tasks), alignment_image=image,
                                    row_gap_method=proof.get('row_gap_method', LEGACY_ROW_GAP),
                                    navigation_action_gap_method=proof.get('navigation_action_gap_method'))
    repair = {} if repair_details and details is not None else None
    if repair is not None and native_frame and scope_pair.get('target_observation'):
        relationship_options['repair_diagnostics'] = repair
    calculated = compare_relationships(*relationship_inputs, schema_version=report_schema, **relationship_options)
    if json_bytes(calculated) != json_bytes(relationship):
        raise ValueError('relationship report does not match native tree replay; recompute from the original tree')
    tab_results = []
    for task in (row for row in tasks if row['kind'] in NATIVE_SURFACES):
        try:
            reviewed = appearance.get('alignment_observations', {}).get(task['id'])
            runtime = observed.get('alignment_runtime', {}).get(task['id'])
            if task['kind'] == 'confirmation_surface':
                from .ios_confirmation_style import check_confirmation
                outcome = check_confirmation(root, task, reviewed, runtime, tree, observed, scope_pair,
                                             identity, ref, approved_scope, image)
            else:
                outcome = _tab_surface(root, task, reviewed, runtime, tree, observed, scope_pair, identity, ref)
        except (AttributeError, OSError, KeyError, TypeError, ValueError) as exc:
            outcome = {'status': 'UNRESOLVED', 'reason': str(exc)}
        tab_results.append({'obligation_id': task['id'], **outcome})
    if alignment_results is not None and tab_results:
        alignment_results.extend({'comparison_id': scope_frame['comparison_id'], **row} for row in tab_results)
    standard = None
    remaining_findings = calculated['findings']
    relationship_verdict = relationship.get('verdict')
    if profile:
        from .ios_visual_standard import assess_standard

        rolling = profile.get('rolling_calendar', {}).get(common['comparison_id'])
        landing = None
        if rolling:
            from .ios_rolling_calendar import current_landing

            landing = current_landing(root, rolling, arrival, observed)
        standard = assess_standard(profile, scope_pair, observed, appearance, calculated, tree,
                                   {'ios': source_image, 'harmony': image}, identity, alignment[0]['sha256'],
                                   source_tree=source_tree, rolling_landing=landing, project_root=root,
                                   custom_tab_bar_ids=custom_tab_bar_ids, icon_geometry_contract=icon_geometry_contract)
        if area := profile.get('safe_area_states', {}).get(scope_frame['comparison_id']):
            from .ios_global_layout import assess_safe_area

            if context is None:
                standard['safe_area'] = {'status': 'UNRESOLVED', 'reason': 'paired native light/dark observation is missing'}
            elif context['ios']['color_scheme'] != area['theme']:
                standard['safe_area'] = {'status': 'FAIL', 'reason': 'paired native theme differs from the approved state'}
            else:
                standard['safe_area'] = assess_safe_area(
                    root, area, appearance.get('visual_standard'), tree, {'ios': source_image, 'harmony': image},
                    scope_pair, observed, identity, tab_results,
                )
        if form := profile.get('form_layout', {}).get(scope_frame['comparison_id']):
            from .ios_global_layout import assess_form_layout

            standard['form_layout'] = assess_form_layout(
                form, appearance.get('visual_standard') if identity is not None else None, tree, image, scope_pair,
            )
        tint_ids = {task['id'] for task in tasks if task.get('backdrop_tint')}
        if tint_ids:
            standard['tab_backdrop_tint'] = [
                {'obligation_id': row['obligation_id'],
                 **row.get('backdrop_tint', {'status': 'UNRESOLVED', 'reason': row.get('reason')})}
                for row in tab_results if row['obligation_id'] in tint_ids
            ]
        accepted = {row['original_index'] for row in standard['accepted_geometry']}
        remaining_findings = [row for index, row in enumerate(calculated['findings']) if index not in accepted]
        buttons = calculated.get('unlabeled_button_geometry', {})
        if accepted and not remaining_findings and not buttons.get('findings'):
            unverified = (calculated.get('unresolved') or calculated.get('unresolved_horizontal_text_alignment')
                          or buttons.get('measurements') or not calculated['matched_anchors']
                          or any(row['status'] == 'UNRESOLVED'
                                 for row in calculated.get('check3_alignment', {}).get('measurements', ())))
            relationship_verdict = 'UNRESOLVED' if unverified else 'PASS'
        if standard_results is not None:
            standard_results.append(standard)
        if specialty_proof is not None:
            from .ios_visual_standard import missing_specialties

            specialty_proof.update(request=missing_specialties(profile, common['comparison_id'],
                                                               appearance.get('visual_standard', {}), standard, tree),
                                   assessment={key: standard[key] for key in ('status_bar', 'icons', 'tab_material')
                                               if key in standard})
    evidence_verdicts = {appearance.get('verdict'), relationship_verdict}
    evidence_verdicts.update(row['status'] for row in tab_results)
    if standard:
        evidence_verdicts.update(standard[key] for key in ('status_bar', 'icons', 'tab_material') if key in standard)
        evidence_verdicts.update(standard[key]['status'] for key in
                                 ('calendar_equivalence', 'editor_date_equivalence', 'tab_material_calibration',
                                  'bottom_safe_area', 'control_frames', 'shared_tab_tint', 'safe_area', 'form_layout')
                                 if key in standard)
        evidence_verdicts.update(item['status'] for item in standard.get('sampled_text_colors', ()))
        evidence_verdicts.update(item['status'] for item in standard.get('glass_button_surfaces', ()))
    valid_pass = verdict == 'PASS' and evidence_verdicts == {'PASS'}
    valid_fail = verdict == 'FAIL' and 'FAIL' in evidence_verdicts and observed.get('severity') in {'critical', 'normal'}
    if not formal_items and not (valid_pass or valid_fail):
        if specialty_proof is None:
            reasons = '; '.join(row['reason'] for row in tab_results if row['status'] != 'PASS')
            raise ValueError(f'visual verdict lacks matching appearance and relationship evidence{": " + reasons if reasons else ""}')
        # A preview can identify missing evidence before a final comparison verdict is available.
        verdict = 'BLOCKED'
    if (valid_pass or formal_items) and report_schema == 1:
        options = {key: value for key, value in relationship_options.items() if key != 'repair_diagnostics'}
        current = compare_relationships(*relationship_inputs, schema_version=RELATIONSHIP_SCHEMA, **options)
        if current.get('unresolved_horizontal_text_alignment'):
            raise ValueError('legacy relationship PASS lacks independent iOS text frames; regenerate from the original tree')
    frame_viewport = []
    clear_controls = [] if item_ledgers is not None else None
    if viewport is not None:
        frame_viewport = formal_viewport_findings(
            _json_object(source_tree), tree, ios_region_px=scope_frame.get('ios_region_px'),
            source_image=source_image, custom_tab_bar_ids=custom_tab_bar_ids, native_search_hint=native_search_hint,
            expected_bundle=(scope_pair.get('target_observation') or {}).get('bundle'),
            native_toggle_row_labels=native_toggle_row_labels,
            tab_occlusion_contract=tab_occlusion_contract, clear_controls=clear_controls,
        )
        frame_viewport = [{'comparison_id': scope_frame['comparison_id'], **item} for item in frame_viewport]
        viewport.extend(frame_viewport)
    ledger = None
    if item_ledgers is not None:
        cid = common['comparison_id']
        evidence = {**_frame_originals(source, observed),
                    'appearance': _spec_reference(observed['appearance_report']),
                    'relationship': _spec_reference(observed['relationship_report'])}
        policy = alignment[1].get('item_policy') if alignment else None
        appeared = item_gate.appearance_items(cid, appearance, scope_pair, original_refs=evidence,
                                             scope_policy=policy, context=context, ios_tree=_json_object(source_tree),
                                             target_tree=tree, standard=standard, surfaces=tab_results,
                                             strict_style=bool(styles))
        measured = item_gate.mechanical_items(cid, calculated, relationship_verdict, standard, tab_results, evidence)
        local_items = {(row['anchor'], row['property']) for row in appeared
                       if row['disposition'] == 'PLATFORM_DIFFERENCE'}
        measured = [row for row in measured if row['rule'] != 'approved_sample'
                    or (row['anchor'], row['property']) not in local_items]
        geometry_rules = item_gate.content_id({
            'schema': report_schema, 'tolerance': calculated['geometry_tolerance'],
            'options': {key: value for key, value in relationship_replay_options(relationship, image, approved_scope)
                        .items() if key not in {'gap_image', 'harmony_rendered_image', 'approved_form_picker_scope'}},
            'row_gap_method': (proof or {}).get('row_gap_method'),
            'navigation_action_gap_method': (proof or {}).get('navigation_action_gap_method'),
        })
        for row in measured:
            if row['rule'] in {'relationships', 'alignment', 'unlabeled_button'}:
                row['rule_version'] = geometry_rules
        viewport_version = _viewport_item_version(tab_occlusion_contract, native_search_hint, native_toggle_row_labels)
        ledger = item_gate.merge_viewport([*appeared, *measured], item_gate.viewport_items(
            frame_viewport, evidence, rule_version=viewport_version))
        typed_clipping = {item_gate.key(row) for row in ledger if row['kind'] == 'clipping'}
        for row in item_gate.viewport_items([{'comparison_id': cid, **value} for value in clear_controls],
                                            evidence, 'PASS', rule_version=viewport_version):
            if item_gate.key(row) not in typed_clipping:
                ledger.append(row)
        item_ledgers[cid] = _item_ledger(scope_pair, scope_frame, identity, alignment, ledger)
        if formal_items:
            verdict = item_gate.verdict(ledger)
    if details is not None:
        details.append({
            'comparison_id': scope_frame['comparison_id'], 'verdict': verdict,
            'artifact_index': {
                **_frame_originals(source, observed),
                'appearance': _spec_reference(observed['appearance_report']),
                'relationship': _spec_reference(observed['relationship_report']),
            },
            'appearance': {
                'report': observed['appearance_report'], 'verdict': appearance['verdict'],
                **({'supplements': observed['appearance_supplements']} if supplements is not None else {}),
                'notes': appearance.get('notes'), 'review_receipt_bound': 'review_receipt' in appearance,
            },
            'relationship': {
                'report': observed['relationship_report'], 'verdict': relationship_verdict,
                'finding_counts': dict(sorted(Counter(item['code'] for item in remaining_findings).items())),
                'geometry_tolerance': calculated['geometry_tolerance'],
                'geometry_units': calculated['geometry_units'],
                'finding_examples': remaining_findings[:6],
                'unresolved_anchors': len(calculated.get('unresolved', ())),
                'unresolved_horizontal_text_alignments': len(calculated.get('unresolved_horizontal_text_alignment', ())),
            },
        })
        if standard:
            details[-1]['visual_standard'] = standard
        if ledger is not None:
            details[-1]['items'] = ledger
        if proof is not None:
            details[-1]['relationship']['check3_alignment'] = calculated['check3_alignment']
        if 'native_confirmation_scope' in calculated:
            details[-1]['relationship']['native_confirmation_scope'] = calculated['native_confirmation_scope']
        if tab_results:
            details[-1]['tab_surface'] = tab_results
        if repair is not None:
            button_geometry = calculated.get('unlabeled_button_geometry') or {}
            details[-1]['relationship']['repair_evidence'] = {
                'measurements': [*remaining_findings, *button_geometry.get('findings', ())],
                'unresolved': calculated.get('unresolved', []),
                'locator_witnesses': repair.get('locator_witnesses', {}),
                'geometry_gaps': calculated.get('unresolved_horizontal_text_alignment', []),
                'unnamed_button_gaps': button_geometry.get('measurements', []),
                'matched_anchors': calculated['matched_anchors'],
            }
    return verdict


def _missing_item_frame(root, pair, frame, observed, native, identity, viewport, ledgers,
                        custom_tab_bar_ids, tab_occlusion_contract, alignment):
    """Keep verified viewport findings when the corresponding appearance has yet to arrive."""
    cid = frame['comparison_id']
    source = pair['baseline']
    if (not native or native.get('harmony_png') != observed['harmony_png']
            or native.get('harmony_xml') != observed['harmony_xml']
            or digest(observed['ios_png_sha256']) != digest(source['png_sha256'])
            or observed['ios_region_px'] != frame.get('ios_region_px')):
        raise ValueError('unreviewed items require the current comparison and native arrival originals')
    evidence = _frame_originals(source, observed)
    findings = required_viewport_failures(
        root, pair, frame, observed, custom_tab_bar_ids=custom_tab_bar_ids,
        native_search_hint=True, tab_occlusion_contract=tab_occlusion_contract,
    ) if viewport is not None else []
    rows = [{'comparison_id': cid, **row} for row in findings]
    if viewport is not None:
        viewport.extend(rows)
    items = item_gate.viewport_items(rows, evidence, rule_version=_viewport_item_version(tab_occlusion_contract, True))
    items.append(item_gate.check(cid, 'screen', 'coverage', 'appearance', 'UNRESOLVED', kind='evidence',
                                 reason='paired appearance or relationship judgement pending', evidence=evidence))
    ledgers[cid] = _item_ledger(pair, frame, identity, alignment, items)
    return item_gate.verdict(items)


def _assess_pair(root, expected, row, scope_hash, source_hash, *, custom_tab_bar_ids=(), approved_scope=None,
                 details=None, repair_details=False, alignment=None, alignment_results=None, validate_background=True,
                 tab_occlusion_contract=None, standard_results=None, item_ledgers=None, formal_items=False,
                 icon_geometry_contract=None):
    if not row:
        return {'pair_id': expected['pair_id'], 'verdict': 'NOT_RUN', 'reason': 'comparison pair is absent'}
    if row.get('arrival_mode') != expected['arrival_mode']:
        raise ValueError('arrival mode does not match approved scope')
    verdict = row.get('verdict')
    if verdict == 'BLOCKED':
        _checked_ref(root, row['evidence'])
        if not row.get('reason'):
            raise ValueError('blocked pair has no observed reason')
        if details is not None:
            details.append({'artifact_index': {'reason_evidence': _spec_reference(row['evidence'])}})
        return {'pair_id': expected['pair_id'], 'verdict': 'BLOCKED', 'reason': row['reason']}
    if verdict == 'FAIL' and row.get('arrival_failure'):
        failure = row['arrival_failure']
        _checked_ref(root, failure['evidence'])
        install = _receipt(root, failure['install_receipt'], 'install', scope_hash, source_hash)
        if not install.get('device_id') or not failure.get('summary') or row.get('severity') != 'critical':
            raise ValueError('arrival failure has no device, summary or critical verdict')
        if details is not None:
            details.append({'artifact_index': {'arrival_failure': _spec_reference(failure['evidence'])}})
        return {'pair_id': expected['pair_id'], 'verdict': 'FAIL', 'severity': 'critical', 'reason': failure['summary']}
    if expected['baseline'].get('evidence_kind') != 'ios-accessibility-json':
        raise ValueError('approved iOS runtime baseline is unavailable')
    arrival = _checked_json(root, row['arrival_receipt'])
    hap, device = _arrival(root, expected, row, scope_hash, source_hash, receipt=arrival,
                           validate_background=validate_background)
    frames, wanted = comparison_frames(expected, row)
    native_frames = _index(arrival.get('frames', []), 'comparison_id')
    if 'viewport_failure' in row:
        if (expected['arrival_mode'], verdict, row.get('severity')) != ('formal', 'FAIL', 'normal'):
            raise ValueError('viewport-only verdict requires a formal FAIL')
        if not native_frames:
            raise ValueError('viewport-only verdict requires sealed native arrival frames')
        native_search_hint = row['viewport_failure'].get('native_search_hint') is True
        geometry = []
        for name, frame in wanted.items():
            observed = frames[name]
            if (digest(observed['ios_png_sha256']) != digest(expected['baseline']['png_sha256'])
                    or observed.get('ios_region_px') != frame.get('ios_region_px')):
                raise ValueError('viewport-only comparison differs from the frozen iOS image or region')
            defects = required_viewport_failures(
                root, expected, frame, observed, custom_tab_bar_ids=custom_tab_bar_ids,
                native_search_hint=native_search_hint, tab_occlusion_contract=tab_occlusion_contract,
            )
            geometry.extend({'comparison_id': name, **item} for item in defects)
        proof = {'kind': VIEWPORT_FAILURE_KIND, 'findings': geometry}
        if native_search_hint:
            proof['native_search_hint'] = True
        if not geometry or json_bytes(proof) != json_bytes(row['viewport_failure']):
            raise ValueError('viewport-only verdict does not match native tree replay')
        if details is not None:
            details.extend({'comparison_id': name, 'artifact_index': _frame_originals(expected['baseline'], frames[name])}
                           for name in wanted)
        if item_ledgers is not None:
            for name, frame in wanted.items():
                refs = _frame_originals(expected['baseline'], frames[name])
                items = item_gate.viewport_items([row for row in geometry if row['comparison_id'] == name], refs,
                                                  rule_version=_viewport_item_version(tab_occlusion_contract,
                                                                                       native_search_hint))
                items.append(item_gate.check(name, 'screen', 'coverage', 'appearance', 'UNRESOLVED', kind='evidence',
                                             reason='appearance deferred for confirmed viewport failure', evidence=refs))
                item_ledgers[name] = _item_ledger(expected, frame, (hap, device), alignment, items)
        return {'pair_id': expected['pair_id'], 'verdict': 'FAIL', 'device_id': device, 'hap_sha256': hap,
                'severity': 'normal', 'viewport_findings': geometry, 'appearance_review': 'DEFERRED'}
    viewport = [] if expected['arrival_mode'] == 'formal' else None
    checked = []
    for name, frame in wanted.items():
        observed = frames[name]
        native_frame = native_frames.get(name, {})
        if (formal_items and observed['verdict'] == 'BLOCKED'
                and {'appearance_report', 'relationship_report'}.isdisjoint(observed)):
            checked.append(_missing_item_frame(root, expected, frame, observed, native_frame, (hap, device),
                                               viewport, item_ledgers, custom_tab_bar_ids, tab_occlusion_contract,
                                               alignment))
            continue
        checked.append(_comparison(root, expected, frame, observed, native_frame=native_frame,
                    viewport=viewport, custom_tab_bar_ids=custom_tab_bar_ids, approved_scope=approved_scope,
                    details=details, repair_details=repair_details, alignment=alignment,
                    identity=(hap, device, arrival.get('capture_run_id')), alignment_results=alignment_results,
                    tab_occlusion_contract=tab_occlusion_contract, standard_results=standard_results, arrival=arrival,
                    item_ledgers=item_ledgers, formal_items=formal_items, icon_geometry_contract=icon_geometry_contract))
    if formal_items:
        verdict = 'FAIL' if 'FAIL' in checked else 'BLOCKED' if 'BLOCKED' in checked else 'PASS'
    else:
        check_comparison_rollup(verdict, checked)
    result = {'pair_id': expected['pair_id'], 'verdict': verdict, 'device_id': device, 'hap_sha256': hap}
    if verdict == 'FAIL':
        severity = 'critical' if any(frame.get('severity') == 'critical' for frame in frames.values()) else 'normal'
        if not formal_items and row.get('severity') != severity:
            raise ValueError('pair severity does not match failed comparisons')
        result['severity'] = severity
    if viewport:
        result.update(verdict='FAIL', severity=result.get('severity', 'normal'), viewport_findings=viewport)
    return result


def shared_capture_groups(approved, captured):
    """Describe shared image/tree evidence across distinct approved pairs."""
    grouped = defaultdict(list)
    for name, row in captured.items():
        pair = approved[name]
        source = pair['baseline']
        for frame in row['frames']:
            identity = tuple(digest(frame[key]['sha256']) for key in ('harmony_png', 'harmony_xml'))
            grouped[identity].append({
                'pair_id': name, 'page_id': pair['page_id'], 'state_id': pair['state_id'],
                'comparison_id': frame['comparison_id'],
                'source_png_sha256': digest(source['png_sha256']),
                'source_ui_sha256': digest(source['ui_json_sha256']),
            })
    return [rows for rows in grouped.values() if len({row['pair_id'] for row in rows}) > 1]


def conflicting_state_pairs(groups):
    blocked = set()
    for group in groups:
        pages = defaultdict(list)
        for row in group:
            pages[row['page_id']].append(row)
        for rows in pages.values():
            if len({row['state_id'] for row in rows}) > 1 and len({
                (row['source_png_sha256'], row['source_ui_sha256']) for row in rows
            }) > 1:
                blocked.update(row['pair_id'] for row in rows)
    return blocked


def assess_visual(root, scope_bytes, report_bytes, *, comparison_details=None, repair_details=False,
                  require_current_background=False, include_items=False):
    scope = _json_object(scope_bytes)
    report = _json_object(report_bytes)
    current = build_scope_from_inventory(root, None)
    if scope != current or scope.get('schema_version') != 2 or not scope.get('pairs'):
        raise ValueError('visual scope is stale or does not cover approved verification pairs')
    scope_hash = sha256(scope_bytes)
    if digest(report.get('scope_sha256')) != scope_hash:
        raise ValueError('comparison report belongs to a different scope')
    background_contract = report.get('background_state_contract')
    if background_contract not in (None, BACKGROUND_STATE_CONTRACT):
        raise ValueError('unsupported visual background state contract')
    validate_background = require_current_background or background_contract == BACKGROUND_STATE_CONTRACT
    tab_occlusion_contract = report.get('tab_occlusion_contract')
    if tab_occlusion_contract not in (None, TAB_OCCLUSION_CONTRACT):
        raise ValueError('unsupported tab occlusion contract')
    alignment = None
    if 'alignment_plan' in report:
        ref = report['alignment_plan']
        plan = checked_plan(root, ref)
        validate_current_scope(root, current, plan)
        alignment = (ref, plan)
    icon_geometry_contract = report.get('icon_geometry_contract')
    if icon_geometry_contract is not None:
        from .ios_visual_standard import ICON_GEOMETRY_CONTRACT

        if icon_geometry_contract != ICON_GEOMETRY_CONTRACT or not alignment or 'visual_standard' not in plan:
            raise ValueError('icon geometry contract requires a supported version and approved visual standard')
    formal_items = alignment is not None and 'item_policy' in alignment[1]
    report_items = include_items or formal_items
    if any('safe_area_first_package' in pair for pair in scope['pairs']) and (
            alignment is None or not alignment[1].get('visual_standard', {}).get('safe_area_states')):
        raise ValueError('current safe area scope requires its approved visual standard')
    if any('form_layout_first_package' in pair for pair in scope['pairs']) and (
            alignment is None or not alignment[1].get('visual_standard', {}).get('form_layout')):
        raise ValueError('current Form layout scope requires its approved visual standard')
    source_hash = current['source_sha256']
    approved = _index(current['pairs'], 'pair_id')
    actual = _index(report.get('pairs'), 'pair_id')
    if actual.keys() - approved.keys():
        raise ValueError('comparison report contains unexpected pair IDs')
    custom_tab_bar_ids = mounted_floating_tab_ids(root) if any(
        approved[name]['arrival_mode'] == 'formal' and row.get('comparisons') for name, row in actual.items()
    ) else ()
    pairs, captured, checked_details, ledgers = [], {}, {}, {}
    for name, pair in approved.items():
        details = [] if comparison_details is not None else None
        pair_ledgers = {} if report_items or repair_details else None
        alignment_results = [] if alignment else None
        standard_results = [] if alignment and alignment[1].get('visual_standard') else None
        try:
            row = actual.get(name)
            result = _assess_pair(root, pair, row, scope_hash, source_hash, custom_tab_bar_ids=custom_tab_bar_ids,
                                  approved_scope=current, details=details, repair_details=repair_details,
                                  alignment=alignment, alignment_results=alignment_results,
                                  validate_background=validate_background, tab_occlusion_contract=tab_occlusion_contract,
                                  standard_results=standard_results, item_ledgers=pair_ledgers,
                                  formal_items=formal_items, icon_geometry_contract=icon_geometry_contract)
            if row and result.get('hap_sha256'):
                captured[name] = {'frames': row['comparisons']}
            if details:
                checked_details[name] = details
            if pair_ledgers:
                ledgers.update(pair_ledgers)
        except (AttributeError, OSError, KeyError, TypeError, ValueError) as exc:
            result = {'pair_id': name, 'verdict': 'NOT_RUN', 'reason': str(exc)}
        if alignment_results:
            result['alignment_observations'] = alignment_results
        if standard_results:
            result['visual_standard'] = standard_results
        pairs.append({**result, 'page_id': pair['page_id'], 'state_id': pair['state_id'],
                      'arrival_mode': pair['arrival_mode']})
    conflicts = conflicting_state_pairs(shared_capture_groups(approved, captured))
    for pair in pairs:
        if pair['pair_id'] in conflicts and (pair['verdict'] == 'PASS' or pair.get('viewport_findings')):
            pair.update(verdict='NOT_RUN', reason='distinct states share one target image and tree')
            pair.pop('viewport_findings', None)
            pair.pop('severity', None)
    if source_hash != source_digest(root):
        raise ValueError('target source changed during visual acceptance')
    installations = {(row.get('hap_sha256'), row.get('device_id')) for row in pairs if row.get('hap_sha256')}
    consistent = len(installations) == 1
    if len(installations) > 1:
        for pair in pairs:
            if pair['verdict'] in {'PASS', 'FAIL'}:
                pair.update(verdict='NOT_RUN', reason='visual report pairs use different HAPs or devices')
                pair.pop('viewport_findings', None)
                pair.pop('appearance_review', None)
                pair.pop('severity', None)
    if report_items:
        for pair in pairs:
            spec = approved[pair['pair_id']]
            rows = []
            for frame in spec['comparisons']:
                cid = frame['comparison_id']
                if (cid not in ledgers or pair['verdict'] == 'NOT_RUN'
                        or pair['pair_id'] in conflicts or len(installations) > 1):
                    failure = pair.get('viewport_findings', ())
                    rows_for_frame = [row for row in failure if row['comparison_id'] == cid]
                    gap = item_gate.check(cid, 'screen', 'coverage', 'evidence', 'UNRESOLVED', kind='evidence',
                                          reason=pair.get('reason') or 'full comparison evidence unavailable',
                                          evidence={})
                    ledger = {'baseline': None, 'rule_binding': None, 'installation': None,
                              'items': [*item_gate.viewport_items(rows_for_frame, {}), gap]}
                    ledgers[cid] = ledger
                rows.extend(ledgers[cid]['items'])
            if pair['verdict'] == 'FAIL' and not any(row['disposition'] == 'FAIL' for row in rows):
                row = item_gate.check(spec['comparisons'][0]['comparison_id'], 'screen', 'legacy_gate',
                                      'historical_verdict', 'FAIL', kind='evidence',
                                      reason=pair.get('reason') or 'historical formal failure', evidence={})
                ledgers[row['comparison_id']]['items'].append(row)
                rows.append(row)
            pair.update(item_gate.tally(rows))
        for detail in ledgers.values():
            detail['counts'] = item_gate.tally(detail['items'])
    verdicts = {row['verdict'] for row in pairs}
    ready = current['status'] == 'READY'
    if comparison_details is not None:
        comparison_details.clear()
        for pair in pairs:
            name = pair['pair_id']
            if pair['verdict'] in {'FAIL', 'BLOCKED'} and name in checked_details:
                comparison_details[name] = checked_details[name]
    return {
        'schema_version': 2, 'policy_gate': 'execute.stage1-visual', 'scope_sha256': scope_hash,
        **({'alignment_plan': alignment[0]} if alignment else {}),
        **({'diagnostic_replay': True} if report.get('diagnostic_replay') else {}),
        **({'tab_occlusion_contract': tab_occlusion_contract} if tab_occlusion_contract else {}),
        **({'icon_geometry_contract': icon_geometry_contract} if icon_geometry_contract else {}),
        'source_sha256': source_hash, 'report_sha256': sha256(report_bytes),
        'status': 'FAIL' if 'FAIL' in verdicts else 'PASS' if verdicts == {'PASS'} and consistent and ready else 'BLOCKED',
        'assessment_complete': 'NOT_RUN' not in verdicts and ready, 'stage1_complete': False,
        'required_pairs': len(approved), 'passed_pairs': sum(row['verdict'] == 'PASS' for row in pairs),
        'same_installation': consistent, 'pairs': pairs,
        'failure_findings': [*current['failure_findings'], *(row for row in pairs if row['verdict'] != 'PASS')],
        **({'item_contract': item_gate.CONTRACT, 'item_diagnostics': ledgers} if report_items else {}),
    }


def confirmation_self_check(root, scope_bytes, report_bytes):
    """Evaluate the approved local obligations using the formal visual replay."""
    report = _json_object(report_bytes)
    if report.get('diagnostic_replay'):
        raise ValueError('a diagnostic replay cannot supply first-package confirmation evidence')
    alignment = active_plan(root)
    if alignment is None or alignment[0] != report.get('alignment_plan'):
        raise ValueError('confirmation self-check requires the current approved alignment plan')
    tasks = [task for task in alignment[1]['tasks'] if task['kind'] == 'confirmation_surface']
    if not tasks:
        raise ValueError('no approved confirmation style obligations')
    formal = assess_visual(root, scope_bytes, report_bytes, require_current_background=True)
    rows = {item['pair_id']: item for item in formal['pairs']}
    scopes = []
    installations = set()
    for task in tasks:
        binding, = task['comparison_bindings']
        row = rows[binding['pair_id']]
        matching = [entry for entry in row.get('alignment_observations', ()) if (
            entry['comparison_id'], entry['obligation_id']) == (binding['comparison_id'], task['id'])]
        outcome = matching[0] if matching else {'status': 'UNRESOLVED', 'reason': row.get('reason', 'missing local observation')}
        if outcome['status'] == 'PASS':
            if not row.get('hap_sha256') or not row.get('device_id'):
                outcome = {'status': 'UNRESOLVED', 'reason': 'local observation lacks a fully replayed installation'}
            else:
                installations.add((row['hap_sha256'], row['device_id']))
        scopes.append({'comparison_id': binding['comparison_id'], 'obligation_id': task['id'],
                       'state_id': binding['state_id'], **outcome})
    states = {item['status'] for item in scopes}
    return {'status': 'PASS' if states == {'PASS'} and len(installations) == 1 else 'FAIL' if 'FAIL' in states else 'BLOCKED',
            'contract': 'confirmation-first-package-self-check-v1', 'alignment_plan': alignment[0],
            'report_sha256': formal['report_sha256'], 'scope_sha256': formal['scope_sha256'],
            'verified_installations': sorted(installations),
            'whole_scope_required_pairs': formal['required_pairs'], 'whole_scope_status': formal['status'],
            'confirmation_states': scopes}


def failed_recheck_receipt(result):
    if (result['status'] != 'FAIL' or not result['assessment_complete'] or not result['same_installation']
            or len(result['pairs']) != result['required_pairs']
            or any(row['verdict'] not in {'PASS', 'FAIL'} or not row.get('hap_sha256') or not row.get('device_id')
                   for row in result['pairs'])):
        raise ValueError('failed recheck requires a fully assessed FAIL on one verified package and device')
    return {**result, 'policy_gate': 'execute.stage1-visual-failed-recheck'}


def archive_visual(root, scope_path, report_path, *, failed_recheck=False):
    folder = dispatch_root(root)
    scope_bytes = scope_path.read_bytes()
    report_bytes = report_path.read_bytes()
    report = _json_object(report_bytes)
    if report.get('diagnostic_replay'):
        raise ValueError('read-only alignment replay cannot be published as acceptance evidence')
    if (alignment := active_plan(root)) and report.get('alignment_plan') != alignment[0]:
        raise ValueError('current visual acceptance must use the active CHECK-3 alignment plan')
    result = assess_visual(root, scope_bytes, report_bytes, require_current_background=True)
    if failed_recheck:
        result = failed_recheck_receipt(result)
    raw = json_bytes(result)
    with locked(folder):
        parent = _project_file(folder, 'visual/failed-rechecks' if failed_recheck else 'visual')
        parent.mkdir(parents=failed_recheck, exist_ok=True)
        archive = parent / sha256(raw)
        files = {'receipt.json': raw, 'scope.json': scope_bytes, 'comparison-report.json': report_bytes}
        if scope_path.read_bytes() != scope_bytes or report_path.read_bytes() != report_bytes:
            raise ValueError('visual inputs changed while archiving')
        existing = archive.exists()
        if existing:
            for name, content in files.items():
                checked_artifact(_project_file(archive, name), sha256(content))
        if failed_recheck:
            if not existing:
                save_directory(archive, files)
            return {**result, 'archive_path': project_relative(root, archive)}
        latest = _project_file(parent, f'latest/{result["scope_sha256"]}.json')
        publish_latest = not existing or not latest.exists()
        selected = publish_latest or _json_object(latest.read_bytes()).get('archive_id') == archive.name
        round_event = _visual_round(root, _json_object(scope_bytes), result, archive.name) if selected else None
        if publish_latest:
            latest.parent.mkdir(exist_ok=True)
            atomic_write(latest, json_bytes({'archive_id': archive.name, 'scope_sha256': result['scope_sha256']}))
        # Publish the selected identity first. A crash before the immutable directory
        # lands keeps summary blocked until the exact archive is retried.
        if not existing:
            save_directory(archive, files)
        if round_event:
            records, event = round_event
            append_event(folder, records, event)
    return {**result, 'archive_path': project_relative(root, archive)}


def visual_passed(visual, requires_smoke):
    """Use the same strict judgment for assembled UI and formal CHECK-3."""
    return (not requires_smoke and not visual.get('diagnostic_replay') and visual['status'] == 'PASS' and visual['assessment_complete']
            and visual['same_installation'] and visual['required_pairs'] > 0
            and visual['passed_pairs'] == visual['required_pairs'])


def _visual_round(root, scope, visual, archive_id):
    if visual['status'] == 'BLOCKED':
        return None
    folder = dispatch_root(root)
    records = events(folder)
    lane = acceptance_lane(scope)
    history = [row['result'] for row in records if row['event'] == 'stage1_visual' and row['lane'] == lane]
    if any(row['archive_id'] == archive_id for row in history):
        return None
    previous = history[-1] if history else None
    attempt = 0
    if previous:
        claimed_attempt = max((row['result']['attempt'] for row in records
                               if row['event'] == 'stage1_visual_repair' and row['lane'] == lane), default=0)
        attempt = max(previous['attempt'], claimed_attempt)
        # A reservation already counts the upcoming round, including a source rebuild.
        if previous['source_sha256'] != visual['source_sha256'] and claimed_attempt <= previous['attempt']:
            if attempt >= MAX_REPAIRS and not visual_passed(visual, False):
                raise ValueError('visual repair budget exhausted for this approved scope')
            elif previous['status'] == 'FAIL':
                attempt = min(attempt + 1, MAX_REPAIRS)
    return records, {'event': 'stage1_visual', 'lane': lane, 'result': {
        'archive_id': archive_id, 'source_sha256': visual['source_sha256'], 'scope_sha256': visual['scope_sha256'],
        'status': visual['status'], 'attempt': attempt,
    }}


def visual_repair_claim(records, lane, archive_id):
    return next((row['result'] for row in reversed(records) if row['event'] == 'stage1_visual_repair'
                 and row['lane'] == lane and row['result']['archive_id'] == archive_id), None)
