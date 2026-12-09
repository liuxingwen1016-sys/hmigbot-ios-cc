---
name: ios-ui-scroll-edge
description: iOS 迁移工具专用：源 scrollEdgeEffectStyle 的 soft/hard 或内容经过固定工具栏下方时产生渐进模糊时使用，迁为鸿蒙Navigation scrollEffectOptions（26.0.0）对应标题区域；任意边缘使用非交互可读性蒙层近似。不用于列表触底回弹、overscroll 边缘特效。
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
# iOS 专用：滚动边缘材质

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 scrollEdgeEffectStyle 的 soft/hard 或内容经过固定工具栏下方时产生渐进模糊时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 先区分 soft/hard 的滚动可读性遮罩与 overscroll；Scroll.edgeEffect 是回弹/边缘特效，不是该样式的替代。
2. 标题栏范围优先 scrollEffectOptions + ScrollEffectType 的系统方案，直接按26.0.0守卫；不要假设该属性控制页面任意底边。
3. 旧版或任意固定栏用局部背景模糊/渐变蒙层近似，蒙层 hitTestBehavior(None)。linearGradientBlur 是前景模糊，不能直接套在正文上冒充背景滚动边缘。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

首屏、滚动中、停下、回到顶端的变化；边缘正文不能被前景模糊，蒙层不能挡住正文手势或工具按钮。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
