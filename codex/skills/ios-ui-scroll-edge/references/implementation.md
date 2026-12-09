<!-- when: 实施或验收滚动边缘材质时读取 -->
<!-- topics: ios, scroll-edge, arkui, compatibility -->
# 滚动边缘材质：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/swiftui/scrolledgeeffectstyle)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-basic-components-navigation/)。Navigation scrollEffectOptions（26.0.0）对应标题区域；任意边缘使用非交互可读性蒙层近似。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例的 GRADUAL_BLUR 限于系统标题栏，兼容分支是固定背景模糊。soft/hard 对应的空间衰减和透明度需要按源观察选择，不能把这两条示例分支分别命名为严格相等的 soft/hard。

## 验收场景

首屏、滚动中、停下、回到顶端的变化；边缘正文不能被前景模糊，蒙层不能挡住正文手势或工具按钮。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
