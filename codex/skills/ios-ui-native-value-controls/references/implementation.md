# 实施与验收

| 源入口 | 绑定及实现要求 | 首包检查 |
| --- | --- | --- |
| SwiftUI Gauge · iOS 16+ | 记录值、上下限、单位、可访问文本、样式和颜色。圆弧使用可配置 Gauge，线性使用 Progress。使用真实最小值与最大值，颜色和尺寸取源码或同态证据。容量样式及锁屏 Widget 采用各自合同。 | 对比上下限和中间值，检查方向、范围、标签、色带、动态值与辅助读数。不合法或不可用的数据走源状态。 |
| SwiftUI ColorPicker / UIKit UIColorWell、UIColorPickerViewController · iOS 14+ | 取业务颜色类型、颜色空间、`supportsOpacity`、初值和选择/结束回调。共享样例处理明确的 sRGB 8 位与不透明/带透明度。连续型会传递预览值，取消按源契约恢复或继续；确认型只在显式确认写入。P3、HDR、任意色彩配置或未经证明的源空间需专用方案，缺证保留未决。 | 检查打开时色样与初值、调整中和结束时回调、取消后原值、透明度分支、颜色空间以及浅深色。共享 sRGB 通道面板属于可提审批的替代，系统原生选色器外观独立评估。 |

样例中的所有命名、读数、尺寸、线宽和颜色由调用方传入。跨平台较色使用相同颜色空间的编码或同态观测。

- [Apple Gauge](https://developer.apple.com/documentation/swiftui/gauge)
- [Apple ColorPicker](https://developer.apple.com/documentation/swiftui/colorpicker)
- [Apple UIColorWell](https://developer.apple.com/documentation/uikit/uicolorwell)
- [Apple UIColorPickerViewController](https://developer.apple.com/documentation/uikit/uicolorpickerviewcontroller)
- [华为 Gauge](https://developer.huawei.com/consumer/en/doc/harmonyos-references-V14/ts-basic-components-gauge-V14/)
