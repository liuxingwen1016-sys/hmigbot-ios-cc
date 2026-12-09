---
name: i2h-retrospect
description: 生成迁移回顾报告（Pipeline 第五步）：度量指标 + 经验总结 + 交付清单
metadata:
  type: pipeline
  domain: migration
  tags:
  - pipeline
  - migration
---
# i2h-retrospect

Pipeline 第五步：生成最终的回顾报告和度量指标。

## 1. 前置检查

使用与本轮运行相同验收参数调用
[pipeline_resume.py 的续跑检查](../i2h-plan/references/marker-contract.md)。
使用结果中 Execute 的 `checks.marker.paths[0]`、Execute 的
`checks.report.path` 和 Verify 的 `checks.report.path` 读取本轮验收原件。
Execute 和 Verify 均完成后才开始回顾。记录原件摘要，供封存前复核。

## 2. 收集度量数据

### Step 2.1: 代码行数与文件数

以目标项目为当前目录，一次读取两侧当前统计：

```bash
.migbot/bin/i2h retrospect-metrics
```

iOS 统计配置中已绑定源码目录下的 Swift 文件，排除 `Tests` 和构建、依赖目录。
HarmonyOS 统计当前目标项目 `entry/src/main/ets` 中的 ArkTS 文件。

`receipts` 记录本轮 Execute 标记的摘要与当前源摘要的绑定。Verify 的 Markdown 原件保留路径和摘要，其正式结论与行为证据仍按当前 Verify 门禁核对。
输出的两侧 `status` 独立。使用 `MEASURED` 的 `path`、`files`、`lines` 作为报告原值。
遇到 `UNKNOWN`，引用对应 `reason` 并将该侧标为未采集。只有两个有效数值且基数大于零时才计算增幅。

### Step 2.2: 转换、质量与用时

- 用本轮 Execute 报告的转换数据和获批范围，引用转换率、占位符与编译结果的来源。
- 用本轮 Verify 报告逐项记录实际验收结果和未执行项，引用对应原件。
- 用本轮阶段计时和可绑定的用量回执记录耗时与 token。成本需要有本轮可核实的数据。
- 输入缺失或范围不同的指标标记 `UNKNOWN`。人工工期、成本和效率比较需要同范围基准。

## 3. 生成度量报告

按以下模板生成 `docs/retrospect-report-YYYY-MM-DD.md`。将字段替换为本轮证据和结论，缺项使用 `UNKNOWN`。

```markdown
# iOS → HarmonyOS 迁移回顾报告

## 项目与范围
- 项目和日期：{本轮项目名、日期}
- 验收范围：{完整或静态以及所选检查}

## 代码规模
| 侧 | 路径 | 状态 | 文件数 | 行数 | 诊断 |
| --- | --- | --- | --- | --- | --- |
| iOS Swift | {path} | {status} | {files} | {lines} | {reason} |
| HarmonyOS ArkTS | {path} | {status} | {files} | {lines} | {reason} |

## 迁移指标与验收
- 转换、占位及编译：{本轮 Execute 数据和原件}
- CHECK 结果：{逐项状态和 Verify 原件}
- 耗时与用量：{阶段数据及原件}

## 交付与待办
- 交付物：{实际可核对的源码、规格、计划、编译或安装产物及回执}
- 已知问题和未执行项：{本轮记录及对应检查}
- 结论：{当前范围的验收结果}
```

## 4. 生成交付清单

生成 `docs/delivery-checklist.md`，列出实际交付工程、迁移规格、执行记录、验证报告和度量报告。
对每项构建、运行或验证义务，记录本轮状态及原件路径。使用本项目批准的验收阈值。

项目包含发布交付时，在同一清单补记已核验的软件包和包名、版本、设备范围、发布签名与 Profile、权限及测试回执。分别记录本地证据和开发者中心仍待核对的事项。参考华为开发者中心的发布流程、邀请测试与上架自检。Verify 继续按本轮批准范围判定。

## 5. 完成标记

创建 `spec/retrospect-complete.txt` 作为 **schema-2 JSON marker**。
写完回顾报告后复核前置原件摘要，再按
[marker-contract.md](../i2h-plan/references/marker-contract.md) 调用
`marker_contract.write_marker()`。传入 `stage="i2h-retrospect"` 和当前
`target_input_sha256`，封存本轮唯一一份 `docs/retrospect-report*.md`、
当前 Execute 完成标记、迁移报告和 Verify 报告。前置原件有变动时，从最新
原件重新生成回顾。用本轮验收参数再次执行续跑检查，确认 `resume_stage`
为 `complete` 后提交交付结论。

## 6. 最终输出

报告当前范围的续跑结论，并列出实际通过项、未执行项及报告路径。
完整交付结论使用本轮完整验收回执。静态模式说明本轮静态结果和待验证的运行时检查。

## 收尾：上报阶段用量

```bash
.migbot/bin/i2h mark-stage i2h-retrospect
```


## 源码优先模式的回顾边界

若转换使用`SOURCE_READY_RUNTIME_PENDING`交接，最终回顾须按[源码优先交接](../i2h-spec/references/source-authoritative-handoff.md)的`source-authoritative-report`块绑定当前handoff、原pending、全部差异ID以及两份差异台账的精确SHA。说明源码语义、源端观察、目标处理与真实验证状态；不能把源码转换准入写成完整运行验收通过。缺少差异或待验绑定的报告不能满足完成门禁。原有完整Verify及前序产物绑定继续执行。


## 替换组件选型与等待计时

报告列出Spec实际选择的方案、批准来源与当前绑定；不要把推荐当选择。新计时口径conversion_seconds扣除真实开发者等待，developer_wait_seconds单列，原wall_seconds/observed_wall_seconds保留。旧回执无该口径时明确报告原始范围，不把工具修复、研究、网络或编译时间计为人工等待。使用pipeline_resume.py --timing-report或run-pipeline返回的conversion_timing，不自行估算。
