---
name: ios-ui-anchored-popover
description: iOS 迁移工具专用：源 popover 或 UIPopoverPresentationController 锚定某个触发控件时使用，迁为鸿蒙bindPopup + Placement/箭头；背景模糊按重载版本选择，systemMaterial 26.0.0。不用于底部 detent sheet、长按上下文菜单。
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
# iOS 专用：锚点玻璃气泡

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 popover 或 UIPopoverPresentationController 锚定某个触发控件时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 让 bindPopup 挂在真实触发控件上，使用 placement 与边缘避让，不保存屏幕绝对坐标。区分源 compact size class 下自动转 sheet 的行为。
2. 通过 onStateChange 同步外点关闭和程序关闭，保留焦点回到触发项、读屏顺序及键盘退出。
3. PopupOptions/CustomPopupOptions 的 blur 起始版本不同；核对实际重载。示例采用编译 SDK 26、兼容 API24，native options 与 blur options 分支独立。箭头与系统光学变化需实测。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

滚动/旋转后仍跟随锚点，四边不裁切；外点和返回关闭同步状态，不能出现看不见的遮挡层。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
