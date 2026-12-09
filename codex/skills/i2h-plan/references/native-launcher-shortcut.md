# 桌面快捷入口证据

`native_host` 可引用 `protected-launcher-shortcut-v1`，用于验证从 HarmonyOS 桌面长按应用图标进入的已批准系统快捷操作。Plan 固定独立证据路径与摘要。同一签名包、设备及受保护会话的安装、数据恢复和停止回执需齐备。桌面和应用各自保持原始窗口归属。

证据提供 `criterion_sha256`，并以 `{path, sha256}` 引用 `transcript`、`host_handoff`、`catalog`。同目录保留原 `closed-host-active.json`。`shortcut` 填写签名配置中的 `id`、`ability`、`uri` 和批准的预期可见 `title`。工具核对 HAP 中 EntryAbility 声明的快捷配置及其动态菜单位置。

`install_index`、`stop_index`、`long_press_index` 和 `click_index` 引用原生指令。`icon_frame`、`menu_frame` 和 `arrival_frame` 指向 `catalog.frames` 的三份原生树。每份引用包含 `layout` 和 `transfer_index`，可回放对应的原生 dump、文件收取与清理。连续观察应准确配对长按和点击。系统菜单后直接由目标应用接管前台，整个操作区间使用实际界面点击。

`snapshot` 包含应用作用域只读快照的 `command_index`、`path` 及到达谓词 `visible_text`。到达谓词指定 `page_path`、可见 `anchor`、从快照构造可见文字的 `templates` 和 `absent` 控件。使用区别于默认配置的变化值，便于确认打开的是本轮实际保存的内容。

报告记录签名配置声明的 URI、真实菜单名称和到达证据。若条款要求读取运行时传递的 Want、验证精确记录 ID 或统计路由事件次数，仍需对应的独立证据。
