"""Bind source relations to real Feature coverage and frozen Execute packets.

No-registry output stays unchanged. Any registry, retained author binding or
typed packet field opts into current source/Spec/Feature verification. Removing
one typed input is an error, never a switch back to the legacy reader.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json

RESOLUTION = 'source_feature_resolution'
OBLIGATIONS = 'source_feature_obligations'
SLICE = 'source_feature_slice'


def _core():
    import source_surface_applicability
    return source_surface_applicability


def _typed(value):
    if isinstance(value, dict):
        if RESOLUTION in value or OBLIGATIONS in value or SLICE in value:return True
        return any(_typed(item) for item in value.values())
    if isinstance(value, list):return any(_typed(item) for item in value)
    return False


def _present(root, documents=()):
    c = _core();path = root/c.REGISTRY
    registry = path.exists() or path.is_symlink()
    author_path = root/'spec/.i2h/spec-authoring.json'
    author = json.loads(author_path.read_bytes()) if author_path.is_file() else {}
    bound = isinstance(author, dict) and ('source_surface' in author or any(
        isinstance(row, dict) and 'source_surface' in row for row in author.get('pages', [])))
    return registry, registry or bound or any(_typed(value) for value in documents)


def current_feature_resolution(root, *, documents=()):
    """Replay normal strict Spec/source checks; schema1 remains valid and untyped.

    Returned schema2 metadata is a current source contract, not approval or
    implementation evidence. The caller never supplies a trusted registry to
    bypass the normal load_registry and Spec.check paths.
    """
    root = Path(root).resolve(strict=True);c = _core()
    has_registry, opted = _present(root, documents)
    if not opted:return None
    if not has_registry:c._error('Feature source input survives without its current registry')
    native = c._json(c._path(root, c.EVIDENCE))
    current = c.load_registry(root, native)
    if current is None:c._error('Feature source registry is missing')
    from spec_authoring import MANIFEST, _features
    from source_authoritative_handoff import conversion_check
    report = conversion_check(root, c._path(root, MANIFEST))
    if report.get('source_surface') != current:
        c._error('Feature source registry differs from the current normal Spec check')
    if current['schema_version'] == 1:
        if any(_typed(value) for value in documents):
            c._error('schema1 source contract cannot authorize schema2 Feature packet fields')
        return None
    features = _features(root)
    specs = {feature['id']: feature['spec'] for feature in features}
    if specs != current.get('feature_specs'):
        c._error('Feature source contribution lost its current actual Feature Spec owners')
    acceptance = {feature['id']: {ac['id'] for ac in feature['acceptance']} for feature in features}
    indexed = {row['page_id']: row for row in current['subjects']}
    source = Path(native['project_root']).resolve(strict=True)
    selection = native['resources']['source_build_membership']
    from source_surface_relations import validate_feature_consumer, validate_conditional_duties
    groups = {}

    def retain(row, duty, kind, proof):
        if not proof.get('ownership_validated') or 'feature_ownership' in proof.get('pending', []):
            c._error('Feature packet cannot consume a source-only ownership phase')
        feature = proof['feature_id']
        if feature not in specs:c._error('Feature contribution has no actual Spec owner')
        group = groups.setdefault(feature, {'feature_id': feature, 'feature_spec': specs[feature],
            'duties': [], 'source_refs': [], 'runtime_verified': False, 'implementation_verified': False,
            'verification_status': 'source_scope_only_not_runtime_or_implementation_pass'})
        if any(item['source_subject_id'] == row['page_id'] and item['id'] == duty['id'] for item in group['duties']):
            c._error('Feature source contribution has a duplicate obligation identity')
        group['duties'].append({'source_subject_id': row['page_id'], 'source': row['source'],
            'id': duty['id'], 'kind': kind, 'acceptance': duty['acceptance'], 'actions': duty['actions'],
            'proof': proof})
        for ref in proof['source_refs']:
            if ref not in group['source_refs']:group['source_refs'].append(ref)

    for row in current['subjects']:
        review = row['review']
        for duty in review['duties']:
            if 'feature_id' in duty and 'consumer_page_id' not in duty:
                proof = validate_feature_consumer(source, indexed, duty, build_scope=selection,
                    feature_acceptance=acceptance, actions=report['actions'])
                retain(row, duty, 'feature_api', proof)
        conditional = review.get('conditional_source_duties', [])
        proofs = validate_conditional_duties(source, row, conditional, subjects=indexed,
            build_scope=selection, feature_acceptance=acceptance, actions=report['actions'])
        for duty, proof in zip(conditional, proofs):
            retain(row, duty, 'conditional_source_duty', proof)
    for group in groups.values():
        group['duties'].sort(key=lambda item: (item['source_subject_id'], item['id']))
        group['source_refs'].sort(key=lambda ref: (ref['path'], ref['lines'], ref['sha256']))
    result = {'schema_version': 2, 'registry': current['registry'],
        'target_input_sha256': current['target_input_sha256'],
        'source_inventory': current['source_inventory'], 'build_scope_sha256': current['build_scope_sha256'],
        'review_ref': current['review_ref'], 'decision_ref': current['decision_ref'],
        'feature_specs': specs,
        'feature_requirements': {feature['id']: {ac['id']: sha256(
            (ac['id']+' '+ac['statement']).encode('utf-8')).hexdigest()
            for ac in feature['acceptance']} for feature in features},
        'feature_contributions': dict(sorted(groups.items())),
        'verification_status': 'source_scope_only_not_runtime_or_implementation_pass'}
    if report.get('source_authoritative_handoff'):
        for key in ('source_authoritative_handoff', 'source_authoritative_pending'):
            result[key] = deepcopy(report[key])
    # Final source replay avoids publishing a mixed before/after registry result.
    if c.load_registry(root, c._json(c._path(root, c.EVIDENCE))) != current:
        c._error('Feature source inputs changed during the contribution read')
    return result


def _slice(root, packet, resolution):
    c = _core();relative = packet.get('source_file')
    if (not isinstance(relative, str) or not relative.startswith('spec/baseline/plans/slices/slice-')
            or not relative.endswith('.md')):
        c._error('source Feature owner packet must bind its actual planned slice')
    path = c._path(root, relative);raw = path.read_bytes();text = raw.decode('utf-8')
    from generate_execute_coverage import _slice_packet, feature_id_from_slice
    feature = packet['feature_id']
    if feature_id_from_slice(text) != feature:
        c._error('source Feature packet is assigned to another actual slice owner')
    expected = _slice_packet(path, text, feature, resolution['feature_requirements'][feature], relative)
    if any(packet.get(key) != value for key, value in expected.items()):
        c._error('source Feature packet output/requirements differ from its actual slice')
    return {'path': relative, 'sha256': sha256(raw).hexdigest()}


def _packets(root, requirements, coverage, resolution):
    c = _core()
    if not isinstance(requirements, dict) or not isinstance(coverage, dict):
        c._error('Feature source validation requires both complete coverage documents')
    root = Path(root).resolve(strict=True)
    if any(document.get('source_project_root') != str(root) for document in (requirements, coverage)):
        c._error('Feature coverage documents do not bind the actual consuming project root')
    criteria = requirements.get('requirements')
    packets = coverage.get('packets')
    if not isinstance(criteria, list) or not isinstance(packets, list):
        c._error('Feature source validation needs requirement and packet arrays')
    ids = {}
    for row in criteria:
        key = row.get('requirement_id') if isinstance(row, dict) else None
        if not isinstance(key, str) or key in ids:c._error('duplicate or missing Feature requirement identity')
        ids[key] = row
    seen, expected = set(), {}
    contributions = resolution['feature_contributions']
    for packet in packets:
        if not isinstance(packet, dict):c._error('Feature source packet is not an object')
        packet_id, feature = packet.get('packet_id'), packet.get('feature_id')
        if not isinstance(packet_id, str) or packet_id in expected or feature not in resolution['feature_specs']:
            c._error('Feature source packet identity/owner differs from actual Spec owners')
        group = contributions.get(feature)
        expected[packet_id] = group
        if group is None:continue
        seen.add(feature)
        _slice(root, packet, resolution)
        files = packet.get('files')
        if (not isinstance(files, list) or not files or any(not isinstance(value, str) for value in files)
                or len(files) != len(set(files))):
            c._error('source owner packet needs real nonempty unique Feature output files')
        for value in files:
            relative = Path(value)
            if (not value or '\\' in value or any(ord(char) < 32 for char in value)
                    or relative.is_absolute() or '..' in relative.parts or len(relative.parts) < 5
                    or relative.parts[0].startswith('.')
                    or relative.parts[1:4] not in (('src', 'main', 'ets'), ('src', 'main', 'resources'))
                    or relative.parts[3] == 'ets' and relative.suffix != '.ets'
                    or not (root/relative).resolve().is_relative_to(root)):
                c._error('source owner packet output escapes its real Feature implementation/resource scope')
        retained = {ac for duty in group['duties'] for ac in duty['acceptance']}
        assigned = packet.get('requirement_ids')
        if not isinstance(assigned, list) or retained - set(assigned):
            c._error('actual owner packet lost retained source acceptance criteria')
        for ac in retained:
            row = ids.get(ac)
            if (not row or row.get('feature_id') != feature
                    or row.get('status') != 'active'
                    or row.get('source_file') != group['feature_spec']['path']
                    or packet.get('requirement_digests', {}).get(ac) != row.get('digest')
                    or row.get('digest') != resolution['feature_requirements'][feature].get(ac)
                    or sha256((ac+' '+str(row.get('statement'))).encode('utf-8')).hexdigest() != row.get('digest')):
                c._error('source acceptance is not covered by its actual Feature requirement/packet')
    if set(contributions) != seen:
        c._error('source Feature contribution has no real coverage packet')
    return expected


def _handoff_pair(root, requirements, coverage, *, bind=False, resolution=None):
    """Keep the handoff even when no schema-2 source duties are applicable."""
    import source_authoritative_handoff as h
    path = Path(root) / h.HANDOFF
    keys = ('source_authoritative_handoff', 'source_authoritative_pending')
    marked = path.exists() or path.is_symlink() or any(
        isinstance(document, dict) and key in document
        for document in (requirements, coverage) for key in keys)
    if not marked:
        return None
    if bind:
        report = h.conversion_check(root)
        h.bind_inventory(report, requirements);h.bind_inventory(report, coverage)
    elif resolution is not None and resolution.get(keys[0]):
        for document in (requirements, coverage):
            if any(_core().encoded(document.get(key)) != _core().encoded(resolution[key]) for key in keys):
                _core()._error('Feature coverage lost its current source-authoritative handoff/pending')
    else:
        h.validate_inventory(root, requirements);h.validate_inventory(root, coverage)
    return {key: deepcopy(requirements[key]) for key in keys}


def bind_feature_coverage(root, requirements, coverage):
    """Attach typed duties to generated actual owner packets; never UI units."""
    resolution = current_feature_resolution(root, documents=(requirements, coverage))
    if resolution is None:
        _handoff_pair(root, requirements, coverage, bind=True)
        return requirements, coverage
    expected = _packets(root, requirements, coverage, resolution)
    # Generation is append-only; reject handwritten typed fields instead of
    # silently repairing one stale side or an altered existing packet binding.
    if _typed(requirements) or _typed(coverage):
        result = _validate_bound(root, requirements, coverage, resolution)
        _handoff_pair(root, *result, resolution=resolution)
        return result
    requirements, coverage = deepcopy(requirements), deepcopy(coverage)
    requirements[RESOLUTION] = deepcopy(resolution);coverage[RESOLUTION] = deepcopy(resolution)
    for packet in coverage['packets']:
        group = expected[packet['packet_id']]
        if group is not None:
            if 'source_refs' in packet:
                _core()._error('generated packet already contains unapproved source references')
            packet[OBLIGATIONS] = deepcopy(group)
            packet['source_refs'] = deepcopy(group['source_refs'])
            packet[SLICE] = _slice(Path(root).resolve(strict=True), packet, resolution)
    if resolution.get('source_authoritative_handoff'):
        for document in (requirements, coverage):
            for key in ('source_authoritative_handoff', 'source_authoritative_pending'):
                document[key] = deepcopy(resolution[key])
    return requirements, coverage


def _validate_bound(root, requirements, coverage, resolution):
    c = _core()
    if not isinstance(requirements, dict) or not isinstance(coverage, dict):
        c._error('typed Feature coverage requires both complete input documents')
    if ((resolution.get('source_authoritative_handoff') and any(
            c.encoded(document.get(RESOLUTION)) != c.encoded(resolution)
            for document in (requirements, coverage)))
            or requirements.get(RESOLUTION) != resolution or coverage.get(RESOLUTION) != resolution):
        c._error('Feature packets lost or changed the current source resolution on either side')
    expected = _packets(root, requirements, coverage, resolution)
    for packet in coverage['packets']:
        group = expected[packet['packet_id']]
        if group is None:
            if OBLIGATIONS in packet or 'source_refs' in packet or SLICE in packet:
                c._error('unrelated Feature packet acquired another source consumer obligation')
        elif (packet.get(OBLIGATIONS) != group or packet.get('source_refs') != group['source_refs']
              or packet.get(SLICE) != _slice(Path(root).resolve(strict=True), packet, resolution)):
            c._error('actual Feature packet lost or altered its exact source duties/inputs')
    return requirements, coverage


def validate_feature_packets(root, requirements, coverage):
    """Revalidate on actual batch dispatch and Execute.load_plan consumption."""
    resolution = current_feature_resolution(root, documents=(requirements, coverage))
    if resolution is None:
        return _handoff_pair(root, requirements, coverage)
    _validate_bound(root, requirements, coverage, resolution)
    _handoff_pair(root, requirements, coverage, resolution=resolution)
    return resolution
