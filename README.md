# iOS → HarmonyOS Codex 全能力纯净安装包

这是完整工具分发，包含 119 个技能、13 个代理和 8 个命令入口，保留完整转换流程、原生 UI 对齐及已合入的兼容修复。完整目录见 [CAPABILITIES.md](CAPABILITIES.md)。

## 为新应用开始转换

macOS 需要 Python 3.10+、Codex，以及迁移阶段实际用到的 Xcode、DevEco Studio、SDK 和模拟器或真机。工具链、签名及系统权限由使用方配置。

解压后进入本目录，安装到新的鸿蒙工程；iOS 路径使用本次应用的源码路径。

```sh
./install-codex.sh --project /绝对路径/新的鸿蒙工程 --ios /绝对路径/iOS源码
```

在 Codex 打开该工程并调用 `$i2h-init`，完成当前工程路径和必要身份的确认，再使用 `$i2h-run`。人工审批、部分功能增量开发与断点续跑遵循当前计划。无人值守按现有 macOS/POSIX 运行范围使用，Windows 安装入口不代表无人值守编排已验证。

## 完整转换流程

| 阶段 | 保留的能力 |
| --- | --- |
| Init | 本次工程配置、源码与工具链探测、迁移范围确认 |
| Spec | Swift/Objective-C/UIKit/SwiftUI 分析，组件、状态、交互、资源及原生样式规格 |
| Plan | UI/业务计划、依赖与 owner、人工审批、部分功能批准与增量交付 |
| Execute | ArkTS/ArkUI 代码与资源转换，导航、状态、数据及平台能力，组件源码对齐、派发、G0/G1 |
| Build | 本地编译、构建诊断及签名/安装交接 |
| Verify | CHECK-1～5、原生 UT/UITest、同包同态证据、视觉与行为验证、失败归因与恢复 |
| Retrospect | 转换报告、真实用量与耗时、证据绑定及复盘 |

上述阶段的全部既有技能、代理、映射、运行脚本、共享实现、生成模板与必要平台二进制均保留。原图标原尺寸、4.0 pt、原生控件专项和项目审批继续按工具合同执行。功能保留不表示所有平台变体、第三方能力或新应用的验收已经通过；缺失环境、源证据及未实现项会按实际状态报告。

需要先按完整已核对源码转换、运行证据稍后补齐时，可使用[显式源码就绪交接](codex/skills/i2h-spec/references/source-authoritative-handoff.md)。它要求当前项目的明确授权和完整来源绑定，交接状态为 `SOURCE_READY_RUNTIME_PENDING`，保留全部 unknown、失败与待验项。默认 strict 和最终 CHECK-1～5 不变，源码就绪不能作为运行验收通过。

## 替换组件与净转换时长

Spec 识别替换需求时给出 2–3 个有依据的方案，取得开发者明确选择后继续，等待期间退出 worker。已有同应用明确选择可复用，不重复询问；无人值守不自动取推荐项。天气内置 WeatherKit REST、和风天气、心知天气候选，具体条件按项目核对。正式入口为 `.migbot/bin/i2h component-choice`，完整流程见[选型合同](codex/skills/i2h-spec/references/component-selection.md)。新报告用 `conversion_seconds` 单列扣除人工等待的转换时间，并保留原始墙钟和 `developer_wait_seconds`。

## 外发范围

已剔除维护者回归测试、静态测试项目和 golden 结果、开发脚本、维护变更报告与缓存。没有旧应用的源码、HAP、截图、Spec/Plan/Verify 回执、运行账本或账号配置。场景编写示例、正式 UT/UITest 生成模板、物理安装身份自检与工具运行依赖属于工具能力，完整保留。包不携带已批准的旧项目范围，需要对新应用重新确认。

`codex/` 是完整分发，`install-codex.sh` 与 `codex-adapter/scripts/install.py` 是独立安装器，`migbot/scripts/lib/` 仅含安装器运行时校验依赖。全流程用法见 [运行指南](docs/i2h-run-guide.md)。

## 完整性校验

```sh
shasum -a 256 -c SHA256SUMS
```

生产文件与已验证生成候选逐字节一致。工具打包、安装与新工程入口验证不能代替新应用的实际转换验收。
