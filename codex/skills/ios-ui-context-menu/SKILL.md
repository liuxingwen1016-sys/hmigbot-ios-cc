---
name: ios-ui-context-menu
description: iOS 迁移工具专用：源 contextMenu(menuItems:preview:)、UIContextMenuInteraction 或长按浮起预览菜单时使用，迁为鸿蒙bindContextMenu + preview（11+），ContextMenuOptions.systemMaterial 26.0.0。不用于普通点击气泡、固定页面按钮栏。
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
# iOS 专用：带预览上下文菜单

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 contextMenu(menuItems:preview:)、UIContextMenuInteraction 或长按浮起预览菜单时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 绑定原列表项稳定 ID，菜单动作读取该项而非随滚动变化的 index。预览只读，不启动提交/删除等副作用。
2. 用 LongPress 与 IMAGE/自定义 preview；右键触发不会显示 preview，启用 preview 时箭头也有限制，不能把桌面右键结果当作手机预览验证。
3. 原生材质接入 ContextMenuOptions，普通背景/描边可能由系统材质接管。低版本分支用背景模糊，保留 destructive 角色、禁用态、子菜单和取消语义。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

长按浮起与取消、列表重排后目标、每个动作、禁用动作、读屏；预览期间业务数据不改变。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
