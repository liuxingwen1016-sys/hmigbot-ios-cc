---
name: ios-ui-glass-toolbar
description: iOS 迁移工具专用：源 ToolbarItemGroup、ToolbarSpacer 或 UINavigationBar 呈现分组悬浮玻璃按钮时使用，迁为鸿蒙Navigation 标题栏局部 systemMaterial（26.0.0）；旧版标题栏模糊（11+），自定义分组背板为近似。不用于普通根底部 Tab、页面内容卡片。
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
# iOS 专用：玻璃工具栏

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 ToolbarItemGroup、ToolbarSpacer 或 UINavigationBar 呈现分组悬浮玻璃按钮时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 复用现有 Navigation/NavDestination 与返回栈；提取工具项稳定 ID、主次顺序和 ToolbarSpacer 的分组，而不是将每个按钮包一层厚玻璃。
2. 26.0.0 的 NavigationTitleOptions.systemMaterial 作用于返回键、menu 按钮和更多菜单背板，不会把整个标题区自动变成一块悬浮玻璃。需要分离胶囊组时由实际标题栏 owner 实现 Builder 分组。
3. 兼容分支用 backgroundBlurStyle；保留按钮可点击区域和溢出菜单。不要为材质重新创建导航容器或移动返回按钮。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

返回、更多菜单和每组动作只触发一次；横竖屏与大字号仍可达；逐组核对悬浮间距和背景，整栏有 blur 不代表分组已实现。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
