<!-- when: 实施或验收多档玻璃半模态时读取 -->
<!-- topics: ios, detent-sheet, arkui, compatibility -->
# 多档玻璃半模态：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/SwiftUI/View-Presentation)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-universal-attributes-sheet-transition/)。bindSheet + detents（11+），SheetOptions.systemMaterial（26.0.0）；旧版 blurStyle。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例允许拖动关闭，onDisappear 只同步最终显示状态。若源有未保存内容确认，把真实关闭请求交给原确认/保存流程，并在确认后执行系统 dismiss；示例没有提供可复用的自动放行策略。

## 验收场景

中/大档拖动、内容滚动冲突、键盘避让、横屏、交互禁止关闭和返回；恢复正文状态，不重复提交。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
