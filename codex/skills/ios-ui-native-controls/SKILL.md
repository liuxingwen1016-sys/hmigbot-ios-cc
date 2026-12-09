---
name: ios-ui-native-controls
description: 按源语义迁移 iOS 原生列表、滚动、导航、文本输入、日期选择、菜单、确认和进度反馈。适用于结构化 Spec 或正式派发命中相应原生控件时。
metadata:
  type: domain
  domain: ui
  source_platform: ios
  origin: hmigbot-ios
  distribution: ios-only
---
# iOS 原生控件对齐

按派发中的 trigger_id 读取 [控件实施规则](references/implementation.md)，选择当前 SDK 可用的 ArkUI 接口。当前任务的原图、原树、主题、窗口和宿主决定样式及实际边界。源状态和行为归属继续沿用页面合同。

输入和进度反馈的 [组合样例](assets/NativeFieldAndProgress.ets) 演示受控内容、回写与线性或不确定反馈。生产项目依据源语义选择分支和参数。已有悬浮 Tab、Form、玻璃工具栏及箭头弹层使用各自的正式专项。
