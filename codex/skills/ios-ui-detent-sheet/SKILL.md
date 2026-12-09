---
name: ios-ui-detent-sheet
description: iOS 迁移工具专用：源 sheet、presentationDetents 或 UISheetPresentationController 存在可拖动高度档位时使用，迁为鸿蒙bindSheet + detents（11+），SheetOptions.systemMaterial（26.0.0）；旧版 blurStyle。不用于全屏页面路由、锚点气泡。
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
# iOS 专用：多档玻璃半模态

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 sheet、presentationDetents 或 UISheetPresentationController 存在可拖动高度档位时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 将源 detents、选中高度、拖动指示、背景交互与 interactiveDismissDisabled 分开建模；不要把 medium/large 写成两个固定弹窗。
2. bindSheet 10+，detents 与 blurStyle 11+。26.0.0 分支给 SheetOptions.systemMaterial；新材质与旧 blurStyle 使用独立 options，不同时覆盖。
3. bindSheet 的显示参数与源显示状态保持同步；拖动关闭、返回键和程序关闭均回写同一 owner。源禁止交互关闭时使用实际 onWillDismiss/dismiss 协议，不用 onDisappear 追认取消许可。
4. iOS 小档内收、全高趋于不透明并非 bindSheet 自动一一复现；按源录制核对宽度与材质变化，必要时登记近似差异。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

中/大档拖动、内容滚动冲突、键盘避让、横屏、交互禁止关闭和返回；恢复正文状态，不重复提交。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
