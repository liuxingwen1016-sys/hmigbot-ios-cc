# 逐页与功能 Spec 编写交接

正常 `ui_evidence.py` 扫描之后可用已安装的 `spec_authoring.py` 汇总作者输入。每个页面一条，对应确定性的源声明、行号、文件摘要、样式候选、对应状态的原图和原树。功能按现有索引和正式文件列出，使用 Plan 的 AC 解析器。将当前任务的行段和引用交给作者，按现有 `ios_page_meta.py` 合并逐页语义。源图缺失或不符合快照身份时保留原因。

```bash
python3 .agents/skills/i2h-spec/scripts/spec_authoring.py prepare --project-root .
python3 .agents/skills/i2h-spec/scripts/spec_authoring.py check --project-root .
```

`prepare` 写 `spec/.i2h/spec-authoring.json`。用 `--manifest` 可生成单独的只读诊断输入。草稿阶段可重复生成以获取当前文件和观测。写完文档和独立内容复核后，以现有 Spec 门禁检查最终清单、遗漏页面、稳定 AC 和共享动作。清单过期时刷新并审阅受影响内容，最后把清单及其实际引用的文档纳入 Spec 标记。单次生成作者输入只表示材料已列出。

## 结构化页面合同

新作者清单默认使用版本 2。已有版本 1 清单沿用其冻结格式。需要升级时，在正常 replan 边界运行 `prepare --page-contract-version 2`，审阅和批准受影响的交付清单。

在普通页面 Spec 内填写一个 `ios-page-contract` JSON 代码块。顶层含 `schema_version: 2`、`page_id`、`source` 和以下数组或对象。直接复用作者清单 `page_contract_input.source` 的路径及摘要。需要引用局部事实时，用同一来源的 `lines: [起始行, 结束行]` 指向实际声明范围。章节位置和全文摘要由正式入口生成。

| 字段 | 每项要求 |
| --- | --- |
| `components` | `id`、`parent`（根为 null）、`source_kind`、`target_component`、`condition`、`content`、`source` |
| `layout` | 用节点 `id` 绑定一行。填写 `axis`、`alignment`、`spacing`、`size`、`flex_and_clipping`、`safe_area`、`modifier_order`、`source`。用 `basis` 区分 source、container、runtime_observation、system_default |
| `states` | `id`、`source_name`、`source_type`、`source_owner`、`initial_value`、`initial_value_basis`、`lifetime`、`readers`、`writers`、`target_property`、`target_type`、`source` |
| `interactions` | `id`、`node`、`trigger`、`precondition`、`handler`、`effect`、`return_or_dismiss`、`states`、`target_handler`、`acceptance`、`source`。引用既有 AC ID |
| `native_facts` | 按 `page_contract_input.dimensions` 编写。每项有 `status`、`detail`、`source`，unknown 还需 `next_evidence` |

无状态或交互的页面分别在 `not_applicable.states`、`not_applicable.interactions` 写判断依据。未确认的原生事实可以保留在草稿，正式 Spec 门禁会定位未决项。真实渲染、交互、编译和批准差异继续由对应原件和门禁核实。

### 逐态安全区

新的版本 2 清单要求嵌入 `safe_area: {"schema_version":1,"states":[…]}`。已有清单在增量计划中用 `prepare --with-safe-area` 启用。每态填写 `id`、`source`、`status` 与对应原件 `observation_state`。未确认时使用 unknown、reason、next_evidence，完成 Spec 前补证。

观察态填写 `theme`（light、dark）、`layer`（page、modal）、`window_owner`（共享窗口所在页面 ID）、`first_package`。`background` 写负责背景的 `owner` 页面 ID、目标 `id`、源色或资源 `source` 及延伸 `edges`。`foreground` 写目标 `id`、`protected_controls`（控件 ID 数组）和具体 `extension`（仅延伸背景时为 null）。`mode` 按源稿选 background_only 或 window_fullscreen。普通页默认用共享背景延展，前景由系统避让。全屏内容通过共享动态窗口读数保留一次前景避让。

`tab.visibility` 区分 interactive、background、hidden、absent。可见态登记 `ios_frame_pt`、`capsule_id`、`action_ids` 和 `scroll_end`。模态关闭目标以 `restore_to: {"page_id":"…","state_id":"…"}` 固定到同主题批准状态。首包选择覆盖共享壳、消费者、适用主题和模态层。

[华为窗口沉浸式](https://developer.huawei.com/consumer/cn/doc/best-practices/bpta-multi-device-window-immersive/) · [Apple 背景与安全区](https://developer.apple.com/documentation/swiftui/adding-a-background-to-your-view)

### 原生 Form

命中 `native_form` 时收集 `form_layout: {"schema_version":1,"states":[…]}`。旧清单可用 `prepare --with-form-layout` 纳入增量计划。每态填写 `id`、`status`、`observation_state`。未确认时说明 reason 与 next_evidence。每个 `frames` 元素以实际目标 `id` 标识 form、section、heading、row 或 separator，使用 `origin=tree` 加一基 `tree_line`，或使用 `origin=image` 加 `image_box_px`。只登记该状态中预期出现的条件行，原模态宿主单列。

`layer` 缺省为 active，用于普通页或活动 Sheet 内的 Form。确认弹窗覆盖页面、Form 仍在背景时写 background，并在该态原始 iOS 树中为 Form 根节点提供模态之外的真实锚点。其余树框也必须来自同一背景层。正式 Verify 分别核对活动弹窗谓词与背景页面里的 Form，完全被遮挡而无法核实的外观保留未决。

需要对齐整段表单时，在状态的 `layout_links` 中用 `id` 指定 `frames` 中的节点，`parent` 指定同层容器，`after` 指定同父容器中实际在前的行或分组。开关轨道等内部控件使用 `control` 角色，锚定真实外框。正式派发从批准原件算出组间距、行尺寸和控件内缩。无测量证据时保留未决，不从目标主题反推 iOS 默认值。

`style_sources` 分别为 `surface_outline`、`group_spacing`、`row_height`、`insets`、`separator` 填写 `origin`、`detail`。origin 取 declared、inherited、system_default、tree 或 image。显式值与继承项指向当前源码段。Card 及行级尺寸保留各态实际数据。检测到条件控件时，在每态 `conditional_rows` 中按 Swift 行号登记目标 `id` 和 `visible`。可见状态对应完整原件框，隐藏状态检查活动层缺席。打开、滚动、焦点、保存、取消及状态回写依源行为取证。

## 跨页面共享或异步动作

在拥有动作的功能 Spec 定义一次。给出真实源文件范围、字节摘要、即时效果、最终完成、失败和取消。源无某个分支时给出源码依据。引用动作的页面只描述其触发和可见反馈。

~~~action-contract
{
  "action_id": "F001-A01",
  "source": {"path": "App/Store.swift", "line": 12, "end_line": 28, "sha256": "<文件摘要>"},
  "effects": {
    "request": "用户确认后挂起提交，等待仓库结果",
    "completion": "磁盘写入完成后更新列表",
    "failure": "显示错误，保留原列表",
    "cancellation": "确认弹窗取消后保留原数据"
  }
}
~~~

页面/功能消费引用使用同一动作 ID 和真实 AC。

~~~action-use
{"action_id": "F001-A01", "acceptance": ["F001-AC01"]}
~~~

机器门禁核对唯一所有者、实际源范围和消费引用。作者独立核查实现与时序，按一个动作联读源码、拥有定义的功能 Spec、各页面和 AC。返修聚焦受影响对象后，统一运行正式 Spec 门禁。

Plan 的 UI 交付草案会把页面引用的共享动作写入对应单元。正常 Execute 冻结定义页和消费页的摘要及行号，派发包包含动作阶段和 AC，转换回执记录实际读取的输入。
