<!-- when: 实施或验收玻璃工具栏时读取 -->
<!-- topics: ios, glass-toolbar, arkui, compatibility -->
# 玻璃工具栏：对应、版本与验证

- iOS 来源：[Apple 官方](https://developer.apple.com/videos/play/wwdc2025/323/)。依据源工程选中的 SDK/OS 和用户外观偏好取证，不把某次系统默认透明度固定为永恒值。
- HarmonyOS 来源：[华为官方](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/ts-basic-components-navigation/)。Navigation 标题栏局部 systemMaterial（26.0.0）；旧版标题栏模糊（11+），自定义分组背板为近似。
- 样板基线：编译 SDK 26.0.0，最低运行 API24。样板编译收据随本轮维护交付；设备视觉与业务验收另记。

## 示例与生产差异

示例验证 NavigationTitleOptions 的原生/兼容分支及真实动作回调，只有一个 menu 项。生产源有多个 ToolbarItemGroup 时，按稳定分组 ID 接入原 toolbar Builder，并独立量测组间空隙；不能把示例单项栏当作全部分组已完成。

## 验收场景

返回、更多菜单和每组动作只触发一次；横竖屏与大字号仍可达；逐组核对悬浮间距和背景，整栏有 blur 不代表分组已实现。

在实际场景分别检查高对比度、减少透明度/动效、深浅色、大字号、安全区及低版本路径。样板中的尺寸/颜色是演示，不替代源度量或项目资源协议。仅消费本任务已授权的应用/设备和场景，缺动态证据时保留差异，不能仅凭属性名结算等价。
