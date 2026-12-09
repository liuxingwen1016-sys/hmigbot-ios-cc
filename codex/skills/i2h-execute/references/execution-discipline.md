# §1.1 执行铁律 — 决策来源与禁止交互

**S1-V 用户选择例外**：Stage 1 可选双端对比的执行 / 跳过必须由用户明确选择；复用本次运行已有选择，否则在 S1-V 收口点询问并等待，不按 default-policy 自动裁定。其他决策和门禁仍按本文执行。


> 本文件是 i2h-execute SKILL.md §1.1 + §2 启动必读 的**完整执行规范**。SKILL.md 仅保留摘要 + 指针；执行到该步时 **MUST Read 本文件全文**。
> 执行依据来自通过机械预检的 Spec 与 Plan、`spec/decision-ledger.md` 中适用的决策及已有项目指令。
> 宿主别名 **`PROJECT_INSTRUCTIONS_FILE`**：Codex → 项目根 `AGENTS.md`；Codex → 项目根 `AGENTS.md`。下文统一用此别名；正确性不依赖宿主对该文件的自动注入，必须显式 Read。

## 启动必读

> 把 ledger 与项目指令文件强制拉进当前 skill 执行 context，

1. **`Read PROJECT_INSTRUCTIONS_FILE`**（按上述宿主别名解析，若存在）
   - 读取项目准则与已有决策指针。阶段准入以现行机械预检及获批范围为准。

2. **`Read spec/decision-ledger.md` 中的阶段审批记录和相关技术决策**（有决策索引时优先读索引）
   - 先以 Plan 技能的 `scripts/pipeline_resume.py --project-root . --summary` 复核 `stages` 中 `i2h-spec` 和 `i2h-plan` 均 `complete`。沿用本轮参数，完整验收传 `--full-acceptance`。以有效标记与已批准交付清单判定阶段准入。
   - **正文按需 grep**：执行某 Slice/页触及某类目时，再 `grep -A 12 "### D-0NN" spec/decision-ledger.md` 取该条完整正文（背景/候选/依据/影响）。**禁止无差别 Read 整份 234 行 ledger** —— 实测旧流程 26 个 agent 整份吞全文 × cache_read 是控制面膨胀主因之一；索引 + 按需 grep 降 ~80% 注入量、零决策内容丢失。
   - 账本没有索引时按本轮任务的功能、类目、决策号定位相关小节。
   - 账本缺失或阶段机械校验未通过时记录原因，回到对应阶段恢复有效的批准和决策证据。只使用已经发生的审批。

启动必读完成后，再自动读取 `spec/baseline/plans/` 下已审批的双计划文件（见 SKILL.md §2 表）。

## 执行铁律（HARD-GATE）

execute 阶段的歧义应在 i2h-spec / i2h-plan 的 grill 嵌入点已经清零。本阶段只负责**按决策推进**，不再交互式追问。

范围以获批的 iOS 规格和 Plan 为准，前置决策从 **`spec/decision-ledger.md`** 读取。

凡 execute 期遇到以下任一情形，**必先 grep `spec/decision-ledger.md` 对应类目**：
- 范围取舍 / 技术替代 / UX 行为差异 / 工程配置 / 数据策略 类判断
- 与 plan / spec 现有描述冲突
- 触发条件超出 plan 既定 task 范围
- 任何 SKILL.md 既有段落中写有「提示用户三选一」「除非用户指定 blocking」「要求人工补 plan」等交互动作

执行规则：
- ledger 命中 → 按之执行，**严禁询问用户**
- ledger 未命中 → 范围内且已有充分依据的选择可按 [Spec 门禁处理](../../i2h-spec/references/gate-handling.md#7-无人值守自动确认) 的默认规则裁定，记录 D 编号、原始依据及 `approval_source: default-policy`，并在迁移报告记录缺口。涉及批准范围变更、权限或未解决的硬门禁时按原阶段规则回到对应审批。
- ledger 与其他文档冲突 → **ledger 优先**
- Plan 待修订项段落 → 直接按本表覆盖 plan 原文，不再核对 plan 当前措辞

## 决策缺口段 schema（写入 spec/migration-report.md）

```markdown
## 决策缺口（execute 期未命中 ledger）

| 缺口 ID | 触发位置 | 类目候选(C0–C17 或 escape) | 现象 | 裁定 D 编号（阻断范围） | 上报时间 |
|---------|---------|---------------------------|------|---------|---------|
| G-001 | Stage 3 Slice 5 Step 3c | C8 SDK 策略 | F005 涉及 X SDK，ledger 未定占位/降级策略 | D-052（default-policy：留桩 + registry thirdparty-sdk） | YYYY-MM-DD HH:mm |
```

每条缺口由回流到 spec/plan grill 的下一轮拷问，或经评审升级为 checklist 新类目。
