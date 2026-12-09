# Codex 五阶段编排

在目标鸿蒙工程安装或升级工具，再用 `$i2h-init` 确认 iOS 源码、目标工程和验收环境。默认的 `$i2h-run` 在当前会话执行。需要单独运行时可用 `$i2h-run --unattended`，也可以从已安装的目标工程直接运行以下命令。

Codex 工具包需要 Python 3.10+。无人值守运行使用 macOS 和 Linux 的 POSIX 文件锁、文件描述符传递与进程组回收。Windows 提供 PowerShell 安装入口。macOS 是必跑的 CI 平台，Windows 和 Linux 的静态合同可选跑。[`install-codex.ps1` 与 CI 入口](../codex/README.md)

```bash
.migbot/bin/i2h run-pipeline --status
.migbot/bin/i2h run-pipeline --ios ../ios-app
.migbot/bin/i2h run-pipeline --static-only
.migbot/bin/i2h run-pipeline --run-id <运行ID> --resume-from verify
.migbot/bin/i2h run-pipeline --stop-after plan
.migbot/bin/i2h run-pipeline --status --run-id <运行ID>
.migbot/bin/i2h run-pipeline --pause --run-id <运行ID>
```

默认使用完整验收。加 `--static-only` 时，Verify 必须明确给出 CHECK-1、CHECK-2 的 PASS。声明绑定原始回执摘要的基础检查必须通过重放，CHECK-3 至 CHECK-5 的未通过项仍显示在回执中。静态续跑要再次传入 `--static-only`。在其他目录调用时可用 `--project-root` 或 `--harmony-project` 指定已安装的目标工程。可选的 `--ios` 用于核对已确认的 iOS 路径。

完整模式在 UI 装配后按严格 CHECK-3 标准验收。视觉返修轮次写入项目内账本。两轮后仍失败时，`visual_repair_budget_exhausted` 停在 Execute，待当前签名包取得新的全范围 PASS 后再恢复。交付包冻结后，Verify 复用当前同包同设备的有效视觉归档，再启动全量 CHECK-5。行为验证按已批准范围和已有回执补测。

完整 CHECK-5 通过 `runtime_admission.py run-check5` 启动。它要求已配置的六项驱动证据和当前签名包的目标短路径。源端独立分析可继续。夹具、入口及恢复配置见 [行为验证](../codex/skills/i2h-verify/references/check5-behavior-verify.md)。

每次派发取最新前置检查给出的首个未完成阶段。每阶段只启动一个受现有预算管理的 Codex 子进程。子进程结束后重新验证本阶段和所有前置证据。阶段失败、完成证据不足或前置证据失效时停止。完整验收沿用已批准的 Plan、Execute 门禁和绑定同一签名 HAP 与设备的 Verify 证据。

退出码 `0` 表示当前范围的五阶段证据均通过。`1` 表示状态未完成或编排停止在一个待处理阶段。`2` 表示参数、配置、安装或回执错误。收到可处理的中断时返回 `128 + 信号编号`。`--status` 只运行证据检查。实际运行的 JSON 输出包含 `run_id`、`resume_stage`、`unpassed_checks` 和报告路径。阶段起止时间、子任务账本及最后的门禁结果保存在 `.migbot/pipeline-runs/<运行ID>/manifest.json`，正式业务产物仍按阶段写入 `spec/` 和 `docs/`。

修复回执指出的问题后，使用 `retry_argv` 所给参数续跑。`--resume-from` 核对当前首个未完成阶段，前置证据变化时应先读 `--status`。同一个 `--run-id` 沿用各阶段的累计预算。子进程失败时，`worker_diagnostic` 提供原始日志路径和可用的会话信息。账本拒绝原运行续跑时，`retry_blocked_reason` 给出原因，`retry_argv` 为空。强制终止可能留下运行中的尝试记录，再次启动会重新校验当前证据。无人值守执行还需要可用的本机 Codex CLI。完整设备验收还需要该项目要求的构建、安装、设备权限及相应原件。

`--stop-after plan` 在 Plan 证据通过后暂停。`--pause-after-seconds` 以本次启动的活动时间为阈值，抵达阶段边界时暂停。正在执行的阶段仍受原账本硬时限控制。`--pause --run-id` 请求同一运行在下一阶段边界暂停，退出 `1` 的回执会给出 `paused` 和当前恢复位置。再次启动时省略暂停选项并保留运行 ID。`--status --run-id` 只读保存的运行回执，`--status` 会重新检查当前证据。

## 人工审批 Plan

用 `$i2h-run --unattended --manual-plan-approval` 或已安装的命令启动。Plan 通过草稿核对后，
运行返回 `awaiting_plan_approval` 和退出码 `1`。打开回执中的 `review_summary`，审阅 UI 计划、
功能切片、覆盖、验收绑定、决策账本和占位风险。候选摘要还绑定当期 Spec 和 iOS 源输入。

```bash
.migbot/bin/i2h run-pipeline --manual-plan-approval
.migbot/bin/i2h run-pipeline --status --run-id <运行ID>
.migbot/bin/i2h run-pipeline --run-id <运行ID> --approve-plan <候选SHA256>
.migbot/bin/i2h run-pipeline --run-id <运行ID> --resume-from execute
```

审批命令返回 `0` 代表该次人工确认已封存。批准和继续执行是两次操作。等待时协调器释放项目锁，
同一运行重读待审候选不消耗新的模型额度。修改文档后先带原运行 ID 刷新候选，审批旧摘要会被拒绝。
需要让 Plan worker 按意见重新起草时，执行
`.migbot/bin/i2h run-pipeline --run-id <运行ID> --request-plan-changes "<意见>"`，
随后带原运行 ID 继续至 Plan。新候选需要重新确认。静态运行恢复工作时沿用 `--static-only`。

已经停止且记录了额度拒绝的阶段，在用户明确批准后可以传 `--run-id <运行ID> --resume-from <阶段> --renew-stage-budget "<原因>"` 获得一份独立额度。原阶段账本、已知消耗和未回报消耗均保留。额度按现有策略核算。运行回执同时显示实际回报的输入、缓存读取、输出和未知用量次数。

完整 Verify 曾因证据不足停机时，同一运行重试先重放五项已绑定原件。如果当前仍是同一签名安装及同一组已确认的失败证据，返回 `verify_evidence_unchanged` 与 `verify_dispatch` 摘要，继续停在 Verify。新的证据或需要重建的绑定仍按原编排执行。要用原额度实际重新派发，可在 `--run-id <运行ID> --resume-from verify` 后加 `--rerun-verify`。完整 Verify 的子进程收到有界的检查摘要和失败配对样本，可按条目读取原件。

## 同一 Plan 分批批准和实现

完整计划进入人工审批待批时，可以用已安装的 `i2h feature-batch` 从全量计划选择功能。工具从当前 feature-plan 和逐项覆盖索引复核功能编号、切片依赖、需求摘要及产物归属。

```bash
.migbot/bin/i2h feature-batch --feature F001
.migbot/bin/i2h feature-batch --feature F002
```

预览显示本次申请和实际依赖闭包。批准者在核对闭包后，用相同的 `--feature` 参数加 `--approve <batch_sha256>`。重复操作相同审批幂等，后续可批准其他功能。在待批计划有任何修订后，先生成新候选，再按新摘要确认，旧批次仍可审计。

用 `.migbot/bin/i2h feature-batch --packet <packet_id>` 读取已批准切片、需求、Plan 摘要、可写文件和共享只读文件。开发者可让 Codex 按该切片准备一个 JSON 变更，用 `--apply-change <项目内的变更文件>` 写回。每次只处理一个独占路径，必须有同一候选、切片和写回前摘要。写回前原文及新旧摘要归档，重放已写回的相同变更不重复写文件。共享文件留给整份 Plan 的集成处理。

```json
{
  "packet_id": "slice-01-F001",
  "plan_candidate_sha256": "<Plan 候选 SHA-256>",
  "file": "entry/src/main/ets/pages/Example.ets",
  "base_sha256": null,
  "text": "// 新增文件的完整 ArkTS 内容\n"
}
```

`base_sha256: null` 只适用于尚不存在的文件。批次批准和写回用于增量开发。正式全量 Execute、Verify、Retrospect 仍依当前完整 Plan 审批及完整证据。批次命令不会触发模型任务。
