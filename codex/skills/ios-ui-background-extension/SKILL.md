---
name: ios-ui-background-extension
description: iOS 迁移工具专用：源 backgroundExtensionEffect 或系统侧栏下方的相邻装饰图像镜像模糊延展时使用，迁为鸿蒙同一装饰资源的边缘裁剪 + 镜像 + blur + clip，组合近似。不用于普通安全区填色、图片本身的缩放、复制交互正文。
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
# iOS 专用：背景镜像延展

归属为 HMigBot iOS 工具独有的迁移配方；所用 HarmonyOS 能力本身不专属于 iOS。

源 backgroundExtensionEffect 或系统侧栏下方的相邻装饰图像镜像模糊延展时，读取已绑定的源原图、行为及运行配置。源码只使用标准控件也可能继承系统新外观；静态截图不证明动态交互。只在原任务写权内实施，公共容器由其原 owner 接线。

## 实施要点

1. 该效果延展的是装饰背景，不能移动或复制真实页面正文来填满安全区。镜像层不参与命中、焦点或读屏。
2. 复用原图片资源，由实际边界和可见裁剪确定延展片区；在独立装饰层镜像和模糊，clip 到侧栏/边缘区域。示例图片是演示资产，不是产品占位。
3. 本轮未证实 ArkUI 存在与 backgroundExtensionEffect 一一对应的接口。只在大屏确有侧栏时实现，紧凑布局回到原布局；不能为此强制平板导航。

按所选编译 SDK 声明和最低运行版本选路径。API 26.0.0 不等于所有 HarmonyOS 6；兼容版本低于26时，新构造器/参数放在 `deviceInfo.apiAvailable('26.0.0')` 的直接 if 分支中。编译 SDK 缺少声明时，生成无新接口导入的兼容文件。保留项目 V1/V2 状态模型，不为局部材质升级整个应用。

实施前读 [对应关系和验证](references/implementation.md)；[独立演示页](assets/Example.ets) 只作接线起点，接入时移除 @Entry、演示正文并使用现有文案、资源与状态。

## 验证与交付

边缘接缝、窗口伸缩、图片更新、深浅色和内存；主体构图未改变，读屏不重复图片/控件，装饰层不拦截操作。

在原 brief 记录源锚点/场景、实际实现 owner、SDK 路径、近似差异及 generated/compiled/behavior/visual 各项证据。编译不证明系统材质在目标设备的光学效果；未执行的视觉项保留未验证。
