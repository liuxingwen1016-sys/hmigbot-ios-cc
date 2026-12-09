# iOS visual evidence and semantic acceptance

## Confirm that a rule applies

For each comparison, use the approved native state, active layer, original
images and matching control roles. Check approved design anchors and
behavior-critical visibility strictly. Determine whether each expected edge
represents text ink, a layout frame, or an action region. CHECK-5 observes
actions and scroll reachability.

For a system control with a different platform rendering, record the source
design requirement, actual target component and SDK behavior, and both originals.
Treat an arrow direction, native control shape or default material as a platform
difference candidate when those facts justify it. Existing approval covers any
change to the design obligation. Keep required clipping, visibility, state and
rendering checks, and continue other usable comparisons while resolving that
item. The 4.0 pt tolerance applies to measured relationships with comparable
edges. [Huawei responsive layout](https://developer.huawei.com/consumer/cn/doc/best-practices/bpta-multi-device-component-layout/) ·
[Huawei Popup](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/ts-universal-attributes-popup/) ·
[Apple layout](https://developer.apple.com/design/human-interface-guidelines/layout)

```json
{
  "runtime_evidence": {
    "status": "audited",
    "state": "normal",
    "platform": "ios",
    "png_path": "ios-runtime.png",
    "png_sha256": "<sha256 or sha256:<hex>>",
    "ui_json_path": "ios-accessibility.json",
    "ui_json_sha256": "<sha256 or sha256:<hex>>",
    "device": {"udid": "SIMULATOR-UDID"},
    "app": {"bundle_id": "com.example.app"},
    "build_identity": "debug-build-42"
  }
}
```

`stage1_visual_scope.py` binds page and state explicitly and rejects missing files, state mismatches, hash changes, synthesized evidence, or an application identity mismatch supplied by the wiring page. The checker accepts the P0 aliases `accessibility_json_path` and `accessibility_json_sha256`, plus the legacy Android `view_xml_path` pair.

`stage1_visual_acceptance.py` compares one iOS accessibility JSON with one Harmony evidence JSON. It checks page/state, component identity, role, label, text truncation, frame and safe-area tolerances, token references, and action/navigation paths. A screenshot perceptual difference is emitted as an auxiliary metric and does not replace semantic or geometry checks.

Use `stage1_visual_report.py`'s library `summarize` function or the CLI fallback to produce page/state counts, evidence completeness, semantic coverage, geometry error, and blocked reasons. The current macOS bundle may expose an older command surface, so direct Python module invocation is the deterministic compatibility path until the execute bundle is rebuilt.

Use `ui_relationships.py --native-control-roles --approved-source-navigation
--unlabeled-button-geometry` with the current approved scope when UITest
omits a native button's name. The signed-tree replay compares complete boxes
for a unique, identical native ID and button role in the bound iOS and
HarmonyOS surfaces. The report records coordinates and tree locations,
reports geometry errors and leaves missing name evidence unresolved.

The report reserves `device_validation.ios_baseline` for the connected iPhone and `device_validation.harmony_target` for the Huawei Mate 80 Pro. The Harmony row records `preferred_device_type=real_device`, `fallback_device_type=emulator`, `selected_device_type`, `serial`, `system_version`, and `evidence_hashes`. A simulator result is recorded as an emulator result and cannot be presented as a Mate 80 Pro result. Their status remains `PENDING_P0_RUNTIME_CAPTURE` until the iOS capture, Harmony install receipt, screenshots, accessibility dump, click path, and functional path evidence are present. Device or credential failures are retained as explicit `blocked_reasons`.

## iOS navigation chrome and floating tab bars

When the iOS source places a toolbar outside a `ScrollView`, the Harmony
conversion must keep that navigation chrome outside `Scroll` as well. A
toolbar inside the scroll content is a semantic regression because it
disappears after the first swipe and makes the same route unreachable.

When the source uses a floating tab capsule, the Harmony implementation may
use a custom overlay over `Tabs`, but the scrollable content must reserve the
full overlay height plus its bottom margin. The required bottom inset is the
capsule height, the bottom margin, and the navigation-indicator safe area.
Stage-1 smoke must scroll each tab to its end and verify that the last visible
row or card remains above the capsule. A screenshot that only shows the
initial page is insufficient for this check.

When the target uses a custom floating tab bar, pass its actual UITest
container ID to `ui_relationships.py --audit-viewport --tab-bar-id <id>`.
The report records the detected bounds or null when the surface is absent.
Multiple visible matches or invalid bounds are errors. The declared ID and
result are replayed against the same tree digest at visual acceptance.
This adds viewport diagnostics and preserves the comparison verdict.
For UITest trees that expose native presentations in stacking order, add
`--respect-presentation` to omit bars fully covered by a proven later
`SheetPage` or `ModalPage`. A `SheetWrapper` with a visible, bounded native
`SheetPage` child can also paint an opaque backdrop. The viewport checks use
the wrapper's own recorded background and bounds for that proof. Each cover
requires explicit native order, an opaque background, and visible fully
opaque render ancestors. The effective cover intersects the bounds of every
clipping ancestor. The report retains
the declared bar bounds alongside the effective bounds used for the viewport audit.

The same option distinguishes covered controls from true control overlap.
It records `suppressed_presentation_overlaps` for intersections where measured
bounds and native layer order establish that a visible sheet or modal fully
covers the older control. Overlap on one layer, partially visible controls,
and ambiguous coverage remain subject to the normal geometry check. Rerun
relationship reports from the original signed capture when upgrading this check.

Formal acceptance independently checks the signed target tree for clipped
controls and content occluded by a tab bar. It matches anchors to the approved
iOS tree and resolves custom bar IDs from the mounted production ArkTS covered
by the signed source fingerprint. Diagnostic report options cannot disable
this check. A later native surface must establish coverage before the check
removes an underneath control or bar from the visible region. The acceptance
receipt keeps confirmed failures with the comparison, target device and HAP.

Root-page navigation chrome is source-backed. Do not add an app title, vendor
bar, or default navigation header when the iOS root page does not render one.
Keep source toolbar actions at the same edge and preserve the source first
viewport budget so Harmony-only chrome cannot push source content below the
floating tab envelope.

## Source-backed custom geometry and ordering

SwiftUI `Shape`, `InsettableShape`, `Path`, `Canvas`, and `.path(in:)` are
source geometry obligations. When the source trigger is present, the target
must preserve the outline, curves, inner label area, gradients, typography,
and shadows with an ArkUI `Shape`/`Path`/Canvas or an equivalent custom draw
implementation. A single rounded rectangle, plain text, emoji, or Unicode
glyph is a placeholder and cannot be recorded as pixel-equivalent evidence.
If an SDK limitation prevents an exact path, the decision ledger must record
the source anchor and the measured geometry difference.

Seed data and list queries must preserve the iOS source order and stable
tie-breakers. Generated timestamps must not reverse the visible order merely
to make sample dates monotonic. Acceptance evidence should include the first
viewport order and the explicit comparator used by the Harmony store.

The converter should preserve source-backed accessibility identifiers and
labels for every toolbar and tab action. The visual report records both the
screen comparison and the end-of-scroll reachability result. Occluded final
content is a `FAIL` finding even when the initial screenshot perceptual score
does not regress.

Interactive source controls must remain interactive Harmony controls. A SwiftUI
Picker, Toggle, Button, Stepper, or `NavigationLink` cannot be emitted as a
plain `Text` node with a coordinate-only gesture. The output must expose a
button, picker, switch, or equivalent accessibility role with the source label,
selected value, and stable identifier. Stage-1 smoke must tap every P0 picker,
toggle, save action, and primary navigation action by identifier or role. A
screen that looks close but exposes only non-clickable text is a `FAIL` finding.

When the iOS baseline presents a primary action in the initial viewport, the
Harmony page must expose that action in the initial accessibility dump as well.
Do not move a sheet's primary CTA below a long `Scroll` just because the target
device has a taller logical canvas. Keep the CTA in a fixed bottom region or
reserve enough content height for it to remain visible above the safe area.
Stage-1 smoke records the first-screen action node before any swipe, then runs
the end-of-scroll check separately. A primary CTA that appears only after a
swipe is a `FAIL` finding even when the route remains reachable.

For a source `Form` picker, compare the row geometry and selected-value affordance
before comparing the option list. The Harmony dump must expose a picker or
button-equivalent role with the source label, selected value, chevron and stable
identifier. A chip grid is acceptable only when the source itself uses a
segmented or chip control. Target-only preview cards or explanatory blocks must
follow the source section order and cannot displace About, save, or primary form
content from the initial viewport.

Sheet content must be top-aligned inside the selected detent. Do not let a
short builder column be vertically centered by the sheet or `Scroll` container,
which creates a large blank region above the title and shifts the iOS content
downward. Use an explicit top-aligned wrapper or a minimum content height when
the source sheet fills the viewport. Compare the title, first section, and
bottom CTA frames against the iOS baseline before accepting the sheet.

## Navigation titles and charts

For a SwiftUI destination with `navigationTitle`, identify whether the existing
target route host owns the navigation title. Compare with the recorded native
expansion mode. In Stack navigation, verify that the route host renders the
title and that scrolling and return produce the expected states.

For Swift Charts, capture the visible axes, labels, gridlines, series layout
and scale together with the actual dataset. Verify label size on the device
if the target uses a Canvas. Include the chart's spoken summary where the source
supplies one.

For an immersive window with a transparent status bar, verify the legibility
of the system foreground against the actual app background in light, dark
and follow-system modes. The window owner should update the status bar after
an explicit app appearance change as well as on system changes in follow mode.

## F101 camera and OCR capability closure

Determine whether the approved iOS source takes a photo or continuously recognizes
text in an in-app preview. `capability_gate.py` checks the approved source anchors
against their frozen hashes and reports `source_camera_mode`. A stale or unavailable
anchor requires source evidence recovery before Stage 5 can pass.

- `module.json5` declares `ohos.permission.CAMERA` with a user-facing reason
  and an `EntryAbility` in-use scene.
- The page requests runtime permission through `abilityAccessCtrl` and shows a
  source-backed fallback when the user denies it.
- The structural check traces the permission request from the rendered scanner
  through its local methods and resolved service calls. Keep the request on the
  user action path and verify the granted and denied outcomes separately.
- For still capture, create `cameraPicker.PickerProfile` with an object literal containing the
  back camera and a writable `saveUri`. Some Harmony releases expose profile
  properties as read-only after construction, so mutating `new PickerProfile()`
  is a runtime crash pattern. Handle both synchronous and Promise failures.
- For `DataScannerViewController`, mount a live preview from the scanner route and
  feed preview frames into on-device OCR. Camera Kit can render one preview output
  to an `XComponent` surface and feed another to an `ImageReceiver`. Release the
  frame, session and surfaces on cancellation, confirmation and exit. A still-camera
  picker can be a fallback where the source allows one.
- Select a device-reported frame format and compatible preview aspect ratio.
  Use the same profile criteria before presenting the scanner and when starting
  the frame stream. If the device advertises previews but none match the frame
  decoder, preserve the scanner's existing unavailable state and fallback actions.
  Compare candidate resolutions with actual text. Where the device accepts
  multiple compatible profiles, retain a tested lower profile for a failed
  higher-resolution configuration. Copy rows with their reported stride and
  normalize camera orientation before sending a readable frame to OCR.
- Record the signed HAP digest and device with every result. For bundled images,
  verify the exact input bytes and then read the visible editor draft fields
  separately from the recognized text. For live scanning, record preview
  configuration, first delivered frame, actual recognized text and the
  confirmed editor fields as separate milestones.
- A failed camera path must leave the app alive and expose album selection,
  sample-image OCR, and manual BeanEditor entry.
- OCR distinguishes an unreadable image from an image containing no text. The
  latter remains `ERR_OCR_EMPTY` so the user can correct the image or use a
  fallback. Evidence records the actual camera result and OCR text or error.

Run permission, launch, OCR and fallbacks on the selected real device. For still
capture, verify the returned photo reaches the editor. For continuous scanning,
verify live frame recognition against known text, confirm and read back the editor
contents, then test cancellation and release. Keep each result separate. Report a
physical lens obstruction as an environmental PARTIAL even when sample or album
OCR passes. The static F101 report sets `behavior_verified` to false.

## F102/F103/F104 system-surface closure

System-surface features require host-owned evidence. An in-app preview with a
matching label does not satisfy the corresponding iOS capability.

- A service card uses `FormExtensionAbility`, a `type: "form"`
  `extensionAbility`, `ohos.extension.form` metadata, and a valid
  resource profile listing a rendered ArkTS card. Its provider must return
  binding data. The approved `service_card` structural gate requires a
  native FormKit update reachable from a provider callback or the mounted
  application. A local snapshot write or refresh token alone does not
  update the host. Verify add-to-host, render, refresh, and click-back to the app.
- A Live Activity adaptation uses `LiveFormExtensionAbility` with a
  `type: "liveForm"` extension and a registered host-safe page. The approved
  `live_form` structural gate follows the native content session from
  `onLiveFormCreate` to its rendered page through `loadContent` or
  `loadContentByName`. The extension must
  not import notification, camera, media, database, or UIAbility-only APIs.
  Apply NotificationKit where the approved capability mode selects it as
  a fallback. Host activation, the displayed session, updates, and ending
  need separate runtime evidence. The HMS LiveViewKit custom layout uses
  its own `LiveViewCardExtensionAbility`; a LiveViewKit start call does
  not establish a connection to a FormKit `LiveFormExtensionAbility`.
- Harmony shortcuts are declared through EntryAbility metadata named
  `ohos.ability.shortcuts` that points to
  `resources/base/profile/shortcuts.json`. Do not place a `shortcuts` key at
  module root on API 26. Each shortcut target carries a valid `Want` parameter
  and the EntryAbility reads `want.parameters.uri` as well as `want.uri`.
  Verify system indexing and click-back deeplink separately from static HAP
  packaging. Siri/AppIntent voice phrases have no automatic Harmony
  equivalent and remain an explicit capability gap unless a host feature is
  independently verified.
## Native symbol pairing

Use `ui_relationships.py --native-symbol-anchors --native-control-roles` when the approved iOS snapshot
contains identified images represented as native HarmonyOS symbols. The target leaf must be visible in the
approved active window with intact bounds and a matching source ID or an unambiguous native description.
Button children require an independently matched parent. Repeated symbols require a unique spatial assignment.
The normal geometry and independent appearance review still apply. The formal gate replays the symbol pairs from both trees.

## Reusing appearance judgments

When a critical finding conflicts with an original image or the native control tree, review that pair again with labeled source and target panels and the relationship report. Bind the context files by digest. Keep the first judgment and the new one. For occlusion, distinguish an entirely hidden control from a partially clipped frame, and confirm which platform has the issue before changing product layout.

An exhausted visual repair budget stops further failed repair rounds. A current assessment that passes every approved comparison on one installation can still be archived. That archive retains the exhausted repair count.

Use `lib.visual_review_reuse.reusable_reviews` before scheduling appearance reviews
or assembling their results. Compute the expected identity from the current pair,
including both images, the reviewed control trees and any additional context,
the comparison region and the rule revision. Keep the original report and its
verified execution receipt together. Reuse requires the current identity and the
report digest to match. A pair with conflicting verdicts or conflicting failure
severity needs a fresh adjudication with the disagreements recorded. An unresolved
review remains pending.

Before changing review concurrency or grouping, compare two fresh runs on the
same capture and approved scope. Use `compare_review_runs` to require complete,
digest-matched evidence and list changes to verdict or failure severity per
state. Keep benchmark output separate from the active acceptance archive.

When the reviewer disagrees with the original evidence about which device
shows a control, re-review the affected pair with both originals and a
side-by-side image labeled SOURCE iOS and TARGET HarmonyOS. Bind the labeled
image in `source_context_sha256` and archive its checked reference in
`appearance_report.review_context`. A review receipt must also bind the
approved iOS region. A contextual review still needs the original image reads
and the ordinary relationship check.

### UITest 控件角色

完整原生窗口树的业务控件、底栏和模态几何从唯一聚焦的应用窗口提取。目标状态绑定中的 bundleName 用于核对该窗口。全屏视口、原始控件路径和坐标沿用采集值。系统状态栏诊断仍从完整采集树读取系统栏几何。旧版无窗口元数据的直接控件树继续按原格式读取。

`ui_relationships.py` 生成的新报告记录 `native_presentation_matching`。同角色、同名称的鸿蒙控件分布在不同原生弹层路径时，iOS 祖先结构无法确认对应层。工具在 `unresolved` 中记录 `duplicate_across_native_presentations` 和目标候选层路径。没有其他已确认差异时，这种比较为 `UNRESOLVED`。同一层内仍可用唯一祖先结构匹配。视觉门禁按报告声明重放，历史报告沿用原匹配规则。

两端都有原生弹层时，可在 `ui_relationships.py` 使用 `--approved-source-navigation`。工具从鸿蒙原树重验整个批准谓词和活动层身份。已批准的 `present` 可以用标题文本绑定 iOS 唯一主窗口中的最后一个独立导航分支。缺少共同标题时，目标 `present` 也可明确声明控件 ID。匹配的 ID 须在 iOS 主窗口唯一、位于该分支，且两端为相同语义角色。回执记录原始树行范围、活动层和谓词摘要，以及使用的控件标识、角色和目标属性摘要。正式门禁从原件复算。截图和视口检查使用完整批准范围。证据不全或混入其他分支时返回错误。

新生成的确认弹层关系报告可以自动记录 `native_confirmation_scope`。适用条件是 iOS 唯一主窗口的单一 Popover 内有可确认标题的 Sheet，且当前批准到态谓词在鸿蒙活动 Popup 内绑定同名、启用且可点击的确认按钮。关系比较只取同一活动层内的标题、警示和动作。原图外观、已批准视口和容差按正式入口校验。缺少已批准按钮或取到了背景层，需补齐实际到态或修复实现。报告按自身记录的模式重放，历史版本沿用原计算。

用 `--diagnostic-surface IOS_NAV_IDENTIFIER HARMONY_SURFACE_TYPE` 排查弹层时，iOS 标题必须来自采集的唯一主窗口。鸿蒙有完整窗口元数据时，工具按现有原生到态规则读取活动层。多层底部面板只有在窗口中的页面和包装层焦点一致、且能确定唯一活动层时才会出报告。活动层类型须匹配指定类型，外部窗口和 UIExtension 子树排除在该诊断之外。结果用于定位局部差异，正式视觉验收继续读取批准的逐态原件。

紧凑表单可以在 `--approved-source-navigation --native-control-roles` 基础上使用 `--approved-form-pickers`。工具读验当前批准清单中该实现单元的 Picker 字段，匹配 iOS 单元格与鸿蒙同一行内的 Select，或匹配具有复合名称的原生 Button 及其标题和值子节点。两个字段显示相同的值时，按各自按钮的原树路径定位。字段缺失或重复时保留未决。鸿蒙 Select 缺少值的独立文字框时，保留该文字的几何未决项。值变化和按钮范围偏差继续报告。正式门禁根据当前批准范围和两端原树复算 `approved_form_picker_scope`，同时校验原图和完整视口。历史 Select 回执仍可重放。

当获批 Picker 绑定到鸿蒙整行 Button 时，纵向行间距采用包含对应 Picker 的 iOS Cell 原框。关系报告记录 Cell 行号和框，正式门禁从原树复算。两个实际按钮框继续用于中心位置、水平边缘、重叠与裁切。历史报告按原记录的计算版本复算。

iOS `StaticText` 与原生 `Cell` 共用矩形时，可通过 `--harmony-image` 和 `--harmony-image-sha256` 提供本次采集的目标截图。工具在同一批准画面内找到语义唯一、无其他原生控件重叠的匹配文字，在两张原图各自的原生框里提取单行高对比笔画像素，并核对两侧字形的像素相关性。相关性通过才按实际笔画框测量位置和间距。遮挡、换行、裁切、无笔画或字形无法匹配时保留未决。`rendered_text` 记录原图摘要、树定位和像素框。正式入口从同一批原始 PNG/JPEG 和原生树复算。主机需要 Pillow。该测量只补充文字关系，整页外观和视口继续使用各自的原件验收。

使用已批准的逐态范围时，可加 `--short-ideograph-ink` 提取由两个表意字组成的唯一分区标题。工具沿用单行笔画、遮挡隔离和两端像素相关性校验，并用测得的绝对坐标核对 4 pt 容差。报告记录 `single-line-ink-cjk-v2`，正式入口从两端原图重放。旧报告沿用原来的长度约束。

当 iOS 行里的文字框含前置图标，可用 `--prefix-icon-ink`。原树须显示文字之后的同层 Image、实际标识和唯一完整前置边界。仅在原图中从该边界右侧提取文字，与同名且未裁切的鸿蒙原生文字做笔画核对。图标仍参加配对和外观核对。报告记录 `single-line-ink-prefix-icon-v3`、原树图标位置和裁剪坐标。笔画不匹配保持未决，旧 v1/v2 报告沿用各自的测量规则。

活动弹层可用 `--approved-source-navigation --native-control-roles --native-composed-anchors` 回放已有原生的组合文本和绘制图形。组合文本要求 iOS 的父 `StaticText` 与鸿蒙的 `Column` 或 `Row` 有相同的组合标签和同序直接文本子节点。鸿蒙组合位置采用完整子节点框的并集，各子文本也独立测量。带有 ID 的非交互 Canvas 可用其明确语义标签，或以原生 ID 匹配活动 iOS 分支中唯一的 `Image`。同层、完整边界和原图外观校验继续适用。`native_composed_anchors` 记录用到的原树路径，正式门禁复算该字段。

新生成的关系报告使用 schema 2，整页比较和弹层诊断均识别 iOS `StaticText` 沿用最近原生 `Cell` 整行框的情况。报告在 `unresolved_horizontal_text_alignment` 保存两端框，并保留纵向位置和独立的必需控件视口检查。只存在这种未决关系时，比较结果为 `UNRESOLVED`。如果有其他已确认的差异，关系报告仍为 `FAIL`。

历史 schema 1 报告按原算法重放并核对原字节所代表的结果。旧报告声称 `PASS` 时，工具也检查整行框是否被用于文字对齐。出现共用框时保留未决，按原始树重新生成报告。

如果历史关系报告和当前规则重放结果不同，请保留原报告并从原始控件树重新生成关系报告。按批准范围重新装配比较回执。

关系比较命令可追加 `--native-control-roles`，识别 UITest 标记为可点击的文本控件，并读取显式无障碍名称。未命名的原生 `Search` 内只有一个可见且无输入值的 `SearchField` 时，可以将其 `hint` 绑定到外层 `Search` 实测边界。输入框的实测框和原始框须各自落在外层对应的框内。已有输入或显式名称继续优先。新关系报告和正式视口预检记录 `native_search_hint`。视觉门禁按该字段重放搜索框的裁剪及底栏遮挡，旧报告沿用其原提取方式。几何容差和逐态验收范围沿用原合同。

`--audit-viewport` 在同一份报告诊断首屏控件缺失、范围裁切及目标 TabBar 交叠。长度使用归一化 iOS 点。TabBar 内部控件不参与交叠诊断。交叠反映控件框，不代表已判定遮挡层材质或交互失效，须结合截图与实际点按。视觉门禁按该报告声明的模式验证结果未被篡改。

使用 `--native-control-roles --native-toggle-row-labels` 可复核 iOS 有名称的开关与 ArkUI 的同一行标签。当前批准状态的活动层里，一行须包含一个可见 Text 和一个未命名的可见 Toggle，两者须保有完整边界。装饰性图标可以同列。新报告记录 `native_toggle_row_labels: same-row-text-v2`。iOS 的 Switch 若含同名文本和唯一的同状态子 Switch，且两个直接子项的原始边界完整、横向分开并有纵向交叠，正式门禁用子 Switch 边界复算关系和视口检查。无法确认子开关的复合行判未验证。独立开关仍用自身边界，真实位置偏差和裁切继续检查。历史 v1 回执按原规则重放。

详情导航到态稳定后，可向 `ui_relationships.py` 传入 `--audit-status-bar`，核对焦点应用的原生标题栏。
自定义标题或返回键用 `--navigation-control-id <id>` 补充。报告记录同显示器的系统状态栏边界、控件原始框和可见框。
`CLIPPED` 表示原框进入状态栏区域且控件可见区域从状态栏下方开始，`INTERSECTS` 表示原框与状态栏相交，
`UNAVAILABLE` 表示缺相应几何证据。这些是诊断结果。返回是否可用由普通入口的实际点按、页面回执和视觉对照判断。

达到返修上限后，可用 `stage1_acceptance.py --kind visual --report-only` 重放已采集的报告。输出带 `report_only: true`，可明确记录逐态结果。该命令不写接受归档、最新指针或返修账本，不提供正式放行凭据。

获准复验后，需要保存同一签名包和设备上的完整失败证据时，使用 `stage1_acceptance.py --kind visual --archive-failed-recheck`，同时传入当前工程、批准 scope 和已组装报告。工具按正式规则复算，将 FAIL 回执、原 scope 和报告写入 `spec/execution/dispatch/visual/failed-rechecks/<回执摘要>/`。重复运行得到同一归档，退出码为 2，回执类型为 `execute.stage1-visual-failed-recheck`。主动验收指针、可申请的返修额度和流水线阶段门禁继续使用原账本。

### Shared capture evidence

Capture preflight and report assembly list states that bind the same target image and control tree in `shared_capture_groups`. Shared evidence across distinct pages can represent a visible parent and child or a presenting page and its sheet. The comparison still evaluates each approved source pair and region. When states of the same page have distinct source evidence, they cannot pass on one shared target image and tree.

### Refresh selected checkpoints on the same installation

Pass `--base-capture <index.json>` to `stage1_visual_report.py capture-index` and list the fresh receipts with `--arrival`. Write the result to a new path. The tool revalidates the full approved denominator, the retained evidence, the signed HAP and the target device. A changed approved scope, HAP or device requires a new capture index.
同一应用包需贯通功能和视觉验收时，向 `stage1_visual_report.py capture-index` 传入 `--expected-hap-sha256`，取已验证应用 HAP 的 SHA-256。索引及后续组装会按原生回执复核该摘要。局部重采沿用基线索引的已验证摘要。

### 源端部分缺证时的逐对判图

按同一份批准范围生成 `capture-index`。源基线和目标原生到态均通过复核的比较可先进入 `review-worklist`。索引与工作清单仍返回退出码 2，`capture_gaps` 完整列出每个未就绪状态。按 `appearance_eligible_comparisons` 统计可判范围，只为有图、树和正式到态回执且通过强制视口预检的条目准备外观判图输入。

同一冻结范围内可用部分索引作为 `--base-capture`，追加同 HAP、同设备的到态回执。源端补采后若范围摘要更新，应按新范围生成索引。已有判定只在现行的图、树、区域和判图上下文摘要复核一致时方可复用。最终验收仍要求全范围和所有比较都通过。

### 视觉返修的判图清单

完成本轮原生到态和采集索引后，可先只传 `--scope`、`--capture` 和 `--project-root` 运行 `review-worklist`。`current_review_inputs_missing` 表示可以为该项准备本轮判图输入。为每个可判的 comparison ID 记录 `rule_version`、`ios_sha256`、`harmony_sha256`、`ios_region_px` 和 `source_context_sha256`。用本轮发给判图执行者的输入生成该 JSON，字段与回执的 `review_inputs` 一致。传入控件树时，`control_tree_sha256` 按 iOS、鸿蒙顺序记录，图像判定阶段未传树时使用空数组，由关系报告独立核对两棵树。判图协议中的平台尺寸和方向字段也要保留。

```sh
python3 stage1_visual_report.py review-worklist --project-root "$project" \
  --scope "$scope" --capture "$capture" --review-inputs "$current_inputs" \
  --out "$worklist"
```

提供当前输入绑定后，默认选取同一个冻结范围的最新正式归档。需要指定历史比较时可重复传 `--prior-report`。
工具复核当前采集、判图规则、图树摘要、历史判图回执和当前控件树。按 `pending[].next_action` 处理条目：

- `restore_capture_evidence` 或 `bind_review_inputs`。先恢复原生证据或补齐当前输入绑定。
- `replay_relationship`。沿用 `reusable_appearance` 中已校验的外观回执，复算关系后重新组装当次比较。
- `review_appearance`。对缺失或冲突的外观判定补判。

已有完整复算结论的比较从 `comparisons` 复用。单次 `assemble --judgements "$worklist" "$fresh_judgements"` 可读取复用项和本轮新判定。确认同一比较 ID 仅出现一次，再执行正式视觉门禁。

对已有完整签名到态的正式比较，`review-worklist` 在检查判图输入前核对强制视口规则。
每个已证实的失败对进入 `mechanical_failures`，该对的外观判图在当前签名包上延期。
`mechanical_repair_groups` 按冻结的比较顺序，把各帧失败代码、控件和几何测量完全相同的
状态放在一起，便于同时检查这些状态。每组保留各状态的比较 ID、实现单元及双端证据摘要。
组成员的 `repair_context` 提供已批准的页面输出、源锚、宿主接线位置以及原始证据路径和摘要。
`host_inspection` 供定位遮挡来源，宿主文件修改仍按原有接线归属派发。
失败比较的 `repair_geometry` 区分 iOS 逻辑点、鸿蒙显示像素和归一化 iOS 视口点，记录观测到的
应用窗口、匹配控件和实际相交的栏位。安全区值缺少观测时为空，不可从归一化交叠值当成 `vp` 使用。
分组只表示测量相同。修复后仍需逐态取证、复算和验收。
`required_comparisons` 仍计入全部批准比较，`reviewable_comparisons` 记录原生取证就绪数，
`appearance_eligible_comparisons` 记录这一包可做外观判图的比较数。
`viewport_evidence_invalid` 需要先修复证据；派发判图时选择实际有当前绑定的条目。
`assemble` 从当前签名到态回执重算机械失败并保留该对的全部帧引用。
正式门禁归档前再次核对这些输入。失败对可以直接进入修复，另一个页面仍缺采集或判图时保留原状态。

### 双端有效配色

源图的冻结基线和目标原生到态帧可随图、树记录 `appearance_context`。
`color_scheme` 记录可观察的 `light` 或 `dark`，可另记应用内选项
`app_mode`（`system`、`light` 或 `dark`）。通过应用内真实控件和有效配色核对，
完成后恢复原选择。以应用界面在该检查点实际使用的主题为准。

机械视口失败仍按原顺序保留。其他比较遇到双端有效配色不同会标记
`appearance_context_mismatch`，只有一侧可观察时标记 `appearance_context_missing`。
两种情况都计入原验收分母，先补采对应主题的证据，再派发外观判图。
两侧均缺字段的历史证据沿用旧版协议。

双端有效配色一致时，将工作清单中对应比较的 `appearance_context`（`ios`、`harmony`）
原样写入判图输入及回执的 `review_inputs`。正式门禁从冻结范围和哈希绑定的目标到态帧
重算这项绑定，核对正式判图回执。同一有效配色下，即使应用选项不同，也可比较实际渲染。
设置选项语义、切换及持久化由相应状态断言与行为测试验证。

同一状态包含多个比较区域时，`assemble` 在缺判定的报告中保留已有的
`partial_comparisons`。把这份 BLOCKED 报告交给下一次 `review-worklist`，
工具按当前摘要和原有严格门禁逐项复验后再复用。缺失区域仍需完成判定。

需要定向补判时，给同一命令追加 `--review-receipt spec/…/appearance-group-N.receipt.json`。
可重复传入，工具会复核相邻报告的摘要。只在当前批准截图仍匹配且原失败属于单对超时时，
把 `pending[].labeled_recheck.status` 标为 `READY`。
按行中的 `recovery_for` 记录原组号，使用两张原图、标注对照图及关系报告单独判图。
补判回执保存该组号与本轮上下文摘要。下次用包含标注上下文的当前 `--review-inputs`，
同时传入原失败和补判回执，工作清单会把已派过的项标为 `ATTEMPTED`。
可按原流程组装有效判定；失败的补判保留缺项，自动派发跳过该项。
工作清单的 `READY` 表示可以调度，正式视觉结论仍由 `assemble` 和门禁核对。

对于独立的逐对判图任务，调用方可用 `lib.visual_review_reuse.prioritize_review_groups` 按历史回执的单对耗时优先发起慢任务。该排序只读取已验证的耗时，保留全部任务。判图复用仍需验证当次图像、规则和上下文的摘要。测量策略收益时，使用相同采集索引、规则和上下文，并报告判定变化及超时。

宿主可用同模块的 `review_native_groups` 并发调用判图执行器。每组按比较数量设置
时限，多比较组超时后按单项拆分重试。发生 I/O 错误的组在批次汇总保留失败记录，
其余组继续执行。判图回执记录 Codex 实际返回的模型和供应方，使用 `models` 与 `model_provider` 字段。已验证回执缺少模型归属时，沿用当前原图和原树重新由 Codex 判图。
宿主可用 `labeled_recheck_ids` 找出单对超时的比较。
补判只使用当前图像摘要匹配的原始失败回执，每项使用 Codex 单独判图一次。
同时传入两张原图、标注对照图和关系报告，记录新上下文摘要及原组号
`recovery_for`。续跑用 `attempted_labeled_rechecks` 读取已留存的补判回执。
同一输入补判仍失败时保留缺口，继续由严格门禁报告。


## Fixture persistence boundaries

An in-memory or isolated database launch flag establishes the database mode
only. Review writes reachable from page lifecycle callbacks and state observers
before declaring a UI fixture isolated: preferences, last-item snapshots, form
refreshes, reminder queues, delivered notifications and live sessions can still
use the production Ability or Application context. Record each relevant context
and destination with the fixture inputs. Retain real production service paths;
do not disable them to turn a system integration test into a rendering test.

When these paths can touch existing data, use a verified separate context or a
recoverable preservation fixture covering the actual destinations. Establish its
current baseline before running it, retain the same owner and recovery journal,
and independently read back the affected files and service state after cleanup.
A restored file hash proves restored bytes; it does not prove that its inode,
permissions, owner or timestamps were unchanged during the run. Keep an observed
write and its recovery separate from a no-change result.

A directory getter or opening Preferences can itself initialize data. For an
absence check, inspect physical paths without opening a store. A missing primary
ledger is insufficient when a companion, backup or lock file remains. Bind the
absence observation to the current sandbox and distinguish an absent application
ledger from system-wide ownership or quota. A successful read-only service guard
does not prove that a preservation arm/restore roundtrip has run.

Include test-module contexts in that inventory. An empty test UIAbility may have
its own module Preferences directory, distinct from ApplicationContext storage;
protecting the production roots does not reset that test store. Calibrate the
actual SDK paths and retain any previous test state before checking fresh
defaults. Do not delete an existing store or treat its reset values as first-run
evidence. A protection claim covers its recorded destinations, not every module
or every filesystem path in the bundle.

Use an explicitly owned Ability lifecycle for each fixture that needs one.
Sharing an empty Ability across suites can make setup and teardown ownership
ambiguous; retain native cleanup diagnostics and the original failure when this
occurs. Business case PASS counts do not admit a run whose lifecycle hook failed.
Successful termination requests alone do not establish an observed DESTROYED
event, and a later clean run does not prove the earlier SDK error's root cause.


### Production startup and unreadable-library evidence

A unit test using a test-module or different storage context does not establish
the production Ability's default startup path. For a requirement about normal
startup or isolation, launch the actual production entry with the relevant
automation setting and retain the page, storage mode and required identity.
Fault injection is applicable only when the source contract requires that fault
path or isolation distinction; it is not a new requirement for every application. A healthy isolated launch against an unchanged seed
library is weak isolation evidence because both stores may display the same data.
A distinguishable fixture, such as an unreadable disposable default library,
can show ordinary startup failing while the automated launch remains healthy.
Verify the default bytes remain intact across both paths; do not alter production
error handling to make the fixture pass.

HDC debug-sandbox read access need not permit database rename or writes. If an
authorized fault injection is rejected, stop retrying that operation or changing
permissions. Use a test-process SDK fixture in verified disposable storage when
available. Bind it to the active preservation owner and work phase, keep prior
fixture bytes, and read back the injected state before testing the production
error page. Record any cooperative-lock or no-clobber API limits honestly. A
successful fixture setup or cleanup is not itself an application assertion, and
absent disposable test directories need not be created merely to inspect them.

### Optional occlusion explanation in repair geometry

When `formal_viewport_findings` receives an explicit `repair_geometry` output,
its tab-overlap details include `occlusion_comparison`. The basis is the area
of recorded accessibility frames, not painted glyphs or screenshot opacity.
`source_covered_fraction` and `target_covered_fraction` use fractions from 0 to 1;
`covered_fraction_increase` is target minus source, not a height. Source values
are null when later source-tab evidence is unavailable. Observable source-tab
evidence that does not intersect the control instead produces numeric zero.

The existing `overlap_height` is total vertical intersection, not additional
occlusion compared with the source. The optional explanation does not change
standard findings, default relationship reports, thresholds, tolerances or
pass/fail decisions. Different recorded hit frames can affect area fractions;
the diagnostic alone neither proves a visual regression nor accepts one.

带批准的自定义底栏时，`--occupied-tab-gaps` 会按原树检查中间页签。仅当两端的同组中间页签均已独立匹配、顺序和纵向区域相符，并且实际边界完整覆盖首尾间隙时，才省略这条非相邻空隙测量。边缘漂移、真正的空隙、重排和遮挡仍照常判定。正式重放读取 `tab_gap_coverage: visible-intermediate-tab-v1`。历史报告保留原计算方式。

可用 `--native-control-roles --audit-viewport --tab-bar-id <id> --native-tab-context` 区分同名页签和栏外导航控件。自定义底栏必须由当前源码挂载，在批准的前台原树中具有唯一完整边界，并且没有后置原生层覆盖。栏内匹配使用本容器里完整且可点的按钮。按钮内可见图标可沿用 iOS 原树中的唯一 identifier，同父按钮名称和原树位置一起核对，仍按完整边界比较图标几何并独立复核外观。正式回放重验 `native_tab_context` 的容器路径、边界及匹配图标，历史报告保留原算法。

带批准的表单 Picker 时，`--picker-child-labels` 从只含一个 Row 的无名原生 Button 中读取可见、完整并已批准的字段及当前值。两个文字节点必须按实际边界分开。保留 Button 以及两个 Text 自身的测量和所选值核对。垂直间距使用已核对的 iOS Cell 和 HarmonyOS Row；目标行不完整时两端保留 Button 边界。正式重放读取 `child_labels: native-picker-row-text-v1` 并重新计算。
