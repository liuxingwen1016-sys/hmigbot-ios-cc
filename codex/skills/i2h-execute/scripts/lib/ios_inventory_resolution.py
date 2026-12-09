"""Replay source-backed Execute amendments against the approved Plan."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import re
from pathlib import Path

from .ios_swift_declaration_scope import SwiftSource

CANONICAL_INVENTORY = "spec/baseline/ui-delivery-approved.json"
INPUTS_INDEX = "spec/execution/ui-inputs/index.json"
_SHA256 = re.compile(r"[a-f0-9]{64}")


def is_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def confined_path(root: Path, path: str | Path) -> Path:
    result = (root / path).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError(f"path must be inside the project root: {path}")
    return result


def approved_inventory(raw: bytes) -> dict:
    data = json.loads(raw)
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
            or data["schema_version"] != 2 or data.get("status") != "approved"):
        raise ValueError("approved schema-2 UI delivery inventory is required")
    return data


def draft_bytes(candidate: dict) -> bytes:
    return (json.dumps(candidate, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def inventory_source_root(root: Path, inventory: dict) -> Path:
    return (root / Path(inventory.get("source_project_root", "ios")).expanduser()).resolve()


def _refs(unit: dict, states: list[dict]) -> list[dict]:
    return [ref for row in (unit, *states) for ref in row.get("source_refs", [])
            if isinstance(ref, dict)]


def _verify_source(source_root: Path, refs: list[dict], file: str, required_sha: str | None = None) -> tuple[SwiftSource, str]:
    if not isinstance(file, str) or not file or Path(file).is_absolute() or Path(file).suffix != ".swift":
        raise ValueError("source file must be a relative Swift path")
    digests = {ref.get("sha256") for ref in refs if ref.get("file") == file and is_sha256(ref.get("sha256"))}
    if len(digests) != 1 or (required_sha is not None and required_sha not in digests):
        raise ValueError(f"source file/SHA not uniquely bound in primary refs: {file}")
    raw = confined_path(source_root, file).read_bytes()
    actual = sha256(raw).hexdigest()
    if actual not in digests:
        raise ValueError(f"source SHA mismatch: {file}")
    return SwiftSource(raw.decode("utf-8")), actual


def validate_source_only(unit: dict, alternative: dict, source_root: Path, *,
                         project_root: Path | None = None, inventory: dict | None = None,
                         report: dict | None = None) -> None:
    if isinstance(alternative, dict) and alternative.get("proof_kind") == "reviewed_page_contract":
        if project_root is None or inventory is None:
            raise ValueError("reviewed page-contract proof requires its current project and inventory")
        if inventory_source_root(Path(project_root), inventory) != Path(source_root).resolve():
            raise ValueError("reviewed proof source root differs from the current inventory")
        expected = reviewed_page_contract_proof(project_root, inventory, unit,
                    alternative.get("state_id"), report=report)
        if _contract_digest(alternative) != _contract_digest(expected):
            raise ValueError("reviewed source proof changed its page, contract, output or handoff")
        return
    fields = {"alternative_kind", "state_id", "source_file", "source_sha256", "source_line", "declaration"}
    if not isinstance(alternative, dict) or set(alternative) != fields or alternative["alternative_kind"] != "source_only":
        raise ValueError("source_only must carry the named alternative, state, file, SHA-256, line and declaration")
    state_id, digest, line, declaration = (alternative[key] for key in
                                         ("state_id", "source_sha256", "source_line", "declaration"))
    if (not isinstance(state_id, str) or not state_id or not is_sha256(digest)
            or type(line) is not int or line < 1 or not isinstance(declaration, str) or not declaration):
        raise ValueError("source_only has invalid source identity")
    states = [state for state in unit["required_states"] if state["state_id"] == state_id]
    if len(states) != 1:
        raise ValueError(f"source_only state not uniquely approved: {state_id}")
    swift, _ = _verify_source(source_root, _refs(unit, states), alternative["source_file"], digest)
    if not any(item["line"] == line and declaration in (item["name"], item["qualified_name"])
               for item in swift.declarations):
        raise ValueError(f"declaration {declaration!r} not found at line {line}")


def _contract_digest(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


def source_authoritative_states(row: dict, page: dict, unit: dict) -> list[dict]:
    """Keep every reviewed viewport and observation; never preview an unknown."""
    data = row["contract"]
    areas, layouts = row.get("safe_area_states", {}), row.get("form_layout_states", {})
    observations = {item["state_id"]: item for item in page.get("observations", [])}
    raw = {}
    for section in ("safe_area", "form_layout"):
        for item in data.get(section, {}).get("states", []):
            raw.setdefault(item["id"], []).append(item)
    names = set(raw) | set(areas) | set(layouts)
    represented = {(v.get("evidence_page_id", unit["page_id"]), v.get("observation_state") or k)
                   for k, v in {**layouts, **areas}.items()}
    names.update(k for k in observations if (unit["page_id"], k) not in represented)
    if not names:
        names.add("default")
    result = []
    for name in sorted(names):
        selected = areas.get(name) or layouts.get(name) or {}
        evidence_state = selected.get("observation_state") or name
        observation = observations.get(evidence_state)
        formal = bool(selected.get("ios_originals")) or bool(
            observation and observation.get("status") == "observed")
        result.append({
            "state_id": name, "evidence_state_id": evidence_state,
            **({"evidence_page_id": selected["evidence_page_id"]}
               if "evidence_page_id" in selected else {}),
            "arrival_mode": "formal" if formal else "source_only",
            "responsibility": "content", "source_refs": [dict(unit["source_refs"][0])],
            **({"visual_status": "BLOCKED", "runtime_verified": False} if not formal else {}),
        })
    return result


def _source_authority():
    """Load the adjacent Spec runtime even in a fresh Execute subprocess."""
    import importlib
    import sys

    scripts = Path(__file__).resolve().parents[3] / "i2h-spec/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    return importlib.import_module("source_authoritative_handoff")


def source_authoritative_context(root: Path, inventory: dict) -> dict:
    """One fresh shared read per pass; no cross-command freshness cache."""
    authority = _source_authority()
    root = Path(root).resolve(strict=True)
    report = authority.conversion_check(root)
    authority.validate_inventory(root, inventory)
    if not isinstance(report.get("source_authoritative_handoff"), dict):
        raise ValueError("reviewed page-contract proof requires an active source-authoritative handoff")
    if inventory.get("source_authoritative_handoff") != report["source_authoritative_handoff"]:
        raise ValueError("reviewed proof handoff differs from the current inventory")
    return report


def reviewed_page_contract_proof(root: Path, inventory: dict, unit: dict, state_id: str,
                                 *, report: dict | None = None) -> dict:
    """Swift/ObjC proof bounded by the current reviewed source page contract."""
    root = Path(root).resolve(strict=True)
    report = source_authoritative_context(root, inventory) if report is None else report
    if (not report.get("source_authoritative_handoff")
            or inventory.get("source_authoritative_handoff") != report["source_authoritative_handoff"]):
        raise ValueError("reviewed proof has no current source-authoritative identity")
    page = unit.get("page_id")
    row = report.get("page_contracts", {}).get(page)
    if not isinstance(row, dict):
        raise ValueError("reviewed source proof has no current page contract")
    author = json.loads((root / "spec/.i2h/spec-authoring.json").read_bytes())
    pages = [item for item in author.get("pages", []) if item.get("id") == page]
    if len(pages) != 1:
        raise ValueError("reviewed source proof has no unique current author page")
    expected_states = source_authoritative_states(row, pages[0], unit)
    matches = [item for item in expected_states if item["state_id"] == state_id]
    approved = [item for item in unit.get("required_states", []) if item.get("state_id") == state_id]
    if (len(matches) != 1 or len(approved) != 1 or matches[0]["arrival_mode"] != "source_only"
            or approved[0].get("arrival_mode") != "source_only"):
        raise ValueError("reviewed source proof requires an explicit current source_only state")
    from ios_page_contract import plan_binding, plan_page_owners
    owners = plan_page_owners(inventory["units"])
    if _contract_digest(unit.get("page_ui_contract")) != _contract_digest(plan_binding(unit, owners, row)):
        raise ValueError("reviewed proof page/output binding differs from the current contract")
    data, source = row["contract"], row["contract"]["source"]
    file, line, source_sha = source["path"], source["lines"][0], source["sha256"]
    refs = _refs(unit, approved)
    if (not any(ref.get("file") == file and ref.get("sha256") == source_sha for ref in refs)
            or sha256(confined_path(inventory_source_root(root, inventory), file).read_bytes()).hexdigest() != source_sha):
        raise ValueError("reviewed declaration file/SHA is not bound to this page")
    def rows(key):
        return [{"id": item["id"], "sha256": _contract_digest(item)} for item in data[key]]
    scope = {key: [item for item in data.get(key, {}).get("states", []) if item.get("id") == state_id]
             for key in ("safe_area", "form_layout")}
    scope["observations"] = [item for item in pages[0].get("observations", [])
                             if item.get("state_id") == state_id]
    return {
        "alternative_kind": "source_only", "proof_kind": "reviewed_page_contract",
        "state_id": state_id, "page_id": page, "source_file": file,
        "source_sha256": source_sha, "source_line": line,
        "declaration": unit["component"].removeprefix("ios."),
        "source_authoritative_handoff": deepcopy(report["source_authoritative_handoff"]),
        "reviewed_contract": {"spec": deepcopy(row["spec"]), "source": deepcopy(source),
            "sha256": _contract_digest(data), "nodes": rows("components"), "states": rows("states"),
            "actions": rows("interactions"), "state_scope_sha256": _contract_digest(scope)},
        "delivery_binding_sha256": _contract_digest(unit["page_ui_contract"]),
        "required_state_sha256": _contract_digest(approved[0]), "output": deepcopy(unit["output"]),
        "runtime_verified": False, "visual_status": "BLOCKED",
    }

def validate_source_authoritative_inventory(root: Path, inventory: dict, *, report=None) -> None:
    """Replay complete Plan state/proof scope at normal post-approval readers."""
    report = source_authoritative_context(root, inventory) if report is None else report
    if not report.get("source_authoritative_handoff"):
        raise ValueError("source-authoritative inventory has no current reviewed report")
    from ios_page_contract import plan_binding, plan_page_owners
    from source_surface_applicability import ui_contracts
    contracts = ui_contracts(report) if "source_surface" in report else report["page_contracts"]
    pages = {page["id"]: page for page in json.loads(
        (Path(root) / "spec/.i2h/spec-authoring.json").read_bytes())["pages"]}
    owners = plan_page_owners(inventory["units"])
    if set(owners) != set(contracts):
        raise ValueError("source-authoritative inventory lost a current UI contract owner")
    for page, unit in owners.items():
        if _contract_digest(unit.get("page_ui_contract")) != _contract_digest(plan_binding(unit, owners, contracts[page])):
            raise ValueError(f"{page}: current source page/output binding changed")
        expected = source_authoritative_states(contracts[page], pages[page], unit)
        if _contract_digest(unit.get("required_states")) != _contract_digest(expected):
            raise ValueError(f"{page}: current source state scope was removed, changed or downgraded")
        proofs = [reviewed_page_contract_proof(root, inventory, unit, state["state_id"], report=report)
                  for state in expected if state["arrival_mode"] == "source_only"]
        if _contract_digest(unit.get("input_alternatives")) != _contract_digest(proofs):
            raise ValueError(f"{page}: current reviewed source proof set was removed or changed")

def _source_only(unit: dict, alternative: dict, source_root: Path, *, root=None, inventory=None, report=None) -> dict:
    validate_source_only(unit, alternative, source_root, project_root=root, inventory=inventory, report=report)
    state_id = alternative["state_id"]
    alternatives = unit.setdefault("input_alternatives", [])
    if any(entry.get("state_id") == state_id for entry in alternatives):
        raise ValueError(f"duplicate source_only alternative: {state_id}")
    alternatives.append(dict(alternative))
    return {"type": "source_only", "state_id": state_id}


def _invocation_owner(swift: SwiftSource, line: int, callee: str, owner: str) -> bool:
    lines = swift.lex.code.splitlines(keepends=True)
    if not 1 <= line <= len(lines):
        return False
    offset = sum(map(len, lines[:line - 1]))
    code = lines[line - 1]
    pattern = rf"(?<![\w.]){re.escape(callee)}\s*\("
    for call in re.finditer(pattern, code):
        if re.search(r"\b(?:func|struct|class|enum|protocol|extension|actor)\s*$", code[:call.start()]):
            continue
        position = offset + call.start()
        enclosing = [item for item in swift.declarations
                     if item.get("end_offset") is not None and item["start_offset"] <= position < item["end_offset"]]
        if enclosing:
            selected = max(enclosing, key=lambda item: item["start_offset"])
            if owner in (selected["name"], selected["qualified_name"]):
                return True
    return False


def _integration(unit: dict, request: dict, units: dict[str, dict], refs: list[dict], source_root: Path) -> dict:
    proof, index = request["integration"], request.get("slot_index", 0)
    if type(index) is not int or index < 0 or not isinstance(proof, dict):
        raise ValueError("integration requires a valid slot_index and caller proof")
    if not {"caller_file", "caller_line", "callee", "expected_owner"} <= proof.keys() or (
        proof.keys() - {"caller_file", "caller_line", "callee", "expected_owner", "targethost"}
    ):
        raise ValueError("integration requires caller file, line, callee and owner")
    file, line, callee, owner = (proof[key] for key in ("caller_file", "caller_line", "callee", "expected_owner"))
    component = unit.get("component")
    if (type(line) is not int or line < 1 or not isinstance(callee, str) or not callee
            or not isinstance(owner, str) or not owner or not isinstance(component, str)
            or callee != component.removeprefix("ios.")):
        raise ValueError("caller identity must name the selected component and enclosing Swift declaration")

    integration = unit.get("integration")
    slots = integration if isinstance(integration, list) else [integration]
    if index >= len(slots) or not isinstance(slots[index], dict) or slots[index] != request.get("original_slot"):
        raise ValueError("original_slot mismatch")
    swift, digest = _verify_source(source_root, refs, file)
    if not _invocation_owner(swift, line, callee, owner):
        raise ValueError(f"callee invocation or expected owner not found at {file}:{line}")
    slot = {**slots[index], "source_ref": {"file": file, "line": line, "sha256": digest}}
    target = proof.get("targethost")
    if target is not None:
        if not isinstance(target, str) or target not in units:
            raise ValueError("targethost not in baseline")
        output = units[target].get("output", {})
        if any(not isinstance(output.get(field), str) or not output[field] for field in ("file", "symbol", "builder")):
            raise ValueError("targethost lacks the approved output file, symbol or builder")
        slot.update(host_file=output["file"], host_symbol=output["symbol"], host_builder=output["builder"])
    if isinstance(integration, list):
        integration[index] = slot
    else:
        unit["integration"] = slot
    return {"type": "integration", "caller": f"{file}:{line}", "targethost": target}


def derive_inventory(root: Path, baseline_path: Path, baseline_raw: bytes, proof_path: Path, proof_raw: bytes) -> dict:
    baseline = approved_inventory(baseline_raw)
    proof = json.loads(proof_raw)
    baseline_sha = sha256(baseline_raw).hexdigest()
    if not isinstance(proof, dict) or set(proof) != {"baseline_sha256", "requests"} or not isinstance(proof["requests"], list):
        raise ValueError("proof requires baseline_sha256 and requests")
    if proof["baseline_sha256"] != baseline_sha:
        raise ValueError("proof baseline SHA mismatch")
    candidate = deepcopy(baseline)
    units = {row["unit_id"]: row for row in candidate["units"]}
    if len(units) != len(candidate["units"]):
        raise ValueError("baseline unit IDs must be unique")
    all_refs = [ref for unit in baseline["units"] for ref in _refs(unit, unit["required_states"])]
    source_root = inventory_source_root(root, baseline)
    _source_authority().validate_inventory(root, baseline)
    from component_choices import validate_binding as validate_component_choices
    validate_component_choices(root, baseline)
    report = source_authoritative_context(root, baseline) if baseline.get("source_authoritative_handoff") else None
    applied = []
    for index, request in enumerate(proof["requests"]):
        try:
            if not isinstance(request, dict) or not isinstance(request.get("unit_id"), str) or request["unit_id"] not in units:
                raise ValueError("unknown unit_id")
            unit = units[request["unit_id"]]
            if set(request) == {"unit_id", "source_only"}:
                result = _source_only(unit, request["source_only"], source_root,
                                      root=root, inventory=candidate, report=report)
            elif "integration" in request and set(request) <= {"unit_id", "integration", "original_slot", "slot_index"}:
                result = _integration(unit, request, units, all_refs, source_root)
            else:
                raise ValueError("request must contain exactly one source_only or integration amendment")
        except (OSError, TypeError, KeyError, AttributeError, ValueError) as exc:
            raise ValueError(f"request[{index}]: {exc}") from exc
        applied.append({"unit_id": request["unit_id"], **result})
    candidate.update(status="draft", validation={"errors": []}, baseline_ancestor_sha256=baseline_sha,
                     provenance={"baseline_path": baseline_path.relative_to(root).as_posix(),
                                 "baseline_sha256": baseline_sha, "proof_path": proof_path.relative_to(root).as_posix(),
                                 "proof_sha256": sha256(proof_raw).hexdigest(), "applied_requests": applied})
    return candidate


def validate_derived_inventory(root: Path, approved: dict, proof_override: Path | None = None) -> None:
    approval, validation = approved.get("approval"), approved.get("validation")
    if (not isinstance(approval, dict) or not isinstance(approval.get("confirmation_ref"), str)
            or not approval["confirmation_ref"].strip()):
        raise ValueError("execution inventory missing approval confirmation_ref")
    if not isinstance(validation, dict) or validation.get("errors") != []:
        raise ValueError("execution inventory requires validation.errors == []")
    for field in ("candidate_sha256", "validation_receipt_sha256"):
        if not is_sha256(approval.get(field)):
            raise ValueError(f"execution inventory approval missing or invalid {field}")

    baseline = confined_path(root, CANONICAL_INVENTORY)
    ancestor = approved.get("baseline_ancestor_sha256")
    if not is_sha256(ancestor):
        raise ValueError("execution inventory missing baseline_ancestor_sha256")
    try:
        baseline_raw = baseline.read_bytes()
    except OSError as exc:
        raise ValueError("derived inventory requires the current canonical baseline") from exc
    if ancestor != sha256(baseline_raw).hexdigest():
        raise ValueError("canonical baseline ancestor SHA mismatch")
    provenance = approved.get("provenance")
    if not isinstance(provenance, dict):
        raise ValueError("execution inventory requires provenance")
    baseline_field, proof_field = provenance.get("baseline_path"), provenance.get("proof_path")
    if not isinstance(baseline_field, str) or not baseline_field or confined_path(root, baseline_field) != baseline:
        raise ValueError("provenance baseline_path must identify the canonical baseline")
    if provenance.get("baseline_sha256") != ancestor:
        raise ValueError("provenance baseline_sha256 mismatch")
    if not isinstance(proof_field, str) or not proof_field or not is_sha256(provenance.get("proof_sha256")):
        raise ValueError("provenance requires proof_path and proof_sha256")
    proof = confined_path(root, proof_field)
    if proof_override is not None and proof != proof_override:
        raise ValueError("supplied proof differs from bound proof_path")
    try:
        proof_raw = proof.read_bytes()
    except OSError as exc:
        raise ValueError(f"bound proof not found or unreadable: {proof}") from exc
    if provenance["proof_sha256"] != sha256(proof_raw).hexdigest():
        raise ValueError("proof SHA mismatch")
    try:
        expected = derive_inventory(root, baseline, baseline_raw, proof, proof_raw)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"invalid inventory resolution input: {exc}") from exc
    if approval["candidate_sha256"] != sha256(draft_bytes(expected)).hexdigest():
        raise ValueError("approval candidate_sha256 does not identify the proof-derived draft")
    expected.update(status="approved", approval=approval, validation=validation)
    if approved != expected:
        raise ValueError("replay mismatch: approved inventory differs from the proof-derived draft")
