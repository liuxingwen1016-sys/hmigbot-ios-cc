# 静态分析与 App 身份校验

## CHECK-1：静态分析

工程顶层含归档或证据时，可启用[显式生产范围合同](production-scope.md)：完整读取配置模块与本地生产依赖，同时保持真实工程根、源码集合/配置摘要和正式重放。标准合同 `.migbot/verify-production-scope.json` 存在时正常入口自动消费；无合同继续旧协议。不要用模块子目录替代 `--project-root`，也不要整体忽略 `spec`。

扫描本次范围内各模块的生产 `.ets` 文件，排除构建产物、缓存和第三方依赖。使用 `rg -n -g '*.ets'` 定位候选，再读取上下文确认；注释、字符串和普通同名标识符不作为违规。

### 通用检查（6 项）

| 检查项 | 定位与复核方式 | 级别 | 说明 |
|--------|---------------|------|------|
| `any` 类型 | 搜索 `\bany\b`，确认是否为类型用法 | ERROR | ArkTS 强类型要求，不允许使用 any |
| 旧 `@ohos.*` 导入 | 搜索 `@ohos\.`，确认 import 来源，列出迁移建议 | WARN | API 版本迁移建议 |
| SQL 拼接 | 搜索 SQL 关键字与数据库执行调用，复核是否通过字符串拼接构造 SQL | ERROR | SQL 注入风险 |
| `as` 类型断言 | 搜索 `\bas\b`，确认断言用法 | WARN | 类型安全警告 |
| `eval()` | 搜索 `\beval\s*\(`，确认动态执行调用 | ERROR | 动态执行风险 |
| `aboutToAppear` 中获取路由参数 | 定位 `aboutToAppear` 方法，复核其中的 `pathInfo` 参数读取 | ERROR | 生命周期错误用法 |

### iOS 特有检查（10 项）

详见 [iOS 特有检查规则](ios-specific-checks.md)。

| 检查项 | 定位与复核方式 | 级别 | iOS 上下文 |
|--------|---------------|------|-----------|
| 强制解包 `!` | 搜索 `\w+!\.` 或 `\w+!\s*$`，确认强制解包 | WARN | Swift 可选值强制解包，可能导致运行时崩溃 |
| `@escaping` 闭包 | 搜索 `@escaping`，复核是否已正确转换 | WARN | Swift 闭包逃逸标记，ArkTS 不需要 |
| `weak`/`unowned` | 搜索 `\bweak\b` / `\bunowned\b`，确认是否为内存管理关键字 | WARN | Swift 内存管理，ArkTS 自动管理 |
| `@objc` / `@objcMembers` | 搜索 `@objc`，确认是否为 Objective-C 互操作标记 | WARN | Swift 与 OC 互操作，迁移遗留 |
| `#available` / `@available` | 搜索 `available`，确认是否为版本检查 | WARN | iOS 版本检查，HarmonyOS 不适用 |
| `DispatchQueue` | 搜索 `DispatchQueue`，确认是否为 GCD 调度 | ERROR | 必须改为 ArkTS 并发（TaskPool/Worker）|
| `NotificationCenter` | 搜索 `NotificationCenter`，确认是否为通知中心 | WARN | 需改为 Emitter 事件机制 |
| `UserDefaults` | 搜索 `UserDefaults`，确认是否为本地存储 | ERROR | 必须改为 Preferences |
| `UIKit` / `SwiftUI` 导入 | 搜索 `import UIKit` / `import SwiftUI`，确认导入语句 | ERROR | iOS UI 框架，迁移未完成 |
| Swift 字符串字素边界 | 核对通过 `Array.from` 实现的 Swift `String.count` / `prefix` 迁移 | WARN | Unicode 码点与字素簇的计数和切分可能不同 |

### 执行方式

对每项检查：

1. **定位候选**：使用 `rg -n -g '*.ets'` 搜索关键字
2. **读取上下文**：读取匹配行前后 3-5 行，确认实际用法
3. **排除误报**：
   - 注释中的匹配 → 不计
   - 字符串中的匹配 → 不计（除非是 import 语句）
   - 普通标识符同名 → 复核后确认
4. **记录违规**：记录文件路径、行号、规则名称、简短依据

### 输出格式

每个有效命中记录：

```
{
  "file": "entry/src/main/ets/pages/HomeView.ets",
  "line": 42,
  "rule": "IOS.FORCE_UNWRAP",
  "level": "WARN",
  "snippet": "let name = user!.name",
  "reason": "使用强制解包 !，可能导致运行时崩溃"
}
```

### 判定规则

- **ERROR 为 0** → CHECK-1 **PASS**
- **有 ERROR** → CHECK-1 **FAIL**
- **仅有 WARN** → CHECK-1 **PASS**，附 WARN 报告

WARN 只附报告，不单独触发修复回环。没有找到应验证的源码时记录输入缺口，不能以零命中判 PASS。

### 扫描器和调用器的输入合同

`ios_static_analyzer.py` 建立一次 `.ets` 候选清单供全部 16 条规则使用，排除 `oh_modules`、`node_modules`、`build`、`.hvigor`、版本控制和工具配置／缓存目录（含 `.migbot`），以及各模块 `src/test`、`src/ohosTest`。项目根下的 `spec/execution/dispatch` 是迁移派发的历史产物，也排除；不扩大为忽略所有名为 spec 的目录。普通多模块、平铺源码和名称仅包含保留词的目录仍扫描。清单及摘要写入 `source_scope`；它是按目录约定枚举的候选集合，不代表已解析构建图。若工程用保留目录存放生产码，需要人工明确该布局的有效源码范围，不能声称默认扫描覆盖这些目录。

非排除位置的源码符号链接、空输入、读／遍历失败、非法 UTF-8、扫描期间集合或字节变化，以及 rg 异常、超时、损坏输出，都记为 `BLOCKED` 并产生 `INPUT.*` 的 ERROR。未执行规则记 `NOT_RUN`，不能显示零违规通过。退出码为 0（完整、无 ERROR）、1（完整、有生产 ERROR）、2（输入、执行或输出失败）。原 16 条规则及 WARN 级别保持。

需要机器读取时明确使用 `--json`：

```bash
python3 scripts/ios_static_analyzer.py "$HOS_ROOT" --json --output check1.json
python3 scripts/check1_runner.py --project-root "$HOS_ROOT" --output-dir "$HOS_ROOT/spec/verify/check1"
```

调用器为每次执行保留独立报告、日志和退出码，将旧固定报告移入该次目录保存，仅在本轮 JSON 通过根目录、规则集合、诊断数量和进程退出码一致性校验后发布 `check1_result.json`。无报告或矛盾报告记 ERROR，不复用旧 PASS。`e2e_verify.sh` 使用此调用器，不能以日志过滤管道的退出码判定检查器通过。该旧脚本其它检查仍有自己的验证边界，不因 CHECK-1 修复而认定完整 Verify 通过。

完整 Verify 从 `spec/verify/check1/check1_result.json` 核验 CHECK-1 的 PASS，并将调用器的 `report_sha256` 写为报告中的 `static-analysis-sha256: <SHA-256>`。续跑只读重扫，以当前文件清单、摘要和全部诊断与存档核对。规范路径缺失才读取旧路径 `spec/verify/check1_result.json`。未写摘要的历史报告仍需通过同一重扫。归档无效、重扫失败或超时均记为 `UNVERIFIED`。

---

## CHECK-2：App 身份校验

读取 iOS 源码的 `Info.plist` 和 HarmonyOS 的 `AppScope/app.json5`、模块配置及实际引用的字符串/图标资源；名称以 **init 锁定的 `.migbot/config.json` 的 `app_name`（即 ArkTS 应用显示名）** 为依据（名称修改权已锁定前移到 init；无 `.migbot/config.json` 或 `app_name` 为空时才回退项目已有 Spec 中的 App 名称）。

在初始化时明确批准不同的鸿蒙包名时，以已确认的 `.migbot/config.json` 中的 `target_bundle_id` 为目标身份，同时保留原 iOS 包名。复验身份预检，并核对同一 HAP 的签名、包名和安装回执。应用配置、签名描述和设备回读均须匹配所选鸿蒙身份。

在当前目标工程运行 `i2h-execute/scripts/identity_signing_preflight.py --project-root . --source-root <iOS工程> --output-json spec/verify/identity-signing-preflight.json`。Xcode 源包含变量或多个包名时，同时传入 `--source-bundle-id` 和选定应用 target 解析后的实际值。无明确覆盖时，复验以该源包名为准。

### 检查项

| 项目 | 检查规则 | 判定 | iOS 数据源 | HarmonyOS 数据源 |
|------|---------|------|-----------|----------------|
| bundleName | 仍匹配 `com.example.*` | FAIL | `CFBundleIdentifier` | `app.json5` bundleName |
| 包身份一致性 | 已确认的鸿蒙包名或默认源包名，与应用配置、签名描述或当前安装回读不一致 | FAIL | 解析后的 `CFBundleIdentifier` | `target_bundle_id`、预检及同一 HAP 的宿主回执 |
| vendor | 仍为 `example` | FAIL | - | `app.json5` vendor |
| versionName | 与 iOS 版本不一致 | WARN | `CFBundleShortVersionString` | `app.json5` versionName |
| versionCode | 与 iOS 版本号不一致 | WARN | `CFBundleVersion` | `app.json5` versionCode |
| app_name | 与锁定名称不一致 | FAIL | `CFBundleDisplayName` | string.json label |
| 应用图标 | 实际声明的图标或分层引用不存在／错误 | FAIL | `Assets.xcassets/AppIcon` | App／主 Ability 的实际 icon 引用 |
| 图标尺寸 | 前景/背景图 ≤ 1 KB | WARN | - | PNG 文件大小 |

### 自动基础配置预检

```bash
python3 scripts/check2_identity.py --ios-root "$IOS_ROOT" \
  --project-root "$HOS_ROOT" --output "$HOS_ROOT/spec/verify/check2_result.json"
```

目标 app 与所选 entry 模块主 Ability 的实际 label/icon 都要解析。模块资源优先于 AppScope 回退资源，不能用孤立的正确图标掩盖实际错误引用，也不要求直接 PNG 图标额外引用分层图。分层图依据实际 foreground/background 引用递归校验并拒绝环；实际 PNG ≤ 1 KB 附 WARN，不单独阻断。

缺少必要来源或目标配置记 PARTIAL；明确模板包名、example vendor、未经确认的目标覆盖、身份／锁定名称不匹配、实际资源引用错误记 FAIL。版本不一致仅 WARN。未记录锁定或 Spec 预期名称时注明未比较，不擅自用另一来源补写名称。报告记录读取文件摘要，并在结束前复核输入变化。

有多个应用 target 时用 `--source-plist` 选择相对来源根的主 Info.plist；必要时用 `--source-icon-set` 选 AppIcon.appiconset、`--module-root` 选相对鸿蒙根的 entry 模块。Xcode 变量通过 `--source-bundle-id`、`--source-version`、`--source-build` 传入所选 target 的解析值；这些值不能覆盖矛盾的源字面值。无 init 锁定名称时可用 `--expected-app-name` 传入已在 Spec 明确的名称，它不能覆盖 init 锁定值。

完整 Verify 从 init 或 Spec 清单确定 iOS 来源根，两个路径同时存在时必须一致。重放归档中的选择、已解析变量、文件摘要和诊断，并对照已核验宿主回执的包名与版本。历史路径 `spec/verify/check2-result.json` 仅在规范路径缺失时使用。旧总报告可以不含摘要行，仍需重放；新总报告记录 `check2-identity-sha256: <SHA-256>`。Xcode 解析值沿用本次人工选择，自动回放核对已读原件与字面值。

CLI 退出码为 0（该预检范围 PASS）、1（FAIL）、2（PARTIAL／报告输出失败）。配置是严格 JSON 时直接解析；JSON5 使用 Python json5 或当前可用 Node.js／DevEco JSON5 库，缺解析器时非通过，不使用 eval 或删注释的正则猜测配置。输出不得覆盖已读取的输入，已有报告另存保留。

旧 `e2e_verify.sh` 已接入该工具，支持对应的 `I2H_SOURCE_PLIST`、`I2H_SOURCE_BUNDLE_ID`、`I2H_SOURCE_VERSION`、`I2H_SOURCE_BUILD`、`I2H_SOURCE_ICON_SET`、`I2H_ENTRY_MODULE`、`I2H_EXPECTED_APP_NAME` 环境参数。其 CHECK-2 与整体返回码只表示来源和基础配置预检，摘要明确记录范围。报告中的 `signed_HAP_or_device_identity_verified=false` 表示该脚本未执行相应验证，不是等待反复运行变 true 的循环；签名、同一 HAP 与设备回读仍按本节前述独立路径核验。

### 实现入口与历史示例清理

以已交付的 `check2_identity.py` 为基础配置预检入口。它使用 plistlib 读取 XML／Binary Info.plist，显式处理多 target 与 Xcode 变量，解析所选模块主 Ability 的实际 label/icon，并记录被读取文件的摘要。不要复制历史示例中“删注释后 json.loads”、只读 module.label、固定 layered-image.json 文件名，或无锁定名称就擅自回退 iOS 显示名的旧逻辑；这些冲突示例已从当前参考中移除，原件保存在适配过程目录。

`ios_config_parser.py` 可继续用于单独查看 iOS 配置，但它自身不读取鸿蒙目标，不能替代目标身份预检。签名、HAP 和设备回读继续由前述独立入口及真实回执证明。

### 判定规则

- 结合预检与当前 HAP 回执判定包身份一致性。明确不一致记录 FAIL。源包名、签名或当前安装回读缺失时记录 PARTIAL 或 DEFERRED。
- **有明确 FAIL** → CHECK-2 **FAIL**
- **仅因缺失输入无法完成必要判断** → CHECK-2 **PARTIAL/DEFERRED**
- **其余** → CHECK-2 **PASS**，附 WARN 和不适用项说明

路径与资源名按当前工程解析，避免把示例文件名当作唯一合法配置。未记录预期 App 名称（无锁定值且 Spec 未记录）时注明未做名称一致性比较；无法读取必要配置或资源时记录相应缺口。

---

## 已交付的实现脚本

| 脚本 | 作用与范围 |
| --- | --- |
| `scripts/ios_static_analyzer.py` | 16 项静态规则及输入完整性诊断 |
| `scripts/check1_runner.py` | 本次结构化静态报告和退出码消费 |
| `scripts/check2_identity.py` | 来源与鸿蒙基础身份配置预检 |
| `scripts/ios_config_parser.py` | 单独查看 iOS Info.plist／Assets，不是完整目标身份检查 |
| `i2h-execute/scripts/identity_signing_preflight.py` | 来源、已确认目标与签名描述包名的独立绑定预检 |

`IOS.SWIFT_STRING_BOUNDARY` 提示显式 `string` 参数的辅助函数用 `Array.from` 计数或截断。
按函数位置回查 Swift 的 `String.count` 或 `prefix`，再核对计数器、校验和截断的共同入口。
该静态提示不代替实际的上限和上限加一用例。若源契约明确用码点，则保持原实现并记录依据。

---

**版本**: v1.0  
**创建时间**: 2024-11-03  

