# 菜单实施与验收

| 源入口 | 实施 | 签名包取证 |
| --- | --- | --- |
| SwiftUI Picker(`selection:`) 的 .menu 样式，UIKit UIButton 声明为主动作并改变选择 | 单选值按业务稳定 ID 读写。按实际布局选择 Select 或共享菜单。保留源默认值、选中回显、禁用项及取消。实际源只有菜单按钮时不得假定已持久化选择。 | 初态、展开、选中新值、取消均取证。验证重开回显及选中项，重复文字时仍按稳定业务 ID。 |
| SwiftUI Menu，UIKit UIButton 将菜单作为主动作 | 表面锚点、分组和顺序由源和原件绑定。复用 bindMenu/MenuItem，保留子菜单、禁用、破坏性角色及确认步骤。需要多级子菜单或平级操作时按 SDK 走实际分支。 | 原触点进入对应菜单。取消回到原态，禁用无副作用，子菜单回退，变更触发确切业务处理。 |
| UIKit UIEditMenuInteraction · iOS 16+ | 优先接入原生 TextInput/TextArea/RichEditor 的 editMenuOptions（API 12+）。系统默认项继续由系统处理。自定义动作带业务 ID 和选中 UTF-16 范围，验证激活方式及锚点。目标 API 缺失时默认系统编辑继续保留，单独记录自定义动作替代。 | 选区的起止、剪切/粘贴、输入焦点、自定义动作与取消分别记录。按原平台支持验证长按和键盘/指针。 |

布局、材质和菜单取证依批准的同态图树，按现行容差复核。共享样例支持平级及一层子菜单。深层子菜单、应用自造编辑器、浮动键盘和新平台菜单入口按各自 SDK/源证据另验。

- [Apple Pop-up buttons](https://developer.apple.com/design/human-interface-guidelines/pop-up-buttons)
- [Apple Pull-down buttons](https://developer.apple.com/design/human-interface-guidelines/pull-down-buttons)
- [Apple UIEditMenuInteraction](https://developer.apple.com/documentation/uikit/uieditmenuinteraction)
- [华为文本编辑菜单](https://developer.huawei.com/consumer/cn/doc/harmonyOS-references/ts-text-common/)
- [华为 Select](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-references/ts-basic-components-select/)
