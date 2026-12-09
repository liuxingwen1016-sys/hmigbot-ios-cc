---
name: ios-ui-native-text-selection-menu
description: 迁移 UIKit UITextViewDelegate 编辑菜单，保留多行或富文本宿主、系统剪切粘贴和应用选区动作。
metadata:
  type: domain
  domain: ui
  source_platform: ios
  origin: hmigbot-ios
  distribution: ios-only
---
# 多行文本选区菜单

先确定实际渲染的文本宿主和原选区语义。按 [实施与验收](references/implementation.md) 把 [选区菜单适配](assets/TextSelectionMenu.ets) 挂在 TextArea 或 RichEditor 本身。
