# 受保护 JSON 文件断言

当 AC 要求保存后共享文件更新、归档后清除等数据结果时，可在已有 UI 断言中增加 `native_file`。它与 UI 谓词共同成立才算直接证据，仍走 `acceptance_plan.py evaluate / behavior` 和报告重放；不另设通过入口。仅支持已完成数据保护与恢复的原生场景、调试沙箱内不超过 64 KiB 的 UTF-8 JSON 文件，以及实际不存在的文件。

```json
{
  "step": "saved_home",
  "layout_from_step": true,
  "present": [{"id": "savedRecord"}],
  "native_file": {
    "receipt": "native-file-evidence.json",
    "observation": "saved_projection",
    "path": "data/storage/el2/base/haps/entry/files/shared.json",
    "exists": true,
    "json_equal": {"dose": 18},
    "json_formats": {"recipeId": "uuid", "updatedAt": "finite_number"},
    "same_fields_as": {"observation": "before_save", "fields": ["recipeId"]},
    "greater_fields_than": {"observation": "before_save", "fields": ["updatedAt"]}
  }
}
```

`receipt` 是本次 UI run 根内的 JSON 文件名，不能用绝对路径、父目录或符号链接。`exists:false` 不带 JSON 谓词。存在文件必须提供非空 `json_equal`；比较保留 JSON 类型，布尔值不能满足数值。可选 `json_formats` 支持 `uuid`、`finite_number`、`nonempty_string`；`same_fields_as` 和 `greater_fields_than` 只引用同一原始 run 中更早的观察，后者要求有限数值严格增加。选择哪些字段取决于原 AC；只有值变化的截图不能证明配方 ID 或共享文件已更新。

Plan 只批准谓词和回执文件名，沿原 Plan 审批策略处理。每次运行从本次回执取证；新包、新设备或另一场景的数据不能补旧步骤。UI 本身必须使用 `native-scenario-v2` 与 `layout_from_step:true`，保留可见控件谓词。

## 回执与原始记录

项目采集器在真实 UI 断言后只读文件，并立即复验同一 UI 状态。采集与系统调用由当前工程按实际入口实现；本消费者不操作设备，不代应用写预期数据，也不把采集器的预期值、状态标签或成功声明作为判据。

在 UI run 根中保存以下 envelope，引用也全部在该 run 内。引用携带 SHA-256；原始 UI/legacy 回执及设备日志正文不改写。将原始宿主会话复制到 run 内时须逐字节相同。原 UI 回执摘要标识这次执行，因此支持原文归档副本。

```json
{
  "schema_version": 1,
  "evidence_contract": "protected-native-file-evidence-v1",
  "ui_run_sha256": "<原始native-scenario-v2回执摘要>",
  "observations": {"path": "native-file-observations.json", "sha256": "<摘要>"},
  "transcript": {"path": "native-file-host-transcript.json", "sha256": "<摘要>"},
  "protected_root": "data/storage/el2/base/haps/entry",
  "path": "data/storage/el2/base/haps/entry/files/shared.json",
  "marker_prefix": "I2H_FILE",
  "after_read_suffix": "_file_afterread"
}
```

观察清单使用 `protected-native-file-observation-v1`：包含 `run_id`、`operations:READ_ONLY`、`source_path`、有序 `observation_order` 和 `observations`。`context` 与原 UI/legacy 的 bundle、device、hap_sha256、runner_sha256、fixture_sha256、acceptance_plan_sha256、host_handoff_sha256 逐项一致。原生 UI 通过其 `legacy_receipt` 摘要绑定 legacy，legacy 再通过 `native_file_observations` 摘要绑定观察清单。

每个观察包含 `scenario`、`step`、原树 `layout` 引用和全部 `attempts`。UI 必须有紧邻的 `step + after_read_suffix` 通过步骤，两份原树均重新校验。实际读取时间必须位于首个 UI 断言结束和读后 UI 复验开始之间，命令区间按观察顺序递增；不能补造前后 UI 步骤。

宿主原始会话包含 `behavior_manifest` 的 UI 路径和摘要、device、bundle、run_id、candidate_installation 的 HAP/host handoff 摘要，以及实际 `commands`。保护结束须有 `may_have_protected_data:false`、`formal_main_restored:true`、`final_stop_confirmed:true`，且 `preflight.before`、`preserved_originals`、`after` 物理清单相同。工作根 inode 必须区别于原根，UID 一致。

每次实际读取绑定 `command_first` 至 `command_last_exclusive`。命令数组记录 HDC 完整 argv、TERMINAL、exit_code、stderr、stdout 及其 SHA-256。只接收精确匹配当前设备/bundle/路径的以下只读序列：

1. 工作根 `stat -c %i|%a|%u|%g|%s|%Y|%f`。
2. 先拒绝符号链接，再检查存在性；输出 `<marker_prefix>_SYMLINK/PRESENT/ABSENT`。
3. 存在时：文件 stat、设备 SHA-256、cat 原文、设备 SHA-256、文件 stat。

消费者核对文件类型、权限、UID、大小、两端 stat/hash、UTF-8 原文摘要和 JSON；不稳定读取不能通过。观察清单中的同名字段必须与原始输出一致。不存在时只允许前两条命令，不接收补造的 JSON。使用每项最后一次实际读取计算批准谓词，保留此前所有尝试；不从后来的失败中挑一条早期成功。

## 判定与重放

文件谓词不满足时保持 `UNVERIFIED / NATIVE_FILE_PREDICATE_NOT_OBSERVED`，保留对应文件来源引用。身份、命令或摘要无效时为 `NATIVE_FILE_EVIDENCE_INVALID`。场景通过、文件存在或采集器 PASS 标签都不能单独升级 AC。

正式行为报告绑定 envelope、观察清单、宿主会话和 legacy 的实际摘要。重放重新读原文并比较这些引用，替换 sidecar 即使不改变最终值也会被拒绝。文件断言不证明系统组件的缓存刷新、桌面呈现或点击路由；这些要求继续按原 AC 分别验收。
