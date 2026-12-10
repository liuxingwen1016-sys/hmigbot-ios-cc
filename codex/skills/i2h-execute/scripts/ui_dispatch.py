#!/usr/bin/env python3
"""Prepare and archive iOS UI converter attempts."""
import argparse
import sys
from pathlib import Path

from lib.ios_ui_dispatch import (
    apply_artwork, apply_glass_button_style, apply_native_controls, apply_tab_tint, check_required_inputs, complete, json_bytes, prepare,
    recovery_review, reuse_metadata,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prepare_cli = commands.add_parser('prepare')
    check_cli = commands.add_parser('check-inputs', help='verify dispatch inputs without creating an attempt')
    complete_cli = commands.add_parser('complete')
    artwork_cli = commands.add_parser('apply-artwork', help='copy approved reusable artwork for one prepared unit')
    tint_cli = commands.add_parser('apply-tab-tint', help='write approved light and dark floating tab tint resources')
    glass_cli = commands.add_parser('apply-glass-button-style', help='install the shared native glass button modifier')
    native_cli = commands.add_parser('apply-native-controls', help='materialize independent source-bound native controls')
    native_cli.add_argument('--node-id', action='append', help='generate only these approved nodes (repeatable)')
    reuse_cli = commands.add_parser('reuse-metadata')
    review_cli = commands.add_parser('recovery-review')
    contract_plan_cli = commands.add_parser('contract-plan', help='bind free target code to approved source expectations')
    contract_plan_cli.add_argument('--dispatch-id', required=True)
    contract_plan_cli.add_argument('--bindings', required=True, help='project-relative target binding JSON')
    contract_run_cli = commands.add_parser('contract-run', help='execute and archive source-bound business tests or real Hvigor build')
    contract_run_cli.add_argument('--contract-plan', required=True, help='issued project-relative plan path')
    contract_run_cli.add_argument('--kind', required=True, choices=('host-unit', 'sdk-fixture', 'app-build', 'native-ui'))
    contract_run_cli.add_argument('--timeout', type=float, default=120)
    contract_run_cli.add_argument('--hap', help='expected entry/build HAP for a real Hvigor build')
    contract_run_cli.add_argument('--handoff', help='existing signed host installation handoff for explicit native UI execution')
    contract_run_cli.add_argument('--hdc', default='hdc')
    contract_run_cli.add_argument('--ui-preview', action='store_true', help='minimum app-build for UI display only; cannot complete design/native review')
    design_task_cli = commands.add_parser('design-task', help='bind a unit UI implementation for model design review')
    design_task_cli.add_argument('--dispatch-id', required=True)
    design_task_cli.add_argument('--target-file', action='append', default=[], help='actual shared UI dependency; repeatable project-relative file')
    design_review_cli = commands.add_parser('design-review', help='archive source-bound model design findings, separate from native visual evidence')
    design_review_cli.add_argument('--task', required=True)
    design_review_cli.add_argument('--review', required=True)
    design_status_cli = commands.add_parser('design-status', help='read current per-unit UI design responsibility and freshness')
    contract_assess_cli = commands.add_parser('contract-assess', help='replay executor-owned receipts without changing G0 or Verify')
    contract_assess_cli.add_argument('--contract-plan', required=True)
    for command in (prepare_cli, check_cli, complete_cli, artwork_cli, tint_cli, glass_cli, native_cli, reuse_cli, review_cli,
                    contract_plan_cli, contract_run_cli, contract_assess_cli, design_task_cli, design_review_cli, design_status_cli):
        command.add_argument('--project-root', required=True)
    prepare_cli.add_argument('--unit-id', required=True)
    check_scope = check_cli.add_mutually_exclusive_group(required=True)
    check_scope.add_argument('--unit-id')
    check_scope.add_argument('--all-required', action='store_true',
                             help='check all approved required units and report a compact summary')
    check_cli.add_argument('--resume-pending', action='store_true',
                           help='report an equivalent pending preparation without creating an attempt')
    prepare_cli.add_argument('--attempt', type=int, required=True)
    prepare_cli.add_argument('--no-working-copies', action='store_true')
    for command in (complete_cli, artwork_cli, tint_cli, glass_cli, native_cli, reuse_cli):
        command.add_argument('--dispatch-id', required=True)
    reuse_cli.add_argument('--packet', required=True)
    args = parser.parse_args(argv)
    root = Path(args.project_root).expanduser().resolve()
    try:
        if args.command.startswith('design-'):
            from lib.ui_design_review import task, archive, progress
            if args.command == 'design-task':
                result = task(root, args.dispatch_id, args.target_file)
            elif args.command == 'design-review':
                result = archive(root, args.task, args.review)
            else:
                result = {'status': 'PENDING', 'ui_design': progress(root)}
        elif args.command.startswith('contract-'):
            from lib.contract_conversion import prepare_plan, run, assess
            if args.command == 'contract-plan':
                result = prepare_plan(root, args.dispatch_id, args.bindings)
            elif args.command == 'contract-run':
                result = run(root, args.contract_plan, args.kind, timeout=args.timeout, hap=args.hap,
                             handoff=args.handoff, hdc=args.hdc, ui_preview=args.ui_preview)
            else:
                result = assess(root, args.contract_plan)
        elif args.command == 'prepare':
            result = prepare(root, args.unit_id, args.attempt, no_working_copies=args.no_working_copies)
        elif args.command == 'check-inputs':
            if args.all_required:
                result = check_required_inputs(root, resume_pending=args.resume_pending)
            else:
                result = prepare(root, args.unit_id, 1, check_only=True, resume_pending=args.resume_pending)
        elif args.command == 'complete':
            result = complete(root, args.dispatch_id)
        elif args.command == 'apply-artwork':
            result = apply_artwork(root, args.dispatch_id)
        elif args.command == 'apply-tab-tint':
            result = apply_tab_tint(root, args.dispatch_id)
        elif args.command == 'apply-glass-button-style':
            result = apply_glass_button_style(root, args.dispatch_id)
        elif args.command == 'apply-native-controls':
            result = apply_native_controls(root, args.dispatch_id, node_ids=args.node_id)
        elif args.command == 'recovery-review':
            result = recovery_review(root)
        else:
            result = reuse_metadata(root, args.dispatch_id, args.packet)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'ui_dispatch BLOCKED: {exc}', file=sys.stderr)
        print(json_bytes({'status': 'BLOCKED', 'code': 'dispatch_input_invalid', 'detail': str(exc)}).decode('utf-8'), end='')
        return 2
    print(json_bytes(result).decode('utf-8'), end='')
    return 2 if result['status'] in {'BLOCKED', 'FAIL', 'REPAIR_REQUIRED', 'EVIDENCE_BLOCKED', 'DESIGN_REPAIR_REQUIRED'} else 0


if __name__ == '__main__':
    raise SystemExit(main())
