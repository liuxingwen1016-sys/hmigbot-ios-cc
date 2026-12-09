<!-- when: 实施或验收共享胶囊分段选择时读取 -->
<!-- topics: ios, segmented-control, arkui, compatibility -->
# 共享胶囊分段选择：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/swiftui/segmentedpickerstyle)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ohos-arkui-advanced-segmentbuttonv2/)。CapsuleSegmentButtonV2（18+）；旧项目保持V1模型或用共享展示层实现。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例直接使用 selectedIndex 与 $selectedIndex 回写，适用于 V2。真实数据应另有稳定 ID 数组，将业务值和控件索引互相映射；业务对非法/禁用选项的限制应在同一 owner 中应用。

## 验收场景

点击、键盘、程序切换、选项重排、禁用项和大字号；指示器与业务值同步，滑动是否选中遵循源而非自行添加。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
