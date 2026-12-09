# 源平台与证据协议

共用设计、生成、执行和 fixer 使用同一个 `SOURCE_CONTEXT`，由主线程运行 `scripts/source_context.py` 并保存原始 JSON。脚本需要 PyYAML。配置 `.migbot/config.json` 的 `ios` / `android`、显式 `--source-platform/--source-root` 及范围内 Feature 的锚点必须一致；不依赖 shell 中旧环境变量。缺少平台或混合平台是输入错误，不自动选择其中之一。双源项目先明确拆分迁移范围及对应配置，不混用证据。

原 `feature_inputs.py` 命令行入口也经同一平台解析器输出，避免旧调用继续把 iOS 导向 Android oracle；其 `resolve_features()` 函数仅供内部解析文件所有权路径，不能单独作为执行输入。

回执中的 `source_context.source_platform/source_root` 分别作为 `SOURCE_PLATFORM/SOURCE_ROOT`。主线程向每个阶段传递该回执及其准确 Feature 输入。既有 `ac_inputs.py` 仍负责提取全部稳定 AC；UI、生命周期及真实系统服务义务保留原范围，不因输入路由成功变成 UT 已通过。

## iOS 分支

- 读取 Feature 的 `ios_source_anchors`（frontmatter 或 YAML 段）；以 `primary_files` / `primary_file` 相对已确认 iOS 根目录定位。绝对锚点、`..`、解析后越界的符号链接拒绝；缺文件逐项返回 `source_gaps`，不通过取同名首个文件猜路径。
- `source_files` 给出实际路径与 SHA256，只证明文件身份。设计者仍须读取 Swift/ObjC 的真实函数、分支、调用链和已有源测试，记录 `path:line/符号`、输入输出、状态、异常及副作用。SwiftUI 视图里的业务逻辑也要核实，不能只读 Core 后推断页面接线。
- 无锚点时在已确认根目录搜索 Feature 类型/函数和调用方，保存发现依据；找不到时受影响行 `needs_review`。动态值须有实际运行或其他独立证据；静态分析不能冒充 iOS 运行回执。
- `oracle_file` 为空。不得调用 `android-oracle.sh`、派发 Android step0 collector、加载 `android-oracle-protocol.md` 来解析 Swift，或复用旧 Android oracle 产物。iOS 不设置 `ANDROID_SOURCE_ROOT`。
- 预期来源注明 `样本(iOS)` 或 `iOS:<path:line/符号>`，批准的平台差异另引决策。不能用目标 ArkTS 输出、自写 fixture 或 Spec 散文替代源行为。

## Android 分支

继续使用 `references/android-oracle-protocol.md` 与原 `references/agent-prompts/step0-oracle-agent.md`。仅给该 collector 传 `ANDROID_SOURCE_ROOT=SOURCE_ROOT`；`android_oracle_enabled` 表示输入适用且根可达，是否采集还受 `UT_ANDROID_ORACLE` 控制。`oracle_file` 仍是原 Android 独占路径。采集完成与预期来源回核要求不变。

显式执行 `scripts/android-oracle.sh` 才会使用对应平台的打包程序。导入 Python 启动模块时不查找或启动该程序。缺少平台对应程序时，显式命令报告缺件并退出 2。UT 测试收集与 iOS 分支均可继续运行。

## 共用交付字段与历史兼容

新设计/修复摘要使用 `SOURCE_EVIDENCE`、`source_refs`；函数对应使用 `source_function`、`statement_map[].source_ref`，并在证据中写 `source_platform` 与实际根目录。测试预期、强断言、生产接线、mock、独立 executor、文件所有权及实际运行要求不变。

历史 Android 记录的 `ANDROID_EVIDENCE/android_refs/android_function/android_ref` 不改写；消费时只能在确认 `SOURCE_PLATFORM=android` 且来源仍适用后映射到共用字段。iOS 不接受这些字段作为 Swift 证据；禁止给历史 Android 记录换平台名后继续使用。源码身份或行为发生变化须重新回核，静态证据复用不复用旧设备运行结论。
