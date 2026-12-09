# 分组与步进控件的实现

| 源组件 | Spec 和计划绑定 | 执行与实际验收 |
| --- | --- | --- |
| GroupBox · SwiftUI · iOS 14+ | 标题、内容、显式样式和内嵌布局。系统背景及几何引用同态原图和原树。 | 用共享分组组件接入实际页面。分别测外框、标题、内容、浅深色轮廓。保留内部焦点和嵌套操作。 |
| DisclosureGroup · SwiftUI · iOS 14+ | 绑定 owner 的初始展开值、每种可见子内容、展开标记、状态可访问描述和返回后的保留策略。 | 触发区使用具有按钮语义的实际点击节点，读回展开值并验证后代显隐。展开前后保留同一分组身份。 |
| OutlineGroup · SwiftUI · iOS 14+ | 列出身份、子节点来源、树深、稳定 ID、节点选择与展开键。区分叶子与空分支。 | 由应用按展开集合生成可见行。每个稳定行使用共享可展开组件或叶行。核对嵌套展开、回收重建、列表滚动及回退后的状态。 |
| Stepper · SwiftUI · iOS 13+；UIStepper · UIKit · iOS 5+ | 记录步长、闭区间或上/下行动作、禁用边界、回绕、长按连发与编辑周期。当前值展示由源实际提供。 | 已核对 SDK 时可用 Counter 的原生 +/-，早期 SDK 或源造型不同可用共享动作组。样例提供独立动作及使能。需要连续或回绕时由业务 owner 显式接入并在真实设备测试。 |

样例接收源证据给出的尺寸、颜色、资源与布局，而由调用方安装节点并按批准范围记录原图原树。源样式缺证时保留未决。控件选型和编译通过尚不能证明实际状态、读屏行为、点击或几何已通过。

- [Apple GroupBox](https://developer.apple.com/documentation/swiftui/groupbox)
- [Apple DisclosureGroup](https://developer.apple.com/documentation/swiftui/disclosuregroup)
- [Apple OutlineGroup](https://developer.apple.com/documentation/swiftui/outlinegroup)
- [Apple Stepper](https://developer.apple.com/documentation/swiftui/stepper)
- [Apple UIStepper](https://developer.apple.com/documentation/uikit/uistepper)
- [华为 ArkUI Counter](https://developer.huawei.com/consumer/cn/doc/harmonyos-references-V14/ts-container-counter-V14)
