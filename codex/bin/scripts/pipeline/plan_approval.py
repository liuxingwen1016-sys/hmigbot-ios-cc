"""Project-local, content-bound approval for the Codex Plan stage."""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
import sys
from uuid import UUID

from marker_contract import (
    CANONICAL_STAGE_PATHS, STAGE_PATH_ALIASES, canonical_hash, file_sha256, normalize_hash, utc_now, write_marker,
)
from run_codex_task import save


STATE = ".migbot/plan-approval.json"
DELIVERY = "spec/baseline/ui-delivery-approved.json"
PLAN_DIRECTORY = "spec/baseline/plans"
PLAN_MARKER = CANONICAL_STAGE_PATHS["i2h-plan"][0]
INDEX_FILES = ("spec/.i2h/requirements-index.json", "spec/.i2h/plan-coverage.json")
SUMMARY = f"{PLAN_DIRECTORY}/plan-approval.md"
REVIEW_FILES = (
    f"{PLAN_DIRECTORY}/ui-plan.md", f"{PLAN_DIRECTORY}/feature-plan.md",
    f"{PLAN_DIRECTORY}/base-plan.md", f"{PLAN_DIRECTORY}/coverage-matrix.md",
    SUMMARY, DELIVERY, "spec/decision-ledger.md", "spec/placeholder-registry.md",
    *INDEX_FILES,
    f"{PLAN_DIRECTORY}/acceptance-plan.json",
)
MUTABLE = {"spec/decision-ledger.md", "spec/placeholder-registry.md"}
PHASES = {"preparing", "pending", "revision_requested", "committing", "approved"}


def local_path(root: Path, relative: str) -> Path:
    path = root / relative
    if Path(relative).is_absolute() or not path.is_relative_to(root) or path.resolve() != path:
        raise ValueError(f"manual Plan approval path must be a regular project path: {relative}")
    return path


def load(root: Path) -> dict | None:
    path = local_path(root, STATE)
    if not path.exists():
        return None
    value = json.loads(path.read_bytes())
    if (not isinstance(value, dict) or value.get("schema_version") != 1
            or value.get("project_root") != str(root) or value.get("scope") not in {"full", "static-only"}
            or value.get("status") not in PHASES or str(UUID(value.get("run_id", ""))) != value["run_id"]):
        raise ValueError("invalid manual Plan approval state")
    return value


def store(root: Path, policy: dict) -> None:
    save(local_path(root, STATE), policy)


def review_status(policy: dict) -> dict:
    return {key: policy[key] for key in ("run_id", "scope", "status", "candidate", "revision", "confirmation")
            if key in policy}


def remember_spec(root: Path, state: dict, policy: dict) -> dict:
    """Retain the validated Spec marker before Plan updates its handoff files."""
    marker = state["stages"][0]["checks"]["marker"]
    if marker["valid"]:
        policy = {**policy, "spec_marker_sha256": file_sha256(local_path(root, marker["paths"][0]))}
        store(root, policy)
    return policy


def reviewed_spec_handoff(root: Path, marker: dict, policy: dict) -> bool:
    paths = marker["paths"]
    return bool(paths and policy.get("spec_marker_sha256")
                and file_sha256(local_path(root, paths[0])) == policy["spec_marker_sha256"])


def check(root: Path, policy: dict) -> dict:
    """Scope the normal admission check without changing the Plan validators."""
    result = {"complete": False, "status": policy["status"], "path": STATE, "errors": []}
    if policy["status"] != "approved":
        result["errors"].append("manual_plan_approval_required")
        return result
    marker = local_path(root, PLAN_MARKER)
    if not marker.is_file() or file_sha256(marker) != policy.get("approved_marker_sha256"):
        result["errors"].append("manual_plan_approval_marker_changed")
    candidate = policy["candidate"]
    if (candidate["sha256"] != canonical_hash(candidate["snapshot"])
            or policy.get("confirmation", {}).get("candidate_sha256") != candidate["sha256"]):
        result["errors"].append("manual_plan_approval_candidate_invalid")
    if not policy.get("execute_admitted"):
        for relative in MUTABLE:
            path = local_path(root, relative)
            if not path.is_file() or file_sha256(path) != candidate["snapshot"]["artifacts"].get(relative):
                result["errors"].append(f"manual_plan_approval_reviewed_file_changed: {relative}")
    result["complete"] = not result["errors"]
    return result


def _approved_delivery(root: Path, scope: str, reference: str, target_hash: str) -> dict:
    installed = root / ".agents/skills"
    for skill in ("i2h-plan", "i2h-spec"):
        scripts = str(installed / skill / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
    from ui_delivery import approve
    from pipeline_resume import validate_delivery
    from ui_state_ownership import review
    from validate_plan_schema1 import validate_plan_outputs
    from acceptance_plan import DEFAULT_PLAN, configured_scenario_scope, require_scenario_scope
    from platform_capability_plan import load as load_platform_plan

    outputs = validate_plan_outputs(root)
    if not outputs["complete"]:
        raise ValueError("Plan draft outputs are incomplete: " + "; ".join(outputs["errors"]))
    checked = validate_delivery(root, target_hash, require_runtime_plan=scope == "full")
    if checked["path"] != DELIVERY:
        raise ValueError("manual review requires the canonical schema-2 UI delivery")
    if errors := [error for error in checked["errors"] if error != "schema2_delivery_not_approved"]:
        raise ValueError("Plan draft UI delivery is incomplete: " + "; ".join(errors))
    inventory = checked["inventory"]
    if inventory.get("status") not in {"draft", "validated", "approved"}:
        raise ValueError("manual review requires a schema-2 UI delivery candidate")
    if normalize_hash(inventory["target_input_sha256"]) != target_hash:
        raise ValueError("Plan draft is for a different Spec input")
    if (root / PLAN_DIRECTORY / "platform-capabilities.json").exists():
        load_platform_plan(root, require_approved=True)
    if (expected := configured_scenario_scope(root)) is not None:
        require_scenario_scope(json.loads((root / DEFAULT_PLAN).read_bytes()), expected)
    result = approve(root, inventory, reference, require_runtime_plan=scope == "full")
    ownership = review(root, result)
    if ownership["status"] != "PASS":
        raise ValueError("Plan draft UI ownership is invalid: " + json.dumps(ownership["errors"], ensure_ascii=False))
    return result


def require_current_source(root: Path, source: Path, target_hash: str) -> None:
    scripts = str(root / ".agents/skills/i2h-spec/scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from ui_evidence import scan_resources, source_digest

    _, inputs = scan_resources(source)
    if not target_hash or source_digest(source, inputs) != target_hash:
        raise ValueError("confirmed iOS inputs changed since the current Spec; update Spec before approving Plan")


def make_candidate(root: Path, source: Path, state: dict, policy: dict) -> dict:
    spec = state["stages"][0]
    if not spec["complete"]:
        raise ValueError("current Spec must pass before reviewing Plan")
    target_hash = state["target_input_sha256"]
    paths = set(REVIEW_FILES)
    paths.update(spec["checks"]["marker"]["paths"])
    directory = local_path(root, PLAN_DIRECTORY)
    for path in directory.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise ValueError(f"manual Plan approval rejects linked input: {rel}")
        if path.is_file() and (rel,) not in STAGE_PATH_ALIASES["i2h-plan"] and not path.name.startswith("."):
            paths.add(rel)
    artifacts = {name: file_sha256(local_path(root, name)) for name in sorted(paths)}
    snapshot = {"run_id": policy["run_id"], "scope": policy["scope"], "source": str(source),
                "target_input_sha256": target_hash, "artifacts": artifacts}
    return {"sha256": canonical_hash(snapshot), "snapshot": snapshot}


def prepare(root: Path, source: Path, preflight: dict, policy: dict) -> dict:
    require_current_source(root, source, preflight["target_input_sha256"])
    candidate = make_candidate(root, source, preflight, policy)
    if not local_path(root, SUMMARY).read_text(encoding="utf-8").strip():
        raise ValueError("manual Plan review summary is empty")
    _approved_delivery(root, policy["scope"], "preview:manual-plan", preflight["target_input_sha256"])
    if candidate != make_candidate(root, source, preflight, policy):
        raise ValueError("Plan candidate changed during validation")
    if policy.get("revision", {}).get("candidate_sha256") == candidate["sha256"]:
        raise ValueError("requested revision has not changed the reviewed Plan")
    pending = {**policy, "status": "pending", "candidate": candidate}
    for key in ("confirmation", "approved_marker_sha256", "execute_admitted"):
        pending.pop(key, None)
    store(root, pending)
    return pending


def _prospective_delivery(root: Path, policy: dict, candidate: dict) -> dict:
    reference = f"manual-plan:{policy['run_id']}:{candidate['sha256']}"
    approved = _approved_delivery(root, policy["scope"], reference, candidate["snapshot"]["target_input_sha256"])
    approved["approval"]["candidate_sha256"] = candidate["snapshot"]["artifacts"][DELIVERY]
    approved["approval"]["manual_plan_candidate_sha256"] = candidate["sha256"]
    return approved


def commit(root: Path, source: Path, preflight: dict, policy: dict, digest: str | None = None) -> dict:
    candidate = policy["candidate"]
    require_current_source(root, source, preflight["target_input_sha256"])
    current = make_candidate(root, source, preflight, policy)
    if policy["status"] == "pending":
        if digest != candidate["sha256"] or current != candidate:
            raise ValueError("Plan candidate changed or digest is stale; refresh the review before approving")
    elif policy["status"] != "committing" or (digest is not None and digest != candidate["sha256"]):
        raise ValueError("no matching pending Plan approval")

    approved = _prospective_delivery(root, policy, candidate)
    approved_sha = sha256((json.dumps(approved, ensure_ascii=False, indent=2) + "\n").encode("utf-8")).hexdigest()
    if current != make_candidate(root, source, preflight, policy):
        raise ValueError("Plan artifacts changed during approval")
    if policy["status"] == "pending":
        policy = {**policy, "status": "committing", "confirmation": {
            "candidate_sha256": digest, "approved_delivery_sha256": approved_sha,
            "recorded_at": utc_now(), "source": "explicit-cli",
        }}
        store(root, policy)
    elif approved_sha != policy["confirmation"].get("approved_delivery_sha256"):
        raise ValueError("approved UI output differs from the recorded confirmation")

    inventory = local_path(root, DELIVERY)
    observed = current["snapshot"]
    reviewed = candidate["snapshot"]
    # If interrupted after replacing the UI inventory, accept precisely the
    # bytes this same confirmation would write and re-seal the normal marker.
    if file_sha256(inventory) == approved_sha:
        observed["artifacts"][DELIVERY] = reviewed["artifacts"][DELIVERY]
    if observed != reviewed:
        raise ValueError("Plan artifacts changed after confirmation; request another review")
    save(inventory, approved)
    artifacts = [rel for rel in reviewed["artifacts"]
                 if rel == DELIVERY or rel.startswith(PLAN_DIRECTORY + "/") or rel in INDEX_FILES]
    # Approval also records the reviewed ledger and registry. The normal Plan
    # marker covers executable Plan outputs, which remain immutable in Execute.
    marker = local_path(root, PLAN_MARKER)
    sealed = write_marker(marker, "i2h-plan", artifacts, reviewed["target_input_sha256"], policy["scope"],
                          root=root, producer="i2h-run-manual-plan")
    expected = {rel: reviewed["artifacts"][rel] for rel in artifacts}
    expected[DELIVERY] = approved_sha
    if {row["path"]: row["sha256"] for row in sealed["artifacts"]} != expected:
        raise ValueError("Plan artifacts changed while sealing the approved marker")
    completed = {**policy, "status": "approved", "approved_marker_sha256": file_sha256(marker)}
    completed["approvals"] = [*completed.get("approvals", []),
                              {"candidate": candidate, **policy["confirmation"],
                               "marker_sha256": completed["approved_marker_sha256"]}]
    store(root, completed)
    return completed
