"""Approve scoped Plan packets while keeping full pipeline approval pending."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile

import plan_approval
from marker_contract import canonical_hash, file_sha256, utc_now
from run_codex_task import save


BATCHES = Path('.migbot/feature-batches')
INDEX = 'spec/.i2h/plan-coverage.json'
FEATURE_PLAN = 'spec/baseline/plans/feature-plan.md'
SLICE = re.compile(r'^##[ \t]+Slice[ \t]+(\d+):[^\n]*\((F\d{3})\)[ \t]*$', re.M)
FIELD = r'^\s*{field}\s*:[ \t]*([^\n]+)$'


def packet_registry(root, candidate):
    artifacts = candidate['snapshot']['artifacts']
    coverage = json.loads((root / INDEX).read_bytes())
    requirement_path = root / 'spec/.i2h/requirements-index.json'
    requirements = json.loads(requirement_path.read_bytes()) if requirement_path.is_file() else None
    spec_scripts = Path(__file__).resolve().parents[1] / 'i2h-spec/scripts'
    if not spec_scripts.is_dir():
        spec_scripts = root / '.agents/skills/i2h-spec/scripts'
    sys.path.insert(0, str(spec_scripts))
    from source_surface_features import validate_feature_packets
    validate_feature_packets(root, requirements, coverage)
    packets = coverage['packets']
    text = (root / FEATURE_PLAN).read_text(encoding='utf-8')
    headings = list(SLICE.finditer(text))
    numbers = {int(row[1]): row[2] for row in headings}
    if not numbers or len(numbers) != len(headings):
        raise ValueError('feature batch needs a unique indexed-v1 slice for every planned packet')
    by_feature = {}
    for packet in packets:
        feature = packet['feature_id']
        if feature in by_feature:
            raise ValueError(f'feature batch needs a unique packet owner for {feature}')
        by_feature[feature] = packet
    if set(numbers.values()) != set(by_feature) or len(numbers) != len(by_feature):
        raise ValueError('feature index differs from the frozen coverage packet denominator')
    files = {}
    result = {}
    stops = [match.start() for match in headings[1:]] + [len(text)]
    for heading, stop in zip(headings, stops):
        feature = heading[2]
        section = text[heading.end():stop]
        dependencies = re.findall(FIELD.format(field='depends_on'), section, re.M)
        details = re.findall(FIELD.format(field='detail'), section, re.M)
        if len(dependencies) != 1 or len(details) != 1:
            raise ValueError(f'{feature} requires one dependency list and one packet reference')
        value = dependencies[0].strip()
        if not (value.startswith('[') and value.endswith(']')):
            raise ValueError(f'{feature} requires a bracketed dependency list')
        target = details[0].strip().strip('`')
        if not target.startswith('plans/slices/'):
            raise ValueError(f'{feature} must name a frozen slice under plans/slices')
        detail = ('spec/baseline/' + target)
        packet = by_feature[feature]
        if (packet['packet_id'] != Path(detail).stem or detail not in artifacts
                or file_sha256(plan_approval.local_path(root, detail)) != artifacts[detail]):
            raise ValueError(f'{feature} does not bind the reviewed packet file')
        upstream, foundation = [], False
        for item in (name.strip() for name in value[1:-1].split(',') if name.strip()):
            if item == 'Base':
                foundation = True
                continue
            if not (match := re.fullmatch(r'Slice[ \t]+(\d+)', item)) or int(match[1]) not in numbers:
                raise ValueError(f'{feature} has an unresolved dependency: {item}')
            upstream.append(numbers[int(match[1])])
        for output in packet['files']:
            path = plan_approval.local_path(root, output).relative_to(root)
            if len(path.parts) < 5 or path.parts[1:4] not in (('src', 'main', 'ets'), ('src', 'main', 'resources')):
                raise ValueError(f'{feature} has an output outside feature source or resources: {output}')
            files.setdefault(path.as_posix(), set()).add(feature)
        result[feature] = {
            **packet, 'detail': detail, 'detail_sha256': artifacts[detail],
            'depends_on': sorted(set(upstream)), 'requires_base': foundation,
        }
    for packet in result.values():
        packet['writable_files'] = sorted({file for file in packet['files'] if len(files[file]) == 1})
        packet['read_only_shared_files'] = sorted(set(packet['files']) - set(packet['writable_files']))
    return result


def closure(registry, requested):
    complete = set()
    visiting = set()

    def include(feature):
        if feature not in registry:
            raise ValueError(f'unknown feature in Plan batch: {feature}')
        if feature in visiting:
            raise ValueError(f'feature batch dependency cycle: {feature}')
        if feature not in complete:
            visiting.add(feature)
            for dependency in registry[feature]['depends_on']:
                include(dependency)
            visiting.remove(feature)
            complete.add(feature)

    for feature in requested:
        include(feature)
    return complete


def _current(root):
    from run_pipeline import preflight, source_path

    policy = plan_approval.load(root)
    if policy is None or policy['status'] != 'pending':
        raise ValueError('feature batches require the current pending manual Plan review')
    source = source_path(root)
    state = preflight(root, policy['scope'])
    plan_approval.require_current_source(root, source, state['target_input_sha256'])
    candidate = plan_approval.make_candidate(root, source, state, policy)
    if candidate != policy['candidate']:
        raise ValueError('Plan changed after review. Obtain a fresh Plan candidate before approving a batch.')
    return candidate, packet_registry(root, candidate)


def _approved(root, candidate, registry):
    relative = BATCHES / candidate['sha256']
    folder = plan_approval.local_path(root, relative.as_posix())
    features = set()
    for path in sorted(folder.glob('*.json')):
        if path.is_symlink():
            raise ValueError('batch receipt must be a regular project file')
        record = json.loads(path.read_bytes())
        payload = record['approval']
        requested = payload['requested_feature_ids']
        selected = closure(registry, requested)
        if (record.get('source') != 'explicit-cli' or payload.get('plan_candidate_sha256') != candidate['sha256']
                or path.stem != canonical_hash(payload) or payload.get('approved_feature_ids') != sorted(selected)
                or payload.get('packets') != [registry[feature] for feature in sorted(selected)]):
            raise ValueError(f'invalid feature batch receipt: {path.name}')
        features.update(selected)
    return folder, features


def _dispatch(registry, approved, packet_id):
    packet = next((item for key, item in registry.items() if key in approved and item['packet_id'] == packet_id), None)
    if packet is None:
        raise ValueError(f'packet is outside current approved batch: {packet_id}')
    return packet


def _apply(root, candidate, registry, approved, change_path):
    change = json.loads(plan_approval.local_path(root, change_path).read_bytes())
    if (set(change) != {'packet_id', 'plan_candidate_sha256', 'file', 'base_sha256', 'text'}
            or change['plan_candidate_sha256'] != candidate['sha256']
            or not isinstance(change['text'], str)):
        raise ValueError('feature change must bind the current candidate, packet, allowed file and base digest')
    packet = _dispatch(registry, approved, change['packet_id'])
    if change['file'] not in packet['writable_files']:
        raise ValueError('feature change cannot write outside the approved packet files')
    target = plan_approval.local_path(root, change['file'])
    content = change['text'].encode('utf-8')
    if len(content) > 1024 * 1024:
        raise ValueError('feature changes are limited to one project text file at a time')
    before = target.read_bytes() if target.is_file() else None
    before_sha = sha256(before).hexdigest() if before is not None else None
    after_sha = sha256(content).hexdigest()
    change_id = canonical_hash(change)
    report_path = plan_approval.local_path(
        root, (BATCHES / candidate['sha256'] / 'changes' / (change_id + '.json')).as_posix(),
    )
    if report_path.is_file():
        receipt = json.loads(report_path.read_bytes())
        if (receipt.get('change_sha256') != change_id or receipt.get('path') != change['file']
                or receipt.get('after_sha256') != after_sha):
            raise ValueError('feature change differs from its prior receipt')
        if before_sha == after_sha:
            if receipt['status'] != 'APPLIED':
                save(report_path, {**receipt, 'status': 'APPLIED'})
            return {'status': 'CHANGE_APPLIED', 'reused': True, 'receipt': str(report_path)}
        if receipt['status'] == 'APPLIED':
            raise ValueError('feature output changed since this writeback was applied')
    if before_sha != change['base_sha256']:
        raise ValueError('feature output changed since the patch was created')
    receipt = {
        'status': 'PREPARED', 'change_sha256': change_id, 'packet_id': packet['packet_id'],
        'path': change['file'], 'before_sha256': before_sha, 'after_sha256': after_sha,
        'previous_text': before.decode('utf-8') if before is not None else None,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    save(report_path, receipt)
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            if before is not None:
                temporary.chmod(stat.S_IMODE(target.stat().st_mode))
            if (file_sha256(target) if target.is_file() else None) != before_sha:
                raise ValueError('feature output changed during writeback')
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    save(report_path, {**receipt, 'status': 'APPLIED'})
    return {'status': 'CHANGE_APPLIED', 'reused': False, 'receipt': str(report_path)}


def main(argv=None):
    from run_pipeline import project_lock

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--project-root', type=Path, default=Path.cwd())
    parser.add_argument('--feature', action='append', default=[], help='repeat to preview an F-ID batch with dependency closure')
    parser.add_argument('--approve', help='confirm the exact batch preview SHA-256')
    parser.add_argument('--packet', help='read one approved packet and its allowed targets')
    parser.add_argument('--apply-change', help='project-relative one-file JSON writeback for an approved packet')
    args = parser.parse_args(argv)
    try:
        if (sum(map(bool, (args.packet, args.feature, args.apply_change))) > 1
                or args.approve and not args.feature):
            raise ValueError('choose either approved packet dispatch or a feature approval preview')
        root = args.project_root.resolve(strict=True)
        with project_lock(root):
            candidate, registry = _current(root)
            folder, approved = _approved(root, candidate, registry)
            result = {'plan_candidate_sha256': candidate['sha256'], 'whole_plan_approved': False,
                      'approved_feature_ids': sorted(approved), 'pending_feature_ids': sorted(registry.keys() - approved)}
            if args.apply_change:
                result.update(_apply(root, candidate, registry, approved, args.apply_change))
            elif args.packet:
                result.update(status='PACKET_READY', packet=_dispatch(registry, approved, args.packet))
            elif args.feature:
                selected = closure(registry, args.feature)
                scope = {'schema_version': 1, 'plan_candidate_sha256': candidate['sha256'],
                         'requested_feature_ids': sorted(set(args.feature)), 'approved_feature_ids': sorted(selected),
                         'packets': [registry[feature] for feature in sorted(selected)]}
                batch_id = canonical_hash(scope)
                result.update(status='PREVIEW', batch_sha256=batch_id, approval=scope)
                if args.approve:
                    if args.approve != batch_id:
                        raise ValueError('feature batch digest differs from the current preview')
                    path = folder / (batch_id + '.json')
                    if not path.is_file():
                        folder.mkdir(parents=True, exist_ok=True)
                        save(path, {'approval': scope, 'source': 'explicit-cli', 'recorded_at': utc_now()})
                    completed = approved | selected
                    result.update(status='BATCH_APPROVED', path=str(path),
                                  approved_feature_ids=sorted(completed),
                                  pending_feature_ids=sorted(registry.keys() - completed))
            else:
                result['status'] = 'BATCH_STATUS'
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
