---
name: i2h-verify
description: 第四步：验证 iOS→HarmonyOS 迁移产出，执行静态分析与 App 身份校验，并由用户选择视觉对齐、单元测试和行为验证，汇总所选范围内的真实结果。当用户说"验证迁移结果""跑一下验证"或在迁移上下文中说"验证""测试"时触发。不要用于生成迁移规格或执行迁移代码（分别用 i2h-spec、i2h-execute）。 支持 full、behavior 和 recheck 三种入口模式。
metadata:
  type: pipeline
  domain: migration
  tags:
  - pipeline
  - migration
  - verification
---
## 调用约定（原 Claude Code frontmatter 迁移）

- **参数格式**：`[full | behavior | recheck] [--signed-hap PATH --device ID --run RECEIPT ...]`
  - 从用户请求中读取参数和选项。

Read the requested mode and flags from the user request. With `full` or no mode, follow the full verification procedure below and pass any explicit CHECK selection.

For `behavior` or `recheck`, read the native UITest section of
`${CODEX_PLUGIN_ROOT:-.agents}/skills/i2h-verify/references/check5-behavior-verify.md`.
Use the current signed HAP and receipts from the authorized device. If the user
requests a device run, use the project's existing native runner and its approved
scenarios. For a recheck, require the first full runner receipt and the exact
scenarios to rerun. Report the missing input if the runner or receipt is unavailable.

Use the installed Python entry point for both modes:

```bash
python3 "${CODEX_PLUGIN_ROOT:-.agents}/skills/i2h-plan/scripts/acceptance_plan.py" behavior --help
```

Pass `--baseline` and repeat `--case` for a targeted recheck. Pass actual
`--run` receipts from oldest to newest. With a rebuilt HAP, pass the previous
full receipt only as `--baseline` and supply current-HAP evidence as `--run`.
Use the fresh `spec/verify/check5/behavior-summary.json` after exit 0 or 1.
An exit of 2 means an invalid or missing input. Keep the original scenario
and AC totals and report failures, unrun scenarios, and unverified criteria.
Keep these modes within functional Verify. Use the user's repair request
to determine whether product code may be edited.

---

# i2h-verify

CHECK-1 的工程顶层包含归档、构建证据或非生产源码时，先阅读[显式生产范围](references/production-scope.md)。使用工程自身配置完整定义模块及共享源范围，绑定当前配置/文件摘要；保持真实工程根，不放宽生产链接、输入失败或16条规则。

生成或修正原生runner时，先读[原生场景与到达证据](references/native-scenario-receipts.md)。
使用随包增量记录器绑定语义步骤与实际原树；批准的目标状态谓词由消费门禁重放。

Pipeline 第四步，负责基础检查与可选检查的编排和结果汇总。静态分析与 App 身份校验在主对话执行；用户选中的视觉、UT、行为验证委托对应 verifier。行为验证只报告，具体测试、源码修复、构建和设备执行按各 skill 契约完成。

## 开始前：选择可选检查项

开始任何 CHECK 前，先确定本次执行范围。CHECK-1/2 固定执行；CHECK-3/4/5 可任选、组合或全部不选。

完整流水线传入 `--full-acceptance` 时，已选 CHECK-1 至 CHECK-5，在报告中写入 `mode: full`，收尾按同一入口复核。以下选择交互适用于独立 Verify 或明确缩小范围的调用。

若用户已明确指定（如"只跑 UT""跑 3、4""全部执行"），直接采用该可选检查选择。否则先用多选交互询问，选项仅显示检查编号和名称，不追加括号说明：

> 本次要执行哪些可选检查？可多选：CHECK-3 视觉对齐、CHECK-4 单元测试、CHECK-5 行为验证。也可以回复"全部"或"都不选，仅做 CHECK-1/2"。

无多选工具时用普通文本提问，接受编号或名称组合。收到有效选择后再开始执行；未回复不默认全选。选择只决定执行哪些 CHECK，各 verifier 的修复模式仍按当前任务意图确定。

未选项记为 SKIP（用户未选择），不检查其前置条件、不启动其 verifier、不复用其旧报告。未选 CHECK-5 也不创建 run、不调用 adapter、不读取历史 check12/check5 目录。选择在本次修复和复检中保持不变；用户明确调整时再更新。

"只跑 UT"选 4，"行为验证 / Behavior Verify / 跑效果检查"选 5，"全部执行"选 3/4/5，固定 1/2 始终执行。全选不授权 CHECK-5 第二轮。只读任务选中 CHECK-5 时可使用原生 UITest 回执，无原生证据的范围记 DEFERRED。

## 启动检查 — 待办 findings

读取 `spec/.i2h/open-findings.json`：

| 情况 | 行动 |
|---|---|
| 有 `owner_stage: verify` 的条目 | 先处理这些 |
| 有上游 blocking findings | 🔴 拒绝开工 |

如果存在未解决的上游 blocking findings，停止并提示用户先解决这些问题。

## 输入与范围

- 确认鸿蒙工程根目录、待验证模块和用户指定范围；默认验证当前迁移产出。
- 仅为本次执行项从当前任务、工程记录或 `spec/baseline/` 定位所需的 iOS 源码根目录、页面清单、UI Spec 与功能 Spec，不要求额外的执行报告作为启动凭证。
- **迁移阶段放行项**：存在 `spec/gate-release/verify-focus.json`（i2h-spec `scripts/gate_ledger.py check` 产出）时，读其中每条（工具缺口 / 未达标放行 / 阶段不可判定）。把条目涉及的页面与流程并入已选 verifier 的验证范围（视觉 / 行为验证优先覆盖），在报告「迁移放行项核实」段逐条写结论：`已核实正常`（工具判错，实际行为正确）/ `确认缺陷`（转入失败与建议项）/ `未覆盖`（附原因与恢复条件）。未选设备类检查时整段记 `未覆盖`，不得写成通过。
- 某项输入、设备或 verifier 缺失时，记录该项受影响范围和恢复条件，继续其他可执行项。CHECK-3/4 的输入和设备要求见 [设备验证](references/device-verification.md)；CHECK-5 见 [行为验证](references/check5-behavior-verify.md)，设备/签名缺失不阻止其可行的源码工作。

## 五项检查

执行 CHECK-1/2，再按 CHECK-3 → CHECK-4 → CHECK-5 的相对顺序执行已选项；每项结束后立即读取实际产物并记录结论。

| 编号 | 检查项 | 执行方式 | 通过条件 |
|---|---|---|---|
| CHECK-1 | 静态分析 | 扫描并复核迁移代码中的类型、导入、SQL、动态执行和生命周期用法 | ERROR 为 0；WARN 附报告 |
| CHECK-2 | App 身份校验 | 检查应用配置、名称和图标资源 | FAIL 为 0；WARN 附报告 |
| CHECK-3 | 视觉对齐 | 双端截图对比（简化版实现）| 完成范围内实测且无未解决差异；纯 ALIGN 差异记建议项 |
| CHECK-4 | 单元测试 | `arkts-ut-verifier` | 全范围实际 GREEN，无未验证设计点 |
| CHECK-5 | 行为验证（可选） | 原生 UITest 与验收绑定 | 当前签名包的完整场景与 AC 都有通过证据；独立汇报 |

CHECK-1/2 的具体规则见 [静态分析与 App 身份](references/static-and-identity.md)。CHECK-3 的实现见 [设备验证](references/device-verification.md)。CHECK-4/5 的模式、产物和状态映射见 [设备验证](references/device-verification.md)。

## CHECK-1：静态分析

扫描本次范围内各模块的生产 `.ets` 文件，排除构建产物、缓存和第三方依赖。使用 `rg -n -g '*.ets'` 定位候选，再读取上下文确认；注释、字符串和普通同名标识符不作为违规。

完整 Verify 使用 [CHECK-1 调用器](references/static-and-identity.md) 将正式报告写入 `spec/verify/check1/check1_result.json`，并在 Verify 总报告单独记录 `static-analysis-sha256: <report_sha256>`。续跑会读取报告并重扫当前源码。

执行 **16 项检查**（6 项通用 + 10 项 iOS 特有）：

### 通用检查（6 项）

| 检查项 | 定位与复核方式 | 级别 |
|--------|---------------|------|
| `any` 类型 | 搜索 `\bany\b`，确认是否为类型用法 | ERROR |
| 旧 `@ohos.*` 导入 | 搜索 `@ohos\.`，确认 import 来源，列出迁移建议 | WARN |
| SQL 拼接 | 搜索 SQL 关键字与数据库执行调用，复核是否通过字符串拼接构造 SQL | ERROR |
| `as` 类型断言 | 搜索 `\bas\b`，确认断言用法 | WARN |
| `eval()` | 搜索 `\beval\s*\(`，确认动态执行调用 | ERROR |
| `aboutToAppear` 中获取路由参数 | 定位 `aboutToAppear` 方法，复核其中的 `pathInfo` 参数读取 | ERROR |

### iOS 特有检查（10 项）

详见 [iOS 特有检查规则](references/ios-specific-checks.md)：

| 检查项 | 定位与复核方式 | 级别 | 原因 |
|--------|---------------|------|------|
| 强制解包 `!` | 搜索 `\w+!\.` 或 `\w+!\s*$`，确认强制解包 | WARN | 可能导致运行时崩溃 |
| `@escaping` 闭包 | 搜索 `@escaping`，复核是否已正确转换 | WARN | Swift 闭包生命周期管理 |
| `weak`/`unowned` | 搜索 `\bweak\b` / `\bunowned\b`，ArkTS 不需要手动内存管理 | WARN | 迁移遗留 |
| `@objc` / `@objcMembers` | 搜索 `@objc`，Objective-C 互操作标记 | WARN | 迁移遗留 |
| `#available` / `@available` | 搜索 `available`，iOS 版本检查已无意义 | WARN | HarmonyOS 不适用 |
| `DispatchQueue` | 搜索 `DispatchQueue`，需改为 TaskPool/Worker | ERROR | 必须改为 ArkTS 并发 |
| `NotificationCenter` | 搜索 `NotificationCenter`，需改为 Emitter | WARN | 需改为鸿蒙通知机制 |
| `UserDefaults` | 搜索 `UserDefaults`，必须改为 Preferences | ERROR | 必须改为鸿蒙本地存储 |
| `UIKit` / `SwiftUI` 导入 | 搜索 `import UIKit` / `import SwiftUI` | ERROR | 迁移未完成 |
| Swift 字符串字素边界 | 检查用 `Array.from` 迁移 `String.count` / `prefix` 的代码，并复核 Unicode 字素簇行为 | WARN | 按码点计算可能拆开组合字符 |

每个有效命中记录文件、行号、规则和简短依据。ERROR 为 0 则 PASS；有 ERROR 则 FAIL。WARN 只附报告，不单独触发修复回环。没有找到应验证的源码时记录输入缺口，不能以零命中判 PASS。

## CHECK-2：App 身份校验

读取 iOS 源码的 `Info.plist` 和 HarmonyOS 的 `AppScope/app.json5`、模块配置及实际引用的字符串/图标资源；名称以 **init 锁定的 `.migbot/config.json` 的 `app_name`（即 ArkTS 应用显示名）** 为依据（名称修改权已锁定前移到 init；无 `.migbot/config.json` 或 `app_name` 为空时才回退项目已有 Spec 中的 App 名称）。

| 项目 | 检查规则 | 判定 | iOS 数据源 |
|------|---------|------|-----------|
| bundleName | 仍匹配 `com.example.*` | FAIL | 对比 iOS `CFBundleIdentifier` |
| vendor | 仍为 `example` | FAIL | - |
| versionName | 与 iOS `CFBundleShortVersionString` 不一致 | WARN | Info.plist |
| versionCode | 与 iOS `CFBundleVersion` 不一致 | WARN | Info.plist |
| app_name | 与锁定名称（无锁定时为 Spec 已明确记录的名称）不一致 | FAIL | iOS `CFBundleDisplayName` |
| 应用图标 | 实际声明的图标不存在或引用错误；分层图递归检查各层 | FAIL | 对比 iOS `Assets.xcassets/AppIcon.appiconset/` |
| 图标尺寸 | 对实际使用的 foreground/background PNG 检查大小，≤ 1 KB 时提示疑似默认图 | WARN | - |

**iOS 配置解析**：
- 使用 Python `plistlib`（标准库）解析 `Info.plist`（支持 XML 和 Binary 格式）
- 解析 `Assets.xcassets/AppIcon.appiconset/Contents.json` 获取图标信息
- 验证图标文件实际存在并检查尺寸

路径与资源名按当前工程解析，避免把示例文件名当作唯一合法配置。未记录预期 App 名称（无锁定值且 Spec 未记录）时注明未做名称一致性比较；无法读取必要配置或资源时记录相应缺口。

有明确 FAIL 则 CHECK-2 为 FAIL；仅因缺失输入无法完成必要判断时为 PARTIAL/DEFERRED；其余为 PASS，附 WARN 和不适用项说明。

可用 `scripts/check2_identity.py --ios-root <来源> --project-root <目标> --output <报告>` 执行来源与基础配置预检。它检查目标 `app.json5`、所选 entry 模块主 Ability 及其实际字符串／图标引用，不能仅凭 iOS 配置有效就通过。直接 PNG 图标有效时，不要求存在未引用的分层图文件。JSON5 使用可用的 Python json5 或 Node.js／DevEco JSON5 库解析，不执行配置；缺少必要解析能力记输入缺口。

完整 Verify 将 CHECK-2 原件写入 `spec/verify/check2_result.json`，总报告记录 `check2-identity-sha256: <SHA-256>`。续跑按 init／Spec 的来源根及已选配置重放原件，并对照已核验的宿主安装身份。

多个应用 target／图标集／entry 模块应显式选择；Xcode 变量应传入所选 target 已解析的值，不能把占位符作为实际身份。具体参数和验证范围见 [静态分析与 App 身份](references/static-and-identity.md)。本脚本的 `SOURCE_AND_BASE_CONFIGURATION_ONLY` PASS 不证明同一 HAP 的签名、设备安装身份或完整 CHECK-2 已通过，后续仍按身份预检与宿主回执核验。

## CHECK-3 视觉对齐

### 原始测量入口与正式视觉的边界

`check3_runner.py` 仅作本轮原始截图测量。使用 `--project-root`、`--ios-root`、`--output-dir`，可显式传入 `--hos-device`、`--ios-device`、`--ios-device-type simulator|physical`；显式目标需在线，禁止首个设备/HAP推断。调用者按既有项目保护流程准备前台，采集器不安装、启动、导航或重置应用。文件名不是页面到达证明。

每轮独立 check3-run-* 保留原件、退出码和日志；根 `check3-status.json` 机器可读区分 MEASURED/SKIP/DEFERRED/ERROR。任何旧报告、非零子退出、超时或不完整比较不能通过。进程组超时终止，默认300秒，可选1..1800秒。HDC宿主服务可能按SDK机制自启，标记 `host_hdc_service_may_autostart=true`；不允许安装/启动应用或业务状态写入，不停止共享服务。

测量完成时返回 `MEASURED`、`formal_visual_verified=false` 和 `recorded_state_arrival=false`。正式 CHECK-3 从当前批准范围逐态核对原图、原树、前台到达与同一签名包及设备。pHash 和 SSIM 用于诊断。

旧端到端脚本以 SKIP_CHECK3 控制：缺省/0启用，1明确跳过，空串/其它值ERROR。I2H_HOS_DEVICE、I2H_IOS_DEVICE、I2H_IOS_DEVICE_TYPE用于显式选择。CHECK-1/2非PASS或CHECK-3 ERROR时整轮非零；MEASURED/SKIP/DEFERRED的0只声明基础配置范围，不代表完整Verify。

分析已归档的 HarmonyOS 原生短片时，可运行下列只读命令复算设备录屏传输链与每帧时间戳。

```sh
python3 "${CODEX_PLUGIN_ROOT:-.agents}/skills/i2h-plan/scripts/native_screen_recording.py" \
  --evidence-root "$EVIDENCE_ROOT" --manifest recording.json --device "$APPROVED_DEVICE"
```

清单包含 `contract`（值为 `native-screen-recording-v1`）、`video` 和 `transcript`（各含证据根内的 `path`、`sha256`），以及 `command_range`（设备日志的起止索引，右端不含）。日志须保留 `device` 和原始 `commands`。本机需要 ffmpeg 或 imageio-ffmpeg。输出 `MEASURED` 后，用实际相邻帧间隔判断采样覆盖。正式 Verify 判据仍需核对当前批准范围、已验证安装、设置与前台状态和动效观测。

需要核对录屏前后的前台范围时，可同时提供 `foreground`。其中 `state` 是目标页面谓词，`before` 和 `after` 分别索引一份录屏前的原始树和连续的录屏后原始树。每条索引含 `layout`（`path` 与 `sha256`）、`capture_index` 和 `bundle`。这些原树与原生取证命令都须来自同一个已正常恢复的数据保护会话。若录屏结束后出现系统预览浮窗，保留期间的所有连续原树，直到同一个窗口、活动层与视口恢复。浮窗未消失、窗口切换、活动层改变或仅完成异常恢复时返回 `BLOCKED`。

使用 `scripts/visual_rubric.py --source <iOS manifest> --target <HarmonyOS manifest> --input <review.json> --output <report>` 生成 `RUBRIC_ONLY` 辅助评分。终端摘要和报告会标出 `formal_visual_verified=false`。0.95 是这项辅助评分的阈值。输入包含 Spec 配对报告的 `evidence` 和逐项复核的 `differences`。脚本重新读取双端清单和截图，缺少本轮匹配证据时得分为 `null`。`design_difference` 和 `config_difference` 仅在条目证据也与本次配对相符，且原因属于系统状态栏、系统导航栏、字体栅格、系统材质、安全区或原生滚动物理时才可豁免。缺控件、错状态、错路由、错误弹窗和交互失效保持为功能失败。

启用 `--require-bound-visual` 时，CHECK-3 使用 `stage1_acceptance.py --kind visual` 归档当前批准范围的比较报告。
从该次归档记录 `report_sha256`，在 Verify 报告中各写一行：
`visual-scope: <项目内范围路径>` 和 `visual-comparison-sha256: <report_sha256>`。
全部批准状态需要当前签名包的有效取证，并与 CHECK-5 的包摘要、目标设备一致。

同一签名包的全部批准状态评估完仍为 FAIL 时，可用 `--archive-failed-recheck` 保存独立回执。在 Verify 报告把 CHECK-3 写为 FAIL，并在上述两个绑定之外补写 `visual-failed-recheck-sha256: <归档目录名>`。状态入口会核对该归档的回执、范围、比较摘要及双端原件，保留逐态 FAIL。原视觉最新指针与返修预算继续按原有记录执行，CHECK-5 准入仍要求当前严格 PASS。

正式 Verify 要求当前批准的每一对证据通过外观、原生控件关系和必需视口检查。使用 `.migbot/bin/i2h run-pipeline --project-root . --status` 查看 `verification.visual_evidence.unpassed_pairs`，其中包含各态原件索引、几何容差和已复算的差异示例。必需义务继续按各自门禁核验。

从 `review-worklist` 的 `native_style_recipes` 读本对照涉及的实现 owner 与配方。用真实签名帧核对该状态出现的材质、控件表现和回退分支，配方中的动作通过现有原生场景取证。按组件族先验证实际覆盖的代表状态，并复用相同摘要的输入资料。

**实现方式**：在 i2h-verify 主对话中执行双端截图对比（不依赖 arkts-visual-verify）

### 设备可用性检测

在执行前自动检测双端设备：

```bash
# iOS 设备检测
# 1. 模拟器：xcrun simctl list devices | grep Booted
# 2. 真机：idevice_id -l（需要 libimobiledevice）

# HarmonyOS 设备检测
# hdc list targets
```

**检测结果处理**：
- 两端设备都可用 → 继续执行
- 任一端设备不可用 → 记 DEFERRED，生成说明文档，退出 CHECK-3

### 执行流程

1. **准备工作**：
   - 创建截图目录：`spec/verify/screenshots/{ios,harmonyos,comparison}/`
   - 读取页面列表（从 `spec/baseline/ui-manifest.md` 或配置）
   - 扩展验证范围（纳入 gate-release 迁移放行项）

2. **iOS 端截图**（Baseline）：
   - 模拟器：`xcrun simctl io <device> screenshot <file>`
   - 真机：`idevicescreenshot <file>`
   - 每个页面截图后验证文件存在

3. **HarmonyOS 端截图**：
   - 确保应用已安装：`hdc install <hap>`
   - 通过已批准的应用入口、真实标签和按钮到达目标状态。只在场景要求冷启动时使用 `aa force-stop/start`。深链沿实际产品入口验证。
   - 截图：`hdc shell snapshot_display -f /data/local/tmp/<page>.jpeg`
   - 传输：`hdc file recv /data/local/tmp/<page>.jpeg <local>.jpeg`
   - 检查原始输出及图像文件签名。部分设备拒绝 PNG 但仍返回退出码 0；出现 `error:` 时保留诊断，不继续传输、自动重试或把 JPEG 改名成 PNG。设备确实支持 PNG 时仍可使用 PNG。
   - 同时导出原生树，核对唯一前台窗口、原生route及该状态批准的可见/不可见控件谓词。单Ability多个语义页面共用route时，按状态控件区分。未到态保留失败证据，不以期望文件名或页面标签证明到达。

4. **图像诊断**
   - 使用 Python PIL + imagehash
   - 计算感知哈希（perceptual hash）
   - 汉明距离转换为相似度百分比
   - 感知哈希指标可辅助定位需要复查的原图区域。

5. **生成详细报告**：
   - 一次性生成完整报告：`spec/verify/ui-comparison.md`
   - 列明批准状态的逐态结果、原图和控件树索引、失败原因与修复证据。

### 状态判定

| 实际结果 | CHECK-3 状态 |
|---|---|
| 当前批准的全部配对已绑定同一签名包与设备，且通过正式重放 | PASS |
| 已确认某一批准配对未通过外观、关系或必需视口检查 | FAIL，记录具体差异 |
| 设备不可用或原件缺失、无效 | 保持未通过，记录阻塞或未验证原因 |

详细实现见 [设备验证](references/device-verification.md) 的 CHECK-3 章节。

## CHECK-4：单元测试

从当前已批准的 Feature 与 AC 范围核对逻辑设计。用原版 Swift/Objective-C 可执行路径、原生测试、源锚点和已批准平台差异确认预期。证据不足的义务留为待复核。目标测试使用 ArkTS Hypium，由签名测试 HAP 在授权设备上执行。XCTest 作为 iOS 源端证据。

使用安装在项目 `.agents/skills/arkts-ut-verifier/scripts/` 中的 Python 命令：

1. `feature_inputs.py --project-root <根目录>` 和 `ac_inputs.py --feature-file <主规格> --feature-id <ID>` 生成准确输入。
2. 对照实际测试注册清单运行 `generation_inventory.py --feature-inputs <清单> --registered-ids <ID数组>`。生成记录与注册 ID 分别取证。
3. 逐运行组执行 `hypium_results.py parse --log <原始日志> --expected-ids <该组注册ID数组>`。使用 `hypium_results.py metrics --input <指标输入>` 分别统计原始通过率、设计验证率、AC 完成率。
4. 已有签名包及原始回执可使用 `i2h-plan/scripts/acceptance_plan.py evaluate-hypium --draft <AC绑定> --run <回执> --signed-hap <应用HAP> --signed-test-hap <测试HAP> --device <ID>` 复核。原样记录包摘要、设备、原始日志及 AC 匹配。局部绑定只证明对应 AC。

`scripts/adapt_check4.py` 保留 XCTest 源文件统计和兼容参数输出。指定旧 `--generate-script` 参数会退出 `2`。CHECK-4 采用上述签名 Hypium 实跑与回执复核流程。

按实际结果更新 `spec/verify/ut/ut-report.md`。全范围实际 GREEN 且逻辑设计与必要接线均核验完成时记 PASS。实跑 RED 或 ERROR 记 FAIL。缺结果、未绑定、Ignore、未复测或前置受阻记 PARTIAL 或 DEFERRED，并保留已实跑的失败。命令参数错误保留退出码与诊断。详见 [统计合同](../arkts-ut-verifier/references/result-statistics.md)。

选择完整严格验收时，按 [CHECK-4 回执](references/device-verification.md#check-4-回执) 保存各组原始证据并将清单摘要写入 `verify-report.md`。`pipeline_resume.py --strict --require-visual-and-ut` 重放签名测试、注册范围及设计指标，再确认 CHECK-4 的 PASS。

## CHECK-5：行为验证

**原生 UITest 路径**：当前签名包有实际设备回执时，按
[行为验证](references/check5-behavior-verify.md) 执行 `acceptance_plan.py behavior`。
将原生场景、直接证据数、未绑定与未验证的 AC 写入 CHECK-5 报告，按实际覆盖判断状态。
原生汇总 `PASS`、`FAIL` 原样记录，`INCOMPLETE` 记 `PARTIAL`。输入错误记 `ERROR`。
原生 CHECK-5 通过时，在完整验证报告中单独写一行
`behavior-summary-sha256: <report_sha256>`，摘要取本次行为命令 stdout。
严格续跑会重新读取该回执、已批准 Plan、签名 HAP 和原始控件树。
明确要求首轮功能验证或局部复检时，使用 `$i2h-verify behavior` 或 `$i2h-verify recheck`
及其独立报告。只读验证可使用该原生路径。

**通用 Android Oracle 路径**：iOS 适配尚未完成，缺原生 runner 的范围保持 DEFERRED。

**执行条件**（如未来支持）：
- 调用 `$arkts-behavior-verify`
- 传入：`ios_root`、`arkts_root`、`out`、`max_agents`、`ios_device_type`
- 默认 `repair_mode=single-round`
- 明确授权才执行 `--full-repair` 第二轮

**状态映射**（参考）：
- WARN：已修改并安装，但正确性未验证
- DEFERRED：前置不满足（当前 iOS 不支持）
- ERROR：构建/安装/流程失败

**范围与准入**
- 完整流水线用 `scripts/runtime_admission.py run-check5 --project-root . --device <id>` 启动已配置的受保护 runner。它先重放当前同包同设备的严格视觉 PASS、真实驱动探针和目标短路径。任一缺口时保持阻断。既有合格归档直接用于 CHECK-3。完整流水线要求 CHECK-1 至 CHECK-5 全部 PASS。
- 单独运行 Verify 时，基础及已选视觉/UT 子结论单独计算，CHECK-5 单列结果。
- 不触发 `failure-loop.md` 的 i2h-execute 回环
- 不决定 `ui-manifest.md` 的 `verified` 回写
- 源码修复后需复检 CHECK-1/2 及已选 CHECK-3/4

详细见 [行为验证](references/check5-behavior-verify.md)。

## 执行与修复

1. 执行 CHECK-1/2，记录文件位置、复核依据与问题级别。
2. 将工程路径、验证范围和当前任务的修复约束传给已选 verifier。UT 默认 `verify_fix`，仅验证时使用 `verify_only`。
3. 按 CHECK-3 → CHECK-4 → CHECK-5 的相对顺序串行执行已选项；设备交接前确认前一 verifier 真实退出并释放设备，静默 5 秒。CHECK-5 按 [行为验证](references/check5-behavior-verify.md) 只联合调用一次，默认 single-round；未选项保持 SKIP，全部不选则汇总基础检查。
4. 每段结束后读取本次报告、当前轮摘要和必要证据，保留原始状态。verifier 的内部修复由其自身调度，i2h-verify 不另派同类 fixer，也不重置内部轮数。
5. 仍需由执行阶段处理的失败按 [失败处理](references/failure-loop.md) 回到 `i2h-execute`；CHECK-5 状态不触发该回环。包括 CHECK-5 在内的源码修复结束后，复检 CHECK-1、受影响的 CHECK-2 及已选 CHECK-3/4；未复测的受影响设备项记 PARTIAL，已确认失败保留。
6. 汇总到 `spec/verify-report.md`，使用 [报告模板](references/verify-report-template.md)。

需要定位修复或复查范围时，可用[分诊脚本](scripts/README.md#影响分诊)读取本轮 CHECK-3 的比较报告或 CHECK-5 的行为汇总。传入对应的视觉范围或验收 Plan 后，脚本按绑定的实现单元、条款及场景关联，保留各项原始验收状态。
已有正式 CHECK-3 归档时，向分诊脚本传该归档的 `receipt.json`，先读 `visual_recheck.actions` 和 `repair_candidates`，再按对应 `visual_issues` 定位原件。出现未决锚点时，按各条证据决定是否由应用侧处理。待取证或关系报告失效时先处理 `review-worklist` 的 `next_action`。当前外观回执可复用时优先复算关系。

获准修复时，按既有 [失败处理](references/failure-loop.md) 将有证据的修改交给受影响实现单元。应用源码有变化时先归档当前 G1，由宿主重新构建、签名并安装，核对新包后重采同一批准分母内的全部状态。仅修工具时仍可用同一安装的原件重算。判图工作只派有新输入或有待复核差异的比较，设备采集由同一宿主串行执行。保留每轮结果以及有效原件，依现有视觉轮次和阶段预算决定继续、暂停或报告阻塞。

用 `stage1_acceptance.py --kind visual` 归档当轮比较，接着通过正式编排入口验证新摘要。只有复算得到 PASS 才关闭该检查。无证据变化时读取现有分诊和续跑状态，避免重派模型。如果更换签名包或设备，单测及行为验收沿用各自的同包重验规则。

首轮 Verify 可运行 `python3 .agents/skills/i2h-plan/scripts/acceptance_plan.py --project-root . preflight`，只读核对当前审批范围、断言绑定及可验证的运行证据。可用参数见 [验收计划预检](../i2h-plan/references/acceptance-plan.md)。

若宿主已发布 `spec/verify/host-installation.json`，先用 `python3 .agents/skills/i2h-execute/scripts/host_build_checkpoint.py --project-root . --check-installation` 只读复核。使用该 HAP 和设备继续原有视觉、单测与行为验收。报告写完后运行 `python3 .agents/skills/i2h-execute/scripts/host_build_checkpoint.py --project-root . --bind-verify-report spec/verify-report.md`，由工具复验并填入宿主摘要。已绑定其他安装时，应根据当前原始证据重新生成报告。规约、签名身份或设备用例未获证据时按实际状态记录。宿主构建与安装的命令见 [宿主编译检查点](../i2h-execute/references/build-loop.md#宿主编译检查点)。

构建、签名和安装由所选 verifier 按自身契约处理；构建或运行失败按实际结果记录，不新增独立编译检查。后续修复改变已测代码或配置时，复检受影响项；未复检的旧结果注明未覆盖当前改动。

## 结果判定

| 单项状态 | 含义 |
|---|---|
| PASS | 约定范围内验证完成且通过；非阻塞 WARN 可随附 |
| FAIL | 已确认检查失败或验证执行失败，注明产品、测试或环境原因 |
| PARTIAL | 已执行一部分，但仍有未验证、待复核或未覆盖当前改动的范围 |
| DEFERRED | 因输入、设备或 skill 等前置缺失而未执行，注明恢复条件 |
| SKIP | 用户未选择的 CHECK-3/4/5，不参与本次结论计算 |
| FAIL-visual | CHECK-3 仅有 ALIGN 纯视觉差异，作为建议项 |
| FAIL-functional | CHECK-3 存在功能性问题 |
| WARN / ERROR | CHECK-5 的未验证修复、流程或结果错误。完整运行仍须取得实际 PASS |

完整流水线由 `pipeline_resume.py --full-acceptance` 重放并验证五项。所有检查实际 PASS 后才可进入 Retrospect。以下规则用于基础及已选视觉/UT 子结论。

- 存在 FAIL 或 FAIL-functional → **FAIL**
- 没有上述失败，但存在 PARTIAL 或 DEFERRED → **PARTIAL**，明确尚未验证的范围
- 其余情况 → **PASS**；存在 WARN 或 FAIL-visual 时标注"通过，附建议项"

报告写明执行范围、逐项真实回执和未验证证据。CHECK-5 单列行为验证结果。局部点击通过只能证明相关动作，完整结果按批准场景和 AC 汇总。

## 收尾：本地报告与阶段记录

产出 `spec/verify-report.md` 后，执行本地统计与阶段记录：

```bash
.migbot/bin/i2h count-lines
.migbot/bin/i2h mark-stage i2h-verify
```

这两个命令分别写入本地代码行统计和阶段事件。完整验收按 `pipeline_resume.py --full-acceptance` 的 Verify 回放和 Retrospect 结果判断。使用 `pipeline_resume.py --timing-report` 回放当前计时任务。

---

## 参考文件

| 文件 | 用途 |
|---|---|
| [静态分析与 App 身份](references/static-and-identity.md) | CHECK-1/2 执行规则（含 iOS 特有检查）|
| [iOS 特有检查规则](references/ios-specific-checks.md) | iOS 特有的 9 项静态分析规则详解 |
| [设备验证](references/device-verification.md) | CHECK-3 简化版实现 + CHECK-4 调用 |
| [行为验证](references/check5-behavior-verify.md) | CHECK-5 执行契约、状态映射与完整运行准入 |
| [失败处理](references/failure-loop.md) | 外层修复范围、退出条件和复检 |
| [报告模板](references/verify-report-template.md) | 五项结果与证据汇总 |

---

**版本**: v2.0  
**最后更新**: 2024-11-03  

**状态**: ✅ iOS 完整适配版本


