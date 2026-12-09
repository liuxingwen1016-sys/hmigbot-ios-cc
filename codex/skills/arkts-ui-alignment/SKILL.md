---
name: arkts-ui-alignment
description: 将 iOS UI 设计迁移到 ArkTS/HarmonyOS 的等价实现。当用户需要匹配实际 iOS 原生或自定义视觉效果、把 iOS 布局/控件映射到 ArkTS 等价物（含 SymbolGlyph 图标体系、颜色/间距/字号对齐）时触发。即使只说"还原这个iOS界面""图标怎么对应"也应触发。不适用于 ArkTS 原创组件设计（用 arkts-component-builder）。
metadata:
  type: domain
  domain: ui
  tags:
  - ui
  - ios-migration
  - symbolglyph
  - material-design
---
# ArkTS UI Alignment — iOS UI 迁移对齐

## API 版本

本 skill 基于 **API 12+**（HarmonyOS 5.0.0+）。UI 相关导入：

- ArkUI 组件：内置，无需额外导入
- SymbolGlyph：内置，资源引用 `$r('sys.symbol.xxx')`
- 弹窗：`import { promptAction } from '@kit.ArkUI'`

遇到版本兼容性或其他不确定的 ArkTS 知识点，参阅 arkts-knowledge-verifier skill。

---

## 生成约定

先读当前 [iOS 执行阶段](../i2h-execute/SKILL.md) 和 [原生样式配方](../i2h-execute/references/ios-style-recipes.md)。复用已批准的页面宿主、最低运行 API 和项目的 ArkUI V1/V2 状态模型。局部样式从源声明、同态原图原树和已有资源确定，编译与原生取证分别记录。

---

## iOS → ArkTS 组件映射表

| iOS 元素 | ArkTS 组件 | 备注 |
|-------------|-----------|------|
| SwiftUI TabView / UITabBarController | Tabs 或经批准的 tab shell | 保留独立栈、选中态与返回 |
| sheet / UIKit present 模态 | bindSheet / 内容覆盖 / 自定义弹层候选 | 依实际展示/关闭行为选择 |
| SwiftUI List / UITableView / UICollectionView | List / LazyForEach | 保留数据源与稳定身份 |
| SwiftUI Grid / UIKit collection layout | Grid / 组合布局 | 依实际约束 |
| SwiftUI Text / UILabel | Text / Span | 本地化、样式、截断 |
| TextField / SecureField / UITextField | TextInput / TextArea | 绑定、焦点、提交、安全输入 |
| Image / UIImageView | Image / 已批准符号替代 | 实际资源、布局与 scale |
| Toggle / UISwitch | Toggle | 原状态与副作用 |
| Slider / UISlider | Slider | 连续更新与提交分开 |
| Menu / UIMenu | Menu / 自定义菜单 | 真实动作与状态 |

> 详细映射 + 代码示例见 `references/layout-mapping.md`

---

## SymbolGlyph 图标体系

### 已验证可用名称（编译验证通过，按类别速查）

以下名称经 DevEco Studio 真机编译验证**存在**，可直接 `$r('sys.symbol.<名>')` 使用：

- **导航/箭头**：`house` `chevron_left` `chevron_right` `chevron_up` `chevron_down` `arrow_left` `arrow_right` `arrow_up` `arrow_down` `arrow_2_circlepath`
- **列表/布局**：`list_bullet` `line_3_horizontal` `square_grid_2x2`
- **媒体控制**：`play_fill` `pause_fill` `playpause_fill` `backward_fill` `forward_end_fill` `backward_end_fill` `speaker_wave_2_fill` `mic` `mic_fill` `repeat` `repeat_1` `shuffle`
- **账户/隐私**：`person` `person_fill` `person_2` `lock` `eye` `eye_slash`（密码框显示/隐藏 = `eye` / `eye_slash`）
- **状态/标记**：`checkmark` `checkmark_circle` `checkmark_circle_fill` `xmark` `xmark_circle` `xmark_circle_fill` `plus` `plus_circle` `minus_circle` `info_circle` `exclamationmark_circle` `questionmark_circle`
- **常用操作**：`magnifyingglass` `trash` `gearshape` `envelope` `bell` `bell_fill` `heart` `heart_fill` `star` `star_fill` `bookmark` `bookmark_fill` `link` `paperplane` `paperplane_fill` `hand_thumbsup`
- **内容/时间**：`doc` `folder` `folder_fill` `calendar` `calendar_badge_plus` `clock` `camera` `camera_fill` `map` `flag` `bolt`
- **电商**：`cart` `cart_fill` `bag` `bag_fill` `gift` `gift_fill` `creditcard`
- **其它**：`wifi` `sun_max` `moon` `cloud`

### 已验证【不存在】+ 替代方案（编译报 `Unknown resource name`）

| 猜测名称（不存在） | 替代 |
|---|---|
| `forward_fill` | **`forward_end_fill`**（前进/下一首；`forward_fill` 本身不存在） |
| `ellipsis` / `dot_3_horizontal` | `line_3_horizontal` |
| `square_and_arrow_up`（分享） | `paperplane` / `paperplane_fill` |
| `tray_arrow_down` | `envelope` |
| `chart_bar` | `square_grid_2x2` |
| `eye_fill` / `eye_slash_fill` | `eye` / `eye_slash`（无 `_fill` 后缀） |
| `location` / `location_fill` | `map`（无 `location` 裸名） |
| `photo` | `doc` / `square_grid_2x2` |
| `music_note` | `speaker_wave_2_fill` |
| `tag` / `doc_fill` / `person_circle` / `slider_horizontal_3` | 改用上方已验证名 |

### 使用规范

```typescript
// 标准用法
SymbolGlyph($r('sys.symbol.house'))
  .fontSize(22)
  .fontColor([Color.Black])

// 条件颜色（选中/未选中）
SymbolGlyph($r('sys.symbol.play_fill'))
  .fontSize(20)
  .fontColor(this.isActive ? [Color.Black] : ['#99182431'])
```

### 图标来源

优先复用源工程已有且已批准的图像资源。源使用系统符号时，核对目标 SDK 的符号、轮廓、填充、笔画、可见尺寸和选中态。可用候选需通过当前 SDK 与实拍检查。源图标无法匹配时保留差异。符号颜色参数采用数组。

---

## 颜色和字号

逐角色绑定 SwiftUI/UIKit 明确值或源颜色资源，保留浅深色、alpha 和原字号语义。输入正文与占位分开。系统色、继承样式及当前 SDK 默认值要结合原生状态确认。源码不能解析颜色时使用已批准原图的取色结果和相应误差标准。

### 系统颜色资源

```typescript
// 推荐使用系统语义色（随深色模式自动切换）
$r('sys.color.ohos_id_color_text_primary')     // 主文字
$r('sys.color.ohos_id_color_text_secondary')   // 次要文字
$r('sys.color.ohos_id_color_background')       // 背景色
```

---

## 间距系统

尺寸优先取源码与目标容器约束，固定值沿用已确认的坐标投影。下面是无源规格的独立样例刻度。

| 级别 | 值 | 用途 |
|------|---|------|
| xs | 4vp | 紧凑间距 |
| sm | 8vp | 列表项内间距 |
| md | 12vp | 组件间距 |
| lg | 16vp | 区域间距、标准 padding |
| xl | 20vp | 大区域间距 |
| xxl | 24vp | 页面边距 |

```typescript
// 示例
Row() { ... }
  .padding({ left: 16, right: 16, top: 8, bottom: 8 })
  .margin({ top: 12 })
```

---

## Tab 栏方案

原生悬浮底部标签栏用 [arkts-floating-tabbar](../arkts-floating-tabbar/SKILL.md)。通过原图、原生树和行为确定浮层归属，保留原页签导航栈、实际选中态及底部避让。当前原生与兼容实现的选择由 [已批准的 Tab 规格](../i2h-execute/references/ios-floating-tabbar.md) 决定。

源为顶部单选分段时用 [ios-ui-segmented-control](../ios-ui-segmented-control/SKILL.md)。源为分页时保留真实滑动、指示器与选择状态。

---

## 药丸指示器 Tab 样式

Material 3 风格的底部 Tab 栏（药丸形背景指示选中态）：

```typescript
@Builder
tabBarItem(index: number, title: Resource, icon: Resource) {
  Column() {
    // 药丸形背景
    Column() {
      SymbolGlyph(icon)
        .fontSize(22)
        .fontColor(this.currentTabIndex === index ?
          [Color.Black] : ['#99182431'])
    }
    .width(48)
    .height(28)
    .borderRadius(14)
    .backgroundColor(this.currentTabIndex === index ?
      '#1F000000' : '#00000000')
    .justifyContent(FlexAlign.Center)

    Text(title)
      .fontSize(10)
      .fontColor(this.currentTabIndex === index ?
        '#182431' : '#99182431')
      .margin({ top: 2 })
  }
  .layoutWeight(1)
  .justifyContent(FlexAlign.Center)
  .height('100%')
  .onClick(() => { this.currentTabIndex = index; })
}
```

> 完整代码见 `references/visual-patterns.md`

---

## 封面图 + Fallback 模式

网络图片 + 文字首字母占位符：

```typescript
if (this.coverUrl.length > 0) {
  Image(this.coverUrl)
    .width(40).height(40)
    .borderRadius(6)
    .objectFit(ImageFit.Cover)
} else {
  Column() {
    Text(this.title.length > 0 ?
      this.title.charAt(0).toUpperCase() : '?')
      .fontSize(18)
      .fontWeight(FontWeight.Bold)
      .fontColor(Color.White)
  }
  .width(40).height(40)
  .borderRadius(6)
  .backgroundColor('#BDBDBD')
  .justifyContent(FlexAlign.Center)
}
```

---

## 常见错误

### 1. Emoji vs SymbolGlyph 混用
```typescript
// ❌ emoji 大小不可控
Text('📋').fontSize(22)  // 实际渲染大小不确定

// ✓ SymbolGlyph 大小精确可控
SymbolGlyph($r('sys.symbol.list_bullet'))
  .fontSize(22)
  .fontColor([Color.Black])
```

### 2. 使用不存在的 symbol 名称
```typescript
// ❌ 编译报 Unknown resource name
SymbolGlyph($r('sys.symbol.tray_arrow_down'))

// ✓ 使用已验证的名称或查阅清单
SymbolGlyph($r('sys.symbol.envelope'))
```

### 3. 浮动标签栏遮挡或断开导航

从源记录推入详情、弹层打开、返回和切换时的标签栏可见性。按当前悬浮栏配方选择实际宿主，共享标签栏由根容器持有。用原生树确认可点区域与正文安全区，实拍对照遮挡和已选外观。

---

## 生成检查清单

- [ ] iOS 组件已查对照表找到 ArkTS 等价物
- [ ] 核对源图标资源、可见轮廓、尺寸和状态变体
- [ ] Symbol 名称来自已验证清单
- [ ] 服从源颜色、字体、占位及主题规则
- [ ] 核对源外框、容器尺寸提案、内边距及对齐
- [ ] 核对标签栏宿主、选中状态、独立导航栈及安全区
- [ ] 封面图有 fallback 占位
- [ ] 没有使用 `any` 类型
- [ ] 导入使用 `@kit.*` 格式

---

## 跨 Skill 协作

| 需要什么 | 读取哪里 |
|---------|---------|
| UI 组件详细模板 | `arkts-component-builder/SKILL.md` |
| 导航方案 | `arkts-navigation-builder/SKILL.md` |
| 状态管理 | `arkts-state-manager/SKILL.md` |
| 动画效果 | `arkts-animation-builder/SKILL.md` |
| 业务功能模式 | `arkts-pattern-library/SKILL.md` |
| 验证 API | `arkts-knowledge-verifier/SKILL.md` |

> 完整路由矩阵见 `arkts-knowledge-verifier/references/skill-routing-guide.md`

---

## References

- `references/layout-mapping.md` — iOS→ArkTS 组件映射详细版 + 代码示例 + 单位转换
- `references/visual-patterns.md` — 药丸 Tab 栏 + 封面 fallback + MiniPlayer + SymbolGlyph + 阴影卡片
- 遇到版本兼容性或其他不确定的 ArkTS 知识点，参阅 **arkts-knowledge-verifier** skill
