#!/usr/bin/env python3
"""Deterministic completion and resume contract for iOS-to-HarmonyOS i2h-run.

The i2h-run entry orchestrates the stages. This module supplies
one deterministic preflight: canonical indexed-v1 paths win, known legacy
paths are accepted explicitly, marker hashes are checked, and schema-2 UI
Delivery must be approved before execute can resume.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
from importlib import import_module
import json
import re
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _SCRIPT_DIR.parents[3]
# Isolated Python does not add the script directory to sys.path.
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
# ``migbot-install.py`` copies shared helpers into the project-local
# ``.migbot/bin`` tree, while source-tree tests import them from ``migbot``.
# Keep both layouts importable so the command works after a real install as
# well as from a checkout.  The current working directory is included for a
# plugin-managed script invoked against a separate project via ``--project-root``.
_PIPELINE_DIRS = (
    Path.cwd() / ".migbot/bin/scripts/pipeline",
    _PROJECT_ROOT / ".migbot/bin/scripts/pipeline",
    _PROJECT_ROOT / "migbot/bin/scripts/pipeline",
    _SCRIPT_DIR.parents[2] / "bin/scripts/pipeline",
)
for _pipeline_dir in _PIPELINE_DIRS:
    if _pipeline_dir.is_dir() and str(_pipeline_dir) not in sys.path:
        sys.path.insert(0, str(_pipeline_dir))

from interruption_diagnostics import (capture_exception, diagnose, emit, guard_cli, DiagnosticArgumentParser)
_CLI_ROOT = Path.cwd()

from marker_contract import (  # type: ignore[import-not-found]
    component_selection,
    STAGE_PATH_ALIASES,
    file_sha256,
    normalize_hash,
    read_marker,
    resolve_stage,
    stage_status,
)
import ui_state_ownership  # type: ignore[import-not-found]
import ui_delivery  # type: ignore[import-not-found]
from acceptance_plan import (
    BEHAVIOR_REPORT, DEFAULT_PLAN, BehaviorReplayMismatch, configured_scenario_scope, current_requirements,
    replay_behavior, require_scenario_scope, validate_sealed_plan, scenario_scope_protection,
)
from validate_plan_schema1 import validate_plan_outputs

PLATFORM_CAPABILITY_PLAN = Path("spec/baseline/plans/platform-capabilities.json")
STAGES = ("i2h-spec", "i2h-plan", "i2h-execute", "i2h-verify", "i2h-retrospect")
VERIFY_CHECKS = tuple(f"CHECK-{index}" for index in range(1, 6))
_CHECK_ROW = re.compile(r"^(CHECK-[1-5])(?:\s|$)")
_CHECK_RESULT = re.compile(
    r"^(?:PASS|FAIL(?:-VISUAL|-FUNCTIONAL)?|PARTIAL|DEFERRED|SKIP|WARN|ERROR|BLOCKED|NOT_RUN|UNVERIFIED)$"
)
_FULL_VERIFY_MODE = re.compile(r"^[ \t]*(?:-[ \t]+)?mode:[ \t]*(?:full|`full`)[ \t]*\r?$", re.I | re.M)

# Plan owns these two handoff documents and may append decisions or normalize
# the feature index after i2h-spec has written its marker.  Their mutation is
# safe to acknowledge only after the content-addressed i2h-plan marker and
# schema-2 delivery have both passed.  Any other spec artifact mutation keeps
# the fail-closed i2h-spec resume behavior.
_PLAN_HANDOFF_ARTIFACTS = frozenset({
    "spec/baseline/feature-index.md",
    "spec/decision-ledger.md",
})


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def target_input_hash(root: Path) -> str | None:
    for rel in ("spec/.i2h/target-input.json", "spec/.i2h/resources-inventory.json"):
        value = _read_json(root / rel)
        if value and isinstance(value.get("target_input_sha256"), str):
            return normalize_hash(value["target_input_sha256"])
    return None


def _delivery_candidates(root: Path) -> tuple[Path, ...]:
    return (
        root / "spec/baseline/ui-delivery-approved.json",
        root / "spec/baseline/plans/stage1-ui-delivery.json",
        root / "spec/baseline/plans/ui-delivery-approved.json",
    )


def _delivery_path(root: Path) -> Path | None:
    return next((candidate for candidate in _delivery_candidates(root) if candidate.is_file()), None)


def _ownership_receipt(root: Path, inventory: dict[str, Any] | None) -> dict[str, Any]:
    """Check the execute-time ownership receipt without hiding a pending step.

    The first $i2h-run preflight can legitimately arrive before execute has
    materialized the receipt.  That state is incomplete but has no hard error,
    so the command can write the receipt and rerun the checker.  Once a receipt
    exists, it must be a PASS and must still describe the current inventory.
    """
    path = root / "spec/execution/ui-state-ownership.json"
    result: dict[str, Any] = {
        "complete": False,
        "path": path.relative_to(root).as_posix(),
        "status": "PENDING",
        "errors": [],
        "warnings": [],
    }
    if not path.is_file():
        result["warnings"].append("ownership_receipt_missing")
        return result
    receipt = _read_json(path)
    if receipt is None:
        result["errors"].append("ownership_receipt_invalid_json")
        return result
    result["receipt"] = receipt
    result["status"] = receipt.get("status")
    if receipt.get("status") != "PASS":
        result["errors"].append("ownership_receipt_not_pass")
    if inventory is not None:
        try:
            expected = ui_state_ownership.review(root, inventory)
        except (TypeError, ValueError, KeyError) as exc:
            result["errors"].append("ownership_receipt_review_error")
            result["review_error"] = str(exc)
        else:
            # Compare the deterministic fields only; a caller may add
            # producer/timestamp metadata without making the receipt stale.
            for key in ("status", "errors", "owners"):
                if receipt.get(key) != expected.get(key):
                    result["errors"].append("ownership_receipt_stale")
                    break
    result["complete"] = not result["errors"] and result["status"] == "PASS"
    return result


def _validate_marker_artifacts(root: Path, stage: str, marker: dict[str, Any]) -> list[str]:
    """Require each resumable stage marker to bind its gate artifact."""
    if stage in {'i2h-spec', 'i2h-plan'}:
        sys.path.insert(0, str(_SCRIPT_DIR.parents[1] / 'i2h-spec/scripts'))
    payload = None
    paths = marker.get("paths", []) if isinstance(marker, dict) else []
    if paths:
        payload = read_marker(root / str(paths[0]))
    artifacts = payload.get("artifacts", []) if isinstance(payload, dict) else []
    names = {str(item.get("path")) for item in artifacts if isinstance(item, dict)}
    if stage == "i2h-spec":
        if not names.intersection({"spec/.i2h/resources-inventory.json", "spec/.i2h/target-input.json"}):
            return ["marker_required_spec_evidence_missing"]
        authoring = "spec/.i2h/spec-authoring.json"
        if ((root / authoring).exists() or (root / authoring).is_symlink()) and authoring not in names:
            return ["marker_required_spec_authoring_missing"]
        try:
            from ios_bundle_identity import POLICY, STATE, config, load, reference
            authored = _read_json(root / authoring) or {}
            if config(root).get('bundle_identity_policy') == POLICY or authored.get('bundle_identity'):
                if STATE not in names:
                    return ['marker_required_bundle_identity_missing']
                identity = load(root)
                evidence = _read_json(root / 'spec/.i2h/resources-inventory.json') or {}
                if Path(str(evidence.get('project_root', ''))).resolve() != Path(identity['source_root']):
                    raise ValueError('Spec identity source differs from native inventory')
                if authored and authored.get('bundle_identity') != reference(root):
                    raise ValueError('Spec authoring lost the source-first identity binding')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            marker['bundle_identity_diagnostic'] = str(exc)
            return ['marker_bundle_identity_invalid']
    elif stage == "i2h-plan":
        errors = []
        selected = _delivery_path(root)
        if selected is None or selected.relative_to(root).as_posix() not in names:
            errors.append("marker_required_delivery_missing")
        try:
            from ios_bundle_identity import POLICY, config, reference, validate_binding
            delivery = _read_json(selected) if selected else None
            if config(root).get('bundle_identity_policy') == POLICY or (delivery and delivery.get('bundle_identity')):
                if not delivery or delivery.get('bundle_identity') != reference(root):
                    raise ValueError('Plan marker needs the current source-first identity binding')
                validate_binding(root, delivery)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            marker['bundle_identity_diagnostic'] = str(exc)
            errors.append('marker_bundle_identity_invalid')
        try:
            marker['scope_protection'] = scenario_scope_protection(root)
            expected_scenarios = configured_scenario_scope(root)
            if expected_scenarios is not None:
                if DEFAULT_PLAN not in names:
                    errors.append("marker_required_acceptance_plan_missing")
                elif (acceptance := _read_json(root / DEFAULT_PLAN)) is None:
                    errors.append("behavior_scope_plan_invalid")
                else:
                    require_scenario_scope(acceptance, expected_scenarios)
                    validate_sealed_plan(acceptance, current_requirements(root))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            marker["behavior_scope_diagnostic"] = str(exc)
            errors.append("approved_behavior_scope_invalid")
        if (root / PLATFORM_CAPABILITY_PLAN).exists() or (root / PLATFORM_CAPABILITY_PLAN).is_symlink():
            try:
                from platform_capability_plan import load as load_platform_plan

                plan = load_platform_plan(root, require_approved=True)
            except (OSError, ValueError, ImportError) as exc:
                marker["platform_capability_diagnostic"] = str(exc)
                errors.append("platform_capability_plan_invalid")
            else:
                marker["platform_capability_plan"] = {
                    "sha256": plan["sha256"],
                    "selection": [(row["kind"], row["mode"]) for row in plan["capabilities"]],
                }
        if errors:
            return errors
    elif stage == "i2h-execute":
        if not any(name.endswith("migration-report.md") for name in names):
            return ["marker_required_migration_report_missing"]
    if stage in STAGES[:3]:
        marker["artifact_set_sha256"] = payload["content_sha256"]
    return []


def _execute_gate_receipt(
    root: Path,
    artifacts: set[str],
    kind: str,
    *,
    required: bool = False,
    expected_ui_units: int | None = None,
    expected_ui_inventory_sha256: str | None = None,
    expected_platform_plan: dict | None = None,
) -> dict[str, Any]:
    """Check the decision recorded by a content-addressed Execute gate."""
    diagnostic = f"{kind.replace('-', '_')}_gate"
    canonical = f"spec/execution/{kind}-gate.json"
    legacy = f"spec/execute/{kind}-gate.json"
    bindings = artifacts & {canonical, legacy}
    relative = next(iter(bindings)) if len(bindings) == 1 else canonical
    path = root / relative
    result: dict[str, Any] = {
        "complete": False, "path": relative, "status": "INVALID", "errors": [],
    }
    if len(bindings) > 1:
        result["errors"].append(f"{diagnostic}_binding_ambiguous")
        return result
    if not path.is_file():
        if not required and not bindings and not path.exists() and not path.is_symlink():
            result.update(complete=True, status="NOT_REQUIRED")
        else:
            result["status"] = "MISSING"
            result["errors"].append(f"{diagnostic}_missing")
        return result
    if not bindings:
        result["status"] = "UNBOUND"
        result["errors"].append(f"{diagnostic}_unbound")
        return result
    receipt = _read_json(path)
    if receipt is None:
        result["errors"].append(f"{diagnostic}_invalid_json")
        return result
    ui_obligation = kind == "ui-obligation"
    rows = receipt.get("errors" if ui_obligation else "findings")
    status = receipt.get("status")
    allowed_statuses = {"PASS", "FAIL", "PARTIAL", "BLOCKED"}
    if expected_platform_plan is not None:
        allowed_statuses.add("NOT_REQUIRED")
    if (
        type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 1
        or not isinstance(status, str) or status not in allowed_statuses
        or not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows)
        or (ui_obligation and receipt.get("gate") != "i2h-execute.ui-obligations")
        or (not ui_obligation and status == "PASS" and (
            not rows or any(not isinstance(row.get("capability"), str) or not row["capability"] for row in rows)
        ))
    ):
        result["errors"].append(f"{diagnostic}_invalid_receipt")
        return result
    result["status"] = status
    if expected_platform_plan is not None:
        if receipt.get("capability_plan_sha256") != expected_platform_plan["sha256"]:
            result["errors"].append("capability_gate_plan_digest_mismatch")
        actual = [(row.get("capability"), row.get("mode")) for row in rows]
        expected = expected_platform_plan["selection"]
        if (len(actual) != len(expected) or any(
                not isinstance(kind, str) or not isinstance(mode, str) for kind, mode in actual
            ) or set(actual) != set(expected)):
            result["errors"].append("capability_gate_selection_mismatch")
        if status == "NOT_REQUIRED":
            if actual or expected:
                result["errors"].append("capability_gate_status_conflict")
            result["complete"] = not result["errors"]
            return result
    findings = rows if ui_obligation else [row for row in rows if row.get("status") != "PASS"]
    if status != "PASS":
        result["errors"].append(f"{diagnostic}_not_pass")
    elif findings:
        result["errors"].append(f"{diagnostic}_status_conflict")
    if ui_obligation and status == "PASS" and expected_ui_units is not None and (
        type(receipt.get("checked_units")) is not int or receipt["checked_units"] != expected_ui_units
    ):
        result["errors"].append(f"{diagnostic}_scope_mismatch")
    if expected_ui_inventory_sha256 is not None and receipt.get("inventory_sha256") != expected_ui_inventory_sha256:
        result["errors"].append(f"{diagnostic}_inventory_stale")
    if findings:
        result["failure_findings"] = [
            {key: row[key] for key in ("code", "unit_id", "capability", "status", "missing_checks") if key in row}
            for row in findings
        ]
    result["complete"] = not result["errors"]
    return result


def _source_spec_context(root: Path) -> dict[str, Any] | None:
    """Only a current, canonical, explicitly typed Spec marker admits conversion."""
    marker = stage_status(root, "i2h-spec", target_input_hash(root), allow_legacy=False)
    if marker.get("valid") and marker.get("source_conversion_ready") is True:
        return marker
    return None


def validate_delivery(root: Path, input_hash: str | None, *, require_runtime_plan: bool = False) -> dict[str, Any]:
    """Validate the approved schema-2 inventory used by i2h-execute."""
    path = _delivery_path(root)
    result: dict[str, Any] = {
        "complete": False,
        "path": path.relative_to(root).as_posix() if path else None,
        "errors": [],
        "warnings": [],
    }
    if path is None:
        result["errors"].append("schema2_delivery_missing")
        return result
    data = _read_json(path)
    if data is None:
        result["errors"].append("schema2_delivery_invalid_json")
        return result
    result["inventory"] = data
    if data.get("schema_version") != 2:
        result["errors"].append("schema2_delivery_version")
    if data.get("status") != "approved":
        result["errors"].append("schema2_delivery_not_approved")
    delivery_hash = normalize_hash(data.get("target_input_sha256"))
    if not delivery_hash:
        result["errors"].append("schema2_delivery_input_hash_missing")
    elif input_hash and delivery_hash != input_hash:
        result["errors"].append("schema2_delivery_input_hash")
    units = data.get("units")
    if not isinstance(units, list) or not units:
        result["errors"].append("schema2_delivery_units")
    else:
        seen_ids: set[str] = set()
        # `state_id` is local to the page that owns it.  A full-ui inventory
        # legitimately uses `default/content` for every page.  Keep the
        # global fallback for hand-authored units that omit page_id so malformed
        # minimal inventories still fail closed.
        seen_content: dict[tuple[str, str], str] = {}
        for unit in units:
            if not isinstance(unit, dict):
                result["errors"].append("schema2_delivery_unit_invalid")
                continue
            unit_id = str(unit.get("unit_id", ""))
            if not unit_id or unit_id in seen_ids:
                result["errors"].append("schema2_delivery_unit_id")
            seen_ids.add(unit_id)
            output = unit.get("output")
            if not isinstance(output, dict) or not output.get("file"):
                result["errors"].append("schema2_delivery_output")
            states = unit.get("required_states")
            if not isinstance(states, list) or not states:
                result["errors"].append("schema2_delivery_states")
            for state in states if isinstance(states, list) else []:
                if not isinstance(state, dict) or not state.get("state_id"):
                    result["errors"].append("schema2_delivery_state_invalid")
                    continue
                if state.get("responsibility", "content") == "content":
                    key = (str(unit.get("page_id") or "__global__"), str(state["state_id"]))
                    previous = seen_content.get(key)
                    if previous and previous != unit_id:
                        result["errors"].append("schema2_delivery_duplicate_content")
                    seen_content[key] = unit_id
    # The inventory's duplicate checks are intentionally repeated by the
    # ownership checker used by i2h-execute.  Calling it here makes the
    # preflight and execute consume the same deterministic contract, while
    # retaining its structured diagnostics in the status JSON.
    try:
        ownership = ui_state_ownership.review(root, data)
    except (TypeError, ValueError, KeyError) as exc:
        result["errors"].append("schema2_delivery_ownership_error")
        result["ownership_error"] = str(exc)
        result.setdefault("failure_details", []).append(capture_exception(exc))
    else:
        result["ownership"] = ownership
        if ownership.get("status") != "PASS":
            result["errors"].append("schema2_delivery_ownership")
    try:
        contract = ui_delivery.validate(root, data, existing_approval=True)
    except (TypeError, ValueError, KeyError) as exc:
        result["errors"].append("schema2_delivery_contract_error")
        result["contract_error"] = str(exc)
        result.setdefault("failure_details", []).append(capture_exception(exc))
    else:
        result["contract"] = contract.get("validation", {})
        if contract.get("status") != "validated":
            result["errors"].append("schema2_delivery_contract")
    verification_states = data.get("verification_states")
    verification_count = 0
    if isinstance(verification_states, list):
        verification_count = sum(isinstance(state, dict) and bool(state) for state in verification_states)
    preview_only_units = []
    for unit in units if isinstance(units, list) else []:
        if not isinstance(unit, dict) or unit.get("required") is False:
            continue
        states = unit.get("required_states")
        if not isinstance(states, list) or not any(
            isinstance(state, dict) and state.get("arrival_mode") in {"formal", "behavior"}
            for state in states
        ):
            preview_only_units.append(str(unit.get("unit_id", "")))
    result["runtime_scope"] = {
        "verification_state_count": verification_count,
        "preview_only_units": preview_only_units,
    }
    if require_runtime_plan and not verification_count:
        result["errors"].append("runtime_verification_states_missing")
    if require_runtime_plan and isinstance(verification_states, list) and verification_states and isinstance(units, list):
        gaps = ui_delivery.visual_binding_gaps(units, verification_states)
        for key, rows in gaps.items():
            if rows:
                result["runtime_scope"][key] = rows
                result["errors"].append(key)
    if require_runtime_plan and preview_only_units:
        result["errors"].append("required_units_without_runtime_arrival")
    if require_runtime_plan:
        incomplete_host_units = list(dict.fromkeys(
            str(row["unit_id"]) for row in result.get("contract", {}).get("errors", [])
            if row["code"] in ui_delivery.HOST_SLOT_INCOMPLETE_CODES
        ))
        if incomplete_host_units:
            result["errors"].append("required_host_slots_missing")
            result["runtime_scope"]["missing_host_slots"] = incomplete_host_units
    result["complete"] = not result["errors"]
    source = _source_spec_context(root)
    if source is not None:
        # Keep the original runtime-plan decision and errors intact. Only the
        # named missing-runtime evidence may be deferred for source conversion;
        # malformed pair bindings, host slots and every source/ownership error
        # remain conversion blockers.
        conversion_errors = [error for error in result["errors"] if error not in {
            "runtime_verification_states_missing", "required_units_without_runtime_arrival",
            "missing_visual_states",
        }]
        try:
            from source_authoritative_handoff import validate_inventory

            validate_inventory(root, data)
        except (OSError, ValueError, ImportError, KeyError, TypeError) as exc:
            conversion_errors.append("source_handoff_inventory_invalid")
            result["source_handoff_diagnostic"] = str(exc)
            result.setdefault("failure_details", []).append(capture_exception(exc))
        result.update({
            "validation_scope": "source_conversion",
            "source_authoritative_handoff": source["source_authoritative_handoff"],
            "source_authoritative_pending": source["source_authoritative_pending"],
            "source_conversion_ready": not conversion_errors,
            "conversion_admission": {"complete": not conversion_errors, "errors": conversion_errors},
            "runtime_acceptance_complete": False,
            "runtime_acceptance": {"complete": False, "errors": list(result["errors"]),
                                   "runtime_scope": result["runtime_scope"]},
        })
    return result


def validate_immersive_gate(root: Path, inventory: dict[str, Any] | None, *,
                            inventory_sha256: str | None = None) -> dict[str, Any]:
    """Require a fresh L1/L2/L3 receipt when source evidence demands it."""
    units = inventory.get("units", []) if isinstance(inventory, dict) else []
    required = [
        str(unit.get("unit_id"))
        for unit in units
        if isinstance(unit, dict) and unit.get("needs_immersive_safearea") is True
    ]
    path = root / "spec/execution/immersive-safearea-gate.json"
    result: dict[str, Any] = {
        "complete": not required,
        "required_units": required,
        "path": path.relative_to(root).as_posix(),
        "errors": [],
        "warnings": [],
    }
    if not required:
        result["status"] = "NOT_REQUIRED"
        return result
    if not path.is_file():
        result["status"] = "MISSING"
        result["errors"].append("immersive_safearea_gate_missing")
        result["complete"] = False
        return result
    receipt = _read_json(path)
    if receipt is None:
        result["status"] = "INVALID"
        result["errors"].append("immersive_safearea_gate_invalid_json")
        return result
    result["receipt"] = receipt
    result["status"] = receipt.get("status")
    if receipt.get("status") != "PASS":
        result["errors"].append("immersive_safearea_gate_not_pass")
    receipt_units = sorted(str(item) for item in receipt.get("required_units", []))
    if receipt_units != sorted(required):
        result["errors"].append("immersive_safearea_gate_scope_stale")
    layers = receipt.get("layers")
    if not isinstance(layers, dict) or any(not isinstance(layers.get(layer), dict) or layers[layer].get("ok") is not True for layer in ("L1", "L2", "L3")):
        result["errors"].append("immersive_safearea_gate_layers_incomplete")
    inventory_path = _delivery_path(root)
    expected_hash = inventory_sha256 or (file_sha256(inventory_path) if inventory_path and inventory_path.is_file() else None)
    if expected_hash and receipt.get("inventory_sha256") != expected_hash:
        result["errors"].append("immersive_safearea_gate_inventory_stale")
    result["complete"] = not result["errors"]
    return result


def _verify_summary(text: str) -> dict[str, str]:
    checks: dict[str, str] = {}
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [cell.strip().strip("*` ").upper() for cell in line.strip().strip("|").split("|")]
        label = _CHECK_ROW.match(cells[0])
        if not label:
            continue
        status = cells[2] if len(cells) >= 3 else ""
        if not _CHECK_RESULT.fullmatch(status):
            status = "INVALID"
        check = label[1]
        checks[check] = status if checks.get(check, status) == status else "CONFLICT"
    return checks


def _execute_script_path() -> None:
    execute = str(Path(__file__).resolve().parents[2] / "i2h-execute/scripts")
    if execute not in sys.path:
        sys.path.insert(0, execute)


def _current_ui_delivery(root: Path, delivery: Path | None) -> dict[str, Any]:
    try:
        root = root.resolve()
        delivery = delivery.resolve() if delivery is not None else None
        _execute_script_path()
        from lib.ios_stage1_scope import gate_from_inventory

        if delivery is None:
            raise ValueError("approved UI delivery is missing")
        gate = gate_from_inventory(root, delivery.relative_to(root).as_posix(), None, None)
    except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
        return {"complete": False, "errors": ["current_ui_delivery_invalid"], "diagnostic": str(exc),
                "failure_detail": capture_exception(exc)}
    findings = gate["failure_findings"]
    result = {"complete": gate["status"] == "PASS", "status": gate["status"],
              "errors": [finding["code"] for finding in findings], "failure_findings": findings}
    missing = {finding["unit_id"] for finding in findings if finding["code"] == "conversion_report_missing"}
    if missing:
        result["dispatch_diagnostic"] = _missing_conversion_inputs(root, delivery, missing)
    # G1 is structural only. An approved verification-state scope also needs
    # the current Stage-1 compile/visual/smoke decision before Execute resumes.
    inventory = _read_json(delivery)
    states = inventory.get("verification_states") if isinstance(inventory, dict) else None
    typed_alternatives = isinstance(inventory, dict) and any(
        unit.get("input_alternatives") for unit in inventory.get("units", []) if isinstance(unit, dict)
    )
    if result["complete"] and ((isinstance(states, list) and states) or typed_alternatives):
        result["structural_status"] = result["status"]
        try:
            from lib.host_verify_handoff import validate as validate_handoff
            from lib.ios_stage1_scope import MAX_REPAIRS
            from lib.ios_stage1_summary import summarize

            handoff = _read_json(root / "spec/verify/host-installation.json")
            if not isinstance(handoff, dict):
                raise ValueError("current host installation is missing or invalid")
            identity = validate_handoff(root, handoff)
            scope_name = handoff["scope"]["path"]
            if not isinstance(scope_name, str) or Path(scope_name).is_absolute():
                raise ValueError("Stage-1 scope must be a project-relative path")
            scope_path = (root / scope_name).resolve(strict=True)
            if not scope_path.is_relative_to(root / "spec"):
                raise ValueError("Stage-1 scope must stay inside project spec")
            stage1 = summarize(root, scope_path)
            complete = stage1.get("status") == "PASS" and stage1.get("stage1_complete") is True
            if complete and stage1.get("hap_sha256") != identity["hap_sha256"]:
                complete = False
                result["errors"].append("current_stage1_installation_mismatch")
                result["stage1_installation"] = {
                    "expected_hap_sha256": identity["hap_sha256"],
                    "observed_hap_sha256": stage1.get("hap_sha256"),
                }
            result["stage1_acceptance"] = {
                key: stage1.get(key) for key in (
                    "status", "stage1_complete", "source_sha256", "scope_sha256",
                    "hap_sha256", "build", "visual", "smoke", "failure_findings",
                )
            }
            result["stage1_acceptance"]["visual_repair_exhausted"] = (
                stage1.get("visual") == "FAIL" and (stage1.get("visual_round") or {}).get("attempt", 0) >= MAX_REPAIRS
            )
            if not complete:
                result["complete"] = False
                result["status"] = "BLOCKED"
                result["errors"].append("current_stage1_not_complete")
                result["failure_findings"] = [*findings, {
                    "code": "current_stage1_not_complete",
                    "detail": "current structural PASS does not complete Stage-1 acceptance",
                    "stage1_findings": stage1.get("failure_findings", []),
                }]
        except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
            result["complete"] = False
            result["status"] = "BLOCKED"
            result["errors"].append("current_stage1_evidence_invalid")
            result["stage1_acceptance"] = {"complete": False, "diagnostic": str(exc)}
    return result


def _missing_conversion_inputs(root: Path, delivery: Path, missing: set[str]) -> dict[str, Any]:
    """Explain whether missing reports can be recovered using current frozen inputs."""
    try:
        from lib.ios_ui_dispatch import check_required_inputs

        dispatch = check_required_inputs(root, unit_ids=missing)
        if dispatch["inventory_sha256"] != file_sha256(delivery):
            raise ValueError("frozen dispatch inputs use a different approved inventory")
        units = dispatch["units"]
        if {unit["unit_id"] for unit in units} != missing:
            raise ValueError("frozen dispatch inputs do not cover every missing report")
    except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
        return {"status": "UNAVAILABLE", "detail": str(exc)}
    return {"status": "CHECKED", "inventory_sha256": dispatch["inventory_sha256"], "units": units}


def _bound_visual(root: Path, lines: list[str], *, timing: dict | None = None,
                  require_pass: bool = True) -> dict[str, Any]:
    # Load the same Stage 1 verifier from the selected checkout or installation.
    _execute_script_path()
    from lib.ios_stage1_summary import read_visual
    from lib.ios_stage1_visual_gate import visual_passed
    from lib.ios_ui_delivery_gate import _project_file

    def binding(label: str) -> str:
        prefix = label + ": "
        values = [line[len(prefix):].strip() for line in lines if line.startswith(prefix)]
        if len(values) != 1 or not values[0]:
            raise ValueError(f"verify report requires one {label} binding")
        return values[0]

    scope = _project_file(root, binding("visual-scope"))
    expected = binding("visual-comparison-sha256")
    recheck = None
    if any(line.startswith("visual-failed-recheck-sha256:") for line in lines):
        if require_pass:
            raise ValueError("a failed visual recheck cannot establish CHECK-3 PASS")
        recheck = binding("visual-failed-recheck-sha256")
    details = {} if not require_pass else None
    visual, archive, requires_smoke = read_visual(root, scope.read_bytes(), None, comparison_details=details,
                                                  failed_recheck=recheck)
    if visual is None or visual["report_sha256"] != expected:
        raise ValueError("current visual archive does not match the Verify report")
    if timing is not None:
        from verify_timing_evidence import PROOF_ERRORS, visual_artifacts, visual_counts

        timing["visual"] = observation = visual_counts(visual)
        try:
            passed = {row["pair_id"] for row in visual["pairs"] if row["verdict"] == "PASS"}
            observation["artifacts"] = visual_artifacts(root, archive, expected, passed)
        except PROOF_ERRORS as exc:
            observation["provenance_diagnostic"] = str(exc)
    if not require_pass:
        from verify_timing_evidence import visual_counts

        observation = {**visual_counts(visual), "archive": archive, "report_sha256": expected,
                       "passed_pairs": visual["passed_pairs"], "assessment_complete": visual["assessment_complete"],
                       "same_installation": visual["same_installation"], "requires_smoke": requires_smoke,
                       "scope": {"path": scope.relative_to(root).as_posix(), "sha256": visual["scope_sha256"]},
                       "comparison_report": {"path": f"{archive}/comparison-report.json", "sha256": expected},
                       "unpassed_pairs": [
                           {**row, "comparison_details": details.get(row["pair_id"], [])}
                           for row in visual["pairs"] if row["verdict"] != "PASS"
                       ]}
        identities = {(row["hap_sha256"], row["device_id"]) for row in visual["pairs"]
                      if "hap_sha256" in row and "device_id" in row}
        if visual["same_installation"] and len(identities) == 1:
            observation["hap_sha256"], observation["device"] = next(iter(identities))
        return observation
    if requires_smoke:
        raise ValueError("bound Verify requires fresh comparison evidence for every pair")
    if not visual_passed(visual, requires_smoke):
        raise ValueError(f'visual archive is {visual["status"]}: '
                         f'{visual["passed_pairs"]}/{visual["required_pairs"]} pairs passed')
    pair = visual["pairs"][0]
    return {"archive": archive, "report_sha256": expected, "pairs": visual["required_pairs"],
            "hap_sha256": pair["hap_sha256"], "device": pair["device_id"]}


def _verify_script(name: str):
    scripts = _SCRIPT_DIR.parents[1] / "i2h-verify/scripts"
    original_path = sys.path[:]
    try:
        sys.path.insert(0, str(scripts))
        entry = import_module(name)
        for module in (entry, import_module("check1_runner"), import_module("ios_static_analyzer"),
                       import_module("production_scope"), import_module("verify_json5")):
            if Path(module.__file__).resolve() != scripts / f"{module.__name__}.py":
                raise ImportError(f"Unexpected source for {module.__name__}")
        return entry
    finally:
        sys.path[:] = original_path


def _verify_report(root: Path, require_visual_and_ut: bool, require_behavior: bool = False,
                   require_bound_visual: bool = False, *, require_bound_ut: bool = False,
                   require_static_checks: bool = False, timing: dict | None = None) -> dict[str, Any]:
    required = VERIFY_CHECKS[:2] if require_static_checks else ()
    if require_visual_and_ut:
        required = VERIFY_CHECKS[:4]
    if require_bound_visual and "CHECK-3" not in required:
        required += ("CHECK-3",)
    if require_behavior:
        required += ("CHECK-5",)
    result = {
        "complete": False, "path": None, "errors": [], "warnings": [],
        "required_checks": list(required), "reported_checks": {},
        "unpassed_checks": dict.fromkeys(VERIFY_CHECKS, "NOT_REPORTED"),
    }
    candidates = (root / "spec/verify-report.md", root / "spec/verify/verify-report.md", root / "spec/verify/report.md")
    path = next((candidate for candidate in candidates if candidate.is_file()), None)
    if path is None:
        result["errors"].append("verify_report_missing")
        return result
    result["path"] = path.relative_to(root).as_posix()
    raw = path.read_bytes()
    result["report_sha256"] = sha256(raw).hexdigest()
    text = raw.decode("utf-8", errors="replace")
    if _FULL_VERIFY_MODE.search(text):
        required = VERIFY_CHECKS
        result["required_checks"] = list(required)
        require_bound_visual = require_bound_ut = require_behavior = True
    if "CHECK-1" not in text:
        result["errors"].append("verify_check1_missing")
    if not re.search(r"(?:PASS|DEFERRED|SKIP|PARTIAL)", text, re.I):
        result["errors"].append("verify_status_missing")
    checks = _verify_summary(text)
    result["reported_checks"] = checks
    if timing is not None:
        timing["reported_checks"] = checks
    result["unpassed_checks"] = {
        check: checks.get(check, "NOT_REPORTED") for check in VERIFY_CHECKS if checks.get(check) != "PASS"
    }
    if any(check in result["unpassed_checks"] for check in required):
        result["errors"].append("required_verify_checks_not_passed")
    lines = text.splitlines()
    replay_base_checks = require_bound_visual and require_bound_ut and require_behavior
    static_bound = any(line.lstrip().startswith("static-analysis-sha256:") for line in lines)
    if (replay_base_checks or static_bound) and checks.get("CHECK-1") == "PASS":
        try:
            result["static_evidence"] = _verify_script("check1_runner").replay_check1(root, lines)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError, RuntimeError) as exc:
            result["errors"].append("static_receipt_invalid")
            result["unpassed_checks"]["CHECK-1"] = "UNVERIFIED"
            result["static_diagnostic"] = str(exc)
    host_handoff = root / "spec/verify/host-installation.json"
    host = None
    host_bindings = [line for line in lines if line.startswith("host-installation-sha256:")]
    if host_handoff.is_file() or host_bindings:
        try:
            _execute_script_path()
            from lib.host_verify_handoff import validate
            from lib.ios_ui_delivery_gate import _project_file

            host_handoff = _project_file(root, "spec/verify/host-installation.json")
            if host_bindings != [f"host-installation-sha256: {file_sha256(host_handoff)}"]:
                raise ValueError("Verify report does not bind the current host installation")
            host = validate(root, _read_json(host_handoff))
            result["host_installation"] = host
        except (OSError, ValueError, ImportError, KeyError, TypeError, AttributeError) as exc:
            result["errors"].append("host_installation_invalid")
            result["host_installation_diagnostic"] = str(exc)
    identity_bound = any(line.lstrip().startswith("check2-identity-sha256:") for line in lines)
    if (replay_base_checks or identity_bound) and checks.get("CHECK-2") == "PASS":
        try:
            result["identity_evidence"] = _verify_script("check2_identity").replay_check2(root, lines, host)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError, RuntimeError) as exc:
            result["errors"].append("identity_receipt_invalid")
            result["unpassed_checks"]["CHECK-2"] = "UNVERIFIED"
            result["identity_diagnostic"] = str(exc)
    visual_pass = checks.get("CHECK-3") == "PASS"
    visual_recheck = any(line.startswith("visual-failed-recheck-sha256:") for line in lines)
    visual_bound = visual_recheck or any(
        line.startswith(("visual-scope:", "visual-comparison-sha256:")) for line in lines
    )
    if require_bound_visual and (visual_pass or visual_bound or timing is not None):
        try:
            if visual_recheck and checks.get("CHECK-3") != "FAIL":
                raise ValueError("a failed visual recheck must bind a reported CHECK-3 FAIL")
            visual = _bound_visual(root, lines, timing=timing, require_pass=visual_pass)
            if host and "hap_sha256" in visual and any(visual[key] != host[key] for key in ("hap_sha256", "device")):
                raise ValueError("visual archive uses a different host installation")
            result["visual_evidence"] = visual
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError) as exc:
            result["visual_diagnostic"] = str(exc)
            if visual_pass or visual_bound:
                result["errors"].append("visual_receipt_invalid")
                result["unpassed_checks"]["CHECK-3"] = "UNVERIFIED"
            if timing is not None and not visual_pass:
                timing["visual_diagnostic"] = str(exc)
    if require_bound_ut:
        from native_ut_checkpoint import BINDING, CHECKPOINT, replay

        claims_pass = checks.get("CHECK-4") == "PASS"
        checkpoint = (root / CHECKPOINT).exists()
        if claims_pass or checkpoint or any(line.startswith(BINDING) for line in lines):
            try:
                if not checkpoint:
                    raise ValueError("native UT checkpoint is missing")
                native = replay(root, lines, host)
                result["native_ut_evidence"] = native
                if claims_pass and native["status"] != "PASS":
                    raise ValueError(f"native UT checkpoint is {native['status']}")
            except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError) as exc:
                result["native_ut_diagnostic"] = str(exc)
                result["errors"].append("native_ut_receipt_invalid")
                result["unpassed_checks"]["CHECK-4"] = "UNVERIFIED"
    behavior_pass = checks.get("CHECK-5") == "PASS"
    behavior_bindings = [line for line in lines if line.startswith("behavior-summary-sha256:")]
    if require_behavior and (behavior_pass or behavior_bindings or timing is not None):
        evidence = root / BEHAVIOR_REPORT
        evidence_error = None
        try:
            raw = evidence.read_bytes()
            digest = sha256(raw).hexdigest()
            if behavior_bindings != [f"behavior-summary-sha256: {digest}"]:
                evidence_error = "behavior_receipt_unbound"
            else:
                report = json.loads(raw)
                if replay_behavior(root, report, require_pass=behavior_pass) != report:
                    evidence_error = "behavior_receipt_stale"
                elif host and any(report[key] != host[key] for key in ("hap_sha256", "device")):
                    evidence_error = "behavior_host_installation_mismatch"
                elif "hap_sha256" in result.get("visual_evidence", {}) and any(
                    report[key] != result["visual_evidence"][key] for key in ("hap_sha256", "device")
                ):
                    evidence_error = "behavior_visual_installation_mismatch"
                else:
                    result["behavior_evidence"] = {
                        "report_sha256": digest,
                        "hap_sha256": report["hap_sha256"], "device": report["device"],
                        "plan_sha256": report["plan_sha256"],
                        "scenario_total": report["scenario_total"], "criterion_total": report["criterion_total"],
                    }
                    if not behavior_pass:
                        result["behavior_evidence"].update(status=report["status"], counts=report["counts"])
                    if timing is not None:
                        _record_behavior_timing(root, report, timing)
        except FileNotFoundError as exc:
            # A vanished replay dependency is different from a missing summary.
            evidence_error = "behavior_receipt_invalid" if evidence.is_file() else "behavior_receipt_missing"
            result["behavior_diagnostic"] = str(exc)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            evidence_error = "behavior_receipt_invalid"
            result["behavior_diagnostic"] = str(exc)
            if isinstance(exc, BehaviorReplayMismatch):
                result["behavior_replay_issues"] = exc.issues
        if evidence_error and (behavior_pass or behavior_bindings):
            result["errors"].append(evidence_error)
            result["unpassed_checks"]["CHECK-5"] = "UNVERIFIED"
        if evidence_error and timing is not None and not behavior_pass:
            timing["behavior_diagnostic"] = result.get("behavior_diagnostic", evidence_error)
    result["complete"] = not result["errors"]
    return result


def _record_behavior_timing(root: Path, report: dict, timing: dict) -> None:
    from verify_timing_evidence import PROOF_ERRORS, behavior_artifacts, behavior_counts

    try:
        timing["behavior"] = observation = behavior_counts(report)
        observation["artifacts"] = behavior_artifacts(report, root)
    except PROOF_ERRORS as exc:
        timing["behavior_diagnostic"] = str(exc)


def _report(root: Path, stage: str, *, relative: str | None = None) -> dict[str, Any]:
    result = {"complete": False, "path": None, "errors": [], "warnings": []}
    status = ("static-only", "DEFERRED", "PASS", "success", "成功", "failed", "失败", "error", "错误")
    if stage == "i2h-execute":
        candidates = (root / "spec/migration-report.md", root / "spec/execute/migration-report.md")
        identity = ("migration", "迁移", "execute", "执行", "mode")
    else:
        candidates = (root / relative,) if relative else ()
        identity = ("retrospect", "回顾", "迁移度量", "指标")
    path = next((candidate for candidate in candidates if candidate.is_file()), None)
    if path is None:
        result["errors"].append(f"{stage}_report_missing")
        return result
    result["path"] = path.relative_to(root).as_posix()
    text = path.read_text(encoding="utf-8", errors="replace")
    if not re.search("|".join(map(re.escape, identity)), text, re.I):
        result["errors"].append(f"{stage}_report_identity")
    if not re.search("|".join(map(re.escape, status)), text, re.I):
        result["errors"].append(f"{stage}_report_status")
    try:
        from source_authoritative_report import validate

        account = validate(root, text)
    except (OSError, ValueError, ImportError, KeyError, TypeError) as exc:
        result["errors"].append("source_authoritative_report_invalid")
        result["source_handoff_diagnostic"] = str(exc)
        result["failure_detail"] = capture_exception(exc)
    else:
        if account is not None:
            result["source_authoritative_report"] = account
            result["runtime_acceptance_complete"] = False
    result["complete"] = not result["errors"]
    return result


def _retrospect_report(root: Path, marker: dict[str, Any], execute: dict[str, Any],
                       verify: dict[str, Any]) -> dict[str, Any]:
    """Read the sealed final report and require the active predecessor artifacts."""
    payload = read_marker(root / marker["paths"][0])
    names = {str(row["path"]) for row in payload.get("artifacts", []) if isinstance(row, dict) and "path" in row}
    reports = [name for name in names
               if Path(name).parent == Path("docs") and Path(name).match("retrospect-report*.md")]
    if len(reports) != 1:
        error = "retrospect_report_binding_ambiguous" if reports else "marker_required_retrospect_report_missing"
        return {"complete": False, "path": None, "errors": [error], "warnings": []}

    report = _report(root, "i2h-retrospect", relative=reports[0])
    execute_paths = execute["marker"]["paths"]
    active_artifacts = {
        "execute_marker": execute_paths[0] if execute_paths else None,
        "migration_report": execute["report"]["path"],
        "verify_report": verify["report"]["path"],
    }
    report["errors"].extend(f"retrospect_{kind}_binding_missing"
                            for kind, path in active_artifacts.items() if path not in names)
    report["complete"] = not report["errors"]
    return report


def pipeline_status(root: str | Path, *, allow_legacy: bool = True,
                    require_visual_and_ut: bool = False, require_runtime_plan: bool = False,
                    require_behavior: bool = False, require_bound_visual: bool = False,
                    require_static_checks: bool = False,
                    timing_observation: dict | None = None) -> dict[str, Any]:
    root = Path(root).expanduser().resolve()
    input_hash = target_input_hash(root)
    stages: list[dict[str, Any]] = []
    manual_path = root / ".migbot/plan-approval.json"
    manual = None
    if manual_path.exists() or manual_path.is_symlink():
        from plan_approval import check, load, reviewed_spec_handoff
        manual = load(root)
    for stage in STAGES:
        if stage == "i2h-verify":
            resolution = resolve_stage(root, stage)
            legacy_blocked = resolution.legacy and not allow_legacy
            marker = {
                "stage": stage,
                "valid": bool(resolution.paths) and not legacy_blocked,
                "legacy": resolution.legacy,
                "paths": [p.relative_to(root).as_posix() for p in resolution.paths],
                "missing": list(resolution.missing),
                "errors": ["legacy_marker_path_disallowed"] if legacy_blocked else [],
                "warnings": ["legacy_marker_path"] if resolution.legacy else [],
            }
        else:
            marker = stage_status(root, stage, input_hash, allow_legacy=allow_legacy)
            if input_hash is None and marker.get("valid"):
                marker["valid"] = False
                marker.setdefault("errors", []).append("target_input_hash_missing")
            if marker.get("valid") and stage != "i2h-retrospect":
                required_errors = _validate_marker_artifacts(root, stage, marker)
                if required_errors:
                    marker["valid"] = False
                    marker.setdefault("errors", []).extend(required_errors)
        checks: dict[str, Any] = {"marker": marker}
        if stage == "i2h-spec":
            try:
                choice = component_selection(root)
                if choice is not None:
                    checks["component_selection"] = choice
                    if choice["complete"] and choice.get("reference") and marker.get("valid"):
                        payload = read_marker(root / marker["paths"][0])
                        if choice["reference"] not in payload.get("artifacts", []):
                            checks["component_selection"] = {**choice, "complete": False,
                                "status": "marker_binding_missing", "errors": ["component_choice_marker_binding_missing"]}
            except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
                checks["component_selection"] = {"complete": False, "status": "invalid",
                    "errors": ["component_choice_invalid"], "diagnostic": str(exc)}
        elif stage == "i2h-plan":
            checks["delivery"] = validate_delivery(root, input_hash, require_runtime_plan=require_runtime_plan)
            checks["schema1_outputs"] = validate_plan_outputs(root)
            if manual is not None:
                checks["manual_approval"] = check(root, manual)
        elif stage == "i2h-execute":
            checks["report"] = _report(root, stage)
            delivery = _delivery_path(root)
            inventory = _read_json(delivery) if delivery else None
            inventory_sha256 = None
            inputs_index = root / "spec/execution/ui-inputs/index.json"
            if inputs_index.exists() or inputs_index.is_symlink():
                try:
                    _execute_script_path()
                    from lib.ios_stage1_scope import load_inventory_bytes

                    delivery, inventory, raw_inventory = load_inventory_bytes(root, None)
                    inventory_sha256 = sha256(raw_inventory).hexdigest()
                    checks["inventory_authority"] = {"complete": True, "sha256": inventory_sha256,
                                                     "path": delivery.relative_to(root).as_posix()}
                except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
                    delivery, inventory = None, None
                    checks["inventory_authority"] = {"complete": False, "errors": ["execute_inventory_authority_invalid"],
                                                     "diagnostic": str(exc), "failure_detail": capture_exception(exc)}
            checks["ownership"] = _ownership_receipt(root, inventory)
            checks["immersive_safearea"] = validate_immersive_gate(root, inventory, inventory_sha256=inventory_sha256)
            if marker["valid"]:
                payload = read_marker(root / marker["paths"][0])
                artifacts = {str(row["path"]) for row in payload["artifacts"]}
                approved_units = inventory.get("units") if (
                    inventory is not None and inventory.get("schema_version") == 2
                    and inventory.get("status") == "approved"
                ) else None
                derived = isinstance(inventory, dict) and bool(inventory.get("baseline_ancestor_sha256"))
                needs_obligations = require_bound_visual and isinstance(approved_units, list) and (
                    delivery == _delivery_candidates(root)[0] or derived
                )
                checks["ui_obligations"] = _execute_gate_receipt(
                    root, artifacts, "ui-obligation", required=needs_obligations,
                    expected_ui_units=len(approved_units) if isinstance(approved_units, list) else None,
                    expected_ui_inventory_sha256=inventory_sha256 if derived else None,
                )
                platform_plan = stages[-1]["checks"]["marker"].get("platform_capability_plan")
                checks["capabilities"] = _execute_gate_receipt(
                    root, artifacts, "capability", required=platform_plan is not None,
                    expected_platform_plan=platform_plan,
                )
            if require_bound_visual and delivery:
                checks["current_ui_delivery"] = _current_ui_delivery(root, delivery)
        elif stage == "i2h-verify":
            # verify-report.md is the report itself, not a JSON marker.
            checks["report"] = _verify_report(root, require_visual_and_ut, require_behavior, require_bound_visual,
                                               require_bound_ut=not allow_legacy and require_visual_and_ut,
                                               require_static_checks=require_static_checks,
                                               timing=timing_observation)
        elif stage == "i2h-retrospect" and marker["valid"]:
            checks["report"] = _retrospect_report(root, marker, stages[-2]["checks"], stages[-1]["checks"])
        source_spec = marker.get("source_conversion_ready") is True if stage == "i2h-spec" else (
            stages[0]["checks"]["marker"].get("source_conversion_ready") is True)
        complete = all(
            bool(item.get("source_conversion_ready"))
            if source_spec and stage == "i2h-plan" and name == "delivery"
            else bool(item.get("valid", item.get("complete", False)))
            for name, item in checks.items())
        row = {"stage": stage, "complete": complete, "checks": checks}
        if source_spec and stage in ("i2h-spec", "i2h-plan"):
            row.update({"validation_scope": "source_conversion", "conversion_complete": complete,
                        "runtime_acceptance_complete": False})
        stages.append(row)

    # i2h-plan legitimately appends decision-ledger entries and can normalize
    # feature-index handoff text after the spec marker was written.  Once the
    # plan marker and delivery contract pass, do not send $i2h-run back to the
    # expensive LLM-driven spec stage for those two known handoff mutations.
    # Preserve the mismatch as an auditable warning.  Source/spec mutations
    # outside this allow-list remain fail-closed and still resume at i2h-spec.
    spec_row, plan_row = stages[0], stages[1]
    handoff_mismatches = sorted({row["path"] for row in spec_row["checks"]["marker"].get("artifact_findings", [])
                                 if row["code"] == "artifact_hash_mismatch"})
    if (
        not spec_row["complete"]
        and all(item.get("complete", item.get("valid", False))
                for name, item in spec_row["checks"].items() if name != "marker")
        and (plan_row["checks"]["marker"]["valid"] or
             (manual is not None and reviewed_spec_handoff(root, spec_row["checks"]["marker"], manual)))
        and handoff_mismatches
        and set(handoff_mismatches) <= _PLAN_HANDOFF_ARTIFACTS
        and set(spec_row["checks"]["marker"].get("errors", [])) <= {"artifact_hash_mismatch"}
    ):
        marker_check = spec_row["checks"]["marker"]
        warning = ("spec_handoff_artifact_changed_after_plan" if plan_row["checks"]["marker"]["valid"]
                   else "spec_handoff_artifact_changed_during_manual_plan")
        marker_check.setdefault("warnings", []).append(warning)
        marker_check["handoff_mismatches"] = handoff_mismatches
        marker_check["handoff_only"] = True
        # The validated Spec marker still identifies its original artifact set.
        # Only the mutable handoff files have changed after Plan approval.
        _validate_marker_artifacts(root, "i2h-spec", marker_check)
        spec_row["complete"] = True
    resume = next((item["stage"] for item in stages if not item["complete"]), "complete")
    result = {
        "schema_version": 1,
        "status": "complete" if resume == "complete" else "incomplete",
        "project_root": str(root),
        "target_input_sha256": input_hash,
        "resume_stage": resume,
        "verification": stages[3]["checks"]["report"],
        "stages": stages,
        "legacy_paths": {
            stage: [path for group in groups[1:] for path in group]
            for stage, groups in STAGE_PATH_ALIASES.items()
            if len(groups) > 1
        },
    }
    if stages[0]["checks"]["marker"].get("source_conversion_ready") is True:
        result.update({"source_conversion_ready": True, "runtime_acceptance_complete": False,
                       "validation_scope": "source_conversion_with_runtime_pending",
                       "source_authoritative_handoff": stages[0]["checks"]["marker"]["source_authoritative_handoff"],
                       "source_authoritative_pending": stages[0]["checks"]["marker"]["source_authoritative_pending"]})
    return result


def status_summary(result: dict[str, Any], report_path: Path | None = None) -> dict[str, Any]:
    check_fields = ("valid", "complete", "status", "path", "paths", "legacy", "missing", "errors", "warnings",
                    "required_checks", "reported_checks", "unpassed_checks", "handoff_only", "handoff_mismatches",
                    "static_evidence", "static_diagnostic", "identity_evidence", "identity_diagnostic",
                    "visual_evidence", "visual_diagnostic",
                    "behavior_evidence", "behavior_diagnostic", "behavior_replay_issues",
                    "native_ut_evidence", "native_ut_diagnostic",
                    "host_installation", "host_installation_diagnostic",
                    "artifact_set_sha256", "report_sha256", "artifact_findings", "failure_findings", "diagnostic",
                    "behavior_scope_diagnostic", "dispatch_diagnostic", "platform_capability_plan",
                    "platform_capability_diagnostic", "wiring_coverage", "failure_detail", "failure_details",
                    "source_conversion_ready", "runtime_acceptance_complete", "conversion_admission",
                    "runtime_acceptance", "validation_scope", "source_handoff_diagnostic",
                    "source_authoritative_handoff", "source_authoritative_pending", "source_authoritative_report",
                    "pending", "pending_options", "selections", "reference")
    stages = []
    for stage in result["stages"]:
        checks = {name: {field: check[field] for field in check_fields if field in check}
                  for name, check in stage["checks"].items()}
        row = {"stage": stage["stage"], "complete": stage["complete"], "checks": checks}
        for field in ("validation_scope", "conversion_complete", "runtime_acceptance_complete"):
            if field in stage:
                row[field] = stage[field]
        stages.append(row)
    summary = {field: result[field] for field in ("schema_version", "status", "project_root",
                                                  "target_input_sha256", "resume_stage", "legacy_paths")}
    summary.update({"view": "summary", "verification": stages[3]["checks"]["report"], "stages": stages})
    for field in ("source_conversion_ready", "runtime_acceptance_complete", "validation_scope",
                  "source_authoritative_handoff", "source_authoritative_pending"):
        if field in result:
            summary[field] = result[field]
    if "diagnostics" in result:
        summary["diagnostics"] = result["diagnostics"]
    if report_path is not None:
        summary["report_path"] = str(report_path)
    return summary


def main(argv: list[str] | None = None) -> int:
    global _CLI_ROOT
    parser = DiagnosticArgumentParser(description=__doc__, diagnostic_root=lambda: _CLI_ROOT,
                                      diagnostic_entrypoint=__file__)
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--out")
    parser.add_argument("--summary", action="store_true",
                        help="print a compact decision view; --out still receives the full report")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--full-acceptance", action="store_true",
                       help="require strict paths, runtime Plan and bound Verify CHECK-1 through CHECK-5")
    scope.add_argument("--static-only", action="store_true", help="require Verify CHECK-1 and CHECK-2")
    parser.add_argument("--strict", action="store_true", help="do not accept legacy marker schemas")
    parser.add_argument("--require-visual-and-ut", action="store_true",
                        help="require report summary PASS for CHECK-1 through CHECK-4")
    parser.add_argument("--require-runtime-plan", action="store_true",
                        help="require runtime arrivals and planned verification states before execute")
    parser.add_argument("--require-behavior", action="store_true",
                        help="require CHECK-5 PASS with replayable native UITest evidence")
    parser.add_argument("--require-bound-visual", action="store_true",
                        help="replay every approved CHECK-3 visual pair against the current inputs")
    parser.add_argument("--timing", choices=("start", "finish"))
    parser.add_argument("--timing-stage", choices=STAGES[:4])
    parser.add_argument("--timing-run")
    parser.add_argument("--timing-new-run", action="store_true", help="start an independent timing receipt")
    parser.add_argument("--timing-report", action="store_true", help="report one recorded run without changing it")
    args = parser.parse_args(argv)
    _CLI_ROOT = Path(args.project_root).expanduser().resolve()
    if args.static_only and any((args.require_visual_and_ut, args.require_runtime_plan,
                                 args.require_behavior, args.require_bound_visual)):
        parser.error("--static-only cannot be combined with runtime acceptance flags")
    if args.timing_report:
        if not args.timing_run or args.timing or args.timing_stage or args.timing_new_run or args.out:
            parser.error("--timing-report requires --timing-run and emits a read-only report to stdout")
        from pipeline_timing import report

        try:
            timing = report(Path(args.project_root).expanduser().resolve(), args.timing_run)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            timing_evidence = ([f"spec/.i2h/timing/{args.timing_run}.json"] if args.timing_run else [])
            emit(diagnose(_CLI_ROOT, entrypoint=__file__, exception=exc, phase="pipeline_timing",
                          evidence=timing_evidence))
            parser.exit(2, f"pipeline timing: {exc}\n")
        print(json.dumps(timing, ensure_ascii=False))
        return 0
    if bool(args.timing) != bool(args.timing_stage) or (args.timing_run and not args.timing):
        parser.error("use --timing and --timing-stage together")
    if args.timing_new_run and (args.timing != "start" or args.timing_run):
        parser.error("--timing-new-run requires --timing start without --timing-run")
    full = args.full_acceptance
    flags = {"runtime_plan": full or args.require_runtime_plan, "visual_and_ut": full or args.require_visual_and_ut,
             "behavior": full or args.require_behavior, "bound_visual": full or args.require_bound_visual,
             "strict": full or args.strict}
    if args.static_only:
        flags["static_checks"] = True
    timing_observation = {} if args.timing == "finish" and args.timing_stage == "i2h-verify" else None
    result = pipeline_status(args.project_root, allow_legacy=not flags["strict"],
                             require_visual_and_ut=flags["visual_and_ut"], require_runtime_plan=flags["runtime_plan"],
                             require_behavior=flags["behavior"], require_bound_visual=flags["bound_visual"],
                             require_static_checks=args.static_only,
                             timing_observation=timing_observation)
    result["diagnostics"] = diagnose(_CLI_ROOT, entrypoint=__file__, result=result)
    path = None
    if args.out:
        path = Path(args.out)
        if not path.is_absolute():
            path = Path(args.project_root).expanduser().resolve() / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output = status_summary(result, path) if args.summary else result
    if args.timing:
        from pipeline_timing import record

        try:
            output["timing"] = record(Path(result["project_root"]), result, flags,
                                      args.timing, args.timing_stage, args.timing_run,
                                      timing_observation=timing_observation, force_new=args.timing_new_run)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            timing_evidence = ([f"spec/.i2h/timing/{args.timing_run}.json"] if args.timing_run else [])
            emit(diagnose(_CLI_ROOT, entrypoint=__file__, exception=exc, phase="pipeline_timing",
                          evidence=timing_evidence))
            parser.exit(2, f"pipeline timing: {exc}\n")
    emit(output["diagnostics"])
    print(json.dumps(output, ensure_ascii=False))
    return 0 if result["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(guard_cli(main, lambda: _CLI_ROOT, __file__))
