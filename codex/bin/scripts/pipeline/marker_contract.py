#!/usr/bin/env python3
"""Shared i2h completion-marker and legacy-path contract."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 2
SOURCE_MODE = "source-authoritative"
SOURCE_STATUS = "SOURCE_READY_RUNTIME_PENDING"
SOURCE_HANDOFF = "spec/.i2h/source-authoritative-handoff.json"

# Each stage has one canonical artifact group followed by explicit legacy
# groups. Canonical paths always win when both generations are present.
STAGE_PATH_ALIASES: dict[str, tuple[tuple[str, ...], ...]] = {
    "i2h-spec": (
        ("spec/baseline/spec-complete.txt",),
        ("spec/spec-complete.txt",),
        ("spec/spec-completed.txt",),
    ),
    "i2h-plan": (
        ("spec/baseline/plans/complete.txt",),
        ("spec/baseline/plan-complete.txt",),
        ("spec/baseline/plans/plan-complete.marker",),
    ),
    "i2h-execute": (
        ("spec/execution/stage5-complete.txt", "spec/migration-report.md"),
        ("spec/execute/stage5-complete.txt", "spec/execute/migration-report.md"),
    ),
    "i2h-verify": (
        ("spec/verify-report.md",),
        ("spec/verify/verify-report.md",),
        ("spec/verify/report.md",),
    ),
    "i2h-retrospect": (
        ("spec/retrospect-complete.txt",),
        ("spec/retrospect/complete.txt",),
        ("docs/retrospect-complete.txt",),
    ),
}

# Public projections used by launchers and diagnostics.  Keep the grouped
# representation above as the source of truth because execute has a marker
# plus a report that must be present together.
CANONICAL_STAGE_PATHS: dict[str, tuple[str, ...]] = {
    stage: groups[0] for stage, groups in STAGE_PATH_ALIASES.items()
}
LEGACY_STAGE_PATHS: dict[str, tuple[tuple[str, ...], ...]] = {
    stage: groups[1:] for stage, groups in STAGE_PATH_ALIASES.items()
}
# A short alias is convenient for callers that only need to enumerate legacy
# alternatives.  The grouped ``LEGACY_STAGE_PATHS`` remains available when a
# marker consists of more than one required file.
LEGACY_PATH_ALIASES = LEGACY_STAGE_PATHS


@dataclass(frozen=True)
class StageResolution:
    stage: str
    paths: tuple[Path, ...]
    legacy: bool
    missing: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return bool(self.paths) and not self.missing

    def as_dict(self, root: Path) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "complete": self.complete,
            "legacy": self.legacy,
            "paths": [p.relative_to(root).as_posix() for p in self.paths],
            "missing": list(self.missing),
        }


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def content_hash(paths: Iterable[str | Path], root: str | Path | None = None) -> str:
    root_path = Path(root).resolve() if root else None
    rows: list[tuple[str, bytes]] = []
    for item in paths:
        path = Path(item)
        resolved = path.resolve()
        if root_path:
            try:
                name = resolved.relative_to(root_path).as_posix()
            except ValueError:
                # Callers should normally keep artifacts under ``root``.  Do
                # not silently hash two external files under the same name,
                # though; use a stable absolute path and let write_marker's
                # stricter relative_to check reject it when needed.
                name = resolved.as_posix()
        else:
            name = str(path)
        rows.append((name, path.read_bytes()))
    digest = hashlib.sha256()
    for name, data in sorted(rows):
        encoded = name.encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def normalize_hash(value: str | None) -> str | None:
    if not value:
        return None
    return str(value).strip().lower().removeprefix("sha256:")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _resolve_group(root: Path, group: tuple[str, ...]) -> tuple[tuple[Path, ...], tuple[str, ...]]:
    paths = tuple(root / rel for rel in group)
    existing = tuple(path for path in paths if path.is_file())
    missing = tuple(rel for rel, path in zip(group, paths) if not path.is_file())
    return existing, missing


def resolve_stage(root: str | Path, stage: str) -> StageResolution:
    root = Path(root).expanduser().resolve()
    if stage not in STAGE_PATH_ALIASES:
        raise ValueError(f"unknown stage: {stage}")
    groups = STAGE_PATH_ALIASES[stage]
    # If any canonical artifact exists, it owns the stage even when the group
    # is incomplete.  Falling through to an old complete alias would allow a
    # stale marker to hide a newly started canonical run.
    canonical_paths, canonical_missing = _resolve_group(root, groups[0])
    if canonical_paths:
        return StageResolution(stage, canonical_paths, False, canonical_missing)
    for index, group in enumerate(groups[1:], 1):
        paths, missing = _resolve_group(root, group)
        if paths and not missing:
            return StageResolution(stage, paths, index > 0, ())
        if paths:
            return StageResolution(stage, paths, index > 0, missing)
    return StageResolution(stage, (), False, groups[0])


def _spec_runtime(root: Path, module: str):
    """Locate the same Spec runtime in generated and installed layouts."""
    from importlib import import_module

    current = Path(__file__).resolve()
    for scripts in (current.parents[3] / "skills/i2h-spec/scripts",
                    current.parents[4] / ".agents/skills/i2h-spec/scripts",
                    root / ".agents/skills/i2h-spec/scripts"):
        if (scripts / (module + ".py")).is_file():
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            break
    else:
        raise ImportError("Spec validator is unavailable: " + module)
    return import_module(module)


def _source_handoff(root: Path) -> dict[str, Any]:
    """Use the current runtime's normal source/policy/pending replay."""
    return _spec_runtime(root, "source_authoritative_handoff").load(root)


def component_selection(root: Path) -> dict[str, Any] | None:
    """Only projects with identified replacements require the new contract."""
    state = root / "spec/.i2h/component-choices.json"
    evidence = root / "spec/.i2h/resources-inventory.json"
    facts = []
    if evidence.is_file():
        try:
            value = json.loads(evidence.read_bytes())
        except json.JSONDecodeError:
            # Legacy markers may seal an opaque Spec artifact at this alias.
            # An identified choice still requires the normal strict JSON reader.
            if state.exists() or state.is_symlink():
                raise
            value = {}
        if isinstance(value, dict) and isinstance(value.get("resources"), dict):
            facts = value["resources"].get("replacement_components", [])
            if not isinstance(facts, list):
                raise ValueError("replacement_components must be a list")
    if not state.exists() and not state.is_symlink() and not facts:
        return None
    return _spec_runtime(root, "component_choices").check(root)


def component_wait_summary(root: Path, start_ns: int, end_ns: int) -> dict[str, Any]:
    if type(start_ns) is not int or type(end_ns) is not int or end_ns < start_ns:
        raise ValueError("invalid conversion timing window")
    state = root / "spec/.i2h/component-choices.json"
    if state.exists() or state.is_symlink():
        return _spec_runtime(root, "component_choices").wait_summary(root, start_ns, end_ns)
    seconds = round((end_ns - start_ns) / 1e9, 3)
    return {"developer_wait_seconds": 0.0, "conversion_seconds": seconds,
            "raw_wall_seconds": seconds, "wait_evidence": None}


def _source_marker(root: Path, stage: str, mode: str, status: str,
                   artifacts: list, inputs_sha256: str | None) -> dict[str, Any]:
    if stage != "i2h-spec" or mode != SOURCE_MODE or status != SOURCE_STATUS:
        raise ValueError("source handoff requires the explicit i2h-spec mode/status pair")
    if sum(isinstance(row, dict) and row.get("path") == SOURCE_HANDOFF for row in artifacts) != 1:
        raise ValueError("source marker must bind the exact handoff artifact once")
    handoff = _source_handoff(root)
    if (not isinstance(handoff, dict)
            or type(handoff.get("schema_version")) is not int or handoff["schema_version"] != 1
            or handoff.get("mode") != SOURCE_MODE or handoff.get("status") != SOURCE_STATUS
            or handoff.get("source_ready") is not True or handoff.get("runtime_verified") is not False
            or normalize_hash(handoff.get("target_input_sha256")) != normalize_hash(inputs_sha256)):
        raise ValueError("source handoff readiness/input does not match the marker")
    return handoff


def write_marker(
    path: str | Path,
    stage: str,
    artifact_paths: Iterable[str | Path] = (),
    inputs_sha256: str | None = None,
    mode: str = "static-only",
    *,
    root: str | Path | None = None,
    producer: str = "i2h-run",
    fixture: bool = False,
    metadata: dict[str, Any] | None = None,
    status: str = "PASS",
) -> dict[str, Any]:
    """Write a content-addressed schema-2 marker atomically."""
    marker = Path(path)
    root_path = Path(root).expanduser().resolve() if root else marker.parent.resolve()
    resolved_marker = marker.resolve()
    artifacts: list[dict[str, str]] = []
    for item in artifact_paths:
        artifact = Path(item)
        if not artifact.is_absolute():
            artifact = root_path / artifact
        if not artifact.is_file():
            raise FileNotFoundError(artifact)
        resolved_artifact = artifact.resolve()
        if resolved_artifact == resolved_marker:
            raise ValueError(f"Marker cannot seal itself as an artifact: {artifact}")
        rel = resolved_artifact.relative_to(root_path).as_posix()
        artifacts.append({"path": rel, "sha256": file_sha256(artifact)})
    if stage == "i2h-spec" and (selection := component_selection(root_path)) is not None:
        if not selection["complete"]:
            raise ValueError("replacement_component_selection_required")
        binding = selection.get("reference")
        if binding and not any(row["path"] == binding["path"] for row in artifacts):
            artifacts.append(binding)
    if stage == 'i2h-spec' and (root_path / '.migbot/config.json').is_file():
        configured = json.loads((root_path / '.migbot/config.json').read_bytes())
        if isinstance(configured, dict) and configured.get('bundle_identity_policy') == 'source-ios-v1':
            binding = _spec_runtime(root_path, 'ios_bundle_identity').reference(root_path)
            if not any(row['path'] == binding['path'] for row in artifacts):
                artifacts.append({key: binding[key] for key in ('path', 'sha256')})
    artifacts.sort(key=lambda row: row["path"])
    if mode == SOURCE_MODE or status == SOURCE_STATUS:
        _source_marker(root_path, stage, mode, status, artifacts, inputs_sha256)
    elif status != "PASS":
        raise ValueError("write_marker status must be PASS outside explicit source mode")
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": stage,
        "status": status,
        "mode": mode,
        "producer": producer,
        "inputs_sha256": normalize_hash(inputs_sha256),
        "artifacts": artifacts,
        "content_sha256": canonical_hash(artifacts),
        # Operational fields are part of the completion contract.  Callers
        # may replace them with measured values via ``metadata``.
        "started_at": utc_now(),
        "ended_at": utc_now(),
        "queue_time_ms": 0,
        "retry_count": 0,
        "cache_hit": False,
        "usage": {},
    }
    if metadata:
        payload.update({key: value for key, value in metadata.items() if key in {
            "started_at", "ended_at", "queue_time_ms", "retry_count", "cache_hit", "usage"
        }})
    if fixture:
        payload["fixture"] = True
    marker.parent.mkdir(parents=True, exist_ok=True)
    tmp = marker.with_name(marker.name + ".tmp")
    tmp.write_text(canonical_json(payload) + "\n", encoding="utf-8")
    tmp.replace(marker)
    return payload


def read_marker(path: str | Path) -> dict[str, Any]:
    marker = Path(path)
    try:
        value = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"schema_version": 0, "status": "legacy", "error": str(exc)}
    return value if isinstance(value, dict) else {"schema_version": 0, "status": "legacy"}


def validate_marker(
    path: str | Path,
    stage: str,
    expected_hash: str | None = None,
    *,
    allow_legacy: bool = True,
    root: str | Path | None = None,
) -> dict[str, Any]:
    marker = Path(path)
    result: dict[str, Any] = {
        "stage": stage,
        "path": str(marker),
        "valid": False,
        "legacy": False,
        "errors": [],
        "warnings": [],
    }
    if not marker.is_file():
        result["errors"].append("marker_missing")
        return result
    payload = read_marker(marker)
    schema = payload.get("schema_version", 0)
    if schema == 0:
        if allow_legacy and marker.read_text(encoding="utf-8", errors="ignore").strip():
            result["legacy"] = True
            result["warnings"].append("legacy_marker_unhashed")
            return result
        result["errors"].append("marker_not_json")
        return result
    if schema not in (1, SCHEMA_VERSION):
        result["errors"].append("marker_schema_unsupported")
    if payload.get("stage") != stage:
        result["errors"].append("marker_stage_mismatch")
    source_mode = payload.get("mode") == SOURCE_MODE or payload.get("status") == SOURCE_STATUS
    if not source_mode and payload.get("status") not in ("PASS", "complete", "COMPLETED"):
        result["errors"].append("marker_status_invalid")
    actual = normalize_hash(payload.get("inputs_sha256") or payload.get("input_sha256"))
    expected = normalize_hash(expected_hash)
    if not actual:
        result["errors"].append("marker_hash_missing")
    elif expected and actual != expected:
        result["errors"].append("marker_hash_mismatch")
    if schema == SCHEMA_VERSION:
        artifacts = payload.get("artifacts", [])
        if not isinstance(artifacts, list):
            result["errors"].append("artifacts_invalid")
        else:
            if payload.get("content_sha256") != canonical_hash(artifacts):
                result["errors"].append("marker_content_hash_mismatch")
            if root:
                root_path = Path(root).expanduser().resolve()
                resolved_marker = marker.resolve()
                for item in artifacts:
                    if not isinstance(item, dict) or not item.get("path") or not item.get("sha256"):
                        result["errors"].append("artifact_record_invalid")
                        continue
                    artifact = root_path / str(item["path"])
                    resolved_artifact = artifact.resolve()
                    try:
                        resolved_artifact.relative_to(root_path)
                    except ValueError:
                        result["errors"].append("artifact_outside_root")
                        continue
                    if resolved_artifact == resolved_marker:
                        result["errors"].append("artifact_marker_self_reference")
                        continue
                    observed = file_sha256(artifact) if artifact.is_file() else None
                    expected_artifact = normalize_hash(item["sha256"])
                    if observed != expected_artifact or observed is None:
                        code = "artifact_missing" if observed is None else "artifact_hash_mismatch"
                        result["errors"].append(code)
                        result.setdefault("artifact_findings", []).append({
                            "code": code, "path": item["path"],
                            "expected_sha256": expected_artifact, "actual_sha256": observed,
                        })
    else:
        result["legacy"] = True
        result["warnings"].append("legacy_marker_schema")
    if source_mode:
        try:
            if schema != SCHEMA_VERSION or root is None:
                raise ValueError("source marker needs schema 2 and the explicit project root")
            handoff = _source_marker(Path(root).expanduser().resolve(), payload.get("stage"),
                                     payload.get("mode"), payload.get("status"),
                                     payload.get("artifacts", []), actual)
        except (OSError, ValueError, ImportError, TypeError, KeyError) as exc:
            result["errors"].append("source_handoff_invalid")
            result["source_handoff_diagnostic"] = str(exc)
        else:
            result.update({"mode": SOURCE_MODE, "status": SOURCE_STATUS,
                           "source_conversion_ready": True, "runtime_acceptance_complete": False,
                           "source_authoritative_handoff": {"path": SOURCE_HANDOFF,
                               "sha256": file_sha256(Path(root) / SOURCE_HANDOFF)},
                           "source_authoritative_pending": handoff["pending"]})
    # Schema-1 markers remain readable for migration diagnostics, but they do
    # not carry content-addressed evidence and therefore cannot satisfy a
    # stage completion gate.  Callers that want to permit them can inspect
    # ``legacy`` and rewrite with write_marker().
    result["valid"] = not result["errors"] and schema == SCHEMA_VERSION
    if source_mode and not result["valid"]:
        result["source_conversion_ready"] = False
    return result


def stage_status(
    root: str | Path,
    stage: str,
    expected_hash: str | None = None,
    *,
    allow_legacy: bool = True,
) -> dict[str, Any]:
    root_path = Path(root).expanduser().resolve()
    resolution = resolve_stage(root_path, stage)
    result = resolution.as_dict(root_path)
    if not resolution.complete:
        result.update({"valid": False, "errors": ["required_artifact_missing"]})
        return result
    checked = validate_marker(
        resolution.paths[0], stage, expected_hash,
        allow_legacy=allow_legacy, root=root_path,
    )
    # A schema-2 marker in an old path is still content-addressed, so it can
    # advance in compatibility mode while emitting a migration warning.  The
    # strict launcher mode rejects that path and asks the caller to rewrite it
    # under the canonical location.  Schema-1/text markers remain readable
    # for diagnostics but never advance because they carry no content hash.
    legacy_path_blocked = resolution.legacy and not allow_legacy
    warnings = list(dict.fromkeys([*checked.get("warnings", []), *(["legacy_marker_path"] if resolution.legacy else [])]))
    errors = list(checked.get("errors", []))
    if legacy_path_blocked:
        errors = list(dict.fromkeys([*errors, "legacy_marker_path_disallowed"]))
    result.update({
        "valid": checked["valid"] and not checked.get("legacy") and not legacy_path_blocked,
        "legacy": resolution.legacy or checked.get("legacy", False),
        "marker": checked,
        "warnings": warnings,
        "errors": errors,
    })
    if checked.get("artifact_findings"):
        result["artifact_findings"] = checked["artifact_findings"]
    if "source_conversion_ready" in checked:
        for key in ("mode", "status", "source_conversion_ready", "runtime_acceptance_complete",
                    "source_authoritative_handoff", "source_authoritative_pending", "source_handoff_diagnostic"):
            if key in checked:
                result[key] = checked[key]
        result["source_conversion_ready"] = bool(result["valid"] and checked["source_conversion_ready"])
    return result


if __name__ == "__main__":
    sys.exit("marker_contract.py is a library module. Import write_marker or run the stage entry point.")
