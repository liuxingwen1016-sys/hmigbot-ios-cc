"""Build iOS Stage-1 scope and gate data without the Android bundle."""
from __future__ import annotations

import json
import hashlib
from pathlib import Path
from typing import Any

from .stage1_visual_scope import approved_fixture_bindings, baseline, read_snapshot_meta
from .ios_ui_delivery_gate import inspect_delivery
from .ios_inventory_resolution import (
    CANONICAL_INVENTORY, INPUTS_INDEX, approved_inventory, confined_path, is_sha256,
    validate_derived_inventory,
)
from .stage1_contract import source_digest


MAX_REPAIRS = 2


def acceptance_lane(scope):
    # Source changes and scope filenames cannot reset a budget for the same
    # approved pages and states.
    pairs = sorted((p['page_id'], p['state_id'], p['arrival_mode']) for p in scope['pairs'])
    return hashlib.sha256(json.dumps(pairs, ensure_ascii=False).encode('utf-8')).hexdigest()


def inventory_source(index: Any) -> dict[str, str]:
    if not isinstance(index, dict) or type(index.get("schema_version")) is not int or index["schema_version"] != 2:
        raise ValueError("malformed index: expected a schema-2 UI input index")
    source = index.get("inventory_source")
    if (not isinstance(source, dict) or not isinstance(source.get("path"), str) or not source["path"].strip()
            or not is_sha256(source.get("sha256"))):
        raise ValueError("malformed index: inventory_source requires path and SHA-256")
    return source


def _select_inventory(root: Path, value: str | None) -> tuple[Path, str | None]:
    if value:
        return confined_path(root, value), None
    index = root / INPUTS_INDEX
    if index.exists() or index.is_symlink():
        try:
            source = inventory_source(json.loads(confined_path(root, index).read_bytes()))
        except (OSError, ValueError) as exc:
            raise ValueError(f"malformed index: active UI inputs cannot be loaded: {exc}") from exc
        return confined_path(root, source["path"]), source["sha256"]
    return confined_path(root, CANONICAL_INVENTORY), None


def inventory_path(root: Path, value: str | None) -> Path:
    return _select_inventory(root, value)[0]


def has_inventory_authority(root: Path) -> bool:
    return any((root / name).exists() or (root / name).is_symlink() for name in (CANONICAL_INVENTORY, INPUTS_INDEX))


def load_inventory_bytes(root: Path, value: str | None) -> tuple[Path, dict[str, Any], bytes]:
    root = root.resolve()
    path, bound_sha = _select_inventory(root, value)
    raw = path.read_bytes()
    if bound_sha is not None and hashlib.sha256(raw).hexdigest() != bound_sha:
        raise ValueError(f"inventory SHA mismatch for active index: {path}")
    data = approved_inventory(raw)
    import sys
    scripts = Path(__file__).resolve().parents[3] / "i2h-spec/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from source_authoritative_handoff import validate_inventory
    validate_inventory(root, data)
    from component_choices import validate_binding as validate_component_choices
    validate_component_choices(root, data)
    if path != confined_path(root, CANONICAL_INVENTORY):
        validate_derived_inventory(root, data)
    registry = root / "spec/.i2h/source-surface-applicability.json"
    source_report = None
    if "source_resolution" in data or registry.exists() or registry.is_symlink():
        import sys
        scripts = Path(__file__).resolve().parents[3] / "i2h-spec/scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        try:
            from source_surface_applicability import validate_execute_source_resolution
        except ImportError as exc:
            raise ValueError("source-surface Execute contract requires its installed shared validator") from exc
        source_report = validate_execute_source_resolution(root, data,
                            return_report=bool(data.get("source_authoritative_handoff")))
    if data.get("source_authoritative_handoff"):
        from .ios_inventory_resolution import validate_source_authoritative_inventory
        validate_source_authoritative_inventory(root, data, report=source_report)
    return path, data, raw


def load_inventory(root: Path, value: str | None) -> tuple[Path, dict[str, Any]]:
    path, data, _ = load_inventory_bytes(root, value)
    return path, data


def build_scope_from_inventory(root: Path | str, value: str | None) -> dict[str, Any]:
    root = Path(root).resolve()
    path, inventory, raw = load_inventory_bytes(root, value)
    fixtures = approved_fixture_bindings(root, path, inventory)
    units = []
    failures = []
    approved_pages = {}
    for unit in inventory.get("units", []):
        pages = []
        for state in unit.get("required_states", []):
            state_id = state.get("state_id")
            page = {
                "page_id": unit.get("page_id"),
                "state_id": state_id,
                "output_file": (unit.get("output") or {}).get("file"),
                "arrival_mode": state.get("arrival_mode", "preview"),
            }
            evidence_state_id = state.get("evidence_state_id") or state_id
            if evidence_state_id == state_id and state_id == "default":
                folder = root / "spec" / "baseline" / "ui-snapshots" / str(page["page_id"])
                try:
                    meta = read_snapshot_meta(folder)
                    by_state = meta.get("runtime_evidence_by_state")
                    if isinstance(by_state, dict) and "normal" in by_state and "default" not in by_state:
                        evidence_state_id = "normal"
                except (OSError, ValueError):
                    pass
            page["evidence_state_id"] = evidence_state_id
            try:
                evidence_page = dict(page)
                evidence_page["page_id"] = state.get("evidence_page_id") or page["page_id"]
                evidence_page["state_id"] = evidence_state_id
                if fixture := fixtures.get((evidence_page["page_id"], evidence_state_id)):
                    evidence_page["fixture_capture_sha256"] = fixture
                evidence = baseline(root, evidence_page)
                if state.get("arrival_mode") == "source_only":
                    page["source_runtime_evidence"] = evidence
                    raise ValueError("source-authoritative state is not admitted as runtime visual acceptance")
                if evidence.get("evidence_kind") == "legacy" and any(
                    isinstance(row, dict) and row.get("alternative_kind") == "source_only"
                    and row.get("state_id") == state_id for row in unit.get("input_alternatives", [])
                ):
                    raise ValueError("source_only state requires real iOS runtime evidence for visual acceptance")
                page["baseline"] = evidence
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                page["baseline"] = {"status": "BLOCKED", "reason": str(exc)}
                failures.append({"unit_id": unit.get("unit_id"), "page_id": page.get("page_id"), "state_id": page.get("state_id"), "reason": str(exc)})
            pages.append(page)
            if unit.get("required") is not False:
                approved_pages[(unit["unit_id"], state_id)] = (page, state)
        units.append({
            "unit_id": unit.get("unit_id"),
            "component": unit.get("component"),
            "status": "BLOCKED" if any(p.get("baseline", {}).get("status") == "BLOCKED" for p in pages) else "READY",
            "output": unit.get("output", {}),
            "pages": pages,
            **({"native_style_recipes": unit["native_style_recipes"]} if unit.get("native_style_recipes") else {}),
        })
    pairs = []
    pair_ids = set()
    covered = set()
    verification = inventory.get("verification_states") or []
    for row in verification:
        pair_id = row.get("verification_id")
        page_id = row.get("page_id")
        state_id = row.get("state_id")
        owner = row.get("owner")
        selected = approved_pages.get((owner, state_id))
        if not isinstance(pair_id, str) or not pair_id or pair_id in pair_ids or not selected or selected[0]["page_id"] != page_id:
            failures.append({"code": "visual_pair_unbound", "pair_id": pair_id, "page_id": page_id, "state_id": state_id,
                             "reason": "verification pair does not bind an approved owner and state"})
            continue
        page, state = selected
        pair_ids.add(pair_id)
        covered.add((page_id, state_id))
        pairs.append({
            "pair_id": pair_id, "page_id": page_id, "state_id": state_id,
            "arrival_mode": row.get("arrival_mode", page["arrival_mode"]),
            "unit_id": owner, "implementation_units": row.get("implementation_units") or [owner],
            "baseline": page["baseline"], "comparisons": [{"comparison_id": f"{pair_id}:0",
                                                              "ios_region_px": state.get("region_px")}],
        })
        page_contract = next(unit for unit in inventory['units'] if unit['unit_id'] == owner).get('page_ui_contract', {})
        area = page_contract.get('safe_area_states', {}).get(state_id)
        if area is not None:
            pairs[-1]['safe_area_first_package'] = area['first_package']
        if state_id in page_contract.get('form_layout_states', {}):
            pairs[-1]['form_layout_first_package'] = True
        if 'target_observation' in row:
            import sys
            sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'i2h-plan/scripts'))
            from native_scenario_evidence import validate_state_predicate
            pairs[-1]['target_observation'] = validate_state_predicate(row['target_observation'])
    if verification:
        for page_id, state_id in sorted({(page["page_id"], page["state_id"]) for page, _ in approved_pages.values()} - covered):
            failures.append({"code": "visual_pair_missing", "page_id": page_id, "state_id": state_id,
                             "reason": "required page state is absent from the verification inventory"})
    return {
        "schema_version": 2 if verification else 1,
        "status": "READY" if not failures else "BLOCKED",
        "scope": "stage1_delivery",
        "inventory_path": path.relative_to(root).as_posix(),
        "inventory_sha256": hashlib.sha256(raw).hexdigest(),
        "source_sha256": source_digest(root),
        "units": units,
        "pairs": pairs,
        "failure_findings": failures,
    }


def gate_from_inventory(root: Path | str, value: str | None, inputs_index: str | None = None,
                        wiring_contract: str | None = None) -> dict[str, Any]:
    root = Path(root).resolve()
    try:
        path, inventory = load_inventory(root, value)
    except (OSError, ValueError, UnicodeError) as exc:
        error = {"code": "inputs_invalid", "detail": str(exc), "root_cause": "information_gap"}
        return {
            "schema_version": 2, "gate": "stage1_ui", "status": "BLOCKED",
            "result_scope": "STRUCTURAL_ONLY", "stage1_complete": False,
            "arrival_verified": False, "visual_verified": False,
            "errors": [error], "failure_findings": [error], "warnings": [],
            "required_units": 0, "delivered_units": 0, "wired_units": [], "policy_gate": "execute.stage1-g1",
        }
    return inspect_delivery(root, path, inventory, inputs_index, wiring_contract)
