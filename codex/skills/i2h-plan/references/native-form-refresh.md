# 原生桌面卡片刷新证据

在带 `planned_cases` 的审批草稿，为一条刷新要求添加独立 `native_host` 绑定。绑定只包含 `requirement_id` 及 `native_host`。后者的 `{path, sha256}` 指向 `spec/execution/` 下的证据 JSON，原应用场景继续使用各自的 UITest 回执。

证据的 `contract` 为 `protected-desktop-form-refresh-v1`，填写源条款 `criterion_sha256`、同目录原宿主 `transcript` 引用、`provider` 的 `module`／`ability`／`name`，以及应用路径 `snapshot_path` 和两次快照共享的 `identity_field`。`display_templates` 从原始 JSON 的标量键生成预期可见文字，例如 `{title}` 或 `共 {count} 项`。值或显示文字需要确实改变。`publish` 引用真实保存前后的 `before_step` 和 `saved_step`，还需填写保存按钮的原生 `button_text`。

保留原会话的关闭记录、受保护执行回执、宿主卡片回执、FormMgr 查询、原始布局和截图。同一受保护会话需要上报 `candidate_installation`、`widget_host_result`、`widget_form_queries` 和可追溯的 HDC 指令列表。卡片回执保留 `pinned_A`、`refreshed_B` 中布局角色到真实卡片 ID 的映射，以及两次读取的生产快照。查询包含开始、两次同 ID 观察和清理结束。在已允许的真实会话中，先采集已固定卡片，再用应用保存按钮写入新值，读取真实共享快照，采集原卡片的新内容，并移除本次新增实例。会话结束核对原数据与原包恢复。

预检可通过 `preflight --draft <草稿> --signed-hap <应用HAP> --device <ID>` 单独检查这类回执。正式 `behavior` 还需要批准 Plan、原应用场景回执以及已选择的测试回执。日志只需保留当前应用的 FormMgr 记录。记录注明过滤后的查询范围与未枚举临时卡片的限制。

通过时证明所声明卡片观察到了真实保存引起的刷新，适用于同 ID 的实际桌面显示。将 SDK 调用参数、系统 Want、临时卡片集合及整页像素对齐交给相应证据路径。

## 卡片独立读取共享快照

`protected-desktop-form-snapshot-only-v1` 适用于仅在受保护工作目录注入共享快照的原生卡片测试。绑定包含条款摘要、原会话转录、同轮安装交接、签名包的 provider、真实卡片 ID，及开始无卡片、固定卡片、清理后无卡片的三个 FormMgr 查询。保留相邻布局与全屏图。

使用 `snapshot_path`、原始 `fixture` 引用和 `upload_index` 证明测试快照进入 app 作用域，前后两次读取核对原字节。用 `database` 声明私有数据库路径，`absence` 记录两组针对主库、WAL 和 SHM 的连续命令序号。两组缺失查询夹住真机卡片显示，回放还核对没有启动主应用。用 `display_templates` 绑定这张卡片实际显示的快照字段。

回执证明卡片能仅凭指定快照显示，在观察点无应用私库文件。源码读取调用与系统层文件访问追踪分别作为各自的证据。
