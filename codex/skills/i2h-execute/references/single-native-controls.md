# 单组件源码对齐 v1

Apple 的[控件与指示](https://developer.apple.com/documentation/swiftui/controls-and-indicators)、[文字输入](https://developer.apple.com/documentation/swiftui/text-input-and-output)与[容器选择](https://developer.apple.com/documentation/swiftui/picking-container-views-for-your-content)分别定义控件、输入和系统容器，没有统一“常用”标签。本批选取 12 种基础能力，每种一个独立 ArkTS 实现。

| kind | 原生源 API | 单个目标实现与范围 |
| --- | --- | --- |
| text | SwiftUI.Text | Text，源字号、颜色、字重和行高 |
| button.text | SwiftUI.Button | 文字标签 Button，文字与按钮框分层；保留真实点击、禁用 |
| text_field | SwiftUI.TextField | TextInput，正文/占位字分别取色、字号；回写与提交 |
| secure_field | SwiftUI.SecureField | 密码 TextInput，遮蔽、回写与提交 |
| text_editor | SwiftUI.TextEditor | TextArea，多行编辑与回写 |
| toggle.switch | SwiftUI.Toggle | 原生 Switch，受控状态、轨道色、滑块色和禁用 |
| slider.linear | SwiftUI.Slider | 原生 Slider，范围、步长、拖动阶段、轨道及滑块色 |
| stepper.actions | SwiftUI.Stepper | 两个独立增减动作、边界启用；父级负责值、步长和上下界 |
| picker.menu | SwiftUI.Picker | Select，菜单单选；父级绑定业务键与选项索引 |
| date_picker.date | SwiftUI.DatePicker | 日期滚轮，仅公历日期、源环境本地时区；父级绑定起止日和选中日 |
| progress.linear | SwiftUI.ProgressView | 有真实 total 的线性进度 |
| progress.spinner | SwiftUI.ProgressView | 无完成比例的原生 LoadingProgress |

新 Spec 的 `page_contract_input.native_control_candidates` 从当前声明中的 SwiftUI 调用识别，排除同文件的同名自定义声明、字符串和注释。候选不代表编译器已解析的类型或选定变体。先根据源码及现有编译来源确认实际类型、`.pickerStyle`、`.datePickerStyle`、`displayedComponents`、日历、时区、控件风格及宿主，再选具体 kind。非菜单 Picker、时刻/日期时间/非公历、复合按钮标签、长按连发步进、玻璃 Button 等使用现有独立配方，不能套用上表的窄变体。

`components[]` 的既有字段及源绑定保持。在需要源码直接落盘的节点添加以下字段，`target_component` 指向该节点独立的具名 ArkTS 输出。

```json
{
  "target_component": "TitleInput",
  "native_control": {
    "schema_version": 1,
    "kind": "text_field",
    "source_api": "SwiftUI.TextField",
    "style": [
      {"property":"fontSize","value":17,"origin":"declared","source":{"path":"Editor.swift","lines":[12,14],"sha256":"<当前源码摘要>"}},
      {"property":"placeholderFont","value":{"size":17},"origin":"declared","source":{"path":"Editor.swift","lines":[12,14],"sha256":"<当前源码摘要>"}},
      {"property":"placeholderColor","value":"#FF8E8E93","origin":"declared","source":{"path":"Editor.swift","lines":[12,14],"sha256":"<当前源码摘要>"}}
    ],
    "pending": []
  }
}
```

上面数字仅演示格式。Codex 作者从本项目源码解析、复核数值，脚本验证来源范围、类型和投影后的落盘一致性；脚本不宣称通用 Swift 样式表达式自动求值。`style` 按已核对的源修饰顺序写入，颜色为 `#AARRGGBB`，几何按项目现有坐标投影取逻辑 vp，字体沿原字号及字体缩放合同。源码显式/继承值可用 `declared`/`inherited`。树、图、系统默认或动态表达式尚未解析时写 `pending:[{"property":"...","reason":"..."}]`，不能填鸿蒙默认或样例数值。跨主题、条件分支、复杂 modifier 包装和首包字形仍需既有逐态合同与实拍。本 v1 不把所有默认式样或组件变体声称为完成。

源节点已有 `text_style_fidelity` 时，在同一 `native_control` 加 `source_style_id`，精确取自 `page_contract_input.native_control_text_styles`。Spec 核对当前控件、源行与该 ID，物化将 ID 写在真实 Text/TextInput/TextArea 上。原有正文、占位字、主题色及固定字号检查会继续沿这个 ID 核验实际挂载，不允许通过遗漏旧 ID 绕开源码样式检查。

Plan 自动把 `native_control`、owner、独立模板路径及 SHA-256 投影到 `page_ui_contract.nodes`，沿原审批冻结。更换模板需经原增量流程。已有批准合同不添加字段、不改变摘要。原图 Image、SF Symbols、玻璃按钮、Tab 与 Form 继续各自配方，不允许用这批简单控件替代它们。

正常入口使用安装版路径。

```sh
python3 .agents/skills/i2h-spec/scripts/spec_authoring.py prepare --project-root . --with-native-controls
# Codex 完成上述页面合同，再按原 Plan 草案与人工审批流程冻结。
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py prepare --project-root . --unit-id <UNIT> --attempt <N>
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py apply-native-controls --project-root . --dispatch-id <ID> --node-id <NODE>
# 按返回 file 导入具名组件，接入真实状态和回调。
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py complete --project-root . --dispatch-id <ID>
```

`--node-id` 可重复，省略时生成该派发内所有选定控件，各控件各一个文件。写入前整体检查选取范围、当前审批、模板摘要、输出路径和既有文件冲突，重复运行幂等。只存在资源、错误 import、未挂载、改尺寸或有待证项不能使 G0 通过。G0 原有状态、handler 和宿主挂载检查仍执行。SDK 编译和 G0 只确认代码合同；首包继续核对几何、字形、占位符、状态与真实交互，最终按原批准范围进入 CHECK-3/5。4.0 pt、原图原尺寸及既有批准不变。

## Source-bound live text styles (schema-1 optional bindings)

For `text`, `text_editor` and `button.text`, `native_control.bindings` can carry `fontSize` (number), `fontColor` (ResourceColor) or `fontFamily` (string). Each row contains exactly `property`, a unique non-reserved `parameter` identifier, `origin` (`declared`/`inherited`), evidence-only `source_expression`, and the actual source `{path, lines, sha256}`. Spec validates ownership and source bounds; Plan retains the binding. Generated controls require these typed parameters with `@Require @Param`; the caller must pass the real source-derived value. Expressions are never emitted as ArkTS. Unknown/default/font-registration evidence remains pending. Do not collide with a literal or pending property.

Literal fontFamily and TextAlign Start/Center/End/JUSTIFY/LEFT/RIGHT are supported for those three text kinds; Text alone supports CopyOptions None/InApp/LocalDevice. Other dynamic modifiers and arbitrary type/expression injection are outside this contract. Existing contracts without these extensions retain their generator bytes and template identities.

The byte-compatibility claim compares old/new generator render results on identical contracts. It does not establish that existing application components equal a primitive template. Preserve their actual ABI and source-specific circle, strike-through and touch feedback. The normal materializer refuses different existing content; do not delete or reset such components to force a template check. Keep the original failure and resolve their approved source contract through the normal workflow. Generated code or SDK compilation is not visual/runtime acceptance.

## Static text-style reuse

Multiple mounted text-style nodes may satisfy one source style ID only when the reader proves they share one target declaration (file, owner, Builder and syntax path). Every instance still checks its type, source font size/color and placeholder requirements. Equal text, repeated IDs or unknown declaration origins are insufficient. This static source-code check does not change runtime active-control uniqueness, geometry, safety areas or sampled-color tolerances. Native menu surfaces must still have a surviving host after slot resolution.
