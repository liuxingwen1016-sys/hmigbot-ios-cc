#!/usr/bin/env python3
"""Produce or explicitly approve a CHECK-3 supplement to the approved UI inventory."""
import argparse
import json
from pathlib import Path
import sys

execute = Path(__file__).resolve().parents[2] / 'i2h-execute/scripts'
sys.path.insert(0, str(execute))
from lib.ios_alignment import build_plan, digest, encoded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, required=True)
    parser.add_argument('--scope', required=True)
    parser.add_argument('--intent', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--approve-draft-sha256')
    parser.add_argument('--confirmation-ref')
    args = parser.parse_args()
    try:
        result = build_plan(args.project_root, args.scope, json.loads(args.intent.read_bytes()),
                            include_tab_tint_defaults=True)
        draft_hash = digest(encoded(result))
        if args.approve_draft_sha256 or args.confirmation_ref:
            if draft_hash != args.approve_draft_sha256 or not (args.confirmation_ref or '').strip():
                raise ValueError('approval needs the exact draft SHA-256 and a confirmation reference')
            result.update(status='approved', approval={'draft_sha256': draft_hash,
                                                       'confirmation_ref': args.confirmation_ref})
        with args.out.open('xb') as stream:
            stream.write(encoded(result))
        print(json.dumps({'status': result['status'], 'sha256': digest(encoded(result)),
                          'obligations': len(result['tasks']), 'approved_pairs': result['approved_pair_count']}))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f'CHECK-3 alignment BLOCKED: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
