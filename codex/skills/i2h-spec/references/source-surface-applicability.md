# 源表面合同与消费边界

本合同用于把原生清单里的源身份与实际业务输出分开核对。没有可选 registry 时仍执行原逐页合同；不能凭类名 Base、历史源码或缺少截图自动排除候选。先修工具错误，再沿当前证据补项目绑定；不要把工具不支持推给原源码或猜测 AGC 配置。

## 输入与独立决定

路径为 `spec/.i2h/source-surface-applicability.json`。registry 必须包含 schema_version（1或2）、target_input_sha256、source_inventory（path+sha256）、完整 source_build_membership 的 canonical build_scope_sha256、review_ref、decision_ref 与 subjects。三个文档须精确覆盖当前全部 native page_id，每项 source 绑定真实声明 path/lines/sha256，不允许只核对文件或总条数。

review 须独立、decider 须不同于 reviewer，决定精确引用当前 review SHA；缺少决定、未决动态入口、旧 target/build/source 或证据更改均拒绝。registry subjects 为 page_id/source/mode；review 逐项有 classification/reason/scope_evidence/duties/excluded_source_duties/unresolved_evidence；决定逐项有 operation/reason/duty_ids/consumer_page_ids/excluded_source_duties。共同字段须与当前验证器逐项一致。

模式为 self_surface、shared_source、no_product_surface、hosted_surface、pending。对应操作是 retain_ui、merge_shared_into_consumers、no_product_surface_in_selected_scope、retain_hosted_ui。pending 保持 scope_decision 阻断。active_standalone 不可排除；embedded_host 不可改为无产品表面。库内部或未实例化分类也必须有当前源/IB/编译/入口审阅依据及明确决定，不是自动豁免。

schema 1 保留原直接消费者能力，hosted/间接/条件/Feature 扩展只在 schema 2 使用。具体字段由 `scripts/source_surface_applicability.py` 的 load_registry 及下列有界验证器定义；不手改生成投影以适配校验。

## UI 消费与间接继承

UI duty 需 kind/source/detail/consumer_page_id/consumer_nodes/consumer_states/consumer_interactions/acceptance/actions/consumer_proof，并在真实消费者的合同、action-use 与 Feature AC 中均有归属。完整 selector 或 Swift 参数标签必须准确，不能仅匹配同名方法或任意 super 调用。

schema 2 的 inherits_chain proof 有 kind/selector/links/build_scope_sha256；每 link 是 parent_page_id/child_page_id/source。验证器按顺序检查当前编译内每条直接继承与所有有效 override 的精确 super dispatch，首尾须等于本 duty 的源与消费者；环、断链、同名其他声明、旁支方法或不支持的动态/混合语言证明均拒绝。UI duties 进入真实 delivery unit 的 source_subjects/migration_review/source_refs，不能删除这些输入后继续 Execute。

## 条件职责与非页面 API

条件职责保留在 review.conditional_source_duties，决定须完整照录。每项字段为 id/source/selector/status/detail/feature_id/acceptance/actions/related_sources/build_scope_sha256/entry_scope。status 仅 not_called 或 configured_without_visible_trigger。entry_scope 包含 id/entries/reviewed_methods/unresolved_evidence/ib_evidence/visibility；每个 entry 是 subject_id/selector/source，IB evidence 是 status/reason/sources，visibility 必须 not_proven 并说明原因。只证明已审的选定入口，不声称全项目永远未调用。

非页面类 API duty 使用 kind=feature_api 与 feature_id，无 consumer_page_id。还须 source/related_sources/acceptance/actions/callee/caller/build_scope_sha256/unresolved_evidence/ib_evidence；callee 指定 subject_id/selector，caller 指定 symbol/source/entry_selector/entry_source/call_source。须证明当前编译内真实 class/static API 精确调用和实际 Feature AC/action-use 归属，不能借虚构 Root 页面充当消费者。

`source_surface_relations.py` 可返回 source-only 的第一阶段结果；普通 registry 与 Feature 消费必须完成真实 Feature/action 归属，ownership_validated=false 或 feature_ownership pending 不能交付。保留 mount_visibility pending 不会宣称可见 UI 或运行通过。

`source_surface_features.py` 将上述职责交给真实 Feature coverage packet。两侧 source_feature_resolution、逐 packet 的 source_feature_obligations/source_refs/source_feature_slice 须与当前 Spec、源证明和 slice SHA 一致；实际 AC 文本摘要、owner、实现输出与计划均重验。生成器、Feature batch 派发及 Execute.load_plan 使用同一校验，不将 source-only 职责标为 implemented/runtime pass。schema1 与无 registry 的旧 Feature 输出保持兼容。

## 嵌入 UI 与原件

hosted_surface 必须由独立审阅标为 embedded_host，并绑定一个不同的 self_surface carrier；不能循环或把 carrier 改写成 child。review.hosting 字段为 schema_version/carrier_page_id/host_node_id/slot_node_id/child_index/mount_proof/bindings；decision.hosting 为 operation=retain_hosted_ui/hosting_sha256/binding_ids。

当前仅支持 `ios_hosted_surface.py` 的 uikit_indexed_pager：源码内明确 children 顺序、初选、addChild/addSubview/didMove、segment 选择与完成回调。不可支持的动态挂载、漏 containment、条件伪挂载、错 selector 或 SwiftUI/混合容器均保持阻断。

每 binding 指定 id/subject_state_id/carrier_state_id/artifacts/visibility/image_review_ref。artifacts 必须为完整 image/tree/capture/manifest/runtime_evidence/foreground_receipt/foreground_ack 的当前引用。源挂载、build/app/page/state 身份、前台握手、完整窗口尺寸、唯一 Selected 与子树见证、祖先裁剪及独立完整图片审阅同时验证；屏外祖先下恰好报窗内坐标的孙控件不能作可见证据。跨状态拼接或裁剪图替代原件都拒绝。

原始 child observations 不变，派生数据在 hosted_observations。child 保留完整普通 UI/native 合同；safe_area.states 的每项为 id/source/status=hosted_observed/host_slot_context。context 字段为 schema_version/binding_id/carrier_safe_area_state/window_owner/host_node_id/slot_node_id/foreground_id/protected_controls/source/first_package。必须对应已验证 carrier 状态、实际子页控件和槽位。

safe-area 投影显式为 hosted_slot，保留 carrier 的窗口/背景/Tab 身份和原件，child 仅保护槽内前景；不拥有窗口、不重复沉浸或注入 inset。Plan 使用真实 embedded_builder、carrier 输出及 child_symbol/slot，required_states 明确 evidence_page_id/evidence_state_id；Execute 继续使用原件双身份，不造直达路由。

carrier 与 child 的 native unknown 继续阻断；hosted 原生 Form 几何尚不支持，会给出 TOOL.SOURCE_SURFACE.HOSTED_FORM_UNSUPPORTED。未支持即补工具并保留失败，不降低原 Form、安全区或 native 门禁。

## 通过的含义

关系及源职责通过只代表当前源合同一致。真实项目仍需合法范围决定、未观察状态证据、原严格 Spec 门禁及 Gate B/C；工具测试、合成 fixture、源审阅草稿均不能替代这些审批或业务验收。所有修复保留 before/candidate SHA、失败原件、判别回归、安装回执及回迁补丁。
