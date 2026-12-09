<!-- when: 实施或验收大标题收缩时读取 -->
<!-- topics: ios, large-title, arkui, compatibility -->
# 大标题收缩：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/swiftui/toolbartitledisplaymode/large)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-basic-components-navigation/)。Navigation.titleMode(Free) + 可滚动内容；固定 inline 对应 Mini。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例为可单独构建的根 Navigation，真实工程应仅移植 titleMode 与对应滚动正文到原容器。若原导航体系已提供标题，不能把整个演示 Navigation 再嵌套进去。用真实返回和滚动恢复场景校验继承关系。

## 验收场景

顶部展开、滚动折叠、下拉恢复、返回保留位置、长标题/大字号、横屏；展开和收起期间只有一个可读标题。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
