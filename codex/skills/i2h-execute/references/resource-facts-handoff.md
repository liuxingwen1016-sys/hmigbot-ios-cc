<!-- when: Stage 0 resource-facts handoff validation -->
<!-- topics: target-input, res-index, visual facts, Gate B, D4 consumption -->

# UI 静态资源事实交接契约

当前 iOS 流水线使用 Spec 的 `ui_evidence.py --res-index` 生成资源事实，Execute Stage 0 按此契约接收。明确采用 `legacy` 或 `static-v1-shadow` 的历史运行沿用 [Stage 0 资源规则](stage-0-resources.md) 中的兼容流程。Shadow 产物仅供比对。静态 visual、fixture 等 sidecar 存在时按适用场景使用。

资源事实阶段只读取 iOS 源码、资源、AAR 和可选 APK，产出静态事实；不访问设备、不截图、不写 HarmonyOS 资源、不生成 ArkTS。

## Canonical inputs and outputs

```text
spec/.i2h/target-input.json
spec/baseline/res-index/values.json
spec/baseline/res-index/drawables.json
spec/baseline/res-index/usage.json
spec/baseline/res-index/design-tokens.json
spec/baseline/ui-snapshots/page_NNNN_Xxx/
  meta.json
  view.xml
  visual.json
  fixture.json
  templates/*.json       # 有列表 item 时
spec/baseline/dialog-snapshots/dlgsnap_*/
```

Every derived file must carry `schema_version`, `tool_version`, `target_input_sha256` and input hashes. `ui-manifest.md` page tokens must be present in `design-tokens.json`.

Read `localization_entries` and `localization_sources` in `values.json` to select the original table and locale before mapping plural or device variants. Each entry keeps the original variant tree and source pointer. Resolve `ambiguous_localization_source` using the consuming target and table. Font files and registrations are in `fonts` and `font_registrations`. `design-tokens.json` keeps Swift theme expressions in `themes` with their source locations and unresolved state.

## Gate B handoff

`spec/.i2h/open-findings.json` must have no unresolved blocking resource-facts finding for the selected pages. Every initially visible obligation must have one disposition:

```text
resolved | preview_policy | deferred | not_applicable
```

An obligation includes visible resources, selector/level inputs, item templates, composition children, custom draw calls, unresolved `?attr` values and finite dynamic tables. A missing disposition blocks Stage 0.

## Execute consumption

Execute uses this precedence for every UI value:

```text
selected-state code override
→ visual.json resolved fact
→ usage-derived design token
→ provenance-recorded direct-source fallback
→ unresolved
```

Execute must not invent Material defaults. `unresolved` becomes a registered `forward-ref-uncertain` placeholder. `fixture.json` values are preview data only; register them as `preview-fixture` and do not claim business wiring is complete.

## Stage 0 responsibilities

1. Before resource conversion, run `scripts/check_resource_handoff.py --project-root .` from the project using the installed Execute skill path. It checks the source snapshot identifier and index structure against the approved UI inventory. Review Gate B findings and the individual resource references for the approved scope.
2. Read `usage.json` plus code references to derive the resource closure for the selected scope.
3. Invoke the target resource converter using the facts as input and write the resulting resources under `entry/src/main/resources/`.
4. Run resource/SVG fidelity checks and record unresolved assets in the execute report.

Stage 1 consumes the resulting resources and facts; it does not re-derive resource values from memory.
