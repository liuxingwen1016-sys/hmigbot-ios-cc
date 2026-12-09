---
name: arkts-floating-tabbar
description: iOS 迁移工具专用：将 iOS TabView、UITabBar 的悬浮胶囊、半透明玻璃与选中切换体验迁为 ArkUI 底部标签栏。源截图或交互证据出现 Liquid Glass、悬浮 TabBar、玻璃滑块时使用；按 SDK 选择 barFloatingStyle 与沉浸光感或兼容模糊方案。不要用于普通页面路由、顶部分类标签或全局主题改造。
metadata:
  type: domain
  domain: ui
  source_platform: ios
  origin: hmigbot-ios
  distribution: ios-only
  tags:
  - ios
  - arkui
  - tabs
  - floating
  - liquid-glass
---
# iOS 专用：悬浮玻璃底部标签栏

## 核心选择

沿用 [当前悬浮栏交付规格](../i2h-execute/references/ios-floating-tabbar.md)，按经批准的 `tab_surface` 与真实源原件选择原生、展示层补齐或兼容胶囊。原生与兼容样板可复用，当前签名帧中的遮挡、切换和着色各自核验。复用已有根容器与路由、项目状态模型和最低运行版本。

- 有源截图时，读取原图和对应运行配置；单张图证明静态悬浮、材质和选中态，动态轨迹来自交互回放。源码仅有 `TabView` 也检查系统默认外观，不能用“没写玻璃 API”判定源无效果。
- 分别认领三项：悬浮几何、背景材质、选中交互。系统材质的可交互形变不能直接证明存在跨页签移动的选中胶囊。
- 仅修改任务 ownership 内的根容器或公共组件。页面作者没有根写权时，把共享标签栏要求交原 Base/根 owner，避免各页各造一条导航栏。

## 版本与实施

先读目标产品的 compile/target/compatibleSdkVersion 和选中 SDK 声明。使用 API level，不能把“所有 HarmonyOS 6”视为 API 26。

| 条件 | 采用方案 | 必读材料 |
|---|---|---|
| 编译声明有 API 26 接口，运行版本满足 | 系统悬浮栏 + 局部沉浸光感 | [原生方案](references/native-26.md) |
| 编译有 API 26，最低运行版本低于 26 | 原生方案置于`deviceInfo.apiAvailable('26.0.0')` 的直接 if 守卫内，旧版本走兼容分支；新 API 对象延迟创建 | [原生方案](references/native-26.md)、[兼容方案](references/compatibility.md) |
| 编译 SDK 没有 API 26 声明 | 生成兼容文件，不导入或引用新接口 | [兼容方案](references/compatibility.md) |

1. 使用原有 tab ID、顺序、选中状态、页面实例和每标签导航栈。点击、深链及程序切换写回同一权威状态；额外的动画进度仅作展示输入。
2. 原生分支同时设置 `barOverlap(true)`、`vertical(false)`、`BarPosition.End`；该分支移除遮挡材质的栏背景和模糊。兼容分支独立配置模糊，不共用一条会覆盖原生材质的修饰链。
3. 从源原图确定栏宽、边距、胶囊形状和内容避让，沿项目资源协议写入主题值。源未使用操作手偏置时保留居中布局；不默认打开 adaptToHandedness。
4. 保留内容区原有滑动策略。`scrollable(false)` 不负责选中滑块动画；`animationMode` 负责内容切换时序。仅在源允许内容滑动且实际需要自定义逐帧联动时接入 API 23 的 `onContentDidScroll`。
5. 按 [视觉和行为核验](references/verification.md) 核对三项结果。源要求共享胶囊但系统样式未提供时，由根 owner 补展示层滑块；不能以仅变字色结算该要求。

## 使用样板与交付

[版本守卫样板](assets/FloatingTabsExample.ets) 演示编译 SDK 26 的两条修饰链；[兼容样板](assets/BlurTabsExample.ets) 无 API 26 引用。它们是独立演示页，接入时替换正文、文案和主题资源，保留产品已有状态模型及 V1/V2 体系，不把示例页、占位正文或 @Entry 再次嵌入产品。

在原任务 brief 中记录源证据、根 owner、编译/兼容 API、选中路径与回退差异、三项要求的实现位置，以及 generated/compiled/behavior/visual 各自证据。编译和结构通过不替代动态视觉验收。仅按当前已授权测试范围取证；未运行项保持未验证。
