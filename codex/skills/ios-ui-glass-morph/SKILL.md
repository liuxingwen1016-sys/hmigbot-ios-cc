---
name: ios-ui-glass-morph
description: iOS 迁移工具专用：源 GlassEffectContainer、glassEffectID 或 glassEffectUnion 存在玻璃形状过渡/融合时使用，迁为鸿蒙geometryTransition + animateTo + transition 近似共享元素；多形状液态融合无直接等价证明。不用于仅改变文字颜色、普通页面无共享元素切换。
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
# iOS 专用：玻璃共享形变

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 GlassEffectContainer、glassEffectID 或 glassEffectUnion 存在玻璃形状过渡/融合时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 先判定源是同一元素的大小/位置/圆角过渡，还是多个玻璃形状拓扑融合；后者不能仅靠 geometryTransition 记为等价。
2. geometryTransition 的实际共享几何需 animateTo 配合，不能用 .animation 替代。进出节点都带 transition，避免退出节点立即销毁；一个 ID 只绑定一对进出节点，不给嵌套后代复用。
3. 状态仍由原 owner 保存，缩放/位移只展示；同一动画中断、连续切换与退出清理需验证。源要求多形状融合时保留差异 finding，按既有产品取舍采用组合近似，不宣称流体折射等价。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

一对元素连续正反切换、快速重复、页面退出和减少动效；位置/尺寸/圆角连续，内容不重复点击，未实现的融合保留未验证/近似。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
