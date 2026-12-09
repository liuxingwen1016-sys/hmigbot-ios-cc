<!-- when: 实施或验收带预览上下文菜单时读取 -->
<!-- topics: ios, context-menu, arkui, compatibility -->
# 带预览上下文菜单：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/documentation/swiftui/tablerowcontent/contextmenu(menuitems:preview:))。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-universal-attributes-menu/)。bindContextMenu + preview（11+），ContextMenuOptions.systemMaterial 26.0.0。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例采用 IMAGE 预览，是触发节点快照；若源 preview 是不同内容，改用无副作用 CustomBuilder，并核对预览尺寸和取消。示例 Save 计数仅证明动作接线，接入时使用源对象 ID 的原服务动作。

## 验收场景

长按浮起与取消、列表重排后目标、每个动作、禁用动作、读屏；预览期间业务数据不改变。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
