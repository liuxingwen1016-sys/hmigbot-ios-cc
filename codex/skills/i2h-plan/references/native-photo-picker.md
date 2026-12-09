# 受保护的 HarmonyOS 选图证据

通过 `native_host` 绑定 `protected-native-photo-picker-v1`。绑定保存 `criterion_sha256`、相对路径与 SHA-256 组成的 `flow`，以及条款对应的有序 `events`。重放使用同一设备、签名 HAP、正常应用启动和已经恢复数据的保护会话。

Flow 提供 `transcript`、`host_handoff`、`ability`、`install_index`、`media`、`frames` 和 `events`。媒体项保存原件与回读的文件引用、精确 `uri`，以及 `upload`、`delete` 的原始指令序号。夹具当前支持 JPEG 和 MP4，文件名带会话前缀 `i2h_ocr_<run-id 的前八位>_`，并留存导入前和删除后的空查询回执。

每帧包含原始 dumpLayout 引用及其 HDC 回读 `index`。应用帧使用现有 `state` 谓词。选择器帧用 `picker.kind` 指定 `grid` 或 `preview`，`picker.media` 绑定夹具。网格还记录系统图片过滤标签 `filter_label` 和本帧应排除的已索引视频 `excluded_media`。选择和预览阶段均匹配相同 URI。系统控件必须位于前台应用的唯一可见模态扩展中，其他窗口的匹配和另一张图片的预览均无法通过。

事件依次记录 `name`、`kind`、`index`、`before` 和 `after`。`launch` 只需结果帧。`tap`、`open` 还使用 `control.selector` 定位应用控件，可用 `control.descendant` 约束子节点。`choose`、`confirm` 使用选择器原始控件边界和实际点击坐标。条款应选取完整操作链，并在结果帧明确断言所需文字与控件。此契约当前覆盖观察到的嵌入式单选网格和预览形态。夹具未到达应用时，保留相应验收缺口。
