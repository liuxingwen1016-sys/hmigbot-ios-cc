# Spec 替换组件选型

适用于必须替换或开发者要求更换的系统组件、SDK、数据服务和 UI 组合。
每个已识别需求提供 **2–3 个真实方案**，开发者选定后再离开 Spec。推荐不是批准；无人值守、Gate 记账、Plan 审批、源码就绪不能代替。已有同应用明确选择时，核对当前候选仍在授权范围内，引用原指示并绑定当轮摘要，不重复询问。

## 正常入口

先按当前源码/编译选择运行 ui_evidence。WeatherKit 真导入自动产生天气选型线索，忽略注释和字符串；已有编译选择时只看实际成员及条件投影。无编译选择时为源码声明，不冒称已编译。其他需求由 Spec 结合源码/依赖/目标能力登记，不能只写 placeholder 跳过选型。

```sh
.migbot/bin/i2h component-choice scan --project-root .
.migbot/bin/i2h component-choice status --project-root .
```

scan 只生成草案，不开始人工等待。每项包含 id/component/reason/source_refs（源path/sha256/line）、recommended_option_id/recommendation_reason，以及2–3个options。每个option必须有 id/name/approach/applicability（supported或conditional）/conditions/tradeoffs/cost_and_license/references（官方或等效方案HTTPS依据）。candidate_sha256由工具绑定当前源、编译上下文及方案计算。

非内置需求提交同结构JSON（不带candidate_sha256）：

```sh
.migbot/bin/i2h component-choice propose --project-root . --proposal spec/replacement-proposal.json
```

核对地区/SDK/功能/来源，向开发者展示2–3个方案、条件和代价。没有两个有依据的候选就准确报告欠缺，不造选项。实际展示时记录等待：

```sh
.migbot/bin/i2h component-choice request --project-root .
```

此后退出当前Spec断点，不驻留模型、不轮询、不反复发问、不超时自选。编排状态awaiting_component_selection，退出码1（沿用人工Plan暂停约定）；无效状态退出2。开发者选择后：

```sh
.migbot/bin/i2h component-choice select --project-root . \
 --decision weather-service --option apple-weatherkit-rest \
 --candidate-sha256 <当轮摘要> \
 --approval-source 'explicit-user:<实际消息或批准记录>' --accept-conditions
```

若开发者已对本应用明确选择具体方案，在以上select命令追加`--existing-authorization`，绑定真实原指示与当前摘要即可，不必request、不重新提问或退出Spec；新等待区间为零。已有真实pending等待仍保留并正常结束，不能借该选项洗掉历史。推荐或default-policy不能充当既有授权。

accept-conditions表示选型条件纳入计划，不代表账号已开通、合同已签、付费已授权或API实测通过。账号、鉴权、额度、服务端和网络未就绪时保留待办，继续完成不依赖它们的规格。不能收集或内置服务密钥。

request和同一select幂等，不重置等待时间。变更方案/源/编译上下文须显式修订：JSON可为一项或全量数组，保留所有已识别决策，旧字节归档，受影响项重新确认。

```sh
.migbot/bin/i2h component-choice revise --project-root . \
 --proposal spec/replacement-revised.json --previous-sha256 <当前状态文件摘要>
```

## 下游消费

全选后复用已有源与分析，仅刷新受影响规格和spec_authoring清单。Spec marker自动封选型文件；恢复器复核缺选择、源漂移、摘要和marker绑定。Plan inventory保存component_choices引用，Execute reader重验，freeze和派发包携带选择记录；提示词要求实现实际选中方案、条件和待验，不准换供应商。改变选择使旧Plan/冻结输入失效，继续走原审批。源码就绪也受本闸限制，source_only视觉仍BLOCKED；UI及行为验收不降低。

## 天气候选

[Apple WeatherKit](https://developer.apple.com/weatherkit/)、[和风天气](https://dev.qweather.com/docs/)、[心知天气](https://docs.seniverse.com/)作为有来源的三个条件候选。WeatherKit在其他平台使用REST API，Swift SDK不能直接导入ArkTS。每项说明服务端/鉴权、覆盖/字段、单位/时区、归属、许可与计费核对。项目须复核当前适用性；不硬编码价格，不默认创建账号或购买服务。展示层按源UI合同实现。

## 等待与用量

component-choices.json记录实际request/select区间，多项重叠取并集，按本次运行时间窗裁剪。新计时报告conversion_seconds为扣除等待的转换时间，developer_wait_seconds单列；原wall_seconds/observed_wall_seconds和阶段seconds保留取证。历史回执不回写，不借等待扣除研究、工具修复、网络或编译时间。时钟不连续时不宣称净时长已验证。编排退出前正常结束新协议的活动Spec计时attempt为incomplete，选择后从原断点恢复。等待期间无worker，无新增worker token或调用预算。只读status不写批准或时间。
