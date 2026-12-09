"""Additive, evidence-bound interruption reports. No gate decisions or file writes."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

CATEGORIES = frozenset({"tool", "source", "configuration", "scope_decision", "evidence", "undetermined"})
PREFIX = "I2H_DIAGNOSTICS_JSON: "
PAGE = re.compile(r"page_\d{4}_[A-Za-z][A-Za-z0-9_]*")
SHA = re.compile(r"[a-f0-9]{64}")
CODE = re.compile(r"[A-Z][A-Z0-9_]*(?:\.[A-Z0-9_]+)+")
LABEL = {"tool": "工具", "source": "源码", "configuration": "配置",
         "scope_decision": "范围决策", "evidence": "证据", "undetermined": "根因未定"}
PAUSED = {"paused", "pause_requested", "interrupted"}
STOPPED = {"blocked", "failed", "error", "fail", "halt", "runner_error"}
METADATA = ("failure_code", "failure_category", "failure_subjects", "failure_evidence", "repair_steps")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _strings(value):
    return [s for s in value if _text(s)] if isinstance(value, list) else []


def _json(path):
    def pairs(rows):
        out = {}
        for key, value in rows:
            if key in out:
                raise ValueError("duplicate diagnostic evidence key")
            out[key] = value
        return out
    data = json.loads(path.read_bytes(), object_pairs_hook=pairs)
    if not isinstance(data, dict):
        raise ValueError("diagnostic evidence is not an object")
    return data


def _reference(root, item):
    if isinstance(item, (str, Path)):
        item = {"path": str(item)}
    if not isinstance(item, dict) or not _text(item.get("path")):
        return None
    path = Path(item["path"]).expanduser()
    if not path.is_absolute():
        path = root / path
    path = path.resolve()
    expected = item.get("sha256") if isinstance(item.get("sha256"), str) else None
    result = {"path": str(path), "sha256": None, "status": "missing_or_unreadable"}
    if expected is not None:
        result["expected_sha256"] = expected
    if type(item.get("line")) is int and item["line"] > 0:
        result["line"] = item["line"]
    if (isinstance(item.get("lines"), list) and len(item["lines"]) == 2
            and all(type(x) is int and x > 0 for x in item["lines"])):
        result["lines"] = item["lines"]
    try:
        result["sha256"] = sha256(path.read_bytes()).hexdigest()
        result["status"] = ("sha256_mismatch" if expected is not None and expected != result["sha256"] else "verified")
    except (OSError, ValueError):
        pass
    return result


def _references(root, items):
    result = []
    for item in items:
        row = _reference(root, item)
        if row is not None and row not in result:
            result.append(row)
    return result


def capture_exception(exc):
    """Keep optional typed producer metadata and the original exception, JSON-safely."""
    original = exc
    selected = {}
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        current = {key: getattr(exc, key, None) for key in METADATA}
        if isinstance(current["failure_category"], str) and current["failure_category"] in CATEGORIES:
            selected = current
            break
        if isinstance(current["failure_code"], str) and CODE.fullmatch(current["failure_code"]):
            selected = current
            break
        if not selected:
            selected = current
        exc = exc.__cause__ or exc.__context__
    result = {"original_message": str(original), "exception_type": type(original).__name__}
    category = selected.get("failure_category")
    if isinstance(category, str) and category in CATEGORIES:
        result["failure_category"] = category
    code = selected.get("failure_code")
    if isinstance(code, str) and CODE.fullmatch(code):
        result["failure_code"] = code
    result["failure_subjects"] = _strings(selected.get("failure_subjects"))
    evidence = selected.get("failure_evidence")
    result["failure_evidence"] = [dict(x) for x in evidence if isinstance(x, dict)] if isinstance(evidence, list) else []
    steps = selected.get("repair_steps")
    result["repair_steps"] = [dict(x) for x in steps if isinstance(x, dict) and _text(x.get("action"))] if isinstance(steps, list) else []
    result["traceback_evidence"] = []
    tb = original.__traceback__
    while tb is not None:
        result["traceback_evidence"].append({"path": tb.tb_frame.f_code.co_filename, "line": tb.tb_lineno,
                                             "function": tb.tb_frame.f_code.co_name})
        tb = tb.tb_next
    if ("failure_category" not in result
            and any(Path(x["path"]).name == "ios_page_contract.py" and x["function"] == "safe_area_states"
                    for x in result["traceback_evidence"])
            and ": unresolved safe area source evidence:" in result["original_message"]):
        result.update(failure_category="evidence", failure_code="EVIDENCE.SAFE_AREA_UNRESOLVED",
                      failure_subjects=list(dict.fromkeys(PAGE.findall(result["original_message"]))),
                      failure_basis="exact_safe_area_contract")
    for key in ("original_process", "upstream_diagnostics"):
        value = getattr(original, key, None)
        if isinstance(value, dict):
            # These structures are created by the entrypoint, not arbitrary exception attributes.
            result[key] = value
    return result


def tagged(exc, code, category):
    """Add metadata without changing exception type, text or the existing catch contract."""
    exc.failure_code = code
    exc.failure_category = category
    return exc


def _default_steps(category):
    actions = {
        "tool": ("tool-maintainer", "保留原失败及工具版本，复现最小输入，修复工具候选并回归后重跑原命令。"),
        "source": ("ios-source-owner", "核对生产者报告的精确源码/原生构建诊断；先只读复现，未经业务源码授权不改原始iOS。"),
        "configuration": ("project-owner", "核对当前命令、已确认工程路径和配置文件，补齐明确缺项后重跑原命令。"),
        "scope_decision": ("project-owner", "审阅当前候选、职责与未决证据；按原审批入口作明确范围决定，不代替用户批准。"),
        "evidence": ("migration-evidence-owner", "读取所列原件与失败回执，沿真实入口补足该状态的证据，再执行原门禁。"),
        "undetermined": ("migration-diagnostician", "保留实际命令、原stdout/stderr及当前回执，做最小只读复现后区分工具、源码和配置；证据不足不改源码。"),
    }
    owner, action = actions[category]
    return [{"owner": owner, "action": action, "validation": "重跑同一原命令；原exit/status/gates仍是唯一通过条件。"}]


def _finding(root, record, evidence, *, phase=None):
    category = record.get("failure_category")
    if not isinstance(category, str) or category not in CATEGORIES:
        category = "undetermined"
    code = record.get("failure_code")
    if not isinstance(code, str) or not CODE.fullmatch(code):
        code = "DIAGNOSTIC." + category.upper()
    message = record.get("original_message", record.get("reason", ""))
    if not isinstance(message, str):
        message = "未提供可读原始诊断"
    certainty = ("confirmed_error_contract" if record.get("failure_basis") == "exact_safe_area_contract"
                 else "producer_reported" if category != "undetermined" else "undetermined")
    summary = LABEL[category] + "归因：" + message
    steps = [dict(x) for x in record.get("repair_steps", []) if isinstance(x, dict) and _text(x.get("action"))] if isinstance(record.get("repair_steps"), list) else []
    for step in steps:
        if not _text(step.get("owner")):
            step["owner"] = "migration-diagnostician"
        if not _text(step.get("validation")):
            step["validation"] = "重跑原命令及原门禁，不能将诊断当PASS。"
    if phase == "pipeline_timing" and message == "timing run runtime changed":
        category, code, certainty = "tool", "TOOL.RUNTIME_FINGERPRINT_CHANGED", "confirmed_error_contract"
        summary = "当前工具运行指纹与原计时回执失配，常见于工具升级或工具文件变更；这是运行状态不兼容，须核对版本，不能据此断言iOS源码错误。"
        steps = [
            {"owner": "migration-orchestrator", "action": "保留原计时回执、旧运行ID及未知结束时间，不改写旧runtime_sha256。",
             "validation": "确认原计时JSON字节和摘要未改变。"},
            {"owner": "migration-orchestrator", "action": "读取当前preflight的resume_stage；使用当前工具新开--timing start --timing-stage <当前阶段> --timing-new-run，披露跨工具版本计时不连续。",
             "validation": "新运行记录当前工具指纹；原阶段门禁仍须真实通过。"},
        ]
    if code in {"TOOL.SOURCE_SURFACE.HOSTED_UNSUPPORTED", "TOOL.SOURCE_SURFACE.UNSUPPORTED_RELATION"}:
        summary = "工具尚不支持该源表面/继承关系的验证能力；保留原BLOCKED，不能归为iOS源码错误或猜测外部服务配置。"
    original_process = record.get("original_process")
    hints = [*evidence]
    for key in ("failure_evidence", "traceback_evidence"):
        if isinstance(record.get(key), list):
            hints.extend(record[key])
    row = {
        "category": category, "code": code, "certainty": certainty,
        "attribution_basis": "typed_producer_metadata" if certainty == "producer_reported" else certainty,
        "summary_zh": summary, "original_message": message,
        "exception_type": record.get("exception_type"), "subjects": _strings(record.get("failure_subjects")),
        "evidence": _references(root, hints),
        "impact_zh": "本次操作保持原失败/阻断及原退出码；相关后续阶段或验收尚不能判定完成。",
        "repair_steps": steps or _default_steps(category), "user_information": [],
    }
    if isinstance(original_process, dict):
        row["original_process"] = original_process
    if category == "scope_decision":
        row["user_information"] = ["当前候选SHA及保留职责的明确范围决定；若补入口，应提供当前版本真实可达路径。"]
    return row


def _source_binding_context(root, subject):
    """Diagnostic context only: a draft is source evidence, never scope approval."""
    paths = ("spec/.i2h/resources-inventory.json", "spec/.i2h/source-surface-formal-review-draft.json")
    if not PAGE.fullmatch(subject):
        return None, "subject_is_not_an_exact_native_page_id"
    registry = root / "spec/.i2h/source-surface-applicability.json"
    if registry.exists() or registry.is_symlink():
        return None, "registry_present_do_not_infer_invalidity_or_capability_from_safe_area"
    try:
        inv, review = (_json(root / p) for p in paths)
        target = inv["target_input_sha256"]
        membership = inv["resources"]["source_build_membership"]
        if (review.get("schema_version") != 1 or not _text(review.get("reviewer"))
                or not isinstance(target, str) or not SHA.fullmatch(target)
                or review["target_input_sha256"] != target
                or membership["target_input_sha256"] != target
                or membership["schema_version"] != 2):
            return None, "target_or_build_identity_mismatch"
        build_sha = sha256(json.dumps(membership, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        if (any(not _text(membership.get(k)) for k in
                ("project", "target", "architecture", "configuration_destination"))
                or not isinstance(membership.get("swift_source_files"), list)
                or not isinstance(membership.get("clang_source_files"), list)):
            return None, "selected_compiler_membership_incomplete"
        if review["build_scope_sha256"] != build_sha:
            return None, "review_build_scope_mismatch"
        rows = [p for index, p in enumerate(inv["pages"], 1)
                if (p.get("page_id") or f"page_{index:04d}_{p['view_name']}") == subject]
        reviewed = [p for p in review["subjects"] if p.get("page_id") == subject]
        if len(rows) != 1 or len(reviewed) != 1:
            return None, "native_subject_or_review_identity_not_unique"
        native, reviewed = rows[0], reviewed[0]
        if reviewed["classification"] not in {"base_controller", "embedded_host"}:
            return None, "review_does_not_classify_source_as_base_or_embedded"
        source_root = Path(inv["project_root"]).resolve(strict=True)
        primary = {"path": native["file_path"], "lines": [native["declaration_line"], native["declaration_end_line"]],
                   "sha256": native["source_sha256"]}
        if (primary["path"] not in set(membership.get("swift_source_files", []))
                | set(membership.get("clang_source_files", []))):
            return None, "source_declaration_is_not_in_selected_compiler_membership"
        if reviewed["source"] != primary:
            return None, "review_declaration_is_not_exact_current_inventory_declaration"
        source = (source_root / primary["path"]).resolve(strict=True)
        if not source.is_relative_to(source_root):
            return None, "source_escapes_selected_ios_root"
        refs = [{"path": str(root / p)} for p in paths]
        refs.append({**primary, "path": str(source)})
        for key in ("build_log", "file_list"):
            item = membership[key]
            if not isinstance(item, dict) or not isinstance(item.get("sha256"), str) or not SHA.fullmatch(item["sha256"]):
                return None, "build_reference_is_not_hash_bound"
            path = Path(item["path"])
            if not path.is_absolute():
                path = root / path
            if not path.resolve(strict=True).is_relative_to(root):
                return None, "build_reference_escapes_project"
            refs.append({**item, "path": str(path)})
        scope = reviewed["scope_evidence"]
        if not isinstance(scope, list) or not scope:
            return None, "review_has_no_positive_source_scope_evidence"
        for ref in scope:
            if not isinstance(ref, dict) or not isinstance(ref.get("sha256"), str) or not SHA.fullmatch(ref["sha256"]):
                return None, "review_scope_source_is_not_hash_bound"
            path = (source_root / ref["path"]).resolve(strict=True)
            if not path.is_relative_to(source_root):
                return None, "scope_reference_escapes_ios_root"
            refs.append({**ref, "path": str(path)})
        evidence = _references(root, refs)
        if not all(x["status"] == "verified" for x in evidence):
            return None, "current_source_or_reviewed_build_reference_missing_or_stale"
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None, "source_review_or_build_context_unavailable"
    row = _finding(root, {"failure_code": "TOOL.SOURCE_SURFACE.BINDING_REQUIRED", "failure_category": "tool",
                          "failure_subjects": [subject],
                          "original_message": "工具源表面绑定未完成"}, evidence=[])
    row.update(certainty="verified_context", attribution_basis="exact_declaration_source_review_and_build_hashes; not_scope_approval",
               summary_zh="工具源表面绑定未完成：当前声明经独立源审阅标为基类/嵌入表面，但项目尚无源表面绑定。原安全区证据仍未通过；不能制造独立窗口或归为源码错误。",
               evidence=evidence, tool_state="binding_not_applied",
               capability_state="not_inferred_from_missing_registry")
    row["repair_steps"] = [
        {"owner": "migration-orchestrator", "action": "先核对已安装能力：已有相应能力时应用合法scope/消费者绑定；仅在原诊断明确unsupported时另修工具候选，不能把未应用绑定等同扫描器未修。",
         "validation": "核对工具版本/能力回执，再执行原source-surface校验；safe-area/源码/消费者门禁不放宽。"},
        {"owner": "project-owner", "action": "复核真实职责、消费者及未决范围，按既有流程作明确scope决定并生成合法绑定；独立审阅草稿不是批准。",
         "validation": "由原source-surface公共reader重新验证全部source/build/review/decision及消费关系。"},
        {"owner": "migration-orchestrator", "action": "绑定和证据齐备后重跑同一Spec门禁；基类/嵌入职责随真实消费者验收，不造独立截图。",
         "validation": "保留此前BLOCKED原件，仅新回执可记录新结果。"},
    ]
    return row, "verified_current_source_and_build_without_registry"


def _records(value):
    if isinstance(value, list):
        for item in value:
            yield from _records(item)
    elif isinstance(value, dict):
        if any(key in value for key in ("failure_category", "failure_code", "original_message")):
            yield value
            if isinstance(value.get("upstream_diagnostics"), dict):
                yield from _records({"diagnostics": value["upstream_diagnostics"]})
            return
        stages = value.get("stages")
        if isinstance(stages, list):
            active = value.get("resume_stage")
            current = next((r for r in stages if isinstance(r, dict) and r.get("stage") == active), None)
            if current is not None:
                yield from _records(current.get("checks", {}))
            stages = None
        for key, child in value.items():
            if key not in {"stages", "diagnostics", "original_process"}:
                yield from _records(child)
        diag = value.get("diagnostics")
        if isinstance(diag, dict):
            for row in diag.get("findings", []) if isinstance(diag.get("findings"), list) else []:
                if isinstance(row, dict):
                    yield {"failure_category": row.get("category"), "failure_code": row.get("code"),
                           "failure_subjects": row.get("subjects"), "failure_evidence": row.get("evidence"),
                           "original_message": row.get("original_message"), "repair_steps": row.get("repair_steps")}


def _diagnose(root, *, entrypoint, result=None, exception=None, evidence=(), phase=None):
    root = Path(root).expanduser().resolve()
    result = result if isinstance(result, dict) else {}
    status = str(result.get("status", "")).lower()
    if exception is None and status in PAUSED:
        return {"schema_version": 1, "language": "中文", "disposition": "paused", "findings": [],
                "summary_zh": "暂停或中断记录保留当前阶段与未知结束时间；不据此判定工具故障。"}
    evidence = [str(entrypoint), *evidence]
    records = [capture_exception(exception)] if exception is not None else list(_records(result))
    if exception is not None:
        upstream = getattr(exception, "upstream_diagnostics", None)
        if isinstance(upstream, dict):
            records.extend(_records({"diagnostics": upstream}))
    findings = [_finding(root, row, evidence, phase=phase) for row in records]
    if not findings and status == "awaiting_plan_approval":
        findings = [_finding(root, {"failure_category": "scope_decision", "failure_code": "SCOPE.PLAN_APPROVAL_REQUIRED",
                                    "original_message": "当前候选等待明确批准或修改意见"}, evidence)]
    ordinary_missing = (isinstance(result.get("findings"), list) and bool(result["findings"])
                        and all(isinstance(x, dict) and x.get("rule") == "GATE.SPEC_INCOMPLETE"
                                and "failure_detail" not in x for x in result["findings"]))
    if not findings and status in STOPPED and not ordinary_missing:
        findings = [_finding(root, {"original_message": str(result.get("reason") or "失败生产者未提供归因证据")}, evidence)]
    contexts = []
    for row in list(findings):
        if row["category"] != "evidence":
            continue
        subjects = row["subjects"] or PAGE.findall(row["original_message"])
        for subject in dict.fromkeys(subjects):
            extra, reason = _source_binding_context(root, subject)
            contexts.append({"subject": subject, "result": reason})
            if extra is not None:
                findings.append(extra)
    unique = []
    for row in findings:
        if not any((r["code"], r["subjects"], r["original_message"]) ==
                   (row["code"], row["subjects"], row["original_message"]) for r in unique):
            unique.append(row)
    disposition = ("awaiting_decision" if status == "awaiting_plan_approval" else "diagnosed" if unique
                   else "complete" if status in {"complete", "pass"} else "incomplete")
    return {"schema_version": 1, "language": "中文", "disposition": disposition,
            "summary_zh": "；".join(r["summary_zh"] for r in unique) or
                          ("流程完成，未发现新增异常。" if disposition == "complete" else "流程尚未完成，按resume_stage续跑；这本身不是工具故障。"),
            "findings": unique, "source_binding_context": contexts}


def diagnose(root, *, entrypoint, result=None, exception=None, evidence=(), phase=None):
    """Reporting failure must never replace the original status, exception or exit code."""
    try:
        report = _diagnose(root, entrypoint=entrypoint, result=result, exception=exception,
                           evidence=evidence, phase=phase)
        json.dumps(report, ensure_ascii=False)
        return report
    except Exception as diagnostic_error:
        message = str(exception) if exception is not None else str(
            result.get("reason", "") if isinstance(result, dict) else "")
        row = {"category": "undetermined", "code": "DIAGNOSTIC.REPORTING_FAILED",
               "certainty": "undetermined", "attribution_basis": "diagnostic_collection_failed",
               "summary_zh": "异常诊断收集本身失败；原错误和门禁结果保留，业务根因尚未查明。",
               "original_message": message, "exception_type": type(exception).__name__ if exception else None,
               "subjects": [], "evidence": [], "impact_zh": "新增报告不可用于判断通过或替代原退出码。",
               "repair_steps": _default_steps("undetermined"), "user_information": []}
        return {"schema_version": 1, "language": "中文", "disposition": "diagnosed",
                "summary_zh": row["summary_zh"], "findings": [row],
                "diagnostic_error": type(diagnostic_error).__name__ + ": " + str(diagnostic_error)}


def emit(diagnostics):
    try:
        if diagnostics.get("findings"):
            print("异常归因：" + diagnostics["summary_zh"], file=sys.stderr)
            print(PREFIX + json.dumps(diagnostics, ensure_ascii=False), file=sys.stderr)
    except Exception:
        # Additive stderr reporting cannot turn the original success/failure into a different exit.
        pass


def guard_cli(main, root, entrypoint):
    try:
        return main()
    except Exception as exc:
        emit(diagnose(root(), entrypoint=entrypoint, exception=exc))
        raise


def upstream_failure(exc, command, process):
    """Keep child stdout/stderr verbatim; consume only our explicit diagnostic envelope."""
    exc.original_process = {"argv": list(command), "exit_code": process.returncode,
                            "stdout": process.stdout, "stderr": process.stderr}
    for line in process.stderr.splitlines():
        if line.startswith(PREFIX):
            try:
                value = json.loads(line[len(PREFIX):])
                if isinstance(value, dict) and value.get("schema_version") == 1:
                    exc.upstream_diagnostics = value
            except (ValueError, TypeError):
                pass
    return exc


class DiagnosticArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, diagnostic_root=None, diagnostic_entrypoint=None, **kwargs):
        self.diagnostic_root = diagnostic_root or Path.cwd
        self.diagnostic_entrypoint = diagnostic_entrypoint or __file__
        super().__init__(*args, **kwargs)

    def error(self, message):
        exc = tagged(ValueError(message), "CONFIG.ARGUMENTS_INVALID", "configuration")
        emit(diagnose(self.diagnostic_root(), entrypoint=self.diagnostic_entrypoint, exception=exc))
        super().error(message)
