# 受保护的系统外观证据

在 schema 3 验收计划的 `native_host` 中使用 `protected-native-system-appearance-v1`。每条绑定保留对应条款摘要 `criterion_sha256`、共享采集记录引用 `flow` 和该条款的 `claim`。文件引用统一含 `path` 和 `sha256`。

采集记录保留原始设备回执、关闭的保护记录、签名包安装交接、应用主 Ability、系统设置和应用原始布局、原始截图及连续 HDC 操作索引。当前支持华为系统设置中的全天深色开关和五档字号滑块。采集方负责在正常结束和异常退出时恢复设置。重放只读，核对保护恢复、签名包、设备、前台窗口、实际点击目标、布局及截图传输。

- `timeline` 按 HDC 顺序记录事件。各项含 `name`、`kind` 和 `index`。布局附 `file` 和 `bundle`，截图附 `file` 和紧邻的 `layout` 名称。字号点击额外记录整数 `step`。
- 允许的操作是 `launch-app`、`launch-settings`、`settings-back`、`open-display`、`open-dark`、`open-font`、`theme`、`font`、`app-open` 和 `app-close`。应用两项导航对应 `app_navigation` 的 `open`、`close` 两个可见控件选择器。
- `claim.system_transitions` 依次提供修改、恢复的三元组。每组为设置页修改前布局、实际点击、修改后布局的事件名。 `app_frames` 提供修改前、修改后、恢复后三份同页布局的名称，每份都要绑定原始截图。
- `theme` 条款记录 `colors.light` 和 `colors.dark` 两个根背景色，以及 `follow_system` 的应用跟随系统选择器和两份对应观察布局。重放核对系统开关往返、定时关闭和对应的全屏应用背景。
- `font` 条款列出 `labels` 文本选择器及 `review` 文件。评审使用上述三份原始截图，记录 `decision: READABLE`、实际阅看的 `labels` 和 `frames` 文件引用。重放校验签名包随系统字号、所列文本完整可见且尺寸增加和恢复。

证据覆盖明确列出的页面及标签。通用 iOS 与鸿蒙 UI 单元视觉验收继续使用原门禁。
