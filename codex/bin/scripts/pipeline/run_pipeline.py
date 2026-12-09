#!/usr/bin/env python3
"""Run the installed Codex migration stages in the order admitted by preflight."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from uuid import UUID, uuid4

from interruption_diagnostics import (
    capture_exception, diagnose, emit, guard_cli, tagged, upstream_failure, DiagnosticArgumentParser,
)
_CLI_ROOT = Path.cwd()

import plan_approval
from run_codex_task import fcntl, positive_int, private_path, save


STAGES = ("i2h-spec", "i2h-plan", "i2h-execute", "i2h-verify", "i2h-retrospect")
RENEWABLE_DENIALS = {"attempts_exhausted", "tokens_exhausted", "elapsed_ms_exhausted",
                     "earlier_attempt_usage_unknown"}


def absolute(root: Path, path: str | Path) -> Path:
    return (root / Path(path).expanduser()).resolve()


def source_path(root: Path) -> Path:
    runtime = private_path(root / ".migbot")
    try:
        config = json.loads(private_path(runtime / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise tagged(exc, "CONFIG.PROJECT_CONFIGURATION_UNREADABLE", "configuration")
    if not isinstance(config, dict):
        raise tagged(ValueError("invalid project configuration"), "CONFIG.PROJECT_CONFIGURATION_INVALID", "configuration")
    if config.get("confirmed") is not True or not config.get("ios"):
        raise tagged(ValueError("confirm the project and iOS source with i2h-init before unattended execution"), "CONFIG.PROJECT_CONFIGURATION_INVALID", "configuration")
    if absolute(root, config.get("harmonyos") or ".") != root:
        raise tagged(ValueError("confirmed HarmonyOS path does not match --project-root"), "CONFIG.PROJECT_CONFIGURATION_INVALID", "configuration")
    source = absolute(root, config["ios"])
    if not source.is_dir():
        raise tagged(ValueError("confirmed iOS source directory is missing"), "CONFIG.PROJECT_CONFIGURATION_INVALID", "configuration")
    return source


@contextmanager
def project_lock(root: Path):
    if fcntl is None:
        raise ValueError("unattended Codex execution requires POSIX file locks")
    descriptor = os.open(root, os.O_RDONLY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another unattended run or installation already holds the project lock") from None
        yield descriptor
    finally:
        os.close(descriptor)


def preflight(root: Path, scope: str) -> dict:
    checker = root / ".agents/skills/i2h-plan/scripts/pipeline_resume.py"
    flag = "--full-acceptance" if scope == "full" else "--static-only"
    command = [sys.executable, "-B", str(checker), "--project-root", str(root), "--summary", flag]
    result = subprocess.run(command, cwd=root, capture_output=True, text=True)
    if result.returncode not in (0, 1):
        raise upstream_failure(ValueError(f"installed pipeline preflight failed: {result.stderr.strip() or result.returncode}"),
                               command, result)
    status = json.loads(result.stdout)
    rows = status["stages"]
    if status["project_root"] != str(root) or tuple(row["stage"] for row in rows) != STAGES:
        raise ValueError("installed pipeline preflight returned a different project or stage order")

    return {
        "project_root": str(root), "scope": scope, "target_input_sha256": status["target_input_sha256"],
        "status": status["status"], "resume_stage": status["resume_stage"],
        "stages": rows, "verification": status["verification"],
        **({"diagnostics": status["diagnostics"]} if "diagnostics" in status else {}),
    }


def verify_brief(state: dict) -> dict:
    report = state["verification"]
    visual = report.get("visual_evidence", {})
    behavior = report.get("behavior_evidence", {})
    unit = report.get("native_ut_evidence", {})
    pairs = visual.get("unpassed_pairs", [])
    return {
        "report": report.get("path"),
        "checks": report["reported_checks"],
        "errors": report["errors"],
        "visual_comparison": visual.get("comparison_report"),
        "visual_unpassed_total": len(pairs),
        "visual_unpassed_sample": [
            {key: pair[key] for key in ("pair_id", "page_id", "state_id", "verdict") if key in pair}
            for pair in pairs[:6]
        ],
        "behavior_counts": behavior.get("counts"),
        "hypium_counts": unit.get("raw_counts"),
    }


def replay_driver_probe(root: Path) -> dict | None:
    config = json.loads(private_path(root / ".migbot/config.json").read_bytes()).get("driver_probe")
    if config is None:
        return None
    fields = ("fixture_root", "device", "runner", "fixture_input", "receipt")
    if (not isinstance(config, dict) or set(config) != set(fields)
            or any(not isinstance(config[key], str) or not config[key].strip() for key in fields)):
        raise ValueError("driver_probe requires fixture_root, device, runner, fixture_input and receipt")
    script = root / ".agents/skills/i2h-verify/scripts/runtime_admission.py"
    command = [sys.executable, "-B", str(script), "driver"]
    for key in fields:
        value = str(absolute(root, config[key])) if key == "fixture_root" else config[key]
        command.extend(("--" + key.replace("_", "-"), value))
    try:
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return {"status": "BLOCKED", "admission": "driver", "reason": "driver_probe_replay_timeout"}
    if result.returncode not in (0, 2) or not result.stdout.strip():
        raise ValueError("installed driver admission could not replay the selected probe")
    payload = json.loads(result.stdout)
    if not isinstance(payload, dict) or payload.get("status") != ("PASS" if result.returncode == 0 else "BLOCKED"):
        raise ValueError("installed driver admission returned an invalid status")
    return payload


def replayed_verify_blocker(state: dict) -> tuple | None:
    """Identify a current full-mode failure backed by all five replayed evidence sets."""
    if state.get("scope") != "full" or state.get("resume_stage") != "i2h-verify":
        return None
    proof = state.get("verification", {})
    if proof.get("errors") != ["required_verify_checks_not_passed"] or not proof.get("host_installation"):
        return None
    keys = (
        ("CHECK-1", "static_evidence", "report_sha256", {"PASS"}),
        ("CHECK-2", "identity_evidence", "report_sha256", {"PASS"}),
        ("CHECK-3", "visual_evidence", "report_sha256", {"FAIL"}),
        ("CHECK-4", "native_ut_evidence", "checkpoint_sha256", {"PARTIAL", "FAIL"}),
        ("CHECK-5", "behavior_evidence", "report_sha256", {"INCOMPLETE", "FAIL"}),
    )
    checks = proof.get("reported_checks", {})
    unpassed = proof.get("unpassed_checks", {})
    if unpassed != {check: checks.get(check) for check, *_ in keys if checks.get(check) != "PASS"}:
        return None
    if not unpassed or not proof.get("visual_evidence", {}).get("assessment_complete"):
        return None
    evidence = []
    for check, key, binding, negative_statuses in keys:
        row = proof.get(key, {})
        status = checks.get(check)
        digest = row.get(binding)
        if not isinstance(digest, str) or not digest:
            return None
        if status == "PASS":
            # Passing behavior evidence has already replayed in require_pass mode.
            if row.get("status", "PASS") != "PASS":
                return None
        elif status not in {"FAIL", "PARTIAL"} or row.get("status") not in negative_statuses:
            return None
        evidence.append((check, status, digest))
    return (state.get("target_input_sha256"), proof["host_installation"], tuple(evidence))


def worker_prompt(root: Path, source: Path, scope: str, stage: str, state: dict | None = None,
                  manual_plan: dict | None = None) -> str:
    skill = root / ".agents/skills" / stage / "SKILL.md"
    prompt = (
        f"Perform exactly the {stage} stage for the HarmonyOS project {root}.\n"
        f"Use the installed skill {skill} and its referenced project scripts.\n"
        f"Read the confirmed iOS source at {source}; write only in the HarmonyOS project.\n"
        f"Acceptance scope: {scope}. Full scope uses CHECK-1 through CHECK-5 with bound evidence. "
        "Static-only scope uses CHECK-1 and CHECK-2 and records the deferred runtime evidence.\n"
        "Use the existing spec, plan, approval, and report paths. Protect completed predecessors. "
        "Follow skill approval rules and stop for missing approval, access, or required evidence. "
        "Where native agent dispatch is unavailable, follow the installed role protocol in this session.\n"
        "Do not fabricate evidence, bypass a gate, use another model, start another pipeline, "
        "or execute later stages. Leave the results in the normal stage artifacts and exit.\n"
    )
    if stage == "i2h-spec":
        prompt += (
            "For each identified replacement component, prepare 2–3 researched alternatives with conditions, "
            "tradeoffs, costs/license references, and a recommendation in component-choice. "
            "Use the installed component-choice scan/propose and request commands, show the alternatives, "
            "and EXIT for an explicit developer selection. If an existing explicit developer choice already "
            "covers this project's exact option, bind its real approval source and current candidate with "
            "select --existing-authorization, then CONTINUE Spec without another question or exit. "
            "Never select your recommendation automatically, "
            "including unattended and source-authoritative runs. Resume existing Spec inputs after selection.\n"
        )
    if stage == "i2h-plan" and manual_plan is not None:
        prompt += (
            "Manual Plan approval is active. Prepare the UI and functional plans, coverage, "
            "technical decisions and placeholder registry for human review. Follow the manual "
            "review handoff in section 8 of the installed Plan skill. Leave the UI delivery "
            "as a draft and exit before approval, marking Plan complete or starting Execute. "
            "The coordinator will record the user's confirmation outside this worker.\n"
        )
        if revision := manual_plan.get("revision"):
            prompt += "The user requested this Plan revision: " + json.dumps(revision["feedback"], ensure_ascii=False) + "\n"
    if stage == "i2h-verify" and scope == "static-only":
        prompt += (
            "For this static-only Verify, consult the installed static-and-identity reference. "
            "Run check1_runner.py with --project-root . --output-dir spec/verify/check1, "
            "and check2_identity.py with the confirmed --ios-root, --project-root ., "
            "and --output spec/verify/check2_result.json. Use the installed identity signing preflight "
            "for identity diagnostics. Write spec/verify-report.md with mode: static-only, "
            "the actual results in the standard Check ID | Name | Status | Evidence table, "
            "and the CHECK-1 and CHECK-2 report digests when available. "
            "Record unselected runtime checks and finish without running device checks or reviewing unrelated references.\n"
        )
    if stage == "i2h-verify" and scope == "full" and state is not None:
        prompt += (
            "The coordinator replayed current evidence before dispatch. Treat this compact result as the "
            "starting point. Open only the relevant check and pair or criterion files. Keep current bound "
            "reports unless repairing their evidence or the approved inputs have changed. Refresh only "
            "missing, stale, or corrected evidence. A known unresolved check must stay open.\n"
            "Launch the full device behavior suite only through installed runtime_admission.py run-check5 "
            "on the current verified device. The launcher replays strict visuals, the driver fixture, and "
            "the current package short path before starting the protected runner. "
            "If blocked, record the condition and keep device diagnostics bounded separately.\n"
            + json.dumps(verify_brief(state), ensure_ascii=False, separators=(",", ":")) + "\n"
        )
    if scope == "full" and stage in ("i2h-execute", "i2h-verify"):
        prompt += (
            "For autonomous correction of a confirmed defect, reserve the shared root repair attempt "
            "through stage1_acceptance.py and dispatch the repair via run-task --repair-claim. "
            "Scope and root limits both apply. Keep unresolved findings for diagnosis and reuse the "
            "existing failure evidence. Do not acquire another repair for the same unchanged failure.\n"
        )
    if stage == "i2h-retrospect":
        prompt += (
            "The coordinator already checked the active acceptance scope. Use the current preflight to locate "
            "the Execute marker, migration report, and Verify report. Use only measured project facts. "
            "Write docs/retrospect-report-YYYY-MM-DD.md and use marker_contract.write_marker() "
            "to bind that report and the three current predecessor files. Leave further Verify work to its own stage.\n"
        )
    return prompt


def run_stage(root: Path, source: Path, scope: str, stage: str, task_id: str, directory: Path,
              lock_fd: int, state: dict | None = None, *, manual_plan: dict | None = None) -> dict:
    skill = root / ".agents/skills" / stage / "SKILL.md"
    if not skill.is_file():
        raise ValueError(f"installed skill is missing: {stage}")
    prompt = private_path(directory / f"{stage}.prompt.md")
    prompt.write_text(worker_prompt(root, source, scope, stage, state, manual_plan), encoding="utf-8")
    command = [
        sys.executable, "-B", str(root / ".migbot/bin/i2h"), "run-task",
        "--project-root", str(root), "--task-id", task_id, "--stage", stage, "--prompt-file", str(prompt),
        "--profile", "implementation", "--sandbox", "workspace-write",
    ]
    process = None
    received = []

    def forward(signum, _):
        received.append(signum)
        if process is not None:
            process.send_signal(signum)

    previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        # The guard owns its Codex process group and keeps the project lock until it exits.
        with subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              start_new_session=True, pass_fds=(lock_fd,)) as process:
            if received:
                process.send_signal(received[0])
            stdout, stderr = process.communicate()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    try:
        receipt = json.loads(stdout)
    except json.JSONDecodeError:
        receipt = {"status": "runner_error", "reason": stderr.strip() or "missing task receipt"}
    if received:
        return {**receipt, "status": "interrupted", "exit_code": 128 + received[0]}
    return {**receipt, "exit_code": process.returncode}


def report_path_for(root: Path, run_id: str) -> Path:
    runs = private_path(private_path(root / ".migbot") / "pipeline-runs")
    return private_path(private_path(runs / run_id) / "manifest.json")


def stored_report(root: Path, run_id: str) -> tuple[Path, dict]:
    path = report_path_for(root, run_id)
    report = json.loads(path.read_text(encoding="utf-8"))
    if (report.get("schema_version"), report.get("run_id"), report.get("project_root")) != (1, run_id, str(root)):
        raise ValueError("run receipt does not match the current project or run ID")
    return path, report


def pause_path(path: Path, invocation: str) -> Path:
    return private_path(path.with_name(f"pause-{UUID(invocation)}.json"))


def request_pause(root: Path, run_id: str) -> tuple[int, dict]:
    path, report = stored_report(root, run_id)
    if report.get("status") != "running" or not report.get("invocation_id"):
        return 1, {"run_id": run_id, "status": report.get("status"), "reason": "run_not_active"}
    save(pause_path(path, report["invocation_id"]), {"requested_at": time.time()})
    return 0, {"run_id": run_id, "status": "pause_requested", "report": str(path)}


def run_usage(report: dict) -> dict:
    result = {"input_tokens": 0, "output_tokens": 0, "known_cached_input_tokens": 0,
              "unreported_cache_attempts": 0, "unknown_usage_attempts": 0, "worker_elapsed_ms": 0}
    for attempt in report["attempts"]:
        worker = attempt.get("worker", {})
        result["worker_elapsed_ms"] += worker.get("elapsed_ms", 0)
        usage = worker.get("usage")
        if worker.get("usage_complete") is False:
            result["unknown_usage_attempts"] += 1
        if usage is None:
            continue
        result["input_tokens"] += usage["input_tokens"]
        result["output_tokens"] += usage["output_tokens"]
        if "cached_input_tokens" in usage:
            result["known_cached_input_tokens"] += usage["cached_input_tokens"]
        else:
            result["unreported_cache_attempts"] += 1
    return result


def latest_attempt(report: dict, stage: str) -> dict:
    return next((row for row in reversed(report["attempts"]) if row["stage"] == stage), {})


def stage_task_id(report: dict, stage: str) -> str:
    task_id = f"pipeline:{report['run_id']}:{stage}"
    allocations = report.get("stage_budget_allocations", {}).get(stage, [])
    if allocations:
        task_id += f":allocation:{allocations[-1]['allocation']}"
    return task_id


def allocate_stage_budget(report: dict, stage: str, reason: str) -> None:
    former = latest_attempt(report, stage)
    worker = former.get("worker", {})
    if (report.get("status") == "running" or former.get("task_id") != stage_task_id(report, stage)
            or worker.get("next_denial") not in RENEWABLE_DENIALS):
        raise ValueError("new stage budget requires a stopped stage with a recorded budget denial")
    allocations = report.setdefault("stage_budget_allocations", {}).setdefault(stage, [])
    allocations.append({"allocation": len(allocations) + 2, "reason": reason,
                        "previous_task_id": former["task_id"], "previous_ledger": worker.get("ledger"),
                        "previous_denial": worker["next_denial"], "authorized_at": time.time()})


def approval_payload(root: Path, policy: dict | None) -> dict:
    if policy is None:
        return {}
    result = plan_approval.review_status(policy)
    if policy["status"] == "pending":
        argv = [str(root / ".migbot/bin/i2h"), "run-pipeline", "--project-root", str(root),
                "--run-id", policy["run_id"]]
        result["approve_argv"] = [*argv, "--approve-plan", policy["candidate"]["sha256"]]
        result["review_summary"] = str(root / plan_approval.SUMMARY)
    return {"plan_approval": result}


def await_plan_approval(root: Path, source: Path, state: dict, policy: dict, report: dict) -> None:
    pending = plan_approval.prepare(root, source, state, policy)
    report.update(status="awaiting_plan_approval", reason="human_plan_approval_required",
                  finished_at=time.time(), **approval_payload(root, pending))


def plan_action(args: argparse.Namespace, root: Path) -> tuple[int, dict]:
    policy = plan_approval.load(root)
    if policy is None or policy["run_id"] != str(args.run_id):
        raise ValueError("the run ID does not own the current manual Plan review")
    report_path, report = stored_report(root, policy["run_id"])
    source = source_path(root)
    if report["ios_source"] != str(source) or report["scope"] != policy["scope"]:
        raise ValueError("Plan approval inputs differ from the run")
    if args.static_only and policy["scope"] != "static-only":
        raise ValueError("Plan approval scope differs from the run")
    state = preflight(root, policy["scope"])
    if args.request_plan_changes is not None:
        if policy["status"] not in {"pending", "committing"}:
            raise ValueError("Plan changes require an active review")
        policy.update(status="revision_requested", revision={
            "candidate_sha256": policy["candidate"]["sha256"], "feedback": args.request_plan_changes,
            "requested_at": time.time(),
        })
        plan_approval.store(root, policy)
        status, reason = "paused", "plan_revision_requested"
    elif policy["status"] == "approved" and args.approve_plan == policy["candidate"]["sha256"]:
        if not plan_approval.check(root, policy)["complete"]:
            raise ValueError("the approved Plan is stale")
        plan_approval.require_current_source(root, source, state["target_input_sha256"])
        status, reason = "paused", "plan_approved"
    else:
        if policy["status"] not in {"pending", "committing"}:
            raise ValueError("no pending Plan review is ready for approval")
        policy = plan_approval.commit(root, source, state, policy, args.approve_plan)
        state = preflight(root, policy["scope"])
        status, reason = "paused", "plan_approved"
    if reason == "plan_approved":
        if state["resume_stage"] in STAGES[:2]:
            status, reason = "blocked", "approved_plan_preflight_incomplete"
        elif state["resume_stage"] == "complete":
            status = "complete"
    report.update(status=status, reason=reason, preflight=state, finished_at=time.time(),
                  **approval_payload(root, policy))
    save(report_path, report)
    return int(status == "blocked"), {
        "status": status, "reason": reason, "run_id": policy["run_id"], "scope": policy["scope"],
        "resume_stage": state["resume_stage"], "report": str(report_path), **approval_payload(root, policy),
    }


def pending_component_choice(state: dict) -> dict | None:
    spec = next((row for row in state.get("stages", []) if row["stage"] == "i2h-spec"), {})
    choice = spec.get("checks", {}).get("component_selection", {})
    return choice if choice.get("status") == "awaiting_developer" else None


def suspend_spec_timing(root: Path, state: dict) -> dict | None:
    """Finish a new-protocol active Spec attempt once, before human waiting."""
    folder = root / "spec/.i2h/timing"
    matches = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        run = json.loads(path.read_bytes())
        attempts = run.get("attempts", [])
        if (run.get("project_root") == str(root) and run.get("developer_wait_accounting") == 1
                and attempts and attempts[-1].get("stage") == "i2h-spec"
                and attempts[-1].get("status") == "running"):
            matches.append(run)
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("multiple active Spec timing runs; finish the correct run explicitly")
    scripts = root / ".agents/skills/i2h-plan/scripts"
    if not (scripts / "pipeline_timing.py").is_file():
        raise ValueError("installed Spec waiting timing helper is missing")
    sys.path.insert(0, str(scripts))
    from pipeline_timing import record
    return record(root, state, matches[0]["flags"], "finish", "i2h-spec", matches[0]["run_id"])


def conversion_timing(root: Path, report: dict) -> dict | None:
    if report.get("developer_wait_accounting") != 1:
        return None
    from marker_contract import component_wait_summary
    end = time.time() if report.get("status") == "awaiting_component_selection" else report.get("finished_at") or time.time()
    return component_wait_summary(root, round(report["started_at"] * 1e9), round(end * 1e9))


def await_component_choice(root: Path, state: dict, report: dict) -> None:
    suspended = suspend_spec_timing(root, state)
    report.update(status="awaiting_component_selection", reason="explicit_component_choice_required",
                  developer_wait_accounting=1,
                  finished_at=time.time(), component_selection=pending_component_choice(state),
                  selection_command=[str(root / ".migbot/bin/i2h"), "component-choice", "status", "--project-root", str(root)])
    if suspended is not None:
        report["spec_timing_suspended"] = suspended


def process_stages(root: Path, source: Path, report_path: Path, report: dict,
                   state: dict, lock_fd: int, *, stop_after: str | None, pause_after: int | None,
                   rerun_verify: bool = False, manual_plan: dict | None = None) -> int:
    invocation = str(uuid4())
    invocation_started = time.monotonic()
    former_verify = latest_attempt(report, "i2h-verify")
    prior_blocker = (replayed_verify_blocker(report.get("preflight", {}))
                     if former_verify.get("reason") == "stage_evidence_incomplete" else None)
    report.pop("verify_dispatch", None)
    report.pop("plan_diagnostic", None)
    report.pop("driver_admission", None)
    report.pop("failure_detail", None)  # Only the active attempt is replayed by --status.
    report.update(status="running", reason=None, finished_at=None, preflight=state, invocation_id=invocation)
    save(report_path, report)
    request = pause_path(report_path, invocation)
    if manual_plan is not None and manual_plan["status"] == "committing":
        manual_plan = plan_approval.commit(root, source, state, manual_plan)
        state = preflight(root, report["scope"])
        report.update(preflight=state, **approval_payload(root, manual_plan))
    while state["resume_stage"] != "complete":
        stage = state["resume_stage"]
        if pending_component_choice(state) is not None:
            await_component_choice(root, state, report)
            return 1
        paused = None
        if request.is_file():
            paused = "pause_requested"
        elif stop_after is not None and STAGES.index(stage) > STAGES.index(stop_after):
            paused = "stop_after_stage"
        elif pause_after is not None and time.monotonic() - invocation_started >= pause_after:
            paused = "active_time_boundary_reached"
        if paused:
            report.update(status="paused", reason=paused, finished_at=time.time())
            return 1
        if stage == "i2h-plan" and manual_plan is not None and manual_plan["status"] != "revision_requested":
            try:
                await_plan_approval(root, source, state, manual_plan, report)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                if manual_plan["status"] == "pending":
                    report.update(status="blocked", reason="plan_candidate_invalid",
                                  plan_diagnostic=str(exc), finished_at=time.time())
                    return 1
            else:
                return 1
        if report["scope"] == "full" and stage in ("i2h-execute", "i2h-verify"):
            if "driver_admission" not in report:
                report["driver_admission"] = replay_driver_probe(root)
            if (report["driver_admission"] or {}).get("status") == "BLOCKED":
                report.update(status="blocked", reason="driver_probe_not_admitted", finished_at=time.time())
                return 1
        if stage == "i2h-execute":
            delivery = next(row for row in state["stages"] if row["stage"] == stage).get("checks", {}).get(
                "current_ui_delivery", {})
            if delivery.get("stage1_acceptance", {}).get("visual_repair_exhausted"):
                report.update(status="blocked", reason="visual_repair_budget_exhausted", finished_at=time.time())
                return 1
        if stage == "i2h-execute" and manual_plan is not None:
            plan_approval.require_current_source(root, source, state["target_input_sha256"])
            if not plan_approval.check(root, manual_plan)["complete"]:
                raise ValueError("manual Plan approval changed before Execute dispatch")
            if not manual_plan.get("execute_admitted"):
                manual_plan = {**manual_plan, "execute_admitted": True}
                plan_approval.store(root, manual_plan)
        if stage == "i2h-verify" and not rerun_verify and prior_blocker is not None:
            if replayed_verify_blocker(state) == prior_blocker:
                report.update(status="blocked", reason="verify_evidence_unchanged", finished_at=time.time(),
                              verify_dispatch={"status": "SKIPPED_UNCHANGED_EVIDENCE", **verify_brief(state)})
                return 1
        task_id = stage_task_id(report, stage)
        if stage == "i2h-plan" and manual_plan is not None:
            manual_plan = plan_approval.remember_spec(root, state, manual_plan)
        started = time.monotonic()
        row = {"stage": stage, "task_id": task_id, "status": "running", "started_at": time.time()}
        report["attempts"].append(row)
        save(report_path, report)
        worker_args = {"manual_plan": manual_plan} if manual_plan is not None and stage == "i2h-plan" else {}
        worker = run_stage(root, source, report["scope"], stage, task_id, report_path.parent, lock_fd, state,
                           **worker_args)
        row.update(status="checking", finished_at=time.time(), elapsed_ms=round((time.monotonic() - started) * 1000),
                   worker=worker)
        save(report_path, report)
        if source_path(root) != source:
            raise ValueError("the confirmed iOS source changed during the run")
        state = preflight(root, report["scope"])
        report["preflight"] = state
        next_stage = state["resume_stage"]
        reason = None
        if worker["status"] == "interrupted":
            reason = "interrupted"
        elif worker["exit_code"] != 0 or worker["status"] != "finished":
            reason = worker.get("reason") or worker["status"]
        elif pending_component_choice(state) is not None:
            await_component_choice(root, state, report)
            row.update(status="prepared", reason=report["reason"], next_stage=next_stage)
            return 1
        elif stage == "i2h-plan" and manual_plan is not None and next_stage == stage:
            try:
                await_plan_approval(root, source, state, manual_plan, report)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                report["plan_diagnostic"] = str(exc)
                reason = "plan_candidate_invalid"
            else:
                row.update(status="prepared", reason=report["reason"], next_stage=stage)
                return 1
        elif next_stage == stage:
            reason = "stage_evidence_incomplete"
        elif next_stage != "complete" and STAGES.index(next_stage) < STAGES.index(stage):
            reason = "predecessor_evidence_invalidated"
        row.update(status="blocked" if reason else "passed", reason=reason, next_stage=next_stage)
        if reason:
            report.update(status="blocked", reason=reason, finished_at=time.time())
            return worker["exit_code"] if reason == "interrupted" else 1
    report.update(status="complete", finished_at=time.time())
    return 0


def run(args: argparse.Namespace, root: Path, scope: str, lock_fd: int) -> tuple[int, dict]:
    source = source_path(root)
    if args.ios is not None and absolute(root, args.ios) != source:
        raise ValueError("--ios must match the confirmed iOS source")
    state = preflight(root, scope)
    policy = plan_approval.load(root)
    if policy is not None and args.run_id is None and (
            args.manual_plan_approval or policy["status"] != "approved" or state["resume_stage"] in STAGES[:2]):
        return 1, {"status": "blocked", "reason": "use_manual_plan_review_run",
                   "run_id": policy["run_id"], "resume_stage": state["resume_stage"],
                   **approval_payload(root, policy)}
    run_id = str(args.run_id or uuid4())
    if policy is not None and ((state["resume_stage"] in STAGES[:2] or args.manual_plan_approval)
                               and (policy["run_id"], policy["scope"]) != (run_id, scope)):
        raise ValueError("use the run ID and scope of the current manual Plan review")
    if args.resume_from and state["resume_stage"] != args.resume_from and not (
            args.manual_plan_approval and policy is None and args.resume_from == "i2h-plan"
            and state["resume_stage"] not in STAGES[:2]):
        raise ValueError(f"--resume-from {args.resume_from} requires current preflight to admit it; "
                         f"current resume stage is {state['resume_stage']}")
    report_path = report_path_for(root, run_id)
    identity = {"schema_version": 1, "run_id": run_id, "project_root": str(root),
                "scope": scope, "ios_source": str(source)}
    if args.run_id is not None:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if any(report.get(key) != value for key, value in identity.items()):
            raise ValueError("run receipt does not match the current project, source, or acceptance scope")
    else:
        report_path.parent.mkdir(mode=0o700, parents=True)
        report = {**identity, "started_at": time.time(), "attempts": [], "developer_wait_accounting": 1}
    if args.manual_plan_approval and policy is None:
        policy = {"schema_version": 1, "run_id": run_id, "scope": scope,
                  "project_root": str(root), "status": "preparing"}
        report.update(status="paused", reason="manual_plan_preparing", preflight=state)
        save(report_path, report)
        plan_approval.store(root, policy)
        state = preflight(root, scope)
    if args.renew_stage_budget:
        allocate_stage_budget(report, state["resume_stage"], args.renew_stage_budget)
    attempts_before = len(report["attempts"])
    failure_detail = None
    try:
        code = process_stages(root, source, report_path, report, state, lock_fd,
                              stop_after=args.stop_after, pause_after=args.pause_after_seconds,
                              rerun_verify=args.rerun_verify or args.renew_stage_budget is not None,
                              manual_plan=policy)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report.update(status="error", reason=str(exc), finished_at=time.time())
        failure_detail = capture_exception(exc)
        report["failure_detail"] = failure_detail
        code = 2
    if timing := conversion_timing(root, report):
        report["conversion_timing"] = timing
    save(report_path, report)
    policy = plan_approval.load(root)
    retry = None
    retry_blocked = None
    diagnostic = None
    resume = report["preflight"]["resume_stage"]
    if code:
        recent = latest_attempt(report, resume)
        if recent.get("task_id") == stage_task_id(report, resume):
            retry_blocked = recent.get("worker", {}).get("next_denial")
    if code and len(report["attempts"]) > attempts_before:
        attempt = report["attempts"][-1]
        worker = attempt.get("worker", {})
        if worker:
            diagnostic = {key: worker.get(key) for key in ("status", "exit_code", "thread_id", "ledger")}
            diagnostic.update({key: worker[key] for key in
                               ("failure_code", "failure_category", "failure_subjects", "failure_evidence", "repair_steps")
                               if key in worker})
            if worker.get("ledger") and worker.get("stderr"):
                diagnostic["stderr"] = str(Path(worker["ledger"]).with_name(worker["stderr"]))
    if code and resume != "complete" and retry_blocked is None and report["status"] not in {
            "awaiting_plan_approval", "awaiting_component_selection"}:
        retry = [str(root / ".migbot/bin/i2h"), "run-pipeline", "--project-root", str(root),
                 "--run-id", run_id, "--resume-from", resume]
        if scope == "static-only":
            retry.append("--static-only")
    return code, {
        "run_id": run_id, "scope": scope, "status": report["status"], "reason": report["reason"],
        "resume_stage": resume, "unpassed_checks": report["preflight"]["verification"]["unpassed_checks"],
        "stages": {row["stage"]: row["complete"] for row in report["preflight"]["stages"]},
        "report": str(report_path), "retry_argv": retry, "retry_blocked_reason": retry_blocked,
        "worker_diagnostic": diagnostic, "usage": run_usage(report),
        **({"conversion_timing": report["conversion_timing"]} if "conversion_timing" in report else {}),
        **({"preflight_diagnostic": {"diagnostics": report["preflight"]["diagnostics"]}}
           if report["status"] in {"error", "blocked", "failed"}
           and report["preflight"].get("diagnostics", {}).get("findings") else {}),
        **({"failure_detail": failure_detail} if failure_detail is not None else {}),
        **approval_payload(root, policy),
        **({"component_selection": report["component_selection"], "selection_command": report["selection_command"]}
           if report["status"] == "awaiting_component_selection" else {}),
        **({"plan_diagnostic": report["plan_diagnostic"]} if "plan_diagnostic" in report else {}),
        **({"verify_dispatch": report["verify_dispatch"]} if "verify_dispatch" in report else {}),
        **({"driver_admission": report["driver_admission"]} if report.get("driver_admission") else {}),
    }


def main() -> int:
    global _CLI_ROOT
    parser = DiagnosticArgumentParser(
        diagnostic_root=lambda: _CLI_ROOT, diagnostic_entrypoint=__file__,
        description=__doc__,
        epilog="Requires Python 3.10+. Unattended execution uses POSIX file locks, descriptor passing, "
               "and process groups on macOS and Linux. Windows has a PowerShell installer and optional static CI. "
               "Use --status for a read-only check.",
    )
    parser.add_argument("--project-root", "--harmony-project", type=Path, default=Path.cwd())
    parser.add_argument("--ios", type=Path, help="assert the configured source directory")
    parser.add_argument("--static-only", action="store_true", help="accept static checks and disclose runtime gaps")
    parser.add_argument("--manual-plan-approval", action="store_true", help="require human confirmation of the Plan candidate")
    controls = parser.add_mutually_exclusive_group()
    controls.add_argument("--status", action="store_true", help="read gates or, with --run-id, the saved run receipt")
    controls.add_argument("--pause", action="store_true", help="request a pause at the next stage boundary for --run-id")
    controls.add_argument("--approve-plan", metavar="SHA256", help="approve the current Plan candidate for --run-id")
    controls.add_argument("--request-plan-changes", metavar="FEEDBACK", help="return the current Plan to drafting for --run-id")
    stage_name = lambda stage: "i2h-" + stage.removeprefix("i2h-")
    parser.add_argument("--resume-from", choices=STAGES, type=stage_name,
                        help="assert the first incomplete stage (short names such as verify also work)")
    parser.add_argument("--run-id", type=UUID, help="resume this run receipt and reuse its stage budgets")
    parser.add_argument("--stop-after", choices=STAGES, type=stage_name, help="pause after the verified stage")
    parser.add_argument("--pause-after-seconds", type=positive_int,
                        help="pause at the first stage boundary at or after this active time")
    parser.add_argument("--renew-stage-budget", metavar="REASON",
                        help="authorize a separate allocation for the current blocked --run-id and --resume-from stage")
    parser.add_argument("--rerun-verify", action="store_true",
                        help="dispatch Verify despite unchanged replayed evidence, using its existing budget")
    args = parser.parse_args()
    _CLI_ROOT = args.project_root.expanduser()
    plan_decision = args.approve_plan is not None or args.request_plan_changes is not None
    if (args.status or args.pause or plan_decision) and any((args.resume_from, args.ios, args.stop_after,
                                           args.pause_after_seconds, args.renew_stage_budget is not None,
                                           args.rerun_verify, args.manual_plan_approval)):
        parser.error("status, pause and Plan decisions cannot take execution options")
    if args.pause and not args.run_id:
        parser.error("--pause requires --run-id")
    if plan_decision and not args.run_id:
        parser.error("Plan decisions require --run-id")
    if args.request_plan_changes is not None:
        args.request_plan_changes = args.request_plan_changes.strip()
        if not args.request_plan_changes:
            parser.error("--request-plan-changes requires feedback")
    if args.rerun_verify and (not args.run_id or args.resume_from != "i2h-verify" or args.static_only):
        parser.error("--rerun-verify requires a full --run-id and --resume-from verify")
    if args.renew_stage_budget is not None:
        args.renew_stage_budget = args.renew_stage_budget.strip()
        if not args.run_id or args.resume_from is None or not 0 < len(args.renew_stage_budget) <= 256:
            parser.error("--renew-stage-budget requires --run-id, --resume-from and a reason of 1–256 characters")
    problem = None
    try:
        root = args.project_root.resolve(strict=True)
        scope = "static-only" if args.static_only else "full"
        if args.pause:
            code, payload = request_pause(root, str(args.run_id))
        elif args.status and args.run_id:
            path, report = stored_report(root, str(args.run_id))
            code = 0 if report["status"] == "complete" else 1
            request = (report["status"] == "running" and report.get("invocation_id")
                       and pause_path(path, report["invocation_id"]).is_file())
            payload = {"run_id": report["run_id"], "scope": report["scope"], "status": report["status"],
                       "reason": report.get("reason"), "resume_stage": report["preflight"]["resume_stage"],
                       "pause_requested": bool(request), "report": str(path), "usage": run_usage(report),
                       **({"conversion_timing": conversion_timing(root, report)}
                          if report.get("developer_wait_accounting") == 1 else {}),
                       **({"component_selection": report.get("component_selection"),
                           "selection_command": report.get("selection_command")}
                          if report["status"] == "awaiting_component_selection" else {}),
                       **({"failure_detail": report["failure_detail"]}
                          if report["status"] in {"error", "blocked", "failed"}
                          and isinstance(report.get("failure_detail"), dict) else {}),
                       **({"preflight_diagnostic": {"diagnostics": report["preflight"]["diagnostics"]}}
                          if report["status"] in {"error", "blocked", "failed"}
           and report["preflight"].get("diagnostics", {}).get("findings") else {}),
                       **({"plan_approval": report["plan_approval"]} if "plan_approval" in report else {}),
                       **({"verify_dispatch": report["verify_dispatch"]} if "verify_dispatch" in report else {})}
        elif args.status:
            payload = preflight(root, scope)
            payload.update(approval_payload(root, plan_approval.load(root)))
            code = 0 if payload["status"] == "complete" else 1
        else:
            with project_lock(root) as descriptor:
                code, payload = plan_action(args, root) if plan_decision else run(args, root, scope, descriptor)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        code, payload = 2, {"status": "error", "reason": str(exc)}
        problem = exc
    except KeyboardInterrupt:
        code, payload = 130, {"status": "interrupted"}
    payload["diagnostics"] = diagnose(_CLI_ROOT, entrypoint=__file__, result=payload, exception=problem,
                                       evidence=[payload["report"]] if payload.get("report") else [])
    emit(payload["diagnostics"])
    print(json.dumps(payload, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(guard_cli(main, lambda: _CLI_ROOT, __file__))
