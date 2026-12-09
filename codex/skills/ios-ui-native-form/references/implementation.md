# 共享 Form 实现

Apple 的 Form 采用平台样式。SwiftUI Form 自 iOS 13 提供，具体分区、控件样式与默认边距需要按页面环境、系统版本和已采状态辨认。[Apple Form](https://developer.apple.com/documentation/swiftui/form) · [Apple Section](https://developer.apple.com/documentation/swiftui/section) · [Apple FormStyle](https://developer.apple.com/documentation/swiftui/formstyle)

- 尊重外层 Window/Navigation/Sheet 安全区。卡片和行的布局由共享组件实现，宿主的工具栏、手势及关闭保持独立。
- 从源构造与修饰符恢复显式值和顺序。条件行使用真实业务状态。环境继承和系统默认在同态图树确认后写入页规格。颜色、圆角轮廓、分隔线的真实位置与行框分开观察。
- 用真实父容器规则保留内容伸缩、滚动尾部、动态字体和焦点恢复。子控件通过原生语义发出事件，回到原状态所有者。动态增删行使用稳定语义 ID。
- 默认容器可选择 ArkUI List 或 Scroll。若目标系统 CARD 默认资源不能达到原证据，应用使用共享容器及经验证的卡片度量，表单内部继续使用目标原生控件。
- 样式参数按状态与环境传入。样例中的参数来自调用方，可以用同一个容器挂载编辑页和设置页。
