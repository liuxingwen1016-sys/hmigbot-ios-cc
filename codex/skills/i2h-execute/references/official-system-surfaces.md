# 官方系统入口实施

使用批准的平台能力 Plan 选择实现。以下示例用于 SDK 结构验证。根据应用的源行为和目标平台资质写入实际业务。

## 锁屏卡片

把 [provider](../templates/system-surfaces/lock-screen-card/PublicCardProvider.ets)、[卡片页面](../templates/system-surfaces/lock-screen-card/PublicCard.ets) 和 [卡片 profile](../templates/system-surfaces/lock-screen-card/form_config.json) 配置在同一模块。注册 `type: form` 的 Form ExtensionAbility，通过 `ohos.extension.form` metadata 指向实际 profile。将资源字符串映射到批准的公开内容。Plan 指定的卡片名、provider 和页面必须对应。卡片只显示经批准的非敏感内容。应用内路由沿用应用自己的认证和权限检查。批准的操作绑定实际按钮和业务目标。卡片 profile 支持 `1*1` 或 `1*2`，使用 `autoColor` 或 `singleColor`。如支持其他卡片尺寸，锁屏端按其实际范围验收。

在已接入权益的手动签名 Profile 和 API 18+ 手机或平板上，验收添加、锁屏显示、认证前后的数据与动作边界、更新以及移除。Execute 的结构回执从生产配置检查布局尺寸、注册、生命周期及操作存在性。设备实证用于确认用户是否能实际使用该入口。

## 小艺意图窗口

参考 [executor](../templates/system-surfaces/intent-ui-extension/PreviewExecutor.ets)、[扩展](../templates/system-surfaces/intent-ui-extension/PreviewAbility.ets)、[页面](../templates/system-surfaces/intent-ui-extension/IntentPreview.ets) 和 [配置](../templates/system-surfaces/intent-ui-extension/insight_intent.json)。将示例名和入参改为获批业务中的实际接口，`srcEntry` 指向批准的 executor。使用 `uiExtension.ability` 绑定 `module.json5` 中的 `type: insightIntentUI` 扩展，并在 `main_pages` 注册真正渲染的内容页。示例仅用于检验 SDK 入口。通过实际宿主测试入参、同意步骤、取消、结果与失败行为，核对接口发布适用性。

- [华为锁屏卡片](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-guides/arkts-ui-lockscreen-form-development/)
- [华为意图 UI 扩展](https://developer.huawei.com/consumer/en/doc/harmonyos-references-V14/intents-arkts-api-insightintent-uiextension-V14/)
- [华为模块配置](https://developer.huawei.com/consumer/en/doc/harmonyos-guides/module-configuration-file/)
