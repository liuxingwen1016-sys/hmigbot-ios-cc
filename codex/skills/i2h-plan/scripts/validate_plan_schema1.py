"""Check persisted Plan outputs against the source and the native Plan producers."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from acceptance_plan import DEFAULT_PLAN, current_requirements, validate_sealed_plan
from generate_execute_coverage import build
from lint_plan_coverage import PlanCoverageLinter

REQUIREMENTS_INDEX = "spec/.i2h/requirements-index.json"
PLAN_COVERAGE = "spec/.i2h/plan-coverage.json"


def _read_object(path: Path, label: str, errors: list[str]) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        errors.append(f"{label}_missing")
        return None
    except (OSError, ValueError):
        errors.append(f"{label}_invalid_json")
        return None
    if not isinstance(value, dict):
        errors.append(f"{label}_not_object")
        return None
    return value


def _read_rows(payload: dict, label: str, field: str, identity: str, errors: list[str]) -> dict[str, dict]:
    if type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
        errors.append(f"{label}_schema_version")
    rows = payload.get(field)
    if not isinstance(rows, list):
        errors.append(f"{label}_{field}_not_list")
        return {}
    indexed = {}
    for row in rows:
        if not isinstance(row, dict):
            errors.append(f"{label}_row_not_object")
            continue
        name = row.get(identity)
        if not isinstance(name, str) or not name:
            errors.append(f"{label}_{identity}_invalid")
            continue
        if name in indexed:
            prefix = "plan_coverage_duplicate_packet" if identity == "packet_id" else "requirements_index_duplicate"
            errors.append(f"{prefix}_{name}")
        indexed[name] = row
    return indexed


def _check_coverage(
    expected_packets: dict[str, dict], packets: dict[str, dict], errors: list[str],
) -> None:
    for name, row in packets.items():
        if name not in expected_packets:
            errors.append(f"plan_coverage_unknown_packet_{name}")
            continue
        expected = expected_packets[name]
        prefix = f"plan_coverage_packet_{name}"
        for field in ("feature_id", "source_file", "files"):
            if row.get(field) != expected[field]:
                errors.append(f"{prefix}_wrong_{field}")
        identities = row.get("requirement_ids")
        if not isinstance(identities, list):
            errors.append(f"{prefix}_requirement_ids_not_list")
        elif not all(isinstance(name, str) for name in identities):
            errors.append(f"{prefix}_requirement_id_not_string")
        elif sorted(identities) != sorted(expected["requirement_ids"]):
            errors.append(f"{prefix}_wrong_requirements")
        stored = row.get("requirement_digests")
        if not isinstance(stored, dict):
            errors.append(f"{prefix}_requirement_digests_not_dict")
            continue
        expected_digests = expected["requirement_digests"]
        for requirement, digest in expected_digests.items():
            if requirement not in stored:
                errors.append(f"{prefix}_missing_digest_{requirement}")
            elif stored[requirement] != digest:
                errors.append(f"{prefix}_stale_digest_{requirement}")
        if stored.keys() - expected_digests.keys():
            errors.append(f"{prefix}_unexpected_digests")


def validate_plan_outputs(root: Path) -> dict[str, Any]:
    """Recompute requirements and packets, then validate the sealed acceptance plan."""
    errors: list[str] = []
    result: dict[str, Any] = {"complete": False, "errors": errors, "warnings": []}
    index = _read_object(root / REQUIREMENTS_INDEX, "requirements_index", errors)
    coverage = _read_object(root / PLAN_COVERAGE, "plan_coverage", errors)
    plan = _read_object(root / DEFAULT_PLAN, "acceptance_plan", errors)
    if index is None or coverage is None:
        return result
    try:
        expected_index, expected_coverage = build(root)
        requirements = current_requirements(root)
    except (OSError, ValueError) as exc:
        errors.append(f"source_build_failed: {exc}")
        return result

    actual = _read_rows(index, "requirements_index", "requirements", "requirement_id", errors)
    expected = {row["requirement_id"]: row for row in expected_index["requirements"]}
    if missing := expected.keys() - actual.keys():
        errors.append("requirements_index_incomplete")
        result["missing_requirements"] = sorted(missing)
    labels = {"digest": "stale_digest", "source_file": "wrong_source",
              "statement": "wrong_statement", "feature_id": "wrong_feature", "status": "wrong_status"}
    for name, row in actual.items():
        if name not in expected:
            errors.append(f"requirements_index_unknown_{name}")
            continue
        for field, label in labels.items():
            if row.get(field) != expected[name][field]:
                errors.append(f"requirements_index_{label}_{name}")

    actual_packets = _read_rows(coverage, "plan_coverage", "packets", "packet_id", errors)
    expected_packets = {row["packet_id"]: row for row in expected_coverage["packets"]}
    if missing := expected_packets.keys() - actual_packets.keys():
        errors.append("plan_coverage_incomplete_packets")
        result["missing_packets"] = sorted(missing)
    _check_coverage(expected_packets, actual_packets, errors)

    if plan is None:
        return result
    version = plan.get("schema_version")
    if "acceptance_criteria" in plan and "criteria" not in plan:
        errors.append("acceptance_plan_wrong_field_name")
    elif type(version) is not int or version not in (1, 2, 3):
        errors.append("acceptance_plan_schema_version")
    elif not isinstance(plan.get("criteria"), list):
        errors.append("acceptance_plan_criteria_not_list")
    else:
        try:
            validate_sealed_plan(plan, requirements)
        except (ValueError, KeyError, TypeError) as exc:
            errors.append("acceptance_plan_seal_mismatch")
            result["acceptance_plan_diagnostic"] = str(exc)
    if not errors:
        try:
            rows = PlanCoverageLinter(str(root)).wiring_coverage()
        except (OSError, ValueError) as exc:
            errors.append(f"plan_wiring_coverage_invalid: {exc}")
        else:
            result["wiring_coverage"] = [
                {"name": row.name, "status": ("PASS" if row.passed else "FAIL") if row.evaluated else "NOT_ASSESSED",
                 "matched": row.actual, "total": row.total, "errors": row.errors}
                for row in rows
            ]
            if any(not row.passed for row in rows):
                errors.append("plan_wiring_coverage_failed")

    result["complete"] = not errors
    return result
