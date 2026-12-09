# 分栏与侧栏

- Spec 分别记录 sidebar、content、detail 的 owner 和可访问名称、选择 ID、展开隐藏与恢复、返回去向、布局切换条件。源码构造及显式样式优先，系统行为用同态设备证据。仅凭类名无法确定 UIKit 的实际栏数。
- 两栏用共享组件和业务拥有的 NavPathStack。把二栏允许的设备宽度、起始侧及栏宽写入 Plan；只有证据支持动态折叠才选 Auto，保留折叠前后的选中 ID 和导航栈。ArkUI 的 Auto 默认阈值是鸿蒙行为，需要按项目确认。
- 三栏同时可见时，保留独立 sidebar、content、detail 状态及顺序。可用 ThreeColumnNavigation 装配三个实际内容插槽，窄屏用同一业务状态驱动 Navigation 栈。按项目证据传入宽度、间隙和宽屏条件。栏目没有可核实证据时继续待证。
- Execute 通过首包分别实测窄屏进入、返回、宽屏侧栏切换、栏宽和左右顺序、切设备姿态后选择保持。Verify 对每个批准状态分别验收。
- [Apple NavigationSplitView](https://developer.apple.com/documentation/swiftui/navigationsplitview)
- [Apple UISplitViewController](https://developer.apple.com/documentation/uikit/uisplitviewcontroller)
- [HarmonyOS Navigation](https://developer.huawei.com/consumer/en/doc/harmonyos-references/ts-basic-components-navigation/)
