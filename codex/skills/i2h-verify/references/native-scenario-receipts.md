# 原生场景、夹具与到达证据

为新的原生runner使用随包`uitest_scenario.py`，在每个真实断言完成后立即记录步骤。场景中途失败时，原步骤、原树及错误仍保留；不要等场景函数返回后再汇总步骤，也不要用语义步骤名猜checkpoint文件名。

```python
from uitest_scenario import ScenarioRecorder

recorder = ScenarioRecorder(run_dir, context, approved_cases)
# context由当前签名包、设备和本次runner/夹具得出
# 必需bundle、device、hap_sha256、runner_sha256、fixture_sha256
if recorder.fixture("save_record", ready=observed_fixture_ready,
                    reason="既有未完成会话不满足本场景前置"):
    with recorder.case("save_record"):
        tree, path = capture_and_assert_saved_record()
        recorder.step("record-visible", path, checkpoint="saved-list-row")
```

示例回调由项目按当前iOS行为与实际用户入口实现，不调用内部状态探针。`step`只接受本次run目录里的原始JSON树，核对唯一前台应用窗口并绑定文件摘要。传入`step`的`layout`必须是绝对路径：相对路径会按调用方cwd静默解析成另一个文件，因此被明确拒绝；路径须落在本次run的`input_root`或run根之内，符号链接同样拒绝。写入回执的布局引用与之不同，是run相对路径（见下文`project_layout`的显示名说明）。通过场景至少有一个步骤。异常会写ERROR或断言FAIL并继续抛出，由外层按前台、权限、传输等实际条件决定是否停止设备操作。不要吞掉前台变化继续点击。

回执使用`evidence_contract: native-scenario-v2`。正式`acceptance_plan.py behavior`会重读所有步骤原树并复算摘要。兼容旧回执时仍报告其原状态，同时列出`step_evidence.missing_count`，不将空引用补成已验证。语义步骤记录证明一次操作的观察，AC通过还需要原Plan批准的具体断言。

共享JSON文件更新或删除的AC可按[受保护文件证据](../../i2h-plan/references/native-file-evidence.md)增加数据断言；正式行为消费者会复核只读命令原文、前后UI与包/设备上下文，不消费采集器PASS作为结论。

## 把AC绑定到实际步骤

新Plan断言可使用`layout_from_step: true`，代替猜测`layout`文件名。两字段不能同时使用。

```json
{"step":"record-visible","layout_from_step":true,"present":[{"id":"savedRecord","text":"测试记录"}]}
```

门禁只对v2回执解析这个显式绑定，从对应语义步骤取得真实layout路径和摘要，再检查已批准选择器。支持`layouts/023-actual.json`一类嵌套产物。旧Plan的`layout`和旧回执仍按原合同处理；不根据旧标签自动补造新绑定。

运行历史项目驱动前，先离线加载当前批准Plan和安装交接，核对全部场景与断言能被驱动读取，再开始设备安装或数据夹具操作。工具支持`layout_from_step`，不代表历史驱动里直接索引`assertion["layout"]`的加载器也支持；加载失败是驱动缺陷，不能删掉新绑定或修改批准Plan来绕过。若必须保留历史场景方法，仅在驱动内建立临时的捕获路径映射，保留原选择器、关系、场景顺序和全部断言，并逐项核对映射前后的谓词相同。文件名由本次捕获器决定；正式回执仍必须在实际捕获后记录真实路径和摘要，不能由映射表补造通过步骤。历史失败及其输入摘要保留，修正后重新运行批准范围。

仅按原验收要求选择证据。一个AC包含多个效果时，各效果分别取证；状态字段、绘制内容、实际语音或持久化结果不能互相替代。同名字段应按导出器语义解释，不把checked自动等同于isSelected。需要而现有导出未提供的属性，可选择适用的补充取证；补采成功或源码声明不等于预期值已观察。未涉及相应能力的项目不增加额外场景，保留实际未观察部分的缺口。


## 重复运行的夹具

进入场景前核对原生UI中的真实前置。存在未完成任务时，先验证归属与本场景要求；没有合法准备方法时用`fixture(..., ready=False, reason=...)`留下NOT_RUN和FIXTURE_DEFECT，保留原分母，其余独立场景继续。不删除用户数据或把旧会话当作新建成功。

新记录可能在惰性列表首屏之外。`reveal_record(read_layout, ready, reveal, bundle=..., max_actions=6)`先观察当前树，再调用项目已批准的搜索或滚动回调并重新核对前台及真实记录。最多执行指定次数，重复树或耗尽时停止；“没在首屏找到”不等于“没有落库”。`ready`应限定当前列表中唯一、完整可见的目标行，避免匹配背景或同名旧数据。

`project_layout(path, *, bundle, watched_ids=(), max_nodes=80, max_text=160, run_root=None)`给模型读取有界观察，最多16个关注ID、200节点，并标明省略和文本截断。它绑定完整原树SHA-256，原树保持不变。投影不替代正式验收输入。

默认不传`run_root`时，绝对输入只显示其basename，普通相对输入按原样保留，宿主绝对路径不会写进回执。传`run_root`时输入按run目录解析，输出的是run相对路径；越界、符号链接或缺失文件都被拒绝。两种情况下SHA-256都由宿主从原件复算，原件保持不变。

配置里的`native_scenario_evidence`字段和回执里的`evidence_contract`是两个不同的东西：前者是项目/Plan侧的配置项，后者是回执自己声明的合同名（`native-scenario-v2`）。不要把二者互相当作对方的证据，配置存在也不代表回执有效。

## 原生页面状态观察

单Ability应用可有多个语义页面共用同一`pages/RootView`。不得把源页面ID与原生route字符串机械比较，也不得把期望页面标签当作已观察事实。

在已批准的`ui-delivery-approved.json.verification_states`中，为目标状态提供来自源码映射与实际可见控件的`target_observation`：

```json
{"bundle":"com.example.test","page_path":"pages/RootView",
 "present":[{"id":"recordList"}],"absent":[{"id":"recordEditor"}]}
```

实际键值按项目确定并沿原Plan审阅。`present`要求每项唯一匹配，`absent`要求不可见，两者都限定在唯一前台应用窗口内；默认作用域和`within`收窄见下。scope保留该谓词，清单摘要绑定它。

带祖先收窄的完整谓词示例（`present`/`absent`仍是同级必需字段）：

```json
{"bundle":"com.example.test","page_path":"pages/RootView",
 "within":{"ancestor":{"id":"recordRow"}},
 "present":[{"id":"title"}],"absent":[{"id":"editor"}]}
```

可见的原生模态是活动层：模态存在时，被它覆盖的页面控件不再算作当前可见状态，断言要针对活动层内的控件，不能把底层页面当作已到达。同一次观察里出现多个彼此独立的叶模态时，默认拒绝该观察（无法确定哪一层才是当前状态），保持未验证。唯一的例外是同一已确认前台窗口内的多层叶模态只能是`SheetPage`或`ModalPage`，且至少有一个`SheetPage`：每个`SheetPage`直接挂在各自的独立`SheetWrapper`下，page与其own wrapper都带严格布尔（或`'true'`/`'false'`）的`focused`且两者取值一致；每个`ModalPage`自身必须带显式严格布尔`focused`，不能借用聚焦子控件。各分支容器（`SheetWrapper`或直接作为分支的`ModalPage`）互不相同，且共享同一个已记录的非None直接父节点：未记录的父节点视为未知，未知不能当作共同祖先。全部分支中恰好一个own `focused`为`true`时，以该分支的叶（聚焦的`SheetPage`或`ModalPage`）作为活动层（Sheet自有的FocusHub与FocusSheetId联动，故同一链上wrapper与page的own focused一致）。数组顺序、最大`zIndex`、普通子节点或`TextInput`的焦点、以及期望谓词本身都不能用来推断层级。其余任何多模态组合——含Popup/Dialog等混合类型、缺`focused`、空串、整数、无wrapper、直接父不同或不明、两个`true`、两个`false`、父子`focused`矛盾、仅后代聚焦、没有`SheetPage`——都继续拒绝并保持未验证。拒绝时错误信息保留原前缀，并附有界的模态定位摘要（最多8层，逐层列type/bounds/zIndex/own focused/父索引/子树节点数），摘要不含节点文本，也不输出整棵树。没有模态的页面不需要为模态补造`absent`：不存在活动层时不要虚构额外谓词。

`present`和`absent`是谓词里同级的必需字段。默认`present`只在唯一前台窗口的活动原生模态层内匹配（不存在活动模态时才退回整个前台窗口），默认`absent`要求在整个前台窗口内不可见。`within`是可选项，取值不是数组，也没有嵌套的`present`/`absent`，只有一个键：`{"ancestor":<选择器>}`。给出`within`后，祖先必须在活动层内唯一匹配，`present`/`absent`同时收窄到该祖先的后代；祖先本身不算后代，不能作为目标；隐藏子树不参与匹配。

可用同级可选 `descendants` 在一帧同时验证独立控件与指定的父子关系。每组 `ancestor` 在 `present` 的作用域内唯一匹配，`descendant` 在该祖先的可见子树内唯一匹配。记录中保留实际匹配的两个节点，谓词摘要覆盖这些关系。

```json
{"bundle":"com.example.test","page_path":"pages/RootView",
 "present":[{"text":"移动到取景框内"}],"absent":[],
 "descendants":[{"ancestor":{"type":"Button","enabled":false,"clickable":false},
                 "descendant":{"type":"Text","text":"使用这些文字"}}]}
```

自定义Stack浮层的语义无法自动推断：任意浮层节点究竟是页面内容还是模态，工具不能凭节点类型猜。要做出到达断言，仍须使用Plan已批准的排他控件，并按混淆态取证（同时记录底层与浮层的可见性），不能承诺所有弱谓词都能唯一识别状态。

`capture_checkpoint` 接收批准的 `target_observation`，在截图前后重算谓词和活动层。活动层出现、消失或换成另一层时，阻止正式回执。在 `record_arrival` 回调中将 `pre_capture_tree` 传给 `write_visual_arrival`。回执记录前后两份原树及摘要、真实 bundle、native route、活动层、匹配控件和谓词摘要。语义标签使用 `declared_page_id/declared_state_id`。原生 smoke、`capture-index`、正式视觉归档和 capture finalizer 都会重放前后原树。

没有批准谓词的旧回执仍标为 `legacy_runner_declared_not_native_observation`。已有批准谓词但缺截图前原树的历史回执需要重采才能用于当前严格验收。完整新验收在阶段断点使用 `activate-protection --require-observed-visual` 启用严格视觉观察。缺谓词时先按原审批补齐输入。

## 分段暂停与续跑边界

到场景边界后用`recorder.pause(fixture_ready=True)`写出`PAUSED_AT_SCENARIO_BOUNDARY`检查点。`fixture_ready`必须是重新观察后的真实`True`：暂停前要再次确认该边界的设备夹具确实就绪，不能按调用方假设填写。暂停保留完整`planned_cases`分母、已跑场景中已记录的逐场景fixture和全部步骤证据，只追加边界标记、`next_scenario`和`fixture_setup`。

```python
checkpoint = recorder.pause(fixture_ready=boundary_fixture_reobserved)
resumed = ScenarioRecorder.resume(run_dir, context, checkpoint, fixture_ready=resume_fixture_reobserved)
```

只有非空、有序且全部PASS的场景前缀才能暂停。中断中的场景、FAIL/ERROR场景、已记录但FAIL的逐场景fixture、属于未完成场景的fixture、以及未重查夹具的边界都不算干净前缀：保留原状态和原分母，不要补造成通过。逐场景fixture沿用既有的可选合同：已经记录的fixture必须属于已完成PASS前缀且`status`为`PASS`；没有记录的可选项不补造，也不宣称逐场景fixture绝对必需。暂停与续跑共用同一份运行上下文，其中按原合同携带`visual_scope_sha256`一类的摘要；续跑时逐字段比对，不能更换或省略。续跑回执按原合同携带`resume_from`（路径、摘要、`prior_passes`），只列出本次剩余的`planned_cases`，不重写父回执。汇总按顺序传入检查点和续跑回执，并逐级核对到最上级祖先：设备、bundle、签名包、runner、夹具、批准范围、场景顺序和每一级`resume_from`都要一致，不能只看最近一级，因为上级本身也可能是续跑回执。独立分段（不经过暂停检查点）仍然可用，各段按原合同提供同包、同设备、同运行上下文的完整字段。

## 归因不改验收结果

原始PASS/FAIL/ERROR/NOT_RUN保持不变。额外`root_cause`轴支持PRODUCT_FAIL、RUNNER_DEFECT、FIXTURE_DEFECT、EVIDENCE_STALE、ENVIRONMENT_BLOCKED、EVIDENCE_GAP、UNDETERMINED。runner可附`{"category":"RUNNER_DEFECT","reason":"实际字段读取位置错误"}`，报告标注为runner声明，不能当独立根因真值。

设备超时、前台变化和能力阻断保留原生诊断。单纯CheckpointTimeout保持UNDETERMINED，不自动判产品未实现。`repair_triage.py`只给责任与优先级，不改验收结论或自动派产品修复。修正后仍须用原批准场景复测。

## 状态与证据边界

`BLOCKED` 和 `DEFERRED` 是既有验收状态，本文档不新造状态。`PARTIAL` 只出现在汇总视图，表示同一范围内既有通过项又有未完成项，不改变任何单项的原状态。

配置合同存在、字段为空、或代码里已经出现某个能力，都不等于该功能在真实设备上通过。真实功能通过仍以批准场景在真机重放、并绑定本次运行的原树为准。

`missing_object`、`owner`、`trigger`、`ac_refs` 等是分诊建议，用来指出需要补齐的输入；当前不宣称据此自动配置修复队列，也不据此自动通过任何验收项。

### 指定设备扩展属性

`capture_uitest_artifact(..., kind='layout', layout_attributes=('uniqueId',))` 可向支持的设备传递原生 `dumpLayout -e uniqueId`，也可与 `layout_mode='extended'` 的 `-a` 合用。先读取目标设备 `uitest help` 确认参数，并按本机实际返回核实支持的字段名；帮助中存在 `-e` 不代表支持任意无障碍属性。标准导出缺少某属性时，不能从源码属性声明或截图反推实际无障碍语义。原始JSON逐字节保存，既不扁平化扩展字段，也不把缺失字段填成预期值；不支持或未导出所需值时保留未验证状态，不静默回退后报通过。

### 运行时 ArkUI 属性

`arkui_inspector.capture_arkui_inspector(path_txt, bundle=target_bundle, send=logged_hdc)` 可采集已归属目标应用的原生窗口 inspector。该函数只读窗口信息与进程cmdline，输出头部身份及前后焦点一致后原文落盘；不启动应用或启用无障碍服务。属性值与标准UITest通过节点原生ID、类型及位置对应，消费合同见[原生inspector属性证据](../../i2h-plan/references/native-inspector-evidence.md)。运行时属性范围不能扩大成实际语音、绘制或系统效果通过。
