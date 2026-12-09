#!/usr/bin/env python3
"""Check that Execute's canonical resource inputs belong to the approved Spec."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from lib.ios_inventory_resolution import confined_path, is_sha256
from lib.ios_stage1_scope import load_inventory


SPEC_RECEIPT = "spec/.i2h/target-input.json"
SPEC_INVENTORY = "spec/.i2h/resources-inventory.json"
INDEX_ROOT = "spec/baseline/res-index"
INDEX_FIELDS = {
    "values.json": ("resources", list),
    "drawables.json": ("resources", dict),
    "usage.json": ("resources", dict),
    "design-tokens.json": ("tokens", list),
    "handoff.json": ("unresolved", list),
}


def read_object(root: Path, relative: str) -> dict:
    try:
        data = json.loads(confined_path(root, relative).read_bytes())
    except (OSError, ValueError, RuntimeError) as error:
        raise ValueError(f"unable to read {relative}: {error}") from error
    if not isinstance(data, dict):
        raise ValueError(f"{relative} must be a JSON object")
    return data


def check(root: Path) -> dict:
    receipt = read_object(root, SPEC_RECEIPT)
    expected = receipt.get("target_input_sha256")
    if not is_sha256(expected):
        raise ValueError(f"{SPEC_RECEIPT} has no valid target_input_sha256")

    approval_path, approval = load_inventory(root, None)
    if approval.get("target_input_sha256") != expected:
        raise ValueError(f"approved UI inventory {approval_path.relative_to(root)} belongs to a different Spec input")

    spec = read_object(root, SPEC_INVENTORY)
    if spec.get("target_input_sha256") != expected or not isinstance(spec.get("resources"), dict):
        raise ValueError(f"{SPEC_INVENTORY} has invalid resources or belongs to a different Spec input")

    checked = []
    for name, (field, kind) in INDEX_FIELDS.items():
        relative = f"{INDEX_ROOT}/{name}"
        index = read_object(root, relative)
        if index.get("target_input_sha256") != expected:
            raise ValueError(f"{relative} belongs to a different Spec input")
        schema = index.get("schema_version")
        if type(schema) is not int or schema != 1 or not isinstance(index.get(field), kind):
            raise ValueError(f"{relative} requires schema_version 1 and a {kind.__name__} field {field}")
        checked.append(relative)

    return {"status": "PASS", "target_input_sha256": expected, "approval": approval_path.relative_to(root).as_posix(),
            "spec_inventory": SPEC_INVENTORY, "resource_indexes": checked}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        result = check(args.project_root.resolve(strict=True))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as error:
        print(json.dumps({"status": "BLOCKED", "reason": str(error)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
