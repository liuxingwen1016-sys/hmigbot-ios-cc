# 受保护应用转换证据

适用于和主验收使用同一签名包及设备、单独执行的应用 UI 点击。编制带 `planned_cases` 的 schema 3 Plan 草稿，在对应 AC 添加 `{requirement_id, native_host: {path, sha256}}`。`path` 位于 `spec/execution/`，摘要固定补测证据与其适用条款。批准的主场景和 Hypium 仍由各自回执覆盖。

证据合同为 `protected-native-app-transition-v1`。填写 `criterion_sha256` 以及同目录的 `transcript`、`host_handoff`、`catalog` 文件引用，引用采用 `{path, sha256}`。会话转录含实际 HDC 指令和保护结果，同目录保存 `closed-host-active.json`。Handoff 引用受签名校验的构建和实际安装。`install_index` 是转录中实际安装的零基位置。`launch` 的 `command_index` 和 `ability` 指向常规应用启动。除退出码外，重放读取 `aa start` 的完整回执并核对启动成功。已有权限是条款前提时，`granted_permission` 用 `{command_index, name}` 引用在安装后、启动前对本包权限的实际查询。

按实际顺序在 `frames` 声明观测名称、原生 `layout`、`capture_index` 和 `state`。`state` 采用原生状态谓词的 `bundle`、`page_path`、`present` 和 `absent`，允许用 `within` 约束子树。处于活动顶层且铺满应用窗口的模态状态可用 `full_window: true`。转录必须含对应的 dump、收取和精确路径清理。临时回执经归档后，`catalog` 的 `observations` 以 `layout`、`transfer_index` 关联原接收位置与实际归档摘要。

同一帧既要检查整页提示，又要核对带子标签的控件时，在 `state` 中追加 [`descendants`](../../i2h-verify/references/native-scenario-receipts.md#原生页面状态观察)。例如以 `enabled: false`、`clickable: false` 匹配按钮，再在该按钮下匹配文本标签。两个结果同时来自该帧的活动原生层。

`taps` 按执行顺序包含 `before`、`after` 与 `action`。`before` 和 `after` 引用 `frames` 的观测名称。`action` 的 `command_index` 指明点击，`selector` 匹配活动层内的唯一可点控件，`descendant` 可按标签约束容器按钮。同一行的文本与控件并列时，用 `sibling` 约束同一可见直接父节点下的唯一标签。点击前后各紧邻一份完整原生树采集。失败、中间插入操作、换包、换设备、错误焦点、遮挡导致控制框裁剪或证据丢失时保留未验证。

若条款同时要求后台服务结果和界面回退，可在单次点击的证据中追加 `log_outcome`。`before_index` 紧邻点击前，`after_index` 在首个到达帧之后。两者引用同设备同 `tag` 的只读 `hilog -x -T <tag>`，`message` 固定应用实际输出的完整消息。工具核对前后差集里来自目标包的唯一新记录。`followup` 引用日志读取后立即采集的原生树，用于核验回退后的状态。该区间只允许日志读取和原生证据采集。

```json
{"before_index":21,"after_index":30,"tag":"ExampleService",
 "message":"state=error code=42","followup":"fallback-visible"}
```

需要核对原生运行时属性时，可追加 `inspector_outcome`。它引用点击后的 `before` 布局、紧随四条原生只读命令的 `after` 布局、第一条命令的 `command_index`、原始 Inspector 文本的 `capture` 文件引用，以及一组 `properties`。每项用 `node` 写原生类型和可选 ID，用 `equals` 写期望属性。重放核对焦点窗口及进程归属、原始文本、两帧中的节点标识与边框。中途的点击、窗口变化或属性缺失会使条款保持未验证。

原生运行时属性可用于验证无障碍标签、分组等应用输出。实际屏幕阅读器的播报另需设备上的直接观察。

用于批准和复核的预检按需传 `--draft`、`--signed-hap`、`--device`。正式 `behavior` 仍需批准的 Plan 与主场景证据。报告绑定原始会话身份，严格续跑重新校验。复用已归档的补测保留原采集身份和时间，耗时评价将其识别为历史证据。
