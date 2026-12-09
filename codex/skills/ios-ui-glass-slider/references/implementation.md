<!-- when: 实施或验收玻璃滑块时读取 -->
<!-- topics: ios, glass-slider, arkui, compatibility -->
# 玻璃滑块：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/swiftui/slider)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-basic-components-slider/)。Slider.systemMaterial（26.0.0）原生组件预设；旧版标准滑块。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例 onChange 持续回写数值。源在松手时才提交的，接入 onChange 的 SliderChangeMode 并按 End/Click 等实际语义调用原提交，不为每一帧发起网络写入；持续显示值与已提交业务值应按源模型区分。

## 验收场景

拖动中/松手、边界与步进、读屏调节、程序赋值、禁用、低版本回退；回调次数和源提交时机一致。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
