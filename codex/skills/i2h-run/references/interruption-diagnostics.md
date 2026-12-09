# 异常停止的结构化归因与中文报告

任一 blocked、failed、异常退出结束前，主线程必须读取真实诊断，向用户说明下面六项；不能只说“有问题，请续跑”。

1. 实际命令、退出码、原status、停止阶段，以及仍未通过的原门禁。
2. 根因类别与确定性。把已证事实、生产者报告和未证假设分开。
3. 可复核证据路径与当前SHA256；缺失、摘要不一致应原样披露。
4. 影响范围：哪些后续任务或验收因此不能完成，哪些已完成结果仍有效。
5. 可执行修复顺序、每步owner及原门禁复验方式。已有授权范围内的只读诊断或可逆工具修复继续执行；范围决定沿原批准流程。
6. 仍需要的具体用户信息。已能从工程、配置和日志取得的内容先自行读取，不要求用户重复提供；没有缺项时明确“当前无需额外信息”。

## 类别与证据边界

| category | 中文含义 | 必须说明的边界 |
|---|---|---|
| tool | 工具代码能力、工具契约/运行状态或绑定问题 | 区分unsupported capability、指纹不兼容、binding_not_applied；已实现能力但尚未应用合法scope绑定，不等于扫描器未修 |
| source | 原生/目标源码问题 | 需要具体源码或真实构建/运行诊断；仅堆栈、页面名或“会员/云”不能证明源bug |
| configuration | 配置问题 | 依据精确配置检查/错误元数据；不能凭业务名猜AGC、签名、账号或云配置 |
| scope_decision | 需要明确范围决定 | 给候选SHA、真实职责与未决证据；诊断不得代替批准 |
| evidence | 原件、source/运行证据缺失或不一致 | 普通UI安全区未知继续evidence，不能统一归工具，也不能造图或内探针 |
| undetermined | 证据不足，根因未定 | 给最小只读复现/查证步骤与owner，不能为了续跑改判source/configuration |

certainty=producer_reported表示生产者通过typed metadata报告类别，不是诊断器独立证明源bug。
confirmed_error_contract表示匹配了真实工具函数的精确错误分支。
verified_context表示当前声明、源SHA、独立review及构建引用摘要闭合；仍不是scope批准或运行通过。
证据的verified只表示读取/摘要匹配，不能自动解释为业务行为已验证。

## 机器接口

公共模块：.migbot/bin/scripts/pipeline/interruption_diagnostics.py。

原有JSON输出分支增加diagnostics字段；非JSON门禁保留原stdout，仅向stderr附加归因。
有异常归因时向stderr追加中文摘要及I2H_DIAGNOSTICS_JSON: <JSON>。
原stdout字段、原stderr错误、原status/exit和门禁判据保留。
未捕获异常保留原异常及traceback；计时错误仍保留原pipeline timing错误行。
原stderr无法写入时，诊断输出不得改变原返回/异常。诊断收集自身失败回退undetermined，不替换原错误。

生产者可在异常提供以下可选属性：

- failure_code: str，稳定代码，如TOOL.SOURCE_SURFACE.HOSTED_UNSUPPORTED、...UNSUPPORTED_RELATION、...BINDING_REQUIRED。
- failure_category：上述六类之一。
- failure_subjects: list[str]：精确page/source/feature身份，不能用页面名猜类别。
- failure_evidence: list[{path, sha256, line?}]：真实来源与摘要。
- repair_steps: list[{action, owner, validation}]：具体动作、负责人、原验证方式。

允许缺部分属性；未知类别/坏类型安全补全为undetermined，缺owner/validation用明确保守步骤补全。
异常cause链、子CLI原stdout/stderr及已有结构化diagnostics继续传递。
run_pipeline保存本次异常的additive failure_detail；只读--status在blocked/failed/error状态重放。
新一次process_stages清除旧active failure_detail，成功或暂停不将历史失败重放成当前根因。
旧strict回执、原件和历史已结束计时记录不得因新增报告被改写。

## Base/嵌入表面的特殊适用性

仅当错误是已证安全区证据错误且绑定精确subject，诊断器才尝试只读校验：

- 当前inventory、selected compiler build membership及target hash；
- 独立正式review草稿的当前target/build fingerprint；
- 精确声明path/range/SHA和base_controller或embedded_host分类；
- 当前原始source及review正向scope refs、原生build log/filelist的实际SHA；
- 项目尚不存在source-surface registry。

全部匹配后，在原evidence错误之外追加TOOL.SOURCE_SURFACE.BINDING_REQUIRED，
标记tool_state=binding_not_applied、capability_state=not_inferred_from_missing_registry。
这只说明工具源表面绑定未完成；先核对已安装能力，已有能力时应用合法scope/消费者绑定。
只有精确unsupported元数据才说明工具能力未支持。独立review草稿不是批准，职责不能消失。

registry已存在时，本诊断器不另创合法性算法，也不凭unknown safe_area判断它无效；
沿原source-surface公共reader/门禁的错误与typed metadata处理。任何review/source/build引用失配，
不追加上述tool binding归因，保留原evidence/undetermined及上下文未闭合原因。

## 工具升级与计时

timing run runtime changed表示当前工具指纹与旧计时回执不兼容，常见于工具升级。
保留旧runtime_sha256、运行ID及未知结束时间。核对当前工具版本与原回执；
使用当前preflight阶段新开--timing start --timing-stage <当前阶段> --timing-new-run。
披露跨工具版本计时不连续，不把历史尝试改成新版本已计时或通过；原门禁仍执行。

## 正常续跑与暂停

incomplete及退出1是普通续跑契约；以当前resume_stage为准，后续阶段尚未生成资料不能当当前工具故障。
用户pause/stop-after/中断保留原状态与未知结束时间，不称工具崩溃。
awaiting_plan_approval给scope_decision报告，仍由原审批入口和用户明确决定。

诊断只能增加说明，不能降门禁、改预算、造原件、修改scope、给未知状态PASS或隐藏失败。
