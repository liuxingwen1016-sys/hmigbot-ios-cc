<!-- when: 实施或验收锚点玻璃气泡时读取 -->
<!-- topics: ios, anchored-popover, arkui, compatibility -->
# 锚点玻璃气泡：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/SwiftUI/View-Presentation)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-universal-attributes-popup/)。bindPopup + Placement/箭头；背景模糊按重载版本选择，systemMaterial 26.0.0。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例给出 bindPopup 的材质/模糊 options 与可见状态回写。生产仍需在实际布局完成后恢复焦点、测试 compact 适配和遮挡，不能从示例编译结论推导键盘/焦点已正确。

## 验收场景

滚动/旋转后仍跟随锚点，四边不裁切；外点和返回关闭同步状态，不能出现看不见的遮挡层。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
