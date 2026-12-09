"""Apply current iOS scope to a distinct FV-1 result, keeping native reports intact."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from uuid import uuid4
from arkui_sdk_events import SDK_DIGEST, SDK_PATH, event_dispositions
from ios_resource_initial_values import APPROVAL, resource_dispositions
from loop_comparison import VERDICT_STATUS, comparison_input, incomplete, incomplete_path


HERE = Path(__file__).resolve().parent
INVENTORY = "spec/baseline/ui-delivery-approved.json"
INDEX = "spec/execution/ui-inputs/index.json"
PLAN = "spec/baseline/plans/complete.txt"
DETECTORS = {"arkui-safety", "audit", "icon", "immersive", "ledger", "orphans"}
IMMERSIVE = ["__immersive__", 0, "pipeline-immersive-fail"]
ICON = ["__icon_sizing__", 0, "icon-autofix-error"]
ICON_NONZERO_EXIT = "RuntimeError: icon_autofix 异常退出（exit 1）；本项未完成，不得视为通过"
ICON_LOADER_ABORT = "RuntimeError: icon_autofix 异常退出（exit -6）；本项未完成，不得视为通过"
NATIVE_STDERR = "detector-stderr.log"


def _icon_detector_unavailable(error):
    return isinstance(error, str) and (
        error == ICON_NONZERO_EXIT
        or (error.startswith("RuntimeError: icon_autofix 超时") and "ARKTS_DETECTOR_TIMEOUT_S" in error)
    )


def _icon_loader_denied(error, stderr):
    if sys.platform != "darwin" or error != ICON_LOADER_ABORT:
        return False
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    distribution = HERE.parents[1] / f"arkts-icon-sizing/scripts/bin/macos-{arch}/_entry.dist"
    if distribution != distribution.resolve():
        return False
    executable = re.escape(str(distribution / "_entry.bin"))
    library = re.escape(str(distribution / "Python"))
    identity = r"<[0-9A-Fa-f-]+>"
    return bool(re.search(
        rf"(?m)^dyld\[\d+\]: Library not loaded: @executable_path/Python\n"
        rf"[ \t]+Referenced from: {identity} {executable}\n"
        rf"[ \t]+Reason: tried: '{library}' \(code signature in {identity} '{library}' "
        r"not valid for use in process: library load disallowed by system policy\)",
        stderr,
    ))


def _stderr_excerpt(path):
    with path.open("rb") as original:
        original.seek(-min(path.stat().st_size, 32_768), 2)
        return original.read().decode("utf-8", errors="replace")


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, payload):
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def source_root(root, config):
    return (root / Path(config["ios"]).expanduser()).resolve(strict=True)


def current_scope(root):
    """Return the exact Plan approval and product snapshot, or no iOS authority."""
    skills = HERE.parents[1]
    for name in ("i2h-plan", "i2h-spec", "i2h-execute"):
        sys.path.insert(0, str(skills / name / "scripts"))
    from pipeline_resume import stage_status, target_input_hash, validate_delivery
    from ui_evidence import scan_resources, source_digest as ios_digest
    from lib.stage1_contract import source_digest, source_input_files

    config_path = root / ".migbot/config.json"
    if config_path.resolve() != config_path:
        return None
    config = read(config_path)
    if (config.get("confirmed") is not True or not config.get("ios") or config.get("android")
            or config.get("source_platform", "ios") != "ios"
            or (root / config.get("harmonyos", ".")).resolve() != root):
        return None
    source = source_root(root, config)
    inventory_path, plan_path, index_path = (root / name for name in (INVENTORY, PLAN, INDEX))
    if any(path.resolve() != path for path in (inventory_path, plan_path, index_path)):
        return None
    plan, inventory = read(plan_path), read(inventory_path)
    approval = inventory.get("approval") or {}
    confirmation = approval.get("confirmation_ref")
    if (inventory.get("status") != "approved" or inventory.get("scope") != "full_ui"
            or approval.get("scope") != "full_ui" or not isinstance(confirmation, str) or not confirmation.strip()
            or Path(inventory.get("source_project_root", "")).resolve() != source
            or plan.get("schema_version") != 2 or plan.get("mode") != "full" or plan.get("fixture") is True):
        return None
    inventory_sha = digest(inventory_path)
    if not any(row.get("path") == INVENTORY and row.get("sha256") == inventory_sha
               for row in plan.get("artifacts", [])):
        return None
    values_path = root / APPROVAL
    values = None
    if values_path.is_file() and values_path.resolve() == values_path:
        values_sha256 = digest(values_path)
        if any(row.get("path") == APPROVAL and row.get("sha256") == values_sha256
               for row in plan.get("artifacts", [])):
            values = {"sha256": values_sha256, "confirmation_ref": confirmation}
    index_sha = None
    if index_path.exists():
        index = read(index_path)
        if index.get("schema_version") != 2 or index.get("inventory_source") != {
            "path": INVENTORY, "sha256": inventory_sha,
        }:
            return None
        index_sha = digest(index_path)
    target = target_input_hash(root)
    if not target or not stage_status(root, "i2h-plan", target, allow_legacy=False)["valid"]:
        return None
    _, inputs = scan_resources(source)
    if ios_digest(source, inputs) != target or not validate_delivery(root, target, require_runtime_plan=True)["complete"]:
        return None
    units = inventory["units"]
    if not units or any(type(unit.get("needs_immersive_safearea")) is not bool for unit in units):
        return None
    standard_safearea = all(unit["needs_immersive_safearea"] is False for unit in units)
    product = source_digest(root)
    arkts_files = [path for path in source_input_files(root) if path.suffix.lower() in {".ets", ".ts"}]
    ets_outputs = {path.relative_to(root).as_posix() for path in arkts_files if path.suffix.lower() == ".ets"}
    if not ets_outputs or any(unit["output"]["file"] not in ets_outputs for unit in units
                              if unit.get("required") is not False):
        return None
    no_static_image = bool(arkts_files) and all(
        not re.search(r"\bImage\b|\\u(?:\{|[0-9A-Fa-f]{4})", path.read_text(encoding="utf-8"))
        for path in arkts_files
    )
    if source_digest(root) != product:
        return None
    return {"inventory_sha256": inventory_sha, "plan_sha256": digest(plan_path),
            "execute_inventory_index_sha256": index_sha, "ios_source_sha256": target,
            "product_source_sha256": product, "standard_safearea": standard_safearea,
            "no_static_image": no_static_image, "arkts_file_count": len(arkts_files),
            **({"initial_values": values} if values else {})}


def proof(root):
    try:
        return current_scope(root)
    except (OSError, ValueError, TypeError, ImportError, KeyError, AttributeError, RuntimeError):
        return None


def scoped_iteration(executable, arguments):
    """Return None for unchanged original dispatch outside a verified iOS FV."""
    if arguments[:1] != ["iterate"] or any(arg in {"--help", "-h", "--android-res"} for arg in arguments):
        return None
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--mode")
    parser.add_argument("--target")
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--max-iter", type=int)
    parser.add_argument("--density")
    try:
        args, unknown = parser.parse_known_args(arguments[1:])
    except SystemExit:
        return None
    if (args.mode, args.target) != ("pipeline", "final") or unknown or not args.project_root or not args.state_file:
        return None
    root, state_path = (path.resolve() for path in (args.project_root, args.state_file))
    evidence_dir = root / "spec/execution"
    output_path = args.output_json.resolve() if args.output_json else None
    if (not state_path.is_relative_to(evidence_dir)
            or (output_path and (output_path == state_path or not output_path.is_relative_to(evidence_dir)))):
        return None
    scope = proof(root)
    if scope is None or (not scope["standard_safearea"] and not scope["no_static_image"]
                         and not scope.get("initial_values")
                         and not (os.environ.get(SDK_PATH) and os.environ.get(SDK_DIGEST))):
        return None
    try:
        status = run_scoped(executable, root, state_path, output_path, args.max_iter, args.density, scope)
        incomplete_path(state_path).unlink(missing_ok=True)
        return status
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as exc:
        return incomplete(f"iOS FV-1 scope could not be replayed: {exc}", output_path, state_path)


def require_current_finalization(arguments):
    if any(arg in {"--help", "-h"} for arg in arguments):
        return
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--state-file", type=Path)
    args, _ = parser.parse_known_args(arguments)
    if args.state_file is None:
        return
    state_path = args.state_file.resolve()
    if incomplete_path(state_path).exists():
        raise ValueError("latest structural iteration is incomplete")
    if not state_path.is_file():
        return
    state = read(state_path)
    history = state.get("history")
    if not history or not isinstance(history[-1], dict) or "ios_scope_receipt" not in history[-1]:
        return
    project = next((path.parent.parent for path in state_path.parents
                    if path.name == "execution" and path.parent.name == "spec"), None)
    if project is None:
        raise ValueError("iOS FV-1 state must be inside its project")
    archive = state_path.parent / "fv-native-raw"
    receipt_path = (project / history[-1]["ios_scope_receipt"]).resolve()
    if receipt_path.parent != archive:
        raise ValueError("iOS FV-1 scope receipt does not belong to this state")
    receipt = read(receipt_path)
    if (receipt.get("schema_version") != 1 or receipt.get("official_runner_verdict") != state["last_verdict"]
            or not receipt.get("scope") or proof(project) != receipt["scope"]):
        raise ValueError("iOS FV-1 applicability is stale or malformed")
    raw = (project / receipt["raw_directory"]).resolve()
    hashes = receipt["raw_sha256"]
    expected = {name + "-pipeline-iter0.json" for name in DETECTORS} | {"state.json", "result.json"}
    icon = receipt.get("detector_dispositions", {}).get("icon", {})
    loader = icon.get("native_loader_diagnostic")
    if loader is not None:
        expected.add(NATIVE_STDERR)
    if (raw.parent != archive or set(hashes) != expected
            or any((raw / name).resolve().parent != raw or digest(raw / name) != hashes[name] for name in expected)):
        raise ValueError("original FV-1 evidence differs from the retained scope receipt")
    if loader is not None and (loader != NATIVE_STDERR or not receipt["scope"]["no_static_image"]
            or not _icon_loader_denied(read(raw / "icon-pipeline-iter0.json").get("error"),
                                       _stderr_excerpt(raw / NATIVE_STDERR))):
        raise ValueError("original icon loader failure does not match the no-Image scope receipt")
    events = receipt.get("sdk_event_dispositions", [])
    if events:
        sdk = events[0]["sdk"]
        if events != event_dispositions(project, read(raw / "arkui-safety-pipeline-iter0.json"),
                                        sdk["path"], sdk["sha256"]):
            raise ValueError("ArkUI SDK event proof is stale")
    if binding := receipt["scope"].get("initial_values"):
        source = source_root(project, read(project / ".migbot/config.json"))
        values = resource_dispositions(project, source, binding, read(raw / "audit-pipeline-iter0.json"))
        if receipt.get("resource_value_dispositions", []) != values:
            raise ValueError("business initial values differ from the approved resource proof")


def run_scoped(executable, root, state_path, output_path, max_iter, density, scope):
    previous = read(state_path) if state_path.is_file() else {"mode": "pipeline", "target": "final", "history": []}
    if (previous["mode"], previous["target"]) != ("pipeline", "final") or not isinstance(previous["history"], list):
        raise ValueError("invalid structural loop history")
    maximum = max_iter if max_iter is not None else previous.get("max_iter", 8)
    raw_parent = state_path.parent / "fv-native-raw"
    if raw_parent.resolve() != raw_parent:
        raise ValueError("original FV evidence directory is redirected")
    raw_dir = raw_parent / uuid4().hex
    raw_dir.mkdir(parents=True)
    raw_state, raw_result = raw_dir / "state.json", raw_dir / "result.json"
    command = [executable, "structural_loop", "iterate", "--project-root", str(root),
               "--mode", "pipeline", "--target", "final", "--max-iter", str(maximum),
               "--state-file", str(raw_state), "--output-json", str(raw_result)]
    if density is not None:
        command += ["--density", density]
    native_stderr = raw_dir / NATIVE_STDERR
    with native_stderr.open("wb") as raw_log:
        process = subprocess.run(command, cwd=root, check=False, stderr=raw_log)
    detector_stderr = _stderr_excerpt(native_stderr)
    if detector_stderr:
        sys.stderr.write(detector_stderr)
    if process.returncode not in (0, 1, 2) or not raw_state.is_file() or not raw_result.is_file():
        raise ValueError(f"original FV-1 did not produce a full iteration in {raw_dir}")
    raw = read(raw_state)
    result = read(raw_result)
    current, = raw["history"]
    if ((raw["mode"], raw["target"], current["iter"]) != ("pipeline", "final", 0)
            or (result["mode"], result["target"], result["iteration"]) != ("pipeline", "final", 0)):
        raise ValueError("unexpected original pipeline identity")
    if (set(current["detectors_run"]) != DETECTORS or set(current["detectors_effective"]) != DETECTORS
            or current["detectors_skipped"] or set(result["detector_json_paths"]) != DETECTORS):
        raise ValueError("original detector set differs; no scope disposition applied")
    reports, hashes = {}, {path.name: digest(path) for path in (raw_state, raw_result)}
    for detector, value in result["detector_json_paths"].items():
        path = raw_dir / (detector + "-pipeline-iter0.json")
        if (root / value).resolve() != path or not path.is_file():
            raise ValueError(f"missing original FV report: {detector}")
        reports[detector] = read(path)
        if not isinstance(reports[detector], dict) or reports[detector].get("skipped"):
            raise ValueError(f"original FV report is invalid: {detector}")
        hashes[path.name] = digest(path)
    if proof(root) != scope:
        raise ValueError("approval or production inputs changed during original FV check")
    dispositions = {}
    immersive = reports["immersive"]
    if (scope["standard_safearea"] and immersive.get("passed") is False
            and immersive.get("engine") == "python-native" and immersive.get("returncode") == 1
            and re.search(r"❌\s*L[123]\b", immersive.get("stdout_excerpt", ""))):
        dispositions["immersive"] = (IMMERSIVE, "all approved units explicitly use ordinary safe areas")
    error = reports["icon"].get("error", "")
    loader_denied = _icon_loader_denied(error, detector_stderr)
    if (scope["no_static_image"] and reports["icon"].get("passed") is False
            and (_icon_detector_unavailable(error) or loader_denied)):
        dispositions["icon"] = (ICON, "no static raster Image token in the production ArkTS inputs")
    fingerprint = current["fingerprint"]
    counts = ("audit_fail", "wiring_repair_actions", "handoff_escape_hatches")
    if (any(type(current[name]) is not int or current[name] < 0 for name in counts)
            or current["wiring_repair_actions"] < len(dispositions)
            or not isinstance(fingerprint, list)):
        raise ValueError("original finding counts are invalid")
    for detector, (finding, reason) in dispositions.items():
        if fingerprint.count(finding) != 1:
            raise ValueError(f"original {detector} finding cannot be uniquely replayed")
        fingerprint.remove(finding)
        current["wiring_repair_actions"] -= 1
        dispositions[detector] = {"status": "NOT_REQUIRED", "reason": reason, "original_finding": finding}
    events = event_dispositions(root, reports["arkui-safety"])
    if current["wiring_repair_actions"] < len(events):
        raise ValueError("original ArkUI finding counts are invalid")
    for event in events:
        finding = [event["file"], event["id"], "arkui:INVALID_MEMBER_CALL"]
        if fingerprint.count(finding) != 1:
            raise ValueError("original ArkUI finding cannot be uniquely replayed")
        fingerprint.remove(finding)
        current["wiring_repair_actions"] -= 1
    values = []
    if binding := scope.get("initial_values"):
        source = source_root(root, read(root / ".migbot/config.json"))
        values = resource_dispositions(root, source, binding, reports["audit"])
    if current["audit_fail"] < len(values):
        raise ValueError("original audit finding counts are invalid")
    for value in values:
        finding = [value["file"], value["line"], "resource-pending-unregistered"]
        if fingerprint.count(finding) != 1:
            raise ValueError("original resource finding cannot be uniquely replayed")
        fingerprint.remove(finding)
        current["audit_fail"] -= 1
    if loader_denied and "icon" in dispositions:
        dispositions["icon"]["native_loader_diagnostic"] = NATIVE_STDERR
        hashes[NATIVE_STDERR] = digest(native_stderr)
    current["iter"] = len(previous["history"])
    raw_ref = raw_dir.relative_to(root).as_posix()
    applicability = raw_dir.parent / (raw_dir.name + "-scope.json")
    applicability_ref = applicability.relative_to(root).as_posix()
    current["ios_scope_receipt"] = applicability_ref
    runner_input, verdict_path = (raw_dir.parent / (raw_dir.name + suffix) for suffix in ("-runner.json", "-verdict.json"))
    write(runner_input, comparison_input({
        "max_iter": maximum, "history": previous["history"], "current": current,
    }))
    runner = subprocess.run([executable, "loop_runner", "--state-file", str(runner_input),
                             "--output-json", str(verdict_path)], check=False)
    verdict = read(verdict_path)
    code = VERDICT_STATUS[verdict["verdict"]]
    if runner.returncode != code:
        raise ValueError("original loop runner exit disagrees with its verdict")
    if proof(root) != scope or any(digest(raw_dir / name) != value for name, value in hashes.items()):
        raise ValueError("original FV evidence changed during scope evaluation")
    write(applicability, {"schema_version": 1, "scope": scope, "raw_directory": raw_ref,
                          "raw_sha256": hashes, "detector_dispositions": dispositions,
                          **({"sdk_event_dispositions": events} if events else {}),
                          **({"resource_value_dispositions": values} if values else {}),
                          "original_verdict": result["verdict"], "official_runner_verdict": verdict})
    history = [*previous["history"], current]
    write(state_path, {**raw, "history": history, "last_verdict": verdict, "max_iter": maximum})
    result.update({key: verdict[key] for key in ("verdict", "escalation", "reason")})
    result.update(iteration=current["iter"], state_file=state_path.relative_to(root).as_posix(),
                  ios_scope_receipt=applicability_ref,
                  current_state={**{name: current[name] for name in counts},
                                 "total_fail": sum(current[name] for name in counts)},
                  dispatch_prompt="" if code == 0 else json.dumps(fingerprint, ensure_ascii=False))
    if output_path:
        write(output_path, result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return code
