"""Small source-mode freezer for iOS Stage-1 delivery inputs.

The execute bundle still contains the Android-only input freezer.  iOS
inventories use the same approved delivery contract, but their runtime
evidence is PNG plus an Accessibility JSON tree.  Keep this adapter
deterministic and fail closed when the inventory is malformed.  Missing
runtime evidence is recorded as a gap and never synthesized.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from .ios_inventory_resolution import INPUTS_INDEX, confined_path, inventory_source_root, validate_source_only
from .ios_stage1_scope import load_inventory_bytes
from .ios_ui_dispatch import atomic_write, dispatch_root, locked
from .stage1_visual_scope import (
    RUNTIME_META, _capture_manifest_candidates, _safe_part, approved_fixture_bindings,
    _check_fixture_capture, capture_context, read_snapshot_meta, sync_runtime_capture,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _evidence(root: Path, page_id: str, state_id: str, fixture_sha256: str | None,
              reference_context: dict[str, str] | None) -> dict[str, Any]:
    page_id = _safe_part(page_id, "page_id")
    state_id = _safe_part(state_id, "state_id")
    folder = confined_path(root, Path("spec/baseline/ui-snapshots") / page_id)
    result: dict[str, Any] = {"page_id": page_id, "state_id": state_id, "status": "missing"}

    def missing(reason: str) -> dict:
        output = confined_path(root, folder / "states" / state_id)
        originals = ("manifest.json", "ios-runtime.png", "ios-accessibility.json", "capture.json",
                     "runtime-evidence.json", "foreground-receipt.json", "foreground-capture-ack.json")
        if fixture_sha256 or any((output / name).exists() or (output / name).is_symlink() for name in originals):
            return {**result, "status": "incomplete", "reason": "runtime binding exists without usable state metadata"}
        return {**result, "reason": reason}

    metadata = [folder / name for name in ("meta.json", RUNTIME_META)]
    if not any(path.exists() or path.is_symlink() for path in metadata):
        return missing("meta.json missing")
    try:
        for path in metadata:
            if path.exists() or path.is_symlink():
                if not confined_path(root, path).is_file():
                    raise ValueError(f"not a regular metadata file: {path.name}")
        meta = read_snapshot_meta(folder)
    except (OSError, ValueError) as exc:
        return {**result, "status": "invalid", "reason": f"invalid meta.json: {exc}"}
    by_state = meta.get("runtime_evidence_by_state")
    evidence = by_state.get(state_id) if isinstance(by_state, dict) else None
    if not isinstance(by_state, dict) and isinstance(meta.get("runtime_evidence"), dict):
        legacy = meta["runtime_evidence"]
        if not (legacy.get("state_id") or legacy.get("state")):
            return {**result, "status": "invalid", "reason": "legacy runtime binding has no state identity"}
        if (legacy.get("state_id") or legacy.get("state")) == state_id:
            evidence = legacy
    if not isinstance(evidence, dict):
        return missing("runtime evidence missing")
    if evidence.get("status") == "blocked":
        result.update(status="blocked", reason=evidence.get("reason", "runtime capture blocked"))
        return result
    if evidence.get("status") not in {"audited", "captured", "verified"} or evidence.get("source_platform") != "ios":
        result.update({"status": "invalid", "reason": "evidence is not an iOS capture"})
        return result
    if (evidence.get("state_id") or evidence.get("state")) not in {None, state_id} or evidence.get("page_id") not in {None, page_id}:
        result.update({"status": "invalid", "reason": "iOS capture identity does not match the requested state"})
        return result
    if evidence.get("fixture_capture_sha256") != fixture_sha256 or (fixture_sha256 and reference_context is None):
        result.update(status="invalid", reason="fixture capture does not match the approved state binding")
        return result
    if fixture_sha256:
        output = folder / "states" / state_id
        try:
            _check_fixture_capture(output, evidence, fixture_sha256, page_id=page_id, state_id=state_id,
                                   reference_context=reference_context)
        except (OSError, ValueError) as exc:
            result.update(status="invalid", reason=str(exc))
            return result
    result.update({"status": "audited", "source_platform": "ios"})
    for key, digest_key in (("png_path", "png_sha256"), ("ui_json_path", "ui_json_sha256")):
        value = evidence.get(key)
        if not isinstance(value, str):
            result["status"] = "incomplete"
            result.setdefault("missing", []).append(key)
            continue
        candidate = confined_path(root, folder / value)
        if not candidate.is_file():
            result["status"] = "incomplete"
            result.setdefault("missing", []).append(key)
            continue
        actual = _sha256(candidate)
        if evidence.get(digest_key) != actual:
            result["status"] = "invalid"
            result.setdefault("errors", []).append(f"{key} sha256 mismatch")
            continue
        result[key] = _relative(root, candidate)
        result[digest_key] = actual
    return result


def _frozen_source_alternatives(unit: dict, state_inputs: list[dict], source_root: Path, *,
                                root=None, inventory=None, report=None) -> tuple[list[dict], list[dict]]:
    alternatives = unit.get("input_alternatives", [])
    if not isinstance(alternatives, list) or any(not isinstance(row, dict) for row in alternatives):
        raise ValueError("input_alternatives must be an array of source proofs")
    missing = {row["state_id"] for row in state_inputs if row["evidence"]["status"] == "missing"}
    source_states = {row["state_id"] for row in unit.get("required_states", [])
                     if row.get("arrival_mode") == "source_only"}
    result, findings = [], []
    for alternative in alternatives:
        state_id = alternative.get("state_id")
        reviewed = alternative.get("proof_kind") == "reviewed_page_contract"
        if not isinstance(state_id, str) or state_id not in (source_states if reviewed else missing):
            continue
        try:
            if sum(row.get("state_id") == state_id for row in alternatives) != 1:
                raise ValueError("source_only state must have exactly one approved alternative")
            validate_source_only(unit, alternative, source_root,
                                 project_root=root, inventory=inventory, report=report)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            findings.append({"state_id": state_id, "code": "source_only_proof_invalid", "detail": str(exc)})
        else:
            result.append({**alternative, "visual_status": "BLOCKED"})
    return result, findings


def checked_source_alternatives(root: Path, inventory_path: Path, inventory: dict, unit: dict, packet: dict) -> dict[str, dict]:
    """Recheck explicit alternatives against the current capture and approved source."""
    frozen = packet.get("source_alternatives", [])
    if not isinstance(frozen, list):
        raise ValueError("frozen source_alternatives must be an array")
    if not frozen:
        if inventory.get("source_authoritative_handoff") and any(
                state.get("arrival_mode") == "source_only" for state in unit.get("required_states", [])):
            raise ValueError("frozen packet lost the required reviewed source proof set")
        return {}
    fixtures = approved_fixture_bindings(root, inventory_path, inventory)
    source_root = inventory_source_root(root, inventory)
    from .ios_inventory_resolution import source_authoritative_context
    report = source_authoritative_context(root, inventory) if inventory.get("source_authoritative_handoff") else None
    if report is not None:
        for key in ("source_authoritative_handoff", "source_authoritative_pending"):
            if packet.get(key) != inventory.get(key):
                raise ValueError("frozen source packet lost its current source-authoritative binding")
    approved, findings = _frozen_source_alternatives(unit, packet["required_states"], source_root,
                                                    root=root, inventory=inventory, report=report)
    if findings:
        raise ValueError("frozen source proof is no longer current: " + str(findings))
    approved_by_state = {row["state_id"]: row for row in approved}
    states = {row["state_id"]: row for row in unit["required_states"]}
    result = {}
    for alternative in frozen:
        name = alternative.get("state_id") if isinstance(alternative, dict) else None
        from .ios_inventory_resolution import _contract_digest
        if not isinstance(name, str) or name not in approved_by_state or _contract_digest(alternative) != _contract_digest(approved_by_state[name]) or name in result:
            raise ValueError(f"frozen source alternative does not match a unique approved proof for {name!r}")
        state = states[name]
        page = unit["page_id"]
        current = _evidence(root, state.get("evidence_page_id") or page, state.get("evidence_state_id") or name,
                            fixtures.get((page, name)), None)
        if alternative.get("proof_kind") == "reviewed_page_contract":
            recorded = [row["evidence"] for row in packet["required_states"] if row["state_id"] == name]
            if _contract_digest(recorded) != _contract_digest([current]):
                raise ValueError(f"source-only runtime evidence changed since freezing: {name}")
        elif current["status"] != "missing":
            raise ValueError(f"source_only requires current runtime evidence absent for {name}: {current['status']}")
        result[name] = alternative
    if report is not None:
        required = {state["state_id"] for state in unit["required_states"]
                    if state.get("arrival_mode") == "source_only"}
        if set(result) != required:
            raise ValueError("frozen packet lost one or more required reviewed source proofs")
    return result


def freeze(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--no-working-copies", action="store_true")
    parser.add_argument("--supplemental-capture-manifest", type=Path, action="append", default=[],
                        help="import captured states from a supplemental batch and retain its blocked states")
    args = parser.parse_args(argv)
    root = Path(args.project_root).expanduser().resolve()
    inventory_path, inventory, inventory_raw = load_inventory_bytes(root, args.inventory)
    if not isinstance(inventory.get("units"), list) or not inventory["units"]:
        raise ValueError("approved schema-2 inventory with non-empty units is required")
    fixture_bindings = approved_fixture_bindings(root, inventory_path.resolve(), inventory)
    capture_manifest = next((path for path in _capture_manifest_candidates(root) if path.is_file()), None)
    capture_sync = sync_runtime_capture(root, capture_manifest) if capture_manifest else None
    supplemental = []
    context = None
    if args.supplemental_capture_manifest or fixture_bindings:
        if not capture_manifest:
            raise ValueError("a primary runtime capture manifest is required for supplemental imports")
        primary = _read(capture_manifest)
        context = capture_sync.get("capture_context")
        if context is None:
            first = primary["states"][0]
            context = capture_context(Path(primary["output_root"]) / first["page_id"] / "states" /
                                      first.get("state_id", "normal"))
        for manifest in args.supplemental_capture_manifest:
            path = manifest if manifest.is_absolute() else root / manifest
            supplemental.append(sync_runtime_capture(root, path, supplement_context=context,
                                                   fixture_bindings=fixture_bindings))
    packets = []
    from .ios_inventory_resolution import source_authoritative_context
    source_report = source_authoritative_context(root, inventory) if inventory.get("source_authoritative_handoff") else None
    from component_choices import validate_binding as validate_component_choices
    component_selection = validate_component_choices(root, inventory)
    for unit in inventory["units"]:
        if not isinstance(unit, dict):
            raise ValueError("inventory unit must be an object")
        unit_id = unit.get("unit_id")
        page_id = unit.get("page_id")
        if not isinstance(unit_id, str) or not isinstance(page_id, str):
            raise ValueError("each unit requires unit_id and page_id")
        states = unit.get("required_states") or []
        if not isinstance(states, list) or not states:
            raise ValueError(f"{unit_id} has no required_states")
        state_inputs = []
        for state in states:
            if not isinstance(state, dict) or not isinstance(state.get("state_id"), str):
                raise ValueError(f"{unit_id} has an invalid required state")
            state_id = state["state_id"]
            state_inputs.append({
                "state_id": state_id,
                "responsibility": state.get("responsibility", "content"),
                "evidence": _evidence(root, state.get("evidence_page_id") or page_id,
                                      state.get("evidence_state_id") or state_id,
                                      fixture_bindings.get((page_id, state_id)), context),
            })
        packet = {
            "unit_id": unit_id,
            "page_id": page_id,
            "component": unit.get("component"),
            "output": unit.get("output", {}),
            "required_states": state_inputs,
        }
        if source_report is not None:
            for key in ("source_authoritative_handoff", "source_authoritative_pending"):
                packet[key] = inventory[key]
        if unit.get("input_alternatives"):
            source_root = inventory_source_root(root, inventory)
            alternatives, findings = _frozen_source_alternatives(unit, state_inputs, source_root,
                                        root=root, inventory=inventory, report=source_report)
            if alternatives:
                packet["source_alternatives"] = alternatives
            if findings:
                packet["source_alternative_findings"] = findings
        packets.append(packet)
    output_path = root / INPUTS_INDEX
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result = {
        "schema_version": 2,
        "scope": inventory.get("scope", "full_ui"),
        "producer": "i2h-execute/ui_delivery_inputs_ios",
        "inventory_source": {
            "path": _relative(root, inventory_path),
            "sha256": hashlib.sha256(inventory_raw).hexdigest(),
        },
        "packets": packets,
        "runtime_evidence_policy": "ios_png_accessibility_json",
        "working_copies": not args.no_working_copies,
        "runtime_capture": capture_sync,
    }
    if supplemental:
        result["supplemental_runtime_captures"] = supplemental
    if component_selection["selections"]:
        result["component_choices"] = component_selection["reference"]
    if source_report is not None:
        for key in ("source_authoritative_handoff", "source_authoritative_pending"):
            result[key] = inventory[key]
        result["visual_status"] = "BLOCKED"
    with locked(dispatch_root(root)):
        if load_inventory_bytes(root, args.inventory)[2] != inventory_raw:
            raise ValueError("approved inventory changed while freezing inputs")
        atomic_write(output_path, (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(json.dumps({"output": _relative(root, output_path), "packets": len(packets), "status": "PASS"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(freeze())
