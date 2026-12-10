# UI 优先执行与逐页设计审查

新派发包自动启用 `ui-first-v1`。历史 packet、G0 与严格验收结论保持原字节；已有断点用下面的 design-task 正常接入，不修改旧批准计划或伪造历史审查。

## 顺序和责任

1. 对照当前批准源代码、规格、已有同态图树，完整实现布局结构、滚动起点、安全区、顶部/底部栏、原图标、文字排版/颜色/间距及状态。嵌入页和 Feature-owned UI 仍按批准清单逐页指定 output owner；未登记的 UI 先补 Plan，不能用业务实现认领 UI。
2. 每个页面由 Codex 模型审查设计。无需重复扫描源或外发材料；读取已绑定的源和目标快照。源证据不足的维度/状态记 UNRESOLVED。明确源设计不得用默认控件/文字图标/占位布局交付；模型判断差异，脚本不猜 UI 语义、不锁模板/SDK 写法。
3. 设计通过后做编译适配。为显示当前 UI 所需的最小接线/构建可以先做。代码或共享 UI 依赖改变后只复审受影响页面；不重置全项目，不重复有效证据。
4. 用当前签名包做原有严格视觉与操作验收；手动设备验证模式保持待验，不自动启动设备。设计审查、编译、安装和点击通过均不能写成 Native 视觉 PASS。

## 正常入口

```sh
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py design-task \
  --project-root . --dispatch-id <unit.attempt-N> \
  --target-file entry/src/main/ets/components/ActualSharedUI.ets
```

`--target-file` 可重复，列实际 UI 依赖（包括样式、资源和被动态装配的实现）。工具自动绑定本页输出、已声明宿主链和已存在的相对 import 依赖；不声称解析了完整编译图。模型必须补充实际动态依赖，不能遗漏样式/资源。缺必要实现时先完成 UI，再生成任务。返回的 task 路径和 SHA 是审查输入；`UI_IMPLEMENTED` 仅表示实现者绑定了文件。

task 的 `input_objects` 为已批准的源码/规格/原图原树；`target_objects` 为当前输出及实际依赖快照。模型必须读取这些材料，为 task.basis.requirements 中每一项给一个结论，包括全部源义务、批准状态和通用 UI 维度。示例结构（checks 中的占位项必须按真实 task 全量展开）：

```json
{
  "schema_version": 1,
  "task_sha256": "<返回的完整 task SHA-256>",
  "reviewer": {"kind": "model", "model": "<实际 Codex 模型>", "run_id": "<实际审查会话或执行索引>"},
  "checks": [{"id": "<task.basis.requirements 的某项>", "status": "UNRESOLVED",
    "detail": "<源要求、目标实现位置、差异及缺证；不能只写符合>",
    "source_refs": ["<task.basis.inputs 中 input_id>"],
    "target_refs": ["<task.basis.targets 中 path>"]}]
}
```

```sh
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py design-review \
  --project-root . --task <返回的任务路径> --review spec/execution/design-review.json
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py design-status --project-root .
python3 .agents/skills/i2h-execute/scripts/stage1_acceptance.py --project-root . --kind next
```

只有逐项全 PASS 才是 `DESIGN_REVIEWED`；FAIL/UNRESOLVED、错任务、欠状态/义务、错图/范围、陈旧来源/代码均不能通行。审查原件和身份封存到既有 dispatch 事件链，模型身份是审查者记录，不是脚本对模型行为的密码学证明。脚本不替模型判图，不调用 模型执行项目转换。

已启用策略的 UI/Feature 收尾认领由 build_writeback 和 apply_writeback 重放设计新鲜度。Feature 完成不能绕开嵌入页 UI 责任。旧无策略的原件沿历史协议重放；本轮接入不能把 `LEGACY_NOT_REVIEWED` 当作通过。

## 最小展示构建与恢复

合同策略下正常 contract-run 在设计缺失/失败/陈旧时阻断。仅为显示当前 UI 可显式使用：

```sh
python3 .agents/skills/i2h-execute/scripts/ui_dispatch.py contract-run --project-root . \
  --contract-plan <正常签发的 plan 路径> --kind app-build --ui-preview \
  --hap entry/build/default/outputs/default/entry-default-unsigned.hap
```

日志记 `UI_PREVIEW_ONLY`。真实构建仍使用既有 Hvigor、HAP 和重试预算；该标记不授予 UI 审查或业务/设备验收通过。设计待审时 next 优先返回 `implement_or_review_ui_design`；已证实的编译/业务/视觉失败及预算仍保留，不能用新流程覆盖。未变的同源、同批准和同目标审查可复用，新合同摘要或受影响文件变化后重新绑定。

设计通过也不完成 Stage1/Verify。`native_visual=NOT_VERIFIED` 保持到原严格链路取得真实结果；原比较分母、4.0 pt、图标尺寸、平台批准边界及 CHECK-1～5 不变。


## 源样式到具体实现（v2）

新 prepare 附 `ui_reuse_context`：批准的符号、资产、文字和按钮样式事实，项目内已有图形与共享实现候选，以及原已绑定样式配方。候选带路径、SHA 与快照；`exact_name_only` 只是名字相同，`related_variant_not_equivalent` 明确不是已核验等价。优先检查并复用合适的原图/SVG、主题和共享样式，不能拿 filled 替换 outline 或用文字字符替代明确源图标。源显式颜色、字号和布局优先；没有源证据不强加玻璃效果。

新 design-task 使用 schema_version=2，原 v1 任务和审查按自身字段继续重放。v2 有源样式事实时，真实模型审查还须包含 `realization_choices`，按 `task.basis.ui_reuse_context.source_facts` 每条 id 给一个实现决定：

```json
"realization_choices": [
  {"id": "system_symbol_fidelity:0", "method": "existing_asset",
   "target_refs": ["entry/src/main/resources/base/media/实际资源.svg"],
   "reason": "按源形状/描边/填充/状态和实际可见尺寸核对；说明采用该资产的依据"}
]
```

method 为 existing_asset、source_asset、shared_implementation、native_configuration、custom_render 或 pending。必要自绘可以使用合法 SDK 组织，但要说明已有资产/共享样式为何不适用及源依据；不会一律强制 Path 或 Canvas。pending 保持设计待修，不因通用 checks 全 PASS 而放行。决定是模型的设计结论，脚本只检查完整集合、引用和状态，不能把候选当作视觉实测。

源资源复制仍通过已批准 apply-artwork 路径及原字节合同。被实际代码静态 `$r` 引用的 media/color/float/string 文件按模块各 qualifier 绑定；动态资源与动态共享实现继续用 --target-file 明确提供。新增无关候选不会使旧审查失效，选用资产变化会失效。候选检索有上限并显式记 gap，不冒称完整编译/资源解析图。

正式判图复用原图标/材质专项与逐项外观回执。图标轮廓、笔画、填充、可见尺寸/状态、按钮分组/背板要逐项看；全屏 pHash/MAE 只是诊断。看不清或未取证保持 UNRESOLVED，不能用 demo、其他页面、编译或 Image 加载成功替代当前页。不得复制项目 demo 的固定 viewport、版心、边距或全屏 resize 作为通用 iOS 规则。原坐标投影、4.0 pt、批准分母及豁免边界不变。
