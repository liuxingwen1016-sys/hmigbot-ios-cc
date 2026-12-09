#!/usr/bin/env python3
"""Derive an Execute inventory from the canonical Plan and explicit Swift proof."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

from lib.ios_inventory_resolution import (
    CANONICAL_INVENTORY, approved_inventory, confined_path, derive_inventory, draft_bytes,
    validate_derived_inventory,
)
from lib.ios_ui_dispatch import atomic_write


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("derive",))
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--proof", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--validate-approved", action="store_true")
    args = parser.parse_args(argv)
    try:
        root = args.project_root.expanduser().resolve()
        baseline, proof, output = [confined_path(root, path) for path in (args.baseline, args.proof, args.out)]
        if baseline != confined_path(root, CANONICAL_INVENTORY):
            raise ValueError("derive requires the current canonical Plan inventory")
        if len({baseline, proof, output}) != 3:
            raise ValueError("the baseline, proof and output must use distinct paths")
        if args.validate_approved:
            validate_derived_inventory(root, approved_inventory(output.read_bytes()), proof_override=proof)
            result = {"status": "PASS", "validation": "replay_validation",
                      "approved_inventory": output.relative_to(root).as_posix()}
        else:
            if output.is_file():
                existing = json.loads(output.read_bytes())
                if not isinstance(existing, dict) or existing.get("status") != "draft":
                    raise ValueError("derive output must be a new file or an existing draft")
            candidate = derive_inventory(root, baseline, baseline.read_bytes(), proof, proof.read_bytes())
            raw = draft_bytes(candidate)
            output.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(output, raw)
            result = {"status": "PASS", "output": output.relative_to(root).as_posix(),
                      "output_sha256": sha256(raw).hexdigest(),
                      "baseline_sha256": candidate["baseline_ancestor_sha256"],
                      "requests_applied": len(candidate["provenance"]["applied_requests"])}
    except (OSError, TypeError, KeyError, ValueError, AttributeError) as exc:
        print(json.dumps({"status": "FAIL" if args.validate_approved else "ERROR", "error": str(exc)}, ensure_ascii=False))
        return 1 if args.validate_approved else 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
