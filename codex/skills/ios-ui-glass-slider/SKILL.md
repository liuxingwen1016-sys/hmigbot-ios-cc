---
name: ios-ui-glass-slider
description: iOS 迁移工具专用：源 Slider/UISlider 在系统玻璃外观下有交互滑块材质时使用，迁为鸿蒙Slider.systemMaterial（26.0.0）原生组件预设；旧版标准滑块。不用于任意进度展示、根 tab 指示器。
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
# iOS 专用：玻璃滑块

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 Slider/UISlider 在系统玻璃外观下有交互滑块材质时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 保持 min/max/step、连续更新与松手提交语义；回调使用值而不是把视觉拇指位置当业务值。不要用普通按钮拖拽重写可访问的系统 Slider。
2. 26.0.0 的 Slider.systemMaterial 参数仅作为系统材质开关，拇指视觉由组件内部预设，不能承诺 ImmersiveMaterial 的任意参数精调都会生效。
3. 新版分支不叠加会遮挡材质的自绘拇指；旧版使用原生 Slider 配色/尺寸并保留交互，版本缺口写明。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

拖动中/松手、边界与步进、读屏调节、程序赋值、禁用、低版本回退；回调次数和源提交时机一致。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
