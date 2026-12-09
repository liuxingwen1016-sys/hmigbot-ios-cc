# 多行文本选区菜单

- Spec 绑定实际 UITextView、delegate 的方法以及每个动作。纯文本保留原编辑/换行行为，富文本必须有同一文本宿主或真实绑定模型的 attributedText、链接或附件证据。仅写 delegate 签名可以识别候选，挂载和回调从原实现取证。
- TextArea 保留源文本值、焦点和字体。RichEditor 保留 controller、实际 styled spans、链接与附件。把共享 editMenuOptions 接到已挂载的实际编辑节点，系统菜单元素继续交给原生处理。自定义菜单 ID、文案、可用条件和选区处理绑定批准行为。
- 适配传递平台收到的 TextRange。源方法接收多个不相邻选区时，明确记录源规则；目标运行时只提供单选区的场景由 Plan 约定可验替代和限制。选区不能用空字符串或整篇文本代替。
- Verify 实测选中两行、带表情或组合字符、游标零长度、禁用动作的拦截、剪切/复制/粘贴可用性及取消后保持焦点。富文本另验证附加动作后保留未修改 span 和附件。
- [Apple UITextViewDelegate](https://developer.apple.com/documentation/uikit/uitextviewdelegate)
- [HarmonyOS TextArea](https://developer.huawei.com/consumer/en/doc/harmonyos-references/ts-basic-components-textarea/)
- [HarmonyOS RichEditor](https://developer.huawei.com/consumer/en/doc/harmonyos-references/ts-basic-components-richeditor/)
