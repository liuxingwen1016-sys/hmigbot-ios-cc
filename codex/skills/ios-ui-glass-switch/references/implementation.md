<!-- when: 实施或验收玻璃开关时读取 -->
<!-- topics: ios, glass-switch, arkui, compatibility -->
# 玻璃开关：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/swiftui/toggle)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-basic-components-toggle/)。ToggleType.Switch + systemMaterial（26.0.0）；旧版原生开关。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例 isOnValue 避开 CustomComponent 的 enabled 属性名，并演示纯本地 Bool 回写。异步开关应复用源请求状态、失败回滚和禁用策略；系统材质不改变这些业务约束。

## 验收场景

开/关、快速重复、禁用、程序改值、失败回滚、读屏及低版本；原生材质差异与业务验证分开。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
