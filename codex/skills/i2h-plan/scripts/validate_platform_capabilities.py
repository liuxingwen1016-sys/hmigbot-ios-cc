#!/usr/bin/env python3
"""Discover, validate or verify the platform-capability plan for an iOS source."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def _load_contract(root: Path):
    scripts = Path(__file__).resolve().parent
    for helpers in (root / ".migbot/bin/scripts/pipeline", scripts.parents[2] / "bin/scripts/pipeline",
                    scripts.parents[3] / ".migbot/bin/scripts/pipeline"):
        if (helpers / "platform_capability_plan.py").is_file():
            sys.path.insert(0, str(helpers))
            break
    else:
        raise ValueError("platform-capability plan helper is missing")
    import platform_capability_plan

    return platform_capability_plan


def validate_draft(root: Path) -> dict:
    root = root.resolve()
    contract = _load_contract(root)
    scripts = str(Path(__file__).resolve().parent)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from acceptance_plan import current_requirements

    active = {name for name, row in current_requirements(root).items() if row["status"] == "active"}
    return contract.load(root, require_approved=False, active_requirement_ids=active)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("discover", "validate", "verify"))
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    root = args.project_root.resolve()
    try:
        if args.command == "validate":
            result = validate_draft(root)
        else:
            contract = _load_contract(root)
            result = contract.discover(root) if args.command == "discover" else contract.load(root)
    except (OSError, TypeError, ValueError) as exc:
        parser.exit(2, f"platform-capability plan invalid: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
