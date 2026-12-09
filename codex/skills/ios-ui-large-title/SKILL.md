---
name: ios-ui-large-title
description: iOS 迁移工具专用：源 prefersLargeTitles、largeTitleDisplayMode 或 large 导航标题随滚动缩入栏内时使用，迁为鸿蒙Navigation.titleMode(Free) + 可滚动内容；固定 inline 对应 Mini。不用于普通正文大字号、无导航语义的标题动画。
metadata:
  type: domain
  domain: ui
  source_platform: ios
  origin: hmigbot-ios
  distribution: ios-only
  tags:
  - ios
  - arkui
  - system-style
---
# iOS 专用：大标题收缩

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 prefersLargeTitles、largeTitleDisplayMode 或 large 导航标题随滚动缩入栏内时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 读取每个 destination 的 large/inline/automatic 继承关系，区分滚动顶部展开与返回页面恢复，不能只给首屏 Text 设置大字号。
2. 复用现有 Navigation/NavDestination 标题；Free 采用系统折叠交互，源固定 inline 用 Mini。不同页面继承模式按源显式记录，避免多造一个导航栈。
3. 先确认直接滚动容器与系统标题联动，嵌套 Scroll/List 应使用框架支持的滚动绑定。标题样式近似不保证 iOS 相同阈值/弹性，按真实滚动复核。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

顶部展开、滚动折叠、下拉恢复、返回保留位置、长标题/大字号、横屏；展开和收起期间只有一个可读标题。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
