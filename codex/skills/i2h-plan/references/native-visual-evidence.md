# 原生截图断言

在带 `planned_cases` 的审批草稿内使用 `layout_from_step: true`，保留 `present` 等控件树断言。按验收条件添加 `native_visual`，填写同目录 `receipt`、收据中的 `observation` 和外观主张文本 UTF-8 原字节的 `claim_sha256`。只有控件树和外观结论都通过时才有直接证据。

`receipt` 是运行目录内独立的 JSON 文件，`evidence_contract` 为 `protected-native-frame-evidence-v1`。填写 `ui_run_sha256`、原宿主 `transcript` 文件引用和 `observations` 对象。每条观察包括 `scenario`、`step`、相邻的 `before_step`、`command_first`、`command_last_exclusive` 和 `review` 文件引用。两个文件引用使用 `{path, sha256}`。采集区间索引来自原指令日志，起始包含，结束不包含。

消费端读取原步骤回执附带的完整原帧，以及前后两个独立、相邻且通过的步骤树。只接收可核对 HDC 拓扑、同一设备、临时文件收发成功和保护会话还原的原始报告。区间中只接受录制器的布局和截图获取操作以及有限的只读窗口检查。前后聚焦应用树和显示尺寸须一致。复核时保留原始日志、原图和布局，缺失的原图或步骤树需要重新采集。

`review` 对象填写 `contract: native-frame-review-v1`、`reviewer`、`method: MANUAL_FULL_FRAME`、带时区的 `reviewed_at`、`requirement_id`、完整 `criterion_sha256`、`claim`、`image` 文件引用、`verdict` 和具体 `observation`。审核者查看完整原图后填写 `PASS`、`FAIL` 或 `UNVERIFIED`。行为重放固定审核文件及其来源摘要。像素外观结论来自注明身份的审核意见，窗口和文件采集由原始回执复核。

该断言的结果适用于对应 AC 的外观主张。整页视觉对齐继续使用批准的视觉范围和 CHECK-3 回执。
