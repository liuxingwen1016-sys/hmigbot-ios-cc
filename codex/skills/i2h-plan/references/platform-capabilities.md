<!-- when: 准备或重放 Plan 平台能力选择 -->
<!-- topics: Capability discovery, source digests, AC binding -->

# 平台能力计划

平台能力计划记录本次迁移选定的目标实现和验收条款。它与 UI 交付清单分别冻结，共用已有 Plan 审批。源能力来自 Spec 标记已绑定的 `spec/.i2h/resources-inventory.json` 和当前原生文件字节。

## 发现和选择

```bash
python3 .agents/skills/i2h-plan/scripts/validate_platform_capabilities.py discover --project-root .
```

对发现的每个类型填写一条记录，并在审批摘要中列出所选实现及依据。发现范围基于冻结资源清单中的 Swift、Objective-C 和 Objective-C++ 文件，规则覆盖以下类型。其余平台能力继续按规格和切片验收。

| 类型 | 可选目标实现 |
| --- | --- |
| `camera_ocr` | `live_text` 或 `still_photo`，由源调用决定 |
| `live_activity` | `live_form` 或 `completion_notification` |
| `widget` | `service_card` 或 `shared_snapshot` |
| `shortcut` | `system_shortcut` 或 `shared_route` |

文件路径为 `spec/baseline/plans/platform-capabilities.json`。使用 JSON 对象，字段如下。

冻结源含静态 UIApplicationShortcutItems 或实际动态 UIApplicationShortcutItem 时，使用独立的 home_screen_quick_actions 能力行。launcher_shortcut 模式使用 [应用图标快捷操作](../../ios-ui-home-screen-quick-actions/SKILL.md)，绑定实际 UIAbility。冷启动和运行中均须读取经批准的快捷操作参数。shared_route 需要项目批准等效入口。Siri App Shortcuts 仍使用 shortcut 能力行。

| 字段 | 内容 |
| --- | --- |
| `schema_version` | `1` |
| `source_inventory_sha256` | 发现命令输出的资源清单摘要 |
| `capabilities` | 按下表填写，每种已发现类型恰好一条。只有已校验的发现结果为空时，该列表为空 |

| 每条能力的字段 | 内容 |
| --- | --- |
| `kind`、`mode` | 发现的类型和经过审批的目标实现 |
| `source_evidence` | 发现结果中的文件引用及摘要，形如 `{"file":"App/Scanner.swift","sha256":"<64 hex>"}` |
| `requirement_ids` | 覆盖该能力的现行 AC ID 列表，复用原 ID |
| `entry` | 目标 ArkTS 入口的生产相对路径和声明符号，形如 `{"file":"entry/src/main/ets/pages/Scanner.ets","symbol":"Scanner"}` |
| `uri` | 可选字段，记录 `shared_route` 实际约定的字面 URI，如 `sample://recipes/current` |

已发现的实时文本扫描保留实时模式。只配置条码的扫描不计入文本 OCR。无法确认扫描类型时回查配置与结果处理。原生证据缺失、源文件内容变化或规范被移除时，按原流程处理源范围和审批。已有的能力替代决定仍需在对应的源 AC 下保留并验收。

## 审批和续跑

```bash
python3 .agents/skills/i2h-plan/scripts/validate_platform_capabilities.py validate --project-root .
```

候选验证从当前功能规格和切片导出 AC。Plan 收口时，使用已有生成器写出需求索引，将能力计划和 `spec/.i2h/requirements-index.json` 加入同一 Plan 完成标记的 artifacts。

```bash
python3 .agents/skills/i2h-plan/scripts/validate_platform_capabilities.py verify --project-root .
```

`verify` 校验 Plan 文件、需求索引和当前输入的关联。它也重放源文件摘要与能力发现，阻断省略已发现能力、引用过期锚点或使用未绑定的计划。Execute 消费已审批的类型与实现。结构回执和设备行为验收分别记录。旧工程的能力计划由已有约定保留，已绑定的失败回执仍然影响续跑。

## 系统表面和独立窗口

新 Spec 资源清单包含 `system_surface_discovery: 1` 时，发现入口识别有框架来源的 WidgetKit ControlWidget、AppIntents 片段和有证据的独立场景启动。历史清单按原发现口径重放。

| 源类型 | 可审批方案 | Plan 额外字段 |
| --- | --- | --- |
| `system_control` | `service_card` 或 `shared_route` | `surface_adaptation` 分别写 `service_card_replacement` 或 `in_app_replacement` |
| `intent_snippet` | `shared_route` | `surface_adaptation: in_app_replacement` |
| `independent_scene` | `multiton_scene` 或 `shared_route` | multiton 增加 `scene_launcher`，结构与 `entry` 相同；共享路由写 `surface_adaptation: single_window_replacement` |

系统控件的服务卡按真实 Form 注册、Provider、更新和事件能力检查。片段的应用内替代路径按实际业务入口检查。小艺意图 UI 扩展有官方接口，需要按意图域、实际入口、交互及发布资格独立取证，已有 shared_route 的结构回执仅覆盖应用内替代。替代范围和保留行为写入关联的批准 AC。

独立窗口的 `entry` 绑定实际 `multiton` UIAbility，`scene_launcher` 绑定发起入口。工具当前验证 entry 模块中实际 SDK Ability/Context 的启动调用，使用本应用 bundleName、moduleName、abilityName 和 parameters，检查冷启动读参及实际注册内容页。按真实使用测试两实例并存、互相独立、关闭及复入状态。仅用于普通根容器的 WindowGroup 沿用原窗口方案。

- [Apple WindowGroup](https://developer.apple.com/documentation/swiftui/windowgroup)
- [Apple ControlWidget](https://developer.apple.com/documentation/widgetkit/controlwidget)
- [Apple ShowsSnippetView](https://developer.apple.com/documentation/appintents/showssnippetview)
- [HarmonyOS UIAbility 启动模式](https://developer.huawei.com/consumer/en/doc/HarmonyOS-Guides/uiability-launch-type/)
- [HarmonyOS 意图 UI 扩展](https://developer.huawei.com/consumer/en/doc/harmonyos-references-V14/intents-arkts-api-insightintent-uiextension-V14/)

## 锁屏卡片与小艺窗口

锁屏体验通过明确批准的 `lock_screen_card` 模式规划。源为系统 ControlWidget，或冻结的 WidgetKit 配置明确支持锁屏相关的 accessory family。指定 `form_name`、`surface_adaptation: lock_screen_card_replacement`、`lock_screen_content: approved_public_only`，并把 `entry` 绑定到该卡片注册的 ArkTS provider。方案明确公开内容、动作、需要认证的应用内去向以及关闭和返回行为。该模式的先决条件包括 API 18、受支持的手机／平板、锁屏卡片权益和手动签名 Profile。锁屏卡片提供公开信息和批准操作，控制中心、操作按钮与锁屏相机的原系统入口各自核对。

AppIntents 片段可以选择 `intent_ui_extension`，并填写 `surface_adaptation: celia_window_replacement`。在批准 AC 中确认该 App、意图垂域和接口允许使用窗口模式。附 `intent` 对象，含 `name`、`domain`、三段 `version`、`official_reference`。`entry` 是生产 InsightIntentExecutor。该模式使用配置文件版 Intent API，在 entry 模块注册 `insightIntentUI`。保留参数、页面和退出路径；小艺宿主的 UI 生命周期按其平台契约验证。应用使用范围和设备验证作为独立回执。

Execute 实现与样例见[官方系统入口](../../i2h-execute/references/official-system-surfaces.md)。

- [华为锁屏卡片](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-guides/arkts-ui-lockscreen-form-development/)
- [华为配置文件版意图](https://developer.huawei.com/consumer/en/doc/harmonyos-guides/insight-intent-config-development/)
- [Apple 锁屏和系统控件](https://developer.apple.com/documentation/WidgetKit/Creating-controls-to-perform-actions-across-the-system)

### 锁屏相机和 iPadOS 命令菜单

新 Spec 的系统发现版本 2 单独识别 Apple `LockedCameraCaptureExtension` 和 iPadOS 系统命令菜单。Plan 必须明确记录平台替代。历史发现版本沿用已有的能力范围。

- `locked_camera` 可选择 `foreground_camera_picker`，并写明 `surface_adaptation: after_unlock_camera_replacement`。计划绑定已注册前台 UIAbility 的实际页面入口，使用 CameraKit 的 CameraPicker（API 11+）。调用需来自用户点击，按目标 SDK 显式配置 PickerProfile。受控替代在应用已打开后执行，实际上下文、拍摄、返回、权限和保存策略由当前签名包验证。[Apple 锁屏相机](https://developer.apple.com/documentation/LockedCameraCapture/Creating-a-camera-experience-for-the-Lock-Screen) · [华为 CameraPicker](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/js-apis-camerapicker/)
- `ipad_menu_bar` 可选择 `in_app_command_menu`，并写明 `surface_adaptation: in_app_menu_replacement`。Plan 绑定实际已注册前台页，可使用 `bindMenu` 数组和本页非空动作处理函数。批准说明对应的命令、状态、键盘语义和可访问性。系统级宿主和快捷键需专项验收。[Apple SwiftUI 系统菜单](https://developer.apple.com/documentation/swiftui/building-and-customizing-the-menu-bar-with-swiftui) · [Apple UIKit 系统菜单](https://developer.apple.com/documentation/uikit/adding-menus-and-shortcuts-to-the-menu-bar-and-user-interface?changes=_9_5&language=objc)

现有锁屏卡片模式处理经批准的公开内容，需要相应权益和手动 Profile。[华为锁屏卡片](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-guides/arkts-ui-lockscreen-form-development/)
