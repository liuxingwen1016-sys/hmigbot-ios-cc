# 按源状态选择 iOS 组件实现

基础控件现在可以按节点独立转换。先读[单组件源码对齐](single-native-controls.md)。新建 Spec 的作者输入提供 12 种组件的适用变体、可解析属性及模板摘要；已有批准文档通过 `spec_authoring.py prepare --with-native-controls` 显式增量启用。Plan 沿用原页面组件 owner 与审批，不建立额外控制账本。Execute 的 `ui_dispatch.py apply-native-controls --node-id <ID>` 只生成选中的单个组件。各节点独立携带样式、模板、挂载及状态回调，尺寸、原图图标和已批准材质保持原合同。

只读取派发包 `native_style_recipes` 命中的技能和对应实施段落。源语法只用于定位相关声明。以实际 SwiftUI/UIKit 条件、原图原树和批准状态核对外观与交互。查项目编译 SDK 和最低运行版本里的实际声明，再选目标 API。效果样板的数值和颜色只用于示范。

从 0.15.0 恢复的入口覆盖 [悬浮栏](../../arkts-floating-tabbar/SKILL.md)、[工具栏](../../ios-ui-glass-toolbar/SKILL.md)、[按钮](../../ios-ui-glass-button/SKILL.md)、[多档模态](../../ios-ui-detent-sheet/SKILL.md)、[锚点气泡](../../ios-ui-anchored-popover/SKILL.md)、[上下文菜单](../../ios-ui-context-menu/SKILL.md)、[搜索](../../ios-ui-search-presentation/SKILL.md)、[滚动边缘](../../ios-ui-scroll-edge/SKILL.md)、[背景延展](../../ios-ui-background-extension/SKILL.md)、[玻璃形变](../../ios-ui-glass-morph/SKILL.md)、[收缩大标题](../../ios-ui-large-title/SKILL.md)、[分段控件](../../ios-ui-segmented-control/SKILL.md)、[滑块](../../ios-ui-glass-slider/SKILL.md)和[开关](../../ios-ui-glass-switch/SKILL.md)。通用布局和源样式优先级见 [iOS UI 对齐](../../arkts-ui-alignment/SKILL.md)。

| 触发项 | Spec 与 Execute 的交接 | 首包检查 |
| --- | --- | --- |
| `tab_view` / `paged_tab_view` | 写明底栏、分页或侧边栏，选中状态的来源、图标与标签、谁拥有目标容器。分页保留页序和指示器。已批准悬浮胶囊按[悬浮栏说明](ios-floating-tabbar.md)处理。 | 实际点击或滑动、选中状态与目的内容。浅深材质、描边及选中底按已批准范围逐项核对。 |
| `large_title` / `inline_title` | 固定 inline 保留在原导航宿主。确有展开和折叠的标题选择可折叠原生标题及滚动正文，并查版本。使用页面规格的左右参照和可用宽度。 | 顶部、滚动折叠、回顶、返回恢复、长标题及大字号中可见的标题和点击行为。 |
| `search_presentation` | 复用原导航或工具栏容器。按源定义打开、聚焦、提交、取消时查询是否保留，以及旧请求回调的处理。 | 实际输入法、清除、提交、取消和返回。收起后检查覆盖层与触摸。 |
| `sheet_presentation` / `detent_sheet` | 核对源是 sheet、全屏还是确有多个档位。写明绑定、起始档、拖动、正文滚动、键盘和未保存关闭确认。继续使用已有宿主和真实保存/取消入口。 | 各批准档位、滚动与拖拽冲突、键盘、返回、取消后数据与正文状态。 |
| `anchored_popover` / `context_menu` | 记录实际触发锚点、弹出方向、箭头和活动层。上下文菜单按源保留长按入口、可选预览、菜单动作与取消。 | 在批准的状态用真实点击或长按采集。核对位置、可点击项、取消、背景数据及返回。 |
| `segmented_control` | 单一选中值驱动胶囊或指示器。由实际 SDK 决定原生分段控件或受控共享 Row。 | 点击、禁用状态、回到原页后的选中项和不同文字长度。 |
| `toolbar` / `scroll_edge` | 区分按钮布局、局部背景和随滚动变化的效果。使用原导航宿主。采用兼容展示层时将不可交互部分排除出命中测试。 | 滚动前后、系统安全区、标题与操作按钮遮挡。 |
| `slider` / `toggle` | 保留范围、步长、开关状态、禁用与真实回调。源材料确有要求时按当前 SDK 选局部材质或标准原生回退。 | 滑动结束值、开关真实回写、浅深主题和源帧的轨道、滑块及触控区。 |
| `background_extension` / `glass_morph` | 明确源效果的影响区域、过渡前后和可见内容。背景镜像、裁切和模糊可以作为装饰层。共享元素过渡是否适合须由实际源动作确定。 | 验证实际层级、过渡与减少动效选项。需要视觉差异确认时沿用原项目审批。 |
| `custom_shape_geometry` / `lazy_grid` | 从源几何、坐标、公式或真实列数与间距生成组件规格。使用已批准的资源和绘制归属。 | 原图核对自绘轮廓或各列关系，检查目标宽度与同一滚动状态。 |

依据来自 0.15.0 的 `a2h-plan/references/ios-ui-style-map.md` 和相应 `ios-ui-*` 组件的实施与验收参考。按项目实际情况把选中的具体条款写入[逐态还原规格](ios-style-fidelity.md)。

## 带玻璃边缘的原生按钮

从 `button_surface_fidelity` 读取显式 `.glass`、`.glassProminent`、`.glassEffect` 和原生工具栏的语义位置。记录按钮禁用条件、描边形状、控件尺寸及 tint 来源。工具栏默认材质由实际 iOS 版本、宿主环境和原图确认，显式隐藏共享背景的控件保留原行为。独立 `.glassEffect` 表面保留自己的作用区域。

正式派发用 `ui_dispatch.py apply-glass-button-style --project-root . --dispatch-id <ID>` 写入可跨文件复用的 `I2HGlassButtonModifier`。在实际原生 Button 上通过 `.attributeModifier(new I2HGlassButtonModifier(tint, edge, radiusVp, edgeWidthVp))` 应用。调用方从源样式或已批准实拍取得主题色和外框尺寸，继续使用源图形、禁用条件及点击回调。同一家族共享材质参数，保留各控件的标签、尺寸和命中区域。颜色层和描边依照已批准的样例，移除会覆盖该共享表面的旧色和旧描边。

首包优先采同一家族的代表状态，包含有实际证据的浅深色、启用和禁用变化。核对胶囊外轮廓、毛边、背后内容透出和点击效果，再复用同一组件与参数。正式 Verify 保留所有已批准页面和状态的独立结果。
