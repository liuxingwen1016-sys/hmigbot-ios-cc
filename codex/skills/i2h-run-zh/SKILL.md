---
name: i2h-run-zh
description: 运行完整的 iOS → HarmonyOS 迁移流水线（spec → plan → execute → verify → retrospect）
---
完整流程使用 `--full-acceptance`，等同于同时传入 `--strict`、`--require-runtime-plan`、`--require-visual-and-ut`、`--require-bound-visual` 和 `--require-behavior`。明确只做静态转换时，给检查器传入 `--static-only`，要求 CHECK-1 和 CHECK-2 通过。其他有限范围使用对应的单项参数。每次前置检查和计时使用同一组规则。

完整验收执行 CHECK-1 至 CHECK-5，并在 Verify 报告中记录 `mode: full`。归档比较后记录项目内的 `visual-scope: <路径>` 和 `visual-comparison-sha256: <比较报告摘要>`。前置检查重放当前批准范围的视觉归档，并核对视觉与行为使用同一签名包、同一设备。

## 目标

按顺序执行五个流水线阶段 skill，完成从 iOS 到 HarmonyOS 的端到端迁移。

在 Codex 安装版中，用户明确要求 `--unattended` 或人工 Plan 操作时，单独启动 shell 子进程执行
`.migbot/bin/i2h run-pipeline --project-root .`。传递用户提供的
`--ios`、`--static-only`、`--resume-from`、`--run-id`、`--stop-after`、`--pause-after-seconds`、
`--pause` 和 `--status`。仅在用户明确授权时传递 `--renew-stage-budget <原因>`。用用户给出的 `--harmony-project`
作为项目根目录，并提示不支持的参数。等待该进程结束，按门禁结果和运行回执交接。
用户要求人工审批时，启动运行传 `--manual-plan-approval`。收到 `awaiting_plan_approval` 后，
向用户展示审批摘要和候选 SHA，结束当前轮。仅凭用户对该候选的明确批准或修改意见，
带原运行 ID 传 `--approve-plan <SHA256>` 或 `--request-plan-changes <意见>`。
用户指示继续后，沿用同一运行 ID。
交互模式按下面的流程在当前会话中执行。

项目存在 `.migbot/plan-approval.json` 时，先用安装版入口读取状态，再决定执行方式。
待审时展示已有候选，审批和续跑沿用原运行 ID；保持 Plan worker 停在审查边界。

阶段前置检查后，需要限定委派任务的累计预算时，使用已安装的 `.migbot/bin/i2h run-task --background`。
执行策略、任务范围、恢复 ID 和回执见 `.migbot/bin/scripts/pipeline/execution-policy.md`。
继续当前会话的其他工作，在依赖交接或诊断时查看回执。固定检查使用正式阶段脚本。

## 1. 检测模式

从当前目录读取 `.migbot/config.json`。

- 如果文件不存在，停止：`"migbot 未安装。请先运行 $i2h-init。"`
- 如果 `confirmed != true`，停止：`"配置未确认。请先运行 $i2h-init。"`

## 2. 运行确定性前置检查

不能仅依据文件是否存在来判断完成。派发任何阶段前先运行可导入的确定性
检查器：

```bash
python3 "${CODEX_PLUGIN_ROOT:-.agents}/skills/i2h-plan/scripts/pipeline_resume.py" \
  --project-root . --summary --full-acceptance \
  --out spec/.i2h/i2h-run-status.json
```

从命令输出的 JSON 读取 `resume_stage`、阶段检查结果与错误码。完整机器回执仍写入 `spec/.i2h/i2h-run-status.json`。诊断需要明细时，从该文件提取具体检查项。
流水线未完成时检查器会返回退出码 `1`，这是正常的恢复场景；应继续读取 JSON，
不能仅凭退出码把它当作阶段失败。
检查器会先解析 canonical indexed-v1 路径，再解析明确支持的旧路径别名。旧路径
会出现在 `legacy_paths` 和对应阶段的 `marker.legacy` 中；探测时不要静默复制或
覆盖旧标记。需要强制所有阶段迁移到 canonical 路径时，使用 `--strict`。

只有以下检查全部通过，阶段才算完成：

- schema-2 marker 的目标输入哈希、`content_sha256` 和每个产物哈希都匹配；
- `i2h-plan` 存在已批准的 schema-2 UI delivery，且其
  `target_input_sha256` 与 spec 证据一致，ownership 检查器返回 `PASS`；
- execute、verify、retrospect 报告包含可识别的身份/状态证据；static-only 运行必须
  明确记录 deferred 的运行时或设备检查以及验证标记。

如果 JSON 的 `status` 是 `incomplete`，派发 `resume_stage`。该阶段的检查错误说明
本阶段需要补齐的工作，包括缺少完成回执。后续阶段的检查在派发前仅用于诊断。
已经被检查器认定完成的阶段可能保留历史诊断，以 `complete` 字段为准。
执行阶段自身的准入规则，收尾复查仍未完成时停止向下推进。
过期的 UI 交付契约应在 Plan 处理，通过后再交 Execute。

启用绑定视觉验收后，`current_ui_delivery.dispatch_diagnostic` 会列出缺转换报告的
单元及其冻结输入状态。READY 单元可走正常 Execute 派发。BLOCKED 单元先处理列出的
输入缺项再重试。UNAVAILABLE 时沿用原 Execute 检查。转换报告补齐前阶段保持未完成。

## 3. 运行各个阶段

每次派发以最新前置检查的 `resume_stage` 为准：

1. 宣布：`"开始阶段 <N>/5: <id>"`
2. 调用 skill：读取 `.agents/skills/<skill-name>/SKILL.md` 并执行该阶段
3. 总结结果（2-3 行）
4. 使用同一条带 `--summary` 的命令再次运行检查器，并检查当前阶段的 `checks`。
5. 当前阶段完成且 `resume_stage` 指向后续阶段才继续。若先前阶段失效，停止执行并报告
   需要恢复的阶段。若 `resume_stage` 为 `complete`，进入结束检查。

从 Spec 到 Verify 用同一预检命令和同一组门禁参数计时。阶段准备和 Skill 调用前，
追加 `--timing start --timing-stage <阶段>`。
退出码 1 表示流水线未完成。JSON 中若已有运行中的 `timing` 回执，则计时已启动。
保存返回的 `timing.run_id`，
后续计时调用都加 `--timing-run <ID>`。设备、判图和本次返修都实际结束后，
第 4 步加 `--timing finish --timing-stage <阶段> --timing-run <ID>`。
有明确失败结果也正常记录结束。同一次调用中的重试继续使用同一 ID。
另一次调用使用新 ID。异常中断保留 running 和未知结束时间。
连续时间统计到 Verify 通过，包含阶段间耗时。跳过 Spec 或缺少任何严格门禁时只记录局部计时。
`timing.observed_wall_seconds` 记录截至最近一次阶段结束的累计实测时间，包含失败尝试和阶段间耗时。续跑或中断时用 `timing.observed_until` 核对实测截止点。两小时达标仍以完整范围的 Verify 通过为准。
分别用 `first_verify_ready_seconds`、`first_verify_start_seconds` 记录首次达到 Verify 准入和首次派发，用 `observed_after_first_verify_seconds` 记录从首次派发到最近一次结束的累计时间。
复盘时用同一命令入口运行 `pipeline_resume.py --project-root <项目> --timing-report --timing-run <ID>`。它只读一份原回执，
按阶段列有效尝试、未完成尝试、阶段间间隔和首次 Verify 派发后的用时。未结束的尝试保留未知时长。
阶段用时包括该次调用中的模型和工具操作。细分模型、设备和判图仍应读取该次调用的独立原始回执。
新回执对照单调时钟与 UTC 墙钟。相差超过两秒时保留局部计时，两者均小于 7,200 秒才可判达标。
正式计时绑定已批准的 Plan 产物和回放校验后的双端视觉与行为回执。Plan 变更、回执缺失或沿用计时前已可识别的同一份回执时，保留用时并输出 `scope_gaps`。
首次计时会绑定本次宿主脚本与指令的摘要。计时中升级或改动这些输入时，保留原回执并重新开始正式计时。历史无摘要回执可继续记录局部用时。

调用 `i2h-execute` 前，必须消费已批准的 UI delivery 契约并生成 ownership 回执：
使用 `stages[i2h-plan].checks.delivery.path` 中返回的路径；下面命令使用的是
canonical 示例。如果检查器选中了支持的旧路径，必须替换为 JSON 返回的路径，不能
硬编码 canonical 文件名：

```bash
python3 "${CODEX_PLUGIN_ROOT:-.agents}/skills/i2h-plan/scripts/ui_state_ownership.py" \
  --project-root . \
  --inventory spec/baseline/ui-delivery-approved.json \
  --out spec/execution/ui-state-ownership.json
```

回执中的 `status` 和前置检查 JSON 中的对应结果都必须为 `PASS`。execute skill
必须使用同一份已批准 inventory，不得重新生成 draft 或静默扩大状态范围。

失败时，停止：`"在 <id> 处停止，因为错误。使用 $i2h-run 恢复。"`

## 4. 五个阶段完成后

最后再次运行检查器。根据 JSON 打印五个阶段的结果，只有 `status: complete` 且
`resume_stage: complete` 时才可宣布流水线完成。

打印五阶段结果、所选验收范围和 `verification.unpassed_checks`。静态转换完成时列出延期的运行时检查。完整验收依据本轮绑定的运行时证据。计时回执有效时单独报告耗时。
