# CHECK-3 对齐义务

由 Plan 脚本从已批准的 schema-2 UI 清单生成。意图为 `schema_version: 1` 和 `obligations` 数组。每项指定 `id`、`kind`、`owner_unit`、`comparisons`，以及对应选择器 `tab_ids`、`title` 或 `labels`。生成前校验全部批准对、比较区域、到态谓词和 iOS 原件摘要。已确认草案是独立补充审批。

意图可带 [`style_sections`](ios-style-fidelity.md)。它把 Spec 的逐态材质、图标与布局说明沿正式派发和视觉审查传递。未启用该字段的既有计划按原规则重放。

转换器从常规派发包的 `check3_alignment.tasks` 读取本单元的标题或底栏产品义务、原件及输出边界。文字间距测量由 Verify 消费。G1 继续证明结构和接线，签名构建及安装通过后进入 S1-V。`stage1_visual_report.py review-worklist --alignment-focus navigation_title` 优先列出标题代表状态。标题小包可单独复测居中并用原生场景验证返回。底栏单独取证，其现有原生分支满足已批准外观时即可保留。早反馈排序独立于草案内的生成顺序，最终正式验收覆盖全量批准比较。生成派发包或 review worklist 之前，先准备当前批准范围和当前签名安装的原生采集索引。

派发包中的 `check3_alignment.verify_measurements` 给出文字间距的复核引用。Verify 根据批准计划消费这些测量。

显式指定焦点时，审查入口以 `alignment_focus_status` 返回。焦点的每一对都有可审核的原图原树并通过当前安装预检时返回 0。顶层 `status`、`required_comparisons` 继续表示全量状态。

关系报告用 `ios_ui_relationships.py --alignment-plan baseline/plans/check3-alignment-obligations.json` 重算，传当前 scope、comparison ID、鸿蒙原图及 SHA-256 和原树。正式回放核对报告引用、原树摘要和到态回执。沿用既有关系选项和 4.0 pt 投影口径。字形阈值扫描出现不一致、裁切、重复匹配、跨层或原件缺失时保留未决。报告保留原几何、原索引和新证明。

共享底栏的 `appearance_report` 和已校验审查组的同一个 comparison 要分别包含一致的 `alignment_observations[obligation_id]`。每项提供 `plan_sha256`、`observed_render_branch`、`features`。四个特征键为 `outer_capsule`、`outline`、`translucency`、`selected_background`，每个特征记录 `verdict` 和一段从双端原图得出的 `detail`。由现有 Codex 视觉审查回执绑定双端图像。平台材质差异沿用既有人工确认流程。

底栏 PASS 还需要在同一次原生采集记录分支和选择。Judgment 的 `alignment_runtime[obligation_id]` 引用 `native-tab-surface-v1` JSON，字段为 `contract`、`hap_sha256`、`device_id`、`capture_run_id`、`comparison_id`、`harmony_image_sha256`、`before_observed_at`、`after_observed_at`，以及带路径和 SHA-256 的 `before_tree`、`click_command`、`branch_log`。取当前安装的点击前树，使用已有 HDC runner 实际点击目的 tab，再用到态采集记录正式截图和树。保存对应的原命令回执。两个观测时间以带时区的 ISO 8601 记录，覆盖真实点击。应用调试日志需输出 `hmigbot.check3.tab_branch ` 后接一行 JSON，带本轮 `capture_run_id`、`bundle`、实际 `branch` 及 `selected_tab`。记录应来自实际挂载分支，采集后以原文件归档。缺失的分支、未发生的选择变化以及未验证材质均留在证据缺口。

使用 `stage1_visual_report.py assemble` 组装同包的全部比较，`stage1_acceptance.py --kind visual` 按现有 S1-V 入口正式归档。最终 Verify 重放同一归档。升级应用版本时由现有工具重新生成 scope、构建和安装，用新包采集及审查。原 iOS 证据、批准清单、比较状态和谓词仍匹配时可沿用义务。已有 HAP 的观测仍归属于该 HAP。

`stage1_visual_report.py alignment-replay` 可在新目录重算旧包的补充规则。用 `stage1_acceptance.py --kind visual --report-only` 读取该候选，核对分母和证据。诊断有独立标记，正式归档会拒绝它。

## 确认弹窗的逐态规格

每个状态用一个 `kind: confirmation_surface` 义务，`comparisons` 仅有该状态的已批准整屏对。原 `owner_unit`、`id` 和审批流程相同。义务额外有 `style`：

~~~json
{
  "spec": {"path": "spec/baseline/ui/example.md", "sha256": "<sha256>", "lines": [21, 35]},
  "texts": {"title": "确认标题", "body": "说明", "action": "确认"},
  "arrow": {"side": "bottom", "direction": "down", "alignment": "center", "basis": "source_image_observation"},
  "typography": {
    "title": {"basis": "rendered_estimate", "font_size_pt": 17, "line_height_pt": 20},
    "body": {"basis": "system_default"},
    "action": {"basis": "rendered_estimate", "font_size_pt": 17, "line_height_pt": 20}
  }
}
~~~

用 `i2h-plan/scripts/check3_alignment.py` 生成草案。明确批准草案摘要后启用。Spec 区段须写明该状态，文字须在批准原树的同一 Popover/Sheet 内。字体和行高可记录源代码声明或图像估计。系统默认值仅写来源。实际文字框及边距从原树提取。常规派发冻结 `<义务 ID>:state_spec` 输入和两张原件引用，保留每一状态的箭头、锚点和检查要求。

首包构建签名并通过同一台设备安装后，实际打开和取消对应弹窗。正常生成 capture-index、关系报告和可验证的配对原图审查。用 `review-worklist --alignment-focus confirmation_surface` 列出所需的全部局部字段。审查组及 `appearance_report.alignment_observations[义务 ID]` 提交相同 `plan_sha256` 和两类数据：

- `arrow` 有实际 `side`、`direction`、`base_px`、`tip_px`。后两项各为从鸿蒙原图读出的二维像素坐标。正式回放将底边中心、方向与原拓扑投影到 4.0 pt 规则。
- `features` 有 `text_legibility`、`typography`、`action_legibility`、`material`、`outline`、`arrow_tip`。每项用 `PASS`、`FAIL` 或 `UNVERIFIED`。只有后三个局部材质项可在同包人工样例支持时使用 `PLATFORM_DIFFERENCE`。

Judgment 的 `alignment_runtime[义务 ID]` 引用 `native-confirmation-style-v1` JSON。提供当前 `hap_sha256`、`device_id`、`capture_run_id`、`comparison_id`、`harmony_image_sha256`、`harmony_tree_sha256` 和 `cancellation`。取消证明有带时区的 `popup_observed_at` 和 `closed_observed_at`，以及绑定路径和 SHA-256 的原生 `command` 和 `closed_tree`。该首批能力使用批准原树中的背景计数验证取消后数据一致。存在局部适配时，额外引用 `appearance_approval`，核对人工确认、状态、HAP、设备、批准 scope、当前原图原树及局部差异。新截图或包摘要需要与之匹配的批准。

用 `stage1_visual_report.py assemble` 保留全量批准分母。用 `stage1_acceptance.py --kind confirmation-self-check --project-root ... --scope ... --report ... --out ...` 生成首包局部回执。每个批准弹窗都必须有真实回放且属于同一安装。继续用 `--kind visual` 保存正式 S1-V 结果。局部回执单列全量状态，整屏其他区域继续使用各自的图像和证据。
