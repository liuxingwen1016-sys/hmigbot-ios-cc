<!-- when: 选择原生API26路径 -->
<!-- topics: API26, barFloatingStyle, ImmersiveMaterial, HDS -->

# 原生悬浮与沉浸光感

仅在选中的 SDK 实际包含 `FloatingTabBarStyle`、`TabsAttribute.barFloatingStyle` 和 `uiMaterial.ImmersiveMaterial` 时使用本方案。

## 默认组合

采用标准 ArkUI `Tabs`，显式配置底部、横向、重叠，再局部设置悬浮材质。起步使用系统 THIN 档、applyShadow 与 interactive；源需要更高透明度时再调 ULTRA_THIN。lightEffect 是材质光感反馈，不是选中胶囊的位移控制器。

实际签名见选中 SDK 的 `ets/component/tabs.d.ts` 与 `ets/api/@ohos.arkui.uiMaterial.d.ts`。从 `@kit.ArkUI` 导入 `uiMaterial`。

- ArkUI 的 `barFloatingStyle` 和 ImmersiveMaterial 起于 API **26.0.0**。
- 生效前提是 `barOverlap(true)`、`vertical(false)`、`BarPosition.End`。栏与页面仍需核对安全区和末项可达性。
- 标准 ArkUI `FloatingTabBarStyle.barWidth` 的字段为 `smallBarWidth / mediumBarWidth / largeBarWidth`；`barSideMargin`、`barBottomMargin` 不使用百分比。按当前声明确认字段，不抄 HDS 的 `smallWidth / mediumWidth / largeWidth`。
- `maskColor / maskHeight` 是蒙层配置，不能充当玻璃背板。
- 原生分支不再设置 `barBackgroundColor`、`barBackgroundBlurStyle`、`barBackgroundEffect`；这些来自旧普通 Tabs 的修饰符需要在该分支移除。不要把页面本身的正常背景误删。
- 新材质的构造放在版本满足后的执行路径。最低运行版本不足 26 时按兼容样板分流，在实际最低版本检验模块加载和切换；只用编译 SDK 26 不能证明旧版本可运行。
- 读取现有材质开关。如果应用明确禁用了沉浸光感，记录并采用局部兼容模糊；不要为了此栏打开全局开关影响其他页面。
- 材质按设备能力分档。当前 SDK 若实际提供 `isImmersiveMaterialSupported` 等查询，再用其判断；文档较新但安装 SDK 尚无声明时不生成不存在的调用。无设备证据不能承诺折射、高光完全一致。

## 与 HDS 分开

`HdsTabs` 属于 `@kit.UIDesignKit`，浮动样式可起于 6.1.0(23)，字段包含 `systemMaterialEffect`，不是本技能标准 ArkUI 方案的同一接口。现有项目已采用 HDS 时按它自己的 SDK/依赖续作；普通 ArkUI 项目不为这个视觉效果默认引入 UIDesignKit。

## 交互边界

标签文字/图标可保持现有 CustomBuilder；优先复用项目已采用的 BottomTabBarStyle。原生材质不保证自定义标签获得 iOS 式共享选中滑块，运行观察决定是否补展示层。补滑块时只让一个背景在项目现有选中状态之间运动，不同时维护第二套 tab 路由。

`onContentDidScroll` 是内容翻页回调，不是对标签栏按压/拖动的通用手势回调。保持 `.scrollable(false)` 的源行为时，不为“开启流体”盲目打开页面横滑。`animationMode` 不是液态玻璃开关。

## 官方依据

- [Tabs：barFloatingStyle、onContentDidScroll](https://developer.huawei.com/consumer/cn/doc/doccenter-references/api/ts-container-tabs/)
- [uiMaterial 系统材质](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/arkts-apis-uimaterial/)
- [组件级沉浸光感](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/arkts-immersive-light-sense-component-adaptation/)
- [HDS 浮动标签栏，供区分接口](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/ui-design-hds-tabs-bar-floating/)
- [Apple：标准 TabView 新外观](https://developer.apple.com/videos/play/wwdc2025/323/)

以上是来源指针，SDK 实际声明与所选工程编译结果分别核对；静态样板不是官方组件代码或设备实测。

版本保护使用字面量 `if (deviceInfo.apiAvailable('26.0.0'))`，新接口调用和材质构造放在该 if 分支内部；不要只在外层保护一个未标注版本的辅助 Builder。`apiAvailable` 由 API26 编译器用于兼容保护，较低编译 SDK 采用独立兼容文件。参见 [官方 API 兼容性保护](https://developer.huawei.com/consumer/cn/doc/harmonyos-releases/arkts-api-compatibility-warning-elim/)。
