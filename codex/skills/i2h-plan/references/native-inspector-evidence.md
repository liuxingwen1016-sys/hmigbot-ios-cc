# 受保护的运行时 ArkUI 属性断言

当标准 UITest 树没有导出验收需要的无障碍属性时，可在已有 UI 断言中增加 `native_inspector`。先通过 `i2h-verify/scripts/arkui_inspector.py` 采集目标应用自身窗口的原生 `hidumper -s WindowManagerService -a '-w ID -inspector'` 输出。它验证焦点窗口、进程 cmdline 和输出头部归属，原文保存；遇到不支持的格式报错，不从源码或截图补造属性。

各导出器的同名字段可能语义不同，应分别保留；不能用inspector的checked覆盖UITest的checked。本机评分按钮已实测出现两者不一致，不能据名字合并解释。

这类证据的范围是 `RUNTIME_PROPERTIES_ONLY`，不能单独证明读屏实际发声、系统动作、图形填充状态或用户操作完成。UI 路由等要求仍须有实际前后步骤。`UINodeCount` 包含本导出中未出现的节点，不能作为观察覆盖率。

```json
{
  "step": "home_before_settings",
  "layout_from_step": true,
  "present": [{"id": "openSettings", "clickable": "true"}],
  "native_inspector": {
    "receipt": "native-inspector-evidence.json",
    "observation": "settings_label",
    "node": {"id": "openSettings", "type": "Button"},
    "equals": {"accessibilityText": "偏好设置", "accessibilityGroup": "1", "accessibilityLevel": "auto"}
  }
}
```

只比较明确导出的字符串值。node的type必填，id可选；无id时仍要求前后UITest各有唯一匹配，不按序号挑选。节点以同一次 UITest 的 id/type/accessibilityId 和原生 compid/type/ID 对应；前后 UI 必须同一节点、实际可见，并与原生位置/尺寸一致（允许整数取整的 1 像素误差）。缺值、歧义或不满足谓词时保持 UNVERIFIED。

采集器在原生 UI 通过步骤之后、紧邻的 `step + after_read_suffix` 复验之前，记录四条只读命令：窗口列表、目标进程 `/proc/PID/cmdline`、该窗口 inspector、窗口列表。命令必须是实际设备的完整 HDC argv，TERMINAL/exit0/空stderr，stdout附SHA-256。前后焦点归属一致，原始文本与实际 stdout完全一致。消费者不执行日志中的命令。

UI run 内的 envelope 使用 `protected-native-inspector-evidence-v1`：`schema_version:1`、`ui_run_sha256`、带摘要的 `observations`/`transcript` 引用和 `after_read_suffix`。观察清单使用 `protected-native-inspector-observation-v1`：原保护 `run_id`、`operations:READ_ONLY`、context的bundle/device/HAP/runner/fixture/捕获Plan/安装交接摘要、有序 `observation_order` 和 `observations`。每个观察保存 scenario/step/layout引用、started_at/ended_at、command_first/command_last_exclusive，以及原生 `.txt` 的capture引用；必须在对应UI时间边界内且按命令顺序排列。

原 `native-scenario-v2` 回执通过 legacy_receipt 摘要绑定 legacy；legacy通过 native_inspector_observations 摘要绑定观察清单。宿主保护会话的 behavior_manifest 摘要绑定原始UI，候选安装身份一致，最终数据恢复清单前=保留=后，正式包已恢复并最终停止。引用均在run内，拒绝父路径、符号链接和摘要变化。

完整报告绑定这些原始来源，沿既有 evaluate/behavior/重放入口处理。换掉sidecar原文即使值相同，也不能沿用旧报告；必须重新消费。Plan审批沿现有策略，不自动扩大场景范围，也不将采集器的PASS标签作为验收判据。
