---
name: ios-ui-glass-switch
description: iOS 迁移工具专用：源 Toggle/UISwitch 的玻璃滑块与交互材质需要迁移时使用，迁为鸿蒙ToggleType.Switch + systemMaterial（26.0.0）；旧版原生开关。不用于checkbox、多选标签、普通按钮。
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
# iOS 专用：玻璃开关

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 Toggle/UISwitch 的玻璃滑块与交互材质需要迁移时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 保留唯一 Bool owner、禁用态、异步写入失败回滚与读屏名称。用户点击和程序改值走同一状态，不能只移动装饰滑块。
2. 26.0.0 材质对 ToggleType.Switch 使用组件内部预设；传入参数是开关标记，switchPointColor 还可能改变点光源颜色，不能随意把颜色参数当作背景光学值。
3. ToggleType.Checkbox 当前没有相同系统材质效果，不把该路径推广到勾选框。低版分支保留原生开关与源配色；系统算力/偏好变化按真实设备记录。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

开/关、快速重复、禁用、程序改值、失败回滚、读屏及低版本；原生材质差异与业务验证分开。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
