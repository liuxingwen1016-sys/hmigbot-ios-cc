<!-- when: 实施或验收可收展搜索时读取 -->
<!-- topics: ios, search-presentation, arkui, compatibility -->
# 可收展搜索：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/swiftui/view/searchtoolbarbehavior(_:))。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-basic-components-search/)。Search + 原工具栏可收展布局/焦点控制，组合近似。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例 Cancel 保留 query，并且 Search 从布局中移除。源若取消清空，应在原状态 owner 中显式清空；先按实际源语义决定。defaultFocus 的挂载时机必须经目标设备验证，未弹键盘时用当前 SDK 焦点控制器在节点就绪后请求焦点。

## 验收场景

激活、输入法组词、清除、提交、取消、返回、旧请求迟到；收起后没有隐藏输入节点拦截触摸。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
