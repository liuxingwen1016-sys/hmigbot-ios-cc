# CHECK-3 外观审核方式

在正常的安装版 `.agents/skills/i2h-execute/scripts/stage1_visual_report.py` 上使用 `review-appearance`。传入当前批准的 scope、原生 capture-index 和一个实际对比 ID。原图、原树、活动到态、签名包、设备、实际采集及计划均由现有门禁复核。每个任务只覆盖该对比，不改变批准的分母和 4.0 pt 几何检查。

| 模式 | 使用方式 | 数据和成本 |
| --- | --- | --- |
| `direct-codex` | 单个项目、需要每次独立运行的开发者 | 调用 OpenAI Codex CLI。开发者先看预览，再确认实际图片、提示和目的地。重复运行需要新目录，会再次计费或使用额度。 |
| `managed-codex` | 同一团队中管理多个项目、需要保持回执与精确复用 | 使用同一 CLI、提示和附件。相同任务在同一归档根命中时不再调用。审批范围、数据规则、归档目录由项目团队管理。 |
| `managed-offline` | 截图限制外发、可先核对完全相同或内容空白的完整画面 | Pillow 在当前进程内解码和比较，无网络调用。视口原树及几何仍走原本的本地检查。尺寸不同、裁图、材质和需要专项观察的状态留为 UNRESOLVED，供后续处理。 |

联网示例从工作目录的工程根运行。预览会显示实际发送的 iOS 与 HarmonyOS 原图摘要、文件、完整任务提示及 OpenAI 目的地。截图使用全图，提示约束当前批准区域。对于只有局部授权的材料，不应确认包含整张截图的外发。代码将两个图像从实际原件复制到隔离执行目录，忽略用户 Codex 配置并关闭外部能力。模型选择必须显式提供。CLI 能返回会话标识及 token 时落盘，后端模型版本和实际费用以可核实记录为准。

```bash
python3 .agents/skills/i2h-execute/scripts/stage1_visual_report.py review-appearance \
  --project-root "$PWD" --scope spec/verify/check3/scope.json \
  --capture spec/verify/check3/capture.json --review-comparison 'visual-id:0' \
  --review-mode managed-codex --review-model gpt-6.2-sol
```

确认实际预览后，用同一参数加上 `--approve-review <task_sha256> --out spec/verify/check3/reviews`。两种联网方式都要求当前摘要对应的授权。预览无模型调用。变更、失败或缺授权无自动回退。离线路线用 `--review-mode managed-offline`，省略模型和授权参数。指定 `--out` 才执行。联网引擎失败可以保留原有本地关系报告。

执行返回的 `appearance` 是现有 `assemble --judgements` 的 `appearance_report` 输入。继续配对现有 `relationship_report`，运行正式严格门禁。独立外观 PASS 只代表该对比的外观判断。所有其余正式条件仍由原门禁检查。离线观察由门禁使用当前双端原图重算。旧外观回执沿用历史协议。

返修预检可用 `review-worklist --defer-viewport-failures`。同一批准状态出现已有正式算法确认的裁切或遮挡时，列出需修复项并暂缓该对的外观请求，逐条记录 `deferred_appearance`。修完后用对应签名证据恢复完整审核。正式 `assemble`、严格门禁和分母使用原规则。
