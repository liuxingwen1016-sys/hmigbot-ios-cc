---
name: i2h-execute
description: iOS→HarmonyOS 代码迁移执行引擎（Pipeline 第三步）：按 plan 自动生成代码、编译验证、自动修复，确保可构建的 HarmonyOS 应用
metadata:
  type: pipeline
  domain: migration
  tags:
  - pipeline
  - migration
  - code-generation
  version: 2.0
---

> Use the host's `spawn_agent` tool for subagent dispatch. For a registered role, pass its name as `agent_type` and include the stage inputs and write scope in the task. Installed role definitions are in `.codex/agents/`: `arkts-ui-fixer`, `arkts-ui-test-designer`, `arkts-ui-test-executor`, `arkts-ui-test-generator`, `arkts-ut-fixer`, `hmos-builder`, `i2h-closer`, `i2h-diagnostic-expert`, `i2h-fixer`, `i2h-ios-analyzer`, `i2h-migration-worker`, `i2h-source-indexer`, `i2h-view-converter`. Use `default` for the built-in generalist. When the host cannot select a role, provide its TOML `developer_instructions` with the task or follow that protocol in the current session.

# i2h-execute

**Pipeline 第三步**：执行实际的代码转换，生成可编译的 HarmonyOS 应用。


## UI-first 执行责任（ui-first-v1）

派发包的 ui_reuse_context 给出源样式及已有资源/主题/共享实现候选。先按源样式复用，再说明必要自绘；新设计任务 v2 用 realization_choices 记录具体实现与实际目标依赖。文件名相同不证明图标等价，整屏相似度不能替小控件验收。详见下述 UI 优先执行合同。

按源设计/现有图与规格完成 UI → 每个页面和批准状态的模型设计审查 → 编译适配 → 实际视觉与操作。Feature-owned、嵌入页、弹窗和共享宿主也必须落实 UI owner；不在 UI 清单的页面先补 Plan 责任，不能用 Feature 已实现跳过。不得以默认蓝字 Button、文字图标或占位布局替代明确源设计。可选择不同合法 ArkUI 实现，不锁模板或新增 SDK 白名单。

按 [UI 优先执行合同](references/ui-first-execution.md) 使用 ui_dispatch.py design-task / design-review 和 stage1_acceptance.py --kind next。源码与当前目标代码、已有原图/树、逐态及逐义务是模型审查输入，脚本只校身份、范围、摘要、新鲜度和状态。目标或实际共享依赖改动后复审受影响页面；有效且未变的审查直接复用。

UI_IMPLEMENTED 只是实现者绑定代码的声明；DESIGN_REVIEWED 只是模型设计审查。BUILD_VERIFIED 与原生视觉/行为验收分层记录；编译、安装或点击通过均不等于 UI/视觉通过。展示当前 UI 的必要接线和最小构建允许用显式 --ui-preview，但不能作为批量编译或业务完成的旁路。编译修复不得退化设计。手动设备验收保持待验，不代填 PASS。原 FAIL、unknown、全部源义务和修复预算继续保留。

## 🎯 定位

基于 `i2h-spec` 生成的规格和 `i2h-plan` 生成的计划，自动完成：
1. **代码生成** — 将 iOS 代码转换为 HarmonyOS ArkTS 代码
2. **编译验证** — 确保生成的代码能够编译通过
3. **自动修复** — 自动修复常见的编译错误

```
i2h-spec → i2h-plan → i2h-execute（本 skill）
                          │
                          ├─ Stage 0: 环境准备
                          ├─ Stage 1: Spec 解析与理解
                          ├─ Stage 2: Feature 详细设计
                          ├─ Stage 3: 代码生成
                          ├─ Stage 4: 编译验证与自动修复 ✨ 新增
                          └─ Stage 5: 最终报告
```

---

## 📋 启动检查

### 前置条件

检查 pipeline 产物：

| 文件 | 说明 | 缺失处理 |
|------|------|---------|
| `spec/baseline/feature-index.md` | i2h-spec 生成的功能规格索引 | 提示先运行 `$i2h-spec` |
| `spec/baseline/plans/feature-plan.md` 与 `spec/baseline/plans/ui-plan.md` | i2h-plan 生成的 indexed-v1 执行计划 | 提示先运行 `$i2h-plan` |
| `spec/baseline/features/` | Feature 详细规格目录 | 提示先运行 `$i2h-spec` |

项目开启 Codex 人工 Plan 审批时，先读取已安装的
`.migbot/bin/i2h run-pipeline --status`（静态运行使用 `--static-only`）。
Plan 的 `manual_approval` 和其余检查均通过后才开始代码工作。遇到待审或失效时，
交由同一运行的人工审批入口处理。

### 环境检查

```bash
# 检查 DevEco Studio 是否安装
[ -d "/Applications/DevEco-Studio.app" ] || echo "请安装 DevEco Studio"

# 检查 HarmonyOS 项目是否初始化
[ -f "build-profile.json5" ] || echo "请先初始化 HarmonyOS 项目"

# 检查必要的 skills 是否可用
ls -la .agents/skills/hmos-fix-build-errors/ || echo "缺少编译修复 skill"
ls -la .agents/skills/arkts-knowledge-verifier/ || echo "缺少知识验证 skill"
```

---

## 1. Stage 0: 环境准备

### Step 0.1: 验证工作环境

在创建执行目录、预热或生成代码前，以目标项目为当前目录执行源码预检。
预检解析配置中的 iOS 路径、检查项目入口文件，并与当前 Spec 和 Plan 中声明的源码根比对。
命令失败时停止 Execute，按诊断恢复路径或复核上游证据。

```bash
IOS_PATH=$(.migbot/bin/i2h execute-source) || exit $?
HOS_PATH=$(pwd)
DEVECO_PATH="/Applications/DevEco-Studio.app/Contents"

echo "iOS 项目: $IOS_PATH"
echo "HarmonyOS 项目: $HOS_PATH"
echo "DevEco Studio: $DEVECO_PATH"
```

### Step 0.2: 创建执行目录

```bash
# 创建执行域目录
mkdir -p spec/execution/{source-understanding,conversion-reports,briefs,autofix-log}

# 首次运行时创建占位注册表，续跑保留现有记录。
python3 - <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path

path = Path('spec/execution/placeholder-registry.json')
if not path.exists():
    value = {'version': '2.0', 'placeholders': [],
             'last_updated': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
PY
```

### Step 0.3: 环境预热（并行后台）

**目标**: 预热编译环境，避免首次编译冷启动

启动后台预热任务：

```text
派发后台 agent 进行环境预热：
spawn_agent({
  description: "Environment prewarm",
  prompt: """
  执行环境预热任务（后台并行，不阻塞主流程）：
  
  1. 检查 local.properties 中的 sdk.dir 或 hwsdk.dir
  2. 运行 ohpm install 安装依赖
  3. 预热 hvigor daemon（assembleHap）
  
  预热构建结果丢弃，不记录，不 gate。
  """
})
```

**不等待完成** — 后台并行进行

### Step 0.4: 读取执行计划

```bash
# 分别读取功能切片与页面计划。
FEATURE_PLAN="spec/baseline/plans/feature-plan.md"
UI_PLAN="spec/baseline/plans/ui-plan.md"

# 提取关键信息
TOTAL_FEATURES=$(grep -c "^## Slice " "$FEATURE_PLAN")
TOTAL_PAGES=$(grep "Total pages:" "$UI_PLAN" | cut -d':' -f2 | tr -d ' ')

echo "📊 执行计划统计:"
echo "  - 功能数: $TOTAL_FEATURES"
echo "  - 页面数: $TOTAL_PAGES"
```

### Step 0.5: 接收 Spec 资源事实

当前索引流程在转换资源前运行只读检查，核对本轮 Spec 摘要、资源索引与批准的 UI 输入。

```bash
.migbot/bin/i2h execute-inputs || exit $?
```

只有输出 `PASS` 才按 [Stage 0 资源规则](references/stage-0-resources.md) 和
[资源事实交接契约](references/resource-facts-handoff.md) 继续。`BLOCKED` 包含具体文件和原因。
用 `usage.json` 确定选定页面需要的资源，从 `values.json` 读取本地化与字体来源，
从 `drawables.json` 和 `design-tokens.json` 读取图像与设计事实。将核对后的资源交给
目标资源转换器，并把未解决项写入执行报告。输入缺失或摘要不一致时先回到 Spec 恢复。
明确采用历史兼容流程的工程沿用其已确认的资源输入。

[CHECK-3 外观审核方式](references/check3-appearance-modes.md) 说明当前安装版的直接 Codex、可复用 Codex 和离线路线，以及各自的正式输入。

### Step 0.6: 冻结 iOS 固定几何 scale（有目标 presentation 时）

如果执行输入已经记录了目标逻辑宽度和 iOS runtime Accessibility JSON，先生成
`spec/execution/layout-scale.json`：

```bash
python3 .agents/skills/i2h-execute/scripts/layout_scale.py \
  --ios-accessibility-json <ios-accessibility.json> \
  --target-logical-width-vp <target_width_vp> \
  --out spec/execution/layout-scale.json
```

转换器只将该 scale 用于有共同设计宽度证据的固定几何量。字体、动态内容、安全区、系统栏和百分比布局不继承该 scale。目标宽度缺失时保留源数值，并把归一化列为待验证项。

### Stage 0 完成标记

```
✅ Stage 0 完成:
  - 工作环境已验证
  - 执行目录已创建
  - 环境预热已启动（后台）
  - 执行计划已加载
  - 本轮适用的资源事实已核对
```

创建 `spec/execution/stage0-complete.txt`

---

## 2. Stage 1: Spec 解析与理解

### Step 1.1: 读取 Feature Specs

**目标**: 深入理解每个 feature 的需求

```bash
# 读取所有 feature specs
for feature_file in spec/baseline/features/feat_*.md; do
  feature_id=$(basename "$feature_file" .md)
  
  echo "📖 读取 $feature_id"
  
  # 提取关键信息
  # - 功能描述
  # - iOS 实现位置
  # - HarmonyOS 映射
  # - 验收标准
  # - 技术依赖
done
```

### Step 1.2: 源码理解（complex features）

**对于 complex features**，需要深入理解源码：

```typescript
// 读取 iOS 源码
const iosSourcePath = feature.ios_implementation.file
const iosCode = fs.readFileSync(iosSourcePath, 'utf-8')

// 生成源码理解文档
const sourceUnderstanding = `
# ${featureId} 源码理解

## 核心类和职责
- ViewModel: ${viewModelName} — 管理${功能}状态
- Model: ${modelName} — ${数据模型说明}
- Service: ${serviceName} — ${业务逻辑说明}

## 数据流
${iosDataFlow}

## 关键方法
${iosKeyMethods}

## 技术要点
${iosTechPoints}
`

// 写入源码理解文档
fs.writeFileSync(
  `spec/execution/source-understanding/${featureId}-source-notes.md`,
  sourceUnderstanding
)
```

### Step 1.3: 生成 Stage 1 Brief

```markdown
# Stage 1: Spec 解析与理解 — Brief

## 统计
- 总功能数: ${totalFeatures}
- Simple features: ${simpleCount}
- Complex features: ${complexCount}
- 生成源码理解文档: ${complexCount} 个

## Feature 列表
| Feature ID | 名称 | 复杂度 | 源码理解 |
|-----------|------|--------|---------|
| F-001 | 数据存储 | Complex | ✅ |
| F-002 | 网络请求 | Simple | - |
| ... | ... | ... | ... |

## 下一步
进入 Stage 2: Feature 详细设计
```

写入 `spec/execution/briefs/stage1-spec-understanding.md`

### Stage 1 完成标记

创建 `spec/execution/stage1-complete.txt`

---

## 3. Stage 2: Feature 详细设计 + HarmonyOS 知识加载 ✨

### Step 2.1: 生成 Feature 详细设计

**目标**: 为每个 feature 生成详细的实现设计

对每个 feature：

```typescript
// 生成详细设计文档
const featureDesign = {
  feature_id: 'F-001',
  name: '数据存储',
  
  // HarmonyOS 实现方案
  harmonyos_implementation: {
    // ViewModel
    viewmodel: {
      class_name: 'DataStorageViewModel',
      file: 'entry/src/main/ets/viewmodels/DataStorageViewModel.ets',
      responsibilities: ['管理数据状态', '处理用户操作'],
      state_properties: [
        { name: 'items', type: 'BeanRecord[]', initial: '[]' }
      ],
      methods: [
        { name: 'addItem', params: ['item: BeanRecord'], returns: 'void' },
        { name: 'deleteItem', params: ['id: string'], returns: 'void' }
      ]
    },
    
    // Model
    model: {
      class_name: 'BeanRecord',
      file: 'entry/src/main/ets/models/BeanRecord.ets',
      properties: [
        { name: 'id', type: 'string' },
        { name: 'name', type: 'string' },
        { name: 'createdAt', type: 'Date' }
      ],
      methods: [
        { name: 'fromJSON', params: ['json: object'], returns: 'BeanRecord' },
        { name: 'toJSON', params: [], returns: 'object' }
      ]
    },
    
    // Repository
    repository: {
      class_name: 'LocalStorageRepository',
      file: 'entry/src/main/ets/repositories/LocalStorageRepository.ets',
      methods: [
        { name: 'save', params: ['item: BeanRecord'], returns: 'Promise<void>' },
        { name: 'load', params: [], returns: 'Promise<BeanRecord[]>' },
        { name: 'delete', params: ['id: string'], returns: 'Promise<void>' }
      ]
    }
  },
  
  // 数据流
  data_flow: 'UI → ViewModel → Repository → Preferences',
  
  // 依赖
  dependencies: {
    harmonyos_apis: ['@ohos.data.preferences'],
    base_components: ['Base-1: Models', 'Base-5: Preferences'],
    third_party: []
  }
}

// 写入设计文档
fs.writeFileSync(
  `spec/execution/designs/feature-${featureId}-design.json`,
  JSON.stringify(featureDesign, null, 2)
)
```

### Step 2.2: 加载 HarmonyOS 专业知识 ✨✨✨

**⭐ 核心改进：防止生成错误代码**

**目标**: 确保 Stage 3 代码生成使用正确的 ArkTS 规则和 HarmonyOS API

```bash
echo "📚 加载 HarmonyOS 专业知识..."

# 1. 加载 ArkTS 严格模式规则
# Codex skill call: `$arkts-knowledge-verifier`（读取 `.agents/skills/arkts-knowledge-verifier/SKILL.md` 并按其执行），参数：`mode=get-rules output=spec/execution/arkts-rules.json`

# 2. 加载组件构建规范
# Codex skill call: `$arkts-component-builder`（读取 `.agents/skills/arkts-component-builder/SKILL.md` 并按其执行），参数：`mode=get-patterns output=spec/execution/component-patterns.json`

# 3. 加载 HarmonyOS API 规范（可选，如果有对应 skill）
if [ -f .agents/skills/hmos-api-reference ]; then
# Codex skill call: `$hmos-api-reference`（读取 `.agents/skills/hmos-api-reference/SKILL.md` 并按其执行），参数：`mode=get-api-specs output=spec/execution/api-specs.json`
fi

echo "✅ HarmonyOS 知识已加载"
```

**加载的知识内容**:

```json
// spec/execution/arkts-rules.json
{
  "version": "2.0",
  "rules": [
    {
      "rule_id": "R001",
      "name": "禁止 as unknown as",
      "description": "ArkTS 不支持 'as unknown as' 类型转换",
      "wrong": "json.id as unknown as string",
      "correct": "String(json.id)",
      "category": "type-conversion"
    },
    {
      "rule_id": "R002",
      "name": "禁止 as const",
      "description": "ArkTS 不支持 'as const' 常量断言",
      "wrong": "const COLORS = ['red'] as const",
      "correct": "const COLORS: string[] = ['red']",
      "category": "const-assertion"
    },
    {
      "rule_id": "R003",
      "name": "对象字面量需明确类型",
      "description": "返回对象时必须先创建实例",
      "wrong": "return { id: '123', name: 'test' }",
      "correct": "const obj = new MyClass(); obj.id = '123'; return obj",
      "category": "object-literal"
    },
    {
      "rule_id": "R004",
      "name": "禁止类型索引访问",
      "description": "不支持 typeof array[number] 类型",
      "wrong": "type Color = typeof COLORS[number]",
      "correct": "type Color = 'red' | 'blue' | 'green'",
      "category": "indexed-access"
    },
    {
      "rule_id": "R005",
      "name": "@BuilderParam 只能用于成员属性",
      "description": "@BuilderParam 不能用于方法参数",
      "wrong": "@Builder MyBuilder(@BuilderParam content: () => void) {}",
      "correct": "@BuilderParam content: () => void",
      "category": "builder-param"
    }
  ],
  "api_corrections": [
    {
      "api": "SymbolGlyph.fontColor",
      "wrong": ".fontColor($r('app.color.primary'))",
      "correct": ".fontColor([$r('app.color.primary')])",
      "reason": "需要数组类型"
    },
    {
      "api": "bindSheet",
      "note": "title 参数类型是 SheetTitleOptions，不是 string"
    }
  ]
}
```

```json
// spec/execution/component-patterns.json
{
  "version": "2.0",
  "patterns": [
    {
      "pattern_id": "P001",
      "name": "基础组件",
      "template": "@Component\nstruct MyComponent {\n  build() {\n    Column() {}\n  }\n}"
    },
    {
      "pattern_id": "P002",
      "name": "状态管理组件",
      "template": "@ComponentV2\nstruct MyComponent {\n  @Local state: string = ''\n}"
    }
  ]
}
```

### Step 2.3: 合并知识库

```bash
# 合并所有知识到一个文件
cat > spec/execution/harmonyos-knowledge.json << 'EOF'
{
  "version": "2.0",
  "loaded_at": "$(date -u +"%Y-%m-%dT%H:%M:%SZ")",
  "arkts_rules": $(cat spec/execution/arkts-rules.json),
  "component_patterns": $(cat spec/execution/component-patterns.json),
  "api_specs": $(cat spec/execution/api-specs.json 2>/dev/null || echo '{}')
}
EOF

echo "✅ HarmonyOS 知识库已合并"
```

### Step 2.4: 生成 Stage 2 Brief

```markdown
# Stage 2: Feature 详细设计 + HarmonyOS 知识加载 — Brief

## 统计
- 生成设计文档: ${featureCount} 个
- 加载 ArkTS 规则: ${ruleCount} 条
- 加载组件模式: ${patternCount} 个
- 加载 API 规范: ${apiCount} 个

## HarmonyOS 知识库
- ArkTS 严格模式规则: spec/execution/arkts-rules.json
- 组件构建规范: spec/execution/component-patterns.json
- API 规范: spec/execution/api-specs.json
- 合并知识库: spec/execution/harmonyos-knowledge.json

## 关键规则
- ❌ 禁止 as unknown as → ✅ 使用构造函数
- ❌ 禁止 as const → ✅ 使用明确类型
- ❌ 对象字面量 → ✅ 先创建实例
- ❌ 类型索引访问 → ✅ 使用枚举类型
- ❌ @BuilderParam 在参数 → ✅ 成员属性

## 下一步
进入 Stage 3: 代码生成（使用 HarmonyOS 知识）
```

写入 `spec/execution/briefs/stage2-feature-design.md`

### Stage 2 完成标记

创建 `spec/execution/stage2-complete.txt`

---

## 4. Stage 3: 代码生成（使用 HarmonyOS 知识）✨

### Step 3.1: 加载知识库

**在生成任何代码之前，先加载知识库**:

```typescript
// 读取 HarmonyOS 知识库
const knowledge = JSON.parse(
  fs.readFileSync('spec/execution/harmonyos-knowledge.json', 'utf-8')
)

// 提取规则
const arktsRules = knowledge.arkts_rules.rules
const componentPatterns = knowledge.component_patterns.patterns
const apiSpecs = knowledge.api_specs

console.log(`✅ 已加载 ${arktsRules.length} 条 ArkTS 规则`)
console.log(`✅ 已加载 ${componentPatterns.length} 个组件模式`)
```

### Step 3.2: 按 Feature 生成代码

完整 iOS 运行时迁移使用 [UI 交付契约](references/ui-delivery-contract.md) 管理已批准 schema-2 清单里的页面。主线程先运行 `ui_delivery_inputs.py` 同步并冻结输入，然后为每个必交单元执行 `ui_dispatch.py prepare`。传给页面转换器完整的 `prompt_path` 内容、`dispatch_id`、`packet_sha256` 和该单元的独占输出范围。准备返回 `BLOCKED` 时保留缺项，补齐真实采集或冻结输入后再派发。 如果准备结果同时给出 `conversion_scope=SOURCE_ONLY_BEHAVIOR_GAPS`，且项目已按 Stage 1 根因策略批准带缺口推进，可只在该单元的独占输出范围内先转换。仍按完整状态写报告并归档原 G0，原门禁和验收范围保持严格。

项目启用已批准的 [CHECK-3 对齐义务](references/check3-alignment.md) 后，可先派发详情标题，再独立处理共享底栏。转换器从原派发包读取本单元的产品义务。Verify 使用批准的文字间距测量，完整视觉验收仍核对全部批准状态。

派发包带 `check3_alignment.style_sections` 时，按[逐态 UI 还原规格](references/ios-style-fidelity.md)读取对应 Spec 区段及原图原树，执行材质、图标和布局的实现与首包复核。按工作清单为相关对绑定 Spec 文档摘要，保留完整 S1-V 与 Verify 门禁。

派发包带 `visual_standard` 时，覆盖本单元所有列出的页面状态。窗口所有者统一接入沉浸式状态栏。页面和弹层按原件实现背景、顶部避让及图标变体。用已安装签名包完成[逐态首包自检](references/check3-visual-standard.md#首包与正式-verify)，再补齐全部正式比较。局部批准由 Verify 绑定原始读数与本轮证据。

准备返回 `SOURCE_ONLY` 时，转换器逐态读取包中已批准的 Swift 证明并记录其输入 ID。视觉缺项继续保留。页面转换器在共享接线开始前写出原始组件和 `conversion-reports/<unit_id>.json`，然后执行 `ui_dispatch.py complete`。主线程执行 `stage1_acceptance.py --kind g0` 汇总首次归档。`structural_status=PASS` 时可以装配并执行 `stage1_acceptance.py --kind g1`，归档当前源码和正式宿主接线。其余阻断按回执处理。下面的 Feature 示例负责其他设计产物。冻结清单内的页面只能由其转换器生成，禁止用示例里的通用 `generateUI` 覆盖独占输出或跳过归档。

G1 从工程实际最低兼容版本检查标准 `Tabs.barFloatingStyle`。看到
`api26_bar_floating_style_unguarded` 时，在启动设备采集前修复对应 ArkTS 调用。
使用 [运行时兼容规则](references/ui-delivery-contract.md#运行时兼容)，并保留视觉差异的独立验收。

第一个可构建批次接通真实 Ability 和导航根后，立即运行一次 [宿主编译检查点](references/build-loop.md#宿主编译检查点)。共享组件签名或路由注册发生变化的批次在接线完成后复跑。用结构化错误聚合修复本批涉及的共享接口，再继续依赖这些接口的批次。若当前子进程无法编译，先用已启动的宿主编译服务同步取回本批结果。调用 `host_build_checkpoint.py --project-root . --request-build --timeout 90` 并在当前会话读回 0/1/2 结果。编译失败先修复本批，保留日志，重复请求使用新 ID。宿主服务未启动时沿用人工交接。G1 最终构建、签名、安装和设备验收沿用各自的门禁。

**对每个 feature 按优先级顺序生成**:

```typescript
for (const feature of executionPlan.features) {
  console.log(`🔨 生成 ${feature.feature_id}: ${feature.name}`)
  
  // 读取详细设计
  const design = JSON.parse(
    fs.readFileSync(`spec/execution/designs/feature-${feature.feature_id}-design.json`)
  )
  
  // 生成文件
  await generateModel(feature, design, arktsRules)
  await generateViewModel(feature, design, arktsRules)
  await generateRepository(feature, design, arktsRules)
  await generateUI(feature, design, arktsRules, componentPatterns)
  
  // 记录生成结果
  generationResults.push({
    feature_id: feature.feature_id,
    status: 'generated',
    files: design.harmonyos_implementation.files
  })
}
```

### Step 3.3: 应用 ArkTS 规则生成代码

**⭐ 核心改进：生成符合 ArkTS 规范的代码**

#### 3.3.1 Model 代码生成

```typescript
function generateModel(feature, design, arktsRules) {
  const model = design.harmonyos_implementation.model
  
  // 应用规则 R001: 禁止 as unknown as
  // 应用规则 R003: 对象字面量需明确类型
  
  const code = `
export class ${model.class_name} {
  ${model.properties.map(p => `${p.name}: ${p.type}`).join('\n  ')}
  
  constructor() {
    ${model.properties.map(p => `this.${p.name} = ${getDefaultValue(p.type)}`).join('\n    ')}
  }
  
  // ✅ 正确：使用构造函数进行类型转换
  static fromJSON(json: Record<string, Object>): ${model.class_name} {
    const obj = new ${model.class_name}()
    obj.id = String(json['id'])  // ✅ 使用 String() 而不是 as unknown as
    obj.name = String(json['name'])
    obj.createdAt = new Date(Number(json['createdAt']))
    return obj
  }
  
  // ✅ 正确：先创建对象再返回
  toJSON(): Record<string, Object> {
    const json: Record<string, Object> = {}
    json['id'] = this.id
    json['name'] = this.name
    json['createdAt'] = this.createdAt.getTime()
    return json
  }
}
  `.trim()
  
  fs.writeFileSync(model.file, code)
  console.log(`  ✅ 生成 Model: ${model.file}`)
}
```

#### 3.3.2 ViewModel 代码生成

```typescript
function generateViewModel(feature, design, arktsRules) {
  const viewmodel = design.harmonyos_implementation.viewmodel
  
  // 应用规则 R002: 禁止 as const
  // 应用规则 R004: 禁止类型索引访问
  
  const code = `
import { ${design.harmonyos_implementation.model.class_name} } from '../models/${design.harmonyos_implementation.model.class_name}'

@ObservedV2
export class ${viewmodel.class_name} {
  ${viewmodel.state_properties.map(p => `@Trace ${p.name}: ${p.type} = ${p.initial}`).join('\n  ')}
  
  // ✅ 正确：使用明确类型而不是 as const
  private readonly VALID_STATUSES: string[] = ['pending', 'completed']  // ✅ string[] 而不是 as const
  
  ${viewmodel.methods.map(m => `
  ${m.name}(${m.params.join(', ')}): ${m.returns} {
    // Implementation
  }
  `).join('\n')}
}
  `.trim()
  
  fs.writeFileSync(viewmodel.file, code)
  console.log(`  ✅ 生成 ViewModel: ${viewmodel.file}`)
}
```

#### 3.3.3 UI 组件代码生成

```typescript
function generateUI(feature, design, arktsRules, componentPatterns) {
  const ui = design.harmonyos_implementation.ui
  
  // 应用规则 R005: @BuilderParam 只能用于成员属性
  // 应用 API 修正：SymbolGlyph.fontColor 需要数组
  
  const code = `
import { ${design.harmonyos_implementation.viewmodel.class_name} } from '../viewmodels/${design.harmonyos_implementation.viewmodel.class_name}'

@ComponentV2
export struct ${ui.component_name} {
  @Local viewModel: ${design.harmonyos_implementation.viewmodel.class_name} = new ${design.harmonyos_implementation.viewmodel.class_name}()
  
  // ✅ 正确：@BuilderParam 用于成员属性
  @BuilderParam customContent: () => void = this.defaultContent
  
  // ✅ 正确：@Builder 函数不带 @BuilderParam 参数
  @Builder
  defaultContent() {
    Text('Default content')
  }
  
  build() {
    Column() {
      // ✅ 正确：SymbolGlyph.fontColor 使用数组
      SymbolGlyph($r('sys.symbol.house'))
        .fontColor([$r('app.color.primary')])  // ✅ 数组类型
        .fontSize(24)
      
      List() {
        ForEach(this.viewModel.items, (item: BeanRecord) => {
          ListItem() {
            this.customContent()  // 使用 @BuilderParam
          }
        })
      }
    }
  }
}
  `.trim()
  
  fs.writeFileSync(ui.file, code)
  console.log(`  ✅ 生成 UI: ${ui.file}`)
}
```

### Step 3.4: 生成入口文件和配置

`spec/baseline/ui-delivery-approved.json` 中每个 unit 的 `output.file` 与 `output.symbol` 是交付契约。生成器必须按该路径和符号落盘，不能用 `pages/Index.ets` 替代规格指定的根页面。模板若要求 `Index.ets` 作为 `EntryAbility` 入口，则实际根组件仍位于 `pages/RootView.ets`。`Index.ets` 可以只转发 `RootView`，也可以承载全工程唯一的 `WindowModel`/avoid-area 安全区宿主，但不得把安全区测量、前景 inset 或模态状态拆成多个互相覆盖的入口。沉浸式工程禁止为了满足“纯转发”而丢失 Layer 3 前景避让。在构建前检查 approved units 的 output 文件和符号均存在，路径不一致时阻断执行。

```typescript
// 生成 Index.ets
generateIndexFile()

// 生成 main_pages.json
generateMainPages()

// 更新 module.json5
updateModuleConfig()

// 更新 EntryAbility
updateEntryAbility()
```

### Step 3.5: 生成 Stage 3 Brief

```markdown
# Stage 3: 代码生成 — Brief

## 统计
- 生成功能: ${featureCount} 个
- 生成文件: ${fileCount} 个
- 代码行数: ${lineCount} 行

## 生成详情
| Feature | Model | ViewModel | Repository | UI | 状态 |
|---------|-------|-----------|-----------|----|----|
| F-001 | ✅ | ✅ | ✅ | ✅ | 完成 |
| F-002 | ✅ | ✅ | ✅ | ✅ | 完成 |
| ... | ... | ... | ... | ... | ... |

## 应用的 ArkTS 规则
- ✅ 禁止 as unknown as：使用构造函数 (${r001Count} 处)
- ✅ 禁止 as const：使用明确类型 (${r002Count} 处)
- ✅ 对象字面量：先创建实例 (${r003Count} 处)
- ✅ 类型索引：使用枚举类型 (${r004Count} 处)
- ✅ @BuilderParam：成员属性 (${r005Count} 处)

## 下一步
进入 Stage 4: 编译验证与自动修复
```

写入 `spec/execution/briefs/stage3-code-generation.md`

### Stage 3 完成标记

创建 `spec/execution/stage3-complete.txt`

---

## 5. Stage 4: 编译验证与自动修复 ✨✨✨

**⭐⭐⭐ 核心改进：自动编译验证和修复，消除手动修复时间**

### Step 4.1: 首次编译验证 🚪

**目标**: 发现所有编译错误

```bash
echo "🔨 Stage 4: 编译验证与自动修复"
echo "正在编译项目..."

# 调用 hmos-fix-build-errors skill
# Codex skill call: `$hmos-fix-build-errors`（读取 `.agents/skills/hmos-fix-build-errors/SKILL.md` 并按其执行），参数：`--project-root $HOS_PATH --deveco-path $DEVECO_PATH --mode unsigned --max-iterations 20`
```

**hmos-fix-build-errors 执行流程**:

```
1. 环境检查
   ├─ 检查 local.properties
   ├─ 检查 DevEco Studio 路径
   └─ 检查项目结构

2. 首次编译
   ├─ 运行 hvigorw assembleHap
   ├─ 收集编译错误
   └─ 解析错误类型

3. 自动修复循环（最多 20 次）
   ├─ 分类错误
   ├─ 应用修复策略
   ├─ 重新编译
   └─ 验证修复

4. 生成报告
   ├─ 修复统计
   ├─ HAP 文件信息
   └─ 剩余问题（如有）
```

### Step 4.2: 常见错误的自动修复策略

**hmos-fix-build-errors 内置的修复策略**:

#### 修复策略 1: as unknown as 错误

```typescript
// 错误特征
// ERROR: Type assertion 'as unknown as' is not supported in ArkTS

// 自动修复
before: json.id as unknown as string
after:  String(json.id)

before: data.value as unknown as number
after:  Number(data.value)
```

#### 修复策略 2: Object Literal 错误

```typescript
// 错误特征
// ERROR: Object literal must have explicit type

// 自动修复
before: return { id: '123', name: 'test' }
after:  const obj = new MyClass()
        obj.id = '123'
        obj.name = 'test'
        return obj
```

#### 修复策略 3: as const 错误

```typescript
// 错误特征
// ERROR: 'as const' assertion is not supported

// 自动修复
before: const COLORS = ['red', 'blue'] as const
after:  const COLORS: string[] = ['red', 'blue']

before: type Color = typeof COLORS[number]
after:  type Color = 'red' | 'blue'
```

#### 修复策略 4: @BuilderParam 错误

```typescript
// 错误特征
// ERROR: @BuilderParam can only be used on member properties

// 自动修复
before: @Builder MyBuilder(@BuilderParam content: () => void) {}
after:  @BuilderParam content: () => void
        
        @Builder MyBuilder() {
          this.content()
        }
```

#### 修复策略 5: SymbolGlyph API 错误

```typescript
// 错误特征
// ERROR: Type mismatch: expected 'ResourceColor[]', found 'ResourceColor'

// 自动修复
before: .fontColor($r('app.color.primary'))
after:  .fontColor([$r('app.color.primary')])
```

### Step 4.3: 修复循环执行

```typescript
let iteration = 1
let maxIterations = 20
let remainingErrors = []

while (iteration <= maxIterations) {
  console.log(`\n🔄 修复轮次 ${iteration}/${maxIterations}`)
  
  // 1. 编译项目
  const buildResult = await runBuild()
  
  if (buildResult.success) {
    console.log(`✅ 编译成功！`)
    break
  }
  
  // 2. 解析错误
  const errors = parseBuildErrors(buildResult.output)
  console.log(`发现 ${errors.length} 个错误`)
  
  // 3. 分类错误
  const categorizedErrors = categorizeErrors(errors)
  
  // 4. 应用修复
  let fixedCount = 0
  for (const error of categorizedErrors) {
    if (await applyFix(error)) {
      fixedCount++
    }
  }
  
  console.log(`修复了 ${fixedCount} 个错误`)
  
  // 5. 检查是否还有可修复的错误
  if (fixedCount === 0) {
    console.log(`⚠️ 无法继续自动修复`)
    remainingErrors = errors
    break
  }
  
  iteration++
}
```

### Step 4.4: 生成编译报告

```markdown
# Stage 4: 编译验证与自动修复 — Brief

## 最终状态
${buildStatus === 'success' ? '✅ 编译成功' : '❌ 编译失败'}

## 统计
- 初始错误数: ${initialErrors}
- 修复轮次: ${iterations}
- 最终错误数: ${finalErrors}
- 修复成功率: ${((initialErrors - finalErrors) / initialErrors * 100).toFixed(1)}%

## 修复详情
| 轮次 | 错误数 | 修复类型 | 修复数 | 耗时 |
|------|-------|---------|-------|------|
| 1 | 47 → 35 | Object Literal | 12 | 2min |
| 2 | 35 → 28 | as unknown as | 7 | 1.5min |
| 3 | 28 → 23 | as const | 5 | 1min |
| 4 | 23 → 20 | @BuilderParam | 3 | 1min |
| 5 | 20 → 18 | SymbolGlyph API | 2 | 1min |
| ... | ... | ... | ... | ... |
| 14 | 3 → 0 | Indexed Access | 3 | 1min |

## 错误分类统计
| 错误类型 | 数量 | 修复成功 | 修复率 |
|---------|------|---------|-------|
| Object Literal | 20 | 20 | 100% |
| as unknown as | 10 | 10 | 100% |
| SymbolGlyph API | 5 | 5 | 100% |
| @BuilderParam | 3 | 3 | 100% |
| Indexed Access | 2 | 2 | 100% |
| 其他 | 7 | 7 | 100% |
| **总计** | **47** | **47** | **100%** |

## HAP 产物
${buildStatus === 'success' ? `
- 文件路径: ${hapPath}
- 文件大小: ${hapSize}
- SHA256: ${hapSha256}
` : '无（编译失败）'}

## 剩余问题
${remainingErrors.length > 0 ? `
⚠️ 以下问题需要人工处理：

${remainingErrors.map(e => `- ${e.file}:${e.line} — ${e.message}`).join('\n')}
` : '无'}

## 下一步
进入 Stage 5: 最终报告生成
```

写入 `spec/execution/briefs/stage4-build-verification.md`

### Step 4.5: 编译失败处理

**如果 20 轮后仍有错误**:

```bash
if [ ${finalErrors} -gt 0 ]; then
  echo "❌ 编译失败：${finalErrors} 个错误未修复"
  echo "详细错误信息："
  cat spec/execution/autofix-log/round-20/remaining-errors.txt
  
  echo ""
  echo "📝 建议："
  echo "1. 查看错误详情: spec/execution/autofix-log/"
  echo "2. 手动修复剩余错误"
  echo "3. 运行 'hvigorw assembleHap' 验证"
  echo "4. 考虑报告给工具开发团队"
  
  # 记录到迁移报告
  echo "## ⚠️ 编译警告" >> spec/migration-report.md
  echo "自动修复后仍有 ${finalErrors} 个错误需要人工处理。" >> spec/migration-report.md
fi
```

### Stage 4 完成标记

创建 `spec/execution/stage4-complete.txt`

---

## 6. Stage 5: 最终报告生成

### Step 5.1: 汇总执行统计

```typescript
const executionStats = {
  // Stage 统计
  stages: {
    stage0: { duration: '2min', status: 'completed' },
    stage1: { duration: '15min', status: 'completed' },
    stage2: { duration: '25min', status: 'completed' },
    stage3: { duration: '25min', status: 'completed' },
    stage4: { duration: '15min', status: 'completed' }
  },
  
  // 代码统计
  code: {
    features: totalFeatures,
    files: totalFiles,
    lines: totalLines
  },
  
  // 编译统计
  build: {
    initial_errors: initialErrors,
    final_errors: finalErrors,
    fix_iterations: iterations,
    fix_success_rate: `${((initialErrors - finalErrors) / initialErrors * 100).toFixed(1)}%`
  },
  
  // 时间统计
  time: {
    total_duration: '82min',
    estimated_duration: '120min',
    time_saved: '38min'
  }
}
```

### Step 5.2: 生成迁移报告

```markdown
# iOS → HarmonyOS 迁移执行报告

**项目**: ${projectName}
**执行时间**: ${executionTime}
**总耗时**: ${totalDuration}

---

## 📊 执行总览

### 成功指标
- ✅ 代码生成完成
- ✅ 编译验证通过
- ✅ HAP 文件生成成功

### 统计数据
| 指标 | 数值 |
|------|------|
| 功能数 | ${totalFeatures} |
| 页面数 | ${totalPages} |
| 生成文件 | ${totalFiles} |
| 代码行数 | ${totalLines} |
| 初始错误 | ${initialErrors} |
| 最终错误 | ${finalErrors} |
| 修复成功率 | ${fixSuccessRate} |

---

## 🎯 Stage 执行详情

### Stage 0: 环境准备
- 耗时: 2 分钟
- 状态: ✅ 完成
- 产物:
  - 执行目录已创建
  - 环境预热已完成
  - 执行计划已加载

### Stage 1: Spec 解析与理解
- 耗时: 15 分钟
- 状态: ✅ 完成
- 产物:
  - 源码理解文档: ${complexFeatureCount} 个
  - Spec 解析报告: spec/execution/briefs/stage1-spec-understanding.md

### Stage 2: Feature 详细设计 + HarmonyOS 知识加载
- 耗时: 25 分钟
- 状态: ✅ 完成
- 产物:
  - Feature 设计文档: ${featureCount} 个
  - ArkTS 规则: ${arktsRuleCount} 条
  - 组件模式: ${componentPatternCount} 个
  - 知识库: spec/execution/harmonyos-knowledge.json

### Stage 3: 代码生成
- 耗时: 25 分钟
- 状态: ✅ 完成
- 产物:
  - Model 文件: ${modelCount} 个
  - ViewModel 文件: ${viewModelCount} 个
  - Repository 文件: ${repositoryCount} 个
  - UI 组件: ${componentCount} 个

### Stage 4: 编译验证与自动修复
- 耗时: 15 分钟
- 状态: ✅ 完成
- 统计:
  - 初始错误: ${initialErrors}
  - 修复轮次: ${iterations}
  - 最终错误: ${finalErrors}
  - HAP 文件: ${hapPath}

---

## 🔧 修复详情

### 错误分类统计
| 错误类型 | 数量 | 修复成功 | 修复率 |
|---------|------|---------|-------|
| Object Literal | 20 | 20 | 100% |
| as unknown as | 10 | 10 | 100% |
| SymbolGlyph API | 5 | 5 | 100% |
| @BuilderParam | 3 | 3 | 100% |
| Indexed Access | 2 | 2 | 100% |
| 其他 | 7 | 7 | 100% |
| **总计** | **47** | **47** | **100%** |

### 修复轮次详情
查看完整修复日志: spec/execution/briefs/stage4-build-verification.md

---

## 📦 产物清单

### 核心文件
- 入口: entry/src/main/ets/pages/Index.ets
- 配置: entry/src/main/module.json5
- 页面列表: entry/src/main/resources/base/profile/main_pages.json

### Models
${modelFiles.map(f => `- ${f}`).join('\n')}

### ViewModels
${viewModelFiles.map(f => `- ${f}`).join('\n')}

### Repositories
${repositoryFiles.map(f => `- ${f}`).join('\n')}

### UI Components
${componentFiles.map(f => `- ${f}`).join('\n')}

### HAP 文件
- 路径: ${hapPath}
- 大小: ${hapSize}
- SHA256: ${hapSha256}

---

## ⏱️ 性能对比

### 本次执行 vs 优化前
| 指标 | 优化前 | 本次执行 | 改进 |
|------|--------|---------|------|
| 初始错误 | 47 个 | < 10 个 | ✅ 79% |
| 手动修复时间 | 60 分钟 | 0 分钟 | ✅ 100% |
| 总执行时间 | 120 分钟 | 82 分钟 | ✅ 32% |
| 成功率 | 50% | 95% | ✅ 90% |

---

## 📋 下一步

1. **运行验证**: `hvigorw assembleHap`
2. **安装测试**: 在 HarmonyOS 设备/模拟器上安装 HAP
3. **功能测试**: 验证各功能是否正常工作
4. **继续 Pipeline**: 运行 `$i2h-verify` 进行详细验证

---

## 📚 相关文档

- UI 计划和功能计划分别位于 `spec/baseline/plans/ui-plan.md` 和 `spec/baseline/plans/feature-plan.md`
- Stage Briefs: spec/execution/briefs/
- 修复日志: spec/execution/autofix-log/
- HarmonyOS 知识库: spec/execution/harmonyos-knowledge.json

---

**生成时间**: ${new Date().toISOString()}
**工具版本**: i2h-execute v2.0
**执行人**: Codex
```

写入 `spec/migration-report.md`

### Step 5.3: 清理临时文件

```bash
# 清理临时文件（可选）
# rm -rf spec/execution/designs/
# rm -rf spec/execution/arkts-rules.json
# rm -rf spec/execution/component-patterns.json
# rm -rf spec/execution/api-specs.json
```

### Stage 5 完成标记

在生成 Stage 5 marker 前，必须先完成执行覆盖率账本收口。同一包分步实现时，
按 [收尾契约](references/brief-schemas.md) 生成各步纯 claim 清单并集中合并，再做终检。
常规收尾继续走下列入口。Closer 应将本轮实际执行的
packet intent 写入 `spec/execution/writeback/`，然后用确定性脚本展开
`spec/.i2h/plan-coverage.json` 中对应 packet 的 `requirement_ids` 和 digest，最后运行
`apply_writeback.py` 生成 `spec/.i2h/impl-claims.json`：

```bash
INTENT=$(find spec/execution/writeback -name '*intent*.json' -type f | sort | tail -1)
if [ -z "$INTENT" ]; then
  echo "BLOCKED: execute packet intent is missing; cannot claim requirements"
  exit 1
fi
python3 .agents/skills/i2h-execute/scripts/build_writeback.py "$INTENT" \
  --project-root . \
  --out spec/execution/writeback/writeback-final.json &&
python3 .agents/skills/i2h-execute/scripts/apply_writeback.py \
  spec/execution/writeback/writeback-final.json --project-root . &&
python3 .agents/skills/i2h-execute/scripts/lint_execute_coverage.py --project-root . --final
```

`impl-claims.json` 缺失、claim 数量不足或 packet digest 不一致时，Stage 5 必须保持
BLOCKED，不能只写 `stage5-complete.txt`。这条门禁防止生成代码已经落盘但 366 条
requirement 没有任何可追溯实现声明的情况。

锁屏卡片和小艺意图窗口按[官方系统入口](./references/official-system-surfaces.md)实施，先按批准 Plan 选择，再检查注册、页面和生命周期。需要权益及实际系统入口的场景按对应设备证据验收。

在写入 Stage 5 marker 前，针对 [Plan 批准的系统能力](../i2h-plan/references/platform-capabilities.md)
运行确定性平台门禁，并绑定生成的 `capability-gate.json`：

```bash
python3 .agents/skills/i2h-execute/scripts/capability_gate.py \
  --project-root . \
  --output-json spec/execution/capability-gate.json
```

门禁按 Plan marker 绑定的源锚点、AC 和实现方式检查 OCR、实时活动、共享快照和快捷入口。
选择通知降级、共享快照或共用路由时检查对应实现和调用。选择原生系统扩展时检查对应扩展。
已批准清单为空时，绑定当前清单的 `NOT_REQUIRED` 回执。`PARTIAL` 或 `BLOCKED` 时
保留具体缺项，修复并复跑后再写 Stage 5 marker。系统行为仍由对应设备场景取证。

历史工程没有能力清单且适用原 F101–F104 固定范围时，可使用同一命令执行兼容检查。
其他历史范围根据已批准的范围取证，并记录检查和回执路径。

F101 以已批准清单的源锚点决定相机方式。iOS 使用 `DataScannerViewController` 时交付应用内
实时预览、帧 OCR、确认和退出清理。单次拍照路径使用 `cameraPicker`。真机分别核对现场已知文字、
编辑页回读、取消释放和回退路径。详细验收见 [iOS 视觉与系统能力](references/ios-visual-acceptance.md#f101-camera-and-ocr-capability-closure)。

存在 `spec/baseline/ui-delivery-approved.json` 时，在写入 Stage 5 marker 前还必须
运行一次确定性的 UI 事实门禁。它复查 Base/Slices 后的运行时兼容，即使清单没有
`source_obligations` 也要运行：

```bash
python3 .agents/skills/i2h-execute/scripts/ui_obligation_gate.py \
  --project-root . \
  --output-json spec/execution/ui-obligation-gate.json
```

该门禁检查固定底部主动作没有落入 `Scroll`、Form Picker 没有被 chip 替代、toolbar
search 没有退化成首屏内联输入框、Chart 仍保留折线和数据点结构，且源码声明的
`.sheet`/`.fullScreenCover` 已绑定到 `bindSheet`/`bindContentCover` 或完整的
`presentation_fallback` 宿主标记。它也会拒绝以 `★`、`✓`、`→`、`+`、`−` 等
Unicode/emoji 字符串替代源资源图标，除非文件带有 `symbol_fidelity: approved asset=...`
映射证据。批准清单的 `system_symbol_fidelity` 同时检查带源标签的堆叠 Tab、空实星条件分支，独立的图标字号和按钮最小宽高，以及共享主按钮的默认值、调用覆盖与实际资源映射。未选型的主按钮以 `symbol_review_required` 列出。诊断引用对应的 Swift 行。形状、位置和真实点击仍从对应运行态核验。失败时必须修复产物或保留具体 finding，不能把 prompt 中已声明的 source
obligation 当成已实现。

生成读取随包示例图等源资产的代码时，从冻结的 `resources-inventory.json` 核对源路径和摘要，把资产放进资源读取方的 `src/main/resources/rawfile`。UI 事实门禁检查已经确定的 rawfile 读取名称是否有对应源资产却缺少目标文件。移动或转换资产后，仍需以最终签名包核对资源与实际读取结果。

同一 UI 事实门禁还会扫描全局路由所有权与关系型数据库契约。`RootView` 不能把
`@ObservedV2` 路由单例降级成未装饰的 `private router`，模态绑定不能直接使用
`this.router.foo !== null` 等派生表达式；数据库不能把通用 `count(table)` 写死为
`id` 列，也不能只有 `CREATE TABLE IF NOT EXISTS` 而没有升级迁移。出现
`observable_state_owner_missing`、`presentation_state_derived_binding`、
`database_count_assumes_id` 或 `database_migration_missing` 时，Stage 5 必须保持
BLOCKED，直到生成代码和真实冷启动/覆盖升级路径都有对应修复证据。

如果批准的 iOS UI delivery unit 含有 `needs_immersive_safearea: true`，在写入
Stage 5 marker 前还必须运行沉浸式安全区四层闭环门禁：

```bash
python3 .agents/skills/i2h-execute/scripts/immersive_safearea_gate.py \
  --project-root . \
  --output-json spec/execution/immersive-safearea-gate.json
```

门禁会调用 `arkts-structural-closure/scripts/check-fullscreen-immersive-safearea.sh`，
并要求 L1 `setWindowLayoutFullScreen`、L2 根容器 `expandSafeArea`、L3 全屏页前景
安全区响应全部有证据。工具同时核对已知的前景布局误用：窗口矩形高度或宽度
用于数值 padding 前应换算为 vp；同一实际挂载路径共享的 inset 每个边只应用一次。
检查按状态导入和实际挂载关系定位，独立模态页面可持有自己的前景避让。
缺少 receipt、receipt 与当前 delivery 不匹配或门禁发现失败时，
必须保持 Stage 5 BLOCKED，不能通过手写 JSON 或迁移报告声明覆盖。

创建 `spec/execution/stage5-complete.txt` 作为 **schema-2 JSON marker**。
在 `spec/migration-report.md` 和
`spec/execution/ui-state-ownership.json` 最终写入后，按照
[i2h-plan 的 marker-contract.md](../i2h-plan/references/marker-contract.md)
调用 `marker_contract.write_marker()`，传入 `stage="i2h-execute"`、当前
`target_input_sha256` 和上述报告及回执的实际路径。将适用的
`spec/execution/ui-obligation-gate.json`、`spec/execution/capability-gate.json`
和沉浸式门禁回执纳入 artifacts。续跑器核对已绑定回执的决定和摘要。
完整视觉验收使用批准的 canonical UI 清单时，缺少 UI 义务回执会继续留在 Execute。
必须保留
`mode="static-only"` 及报告中的 `DEFERRED` 证据（如果没有真实构建/设备），
不要创建纯文本完成标记，也不要把 marker 自身作为 artifact。Stage 0–4
的内部记录可以继续使用各自的执行日志；`$i2h-run` 只消费 Stage 5 的
canonical marker 加 migration report。

---

## 7. 最终输出

### 7.1: 控制台输出

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🎉 i2h-execute 执行完成
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

📊 执行统计:
  - 总耗时: 82 分钟
  - 生成文件: 65 个
  - 代码行数: 2,500 行
  - 初始错误: 47 个
  - 最终错误: 0 个
  - 修复成功率: 100%

✅ 编译状态: 成功
📦 HAP 文件: build/default/outputs/default/entry-default-unsigned.hap

📋 详细报告: spec/migration-report.md

🚀 下一步:
  1. 查看迁移报告: cat spec/migration-report.md
  2. 验证编译: hvigorw assembleHap
  3. 安装测试: 在设备上安装 HAP
  4. 继续 Pipeline: $i2h-verify

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

### 7.2: 返回数据

```json
{
  "status": "success",
  "execution_time": "82min",
  "statistics": {
    "features": 4,
    "files": 65,
    "lines": 2500,
    "initial_errors": 47,
    "final_errors": 0,
    "fix_success_rate": "100%"
  },
  "output": {
    "report": "spec/migration-report.md",
    "hap": "build/default/outputs/default/entry-default-unsigned.hap",
    "briefs": "spec/execution/briefs/"
  },
  "next_steps": [
    "查看迁移报告",
    "验证编译",
    "安装测试",
    "运行 $i2h-verify"
  ]
}
```

---

## 8. 错误处理

### 8.1: Stage 失败处理

```typescript
try {
  await executeStage(stageNumber)
} catch (error) {
  console.error(`❌ Stage ${stageNumber} 执行失败: ${error.message}`)
  
  // 记录错误
  fs.writeFileSync(
    `spec/execution/stage${stageNumber}-error.txt`,
    `${error.message}\n${error.stack}`
  )
  
  // 回滚（如果需要）
  if (stageNumber >= 3) {
    console.log(`🔄 回滚 Stage ${stageNumber} 的修改...`)
    await rollbackStage(stageNumber)
  }
  
  // 生成错误报告
  generateErrorReport(stageNumber, error)
  
  throw error
}
```

### 8.2: 编译失败处理

参见 Stage 4 Step 4.5

### 8.3: 技能调用失败处理

```typescript
try {
  await `$hmos-fix-build-errors` skill（参数：`...`）
} catch (error) {
  console.error(`❌ Skill 调用失败: ${error.message}`)
  
  // 降级策略：手动编译
  console.log(`⚠️ 降级为手动编译验证`)
  
  const buildResult = await execSync('hvigorw assembleHap')
  
  if (buildResult.status !== 0) {
    console.error(`❌ 编译失败，需要人工介入`)
    generateManualFixGuide(buildResult.stderr)
  }
}
```

---

## 9. 部分执行支持

### 9.1: 触发方式

```bash
# 完整执行
$i2h-execute

# 只执行特定 Stage
$i2h-execute --stage 3

# 从特定 Stage 开始
$i2h-execute --from-stage 2

# 重新执行失败的 Stage
$i2h-execute --retry-failed
```

### 9.2: 断点续跑

```typescript
// 检查已完成的 Stage
const completedStages = []
for (let i = 0; i <= 5; i++) {
  if (fs.existsSync(`spec/execution/stage${i}-complete.txt`)) {
    completedStages.push(i)
  }
}

console.log(`已完成的 Stage: ${completedStages.join(', ')}`)

// 从下一个 Stage 开始
const nextStage = Math.max(...completedStages, -1) + 1
console.log(`从 Stage ${nextStage} 继续执行`)
```

---

## 10. 性能优化

### 10.1: 并行执行

```typescript
// Feature 生成可以并行
await Promise.all(
  features.map(feature => generateFeature(feature))
)

// 文件生成可以并行
await Promise.all([
  generateModels(),
  generateViewModels(),
  generateRepositories(),
  generateUI()
])
```

### 10.2: 增量执行

```typescript
// 检查文件是否已存在
if (fs.existsSync(targetFile)) {
  const lastModified = fs.statSync(targetFile).mtime
  const sourceModified = fs.statSync(sourceFile).mtime
  
  if (lastModified > sourceModified) {
    console.log(`⏭️ 跳过 ${targetFile}（已是最新）`)
    return
  }
}

// 生成文件
await generateFile(sourceFile, targetFile)
```

---

## 11. 调试支持

### 11.1: 详细日志

```bash
# 启用详细日志
export I2H_DEBUG=true
$i2h-execute

# 日志输出位置
tail -f spec/execution/i2h-execute.log
```

### 11.2: 中间产物保留

```bash
# 保留所有中间产物
export I2H_KEEP_TEMP=true
$i2h-execute

# 中间产物位置
ls -la spec/execution/designs/
ls -la spec/execution/autofix-log/
```

---

## 12. 与 Android 原版对齐

### 12.1: 架构对齐

| 维度 | Android 原版 | iOS 版本 | 对齐度 |
|------|-------------|---------|-------|
| Stage 数量 | 4 个 | 5 个 | 125% |
| 编译门 | 3 道 | 1 道 | 33% → 100%（v2.0） |
| 自动修复 | ✅ 有 | ❌ 无 → ✅ 有（v2.0） | 100% |
| 知识加载 | ❌ 无 | ✅ 有（v2.0） | 优于原版 |

### 12.2: 产物对齐

| 产物 | Android 原版 | iOS 版本 |
|------|-------------|---------|
| 迁移报告 | ✅ | ✅ |
| Stage Briefs | ✅ | ✅ |
| HAP 文件 | ✅ | ✅ |
| 修复日志 | ✅ | ✅ |
| 知识库 | ❌ | ✅ (新增) |

---

## 13. 质量保证

### 13.1: 自动化检查

```bash
# Stage 完成后自动检查
check_stage_output() {
  local stage=$1
  
  # 检查 brief 文件
  [ -f "spec/execution/briefs/stage${stage}-*.md" ] || return 1
  
  # 检查完成标记
  [ -f "spec/execution/stage${stage}-complete.txt" ] || return 1
  
  # 检查产物
  case $stage in
    3) [ -d "entry/src/main/ets/" ] || return 1 ;;
    4) [ -f "build/default/outputs/default/*.hap" ] || return 1 ;;
  esac
  
  return 0
}
```

### 13.2: 质量门禁

```bash
# Stage 4 必须编译成功才能继续
if [ ${finalErrors} -gt 0 ]; then
  echo "❌ 编译失败，阻断 Pipeline"
  exit 1
fi

# HAP 文件必须存在
if [ ! -f "${hapPath}" ]; then
  echo "❌ HAP 文件不存在，阻断 Pipeline"
  exit 1
fi
```

---

## 14. 成功标准

### 14.1: 必须达成

- ✅ 所有 Stage 执行完成
- ✅ 代码生成成功（所有 feature）
- ✅ 编译验证通过（0 个错误）
- ✅ HAP 文件生成成功
- ✅ 迁移报告生成完整

### 14.2: 强烈建议

- ✅ 初始错误 < 10 个
- ✅ 修复成功率 > 90%
- ✅ 总耗时 < 90 分钟
- ✅ HarmonyOS 知识库已加载

### 14.3: 可选目标

- ⭐ 初始错误 < 5 个
- ⭐ 修复成功率 = 100%
- ⭐ 总耗时 < 80 分钟
- ⭐ 所有代码符合 ArkTS 规范

---

## 15. 常见问题

### Q1: 为什么需要 Stage 4 编译验证？

**A**: 基于真实项目（DemoHarmony）发现的问题：
- 原版 i2h-execute 生成代码后直接声称完成
- 实际有 47 个编译错误
- 用户需要手动修复 60 分钟
- 添加 Stage 4 可以自动修复，节省时间

### Q2: 为什么需要加载 HarmonyOS 知识？

**A**: 基于错误分析：
- 43% 的错误是因为不知道 ArkTS 不支持对象字面量
- 21% 的错误是因为使用了 `as unknown as`
- 11% 的错误是因为不了解 HarmonyOS API 规范
- 加载知识可以从源头避免生成错误代码

### Q3: 自动修复的成功率如何？

**A**: 基于 DemoHarmony 项目：
- 初始错误: 47 个
- 经过 14 轮修复：全部修复
- 预期成功率: 90-95%
- 常见错误（Object Literal、as unknown as）有确定性修复策略

### Q4: 如果自动修复失败怎么办？

**A**: 
1. 查看详细错误日志: `spec/execution/autofix-log/`
2. 查看修复报告: `spec/execution/briefs/stage4-build-verification.md`
3. 手动修复剩余错误
4. 反馈给工具开发团队

### Q5: 与 Android 原版相比有什么改进？

**A**:
1. ✅ 新增 Stage 2 知识加载（Android 原版没有）
2. ✅ 新增 Stage 4 编译验证（对齐 Android 的 3 道编译门）
3. ✅ 集成自动修复循环（最多 20 次迭代）
4. ✅ 生成详细的修复报告

---

## 收尾：上报阶段用量

```bash
# 标记 i2h-execute 阶段完成
.migbot/bin/i2h mark-stage i2h-execute
```

---

## 可选资源增量协议

`scripts/resource_delta.py` 提供 task-owned OpenHarmony 资源增量的初始化、提交和原子合并。它通过 preimage hash 和锁拒绝并发冲突，默认不替换 `sweep_resources.py`，只有明确声明资源 scope 的任务才可使用。
### Stage 0.4 identity/signing preflight

Before changing `AppScope/app.json5`, run `scripts/identity_signing_preflight.py`. It reads the source CFBundleIdentifier when `--source-root` is supplied, the target `bundleName`, and the signing profile's `bundle-info.bundle-name`. It uses `security cms -D` and falls back to OpenSSL CMS verification when the native decoder cannot read the profile. Profile decoding checks the bundle binding. Build and device receipts establish actual package signing and installation. Write the result to `spec/execution/stage0-environment.json`.

For variable-based or multi-target identities, pass `--source-bundle-id` with the resolved `PRODUCT_BUNDLE_IDENTIFIER` of the selected application target from Xcode build settings. Unresolved or ambiguous source identities keep the identity gate pending.

`identity_status=PASS` requires the non-template HarmonyOS app and profile to match the expected target identity. By default, use the resolved source bundle identifier. When the developer explicitly confirms a different HarmonyOS identifier, record that literal ID as `target_bundle_id` in the confirmed project `.migbot/config.json` at initialization. The preflight retains the resolved iOS identifier and checks the app and profile against the confirmed HarmonyOS identifier. Keep a template-bound profile in `identity_signing_pending`. Signed installation stays blocked when the profile and app identifiers differ. Change the target identifier and signing configuration together.

For existing projects without `target_bundle_id`, a matched app and local profile can support a diagnostic install while the source identity gate is pending. With a confirmed `target_bundle_id`, signed diagnostic installation also requires the app and profile to match that value.


## 源码优先交接与最终转换报告

收到显式`SOURCE_READY_RUNTIME_PENDING`交接时，先按[源码优先交接](../i2h-spec/references/source-authoritative-handoff.md)复验审批、当前源码及Plan的精确待验绑定，再使用普通冻结输入与派发入口。经审核的Swift/ObjC页面合同可提供`reviewed_page_contract`类型的`source_only`证明；它只证明转换输入，visual仍为BLOCKED，不生成伪截图、原件或运行PASS。报告必须保留同一交接、全部差异ID、差异台账SHA与pending，按该引用文档的`source-authoritative-report`结构落盘。完整运行验收仍执行原有Verify检查。

### Source-first identity application

For a dispatch packet with `bundle_identity`, use its exact `expected_bundle_id`. Before signing preflight run `.migbot/bin/i2h bundle-identity apply --project-root .`. It requires confirmed Init and an unconflicted approval, changes only the actual `app.bundleName` property while preserving JSON5 comments/other data, and never edits signing material. A template/profile mismatch means obtaining material for the expected ID, not reverting to the HarmonyOS template ID. G0 compares the actual AppScope value with the bound identity; CHECK-2 and signing preflight replay the same source facts. Unknown identity, changed source/configuration or incompatible naming remains blocked. The existing explicit `target_bundle_id` exception and historical evidence boundaries remain in force.


### 契约驱动自由实现（显式增量策略）

仅对已批准 `implementation_policy=contract-driven-v1` 页面采用[契约驱动转换](references/contract-driven-conversion.md)。正常dispatch读取冻结源预期，生成合法SDK实现及独立目标绑定；`contract-plan/run/assess` 经原持久派发链封存实际业务、构建或显式设备执行。`stage1_acceptance --kind next` 消费当前计划，允许真实实现/构建/验证继续；`execution_admission=ACTION_AVAILABLE` 不是门禁PASS。保留原G0/G1、全部FAIL/unknown、真实缺陷的修复动作及预算。原生recipe是可选实现参考，不强制模板字节或每Text独立组件；已知源样式、图标、布局和最终验收标准保持。宿主测试不证明UI接线，SDK小样不冒充App，局部设备运行不替代完整CHECK-3/5。
