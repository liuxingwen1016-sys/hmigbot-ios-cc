---
name: i2h-plan
description: iOS→HarmonyOS 迁移的执行计划生成（Pipeline 第二步）：读已审批的 spec/baseline/，产出 UI 转换计划 ui-plan.md 和功能执行计划 feature-plan.md。当用户说"生成计划""怎么做这个迁移""下一步怎么做"时触发。不要用于：生成 Spec（用 i2h-spec）或执行代码（用 i2h-execute）；spec/baseline/ 未就绪时提示先跑 i2h-spec。
metadata:
  type: pipeline
  domain: migration
  tags:
  - pipeline
  - migration
---
# i2h-plan

## 启动检查 — 待办 findings

读 `spec/.i2h/open-findings.json`（不存在 = 首轮，直接开工）：

| 情况 | 行动 |
|---|---|
| 有 `owner_stage: plan` 的条目 | 先处理这些，再做本轮正常工作；处理完重跑 `scripts/lint_plan_coverage.py` 确认消失 |
| 有 `owner_stage` 属**上游阶段**且 `severity: blocking`、未带 `decision_ref` 的条目 | 🔴 **拒绝开工**，列出条目并回到该阶段（i2h-spec）处理；上游按序：spec > plan > execute > verify |

---

## 关键约束（Critical）

以下任一违反均 **plan FAIL**：

- **indexed 布局唯一**：feature-plan.md = 纯调度索引（无状态列、无复述、无依赖 ASCII 树）；Base 层正文外置 `plans/base-plan.md`（只读无 checkbox/evidence，仅 Stage 2 消费）；逐 slice 账本在 `plans/slices/slice-NN-<fid>.md`。模板见 [templates/feature-plan-template.md](./templates/feature-plan-template.md) §必填规则。
- **slice 文件三铁律**（模板见 [templates/slice-plan-template.md](./templates/slice-plan-template.md)）：① 调度表非详案（scope 名字级、spec_refs 指针）；② 生成后只读（无 checkbox/evidence/状态字段，完成性由机械校验+组 brief 记录）；③ 不持有占位（plan 期占位直写 `spec/placeholder-registry.md`）。
- **编排派发（§3.0，HARD-GATE）**：P0 kernel → P1 三写并行（A=ui-plan / B=base-plan / C=slices+registry）→ P2 收拢（定组/索引/coverage/审批）。单线程降级时按序自跑、零行为差异。详见 [references/plan-dispatch.md](./references/plan-dispatch.md)。
- **覆盖率阈值（§7，12 项校验）**：P0 功能 100% / P1 ≥80% / UI 页面 100% / Placeholder 白名单 100% / Complex anchor 100% / 对接点归属 100% / 组件嵌入 100% / 数据链路扇出 100% / 分层 5 项 / 功能分组符合规则。任一失败 → 阻断。
- **Final Verification 必带 2 task**（模板见 [templates/feature-plan-template.md](./templates/feature-plan-template.md) §FV）：FV-1（Final Structural Closure，调 arkts-structural-closure pipeline 模式）+ FV-2（终态全量编译，调 hmos-builder agent）；顺序固定。
- **References / Templates 强制加载（HARD-GATE）**：本 skill body 中所有 `[references/X.md]` / `[templates/Y.md]` 引用，在对应步骤执行时**必须** Read 整个文件作为执行规范，不得仅靠 body 摘要或字段名提示执行。跳过加载 = PROCESS_VIOLATION。

---

## 1. 定位

Pipeline 第二步（在 i2h-spec 之后、i2h-execute 之前）：spec 已审批 → 生成双计划（UI / 功能）→ 交 i2h-execute 执行。

为必交单元声明 `routed_page`、`embedded` 或 `hosted_destination`。依据原 iOS 宿主、呈现方式和调用点，为每个 `embedded` 和 `hosted_destination` 槽位填写项目内相对 `.ets` 路径、ArkTS builder 和与单元输出一致的子组件符号。目标宿主可在 Execute 生成。清单校验、审批与恢复入口都会检查这些字段。

`bindSheet` 与 `bindContentCover` 槽位的 `host_builder` 写承载子组件的 `@Builder`，也就是弹层调用的内容参数，如 `RootView.recipeSheet`。宿主的 `build` 负责挂载弹层。同一单元有多个宿主时逐项指定各自的内容 builder。验证或审批报 `MODAL_HOST_BUILDER_IS_BUILD` 时，根据报出的宿主文件及 integration 下标修订清单。既有批准清单续跑可读，该诊断列为警告，Execute 仍检查实际接线。

草稿的 `presentation.swiftui_modal_hosts` 按视图声明列出 SwiftUI 弹层宿主、挂载方式与源码锚点。为每条记录填写目标宿主文件、内容 builder 与对应 `source_ref`。新草稿校验或审批报 `SWIFTUI_MODAL_HOST_SLOT_MISSING` 时补齐实际接线。既有批准清单的只读预检显示警告。修订时保留批准范围和验收证据，重新验证候选清单。

同一个源自绘组件在多个页面的真实调用点出现时，在 UI 计划的共享组件项记录源声明锚点、调用页面与参数、目标文件和单一写入者。页面任务引用该文件，统一收尾核对各调用点的参数及接线。例如按源数据动态绘制的 Shape，其颜色分支和不同宿主尺寸属于组件契约。

**禁止代码生成**：本阶段只产出计划，不写任何 `.ets` 代码（代码生成是 i2h-execute 职责）。

---

## 2. 输入

先用本技能的 `scripts/pipeline_resume.py --project-root . --summary` 复核 `stages` 中 `i2h-spec` 的 `complete`。沿用本轮验收参数，完整验收传 `--full-acceptance`。Spec 未完成时按回执修复上游。通过后读取已获批的 Spec 产出物与 `spec/decision-ledger.md` 中的 Gate C 和相关决策。旧项目以现有机械校验认可的 Spec 标记续跑。

```
spec/baseline/
├── ui-manifest.md              # UI 页面清单
├── feature-index.md            # 功能列表 + 依赖关系
├── feature-base.md             # Base 层公共能力清单
├── features/                   # 逐功能 spec
│   └── F<NNN>-*.md
└── ui/                         # 逐页面 spec
    └── page_<NNNN>.md
```

可选输入（存在时读取）：
- `spec/baseline/api-inventory/` — API 事实源（Step 3c scope 与 suggested_skills+）
- `spec/baseline/api-inventory/data-chains/chain-auth.md` — 登录链路契约（Step 4.3 数据链路扇出）
- `spec/.i2h/ui-coverage-report.md` — UI 覆盖报告（存在时校验 status=PASS）

---

## 3. 双计划生成

### 3.0 编排协议（P0 → P1 → P2，HARD-GATE）

**完整规范见 [references/plan-dispatch.md](./references/plan-dispatch.md)**（本节仅摘要）。

**P0: 内核裁决**（主线程）
1. 读取输入（feature-index / ui-manifest / feature specs）
2. 拓扑排序（计算 depends_on）
3. **归属消歧**（owning_slice 裁决，4 条规则，见 [templates/ui-plan-template.md](./templates/ui-plan-template.md) §归属消歧）
4. hub / 横切判定（见 §3b Step 5 隐式关系兜底）
5. Slice 定号（Slice N ↔ F-ID 1:1）
6. 核对 Base 需要的公共能力 F-ID。把它们交给 Base writer 的规格视图，作为共享章节之外的补充。

**P1: 三写并行**（3 个 agents，单写者纪律）
- Agent A: 生成 `ui-plan.md`（写权：仅此文件）
- Agent B: 生成 `base-plan.md`（写权：仅此文件；P-B 行信封带回）
- Agent C: 生成 `slices/*.md` + 直写 `placeholder-registry.md`（写权：plans/slices/* + spec/placeholder-registry.md）

派发 prompt 模板见 [references/plan-dispatch.md](./references/plan-dispatch.md) §P1-A/B/C。
各 writer 使用该模板中的 `plan_input_view.py` 角色读取规则。P0 和 P2 使用完整规格进行裁决和对账。

P1 使用 `scripts/parallel_dispatch.py` 的依赖组调度，默认最多 4 个 worker。每个
worker 只写自己的临时目录和 checkpoint，checkpoint 位于
`spec/.i2h/checkpoints/plan/group-N/`，包含真实 UTC 起止时间、排队时间、retry、cache
hit 和 usage。单个请求异常时，只重试失败的 worker，并保留其他 worker 的结果。主线程
按 feature/slice ID 稳定排序后一次性 merge，再执行 lint 和 gate。

需要限定非交互 writer 的累计预算时，按 `.migbot/bin/scripts/pipeline/execution-policy.md`
使用 `.migbot/bin/i2h run-task --background` 启动 worker。恢复和重试沿用同一 feature 的任务 ID。
依赖交接时读回执，将实际用量和失败原因写入该 worker 的 checkpoint。

**P2: 收拢**（主线程）
1. 定组（parallel_group 分配，§3b Step 5）
2. 生成索引（feature-plan.md L1）
3. 覆盖率校验（§7，12 项）
4. grill #2 技术决策（§7.2）
5. 审批门控（§8）

**降级方案**：子代理派发不可用时，只允许把失败 worker 重新排入同一 bounded queue。禁止
因单个 worker 异常把完整 P1 三写降级成单线程，除非记录明确的基础设施 finding 和
checkpoint。产物格式、校验标准必须保持一致。

### 3a. UI 转换计划（ui-plan.md）

**MUST Read**: [templates/ui-plan-template.md](./templates/ui-plan-template.md)

**Step 1: 读取 UI 清单**

从 `spec/baseline/ui-manifest.md` 和 `spec/baseline/ui/*.md` 读取：
- 页面列表（page_id / name / source / priority / confidence）
- 依赖关系（导航目标、嵌入子组件）

**Step 2: 分批规则**

```
批数 = ceil(页数 ÷ BATCH_MAX)
BATCH_MAX 按宿主取表（见模板）：
- Claude Code = 20（目标区间 [12,20]）
- Codex = 8（目标区间 [6,8]）
- DevEco Code = 10（目标区间 [8,10]）
```

**关键原则**：
- 页面依赖**不参与**分批（FWD-REF 机制兜底）
- 批内默认全并行（单写者纪律，各写各文件）
- size-1 Batch 禁止（并入前一批）
- confidence: low 行内标 `⚠️low`（不输出 confidence 列）

**Step 3: 生成 ui-plan.md**

Markdown 表格格式：

```markdown
# UI Conversion Plan

## Context
- Source: spec/baseline/ui-manifest.md
- Style: <style_set 值>
- Total pages: <N>
- Batches: <M>

## Batch 1: P0 Core Pages

| 序号 | 页面 | iOS 来源 | owning_slice |
|------|------|---------|--------------|
| 0001 | HomeView | HomeView.swift | F001 |
| 0002 | FeedView | FeedView.swift | F001 |

结算检查点: Batch 1 完成后（batch closer 结算 → brief，见 i2h-execute §3b）

## Summary
- P0 pages: X (Batch 1-2)
- P1 pages: Y (Batch 3)
- ⚠️ Low confidence: W pages（W=0 时省略）
```

**关键字段**：
- `owning_slice`: 裸 F-ID（如 F001），由 P0 kernel 归属消歧裁决

### 3b. 功能执行计划（feature-plan.md + base-plan.md + slices/*.md）

**MUST Read**: 
- [templates/feature-plan-template.md](./templates/feature-plan-template.md)（L1 索引 + base-plan）
- [templates/slice-plan-template.md](./templates/slice-plan-template.md)（L2 slice 文件）

**Step 1: 读取功能依赖**

从 `spec/baseline/feature-index.md` 读取：
- 功能列表（F-ID / name / priority / complexity）
- 排序依赖（sort_depends_on）
- 功能描述、涉及页面

**Step 2: 拓扑排序**

```python
# 伪代码
def topological_sort(features):
    sorted_list = []
    visited = set()
    
    def visit(f):
        if f in visited:
            return
        for dep in f.depends_on:
            visit(dep)
        visited.add(f)
        sorted_list.append(f)
    
    for f in features:
        if f not in visited:
            visit(f)
    
    return sorted_list
```

**循环检测**：如果检测到循环依赖 → 阻断，提示修正 feature-index.md

**Step 3: 生成 Base 层任务列表（写入 plans/base-plan.md）**

**MUST READ**: [templates/feature-plan-template.md](./templates/feature-plan-template.md) 文件二段

Base-0~7 任务清单、各任务 suggested_skills / input / blocking 的**权威 = 模板文件二段**（生成时 MUST 加载，本 body 不复述）；输入来源 = feature-base.md 公共能力清单 + feature-index.md 共享组件/服务 + Base-0 的全 spec 资源 ID 全集扫描。

**iOS 特定 Base 层任务**（8 个）：

- **Base-0: 资源前置扫描与迁移**
  - suggested_skills: [ios2hmos_resources_convert]
  - input: 所有 spec 中引用的资源 ID 全集
  - output: entry/src/main/resources/ + spec/baseline/plans/resource-mapping.md
  - blocking: true

- **Base-1: Models（数据模型）**
  - suggested_skills: [arkts-data-layer]
  - input: feature-base.md Models 段
  - output: entry/src/main/ets/models/*.ets
  - parallel_group: 1
  - iOS 映射: Swift struct/class → ArkTS @Observed class

- **Base-2: Database（数据库）**
  - suggested_skills: [arkts-data-layer]
  - input: feature-base.md Database 段
  - output: entry/src/main/ets/database/*.ets
  - parallel_group: 2
  - iOS 映射: CoreData/SwiftData → RelationalStore

- **Base-3: Network（网络层）**
  - suggested_skills: [arkts-data-layer, arkts-network-troubleshoot]
  - input: feature-base.md Network 段
  - output: entry/src/main/ets/network/*.ets
  - parallel_group: 3
  - iOS 映射: URLSession/Alamofire → @ohos.net.http

- **Base-4: Events（事件系统）**
  - suggested_skills: [arkts-state-manager]
  - input: feature-base.md Events 段
  - output: entry/src/main/ets/events/*.ets
  - parallel_group: 2
  - iOS 映射: NotificationCenter/Combine → EventHub/emitter

- **Base-5: Preferences（偏好设置）**
  - suggested_skills: [arkts-data-layer]
  - input: feature-base.md Preferences 段
  - output: entry/src/main/ets/preferences/*.ets
  - parallel_group: 2
  - iOS 映射: UserDefaults/@AppStorage → Preferences

- **Base-6: 公共组件库**
  - suggested_skills: [arkts-component-builder, arkts-pattern-library]
  - input: ui-manifest.md 共享组件表 + feature-base.md 公共组件段
  - output: entry/src/main/ets/components/common/*.ets
  - parallel_group: 2
  - iOS 映射: SwiftUI 自定义 View / UIKit 组件 → @Component

- **Base-7: 编译验证**
  - suggested_agents: [hmos-builder]
  - blocking: true
  - parallel_group: 4（末组独占）

**parallel_group 默认分配**（iOS）：
- Base-1 (Models): group 1（无依赖）
- Base-2, Base-4, Base-5, Base-6: group 2（可并行）
- Base-3 (Network): group 3（可能依赖 Preferences 的 token）
- Base-7 (编译): group 4（独占末组）

**产出格式**（base-plan.md）：
- 只读态：无 `- [ ]` checkbox、无 `evidence:` 槽
- 完成性由 execute `stage2_brief.md` 记录

**Step 4: 生成 Feature Slice 任务列表（写入 plans/slices/*.md）**

按拓扑排序的顺序，为每个功能生成一个 Slice。每个 Slice 包含：

**Slice 文件结构**（slice-NN-<fid>.md）：

```
## Slice 1: 功能名 (F001)
parallel_group: 1 | complexity: simple
depends_on: [base]

ios_source_anchors_ref: {count: 0, source: spec/baseline/features/F001-*.md}

integration_points_ref: spec/baseline/features/F001-*.md#对接点

wires:
  - page: entry/src/main/ets/pages/HomeView.ets
    viewmodel: entry/src/main/ets/viewmodels/HomeViewModel.ets
  - page: entry/src/main/ets/pages/MainContainer.ets
    slot: homeTab
    embed: HomeView()
    resolve_by: Slice 1 Step 3a

modifies_files:
  - entry/src/main/ets/pages/MainContainer.ets
  cross_slice_edits:
    - file: entry/src/main/ets/pages/MainContainer.ets
      handler: onShare
      resolve_by: Slice 2 Step 3d

- Step 3a: UI 补充 — scope: 0001, 0002 (HomeView, FeedView)（名字级）| input: ui-manifest 对应行
- Step 3b: ViewModel — scope: HomeViewModel | input: spec_refs: features/F001-*.md#状态管理
- Step 3c: 数据层 — scope: DataStore | suggested_skills+: arkts-data-layer | input: spec_refs: features/F001-*.md#数据存储
- Step 3d/3e: 接线 + 验证 — 契约见 i2h-execute §5e（本文件零复述）
```

**Step 4.0: 复杂度判定**

读取 feature spec 顶部 `complexity` 字段（由 i2h-spec Step C4-pre 写入）：

| complexity | Slice 流程 | Step 3b prompt 形态 | 校验 |
|-----------|-----------|---------------------|------|
| `simple` | 现有 4 步流程 | 仅第三段（ViewModel 实现） | — |
| `complex` | 现有 4 步流程 | **三段式**（源码理解 + 差异清单 + ViewModel 实现） | **必须含 ≥ 1 个 `ios_source_anchors`**，否则 plan 输出 FAIL |
| 未标 | 按白名单关键词自动推断 | — | 推断为 complex 必须回填 spec |

**Step 4.1: 三方 SDK 处理（四判据，按序短路）**

**MUST READ**: [references/skill-binding-rules.md](./references/skill-binding-rules.md)

```
对每个 feature spec 提到的 iOS Framework / 三方 SDK：
0. ledger 前置：spec/decision-ledger.md 已有 C8 决策 → owned task（suggested_skills 由决策指定），跳过
1. skill-binding-rules 映射：命中 → suggested_skills+（追加到 Step 行），跳过
2. 未命中 → 直接 append placeholder-registry.md：
   - P-ID: P-S{N}-{序号}（N = Slice 编号）
   - kind: thirdparty-sdk
   - trigger_condition: <业务类别> SDK 入仓（见模板白名单）
3. 白名单 trigger：格式合规检查（见 [templates/placeholder-registry-template.md](./templates/placeholder-registry-template.md)）
```

**iOS 三方 SDK 判据示例**：
- 微信 SDK → 命中 skill-binding-rules（arkts-login）→ suggested_skills+
- Alamofire → 命中 skill-binding-rules（自建封装）→ 不占位
- 自研埋点 SDK → 未命中 → 登记 placeholder（trigger: 埋点 SDK 入仓）

**Step 4.2: 接线点提取（零复制，指针引用）**

从 feature spec「## 对接点」段提取接线关系，写入 slice 文件 `wires` 账本：

**Wires 结构**：

```yaml
wires:
  # VM 入边（ViewModel 接线）
  - page: <page_path>
    viewmodel: <viewmodel_path>  # null 表示页面级 @Local 状态
  
  # 组件嵌入入边（子组件嵌入）
  - page: <parent_page>
    slot: <slot_name>
    embed: <child_page>()
    resolve_by: Slice N Step 3a
```

**跨切片编辑**（modifies_files / cross_slice_edits）：
- 只列**他切片所建**的已存在文件
- **本切片自建文件禁列**
- 去双登：槽位填充只登 wires embed 条，cross_slice_edits 只收非 embed 的 handler 回改

**iOS 特定场景**：
- SwiftUI TabView → MainContainer 各 Tab 槽位
- SwiftUI Sheet → 模态弹窗嵌入
- UIKit Child ViewController → addChild() 嵌入

**Step 4.3: 数据链路契约扇出（可选，chain-auth 存在时）**

如果 `spec/baseline/api-inventory/data-chains/chain-auth.md` 存在：

读取 chain-auth §5.1 层清单（L0-L7），逐层注入某 Base/Slice 任务的 `data_chain_refs:` 字段（字段名必须如此，§7 第 10 项按字段名校验）。

**注入示例**：
- L0 (应用身份) → Base-3 Network: `data_chain_refs: chain-auth L0`
- L2-L3 (认证令牌) → Base-3 Network: `data_chain_refs: chain-auth L2-L3`
- L4 (隐私门控) → Slice 涉及用户数据的功能
- L7 (下游服务) → Slice 涉及外部 API 调用的功能

**Step 5: 标注并行组（parallel_group 分配）**

按 depends_on 关系分组，满足：
1. **最早可行组**：每个 Slice 排入 max(依赖组号)+1 组
2. **组容量上限**：每组 ≤ GROUP_HARD_LIMIT (8)
3. **size-1 组处理**：
   - 同层可并：并入邻近组
   - 无法并组：附挂（不计入组内 slice 数）
   - 记录 size1_exceptions

**隐式关系兜底**（覆盖优先）：
- hub 页（Tab 容器）→ 归最早承载任一 Tab 的切片
- 横切切片（埋点/遥测）→ 排最末组

**Step 6: Final Verification 段注入（模板见 [templates/feature-plan-template.md](./templates/feature-plan-template.md) §FV）**

在 feature-plan.md 索引末尾添加 2 个必填 blocking task：

```markdown
## Final Verification

- FV-1: Final Structural Closure
  - suggested_skills: [arkts-structural-closure]
  - blocking: true
  - details: 调 arkts-structural-closure (mode=pipeline target=final)
  - acceptance: final_state == PASS

- FV-2: 终态全量编译
  - suggested_agents: [hmos-builder]
  - blocking: true
  - details: FV-1 通过后跑终态全量编译
  - acceptance: BUILD_STATUS=PASS
```

**顺序固定**：FV-1 在前（会改码），FV-2 在后（兜底编译）。

---

## 4. suggested_skills 标注规则

读取当前单元 `source_obligations.style_candidates` 及 [组件实现参考](../i2h-execute/references/ios-style-recipes.md) 里的对应条目。正式 UI Draft 冻结 `native_style_recipes` 中命中的技能及资料摘要。将这些技能名加入对应 Base 任务 `suggested_skills` 或 Slice UI 步骤 `suggested_skills+`，并把实际源状态、目标 SDK 分支和共享组件 owner 写进计划。候选的材质需基于批准状态确认。经批准的悬浮 Tab 使用 `tab_surface` 义务。

根据 task 内容自动标注应使用的 Domain Skill。完整的 task→skill 主映射表（含登录 / 支付 / 推送 / 相机 / 地图 / 视频等 100+ 领域条目）见 [references/skill-binding-rules.md](./references/skill-binding-rules.md)，标注时读。下方两表是 body 必备的 Core 决策规则。

**承载字段（三层，单一权威源）**：① Base / FV 任务 → stanza `suggested_skills:`（base-plan.md / 索引）；② Slice 4 步默认映射 → **权威 = 下表**，slice 文件零复述；③ **per-slice 差异化追加 → slice 文件对应 Step 行 `suggested_skills+:` 字段（delta-only；命名含 `suggested_skills` 词根便于检索、`+` 表增量）**——plan 期读 spec 做出的语义判断（登录→arkts-login / 支付→arkts-payment / WebView→arkts-webview 等），必须落字段，不得只靠 execute runtime 兜底。

### Feature Slice 步骤的默认 suggested_skills

| Step | suggested_skills |
|------|-----------------|
| Step 3a: UI 补充 | `i2h-view-converter` (agent) |
| Step 3b: ViewModel + 状态管理 | `arkts-state-manager` |
| Step 3c: 数据层接入 | `arkts-data-layer` |
| Step 3d/3e: 页面接线 + 切片级验证 | `arkts-state-manager`（worker 自身页内接线）；跨文件接线 / 结构验证由 i2h-closer 承担（group 模式），集中编译由 i2h-execute §5f 的 hmos-builder 承担；这些绑定均不在 plan 重复标注 |

当功能涉及特殊领域时，把追加 skill 写入该 slice 文件对应 Step 行的 `suggested_skills+:`（例如登录功能的 Step 3b 行 `suggested_skills+: arkts-login`）。

### 风格 Skills 追加

`style_set != none` 时按 task 领域从风格集选取追加（domain=ui/state/navigation/data/engineering/system 匹配表 + 选取依据见 [references/skill-binding-rules.md](./references/skill-binding-rules.md)「风格 Skills 追加」节）；`none`（含字段缺失）不追加。风格 skills 追加在 domain skills 之后（叠加而非覆盖基线）。

---

## 5. Plan 格式

### 5a. UI 转换计划格式（ui-plan.md）

完整模板见 [templates/ui-plan-template.md](./templates/ui-plan-template.md)（生成 ui-plan.md 时读）。

Core：批数 = ceil(页数 ÷ BATCH_MAX)、按表序均分（页面依赖不参与——FWD-REF 兜底）；无逐批 `hard_limit/actual_pages` 自声明。`owning_slice` 列填**裸 F-ID**（`^F\d{3}$` 契约——Slice↔F-ID 1:1，编号见索引），供 converter 算 forward-ref `resolve_by` + §7 归属校验消费。**Summary 不再输出 owning_slice 全量映射段**（Batch 表行内已有，第三份副本禁止）。

### 5b. 功能执行计划格式（L1 索引 + L2 slice 文件）

**MUST 加载**两个模板：[templates/feature-plan-template.md](./templates/feature-plan-template.md)（L1 索引 + base-plan.md：Context 含 `plan_format: indexed-v1` / Base 层 stub（Base-0..7 正文写 `plans/base-plan.md`，只读无 checkbox/evidence）/ slice 头部按 parallel_group `## Group N` 分节、每组末尾 `> group-closer @ GN` 插入行、每 slice 头部含 `detail:` 指针 / FV / Summary，"必填规则"段不得删减）+ [templates/slice-plan-template.md](./templates/slice-plan-template.md)（L2 slice 文件：三铁律 / `ios_source_anchors_ref` / `integration_points_ref` 指针（对接点零搬移——spec 唯一权威）+ 结构化接线账本 `wires`·`modifies_files`·`cross_slice_edits`（含两条降噪规则），"字段规则"段不得删减）。

索引**不含**：依赖 ASCII 树、步骤契约文本、账本内容、状态列。slice 文件由 Step 4.0–4.3 生成账本；4 步任务行只写差异化 scope + input 指针（验收契约权威在 i2h-execute §5b–5e，plan 零复述）。

---

## 6. 存储

所有 plan 存储在 `spec/baseline/plans/` 目录下。交给 Execute 的双计划使用
`spec/baseline/plans/ui-plan.md` 和 `spec/baseline/plans/feature-plan.md`。
占位符注册表在 `spec/` 根目录（plan 期直写）。

```
spec/
├── placeholder-registry.md       # ← 占位唯一写入位（plan Step 4.1 直写 + 执行期铸号）
└── baseline/plans/
    ├── ui-plan.md
    ├── feature-plan.md           # L1 调度索引（plan_format: indexed-v1）
    ├── base-plan.md              # Base 层任务正文（只读无 checkbox/evidence）
    ├── slices/                   # L2 逐 slice 只读调度账本
    │   └── slice-NN-<fid>.md
    ├── coverage-matrix.md
    └── resource-mapping.md       # ← Stage 0 资源前置产出（execute §3.0）
```

execute 阶段的过程记录（brief，落 `spec/execution/briefs/`）由 i2h-execute 启动时自建目录并填充——**plan 不创建任何执行域目录**（过程记录是执行域产物）。

---

## 7. 覆盖率校验（Plan 生成后自动执行）

Plan 生成完毕后，必须执行覆盖率校验，确保所有功能都被 plan 覆盖，并校验 placeholder / complex anchor 完整性。

**MUST Read**: [templates/coverage-matrix-template.md](./templates/coverage-matrix-template.md)

校验算法：
1. 从 `feature-index.md` 提取所有功能 ID（F-xxx）及其优先级
2. 从 `feature-plan.md` 所有 Slice 的功能 ID 收集已覆盖集合
3. 从 `ui-plan.md` 所有 Batch 的页面收集已覆盖的 UI 页面集合
4. 交叉比对 `ui-manifest.md` 的页面清单，确认无遗漏
5. 计算覆盖率
6. **Placeholder 完整性校验（对 registry 本体跑）**：扫 `spec/placeholder-registry.md` 全部 plan 期写入条目，逐项验证：
   - `P-ID` 是否符合 `P-S{N}-{seq}` 或 `P-B{N}-{seq}` 格式
   - `location` 是否为有效文件路径形态
   - `trigger_condition` 是否命中 [templates/placeholder-registry-template.md](./templates/placeholder-registry-template.md) 中的白名单格式（含第 6 类 `Slice {N} Step {3c|3d}`），且不含黑名单关键词
   - `kind` 必须是 `thirdparty-sdk` 或 `forward-ref`；`kind=forward-ref` 必须含 `resolve_by`
7. **Complex Slice anchor 校验（直接读 feature spec）**：对全部 `complexity: complex` 的 feature：
   - `ios_source_anchors_ref.source` 指向本 Slice 的 Feature ID 对应的 Spec；`count` 等于该 Spec 的 `ios_source_anchors.primary_files` 文件数
   - 各路径相对于 `i2h-init` 已确认的 iOS 源目录，必须为该目录内的实际文件
   - 旧版锚点列表按记录计数，保留每条 `path` 和 `role` 校验（view/view_controller/viewmodel/store/service/repository/manager/coordinator/delegate/util/data_model）
8. **跨切片接线归属检测**：交叉读全部 feature spec「## 对接点」段，产出全局 `(文件, handler, slot?) → owning_slice` 接线归属映射（slot 仅撞键时填），写入 coverage-matrix `Wiring Ownership Map` 段、供 converter 算 `resolve_by`：
   - 非首切片 handler 必须在其 owning Slice 生成显式 `cross_slice_edits:` 条目 `{file, handler, slot?, resolve_by}`；**slot 填充类例外**——归属由 `wires` embed 条（含 resolve_by）体现，不入 cross_slice_edits（禁双登）
   - 校验：每个含「## 对接点」段的 feature，其 owning Slice 的 `integration_points_ref` 必须指向该 spec 段；非首切片 handler 另须 `cross_slice_edits` 显式认领
   - **组件嵌入归属**：`ui-manifest.md` 的「子组件嵌入关系」表采用 `父页面 | Slot | 子组件`。`ui/page_NNNN.md` 的「组件嵌入关系」可省略父页面列，使用正文所属页面。两源求并集。同一条关系由子组件的 `owning_slice` 通过实际 `wires` embed 条认领。
   - 对接点若已有明确的目标文件和首建归属，可在 Feature Spec「对接点」下用 `file | handler | slot | creator_slice` 表登记目标。文件用项目相对 ArkTS 路径，`creator_slice` 用明确的 F-ID 或 `Base`。同一 handler 的不同 slot 独立核对。缺少结构化归属输入的历史方案在该专项显示未评估。
9. **骨架审计预演（plan 期静态，仅 WARN 不阻断）**：扫 registry plan 期条目 location，同 .ets 文件 ≥5 个 P-ID → WARN（整页占位嫌疑，建议拆 Slice 或标 deferred）
10. **数据链路层扇出校验（chain-auth.md 存在时）**：chain-auth §5.1 层清单逐层确认已被 Step 4.3 注入某任务 `data_chain_refs:`（每层 ≥1 落点）；任一层无落点 → 阻断
11. **分层校验（5 项，indexed 布局专有）**：
    1. 索引条目 ↔ `plans/slices/` 文件一一对应；Base 层 stub → `plans/base-plan.md` 指针存在，且 base-plan 每任务（Base-0 除外）含 `parallel_group`
    2. slice 文件内 `spec_refs` 路径逐条存在
    3. 索引 `complexity` 快照与 feature spec 顶部一致
    4. slice 文件零 spec 复述（行数上限启发式）
    5. 状态交叉：feature-index status=implemented 的 feature，其 owned 页不得仍 pending
12. **功能分组校验**：按各 slice `depends_on` 复算，核 Step 5 三条分组规则；size-1 例外与 Summary 结构化块比对

<HARD-GATE>
覆盖率 / 完整率校验阈值——任一指标不达标即阻断 plan 输出：

| 指标 | 阈值 | 失败动作 |
|------|------|---------|
| P0 功能覆盖率 | = 100% | 阻断，自动补充缺失的 Slice |
| P1 功能覆盖率 | ≥ 80% | 警告，列出缺失项（不阻断） |
| P2 / Skip | 允许 GAP | 仅记录 |
| UI 页面覆盖率 | ui-plan ⊇ ui-manifest 全部非 skipped 页 | 阻断，补漏页 |
| Placeholder trigger 白名单率 | = 100% | 阻断（trigger_condition 不合规） |
| Complex Slice anchor 完整率 | = 100% | 阻断（缺 anchor 或路径无效） |
| 对接点归属率 | = 100% | 阻断（「## 对接点」无 Slice 归属） |
| 组件嵌入归属率 | = 100% | 阻断（ui-manifest 子组件表 ∪ page_NNNN.md 嵌入关系未在 Slice `wires:` embed 条目中体现） |
| 数据链路层扇出完整率（chain-auth 存在时） | = 100% | 阻断（§5.1 某层无 `data_chain_refs:` 落点） |
| 分层校验 5 项 | 全通过 | 阻断（见第 11 项） |
| 功能分组符合规则 | 最早可行组 + 组容量 ≤8 + size-1 处理 | 阻断（见第 12 项） |
</HARD-GATE>

**输出**：`spec/baseline/plans/coverage-matrix.md`（包含 Summary / Feature Coverage / UI Coverage / Wiring Ownership Map / Component Embed Coverage / Skill Routing Map / 失败表段）

### 7.2 grill #2：技术侧决策清零（HARD-GATE）

**完整规范见 [references/grill-2-decision-gates.md](./references/grill-2-decision-gates.md)**（本节仅摘要）。

覆盖率校验通过后、§8 门控之前，复用已发生的决策，按实际命中的技术侧类目（C6–C11、C13–C14、C17）做评审。有待解决的技术选择时调用 `grill-with-docs`。各类均无待决项时记录审查结果后进入 §8。

**必问 vs 自答分流**：
- **用户预知优先**（C6/C8）：先批量问用户已知信息 → 残余项查文档 → 仍残余按默认策略
- **实时拷问**（C7/C9/C13/C14）：架构决策、平台行为差异、签名、密钥
- **模型自答**（C10/C11）：后台行为、失败降级

**HARD-GATE 校验**：
- registry 中 plan 期写入的 `kind=thirdparty-sdk` 条目在 ledger 中均有对应 C8 决策
- 所有 `complexity: complex` 的 Slice 在 ledger 中有对应 C7 决策
- `uncertainties[]` 无 `status: open` 遗留（C17）
- Plan 待修订项段 ≠ 空时提示用户

---

## 8. 审批（可选）

项目要求 CHECK-3 高还原试点时，用 `scripts/check3_alignment.py` 为已批准 UI 清单生成独立草案。每条义务绑定负责单元、状态、iOS 原件、对应关系和双端验证方式。收到用户确认后，用同一草案的 SHA-256 和确认引用写入 `spec/baseline/plans/check3-alignment-obligations.json`。两次生成都校验全量批准范围。输入及后续使用见 [CHECK-3 对齐义务](../i2h-execute/references/check3-alignment.md)。

建立逐态视觉验收计划时，按 [逐态 CHECK-3 验收标准](../i2h-execute/references/check3-visual-standard.md) 绑定全部批准状态的状态栏、应用图标和适用材质。用户接受具体局部偏差时，按比较 ID、区域和原始测量项登记批准并使用同一草案审批。

需要传递材质、图标或布局的具体规格时，把 [逐态 UI 还原规格](../i2h-execute/references/ios-style-fidelity.md) 加入同一意图的 `style_sections`，纳入草案摘要与独立审批。可以单独启用规格引用，也可以与既有义务同时批准。

新草案沿用单元 `source_obligations.migration_review` 的命中项。为实际风险指定目标宿主、状态 owner、空间分配或生命周期策略，并从已有 CHECK-3/4/5 为该策略选复验方式。只有适用于当前状态且获批的要求才进入正式验收。已有批准产物可以按原范围续跑。

**MUST Read**: [templates/gate-output-template.md](./templates/gate-output-template.md)

双计划生成后输出审批摘要。默认无人值守按 [Spec 门禁处理](../i2h-spec/references/gate-handling.md#7-无人值守自动确认) 的规则记录本轮 Plan 审批。用户要求逐个确认时等人工审批。获准后合并本轮技术决策，保留原 Gate C 及已有有效决策，再封存 Plan 回执。

**Codex 人工审批运行（HARD-GATE）**。协调器要求准备人工审查时，完成现有覆盖率校验、
技术决策和验收绑定，生成 §9 的需求索引与覆盖索引。把双计划、必要共享依赖、技术决策、
覆盖与占位风险的摘要写入 `spec/baseline/plans/plan-approval.md`，使用现有决策账本和占位登记，
保留 Gate C 决策。UI 交付清单保留 `draft`，并完成下述验证步骤。
结束本轮 Plan worker，把候选交给协调器。人工作出决定后，由协调器封存正式 Plan；
Plan worker 在此交接不执行 `approve`、不写 Plan 完成标记，也不执行 §10 或进入 Execute。
从项目直接调用本 Skill 时，若本项目已有待审的人工运行，先通过已安装协调器读取候选。
原运行的显式修改请求是重新派发 Plan 的入口。

UI 交付清单只编写一次，保存到 `spec/baseline/ui-delivery-approved.json`，初始状态为
`draft`。审批前用 `ui_delivery.py validate --receipt-only` 留存验证结果和候选摘要。
覆盖检查按此清单统计必交页面，并报告排除数。UI 计划使用带类名的页面 ID，或在分页表格中同时写编号和类名。
完成单元、状态与到达方式后，对同一 draft 执行 `ui_delivery.py pair-states`，
使用相同的 `--inventory` 和 `--out` 路径生成缺少的视觉配对。
共享状态由 Plan 明确指定配对 owner。历史源测试旅程保留在 `behavior_journeys`，
按验收绑定规程关联 AC 和设备证据。生成配对后再执行验证与审批。
当流水线选择 `--require-runtime-plan` 时，把该参数传给下面两条命令。
审批前即校验视觉配对覆盖，续跑使用同一规则复核。
若本轮沿用已批准的正式视觉范围，审批前用 `ui_delivery.py compare-formal-scope --project-root . --before <上轮批准清单> --after <本轮草稿> --out <范围回执>`。

严格运行时计划的单元和状态 `source_refs` 要绑定源根内的原生文件 SHA-256。保留源锚点行号，从本轮已冻结的源证据补齐摘要，再运行严格验证。摘要缺失、无法读取或与当前源文件不符都会在审批前报告，不能把缺摘要留给 Execute 派发。
按源组件与状态 ID 对账，页面和 owner 编号变化不影响同一正式状态。回执列出的缺项需补齐或按已有范围变更流程核对后再审批。不同状态名的语义等价需源端复核。
调用方可把上轮批准清单的副本固定在本项目内，再在 `.migbot/config.json` 设置 `prior_ui_approval` 对象，含相对于项目根的 `path` 和文件的 `sha256`。设定后，校验、审批及续跑预检自动按该范围检查；保留输入、摘要与缺项诊断。
取得确认引用后原子更新同一文件到 `approved`。验证失败或未确认时保留候选原样。
草稿中有 `presentation.swiftui_tab_roots` 时，逐条按源码确认目标宿主和 builder，
把对应的 Swift 锚点写入 `integration.source_ref`。验证报
`SWIFTUI_TAB_HOST_SLOT_MISSING` 时，补齐该页的宿主接线后再审批。

```bash
python3 .agents/skills/i2h-plan/scripts/ui_delivery.py validate --project-root . \
  --inventory spec/baseline/ui-delivery-approved.json --receipt-only \
  --out spec/.i2h/ui-delivery-validation.json
python3 .agents/skills/i2h-plan/scripts/ui_delivery.py approve --project-root . \
  --inventory spec/baseline/ui-delivery-approved.json \
  --validation-receipt spec/.i2h/ui-delivery-validation.json \
  --confirmation-ref "$APPROVAL_REF" --out spec/baseline/ui-delivery-approved.json
```

摘要包含：
- UI 转换计划（总页面 / 批次 / low confidence 页面）
- 功能执行计划（Base 层任务 / Feature Slices / 可并行组）
- 覆盖率（P0/P1 功能 / UI 页面）
- Placeholder Registry（总条目）
- 骨架审计预演（WARN）
- grill #2 决策清单

本轮范围已有真实 UITest 或 Hypium 用例时，在 Plan 审批前按
[原生验收绑定](./references/acceptance-plan.md) 写入场景断言或 Hypium 套件与用例。
AC要求共享JSON文件更新或清除时，按[受保护文件证据](references/native-file-evidence.md)同时绑定原生UI步骤和文件谓词；截图或采集器PASS不替代数据结果。
运行时无障碍属性未被标准UITest导出时，按[原生inspector属性证据](references/native-inspector-evidence.md)补采，保留UI谓词与原范围；属性证据不替代实际读屏或系统操作。
先用 `acceptance_plan.py preflight --draft <草稿>` 查看完整 AC 分母、绑定分类和缺项示例，
再用 `acceptance_plan.py seal` 写入计划。将结果路径、未绑定数量和待验证范围纳入原审批摘要。
本轮要求完整功能回放且已有确认的场景清单时，在同一草稿的 `planned_cases` 中按 runner
顺序列出全部必跑场景，把清单及总数纳入同一审批摘要。Verify 按此范围累计同签名包的分段回执。
已有批准的目标设备范围时，读取 `.migbot/config.json` 中 `prior_behavior_approval`
指向的独立快照。草稿按原顺序保留全部目标场景，iOS 源旅程用于提取行为依据。预检、
封存与续跑会拦截缺失、新增和换序。需变更范围时沿用本阶段的原审批，确认后更新快照引用。

按[平台能力计划](./references/platform-capabilities.md)识别已冻结的源平台能力，选定目标实现并绑定
相关 AC。审批摘要列出每项能力和目标实现。使用 `validate_platform_capabilities.py validate`
核对候选。发现结果为空时也要保留经校验的空清单。

用户可以：
- 直接确认 → 进入 i2h-execute
- 修改后确认 → 进入 i2h-execute
- 要求重新生成 → i2h-plan 重新执行

---

## 9. 完成标记

在写入 plan 完成标记前，必须从 feature 验收条件和已生成的 slice
确定性生成 execute 消费的两个索引。禁止手写空文件或由模型猜测 requirement 映射。

```bash
python3 .agents/skills/i2h-plan/scripts/generate_execute_coverage.py \
  --project-root .
```

脚本会写入 `spec/.i2h/requirements-index.json` 和
`spec/.i2h/plan-coverage.json`。任一 feature 缺少验收条件或 plan slice 时失败。
execute coverage lint 只消费这两个索引，并从 packet 的
`requirement_digests` 回填实现声明。

创建 `spec/baseline/plans/complete.txt` 作为 **schema-2 JSON marker**。按照
[marker-contract.md](./references/marker-contract.md) 调用
`marker_contract.write_marker()`，传入 `stage="i2h-plan"`、当前
`target_input_sha256`，以及最终 plan、已审批的 schema-2 UI delivery JSON 和本轮已生成的
`acceptance-plan.json`、`spec/baseline/plans/platform-capabilities.json`
以及 `spec/.i2h/requirements-index.json` 和 `spec/.i2h/plan-coverage.json`
（文件必须已落盘）。不要再写 `i2h-plan completed at ...` 纯文本；marker
本身不能作为 artifact。

恢复入口会从当前 feature 和 slice 重算需求与执行包，并校验 sealed acceptance plan。
源验收条件或切片变更后，先复核需求与验收绑定，再重新生成 Plan 产物和完成标记。

---

## 10. 收尾：上报阶段用量

```bash
.migbot/bin/i2h mark-stage i2h-plan
```

---

**最后更新**: 2024-11-03  
**版本**: v2.0（重写版，indexed-v1 架构 + iOS 适配）




## 消费已批准的源码优先交接

替换组件须已在 Spec 取得明确选择。按[选型合同](../i2h-spec/references/component-selection.md)
消费 `component_choices` 摘要及实际方案；Plan 审批不代替选型，不能改用推荐供应商。
选择改变后重新绑定并按现有流程审批，不能沿用旧冻结输入。

合法的`SOURCE_READY_RUNTIME_PENDING` Spec标记可按[源码优先交接](../i2h-spec/references/source-authoritative-handoff.md)进入Plan。所有项目实际交付单元及已审核状态按当前交接推导；没有原件的状态须使用绑定当前源码合同的`source_only`证明，不能改为preview或省略。普通reader复验同一handoff/pending；宿主、owner、输出、Feature/AC与真实原件错误仍阻断。恢复结果的`conversion_admission`仅用于转换准入，`runtime_acceptance`保留原错误及待验边界。本段不修改默认严格模式或完整Verify要求。

### Source-first application identity binding

Carry the Spec `bundle_identity` reference into the normal UI delivery draft and approval. It binds the original iOS ID, expected target ID, selected application/configuration and source file hashes. Validation rejects missing, changed or wrong-source bindings. Do not replace it with the initial HarmonyOS bundleName or the available signing profile's bundle-name. Explicit developer-confirmed target exceptions remain traceable. Historical approvals without this protocol replay unchanged; activating it or changing identity in an existing project uses the normal incremental approval flow.


### 契约驱动页面的批准与派发

对显式 `contract-driven-v1` 源页面，正常 `plan_binding` 冻结全部 `source_expectations` 及摘要。审批仍从当前Spec重算，拒绝删义务或改预期。目标owner和全项目范围保持批准清单；primitive组件不必单独生成struct。沿[契约驱动转换](../i2h-execute/references/contract-driven-conversion.md)提供实际目标定位和产品映射，不把映射声明当运行证据。
