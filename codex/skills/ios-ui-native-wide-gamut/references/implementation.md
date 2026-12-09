# Display P3 实施与校验

Spec 记录实际颜色类型、颜色空间、原生 RGBA 分量、alpha 行为和取消/确认语义。段内出现的 Display P3 仅为候选线索，正式使用前确认实际选色绑定。目标 SDK 的 ColorMetrics.colorWithSpace 自 API 20 起支持 Display P3。共享窗口 owner 校验设备能力并设置广色域，再让页面消费验证后的状态。需要恢复窗口模式时由同一 owner 管理。

用浮点分量保持 P3，编码和落盘同时保留颜色空间语义。禁止使用 8 位 sRGB ARGB 承载 P3。旧 SDK、广色域不可用、标准线性 RGB 或 HDR 时使用项目批准的适用方案或记录未决。实际首包保留窗口模式日志、同一颜色空间的双端样本、透明度、确认/取消及业务回读。

- [Apple ColorPicker](https://developer.apple.com/documentation/swiftui/colorpicker)
- [华为 ColorMetrics](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/js-apis-arkui-graphics/)
