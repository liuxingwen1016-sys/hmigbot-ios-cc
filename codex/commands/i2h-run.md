---
name: i2h-run
description: Run or resume the full iOS → HarmonyOS migration pipeline. 用于运行或续跑鸿蒙化完整流程。
---
Use `--full-acceptance` for an end-to-end run. It enables `--strict`, `--require-runtime-plan`, `--require-visual-and-ut`, `--require-bound-visual`, and `--require-behavior`. For explicitly static-only work, pass `--static-only` to the checker to require CHECK-1 and CHECK-2. For other limited scopes, use the corresponding individual flags. Keep the same policy on every preflight and timing call.

Full acceptance selects CHECK-1 through CHECK-5 and records `mode: full` in the Verify report. Record `visual-scope: <project-relative path>` and `visual-comparison-sha256: <comparison report digest>` after archiving the current comparisons. Preflight replays the approved pairs and checks that visual and behavior evidence use the same signed HAP and device.

## Goal

Sequence the five pipeline-stage skills end-to-end for iOS → HarmonyOS migration.

On a Codex installation, when the user explicitly requests `--unattended`
or a manual Plan approval operation,
run `.migbot/bin/i2h run-pipeline --project-root .` as a separate shell process.
Pass through `--ios`, `--static-only`, `--resume-from`, `--run-id`, `--stop-after`,
`--pause-after-seconds`, `--pause`, and `--status` when supplied. Pass
`--renew-stage-budget <reason>` only when the user explicitly authorizes it.
Use `--manual-plan-approval` on the initiating run when requested. When the
result is `awaiting_plan_approval`, show the review summary and candidate SHA to
the user and end the turn. Pass `--approve-plan <SHA256>` or
`--request-plan-changes <feedback>` with the returned run ID only on the user's
explicit decision. Then resume the same run when the user authorizes continuation.
Use `--harmony-project` as the project root when the user supplies it. Report unsupported flags.
Use its gate result and run receipt for the handoff. Wait for that process;
keep stage execution in the current session for the interactive flow below.

If `.migbot/plan-approval.json` exists, read the installed runner's status
before choosing an execution mode. Report a waiting review and follow its run
ID for decisions and continuation. Keep the Plan worker stopped while the
candidate is awaiting approval.

For a delegated model task that needs cumulative limits, use the installed
`.migbot/bin/i2h run-task --background` entry point after the stage preflight. Read
`.migbot/bin/scripts/pipeline/execution-policy.md` for profiles, scoped prompts,
retry identity, and the task receipt. Continue normal interactive work in the
current session and use the stage scripts for deterministic checks. Read the
local task receipt when its output is needed at a handoff or to diagnose a failure.

## 1. Detect mode

Read `.migbot/config.json` from current directory.

- If file doesn't exist, stop: `"migbot not installed. Run $i2h-init first."`
- If `confirmed != true`, stop: `"Config not confirmed. Run $i2h-init first."`

## 2. Run the deterministic preflight

Do not infer completion from a file existing. Run the importable checker before
dispatching any stage:

```bash
python3 "${CODEX_PLUGIN_ROOT:-.agents}/skills/i2h-plan/scripts/pipeline_resume.py" \
  --project-root . --summary --full-acceptance \
  --out spec/.i2h/i2h-run-status.json
```

Use `resume_stage`, the stage check results, and error codes from the JSON printed by the checker. The full report at `spec/.i2h/i2h-run-status.json` remains the machine receipt. Retrieve a named check from it when a diagnosis needs its detailed evidence.
The checker exits `1` while the pipeline is incomplete; that is the normal
resume case, so continue by reading the JSON rather than treating the exit code
alone as a stage failure.
The checker resolves the canonical indexed-v1 paths first and then the
explicitly supported legacy aliases. A legacy path is reported in
`legacy_paths` and in the stage's `marker.legacy` field; do not silently copy or
replace it while probing. Use `--strict` when a migration policy requires every
stage to be rewritten to canonical paths.

A stage is complete only when all of its checks pass:

- schema-2 markers match the target input hash, their `content_sha256`, and
  every recorded artifact hash;
- `i2h-plan` has an approved schema-2 UI delivery inventory whose
  `target_input_sha256` matches the spec evidence, and the ownership checker
  returns `PASS`;
- execute, verify, and retrospect reports contain recognizable identity/status
  evidence; static-only runs must explicitly record their deferred runtime or
  device checks and verification markers.

If the JSON status is `incomplete`, dispatch exactly `resume_stage`. Its check
errors identify the work to recover in that stage, including missing completion
artifacts. Checks for later stages are diagnostic until their stage is dispatched.
Honor a stage marked complete by the checker even when an acknowledged historical
diagnostic is retained. Apply each dispatched Skill's own prerequisites and stop
advancing if the post-stage check still reports it incomplete. A stale UI delivery
contract must be resolved in Plan before Execute can consume it.

With bound visual verification enabled, `current_ui_delivery.dispatch_diagnostic`
shows the frozen input status for units with missing conversion reports. Recover
READY units through the normal Execute dispatch. For BLOCKED units, resolve the
listed inputs before retrying. Follow the original Execute checks when the
diagnostic is UNAVAILABLE. The stage remains incomplete while reports are missing.

## 3. Run each stage

Use the most recent preflight's `resume_stage` for every dispatch:

1. Announce: `"Starting stage <N>/5: <id>"`
2. Read `.agents/skills/<skill-name>/SKILL.md` and follow that stage.
3. Summarize outcome (2-3 lines)
4. Run the same deterministic checker command with `--summary` again and inspect the current stage's
   `checks` object; never check marker file existence directly.
5. Auto-advance only when that stage is complete and `resume_stage` points
   to a later stage. Halt if an earlier stage became incomplete and report
   the newly required stage. Finish when `resume_stage` is `complete`.

For Spec through Verify, time the actual dispatch with the same preflight command and the same gate flags.
Before stage-specific preparation and Skill invocation, add `--timing start --timing-stage <stage>`.
A return code of 1 reports an incomplete pipeline; when JSON contains a running `timing` receipt, the start succeeded.

Save the returned `timing.run_id` and pass it as `--timing-run <id>` to subsequent timing calls.
Use `--timing finish --timing-stage <stage> --timing-run <id>` for step 4, after any device runs,
visual comparisons and repairs for that attempt have returned. Also finish normally failed attempts.
Keep the timing ID across stages and retries. When a start command omits the ID, it resumes the
unique project receipt whose runtime, gate flags, target input, completed stage markers and
current deterministic resume stage agree. Read `timing.selection` to distinguish `recovered`
from `new` or an `explicit` selection. Finishing still requires the returned run ID.
If a compatible receipt has a running attempt, preserve its unknown end and use its ID to finish
that attempt. If there are multiple compatible predecessors, pass the intended `--timing-run`.
Use `--timing start --timing-stage <stage> --timing-new-run` for a deliberately independent
measurement. Closed receipts and incompatible scope or inputs cannot be recovered. If there is
no matching predecessor, a normal start records a new measurement from the selected stage.
If execution is interrupted without a finish, the receipt retains the running attempt and unknown end time.
Timing measures this invocation through passing Verify, including time between stage attempts.
Use `timing.observed_wall_seconds` for the elapsed span through the last finished
attempt, including failed attempts and gaps. `timing.observed_until` identifies its
cutoff during a retry or interruption. The two-hour result requires passing Verify.
Use `first_verify_ready_seconds` for the first preflight that admits Verify,
`first_verify_start_seconds` for dispatch, and `observed_after_first_verify_seconds`
for the measured span from that dispatch through the latest finished attempt.
Use `pipeline_resume.py --project-root <project> --timing-report --timing-run <id>`
to read one recorded run and summarize attempt durations by stage, gaps between
attempts, and time since the first Verify dispatch. Running attempts keep an
unknown duration. Use the original operation receipts for model, device, and
visual-review breakdowns within attempts.
`verify_attempts` keeps the observed Verify check statuses and, when the current bound reports
can be replayed, the approved visual pair, functional scenario, and AC totals and outcomes.
For an unverified or missing report, the corresponding replay counts stay unavailable.
New receipts compare monotonic time with the UTC elapsed time. A difference
over two seconds marks the measurement partial. Both elapsed values must be
below 7,200 seconds to meet the deadline.
Full timing binds the approved Plan artifact set and replays the raw Verify evidence behind
the summaries. Use the native arrival writer for target screenshot/tree bindings and retain
the original UITest runner results and assertion layouts. Keep native timing evidence in the
derived project's `spec/` evidence tree, and preserve raw files and run identities across
same-run Verify retries. Each native visual capture batch has its original capture run ID.
The timer remembers the project-local native receipt identities found at the start and checks
the original files, their hashes, and their local file times against the measured run window.
This basis observes work in a local project. It cannot independently authenticate artifacts
imported with rewritten provenance. Where raw origin is unproven, keep the observed elapsed
time and report `scope_gaps` without a deadline result. Reformatting or copying known earlier
receipts to different paths does not qualify. Reusable appearance judgements are admitted by
the existing visual contract. The bound native target capture still belongs to the measured run.
Historical full labels without raw runtime provenance remain on disk and appear as partial in
the read-only timing report.
A run resumed after Spec or missing any strict gate flag has partial timing.
Timing binds the active host scripts and instructions at the first start. If they change, retain the
original receipt and start a new measured run. Historical receipts without this fingerprint can record partial timing.

Before invoking `i2h-execute`, consume the approved UI delivery contract and
write the ownership receipt. Use the `path` returned in
`stages[i2h-plan].checks.delivery`; the path below is the canonical example.
If the checker selected a supported legacy candidate, pass that reported path
instead of assuming the canonical filename:

```bash
python3 "${CODEX_PLUGIN_ROOT:-.agents}/skills/i2h-plan/scripts/ui_state_ownership.py" \
  --project-root . \
  --inventory spec/baseline/ui-delivery-approved.json \
  --out spec/execution/ui-state-ownership.json
```

Require `status: PASS` in the receipt and in the preflight JSON. The execute
skill must use the same approved inventory; it must not regenerate a draft or
silently broaden the state scope.

On failure, keep the original stop, exit code and gate result. **MUST READ**
[references/interruption-diagnostics.md](references/interruption-diagnostics.md)
before reporting any blocked/failed/unexpected exit. Present the actual category,
certainty, evidence paths/SHA, impact, executable repair steps and owner, and the
specific user information still needed. Normal incomplete resume and a user
pause are not tool failures. A missing source-surface binding differs from an
unsupported tool capability; diagnostics never approve scope or turn a gate PASS.

## 4. After stage 5

Run the checker one final time. Print the five stage results from its JSON and
continue only when `status` is `complete` and `resume_stage` is `complete`.

Print the stage results, the selected acceptance scope and `verification.unpassed_checks`. Report a completed static run with its deferred runtime checks. Full acceptance uses the current bound runtime evidence. Report the measured time separately when the timing receipt supports it.

## 源码就绪、运行待验的显式交接

项目已明确批准源码优先策略和对应工具修复时，按
[源码优先交接](../i2h-spec/references/source-authoritative-handoff.md)
加载当前交接。默认严格路径保持不变；文件存在、策略文字或源码推断均不能单独证明通过。

Spec 只能用 `mode=source-authoritative` 与
`status=SOURCE_READY_RUNTIME_PENDING` 的精确组合写 schema-2 marker，
同时将 `spec/.i2h/source-authoritative-handoff.json` 作为 artifact。
共享写入器和恢复器都会调用正常 `load(root)` 重验授权、当前源/编译、
语义、Feature/AC/动作及完整 pending；变源、删 pending 或旧交接仍拒绝。
它不是 PASS marker，不代表 Gate B/C、原生或目标运行通过。

该模式下 `stages[].complete` 对 Spec/Plan 表示标明
`validation_scope=source_conversion` 的转换准入；检查
`conversion_complete`、`source_conversion_ready` 和
`runtime_acceptance_complete=false`。Plan 原来的
`complete/errors/runtime_scope` 仍保留，运行缺项在 `runtime_acceptance`
中明确列出。只有当前合法 Spec 源 marker、当前 HANDOFF 和精确 inventory
绑定齐备时，恢复器才使用 `conversion_admission`；完整
`--require-runtime-plan` 不因已批准延后的三类运行缺口阻断转换。
错绑定、缺宿主接线、坏源或归属仍阻断。不要清原错误或改 source-only 为 observed。

继续使用原 Verify 五项检查和真实证据重放。最终 migration 与 retrospect
报告须带同一交接、全部 pending、当前机器/人工差异台账摘要及所有差异 ID；
缺项报告不能标完整。源交接不等于完整运行验收；不得更改旧失败、原件或计时，
运行脚本变化后沿用原计时保护处理。


## 替换组件的开发者选择

读取[选型合同](../i2h-spec/references/component-selection.md)。Spec识别替换需求时必须给2–3方案，完成明确选择后继续；unattended不自选。编排awaiting_component_selection退出，不轮询或消耗模型预算。已有明确同应用选择绑定当轮摘要即可，不重复询问。选择后复用断点输入继续Spec，净转换耗时使用conversion_seconds并单列developer_wait_seconds，保留原wall。
