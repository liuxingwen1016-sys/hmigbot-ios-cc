#!/usr/bin/env python3
"""Archive iOS converter and assembled UI delivery checks."""
import argparse
import json
import sys
from pathlib import Path

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', required=True)
    parser.add_argument('--kind', required=True,
                        choices=('g0', 'g1', 'compile', 'visual', 'confirmation-self-check', 'visual-standard-self-check',
                                 'next', 'claim-visual-repair',
                                 'claim-root-repair', 'merge-root-repair', 'smoke', 'summary'))
    parser.add_argument('--scope')
    parser.add_argument('--report')
    parser.add_argument('--comparison-id', action='append', default=[])
    parser.add_argument('--build-receipt', help='current build receipt under spec')
    parser.add_argument('--wiring-contract')
    parser.add_argument('--repair-task', help='confirmed repair task JSON, or confirmed root identities for a merge')
    parser.add_argument('--repair-stage', choices=('i2h-execute', 'i2h-verify'), default='i2h-verify')
    parser.add_argument('--out', '--output-json', dest='out')
    visual_mode = parser.add_mutually_exclusive_group()
    visual_mode.add_argument('--report-only', action='store_true',
                             help='Assess visual evidence without publishing or consuming repair rounds')
    visual_mode.add_argument('--archive-failed-recheck', action='store_true',
                             help='Archive a complete signed FAIL separately from active visual and repair state')
    args = parser.parse_args(argv)
    if args.report_only and args.kind != 'visual':
        parser.error('--report-only requires --kind visual')
    if args.archive_failed_recheck and args.kind != 'visual':
        parser.error('--archive-failed-recheck requires --kind visual')
    if bool(args.comparison_id) != (args.kind == 'visual-standard-self-check'):
        parser.error('visual-standard-self-check requires explicit --comparison-id selections')
    try:
        from lib.ios_stage1_acceptance import archive_g1
        from lib.ios_stage1_progress import record_compile, record_smoke
        from lib.ios_stage1_summary import DEFAULT_SCOPE, claim_repair, next_step, summarize
        from lib.ios_stage1_visual_gate import archive_visual, assess_visual, confirmation_self_check
        from lib.ios_ui_delivery_gate import _project_file
        from lib.ios_ui_dispatch import aggregate_g0, atomic_write, dispatch_root, json_bytes
        from lib.root_repair import merge_roots
    except ImportError as exc:
        print(f'stage1_acceptance tool_error: {exc}', file=sys.stderr)
        return 3
    try:
        root = Path(args.project_root).expanduser().resolve()
        path = _project_file(root, args.out) if args.out else None
        if path is not None and path.is_relative_to(dispatch_root(root)):
            raise ValueError('--out must be outside the immutable dispatch archive')
        task_path = _project_file(root, args.repair_task) if args.repair_task else None
        if task_path is not None and path == task_path:
            raise ValueError('--out must not overwrite the repair task')
        task = json.loads(task_path.read_bytes()) if task_path else None
        if args.kind == 'g0':
            result = aggregate_g0(root)
        elif args.kind == 'g1':
            result = archive_g1(root, args.wiring_contract)
        elif args.kind == 'claim-root-repair':
            if not task or task.get('status') != 'READY':
                raise ValueError('claim-root-repair requires a confirmed repair task')
            if task.get('scope'):
                scope = _project_file(root, task['scope'])
                if path == scope:
                    raise ValueError('--out must not overwrite the approved scope')
                result = claim_repair(root, scope, task, args.repair_stage)
            else:
                result = record_nonvisual_repair(root, path, task, args.repair_stage)
        elif args.kind == 'merge-root-repair':
            result = merge_roots(root, task)
        elif args.kind in {'visual', 'confirmation-self-check', 'visual-standard-self-check'}:
            scope = _project_file(root, args.scope)
            report = _project_file(root, args.report)
            if path in {scope, report}:
                raise ValueError('--out must not overwrite an input receipt or scope')
            if args.kind == 'confirmation-self-check':
                result = confirmation_self_check(root, scope.read_bytes(), report.read_bytes())
            elif args.kind == 'visual-standard-self-check':
                from lib.ios_visual_standard import first_package_result

                assessed = assess_visual(root, scope.read_bytes(), report.read_bytes(), require_current_background=True)
                result = first_package_result(assessed, json.loads(scope.read_bytes()), args.comparison_id)
            elif args.report_only:
                result = {**assess_visual(root, scope.read_bytes(), report.read_bytes()), 'report_only': True}
            else:
                result = archive_visual(root, scope, report, failed_recheck=args.archive_failed_recheck)
        else:
            scope = _project_file(root, args.scope or DEFAULT_SCOPE)
            report = _project_file(root, args.report) if args.report else None
            build = _project_file(root, args.build_receipt) if args.build_receipt else None
            wiring = _project_file(root, args.wiring_contract) if args.wiring_contract else None
            if path is not None and path in {scope, report, build, wiring}:
                raise ValueError('--out must not overwrite an input receipt or scope')
            if args.kind == 'compile':
                result = record_compile(root, scope, report, build, args.wiring_contract)
            elif args.kind == 'smoke':
                if report is None:
                    raise ValueError('smoke requires --report')
                result = record_smoke(root, scope, report)
            elif args.kind == 'claim-visual-repair':
                if report or build or wiring:
                    raise ValueError('claim-visual-repair uses the current archived evidence for --scope')
                result = claim_repair(root, scope, task)
            else:
                inspect = next_step if args.kind == 'next' else summarize
                result = inspect(root, scope, report, args.wiring_contract, build)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, json_bytes(result))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'stage1_acceptance BLOCKED: {exc}', file=sys.stderr)
        return 2
    print(json_bytes(result).decode('utf-8'), end='')
    return 0 if result['status'] == 'PASS' or (
        args.kind == 'next' and result.get('execution_admission') == 'ACTION_AVAILABLE') else 2


def record_nonvisual_repair(root, destination, task, stage):
    from lib.ios_ui_delivery_gate import _project_file
    from lib.ios_ui_dispatch import checked_artifact
    from lib.root_repair import claim_root

    evidence = _project_file(root, task['evidence']['path'])
    if destination == evidence:
        raise ValueError('--out must not overwrite failure evidence')
    recorded = json.loads(checked_artifact(evidence, task['basis_sha256']))
    if ('pairs' in recorded and 'scope_sha256' in recorded) or recorded.get('status') not in {'FAIL', 'INCOMPLETE'}:
        raise ValueError('visual repairs require the approved scope, and other repairs require original failed evidence')
    return claim_root(root, task['cause'], task['basis_sha256'], {
        'evidence': task['evidence'], 'recheck': task['recheck'],
        **{key: recorded[key] for key in ('source_sha256', 'hap_sha256') if key in recorded},
    }, stage, legacy_task_ids=task.get('legacy_task_ids'))


if __name__ == '__main__':
    raise SystemExit(main())
