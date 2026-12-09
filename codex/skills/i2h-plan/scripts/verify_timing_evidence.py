"""Project replayed Verify evidence onto the local timing measurement."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from native_app_transition import restored_session
from native_camera_lifecycle import CONTRACT as CAMERA_LIFECYCLE
from native_file_evidence import _ref as checked_ref, _relative
from native_first_install_camera import CONTRACT as FIRST_INSTALL_CAMERA
from native_first_install_notification import CONTRACT as FIRST_INSTALL_NOTIFICATION
from native_motion_evidence import CONTRACT as BOUNDED_ANNULAR_MOTION
from native_motion_evidence import COUNTDOWN_CONTRACT
from native_screen_recording import CONTRACT as NATIVE_SCREEN_RECORDING
from native_system_appearance import CONTRACT as SYSTEM_APPEARANCE


TIMING_BASIS = "local_native_artifact_times_and_initial_receipt_identities"
PROOF_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError)


def _canonical(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _identity(value: dict) -> str | None:
    if (value.get('status') == 'PROTECTED_WIDGET_LIFECYCLE_HOST_TERMINAL_AND_RESTORED'
            and all(isinstance(value.get(key), str) and value[key] for key in ('run_id', 'device', 'bundle'))
            and isinstance(value.get('candidate_installation'), dict) and value.get('widget_host_result')):
        return _canonical(['desktop_form_refresh', value['device'], value['bundle'], value['run_id']])
    if (restored_session(value) and isinstance(value.get('candidate_installation'), dict)
            and isinstance(value.get('commands'), list)
            and all(isinstance(value.get(key), str) and value[key] for key in ('run_id', 'device', 'bundle'))):
        return _canonical(['protected_app_transition', value['device'], value['bundle'], value['run_id']])
    if (type(value.get('schema_version')) is int and value['schema_version'] == 1 and value.get('status') == 'COMPLETE'
            and isinstance(value.get('frames'), dict) and value['frames']
            and isinstance(value.get('commands'), list) and value['commands']
            and isinstance(value.get('candidate_installation'), dict)
            and all(isinstance(value.get(key), str) and value[key] for key in ('run_id', 'device', 'bundle'))
            and re.fullmatch(r'127\.0\.0\.1:[1-9][0-9]{3,4}', value['device'])
            and 1024 <= int(value['device'].rsplit(':', 1)[-1]) <= 65535
            and re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value['run_id'])):
        return _canonical(['isolated_first_install', value['device'], value['bundle'], value['run_id']])
    if (isinstance(value.get("capture_run_id"), str) and value.get("capture_run_id")
            and isinstance(value.get("device_id"), str) and value.get("frames")):
        return _canonical(["visual", value["device_id"], value["capture_run_id"]])
    if (isinstance(value.get("planned_cases"), list) and isinstance(value.get("cases"), dict)
            and all(isinstance(value.get(key), str) for key in ("hap_sha256", "device"))):
        return _canonical(["uitest", value])
    if all(isinstance(value.get(key), str) for key in ("app_hap_sha256", "test_hap_sha256", "log_sha256", "device")):
        return _canonical(["hypium", value])
    return None


def initial_receipts(root: Path) -> list[str]:
    """Retain native identities known at Spec start even if files are copied or relocated."""
    spec = root / "spec"
    if spec.resolve() != spec:
        raise ValueError("the timing evidence directory is outside the project")
    seen = set()

    def on_error(error):
        raise error

    for dirpath, _, filenames in os.walk(spec, onerror=on_error) if spec.is_dir() else ():
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() != ".json" or path.is_symlink() or not path.is_file():
                continue
            try:
                row = json.loads(path.read_bytes())
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(row, dict) and (identity := _identity(row)):
                seen.add(identity)
    return sorted(seen)


def visual_counts(replay: dict) -> dict:
    return {"status": replay["status"], "pair_total": replay["required_pairs"],
            "pair_counts": dict(Counter(row["verdict"] for row in replay["pairs"]))}


def behavior_counts(report: dict) -> dict:
    return {"status": report["status"], "scope_basis": report["scope"]["basis"],
            "scenario_total": report["scenario_total"], "criterion_total": report["criterion_total"],
            "counts": report["counts"]}


def _ref(base: Path, row: dict, *, native=False) -> dict:
    return {"path": str(base / row["path"]), "sha256": row["sha256"].removeprefix("sha256:"), "native": native}


def _read_checked(ref: dict):
    path = Path(ref["path"])
    before = path.stat()
    raw = path.read_bytes()
    after = path.stat()
    if (not path.is_file() or sha256(raw).hexdigest() != ref["sha256"]
            or (before.st_ino, before.st_mtime_ns, before.st_ctime_ns) !=
            (after.st_ino, after.st_mtime_ns, after.st_ctime_ns)):
        raise ValueError("raw timing artifact changed")
    return raw, after


def visual_artifacts(root: Path, archive: str, report_sha256: str, passed_pairs: set[str]) -> list[dict]:
    """Bind device evidence and leave source baseline and appearance judgement reuse alone."""
    spec = root / "spec"
    report = {"path": str(root / archive / "comparison-report.json"), "sha256": report_sha256.removeprefix("sha256:")}
    raw, _ = _read_checked(report)
    items = []
    for row in json.loads(raw)["pairs"]:
        if row["pair_id"] not in passed_pairs:
            continue
        receipt = _ref(spec, row["arrival_receipt"], native=True)
        original, _ = _read_checked(receipt)
        confirmed = json.loads(original)
        frames = confirmed["frames"]
        if not frames or not _identity(confirmed):
            raise ValueError("visual timing requires native arrival identity and bound frames")
        items.extend((receipt, _ref(spec, confirmed["landing_evidence"])))
        for frame in frames:
            items.extend(_ref(spec, frame[key]) for key in ("harmony_png", "harmony_xml"))
    return items


def _bound_artifact(prefix: Path, reference: dict, artifacts: list[dict]) -> dict:
    if not _relative(reference['path']):
        raise ValueError('native timing input is not project-relative')
    bound = {**reference, 'path': (prefix / reference['path']).as_posix()}
    if bound not in artifacts:
        raise ValueError('native timing input is absent from replayed artifacts')
    return bound


def _enveloped_host_artifacts(root, proof):
    envelope, binding = checked_ref(root, proof['binding'])
    if envelope['contract'] != proof['contract']:
        raise ValueError('native timing binding has a different contract')
    items = [_ref(root, binding)]
    if proof['contract'] == COUNTDOWN_CONTRACT:
        if any(envelope[key] != proof[key] for key in ('motion_criterion_id', 'motion_criterion_sha256')):
            raise ValueError('countdown timing refers to a different motion criterion')
        envelope, binding = checked_ref(root, proof['motion_binding'])
        if (envelope['contract'] != BOUNDED_ANNULAR_MOTION
                or envelope['criterion_sha256'] != proof['motion_criterion_sha256']):
            raise ValueError('countdown timing refers to a different motion binding')
        items.append(_ref(root, binding))
    prefix = Path(binding['path']).parent
    if proof['contract'] in {BOUNDED_ANNULAR_MOTION, COUNTDOWN_CONTRACT}:
        for mode in ('enabled', 'disabled'):
            capture = proof['captures'][mode]
            artifacts = capture['artifacts']
            recording, ref = checked_ref(root / prefix, envelope['captures'][mode]['recording'])
            if (recording['contract'] != NATIVE_SCREEN_RECORDING
                    or recording['video']['sha256'] != capture['recording_sha256']):
                raise ValueError('timing recording differs from the replayed capture')
            manifest = _bound_artifact(prefix, ref, artifacts)
            directory = Path(manifest['path']).parent
            _bound_artifact(directory, recording['video'], artifacts)
            transcript = _bound_artifact(directory, recording['transcript'], artifacts)
            items.extend(_ref(root, artifact, native=artifact == transcript) for artifact in artifacts)
    else:
        artifacts = proof['artifacts']
        transcript = _bound_artifact(prefix, envelope['transcript'], artifacts)
        items.extend(_ref(root, artifact, native=artifact == transcript) for artifact in artifacts)
    return items


def _host_artifacts(root: Path, proof: dict) -> list[dict]:
    if proof['contract'] in {FIRST_INSTALL_CAMERA, FIRST_INSTALL_NOTIFICATION, CAMERA_LIFECYCLE,
                            BOUNDED_ANNULAR_MOTION, COUNTDOWN_CONTRACT}:
        return _enveloped_host_artifacts(root, proof)
    artifacts = proof['artifacts']
    if proof['contract'] == SYSTEM_APPEARANCE:
        # The historical appearance proof pins installation provenance and the
        # transcript through its flow rather than separate top-level fields.
        envelope, binding = checked_ref(root, proof['binding'])
        if envelope['contract'] != SYSTEM_APPEARANCE:
            raise ValueError('appearance timing binding has a different contract')
        prefix = Path(binding['path']).parent
        flow, flow_ref = checked_ref(root / prefix, envelope['flow'])
        bound_flow = {**flow_ref, 'path': (prefix / flow_ref['path']).as_posix()}
        transcript = {**flow['transcript'], 'path': (prefix / flow['transcript']['path']).as_posix()}
        if bound_flow not in artifacts or transcript not in artifacts:
            raise ValueError('appearance timing flow or transcript is absent from replayed artifacts')
        references = [_ref(root, binding)]
    else:
        transcript = proof['transcript']
        references = [_ref(root, proof['binding']), _ref(root, proof['install'])]
    return [*references, _ref(root, transcript, native=True),
            *(_ref(root, ref) for ref in artifacts if ref != transcript)]


def behavior_artifacts(report: dict, root: Path | None = None) -> list[dict]:
    """Use winning scenario runs and original assertion layouts from formal replay."""
    def original(row: dict):
        return _ref(Path(), row, native=True)

    items = [original(row["run"]) for row in report["scenarios"] if row["status"] == "PASS"]
    for criterion in report["criteria"]:
        if host := criterion.get('native_host_evidence'):
            if root is None:
                raise ValueError('protected session timing requires the project root')
            items.extend(_host_artifacts(root, host))
        for evidence in criterion.get("evidence", []):
            run = original(evidence.get("run") or criterion["run"])
            directory = Path(run["path"]).parent
            items.extend((run, _ref(directory, evidence)))
            for kind in ('native_file', 'native_inspector', 'native_visual'):
                if kind not in evidence:
                    continue
                proof = evidence[kind]
                items.extend(_ref(directory, proof[name], native=True) for name in ('transcript', 'legacy_ui'))
                items.extend(_ref(directory, proof[name]) for name in (
                    'receipt', 'observations', 'capture', 'before_layout', 'after_layout', 'image',
                ) if name in proof)
    if hypium := report.get("hypium_evidence"):
        run = original(hypium["run"])
        items.extend((run, {"path": str(Path(run["path"]).with_name("hypium.log")),
                            "sha256": hypium["log_sha256"], "native": False}))
    return items


def check_window(root: Path, artifacts: list[dict], initial: list[str] | None, since: int, until: int) -> dict:
    """Use unchanged raw bytes with local file times and reject already-known execution identities."""
    result = {"basis": TIMING_BASIS, "checked_artifacts": 0, "native_receipts": 0,
              "preexisting": 0, "unknown": 0}
    if initial is None or not artifacts:
        return {**result, "status": "unknown"}
    seen = set(initial)
    unique = {(ref["path"], ref["sha256"], ref["native"]): ref for ref in artifacts}
    for ref in unique.values():
        try:
            if not Path(ref["path"]).resolve(strict=True).is_relative_to(root / "spec"):
                raise ValueError("artifact is outside the measured evidence tree")
            raw, stat = _read_checked(ref)
            identity = _identity(json.loads(raw)) if ref["native"] else None
            if ref["native"] and identity is None:
                raise ValueError("native timing receipt does not identify the execution")
        except PROOF_ERRORS:
            result["unknown"] += 1
            continue
        result["checked_artifacts"] += 1
        result["native_receipts"] += bool(identity)
        if identity in seen or min(stat.st_mtime_ns, stat.st_ctime_ns) < since:
            result["preexisting"] += 1
        elif max(stat.st_mtime_ns, stat.st_ctime_ns) > until:
            result["unknown"] += 1
    status = "current"
    if result["preexisting"]:
        status = "preexisting"
    elif result["unknown"] or not result["native_receipts"]:
        status = "unknown"
    return {**result, "status": status}
