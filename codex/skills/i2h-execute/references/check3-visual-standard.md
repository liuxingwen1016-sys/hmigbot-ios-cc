# 逐态 CHECK-3 验收标准

在 Plan 意图中加入 `visual_standard`，沿用 `check3_alignment.py` 的草案和确切摘要审批。批准计划覆盖清单内的全部页面与状态。工具按页面和共享实现的归属派发状态栏与图标要求。局部几何批准适用于任意符合原件要求的页面区域。每一条仍由人按具体状态、区域及测量项批准。

~~~json
{
  "window_owner": "ios.root",
  "icons": {
    "visual-example:0": [
      {"id": "search", "variant": "pressed", "source_px": [70,100,130,160],
       "source_ref": {"path": "spec/baseline/ui/search-icon.md", "sha256": "<源素材或可核对的 Spec 摘要>"}}
    ],
    "visual-empty:0": {
      "absence_ref": {"path": "spec/baseline/ui/empty.md", "sha256": "<无业务图标的源证据摘要>"}
    }
  },
  "material_comparisons": ["visual-example:0"]
}
~~~

`source_px` 记录未裁剪 iOS 原图的实际可见字形边缘，顺序为左、上、右、下。图标清单缺失或无法取框的状态保持未决。确实无应用图标的状态提供源证据，并在双端原图审查中分别确认。系统指示归状态栏核对。窗口所有者负责通用窗口配置。页面及活动弹层负责背景连续性、前景对比度、顶部安全区、遮罩和退出恢复。指定需要材质校验的比较时，单独比较同区域的合成外观，另走既有遮挡检查。

## 图标素材、尺寸与底栏材质

对可直接复用的 PNG 或 SVG，在该图标项补 `artwork`，填写 `origin`（`app_source` 或 `licensed_equivalent`）、持有可跨平台使用的素材引用 `ref`、负责单元 `owner_unit`、目标 `target_media` 名称和真实 Image 的 `node_id`（`i2h-icon-` 加 12 位小写十六进制）。`ref` 绑定原文件和摘要，原图截图仍用于比对。系统符号记录来源、变体和可见边缘，可用有权使用的跨平台等效图形实现。

转换器从派发包的 `visible_icon_size_pt` 按实际字形尺寸实现。考虑资源画布到可见图形的留白，触控区域保持独立。调用 `ui_dispatch.py apply-artwork --project-root . --dispatch-id …` 将批准原件原样写入单元模块的 base media。G0 随后核对挂载的 `Image`、资源名称及文件摘要。已有同名异源文件会阻断覆盖，可在 Plan 指定独立资源名。

需要量化 Tab 透出时，对已经列入 `material_comparisons` 的正式对填写 `material_calibration`，以比较 ID 为键。每项有 `target_capsule_id`、人工批准的 `tolerance`（背景对比保留率差值）以及 `ios`、`harmony` 两组像素矩形。各组记录同一浅色和深色背景区域在胶囊外及下方的四个平坦样本，键为 `exposed_light`、`exposed_dark`、`under_tab_light`、`under_tab_dark`。样本需在同一实际截图中取自对应的背景材料，避开图标、字、描边和选中底。测量需要 Pillow。无法从正式原件定位可比样本时登记未决。

工具用未裁剪的成对原图复算胶囊下的明暗差相对外露背景明暗差的比例。工具提供透出过强时的额外中性着色估计作为调参起点。颜色、模糊和前景应分层控制。候选必须从签名 HAP 的实拍复测，同时走原有轮廓、选中底、真实点击和正文遮挡检查。保留率是渲染效果读数，不能从单张截图反推系统材质实际 alpha。

## 源码颜色、字号与占位样式

新 Spec 从 SwiftUI 控件调用读取直接声明的固定字号、sRGB 颜色及 named colorset，保留 light、dark 和 alpha。记录正文与 `TextField`、`SecureField` 的提示字角色。已声明的 `prompt: Text(...)` 单独解析。系统语义色、继承和默认字号保留源表达式或待核实字段。

派发包带 `text_style_fidelity` 时，精确值优先直接复用，在相应 ArkTS 控件绑定条目的 `id` 或已批准的 `target_id`。G0 可核对 `fontSize`、`fontColor`、`placeholderFont.size` 和 `placeholderColor` 的精确属性或颜色资源。字形真实高度、字重、主题与可读性仍按签名 HAP 的原件核对。正文已正确时，独立检查还未输入的提示字。

需要使用取色器时，给 `visual_standard.sampled_text_colors` 列出 `comparison_id`、`owner_unit`、`style_id`、`target_id`、`role`（`text` 或 `placeholder`）及源字形框 `ios_px`。仅允许没有精确源码色值的角色。Plan 将源 RGB 及目标控件 ID 交给 Execute，首包用当前签名安装的真实截图定位鸿蒙字形。成对外观审查的 `visual_standard.sampled_text_color_points` 逐行填写 `target_id`、`role` 和当帧 `harmony_px`，沿用外观审查的 Plan、HAP、设备、采集和双端原件摘要校验。已含 `harmony_px` 的历史 Plan 继续按原框复算。

以同一显示状态的字形内部区域取 RGB 中位值，逐通道容许 12/255。混有背景、只有边缘抗锯齿或缺少当前帧取样的情况继续未决。工具核验鸿蒙取样落在当前活动控件，且占位字确实显示。精确颜色复用依照源码值校验。

新版 Plan 的 `control_frame_identity` 额外支持两端共有的原生按钮 ID、导航按钮独占的同名图形 ID，以及源列表单元格和鸿蒙可点击列表行中逐项一致的文字。匹配限于同一页面或弹层，重复或结构不匹配继续未决。用完整按钮或可点击行外框测尺寸与位置，沿用 4.0 pt 和原投影。最多允许 1 物理像素的原生树边缘舍入。图标轮廓、文案和实际点击仍按各自判据验收。

`visual_standard.glass_button_approvals` 引用已批准的签名按钮表面样例。样例必须包含原批准对照 ID、当前活动层的目标 Button ID、同包原图原树、源控件和真实交互回执。只接受与基准图相当的底色、细描边和透色差异，沿用原标签、启停、点击行为和 4.0 pt 几何容差。复用同签名、同设备和相同摘要的原件时直接复核。新帧在签名外观审查的 `visual_standard.glass_button_surfaces` 记录 `target_id`、完整按钮 `frame_px` 及 `surface`（`meets_reference` 或 `worse_than_reference`）。同时在外观审查绑定该批准文档。整页与其它能力按各自原有门禁判定。

## 共享底部安全区与操作控件外框

新逐态草案从批准 iOS 原树记录可见业务按钮的完整框与浮动 Tab 状态。派发按页及共享所有者提供这些数据。转换从原源码保留场景的容器、按钮角色和布局关系，按原件标明真实按钮高、宽与中心位置。检查窗口区分活动确认弹层和下方仍可见的父页，同名动作在各自层中配对。Verify 用既有视口投影检查宽、高及中心，使用 4.0 pt 容差。状态不可见或对应关系不唯一的条目标明缺项。

底部安全区由共享窗口获取 `getWindowAvoidArea(TYPE_NAVIGATION_INDICATOR)` 并监听变化。背景延续到系统导航区域，可操作内容只避让一次。按批准源页面和弹层检查底色连续、系统指示可读、打开与关闭恢复。在所有源侧可见的 Tab 状态，检查同一共享组件实际生效的数值；全高编辑弹层盖住 Tab 时按弹层验收。

采集对应状态时，由实际运行的共享窗口输出 `hmigbot.check3.bottom_safe_area ` 后接 JSON，字段含 `capture_run_id`、`bundle`、`comparison_id`、`display_px: [宽, 高]`、`inset_px`。采用系统窗口 API 返回的物理像素。保留设备日志原件。用 `record_bottom_safe_area.py --project-root … --scope … --capture … --comparison-id … --native-log … --out …` 将记录绑定同一签名 HAP、设备、截图和原树，日志及出件路径相对 `spec/`。

在已核验的 `visual_standard.bottom_safe_area` 观察中传入工具输出的 `harmony_probe` 和 `harmony_band_px`，补充 iOS 原图的 `ios_band_px`、底部需要完整可见的 `protected_control_ids`，以及 `background_continuity`、`system_foreground_legibility`、`presentation_and_restore` 的直接观测。缺失原设备日志、实际控件或主动层原件时保留待测状态。

采用逐态安全区合同的项目，在同一实时窗口日志加上 `window_layout_fullscreen`，取实际 `getWindowProperties().isLayoutFullScreen`。只绘制背景延展时前景为系统避让。对真正内容全屏的状态读取共享窗口并按动态数值处理前景一次。新合同必须核对批准主题、完整原图、活动层和实际窗口模式。

有关闭恢复要求的模态，在该比较的 judgement 提交 `safe_area_restore` 的 spec 相对证据路径。见证 JSON 包括同包的 `hap_sha256`、`device_id`、`capture_run_id`、`comparison_id`、`open_tree_sha256`、关闭的原生命令和 `closed_tree` 摘要引用，以及 `open_observed_at` 和 `closed_observed_at`。使用 Back 或点击在活动模态中的 `dismiss_control_id`。时间戳须带时区且按打开取证、关闭命令开始和结束、恢复取证顺序排列。打开取证到命令开始、命令结束到恢复取证分别在 30 秒内。超窗证据保留未决。检查关闭后真实路由、活动层及已批准状态谓词。

采用 Form 合同的项目按第一包的同态原件逐一测量 `form_layout` 中的实际挂载节点，卡片曲线在同一 `visual_standard` 的 `form_outlines` 中按批准 Section ID 留 PASS、FAIL 或 UNVERIFIED。首包选态覆盖已声明的 Form 和安全区代表项，最终完整项目仍由原批准分母控制。

Form 通过 `layer` 明确区分 active 与 background。背景 Form 须先核对该签名包达到活动弹窗谓词，再从焦点应用窗口排除所有活动及非活动模态子树，匹配批准的背景控件。弹窗内容和背景 Form 各自取证。旧回执继续默认 active。卡片完全被遮挡、无法验证轮廓时提交 UNVERIFIED。

## 任意页面的局部几何批准

如用户接受某页的一处平台呈现差异，把批准放进 `regional_geometry`。该数组每项登记以下字段。

- `id` 和 `comparison_id` 为局部批准的唯一标识和当前正式比较。填写 `approval` 附人审记录的工程内路径和 SHA-256。
- `regions.ios` 和 `regions.harmony` 为双端完整截图内的局部矩形，按左、上、右、下记整像素。局部测量的标签须各自唯一，完整位于区域内。鸿蒙使用当前活动层。
- `sample.scope`、`sample.arrival`、`sample.install`、`sample.relationship`、`sample.harmony_image` 和 `sample.harmony_tree` 分别固定原范围、到态、安装、关系回执和鸿蒙原图原树的工程内 `path` 与 `sha256`。iOS 原图和树取批准范围中的源记录。若测量引用的旧 Plan 将被替换，`sample.alignment` 可指向同摘要的归档副本，路径相对 `spec/`。
- `finding_indices` 是原关系报告 `findings` 的从零起算索引，允许局部横向位置、纵向位置和间距。工具用原件重放数值，保留 4.0 pt 通用容差及现行投影。遮挡、裁切、缺件、歧义、错误状态和行为另行判定。

同包同原件使用批准样本的精确读数。新包的 Codex paired-image 审查须提交 `regional_matches`，列出这一比较中仍与批准样本一致的局部 ID，并在 `review_context` 加入对应人审记录。工具重新核验安装、活动态、区域、标签和本轮读数。同方向且幅度在原批准值以内的项目可以单列为 `PASS_PLATFORM_ADAPTATION`。原始关系报告和独立的外观、几何及行为证据保持可复查。现有两项编辑区回执可通过可选的 `receipt` 和 `editor_headers` 载入既有样本。

## 由时钟初始化的日期默认值

只给已核实由当前时间产生的默认值状态配置 `rolling_calendar`。以正式 `comparison_id` 为键，填写 `source_spec` 和 `offset_seconds`，用源规则说明初始化的触发时点和经过秒数。 `ios_capture` 与 `ios_runtime_evidence` 固定与批准 iOS 原件对应的采集记录。三种引用都使用工程内 `path` 和 `sha256`。

填写已记录的 `ios_timezone` 与 `harmony_timezone`，使用 IANA 名称。指定 iOS 的 `ios_picker_label`、鸿蒙 `harmony_controls` 的日期与时间两个 ID，以及新建后未改值的 `harmony_landing_step`。鸿蒙正式到态引用同一帧的落地回执，绑定比较、状态、步骤、截图、原树和带时区的 `observed_at`。该步骤须在初始化后立即采集，保证初始化与取值处于同一显示分钟。

工具用两个采集时钟分别推算该展示到的分钟值，核对原树且保留原始读数。缺失或错配的时钟证据为未决。固定和手选状态沿用逐值比较。配置须随 Plan 草案摘要批准。

## 首包与正式 Verify

使用 `review-worklist` 读取每对的 `visual_standard`。配对审查的 `appearance_report` 与真实 Codex 审查组回执使用相同的 `visual_standard` 对象。在 `review_context` 绑定批准计划和实际使用的参考，同时绑定双端原图及原树。有效的局部批准可作为整体外观判断的输入。逐项判断区域外和其他外观。

- 顶层使用 `plan_sha256`、`hap_sha256`、`device_id`、`capture_run_id`，取自当前正式计划和已核验的安装与到态。
- `status_bar` 指定双端完整原图的顶部条带 `ios_band_px`、`harmony_band_px` 及保护控件 `protected_control_ids`。对 `background_continuity`、`system_foreground_legibility`、`safe_area`、`presentation_and_restore` 写 `PASS`、`FAIL` 或 `UNVERIFIED`。弹层进入、背景遮罩和关闭恢复使用实际观察。系统时钟数值及电量变化可忽略。
- `icons` 逐个写 `id`、`variant`、`ios_px`、`harmony_px`，对 `contour`、`stroke_and_fill`、`placement`、`state_variant` 留判断。用 `visual_standard_icon_overlay.py` 生成双端等比例局部图及叠图。工具按实际图形的宽高复算，仅计像素取框误差。暂时无法取框的批准 ID 可在 `icon_gaps` 中记录 `id` 和 `reason`。正式回执保留已取证图标的结论，其余批准 ID 继续待证，整组须全部通过方可放行。确认无图标的状态使用 `icon_absence` 中的 `ios` 和 `harmony` 两项结果。
- `tab_material` 记录 `background_detail_visibility`、`outline`、`selected_background`，仍用原生交互与遮挡入口检查选中、可点击及正文露出。
- 既有编辑样本在换包时提交 `editor_sample_match`，列出相同的 `features` 和 `target_header_px`。工具重取活动头部并核对测量。日期业务值用原树独立复核。

`visible-icon-geometry-v2` 已停止用于新报告。该试验把图标全屏中心位置纳入新的正式判定，改变了已有专项的测量口径。历史带该字段的报告仍可按自身版本回放。正常新报告沿用已批准的源尺寸、图形和外观分项，布局位置由既有关系与批准区域判据处理。原图标尺寸不适用 4.0 pt 大小豁免。

派发包的 `original_artwork_coverage` 明确列出已经绑定的原素材和未绑定项。可复用原 PNG 时，`artwork_size_contracts` 按原始 alpha 可见边缘、截图比例与批准可见尺寸计算实际 Image 的画布宽高。G0 检查原文件摘要、可达挂载、显式宽高和改变形状的变换。目标尺寸误差仅允许源像素取框的不确定度。SVG 的可见墨迹未获得可靠度量时继续要求签名包的原件验证。已存在的图形外观和运行态检查照常。

`stage1_acceptance.py --kind visual-standard-self-check --scope … --report … --comparison-id …` 可先核查选定的代表性状态。结果同时列出全量范围；最终走正常 assemble 和 Verify 入口覆盖全部批准对。

已有通用外观回执时，可在同一比较的 judgement 保留 `appearance_report`，另用 `appearance_supplements` 列出独立专项报告的路径和摘要。两类回执各自校验原始引擎组、清单、双端原图原树、到态和签名安装。专项报告只承担批准的专项，保留原通用回执中的逐项观测与结论。旧判图组具备同一批准、安装、图树及到态绑定的结构化专项时可以直接引用。已证实的 PASS 和 FAIL 都是有效专项证据。

从已组装的正式报告预览专项，在正常 `review-appearance` 参数中加入 `--specialty-only --original-report <已组装报告>`。工具只请求缺少证据的状态栏、图标 ID 或 Tab 材质。已覆盖时输出 `REUSED`，无需模型调用。仍需补采或人审的项目沿原规则保留。审阅并授权确切的专项任务摘要后，用同一命令追加 `--out` 与 `--approve-review` 执行，再把输出引用附加到 `appearance_supplements` 重新组装。正式门禁用合并后的专项检查配对，原通用及专项报告继续独立归档。

## 逐项回执与返修前置

新版 `review-appearance` 可返回 `appearance_items`。该对象使用
`contract: check3-items-v1`、`coverage`（`complete` 或 `partial`）和 `observations`。
每条观测声明 `anchor`、`property`、`kind`、`observation`、`reason`，必要时提供
`values.ios` 和 `values.harmony`。`observation` 取 `match`、`different` 或
`unobserved`。同一控件的裁切用 `button:<可见标签>` 之类的角色和标签锚点，属性填
`clipping`，便于同原生视口发现合并。审查回执须绑定当前原图、原树、到态和安装身份。

`stage1_visual_report.py diagnose-items --project-root . --scope … --original-report … --out …`
生成只读逐项回执，按比较列出阻断、已批准差异、缺证和通过的读数。旧报告仍按原判据回放。
需要启用逐项正式判定时，在既有 alignment 意图加入
`"item_policy": {"contract":"check3-items-v1","rules":[],"strict":[]}`，再为新草案确切摘要走既有审批。
正式回执有确认阻断时判 FAIL，阻断为零且仍缺必需证据时判 BLOCKED。

批准的通用规则可覆盖多个已批准状态。规则明确填写 `property`、`anchor`、
`ios_label`、`target_id`、`page_id`、`states`、`themes`、`layer`、
`ios_values`、`harmony_values`、`ios_versions` 和 `harmony_versions`。
当前规则范围是原生 Toggle 的 `toggle.thumb_shape`（`circle` / `rounded_rect`）
和系统状态栏的 `status_bar.indicator_style`（`system_glyphs`）。版本无条件由批准者显式
填写 `["any"]`。要求具体鸿蒙版本但到态证据未证明版本时，该适配保持未决。
`strict` 可按 `page_id`、`anchor`、`property` 登记必须保真的项目项。
已绑定样式章节、几何、图标、裁切和交互要求继续各自校验。
既有局部材质、编辑样例和日期业务值沿各自的审批或取证协议。

开发侧在局部 `capture-index` 就绪后，可运行
`stage1_visual_report.py repair-preflight --project-root . --scope … --capture … --representative-pair …`。
输出实际覆盖、未评状态、耗时和 0 次模型调用。确认硬阻断返回 `STOP_REPAIR`，缺证待补返回
`NEEDS_EVIDENCE`，两者退出码均为 2，`CONTINUE` 为 0。正式 CHECK-3 仍消费完整批准范围。

两轮正式材料可用 `stage1_visual_report.py progress --project-root . --scope … --original-report …
--previous-root … --previous-scope … --previous-report …` 对账。上轮工程保留其准确的源码、
范围、原件与安装。仅同基准、同状态、同规则的同项存在新通过证据时记为修复。
