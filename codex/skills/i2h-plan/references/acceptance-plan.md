# 原生 UITest 验收绑定

## 在升级边界启用保护

安装输出及`acceptance_plan.py --project-root <工程> scope-status`明确报告ACTIVE或NOT_CONFIGURED。
存量项目保留既有配置。由已批准范围的保管方提供独立快照与其摘要，在原Plan标记有效的阶段断点执行：

```bash
python3 .agents/skills/i2h-plan/scripts/acceptance_plan.py --project-root . activate-protection \
  --approved-snapshot spec/approved-device-scope.json --sha256 <已核实的文件摘要>
```

命令核对快照与当前已批准schema-3 Plan的成员及顺序，保留全部用户配置，不改Plan、marker、AC或快照，
仅接入范围保护和`native_scenario_evidence: native-scenario-v2`。失败不改配置。
接入后运行原Plan预检和断点门禁；旧runner需换为增量步骤记录后再执行。
已审视觉谓词准备好时可加`--require-observed-visual`，严格拒绝缺少原生状态观察的到达回执。
新回执、列表夹具、`layout_from_step`及视觉谓词见[原生证据合同](../../i2h-verify/references/native-scenario-receipts.md)。

从已确认范围和现有 UITest runner 的场景契约选择可观察的 AC。每个绑定至少需要一个有明确断言的步骤和一份原始控件树。对于持久化、拒绝、二次确认等行为，选择实际发生该行为的证据。仅到达页面不足以绑定这类 AC。未找到直接验证方法的 AC 留在清单中，由工具标记未绑定。
共享JSON文件的数据结果可用[受保护文件断言](native-file-evidence.md)，与原生UI谓词共同验证，并在正式行为报告中绑定全部原文摘要。

涉及控件状态与截图外观的复合要求可用[原生截图断言](native-visual-evidence.md)。`native_visual` 与同一步骤的控件树断言共同判定，报告固定原图、采集区间、审核意见和条款摘要。

`native_host` 引用独立受保护会话的证据及其摘要，同时沿用已批准的应用场景范围。可验证[原生应用点击与状态转换](native-app-transition.md)、[系统桌面服务卡片刷新](native-form-refresh.md)或[桌面快捷入口](native-launcher-shortcut.md)。

复合路由条款可使用[受保护的 RDB 和原生界面证据](native-rdb-flow.md)，在同包同设备下联合验证点击、URI、冷启动及多份数据库快照。

需要用签名测试伴包装入一次性数据库时，可使用[受保护的原生夹具证据](native-rdb-flow.md#一次性签名测试夹具)。先绑定测试伴包和正式候选的安装，再重放真实运行产生的界面、数据库或文件观察。

相册条款可使用[受保护的选图证据](native-photo-picker.md)，关联应用入口、系统网格和预览、精确媒体 URI、导入文件及选图后的应用状态。

系统主题和字号条款可使用[受保护的系统外观证据](native-system-appearance.md)，对照系统设置前后状态和同一签名应用界面的变化，复核系统设置已恢复。

明确写出视觉时长的进度环条款可用 `protected-native-bounded-annular-motion-v1`。一个 `native_host` 绑定引用同一签名包、设备、场景和活动层的普通与减少动态录屏。两段均提供原始 MP4、前后原树及系统设置往返记录。`claim.duration_ms` 必须等于源条款写明的时长，`claim` 同时声明弧线颜色、触发控件变化阈值和已知步长。`captures.enabled` 和 `captures.disabled` 各提供项目内 `host_handoff` 和本证据目录内 `recording` 引用。安装版用 ffmpeg 和 NumPy 从原 MP4 重算帧与时间戳。结果限于已采样帧内的时长上界，低于采样间隔的变化仍需另行测量。

同一源位置还有倒计时节奏要求时，可对该条款绑定 `protected-native-countdown-annular-motion-v1`。绑定包含 `criterion_sha256`、已绑定时长条款的 `motion_criterion_id` 和当前 `motion_criterion_sha256`。两条视觉条款须各有一个相同的 `真:` 源位置。工具直接从时长条款取原成对录屏，核对原数字、圆环阶跃和实际帧间时窗。有 Node.js 时优先使用随包分发的离线 OCR。没有 Node.js 的 macOS 主机可使用 Apple Vision 和 Swift 工具链，也可用 `I2H_COUNTDOWN_OCR=vision` 显式选择该路径。两种方式均需 Pillow 和原录屏解码依赖。计时收集使用原两份采集身份，重新绑定同一录屏不计作新采集。

相机预览释放与重开可用 `protected-native-camera-release-v1`。同一签名应用在受保护会话中记录打开前、打开、关闭、重开和最终关闭五个界面状态。每个状态都绑定同一应用进程的两份连续 CameraService 快照。回放检查点击承接、关闭时会话和帧输出归零、重开时使用新输出，以及设备数据已恢复。该合同验证系统帧输出的生命周期。OCR 识别结果使用自己的原始证据。

编写 `spec/baseline/plans/acceptance-bindings.draft.json`，示例：

```json
{
  "schema_version": 1,
  "planned_cases": ["invalid_name_save", "restore_saved_record"],
  "bindings": [
    {
      "requirement_id": "F001-AC01",
      "scenario": "invalid_name_save",
      "assertions": [
        {
          "step": "save_rejected",
          "layout": "invalid-name-after-save.json",
          "present": [{"id": "nameError", "text": "名称不能为空"}],
          "absent": [{"id": "successNotice"}]
        }
      ]
    }
  ]
}
```

需要完整功能验收时，`planned_cases` 按已确认的 runner 执行顺序列出全部场景 ID。

沿用已批准的目标设备范围时，由确认范围的一方将有序 `planned_cases` 保存到独立的
项目内 JSON，并在 `.migbot/config.json` 配置
`"prior_behavior_approval": {"path": "spec/approved-device-scope.json", "sha256": "<文件 SHA-256>"}`。
该配置也支持引用前一轮已批准的目标 Plan 副本。用当前目标 Plan 作为自身的范围来源会被拒绝。
预检、封存、断点与正式行为汇总均核对该快照。省略范围、增删场景、换序或改动快照字节会失败。
确需变更先走原 Plan 审批并记录确认，随后更新快照引用。iOS 源旅程只提供目标用例的行为依据。
包括未单独绑定 AC 的必跑场景，以及主场景和断言引用的辅助场景。ID 必须唯一，列表不能为空。
把场景列表及总数与 AC 绑定一并纳入本轮 Plan 审批摘要。

每个断言的匹配字段必须出自真实 runner 的 HarmonyOS UITest 控件树，匹配只检查可见控件。断言默认使用绑定的场景。验收条件需要跨场景证据时，可在断言内指定 `scenario`，例如分别验证边界内保存和边界外拒绝。每个断言从对应通过场景的回执读取步骤和图树。涉及多个回执时要求同设备、同签名包、同 runner 和同夹具摘要。测试设计需另行说明输入和操作。
外观切换可用可见节点的 `backgroundColor` 核对渲染结果。从原生运行前后的树分别绑定颜色值，同时核对选择控件的当前值。颜色值沿用 UITest 导出的格式。
原生页签把选中状态和标签放在不同节点时，断言可增加 `descendants`。每项包含 `ancestor`
和 `descendant` 两个选择器。例如祖先为 `{"type":"Column","selected":"true"}`，后代为
`{"type":"Text","text":"豆档案"}`。两个节点都须可见，标签必须位于匹配祖先的子树中。
`present` 可为空数组，此时至少需要一项父子关系断言。

`adjacent_siblings` 用于证明同一原生父容器内的两个控件直接相邻。每项声明 `before` 和 `after`
两个选择器。两端必须在同一活动层内唯一出现，按声明顺序占用原始子节点列表中相邻的索引，并完整落在窗口可见区域内。
中间的隐藏节点也会使断言失败。需要时用 `obstructions` 声明自定义覆盖控件。此断言须使用 schema-3 Plan
和 `layout_from_step: true` 绑定原生采集步骤，单独使用时仍填写 `"present": []`。

```bash
python3 .agents/skills/i2h-plan/scripts/acceptance_plan.py seal \
  --draft spec/baseline/plans/acceptance-bindings.draft.json
```

工具按原验收条件和 Slice 重建 AC 清单。带 `planned_cases` 的草稿封存为
`spec/baseline/plans/acceptance-plan.json` schema 3。该文件保留有序场景列表、AC ID、规格路径、
既有标题摘要，以及绑定标题和缩进续行的 `criterion_sha256`。沿用 Plan 审批和原有 schema-2
完成标记，标记中的文件摘要同时绑定场景范围和 AC。Verify 及历史回执重放会复核标记和条款摘要。
范围或判定条件变化时，复核绑定、重新封存，按当前 Plan 流程审批。

省略 `planned_cases` 的草稿继续封存为 schema 2。已批准的 schema 1 和 schema 2 Plan
继续可读，安装和 Verify 保留原文。CHECK-5 将这类 Plan 的场景分母标为继承自旧版 runner 回执和 AC 绑定。
运行时证据生成、测试结果和页面状态继续由相应工具写入。

沿用既有场景设计前，可用 `acceptance_plan.py --project-root <当前工程> compare-draft --previous-project-root <历史工程> --previous-draft <历史草稿> --draft <当前草稿>` 对账。
报告比较验收条款的标题与归属于该条款的缩进续行，包括「源」「判」「真」，区分 ID 缺失、同 ID 正文变化与原文一致。仅标题相同的不同编号不会列为同文。
报告中的 `digest` 沿用正式 Plan 的标题摘要。续行单独列为 `continuation`，供对账和人工审阅。
历史绑定、目标场景及断言仍须由当前测试设计核对。命令只读，结果输出到 stdout。

Plan 审批前可用只读预检查看草稿的完整分母和缺项，首轮 Verify 可省略 `--draft` 检查当前已经审批的规范 Plan。

```bash
python3 .agents/skills/i2h-plan/scripts/acceptance_plan.py preflight \
  --draft spec/baseline/plans/acceptance-bindings.draft.json
```

预检分开统计 UITest、Hypium、两者都有和未绑定的 AC。schema 3 保留 `planned_cases` 的场景总数，
单列其中与断言关联的场景数。旧 Plan 只在提供有效 UITest 回执时才能得到其场景分母。
缺项示例有上限。没有提供运行回执时，摘要中的 `evidence` 为 `null`。

已有本轮运行证据时，追加 `--signed-hap <应用包> --device <设备>`。UITest 用 `--run <回执>`，多份按时间顺序传入。
Hypium 用 `--hypium-run <回执> --signed-test-hap <测试包>`，也可单独预检逻辑用例。
两种证据均走正式校验规则，保留未运行场景，并单列当前回执能验证的 AC。退出 0 表示成功生成摘要，
退出 2 表示输入或证据无效。计划封存、审批和正式 Verify 继续使用各自的入口。

已有本轮原生回执时，可用 `acceptance_plan.py evaluate --draft <草稿> --run <回执> --signed-hap <签名包> --device <设备>` 预检绑定。报告输出到 stdout，标记为 `DRAFT`，包括已匹配证据与失败步骤、控件树或断言。退出 0 表示成功生成预检报告。正式步骤仍由 Plan 审批与 Verify 回执决定。

逻辑契约可用 `evaluate-hypium` 预检。草稿使用 `schema_version: 1`，每条 `bindings` 包含 `requirement_id`、Hypium 的 `suite` 和 `test`。用例由测试设计者按源行为绑定。传入 `--draft`、`--run`、`--device`、`--signed-hap` 和 `--signed-test-hap`。原生回执包含两个包的摘要、设备、进程退出码及同目录 `hypium.log` 的摘要。工具重读逐用例开始和结束状态，并核对终态与汇总计数。

正式 Plan 草稿可在 `bindings` 中使用 `{"requirement_id":"F001-AC02","hypium":{"suite":"StoreContract","test":"readsPersistedName"}}`，与 UITest 绑定一同 seal 和审批。每条 AC 只能绑定一次。正式 `behavior` 同时传入 `--hypium-run` 和 `--signed-test-hap`，工具按同一设备和应用包匹配证据。绑定用例缺席时标为未验证，失败或错误会阻断功能门禁。严格续跑会重新读取原始日志和两个包。

审批前可用 `evaluate --draft` 加同一组 Hypium 参数，在一份只读报告中预检混合计划。报告只写 stdout，保留完整 AC 分母。新签名包需要本次安装的两类回执，上一包的 UI 回执会被拒绝。

同一 AC 同时要求 UI 与逻辑证据时，在同一条绑定中写明 `scenario`、`assertions` 与 `hypium`。三字段按各自契约校验，两类证据均通过才记一条 `DIRECT_EVIDENCE`。

首次安装关闭通知及主动开启后显示系统授权，可在 schema 3 使用获批的 `native_host` 协议 `native-first-install-notification-v1`。每条绑定分别声明 `claim` 为 `default-off` 或 `prompt-on-enable`，填写当前 `criterion_sha256`、主验收 `primary_device`、独立模拟器 `collection_device`、`launch_ability` 和当前包的 `selectors`。用摘要引用 `transcript` 和同设备 `host_handoff`，并将所有原件保存在同一 `fresh-<UUID>` 目录。主场景与 Hypium 仍绑定主验收设备及签名包。

首装回执包含 API 读回、安装前包列表、已核验签名包的实际安装及包名版本查询、进程未启动、普通 Ability 启动、三次首页观察、打开设置、读取关闭的开关并点击、系统授权窗及拒绝动作、返回设置和应用停止确认。布局用安装版 UITest 的 dump、recv、清理顺序采集。每条命令记录时间、实际 HDC 目标、终态和 stdout 摘要。按钮、同排标签、弹窗标题及两种选择从绑定的控件树重放。摘要回执注明模拟器身份和两台设备的区别。拒绝提示、系统实际送达等条款使用各自所需的证据。

首装拒绝后的应用结果使用同一协议的 `denial-guidance` 声明，并在 `selectors.guidance` 提供获批的 Text 条件和完整提示语。回放要求拒绝前本应用树中没有该提示，点击系统「不允许」后返回同一活动设置层，原标签同排的唯一提醒开关为关闭且仍可操作，原生树记录完整可见的指引。回执包含开关和文字的实际边界。

API 26 隔离模拟器的首次相机申请及回退可用 `native-first-install-camera-permission-v1`。沿用上述首装身份、摘要和命令记录。`selectors` 绑定 `library`、`new_bean`、`camera_label`、`prompt_title`、`guidance`、`album_label`、`example`、`manual` 和 `editor`。回放校验启动前权限处于未选择状态、点击扫描后实际出现系统授权窗、应用指引和示例入口可见、相册扩展打开且手填表单到达。结果绑定该设备及签名包。

`prompt-on-scan` 和 `denial-guidance` 验证系统拒绝及未授予状态。`granted-unavailable` 验证点击允许及系统回读已授予。它要求返回同一窗口与活动扫描入口，出现新的扫描不可用指引，现场没有活动预览或编辑器，再实测进入相册与手填。实时预览和帧识别各自需要原始证据。

`no-rear-camera` 适用于签名包在隔离 API 26 模拟器上的首装回退验收。扫描点击前后必须有同一次原始 HDC 回执中的 CameraService 查询。两份查询都需证明相同的仅前摄设备列表、零活动相机和零会话，原包权限在开始和点击后仍为未请求。原活动扫描入口新增提示，所有采样均无系统相机授权弹窗，并实际进入系统相册和手填表单。这个范围只证明后摄不可用时的回退。

系统控件的父节点text可能额外汇总子节点文字。实际树中存在稳定的标签子节点时，可用within将标签绑定到同一可见容器；不要用界面其他位置的同名文字替代容器内标签。修订旧断言须记录新旧真实帧、反例和审批，保留对应业务内容/操作结果断言，不追改原失败记录。
