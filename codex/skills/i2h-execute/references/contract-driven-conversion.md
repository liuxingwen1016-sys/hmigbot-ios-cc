# 契约驱动转换（contract-driven-v1）

这是显式选择的转换策略。源业务、布局、样式、状态、AC 和所有权保持受约束；目标可以选择合法的 ArkTS 组织和 SDK 实现。旧模板策略继续使用原协议。

## Spec 与 Plan

在正常页面规格的 schema-2 页面合同中加入：

```json
{
  "implementation_policy": "contract-driven-v1",
  "validation_scenarios": [{
    "id": "source_confirm",
    "source": {"path": "Prompt.swift", "sha256": "<current source SHA-256>", "lines": [1, 40]},
    "steps": [{
      "id": "confirm",
      "action": "confirm",
      "expect": {"committed": "source input", "publishes": 1},
      "ui_expect": {"result": "source input", "visible": false},
      "requirements": ["interaction:confirm", "ac:AC-001"]
    }]
  }]
}
```

示意字段应合入已有完整合同，不能用这段替换完整页面。场景、预期、源锚点和 AC 由源规格给出。`expect` 是业务模块预期；可选 `ui_expect` 是实际界面可观察的源预期，两者均由 Spec 冻结。没有可运行场景时保留空表和待验证状态，不生成通过结论。

正常 Spec 校验和 Plan 草案、校验、审批会调用原有页面合同与 `plan_binding`。新策略自动投影 `source_expectations` 和 SHA，包含所有组件、布局、状态、交互、本页引用 AC、原生事实及 unknown。目标构造名、属性名、handler 提示和 recipe 参数名不属于源预期。原生样式值和 pending 仍保留。新策略无需按控件各生成一个 struct，recipe 为可选参考；固定模板旧路径不受影响。

继续使用项目已有审批及来源模式。源码交接采用 source-authoritative 时仍须通过其原授权和 pending 校验；这里没有新增 source-ready 或运行 PASS 豁免。新批准摘要须经正常 writer 封存，不能直接改已批准清单。全项目 UI、状态、AC 及非独立职责分母保持原批准范围。

## Execute 正常派发与目标绑定

目标经共享宿主或必需 BuilderParam 转发时，可在正常 Plan 中使用[间接宿主链合同](host-chain-contract.md)。源 modal 所有权保持不变，动态分支继续待执行。

```sh
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py prepare \
  --project-root . --unit-id <approved-unit> --attempt <attempt>
```

派发冻结源、Spec、批准清单及预期摘要，提示按源实现。目标绑定写到项目 `spec/execution/contract-bindings/<unit>.json`，具有以下完整字段：

| 字段 | 含义 |
|---|---|
| `schema_version` | 整数 1 |
| `dispatch_id`, `packet_sha256` | 真实正式派发身份 |
| `entry` | 批准的 `file`、`symbol`、`builder` |
| `files` | 实际产品和测试适配器的 `path`、`sha256`，不覆盖其他单元输出 |
| `coverage` | 每个源义务 ID 对应非空的 `{file, lines}`；不能删项或新增假义务 |
| `ui_bindings.actions` | 源动作名 → `{selector, operation}`，operation 为 click/long_press/input_text/back/observe；原生文本选择可使用长按，不要求自造 handler |
| `ui_bindings.observations` | 源观察名 → `{selector, attribute}`，attribute 为 text/exists/checked/enabled |
| `business` | 实际产品 `module`、`.mjs` 测试 `adapter`，无合适宿主边界时显式 null |
| `strategy` | 实现选择说明；不是证据或判据 |

selector 使用现有原生控件的 id/text/type。正式设备操作要求明确 operation/attribute；仅宿主测试时可先保留 selector，不能推断为设备已测。目标绑定不能含预期覆盖或 PASS 字段。行号与声明只证明版本/归属，不证明 UI 语义可达；静态不可推断保持待验证。

```sh
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py complete \
  --project-root . --dispatch-id <dispatch>
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py contract-plan \
  --project-root . --dispatch-id <dispatch> \
  --bindings spec/execution/contract-bindings/<unit>.json
python3 .agents/skills/i2h-execute/scripts/stage1_acceptance.py \
  --project-root . --kind next
```

`complete` 原样归档旧 G0。其形状推断 FAIL 仍是 FAIL，不能手改。显式新策略的正常 `next` 会读取已签发的转换计划并提供后续构建/执行动作；返回 `execution_admission=ACTION_AVAILABLE` 表示可以执行该动作，不表示 Stage 1 或 Verify 通过。已经确认的编译、业务、视觉失败和原修复预算继续生效。

混合策略在正常重新批准后，尚无当前批准摘要下 attempt 的旧策略单元保留 `NOT_RUN`，不阻止汇总其他已绑定合同的可用动作。旧摘要的 PASS 不会冒充当前结果，未完成单元、全部批准义务和 G1/Verify 待验状态继续保留。

## 真实执行与重放

`<plan>` 使用 contract-plan 返回的项目相对 `plan.path`。执行器和全部输入均绑定该计划。

```sh
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py contract-run \
  --project-root . --contract-plan <plan> --kind app-build --timeout 300 \
  --hap entry/build/default/outputs/default/entry-default-unsigned.hap
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py contract-run \
  --project-root . --contract-plan <plan> --kind host-unit
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py contract-assess \
  --project-root . --contract-plan <plan>
```

构建使用实际 DevEco Node/Hvigor 和现有 host_build_checkpoint，校验 HAP 中的编译产物；不接受任意返回 0 的命令。此入口当前固定构建 entry/default，HAP 必须是命令对应的 `entry/build/default/outputs/default/entry-default-unsigned.hap`，不能选择旧目录的其他包。环境需具备当前工程的 DevEco SDK 配置；其他模块/产品配置保留待适配，不默认为已支持。`sdk-fixture` 单独记录为 SDK 小样，永远不能提升成当前应用构建。所属产品源码按现有内容寻址对象封存，HAP 成功后另存不可变副本，清理构建目录不会删掉已归档证据。

host-unit 由工具执行真实产品模块，适配器只负责 initial/dispatch/observe，拿不到期望值；工具对源预期逐项判断，不信任目标自报 passed。当前 TypeScript/ArkTS 宿主边界适用于无 SDK/UI 依赖的可直接执行模块；有原生或复杂依赖时使用已有 Hypium/设备证据，不得另造一份替身业务逻辑凑通过。宿主通过不证明 UI 回调接线。

显式设备运行复用已有签名安装 handoff、HDevice 和 ScenarioRecorder：

```sh
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py contract-run \
  --project-root . --contract-plan <plan> --kind native-ui --timeout 300 \
  --handoff <existing-signed-host-handoff.json> --hdc <hdc-executable>
```

运行前后核对真实安装包/版本/设备，控件只从批准包的活动窗口及模态层匹配。真实点击/输入/返回后保存全屏原图、原树和原始命令，再按源 UI 预期判断。不重置业务数据、不创建隐藏入口、不制造服务成功。该局部运行仅证明已执行的源场景，不能替代完整 CHECK-5 或 CHECK-3 判图。

计划/执行记录写入原 dispatch 持久事件链，保存产品、执行器、日志、命令、范围及原始失败摘要。正式重放只接受已签发记录；换源、换包、换目标、换执行器或改日志会拒绝。此机制沿用本地归档信任边界，不防具有整仓/归档任意写权的攻击者。相同失败输入不重复跑，返修沿既有 root repair 预算最多两轮，换目录不能重置。环境阻断与实际断言失败分别记录。

## 结果边界

`BOUND_FOR_EXECUTION`、`SDK_FIXTURE_VERIFIED_RUNTIME_PENDING`、`BUILD_VERIFIED_RUNTIME_PENDING`、`CODE_READY_RUNTIME_PENDING` 都是分层转换状态。`EVIDENCE_BLOCKED` 与 `REPAIR_REQUIRED` 拒绝继续自动通过。原 G0/G1、pending、原始 FAIL 和完整 Verify 结论保留，`acceptance_complete` 始终为 false。完成实例仍必须通过全部批准的运行、视觉、Verify 和 Retrospect。

本版不把合法代码组织等同于已验证的 UI 语义，不把原生不可推断项目标 PASS，不降低既有图标、几何、4.0 pt、安全区或材质批准边界。
