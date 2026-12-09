# i2h 阶段完成标记契约（schema-2）

`$i2h-run` 只把带内容哈希的 schema-2 marker 当作阶段完成证据。阶段
skill 可以继续使用 `.txt` 扩展名，但文件内容必须是由共享
`marker_contract.write_marker()` 写入的 JSON；不要手写旧的
`i2h-*-completed at ...` 文本。旧路径只用于读取历史工程，新运行必须写入
canonical 路径。

共享实现位于 `migbot/bin/scripts/pipeline/marker_contract.py`。安装后它会被
复制到 `<工程>/.migbot/bin/scripts/pipeline/`。下面的调用方式同时兼容源码
检出和已安装工程：

```python
import json
import sys
from pathlib import Path

root = Path.cwd().resolve()
for candidate in (
    root / ".migbot/bin/scripts/pipeline",
    root / "migbot/bin/scripts/pipeline",  # source checkout
):
    if candidate.is_dir():
        sys.path.insert(0, str(candidate))
        break
from marker_contract import write_marker

target_hash = None
for relative in ("spec/.i2h/target-input.json", "spec/.i2h/resources-inventory.json"):
    path = root / relative
    if path.is_file():
        payload = json.loads(path.read_text(encoding="utf-8"))
        target_hash = payload.get("target_input_sha256")
        if target_hash:
            break
if not target_hash:
    raise RuntimeError("missing target_input_sha256; do not create a completion marker")

artifact_candidates = ("spec/.i2h/resources-inventory.json",)
artifacts = [relative for relative in artifact_candidates if (root / relative).is_file()]
write_marker(
    root / "<canonical marker path>",
    "<stage id>",
    artifacts,
    target_hash,
    mode="static-only",       # use the actual mode when runtime checks ran
    root=root,
    producer="<stage id>",
)
```

Each stage must replace `artifact_candidates` with the artifacts it actually
produced. Include the report or receipt that gates the stage, and call
`write_marker` only after those files are final. Never include the marker file
itself as an artifact. The resulting object contains `schema_version: 2`,
`inputs_sha256`, an ordered `artifacts` list with per-file SHA-256 values, and
`content_sha256` over that list. A later edit to a recorded artifact therefore
causes `$i2h-run` to resume at that stage.

Canonical marker paths and useful artifact minimums are:

| stage | marker path | include at least |
|---|---|---|
| `i2h-spec` | `spec/baseline/spec-complete.txt` | Current input evidence, UI manifest, feature index, shared/page/feature specs, and `spec/decision-ledger.md` containing the Gate C decision. Full mode also binds the validated source capture handoff and state evidence. |
| `i2h-plan` | `spec/baseline/plans/complete.txt` | approved schema-2 UI delivery JSON, the final plan, `platform-capabilities.json` and its `requirements-index.json` |
| `i2h-execute` | `spec/execution/stage5-complete.txt` | `spec/migration-report.md`, `spec/execution/ui-state-ownership.json`, the applicable UI-obligation, capability and immersive gate receipts |
| `i2h-retrospect` | `spec/retrospect-complete.txt` | one final `docs/retrospect-report*.md` and the active Execute marker, migration report, and Verify report |

`i2h-verify` has no separate JSON marker: `spec/verify-report.md` is the
canonical report and its `CHECK-1` plus status evidence are checked directly.
The full orchestration entry uses `--full-acceptance`, which enables strict
paths, runtime Plan, CHECK-1 through CHECK-5 and their existing evidence gates.
A Verify report declaring `mode: full` keeps all five checks and the static,
visual, native UT and behavior evidence gates active, including in read-only
preflight calls without the shortcut. A CHECK-1 PASS requires the archived static
report and a matching read-only replay of the source inventory and diagnostics.
Preflight exposes the archive digest and counts under `static_evidence`.
A CHECK-2 PASS requires a matching identity archive replay against the selected
iOS source and current target configuration. Preflight reports the result under
`identity_evidence` and checks the target bundle and version against any bound
host installation.

Plan consumes the approved iOS Spec through the verifier's `i2h-spec` result.
Previously valid markers retain their artifact scope. For a missing or stale
bound artifact, replay the existing checks and regenerate the affected stage
from actual evidence.

For Retrospect, take the three predecessor paths from the current preflight.
The Execute checker exposes `checks.marker.paths[0]` and `checks.report.path`.
Verify exposes `checks.report.path`. Read these files before writing the final
report and check their hashes before sealing. Preflight reads the one
Retrospect report bound by the marker. Existing unbound Retrospect markers
resume at Retrospect after the prior stages pass. Regenerate the report from
the current evidence and write a new marker.

### Execute gate decisions

If Execute produced `spec/execution/ui-obligation-gate.json` or
`spec/execution/capability-gate.json`, bind that file in the Stage 5 marker
after the gate reports `PASS`. The resume checker validates the marker and
then reads each bound decision. A missing required receipt, an unbound file,
an invalid receipt and a failing decision have separate diagnostic codes in
`stages[i2h-execute].checks.ui_obligations` and
`stages[i2h-execute].checks.capabilities`.

With `--require-bound-visual`, an approved canonical schema-2 UI delivery
inventory requires the UI-obligation receipt. Capability evidence is checked
when bound or present at the canonical path, so projects without such a
receipt can still follow their applicable platform requirements. A passing
UI-obligation receipt must also cover the approved number of UI units. A bound
`FAIL`, `PARTIAL` or `BLOCKED` receipt keeps the resume step at Execute even
if the marker's byte hashes pass. After changes to the output, rerun the
applicable gates and write the marker against the resulting receipts. The
resume checker verifies recorded decisions and their hashes. Current UI
delivery and device verification use their existing checks. With
`--require-bound-visual`, a delivery with approved `verification_states` must
also replay the current Stage-1 summary using the project-relative scope in
`spec/verify/host-installation.json`. G1 `STRUCTURAL_ONLY` PASS is insufficient:
Stage-1 must report both `status: PASS` and `stage1_complete: true` for the
current source, scope, build and visual/smoke evidence. Revalidate the host
installation itself and require the complete Stage-1 HAP to match its signed
package; another successful installation is not interchangeable. Missing or stale scope
and pending/failed evidence keep Execute incomplete. The check is read-only;
it never refreshes a marker or manufactures a visual review.

At Verify, the same strict command replays declared CHECK-3 and CHECK-5
receipts even when the report shows a failed or partial result. The summary
includes the original pair and behavior counts. An invalid binding or changed
original changes the affected check to `UNVERIFIED` and records the reason.
An incomplete report still resumes at Verify.

Verify timing uses the device originals linked by the adopted behavior
proofs. Protected system appearance observations supply their transcript
through the bound flow. File, Inspector and visual assertions include their
original observations alongside the checkpoint layout. Replayed evidence
with an already known execution identity remains preexisting.

First-install and camera-lifecycle timing resolve the native transcript from
the approved binding. Paired motion timing follows both recording manifests,
each with its own transcript and video. The selected references must match the
paths and SHA-256 digests in the replayed artifacts. First-install identity
uses the original session ID, device and bundle across copies. Missing
digests leave timing provenance unavailable.

When Plan includes an approved platform capability plan, Execute must bind
the canonical capability receipt. Resume compares its Plan SHA-256 and the
complete set of capability kinds and modes. An approved empty plan requires
a bound `NOT_REQUIRED` receipt with the matching digest and no findings.
Previously bound capability receipts still have their decisions checked.
For historical projects whose approved scope matches the fixed F101–F104
gate, use its JSON decision. That gate can exit 0 for `PARTIAL`.

For an existing project, `pipeline_resume.py` can parse the explicit legacy
aliases and schema-1/text markers to explain why a stage is incomplete. A
legacy path containing a valid schema-2 marker is accepted in compatibility
mode with a warning; `--strict` requires rewriting it to the canonical path.
Unhashed text/schema-1 markers never advance the pipeline.

## 显式 source-authoritative Spec marker

默认 `write_marker(...)` 仍生成原 schema-2 PASS。当前用户策略和对应问题审核已明确
允许源码转换继续、运行待验时，先生成并重验正式 HANDOFF，再显式写：

```python
from source_authoritative_handoff import HANDOFF, MODE, STATUS, load
from marker_contract import write_marker

handoff = load(root)
write_marker(
    root / "spec/baseline/spec-complete.txt",
    "i2h-spec",
    [HANDOFF, "spec/.i2h/resources-inventory.json", "spec/.i2h/spec-authoring.json",
     # 继续包含本阶段真正产出的规格、源范围及决策证据。
    ],
    handoff["target_input_sha256"],
    mode=MODE,
    status=STATUS,
    root=root,
    producer="i2h-spec",
)
```

新 keyword `status` 只允许默认 PASS 或上述精确 Spec mode/status 组合。
不能把源码 marker 写成 PASS，也不能用于 Plan/Execute/Verify。
HANDOFF 必须恰好绑定一次；写入和每次恢复都重放正常 core.load，不只比对文件摘要。
缺批准、坏来源/范围/AC/动作、丢 pending、旧 HANDOFF 或输入 hash 不一致均拒绝。

该 Spec marker 合法时，仅转换准入可进入 Plan。Plan 原
`complete/errors/runtime_scope` 不变，另有
`conversion_admission`、`source_conversion_ready` 和
`runtime_acceptance_complete=false`。只有 inventory 与当前 HANDOFF/pending 精确相等，
才能将 `runtime_verification_states_missing`、
`required_units_without_runtime_arrival`、`missing_visual_states`
留在运行验收中。错 verification 绑定/arrival、缺 host slot、来源/归属错误不延后。
恢复结果用 `validation_scope` 区分转换完成与运行验收；full Verify 仍要求原五项真实检查。

Execute/Retrospect 报告都必须包含
`source-authoritative-report` JSON 块，由正常 core.validate_inventory/load
校验两项 typed 交接字段、当前差异台账 SHA 和完整差异 ID；
`source_runtime_verified` 必须明确为 false。完整字段和当前数据构造方式见
[源码优先交接](../../i2h-spec/references/source-authoritative-handoff.md)。
