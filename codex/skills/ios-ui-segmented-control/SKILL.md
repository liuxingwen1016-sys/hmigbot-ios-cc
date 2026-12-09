---
name: ios-ui-segmented-control
description: iOS 迁移工具专用：源 Picker(.segmented) 或 UISegmentedControl 的单选共享胶囊指示器时使用，迁为鸿蒙CapsuleSegmentButtonV2（18+）；旧项目保持V1模型或用共享展示层实现。不用于根 TabView、可多选筛选 chips。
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
# iOS 专用：共享胶囊分段选择

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 Picker(.segmented) 或 UISegmentedControl 的单选共享胶囊指示器时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 复用源选择值与稳定 option ID，选中索引只是映射；动态增删选项后校正映射，不能把根导航栈装进分段控件。
2. 目标采用V2且API18+时优先 CapsuleSegmentButtonV2，通过 selectedIndex/$selectedIndex 回写同一状态。源多选应用独立 multi 控件而非此单选技能。
3. 只在实际声明支持且设备验证需要时使用组件材质参数，不能把普通胶囊动画认作光学液态融合。V1/V2不混用；低SDK自绘时只有一块可移动的展示背景，按钮保持原键盘/读屏语义。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

点击、键盘、程序切换、选项重排、禁用项和大字号；指示器与业务值同步，滑动是否选中遵循源而非自行添加。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
