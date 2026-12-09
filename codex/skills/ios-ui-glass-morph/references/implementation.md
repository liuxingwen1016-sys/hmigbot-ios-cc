<!-- when: 实施或验收玻璃共享形变时读取 -->
<!-- topics: ios, glass-morph, arkui, compatibility -->
# 玻璃共享形变：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/swiftui/glasseffectcontainer)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-transition-animation-geometrytransition/)。geometryTransition + animateTo + transition 近似共享元素；多形状液态融合无直接等价证明。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例只在两个互斥节点间共享一个 details-shape ID，两侧都有 OPACITY transition；外部按钮触发 animateTo。它演示尺寸/位置过渡，不演示多形状融合。生产离开页面或重用列表项前清理原身份绑定并测试中断。

## 验收场景

一对元素连续正反切换、快速重复、页面退出和减少动效；位置/尺寸/圆角连续，内容不重复点击，未实现的融合保留未验证/近似。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
