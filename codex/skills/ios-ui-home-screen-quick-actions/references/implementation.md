# 快捷操作的目标入口

1. 从实际 Info.plist 或 UIKit 动态列表确认 ID、顺序、文字资源和动作。静态条目用当前项目资源创建 `resources/base/profile/shortcuts_config.json`。在目标 ability 的 metadata 声明 `ohos.ability.shortcuts` 和 `$profile:shortcuts_config`，让工具解析实际资源路径。
2. 每条记录用真实 shortcutId、图标、名称和一个指向本应用的 Want。参数使用稳定动作 ID。应用根 UIAbility 的 onCreate、onNewWant 都须消费同一批准分发路径。实际业务先校验会话、权限与有效状态。
3. 动态条目按 SDK 版本核对 `shortcutManager` 可提供的显示管理范围。超过桌面可展示范围、动态排序、临时条目或 iOS 特定系统动作需另行确认项目方案。
4. 真实设备分别从冷启动和已打开应用点击快捷项，对比动作 ID、最终状态及无效参数分支。静态检查通过仅记录为结构证据。

- [Apple Home Screen quick actions](https://developer.apple.com/documentation/uikit/add-home-screen-quick-actions)
- [华为 Desktop Shortcuts](https://developer.huawei.com/consumer/cn/doc/best-practices-V14/bpta-desktop-shortcuts-V14/)
- [华为 ShortcutManager](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/js-apis-shortcutmanager/)
