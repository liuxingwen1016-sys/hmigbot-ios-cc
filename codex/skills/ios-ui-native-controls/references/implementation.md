# 按实际控件语义选择

| 触发 | ArkUI 实施和实测 |
| --- | --- |
| native_list / native_scroll | 按实际轴、复用、分区和手势选择 List、Grid 或 Scroll。保留稳定键、选择、滚动恢复、触点与尾部留白。Form 使用独立分组表面。 |
| native_navigation | 用 Navigation / NavPathStack 接实际宿主、压栈和回退。分栏依据源激活状态、尺寸环境和目标 SDK 处理。 |
| native_text_entry | 选择 TextInput 或 TextArea。分别实现正文、提示字、键盘和提交，保持密码遮蔽、真实焦点和绑定回写。 |
| native_date_picker | 从源码及原态区分日期、时刻、区间、时区和提交点。可用 DatePicker / TimePicker 或共享弹层，按 SDK 选型，保持日历规则与取消。 |
| native_menu / native_alert | 依源锚点、截断、激活区和屏幕边界选原生菜单、AlertDialog 或批准的局部弹层，保留破坏性角色、启用状态及关闭后路由。 |
| native_progress | 有真实完成比例时使用 Progress 并绑定真实更新。无比例时用 LoadingProgress 或源同态动画，保持可访问文本、取消与终结条件。 |

原生布局和系统材质按批准状态、原件和实际 SDK 独立检查。应用声明的颜色、字体、图标和几何保留准确数值，继承或系统默认从原态取证。

- [布局](https://developer.apple.com/documentation/swiftui/view-layout)
- [导航](https://developer.apple.com/documentation/swiftui/navigation)
- [控件和指示](https://developer.apple.com/documentation/swiftui/controls-and-indicators)
- [菜单与命令](https://developer.apple.com/documentation/swiftui/menus-and-commands)
- [弹层呈现](https://developer.apple.com/documentation/swiftui/view-presentation)
- [UIKit Views and controls](https://developer.apple.com/documentation/uikit/views-and-controls)

## Source-bound live text styles (schema-1 optional bindings)

For `text`, `text_editor` and `button.text`, `native_control.bindings` can carry `fontSize` (number), `fontColor` (ResourceColor) or `fontFamily` (string). Each row contains exactly `property`, a unique non-reserved `parameter` identifier, `origin` (`declared`/`inherited`), evidence-only `source_expression`, and the actual source `{path, lines, sha256}`. Spec validates ownership and source bounds; Plan retains the binding. Generated controls require these typed parameters with `@Require @Param`; the caller must pass the real source-derived value. Expressions are never emitted as ArkTS. Unknown/default/font-registration evidence remains pending. Do not collide with a literal or pending property.

Literal fontFamily and TextAlign Start/Center/End/JUSTIFY/LEFT/RIGHT are supported for those three text kinds; Text alone supports CopyOptions None/InApp/LocalDevice. Other dynamic modifiers and arbitrary type/expression injection are outside this contract. Existing contracts without these extensions retain their generator bytes and template identities.

The byte-compatibility claim compares old/new generator render results on identical contracts. It does not establish that existing application components equal a primitive template. Preserve their actual ABI and source-specific circle, strike-through and touch feedback. The normal materializer refuses different existing content; do not delete or reset such components to force a template check. Keep the original failure and resolve their approved source contract through the normal workflow. Generated code or SDK compilation is not visual/runtime acceptance.
