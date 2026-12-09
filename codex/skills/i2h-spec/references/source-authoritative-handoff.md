# 源码优先交接与运行待验

本机制只表达“已核对的当前源码可供转换，运行证据仍待验证”。默认 strict 检查、
原生原件协议、源表面关系、完整 Verify 五项及其真实证据重放保持不变。
当前项目策略和对应工具问题的明确批准须由正常验证器核对，不能凭 PASS 字符串、
文件存在、说明文档或静态推断开启。

## 正式数据和准入

唯一交接路径为 `spec/.i2h/source-authoritative-handoff.json`。
`source_authoritative_handoff.py write --project-root .` 确定性生成交接；
`load(root)` 每次按当前源、完整编译选择、合法源范围、author/semantics、
全部 Feature/AC/actions、批准策略、差异台账和完整 pending 重算。
输入变化须重新审阅并显式生成新交接；删 pending、丢 AC/消费者或不支持的源合同不放行。

交接为 schema 1，固定 `mode=source-authoritative`、
`status=SOURCE_READY_RUNTIME_PENDING`、`source_ready=true`、
`runtime_verified=false`。payload 包含 authorization、inputs 和分类 pending。
unknown、失败、缺图、原始观察与源/实测差异原样保留，不转 observed。
`conversion_check(root)` 只消费合法当前 HANDOFF；无交接仍走原严格路径。

Spec 正式 marker 用共享 `write_marker` 显式传 MODE 和 STATUS，
绑定 HANDOFF 为 artifact。它不是 PASS，不能用于别的阶段。具体调用见
[marker contract](../../i2h-plan/references/marker-contract.md)。
marker 写入、恢复都重放 `load`，并核当前输入和 artifact 摘要。

## Plan/Execute 的消费义务

Plan inventory 保留 `source_authoritative_handoff={path,sha256}` 和
完整 `source_authoritative_pending`。正常 `validate_inventory(root, inventory)`
重验两者；不能删字段、删待验项、换源、换交接或手工造 source-only 状态。
source-only 的确切源合同、节点/状态/动作、hosted 双身份及真实输出接线仍需完整，
不借 carrier 原件假造 child 窗口或业务运行通过。

恢复器保留原 Plan `complete/errors/runtime_scope`，另给
`conversion_admission`/`source_conversion_ready` 和
`runtime_acceptance_complete=false`。只有合法当前 Spec 源 marker及 inventory
绑定通过，才精确延后三类运行缺项：runtime_verification_states_missing、
required_units_without_runtime_arrival、missing_visual_states。原错误仍可审阅。
错 verification/arrival 绑定、缺 host slot、坏来源/范围或归属继续阻断。

Spec/Plan 的阶段 complete 在该模式中用
`validation_scope=source_conversion` 与 `conversion_complete` 明确范围。
完整 `--require-runtime-plan` 可继续已批准的源码转换，
不代表完整 runtime plan 或最终运行验收通过。
Verify 原 CHECK-1 至 CHECK-5、签名包/设备/真实图树/UT/行为重放不放宽。

## 最终报告的机器块

Execute migration report 和最终 retrospect report 都必须包含且仅包含一个
`source-authoritative-report` JSON 块，字段精确为：

- `schema_version: 1`
- `source_authoritative_handoff`：当前正式 HANDOFF 的 path/sha256
- `source_authoritative_pending`：当前完整分类对象
- `difference_ledger`：authorization 中当前机器差异台账 ref
- `difference_report`：authorization 中当前人工差异台账 ref
- `difference_ids`：inputs 中全部当前差异 ID，保持顺序
- `source_runtime_verified: false`

从真实当前交接构造该块，不能填示例 SHA 或仅写“无差异”：

```python
from copy import deepcopy
from hashlib import sha256
from source_authoritative_handoff import HANDOFF, load

current = load(root)
account = {
    "schema_version": 1,
    "source_authoritative_handoff": {
        "path": HANDOFF,
        "sha256": sha256((root / HANDOFF).read_bytes()).hexdigest(),
    },
    "source_authoritative_pending": deepcopy(current["pending"]),
    "difference_ledger": current["authorization"]["difference_ledger"],
    "difference_report": current["authorization"]["difference_report"],
    "difference_ids": current["inputs"]["difference_ids"],
    "source_runtime_verified": False,
}
```

`source_authoritative_report.validate(root, text)` 通过正常 core.validate_inventory/load
重放完整绑定；缺块、重复块、坏摘要、漏差异或删 pending 均使报告不完整。
正文同时解释源业务、实际观察、目标处理、原因及实际验证状态。
此块记录源待验与差异责任，不替代目标端 Verify，也不宣称源图、服务或认证已通过。

无 HANDOFF 且无该 typed 块时，旧报告行为保持不变。
保留旧 strict 失败、原件、findings 和计时；工具升级不能回写旧 attempt 或伪造 deadline。

## Plan 追加决定后的正常重封

core 不绑定可追加的 `spec/decision-ledger.md`，Spec marker 仍按原协议将它封为
artifact。Plan 追加技术决定会使旧 marker 的该项摘要过期；这不要求重写源交接。
用原 Spec artifact 清单，通过共享 `marker_contract.write_marker`、原输入摘要、
`mode=source-authoritative` 和 `status=SOURCE_READY_RUNTIME_PENDING` 正常重封，
再写 Plan marker。重封仍调用当前 `load`，不能隐藏源码、AC、交接或 pending 漂移。
源交接字节和原件应保持一致；若它们变化，应先重新审阅并生成合法交接。

能力发现 `platform_capability_plan.py discover` 在该模式下同样重放当前项目的
policy/source/pending；原默认 PASS 的只读 artifact-skip 行为保持兼容。
