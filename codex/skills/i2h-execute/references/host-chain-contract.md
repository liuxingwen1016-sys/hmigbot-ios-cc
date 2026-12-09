# 间接宿主链合同（可选 schema 1）

适用于源页面拥有 sheet、目标经共享宿主和必需 BuilderParam 转发到真实页面的实现。沿用原 `integration`、源 `source_ref` 和模态所有者，不能把它们改成叶子宿主来躲过所有权校验。未提供 `host_chain` 的直接挂载继续使用原规则。

在正常 Plan 草案对应单元的 `integration` 中添加 `host_chain`。下例省略该单元其余必需字段：

```json
{
  "host_file": "Panel.ets",
  "host_builder": "Panel.Body",
  "child_symbol": "Child",
  "mount": "bindSheet",
  "host_chain": {
    "schema_version": 1,
    "links": [
      {
        "kind": "parameter",
        "consumer": {"file":"Panel.ets","symbol":"Panel","member":"Body","kind":"builder"},
        "parameter": "content",
        "binder": {"file":"Router.ets","symbol":"Router","member":"build","kind":"builder"},
        "provider": {"file":"Router.ets","symbol":"Router","member":"Route","kind":"builder"}
      },
      {
        "kind": "render",
        "from": {"file":"Router.ets","symbol":"Router","member":"Route","kind":"builder"},
        "to": {"file":"Child.ets","symbol":"Child","member":"build","kind":"builder"}
      }
    ]
  }
}
```

示例实际代码应满足：Panel 的 build 真正 bindSheet 到 Body，Body 消费必需 `content`；Router.build 实际构造 Panel 并传入 `(request: Request) => { this.Route(request) }`；Route 构造实际导入的 Child。多层转发时添加 parameter 边，上一 provider 与下一 consumer 必须完全相同；中间转发槽的 kind 为 `parameter`。render 边则进入真实导入组件的 build。最多 16 条连续边，拒绝死 import、未消费槽、错误 owner、断链、环和错尾页。

先按项目既有 Plan draft/validate/approve/freeze 流程更新目标映射和批准摘要，再运行正常派发和合同命令：

```sh
python3 .agents/skills/i2h-plan/scripts/ui_delivery.py --help
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py prepare --project-root . --unit-id <unit> --attempt <new-attempt>
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py contract-plan --project-root . --dispatch-id <dispatch> --bindings <bindings.json>
python3 .agents/skills/i2h-execute/scripts/stage1_acceptance.py --project-root . --kind next
```

不能修改旧批准清单或旧 dispatch。正式 packet 和提示包含批准的宿主链；contract-plan 用同一读者逐边核对，并将宿主源码独立封存为只读 `host_objects`。宿主文件不进入子单元的可写 `bindings.files`。宿主或执行器改变后须正常重新派发和绑定，不能沿用旧计划。

动态分支、多实例、复杂回调或无法静态确定的参数变换保留 `UNRESOLVED` 和待执行项。`BOUND` 仅证明明确声明的相对结构，不证明 AppRoot 工厂已经装配、sheet 曾实际打开或运行验收通过。业务、构建、生命周期、原有 G0/G1、unknown、修复预算和最终 Verify 均保留。设备执行仍通过既有 `contract-run --kind native-ui` 与签名取证合同完成。
