---
name: ios-ui-native-form
description: 迁移 SwiftUI 原生 Form 的分组、行布局与交互。用于设置、编辑、筛选等含原生 Form 的视图，兼顾 Section、有条件的行、自定义方位和系统默认样式。
metadata:
  type: domain
  domain: ui
  source_platform: ios
  origin: hmigbot-ios
  distribution: ios-only
---
# SwiftUI Form 对齐

1. 从 `native_form` 读取作用域、Section 次序、显式修饰符和条件控件。用本页的 `form_layout` 从同态原图原树补齐卡片外框、标题、行、间距和轮廓。历史测量只对绑定状态生效。
2. 用共享滚动表单和区段外框承接几何，保留 ArkUI 输入、选择器、开关及焦点、回写和滚动行为。普通 Form、显式系统分组和应用自定义式样分别使用对应证据。Sheet 的外壳、档位和关闭继续由批准的宿主实现。
3. 将批准的 Frame ID 挂到真实布局节点，并在同一签名包上检查尺寸和圆角轮廓。读 [实施规则](references/implementation.md) 和 [验收取证](references/verification.md)。按目标 SDK 和现有状态模型选择实现，复用 [可参数化示例](assets/NativeFormLayout.ets) 的布局分工。
