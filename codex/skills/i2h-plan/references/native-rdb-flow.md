# 受保护的应用数据库和界面证据

## 真机触感对照

`protected-native-vibration-comparison-v1` 复用同轮签名安装、原生状态谓词、点按坐标和闭合的保护回执。以本包同一 PID 分别验证触感启用与关闭后的相同业务操作。应用操作必须成功到达各自结果；实际设备服务在启用动作记录一次规定时长的触感请求，在关闭动作保留正向对照且没有本进程新增请求。

原生观测使用 `hidumper -s MiscDeviceService -a -r`。宿主在内存解析并仅归档本包行，保留原输出摘要、字节数及全表行数。回放核对过滤后的投影、命令和进程归属。此证据针对设备服务请求，不测量实际马达位移。

`protected-native-stage-vibration-v1` 用于计时阶段的前后台对照。前台组保存跨阶段的两个原生计时帧和唯一新增的本包请求。后台组校验 Home 按键、两幅真实桌面帧、覆盖阶段边界的同轮单调时钟记录、返回原应用的图标点击及前后台同一 PID。两组均从真实计时控件读取跨界前后数值。返回应用后的新增记录单独报告。

## 私有数据库和应用操作

`native_host` 可绑定 `protected-native-rdb-flow-v1`。每条 AC 的证据包含 `criterion_sha256`、`flow` 文件引用以及本条款适用的 `events` 和 `checks` 名字。`flow` 由已审阅的操作顺序、控件树、数据库读取和数据关系组成，所有文件由路径和 SHA-256 固定。

`flow` 引用关闭的保护会话 `transcript`、同轮 `host_handoff`，并声明 `install_index`、`ability` 和 `frames`。帧结构沿用[原生应用转换](native-app-transition.md)。`events` 每项包含 `name`、`kind`、`index`。点击须有 `before`、`after` 帧及 `selector`，可指定 `descendant`；带 URI 的 `launch` 保留实际 `uri` 和相邻前后帧；用于冷启动的 `stop` 核对对本包停止命令；需要滚动时纳入已批准的 `swipe` 和实际 `input`。

`database` 为应用调试环境下的相对数据库路径，例如 `data/storage/el2/database/entry/rdb/library.db`。`query` 使用 `table`、文本主键 `key` 和 `fields`，字段可用 `snapshot.startedAt` 读取 JSON 成员。条款要求核对整张表的字段时，可声明按表定义顺序列出的 `schema_columns`。重放器在每份原库和 WAL 上只读核对精确列名，并检查投影值。额外列、漏列及列序变化均会被识别。SQL `NULL` 列的成员投影保留为空值。非空列仍须提供包含该成员的有效 JSON 对象。

每份 `snapshots` 记录 `after_frame`、`before_event`、`before` 和 `after` 两次哈希查询的指令下标，及按主库、WAL 顺序保存的 `files` 引用。实际 HDC 指令须使用当前包的应用作用域。WAL 存在状态和文件摘要在收取前后保持一致。数据库必须取自已保护的测试根，完成后验证原根与正式包的恢复回执。

`checks` 支持 `same` 对照多个 `snapshots`，`added` 对照 `before` 和 `after` 并按 `where` 校验唯一新增记录，以及 `uri_row` 用 `prefix`、`event`、`snapshot` 和 `where` 对照实际 URI 与数据库主键。重放时重新从原库和 WAL 计算，报告固定原件及本条款的独立结果。

页面没有展示记录 ID 时，可用 `additional_queries` 给同一份原生快照增加具名只读投影。各投影沿用 `query` 的字段声明。旧检查仍使用 `query`。

`row_view` 检查以 `candidates` 指定候选投影，用 `reference` 中的 `projection`、`key`、`field` 从另一行取得期望主键。`links` 用目标投影名映射候选行外键字段。每项 `display` 声明 `projection`、`field` 和控件 `selector`，并可提供 `prefix` 与 `suffix`。重放把记录值转换为精确文字，在实际控件树的活动层查找唯一节点。只有全部文字能唯一识别期望主键时，检查才通过。同一比较中的所有 `observations` 都应匹配同一个主键。

每项 `observations` 包含实际 `event` 与 `snapshot`。原生快照必须紧邻对应操作前或结果帧后，且绑定须列出所有相关操作。报告的 `row_views` 保存重新算出的各入口对应主键。相同显示字段的多行无法区分时，需补充字段或直接采集运行时 ID。

`log_delta` 将实际点击或启动与其后新增的本包日志关联。检查声明 `event`、相同标签查询的 `before` 和 `after` 指令下标、`tag`、精确的 `message`，以及后续验证帧 `followup`。第一次查询紧邻操作前，第二次查询在操作结果帧之后，期间只能执行已验证的采集和只读操作。重放要求同一设备与包恰好新增一条匹配日志，在 `log_events` 留存命中和原始输出摘要。组合数据库关系时，还应绑定适用的 `added` 或 `same` 检查。

采集过程若额外读取了本包偏好文件是否存在，可在 `preference_reads` 声明有界的 `index` 和私有偏好路径 `path`。重放核对原生应用作用域、检查指令与成功返回。该可选字段用于确认采集过程中的操作范围，业务判定仍由对应检查提供。

需要证明应用退到后台后从正常入口恢复时，`home` 核对应用前台帧、真实 Home 键和桌面帧。桌面帧用 `kind: system_home`，同时保存 `capture_index` 与 `layout`。后续 `launcher_return` 复用该桌面帧，核对系统工作区、当前签名包的唯一桌面图标及真实点击坐标，再核对应用结果帧。其 `process` 包含两次 `pidof` 的 `before_index`、`after_index`。工具要求系统桌面和应用恢复后观察到同一 PID。调用 `log_delta` 校验恢复后的服务调用时，命中行也应来自该 PID。

设置页有外观相同的多个开关时，`tap` 可使用 `sibling` 绑定开关与同一可见行的标签。范围、边界和点击坐标继续按普通应用转换核验。

## 一次性签名测试夹具

`protected-native-fixture-flow-v1` 绑定条款摘要 `criterion_sha256`、具摘要的 `flow` 文件引用及该条款使用的 `cases`。适用于原生 SDK 伴包将一次性数据库装入受保护工作根，随后正式候选完成业务操作的取证。消费者只重放已经结束的保护会话。

- `flow` 引用同轮 `transcript`、`host_handoff` 与签名 `companion` HAP，声明生产包安装指令和运行的 `ability`、`database`、`recording`。伴包的摘要、包名、版本和测试模块必须与已记录的安装相符。
- 每个 case 的 `fixture` 指定阶段、主机原始文件、上传与 SDK 写入指令下标。重放校验传输、前后摘要、SDK 完成码与输出摘要、锁持有情况和正式原件恢复。只有正常启动后的界面、交互和停包后读取的数据库可进入业务判定。
- `frames` 使用原生状态谓词。若通知弹窗覆盖业务页面，可额外用 `window_present` 校验同一窗口内的可见路由状态，弹窗文字继续在活动层匹配。`events` 声明点击、滑动、系统返回和带 URI 的启动，所有业务输入均须由原始帧限定。
- `rows` 通过有界只读投影检查行、字段值、JSON 缺失成员或整行缺失。`file_outcome` 可校验已读取和重新上传的原文件及可选 JSON 字段，并在正常启动后用同一应用作用域复查文件确实已清理。
