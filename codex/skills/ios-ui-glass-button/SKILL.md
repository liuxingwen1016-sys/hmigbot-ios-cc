---
name: ios-ui-glass-button
description: iOS 迁移工具专用：源 buttonStyle(.glass/.glassProminent) 或具交互玻璃背板的独立按钮时使用，迁为鸿蒙Button 背景模糊、胶囊描边及按压反馈组合近似；不宣称光学等价。不用于菜单、Toggle 开关、整页卡片。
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
# iOS 专用：玻璃按钮

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 buttonStyle(.glass/.glassProminent) 或具交互玻璃背板的独立按钮时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

优先走当前 [原生按钮共享样式与局部样例](../i2h-execute/references/ios-style-recipes.md#带玻璃边缘的原生按钮)。已有正式批准的按钮外壳样例按 `glass_button_approvals` 接入。将本技能的原生行为、形状和版本检查应用到同一按钮上。

1. 优先保留原 Button 的动作、role、disabled、loading 和 accessibilityLabel，仅替换背板。玻璃应在背景层，文字和图标保持清晰。
2. 示例是 Button + backgroundBlurStyle 的兼容组合，不证明任意 Button 都支持原生 systemMaterial。实际 SDK 与官方组件适配表证实支持后才能选该组件的系统材质。
3. 按压只改展示缩放/高光，不更改业务状态；Up 与 Cancel 都复位。源 prominent 的强调色与普通玻璃按钮分别实现，尺寸从源和主题资源取值。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

点击、长按取消、移出触区、禁用及连续点击；按下/释放文字清晰，动作次数与源一致。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
