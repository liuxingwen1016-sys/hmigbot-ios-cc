# 子代理派发 Prompt — 页面转换器 (Converter)

> 派发前必读: `_common.md` + 本文件


## 任务目标

将 iOS 页面（UIViewController/SwiftUI View）转换为 HarmonyOS ArkTS 页面。


## 输入上下文

派发时主线程会提供：

```json
{
  "task_id": "page-001",
  "page_name": "HomeViewController",
  "ios_file": "<ios_project>/ViewControllers/HomeViewController.swift",
  "target_file": "entry/src/main/ets/pages/HomePage.ets",
  "runtime_snapshot": "spec/execution/runtime-snapshots/HomeViewController.json",
  "ui_facts": "spec/execution/ui-facts/HomeViewController.json",
  "dependencies": {
    "base_required": ["Base-1", "Base-3"],
    "slices": []
  }
}
```

完整 iOS 运行时迁移还会提供 `ui_dispatch.py prepare` 生成的派发提示和冻结 packet。按 packet 里的状态逐一读取图像、Accessibility 树和源码锚点。仅在实际读取后写入 `image_observations` 和 `input_applications`，使用 packet 给出的 ID。按 [UI 交付契约](../ui-delivery-contract.md) 写转换报告并立即执行 `ui_dispatch.py complete`。缺证据或输出时保留原始失败回执。


## 执行步骤

### Step 1: 理解 iOS 页面

**读取 iOS 源码**:

```bash
# 读取 iOS 页面源码
Read: <ios_file>

# 读取相关依赖
Read: <ios_file> 的 imports
```

**提取关键信息**:

1. **页面结构**:
   - 主容器类型（UIViewController / SwiftUI View）
   - UI 层级
   - 布局方式（Auto Layout / SwiftUI）

2. **状态管理**:
   - `@State` 属性
   - `@Published` 属性
   - `@ObservedObject` 依赖

3. **数据模型**:
   - 使用的 Model 类
   - 数据源

4. **业务逻辑**:
   - 用户交互（按钮点击、输入等）
   - 数据请求
   - 页面跳转

5. **生命周期**:
   - `viewDidLoad` / `onAppear`
   - `viewWillAppear` / `onAppear`
   - 其他生命周期方法

6. **展示语义和宿主层级**:
   - 先读取 ui-delivery unit 的 `source_obligations`。其中 `interactive_controls`、`accessibility_identifiers`、`has_form`、`has_scroll` 和 `has_overlay` 是源代码清单，必须逐项在 ArkUI 产物中保留语义。它们不能替代 iOS runtime evidence，但不能被转换过程丢弃。
   - 当 `fixed_bottom_action_required=true` 时，`primary_action_ids` 中的动作必须放在 `Scroll` 同级的固定底部区域，并在首屏 accessibility dump 中可见。禁止把这些动作只放在 `Scroll` 内容末尾。
   - 当有 `runner_action_ids` 时，在对应的用户可操作控件上使用实际 `.id(...)`，并保留源无障碍名称。
   - 当 `compact_picker_rows_required=true` 时，逐项为 `form_picker_labels` 生成紧凑选择行，保留当前值、chevron 和稳定 id。整行打开选择时可使用原生 Button 绑定 Menu，按钮内容应显示字段和值，选项应连接实际选值动作。禁止用 TagPill 或 chip grid 替代 Form Picker。
   - 当 `searchable=true` 且 `searchable_placement=toolbar` 时，搜索入口应保持工具栏/折叠语义，不能额外插入首屏内联搜索框。
   - 当 `chart` 非空时，保留 `y_domain`、`x_axis_hidden` 和 `height` 的源几何约束，不能把 Chart 降级成无轴的装饰矩形。
   - 逐项读取页面规格中的 `presentation`、`source_navigation` 和 `harmony_mapping`，先决定页面是根 Tab、NavigationLink/全屏路由，还是宿主拥有的 `.sheet()`/`.fullScreenCover()`。
   - `ui-delivery-approved.json` 中 unit 的 `output.file` 与 `output.symbol` 是交付契约，必须按原路径和符号写入。根页面即使由 `EntryAbility` 通过 `pages/Index.ets` 启动，也要把实际根组件写到规格指定的 `pages/RootView.ets`。`Index.ets` 可以只做兼容入口转发，也可以作为全工程唯一的 `WindowModel`/avoid-area 安全区宿主，但不得把 `Index.ets` 当作 RootView 的替代产物或让各页面重复测量系统栏。不得仅修改 inventory 来掩盖 output 路径不一致。
   - iOS `.sheet()` 必须转换为宿主拥有的模态层，优先使用 `bindSheet($$state, builder, options)`。在目标 API 26 上必须用真机 smoke 验证打开、取消、保存和程序化关闭都能生效。如果 `bindSheet` 的 `isShow=false` 不关闭、系统关闭 X 无法隐藏，或关闭后留下空白层，改用根宿主的自绘 overlay 作为等价实现，并把 sheet 内容、遮罩、关闭回写和安全区一起放在同一宿主层。iOS `.fullScreenCover()` 必须转换为 `bindContentCover` 或规格明确且可关闭的全屏容器。禁止把这两类页面默认登记为 `NavDestination`，也不能保留已知失效的原生绑定作为唯一实现。
   - 同一个 ArkUI 组件只绑定一个 `bindSheet`。多个由根协调的 sheet 分别绑定到不同、稳定挂载的组件节点，或者通过一个 sheet 宿主和互斥状态选择内容。独立的布尔状态无法修复在同一组件上串接 `bindSheet` 的覆盖问题。运行时逐个打开各 sheet，不能用最后一个绑定成功推导其他入口可达。
   - 根级全屏有独立的普通入口（例如冷启动首页恢复卡）时，把 `bindContentCover` 放到稳定的根容器，把 `bindSheet` 留在单独的宿主节点。由同一可观察所有者控制互斥和关闭回写。实际验证中，Tabs 上串接两种绑定时曾出现点击已到宿主、全屏状态已置位、设备仍留在首页。不要用写入布尔值或通过配方 sheet 间接打开全屏的结果代替直接入口验收。
   - 源 SwiftUI sheet 使用独立导航栏且正文可输入时，核对键盘弹出后的标题、取消入口和焦点控件。如果目标键盘避让使普通页内标题移出视口，可将源标题和工具栏操作接到 `SheetOptions.title` 的自定义构建器，正文保留在可滚动内容区。标题构建器复用宿主的关闭动作。按目标 SDK 和实际回执选 `keyboardAvoidMode`，并验证键盘显示时标题及取消入口在屏内、输入可读、收起键盘后仍能保存或取消。既有记录和新增场景共用弹层时逐个验证。
   - 跨模态转场必须保留 iOS 的生命周期顺序。若源 `.sheet(..., onDismiss:)` 的回调会打开 `.fullScreenCover`，sheet 内容的关闭动作只能清除 sheet state，不能在 `close*`/`dismiss*` 路由方法中提前写入 cover state。把 cover 的打开动作放在宿主 `bindSheet` 的 `onDisappear`（或等价的完成回调）中，确保 sheet 已经卸载后再触发 full-screen。生成后必须用真实设备验证“开始冲煮 → sheet 消失 → BrewView 出现”和“冷启动 pending → resume → BrewView 出现”两条路径。
   - 只有 iOS `NavigationLink`、push、独立全屏流程或规格明确的 routed dialog 才能登记 `NavDestination` 和 `NavPathStack` 路由。`pageMap` 只能登记这些真实路由目标，不能把 sheet 页面批量加入。
   - sheet builder 必须挂在拥有状态的根宿主节点上，使用 `$$` 双向绑定，关闭时回写 `false`，并保留 iOS 的取消、保存和确认生命周期。不要把 sheet 内容放到 Navigation 内部再用普通 push 伪装模态。
   - 任何 `Stepper`/加减控件都必须保留可区分的增加与减少语义。不要用容易被 ArkUI 字体裁剪的单字符 `+`/`-` 作为唯一视觉图标。优先使用明确的自绘横线/竖线组合、系统 Symbol 或带稳定 accessibility id 的图标按钮，并在真机 dump 与点击 smoke 中分别验证增加和减少会改变正确的值。
   - 源代码中的图标和图片是 UI 事实。优先读取 source index/resource facts 中的 image asset、SF Symbol 名称、SVG 几何和 accessibility frame，迁移到对应的 `app.media`、`SymbolGlyph`、`Path`/Canvas vector 或等价资源，并保留尺寸、颜色、填充/描边和可访问标签。禁止把有源资源或线稿图标降级为 emoji、Unicode 字符、随机 glyph 或纯文字占位符。若目标平台只能用替代图标，必须记录 asset mapping 和几何偏差，不能把替代品标为像素等价。
   - 转换任务包含 `system_symbol_fidelity` 时，使用批准行的 SDK 资源、状态和尺寸。堆叠 Tab 在带源标签的 `tabBar` 或 `floatingTabItem` 调用中绑定资源。五星使用同一个 `Button` 内的 `SymbolGlyph`，按源比较条件给两种资源，图标和按钮分别声明字号与宽高。数字可使用当前文件内独立的字面常量。实际像素占比仍以代表状态截图核对。
   - 转换任务包含 `asset_icon_fidelity` 时，按条目行号和冻结的组件、imageset 定义核对每个实际图标。使用 `Image($r('app.media.<target_media>')).id('<icon_id>')` 接在对应渲染位置。同组件 `@Builder` 或同模块挂载的共享组件可复用实际 Image，资源与 ID 保留静态可查的入参绑定。重复使用同一资源时，每一处用各自的 ID。按源调用保留尺寸、模板着色、状态和可访问语义，并核对代表状态截图。任务包中的 `asset_icon_unresolved` 保留尚待查明的表达式和原因，回读源控件及组件后再确定实现。
   - 对 `role: primary_button`，读取调用点与源组件定义，保留源默认值和各动作覆盖。已映射的动作通过共享 `PrimaryButton` 的 `trailingSymbol` 参数及 `symbolOf` 绑定资源。只在与源语义相同的动作上复用默认值。缺 `target_symbol` 的动作需要选型及代表截图复核，记录真实目标图形与依据。
   - 对 `role: label`，在同一个可达布局内将源标签的 `Text` 与已映射的 `SymbolGlyph($r('sys.symbol.…'))` 配对，保留原操作。缺 `target_symbol` 的标签需要选型并记录截图证据。
   - 对 source index / UI evidence 中带 `condition` 的 `system_symbol`，消费两条状态变体并保留原布尔方向。分别把 `symbol_font_pt` 用于图标和 `frame_pt` 用于其源布局框。只有源锚点确认框在按钮控制链上时，才把框当点击区。缺字段时回读实际调用或共用组件，不用截图像素替换已确认源值。
   - 对照 [逐态 UI 还原规格](../ios-style-fidelity.md) 中与本任务匹配的材质、图标和布局段。图标的等义选型还需核对可见轮廓、填充和光学占比。标题按批准的导航视口居中。业务行分别核对标签和值的可见边缘，定位类属性前先确认父容器和轴线。
   - 源代码中的 `Shape`、`InsettableShape`、`Path`、`Canvas` 和 `.path(in:)` 是几何事实。必须读取 source trigger 的几何锚点，把曲线、圆角/不规则轮廓、内层 label、渐变、字体和阴影迁移为 ArkUI `Shape`/`Path`/Canvas 或等价自绘实现。禁止用一个 `RoundedRectangle`、纯文字、emoji 或 Unicode 图标覆盖整块源形状来充当占位符。目标 SDK 暂时无法表达时，保留最接近的自绘路径并在 decision ledger 记录几何差异和待办，不得把占位实现标为视觉等价。
   - 浮动 Tab、底部胶囊和其他根宿主常驻元素的可见性必须按原始 presentation 决定。sheet 覆盖时保留 iOS 背景上下文和 dim 行为，full-screen 或 pushed 页面显示期间隐藏被覆盖的常驻元素，返回根页后恢复。
   - 新增 ArkUI API 前，对照实际 SDK 声明中的组件与 `@since`，再核对项目最低兼容版本。标准 `Tabs.barFloatingStyle` 的 API 26 要求与 HDS Tabs 同名方法的版本要求分别核对。悬浮底栏采用[根层复用与兼容实现](../ios-floating-tabbar.md)。最低版本不满足或未知时，把新修饰符和材质构造写进 `if (deviceInfo.apiAvailable('26.0.0'))` 的真分支，或直接使用兼容栏。保留现有路由和选中状态，并在最低目标镜像冷启动和切换页签。编译成功时仍需检查构建日志中的 `supported since SDK version` 警告。
   - 源页面订阅 `.onOpenURL` 时，交付报告要标出目标 `UIAbility` 的冷启动和运行中接收入口、初始化期间的路由保留位置，以及数据就绪后的消费函数。跨文件由实际宿主接线，验证用源 URL 触发真实入口，并检查页面到达及不会意外触发业务操作。
   - 当根宿主使用 `expandSafeArea` 或 Layer 1 开启沉浸式窗口时，`expandSafeArea` 只负责背景延伸，不能替代前景避让。每个包含源 toolbar/navigationTitle 或可点击顶栏控件的 Tab/page 都必须在自己的前景容器使用共享 `WindowModel.windowTopPadding`、`safeAreaPadding` 或 `ImmersiveScaffold`。禁止只写固定 `padding({ top: 10 })`。EntryAbility 必须测量 `getWindowAvoidArea(TYPE_SYSTEM)` 并把 top/bottom inset 写入共享模型，页面顶部操作必须在 UI tree 中落在安全区内。
   - 根页面的顶部导航 chrome 也是源事实。若 iOS 根页没有可见的 app title、默认 toolbar 标题或 Harmony-only 品牌栏，目标页不得自行插入这些元素。保留源 toolbar 的按钮、顺序、尺寸和安全区位置，避免把顶部 chrome 推入 `Scroll` 或挤压源首屏内容。
   - SwiftUI `Form` 中的 `Picker` 默认映射为紧凑的可访问选择行，保留源标签、当前值、chevron 和稳定 `id`。只有源代码明确使用 segmented control 或 chip group 时才映射为 `TagPill`/多 chip 布局，不能把 Settings 外观或 BeanEditor 处理法、烘焙度、档案颜色自动展开成大块 chip 网格。
   - SwiftUI `LazyVGrid`/`LazyHGrid` 是源布局事实。读取 `source_obligations.grid` 的 `kind`、`spacing`、`adaptive_minimum` 和 `fixed_item_count`，在 ArkUI 使用 `Grid` + `GridItem` 保留列方向、间距和自适应最小宽度。禁止把 LazyGrid 降级成 `Flex`/手工换行 `Row`，也不能只保留相同的文本和标签而丢掉网格节奏。
   - 逐项对齐 sheet 的源 section 顺序和首屏内容预算。不要在源 Settings/BeanEditor 的 About、保存或主表单之前插入 Harmony-only 的系统表面预览、桥接卡片或额外说明。目标平台特有能力放到源页面明确对应的 section 之后，或单独的设置子页，不能把源 sheet 的关键内容推到首屏以下。

7. **状态刷新边界**:
   - 标记由持久化数据、异步任务或计时器驱动的字段，以及页面在写入完成后必须立即反映的派生状态。
   - 记录页面是否位于 `Navigation`、`NavDestination`、Tab 或其他可缓存的路由容器内。路由容器中的页面不能只依赖首次构造时的快照。
   - 周期任务必须幂等。通知、提醒、服务卡片或后台同步在每秒 tick 中不得重复 cancel/publish；以业务状态键（例如 `beanID + endAt + preference`）缓存最近一次调度，只有键变化、权限变化或显式取消时才调用系统 API。运行时探针连续观察 10 秒时，日志中不得出现每秒重复的 `Read result failed`/重复发布错误。
   - 全局路由、模态状态和持久化仓库必须是 ArkUI 可观察所有者。`@ObservedV2`/`@Trace` 单例不能只以 `private router` 或 `private store` 字段挂在 `RootView` 上，根宿主要用 `@Local`/`@ObjectLink`/等价观察装饰器持有它们。`bindSheet`/`bindContentCover` 的首个 state 参数不能是 `this.router.foo !== null` 这类派生表达式，必须绑定可观察的本地/link 状态，并在关闭回调中双向回写。
   - 关系型数据库必须同时覆盖首装和升级。`CREATE TABLE IF NOT EXISTS` 不能替代 schema migration。为新增列、旧表结构和 `schema_version` 提供幂等升级路径（如 `ALTER TABLE ... ADD COLUMN` 前的列探测或版本迁移），并让通用 `count(table)` 使用表实际主键或 `COUNT(*)`，禁止假定所有表都有 `id` 列。至少验证覆盖升级后冷启动、二次冷启动和已有数据读取。

### Step 2: 读取运行时快照（如有）

**读取快照**:

```bash
Read: spec/execution/runtime-snapshots/<page_name>.json
```

**快照包含**:

```json
{
  "page": "HomeViewController",
  "snapshot_type": "runtime_required",
  "captured_at": "2024-11-03T10:00:00Z",
  "ui_hierarchy": {
    "root": {
      "type": "UIViewController",
      "frame": {"x": 0, "y": 0, "width": 375, "height": 812},
      "children": [...]
    }
  },
  "state_values": {
    "title": "首页",
    "items": [...],
    "isLoading": false
  },
  "screenshots": {
    "normal": "spec/execution/screenshots/HomeViewController-normal.png",
    "edge_cases": [...]
  }
}
```

**使用快照**:
- 验证 UI 层级理解
- 获取实际的状态值
- 对比截图确保布局保真

### Step 3: 生成 HarmonyOS 页面

#### 3.1 生成页面框架

```typescript
// entry/src/main/ets/pages/HomePage.ets
import { HomeViewModel } from '../viewmodels/HomeViewModel';

@Entry
@ComponentV2
export struct HomePage {
  @Local viewModel: HomeViewModel = new HomeViewModel();

  aboutToAppear(): void {
    // 对应 iOS viewDidLoad
    this.viewModel.loadData();
  }

  onPageShow(): void {
    // 对应 iOS viewWillAppear
  }

  onPageHide(): void {
    // 对应 iOS viewWillDisappear
  }

  build() {
    NavDestination() {
      Column() {
        // UI 内容
      }
      .width('100%')
      .height('100%')
    }
    .title('首页')
    .onReady((context: NavDestinationContext) => {
      this.viewModel.pathStack = context.pathStack;
    })
  }
}
```

#### 3.2 生成 UI 组件

同一 SwiftUI View、Shape 或 UIKit 自绘组件被多页引用时，按源声明和实际调用锚点识别共享实现。由 Plan 指定一个共享实现文件及写入者，各页面按自己的入参、尺寸和可访问性约定引用同一实现。保留源组件的绘制路径、状态分支及装饰语义。跨文件接线交给统一收尾，在 brief 中列出调用锚点和依赖。

输入包含 `drawing_component_calls` 时，按 `definition.file` 和 `definition.line` 对齐共享组件身份。
读取相应冻结源定义及 `shape_definitions`，同时核对调用点 `line`、`arguments` 与 `frame_pt`。
表达式参数和动态布局回到源代码逐项核对。存在匹配的 `drawing_component_bindings` 时，
调用其指定文件和导出符号，并沿用 Plan 的写入权。

输入包含 `date_format_calls` 时，按行核对日期与时间档位，复用项目日期格式器，
并用同一数据及设备语言、地区和时区比对源截图。已省略的部分保持省略。

输入包含 `share_link_calls` 时，沿源码确认每条分享的内容、类型和数量。
Stage 应用用目标 SDK 支持的 Share Kit 打开系统面板。纯文本使用
`SharedData` 的 `utd: uniformTypeDescriptor.UniformDataType.TEXT` 和 `content`。
复制仅用于 Spec 明确允许且分享能力不可用的情况。验证面板、预览和取消回到来源页面。
[Share Kit 接口](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/share-system-share)

**UIKit → ArkTS 映射**:

```typescript
// iOS: UILabel
Text('标题')
  .fontSize(16)
  .fontColor($r('app.color.text_primary'))

// iOS: UIButton
Button('点击')
  .onClick(() => {
    this.viewModel.handleClick();
  })

// iOS: UITextField
TextInput({ placeholder: '请输入' })
  .onChange((value: string) => {
    this.viewModel.keyword = value;
  })

// iOS: UIImageView
Image($r('app.media.icon'))
  .width(24)
  .height(24)

// iOS: UITableView
List() {
  ForEach(this.viewModel.items, (item: ItemModel) => {
    ListItem() {
      this.ItemComponent(item)
    }
  })
}

// iOS: UIScrollView
Scroll() {
  Column() {
    // 内容
  }
}
```

**SwiftUI → ArkTS 映射**:

```typescript
// SwiftUI: VStack
Column() {
  // 子组件
}

// SwiftUI: HStack
Row() {
  // 子组件
}

// SwiftUI: ZStack
Stack() {
  // 子组件（层叠）
}

// SwiftUI: List
List() {
  ForEach(items, (item) => {
    ListItem() {
      // 内容
    }
  })
}

// SwiftUI: NavigationLink
Button('详情')
  .onClick(() => {
    this.viewModel.pathStack.pushPath({ name: 'DetailPage', param: item });
  })
```

#### 3.3 生成 ViewModel

迁移 Swift `String.count`、`prefix(n)` 用于姓名、可编辑文本或业务长度限制时，按扩展字素簇保留计数和截断。ArkTS `string.length`、`slice(0,n)` 按 UTF-16 代码单元计数，`Array.from(string)` 按 Unicode 码点展开。若 Feature Spec 中的目标示例把上述写法当作字素分段，记录来源并回查 iOS 行为。计数器、校验与截断共享相同分段逻辑。候选运行时 API 必须同时通过 SDK 编译与设备实跑，最少覆盖组合重音、ZWJ 表情、旗帜和中文的上限及上限加一。

```typescript
// entry/src/main/ets/viewmodels/HomeViewModel.ets
import { BeanRecord } from '../models/BeanRecord';

@ObservedV2
export class HomeViewModel {
  @Trace items: BeanRecord[] = [];
  @Trace isLoading: boolean = false;
  @Trace errorMessage: string = '';
  
  pathStack: NavPathStack | null = null;

  async loadData(): Promise<void> {
    this.isLoading = true;
    try {
      // PLACEHOLDER: SLICE-2 | 数据加载 | 等待 Slice 2 实现数据服务
      throw new Error('PLACEHOLDER: SLICE-2');
      
      // 未来实现:
      // const data = await this.dataService.fetchItems();
      // this.items = data;
    } catch (error) {
      this.errorMessage = error.message;
    } finally {
      this.isLoading = false;
    }
  }

  handleClick(): void {
    // 处理点击
    this.pathStack?.pushPath({ name: 'DetailPage' });
  }
}
```

#### 3.4 ArkUI 状态与导航一致性

转换 SwiftUI 的 `@State`、`@Observable`、`@Published` 或共享 Store 时，必须让 ArkUI V2 建立与原页面等价的依赖关系。

- 可观察模型使用 `@ObservedV2`，可变字段使用 `@Trace`。读取 `@Trace` 字段计算得到、且会影响 UI 的 getter 必须使用 `@Computed`，不能用普通 getter 代替。
- 页面从共享 Store 读取数据时，通过 `@Param data` 或等价的可观察输入传递同一个 Store，并在页面内用 `@Monitor('data.revision')` 观察写入、计时器和异步持久化完成后的版本变化。不要把 Store 复制成一次性的本地快照。
- 迁移演示数据、seed 和查询时必须保持 iOS 源的排序方向、稳定 tie-breaker 和首屏顺序。禁止为了生成递增/倒序时间戳而反转源列表，也不能把源 `sort`/`order` 语义替换成任意默认顺序。若 Harmony 查询 API 的默认排序不同，显式写出等价 comparator 并在 acceptance evidence 中保留首屏顺序。
- 异步写入完成后，必须先重新加载或整体替换受影响的数组、嵌套对象和派生源，再切换页面或显示成功状态。只修改嵌套对象的普通属性，或只更新一个未被页面读取的计数器，不能作为刷新方案。
- 当多个 Tab 或 `NavDestination` 共享同一 Store，且写入后要求当前页面立即刷新时，在根组件维护递增的 `navigationGeneration`。版本变化时递增它，并把包含 Tabs/Navigation 的完整子树放进 keyed `ForEach`，使用 generation 作为 key 以创建新的页面实例。例如 `ForEach([this.navigationGeneration], (generation: number) => { ... }, (generation: number) => \`${generation}\`)`。仅给外层 `Tabs` 或 `Navigation` 添加 `.id()` 不能替代完整子树重建。
- 对于完成、保存、放弃等动作后重新进入同名的临时页面，使用 `NavPathStack.pushPath` 并设置 `launchMode: LaunchMode.NEW_INSTANCE`。不要使用会复用旧 `NavDestination` 的同名快捷 push。保留用户可见的路由和返回语义。
- 完成后必须执行一次不重启进程的状态链路检查。至少覆盖异步写入后的当前页、返回列表页、重新打开同名页面和放弃/删除后的列表状态，并保留 layout dump 或截图证据。

#### 3.5 处理依赖

**Base 层依赖**:

```typescript
// 依赖 Base-1: Models
import { BeanRecord } from '../models/BeanRecord';

// 依赖 Base-3: Network
import { NetworkService } from '../services/NetworkService';

// 依赖 Base-5: Preferences
import { PreferencesManager } from '../services/PreferencesManager';
```

**Slice 依赖（使用占位符）**:

```typescript
// 等待 Slice 2 实现
// PLACEHOLDER: SLICE-2 | 数据服务 | 等待 Slice 2 实现数据加载逻辑
async loadData(): Promise<void> {
  throw new Error('PLACEHOLDER: SLICE-2');
}
```

#### 3.6 应用身份与签名配置

- 从 iOS `Info.plist`、`Base.xcconfig` 或已冻结的 spec identity 读取 `CFBundleIdentifier`、`CFBundleShortVersionString`、`CFBundleVersion` 和显示名称。将真实值写入 `AppScope/app.json5` 与对应字符串资源，不能把 `com.example.*`、`example` 或模板版本当作最终产物。
- 如果目标工程的 debug/release signing profile 仍绑定模板 bundleName，必须同步更新签名配置或明确写入 `identity_signing_pending` 阻断项。不得在报告中把模板身份标为 PASS，也不能用 unsigned HAP 代替真机安装验证。
- 记录 `source_bundle_id`、`target_bundle_name`、`signing_profile_bundle_name` 和 `identity_status`。身份状态只有在 app.json5、build-profile/signing profile、实际安装包三者一致时才可为 `PASS`。

### Step 4: 布局保真

**尺寸映射**:

| iOS 单位 | HarmonyOS 单位 |
|---------|---------------|
| `points` | `vp` |
| `@2x` | 无需考虑（自动适配） |
| `@3x` | 无需考虑（自动适配） |

**跨设备密度归一化**:

- `points → vp` 只定义单位，不保证两端固定几何在目标屏幕上拥有相同的像素比例。
- 如果 runtime/source frame 提供了 iOS 参考宽度，且目标设备能提供逻辑宽度（`vp`），先计算
  `layout_scale = target_logical_width_vp / source_reference_width_pt`，再把同一设计宽度下的固定几何量（卡片 inset、固定图形宽高、胶囊宽度和固定间距）乘以该比例。
- 只对有明确共同设计宽度、且由 source/runtime frame 证明为固定几何的数值应用该比例。字体字号、动态控件、可滚动内容高度、系统安全区和百分比布局保留语义映射，由目标布局自行测量。
- 对 `largeTitle`、固定两行标题和其他由 runtime frame 明确给出几何边界的展示字号，先按同一个 `layout_scale` 计算目标字号，再用目标设备 Accessibility/layout dump 复核文字 frame。不要把 SwiftUI 的 point 值未经缩放直接当作 ArkUI `vp`，也不要为了字体 rasterization 反复改变卡片和后续内容的位置。
- 记录每个页面或屏幕类别使用的 `source_reference_width_pt`、`target_logical_width_vp` 和 `layout_scale`。没有这三项证据时，沿用 source 数值并把尺寸归一化列为待验证项，不能凭经验套用全局除数。
- 完成首轮构建后，用目标设备 Accessibility/layout dump 与 iOS runtime frame 对齐局部几何，再单变量修正偏差。不要把状态栏、导航栏或字体光栅化差异当作应用布局缩放依据。

当 `presentation` 已冻结目标逻辑宽度时，先生成可追溯的 scale 产物：

```bash
python3 .agents/skills/i2h-execute/scripts/layout_scale.py \
  --ios-accessibility-json <ios-accessibility.json> \
  --target-logical-width-vp <target_width_vp> \
  --out spec/execution/layout-scale.json
```

转换报告必须引用该文件及其输入哈希。没有目标逻辑宽度时不要猜测 scale，保留原值并登记待验证项。

**布局检查**:

1. **间距保真**:
   - iOS padding/margin → HarmonyOS padding/margin
   - 保持相同的视觉间距

2. **尺寸保真**:
   - 固定尺寸 → 固定尺寸
   - 百分比尺寸 → 百分比尺寸
   - Auto Layout 约束 → Flex 布局

3. **对齐方式**:
   - leading/trailing → start/end
   - center → center
   - top/bottom → top/bottom

4. **浮动层与底部安全区**:
   - 任何悬浮 Tab、底部工具条、全局手势层或 `Stack` 覆盖层都必须为页面最后一个可交互控件预留完整的底部 inset。覆盖层不能遮住主按钮、输入框、滚动列表最后一项或弹窗触发区域。
   - 当悬浮层在 routed 页面上持续显示时，把覆盖层的实际 envelope 加上安全区转换成目标逻辑单位，施加在承载页面的 `Navigation` 或等价根容器上，让可滚动内容的 viewport 在浮层上方结束。不要只给 Scroll 内层追加尾部 padding，内层 padding 只能改变滚动到底后的间距，不能修复 viewport 末端的命中遮挡。
   - 使用目标设备的 Accessibility/layout dump 检查覆盖层和底部操作控件的 bounds。对每个包含底部操作的页面执行一次滚动到末尾后的点击 smoke，记录控件可见、可点击且没有被覆盖层拦截的证据。
   - 如果 iOS 初始 viewport 已展示主 CTA，Harmony 首屏 dump 必须包含同一个动作节点。对于 sheet 或配方类页面，把主 CTA 放在固定底部区域，或为 Scroll 预留足够高度，不能只在滚动后才生成该节点。首屏检查和滚动到底检查分别记录，不能用后者替代前者。

### Step 5: 资源处理

**资源引用**:

```typescript
// 图片
Image($r('app.media.icon_home'))

// 颜色
.fontColor($r('app.color.text_primary'))

// 字符串
Text($r('app.string.home_title'))
```

**资源缺失记录**:

```markdown
## 资源缺失
- app.media.icon_home (iOS: home_icon.png)
- app.color.text_primary (iOS: UIColor.label)
- app.string.home_title (iOS: NSLocalizedString("home.title"))
```

### Step 6: 生成 Brief

```markdown
# Brief: HomePage 转换

## 任务信息
- Task ID: page-001
- Page: HomeViewController → HomePage
- Worker: converter
- Status: PASS

## 执行统计
- 开始时间: 2024-11-03T10:00:00Z
- 结束时间: 2024-11-03T10:15:00Z
- 耗时: 15 分钟

## 产出文件
- entry/src/main/ets/pages/HomePage.ets (新建, 150 行)
- entry/src/main/ets/viewmodels/HomeViewModel.ets (新建, 80 行)

## iOS → HarmonyOS 映射
- UIViewController → @Component struct HomePage
- @Published 状态 → @Trace 属性
- UITableView → List + ForEach
- viewDidLoad 的一次性初始化由当前页面 owner 承担，已用重复进出核对
- navigationController.pushViewController → pathStack.pushPath

## 占位符
- 新增: 2 个
  - PH-001: SLICE-2 | 数据加载
  - PH-002: SLICE-3 | 搜索功能

## 资源缺失
- app.media.icon_home (iOS: home_icon.png)
- app.color.text_primary (iOS: UIColor.label)

## 依赖
- 依赖的 Base: Base-1 (Models), Base-3 (Network)
- 等待的 Slice: Slice-2 (数据服务), Slice-3 (搜索)

## 布局保真
- ✅ 主体结构一致
- ✅ 间距保真（误差 <2vp）
- ✅ 组件层级一致
- ⚠️ 部分动画待 Slice 实现

## 问题和风险
- 无

## 下一步
- 等待 Batch Closer 资源 sweep
- 等待 Slice 2 回填数据加载
```


## 质量检查清单

### UI 层面

- [ ] 所有 UI 组件已转换
- [ ] 布局保真（间距、尺寸、对齐）
- [ ] 响应式布局已实现
- [ ] 无 ArkTS 语法错误

### 状态管理

- [ ] 状态属性已声明（@Trace）
- [ ] 状态更新逻辑已实现
- [ ] 生命周期方法已映射

### 业务逻辑

- [ ] 用户交互已实现或占位
- [ ] 数据请求已实现或占位
- [ ] 页面跳转已实现

### 资源

- [ ] 资源引用格式正确
- [ ] 资源缺失已记录
- [ ] 颜色、字符串已使用 $r()

### 占位符

- [ ] 所有占位符已登记
- [ ] 占位符格式正确
- [ ] 占位符原因清晰

### Brief

- [ ] Brief 包含所有必须字段
- [ ] 产出文件列表完整
- [ ] 依赖关系清晰


## 常见问题

### Q1: 如何处理复杂的 iOS 约束？

**A**: 优先使用 Flex 布局，必要时拆分为多层嵌套。

### Q2: iOS 动画如何转换？

**A**: 
- 简单动画直接转换（`.animation()`）
- 复杂动画标记为占位符，等待专门处理

### Q3: 第三方库如何处理？

**A**:
- 查找 HarmonyOS 对应库
- 无对应库时，标记为占位符或自行实现核心功能

### Q4: 运行时快照不可用怎么办？

**A**:
- 仅根据源码转换
- 在 brief 中说明缺少快照
- 不阻断转换


## 派发示例

**主线程派发**:

```typescript
// 1. 加载公共规则
Read('references/agent-prompts/_common.md')

// 2. 加载 converter 派发模板
Read('references/agent-prompts/1-converter.md')

// 3. 派发 converter
spawn_agent({
  description: "转换 HomeViewController",
  prompt: `
${commonRules}
${converterTemplate}

## 任务上下文
- Task ID: page-001
- iOS 文件: ${iosFile}
- 目标文件: ${targetFile}
- 运行时快照: ${snapshotFile}
- 依赖: Base-1, Base-3

请按照上述规则转换页面。
  `
})
```


