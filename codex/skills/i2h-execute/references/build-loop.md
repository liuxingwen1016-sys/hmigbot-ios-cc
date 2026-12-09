<!-- when: 编译检查点派发 hmos-builder agent + placeholder 回填时加载 -->
<!-- topics: 编译闭环, hmos-builder agent, placeholder 回填, trigger 白名单 6 类, 升级诊断, 构建操作纪律 -->

# 编译修复流程细节

## 宿主编译检查点

在真实入口已经接线且本批代码写入结束时运行。复用现有目标项目构建命令及依赖缓存，输出原始日志和聚合诊断。首次编译会按指定路径创建日志目录。

在复制或隔离工程中，先核对配置与实际命令选中的 wrapper、工作目录及其设置的 `HVIGOR_USER_HOME`。脚本字节相同仍可能因所在目录不同而使用另一工程的缓存。发现配置误指旧工程时，改用当前工程已有的预期 wrapper，并记录路径及环境变化；合法的共享 SDK 启动器不因此被禁止。版本探测只证明启动器和环境，不能替代真实编译、验签或安装回执。

```bash
python3 .agents/skills/i2h-execute/scripts/host_build_checkpoint.py \
  --project-root . --log spec/execution/host-build.log \
  --out spec/execution/host-build.json -- ./hvigorw assembleHap --mode module
```

退出 0 表示 Hvigor 成功且前后生产源码摘要一致，1 表示编译或签名失败，2 表示宿主访问、工具或结果不确定。源摘要变动时，以无并发写入的同一快照重跑。宿主交接日志需要绑定输入摘要。此命令只输出诊断，正式构建验收和迁移账本沿用原有入口。

当 模型沙箱无法访问 OHPM 或宿主 SDK，宿主完成这个检查点后，把本批回执路径交回正在执行的作者。接收方只读复算，无需另起一次编译。

```bash
python3 .agents/skills/i2h-execute/scripts/host_build_checkpoint.py \
  --project-root . --check-build spec/execution/host-build.json
```

复算核对编译前后的生产源码摘要、当前源码和原始日志，并重算状态和编译错误。状态与退出码沿用 0/1/2。ArkTS 错误定位与 API 兼容警告显示项目内文件、行、列。编译 PASS 也可能带兼容警告，例如当前运行下限低于某项 ArkUI API 的声明版本。发现此类警告时按目标设备能力检查守卫或兼容实现。旧回执的日志仍可复算，源码变动时重新请求宿主构建。

### 在同一迁移会话取回宿主构建

在开发者信任的工程目录，由宿主终端用已安装工具启动服务。构建命令由宿主选择。服务会运行工程的构建脚本和依赖，工程的构建控制文件或局部启动器变动时，需要宿主检查后重启服务。保持此终端运行直到本次执行完成。

```bash
python3 .agents/skills/i2h-execute/scripts/host_build_checkpoint.py \
  --project-root . --serve-builds --timeout 120 -- ./hvigorw assembleHap --mode module
```

在首次应用入口接线、共享构件改变或迁移会话受限无法本地编译时，调用客户端并保持当前阶段。Shell 调用的超时应长于客户端等待时限。为较慢的项目同时留足服务端构建时间。

```bash
python3 .agents/skills/i2h-execute/scripts/host_build_checkpoint.py \
  --project-root . --request-build --timeout 90
```

请求只携带唯一 ID 和源码摘要。服务端只执行启动时确定的命令，原始日志和回执在 `spec/execution/host-build-exchange/results`。客户端重放匹配的当前源码与原始日志，退出 0 表示编译成功，1 表示实际编译失败，2 表示等待、源码或环境阻断。修复后用新请求重跑。沙箱可将结果目录设为迁移会话只读，同时让请求目录可写。未启动宿主服务的项目继续用上面的直接检查点。该交接提供编译反馈，后续签名、安装与设备门禁继续走原入口。

需要把签名包与现有 Stage 1 / Verify 设备取证接线时，在已授权宿主执行以下命令。构建命令应产出或更新所选 HAP，SDK 验签和设备安装成功后才发布交接。

```bash
python3 .agents/skills/i2h-execute/scripts/host_build_checkpoint.py \
  --project-root . --log spec/execution/host-build.log --out spec/execution/host-build.json \
  --scope spec/execution/stage1-visual/scope.json --signed-hap "$HAP_PATH" \
  --java "$JAVA_BIN" --sign-tool "$HAP_SIGN_TOOL_JAR" \
  --hdc "$HDC_BIN" --device "$APPROVED_DEVICE" --bundle "$APPROVED_BUNDLE" \
  -- ./hvigorw assembleHap --mode module
```

若 HDC 安装失败，宿主工具写出对应运行下的 `install-failure.json` 并返回诊断及原始日志引用。识别到权限拒绝时保留原始错误码和权限名，设备不可达单独标记。只有 HDC 明确确认安装且应用身份复核通过才发布成功交接。

如果增量构建成功但完全沿用了已有签名文件，宿主工具会对项目构建目录内选定的 HAP 做一次定向重建。临时备份放在 `spec/execution`，构建命令清理构建目录后重建失败时仍能恢复选定 HAP，并保留重建失败的原始日志。只有新输出通过 SDK 验签、设备安装和身份核验后才发布回执。

`spec/verify/host-installation.json` 索引正式 Stage 1 可消费的 build/install 证据，绑定当前生产源码、范围、签名 HAP、设备和已确认的应用版本。原始日志与阶段正式输入均受摘要保护。设备测试执行者继续使用相应的原生到态、视觉、单测及行为契约。宿主回执本身不代表上述测试通过，生产 App 身份仍由 CHECK-2 校验。可在无设备权限的会话执行 `--project-root . --check-installation` 复算。

生产源码摘要排除 HarmonyOS 模块的 `src/ohosTest` 和 `src/test` 测试源集。测试伴随包按 CHECK-4/5 的证据单独绑定。升级后，旧摘要若包含上述测试源，原回执会继续报 stale。按当前生产源码重新生成范围并重新编译、安装和归档。

body 只留四句：派发 Codex 子代理 `hmos-builder`（定义于 `.codex/agents/hmos-builder.toml`；最多 20 轮）→ agent 返回结构化报告（PASS/FAIL）→ PASS 后主线程按 trigger 白名单回填 placeholder → FAIL 时调 arkts-knowledge-verifier 升级诊断。完整流程图与 trigger 6 类判定在此。

```
派发子代理 hmos-builder（CALLER=<上游>, STAGE_HINT=<阶段>, ROUND=<轮次>）
  │
  ├─ agent 内部：build-fix 循环（最多 20 轮，构建日志全部留在 agent context）
  │
  ├─ agent 返回结构化报告（BUILD_STATUS / ITERATIONS / FILES_CHANGED / [PASS]HAP_OUTPUT / [FAIL]REMAINING_ERRORS+DIAGNOSIS）
  │
  ├─ [可选] 本轮 ERRORS_FIXED_TOTAL >= 5 时:
  │   ├─ 主线程调用 i2h-retrospect --incremental
  │   ├─ 分析本轮错误模式
  │   ├─ 新模式写入 skill references
  │   └─ 后续 task 立即受益
  │
  ├─ BUILD_STATUS=PASS → 主线程执行占位符回填:
  │   ├─ 读取 spec/placeholder-registry.md
  │   ├─ 对每个 status=pending 的条目:
  │   │   ├─ 解析 trigger_condition 自动判定（白名单 7 类）:
  │   │   │   ├─ `D-{N} chosen`           → grep "D-{N}.*chosen" spec/migration-decisions.md
  │   │   │   ├─ `<file-path> 实现 <symbol>` → grep -n "<symbol>" <file-path>
  │   │   │   ├─ `<业务类别> SDK 入仓`     → 按 trigger 实际指定的检测方式查（新 skill 入仓 / 私仓 har / 官方适配文档 / 团队决策记录等任一形式满足即可）
  │   │   │   ├─ `<api-endpoint> 上线`     → grep "<api-endpoint>" entry/src/main/ets/network/
  │   │   │   ├─ `<resource-id> 就绪`      → grep "<resource-id>" entry/src/main/resources/（同时覆盖 resource-pending-asset：fallback 资产被真实资产替换后命中）
  │   │   │   ├─ `Slice {N} Step {3c|3d}`  → `kind=forward-ref` 专用：检测 location 文件已无 `// FWD-REF:` marker（即接线已完成）
  │   │   │   └─ `Slice {N} Step 3a 确认`  → `kind=forward-ref-uncertain` 专用：Slice N Step 3a worker 报告 `uncertain_regions_resolved[]` 含本 P-ID（execute 主线程更新 status）
  │   │   ├─ trigger 命中 → status: pending → due，发出 hilog warning + 写迁移报告
  │   │   ├─ trigger 未命中 → status 维持 pending
  │   │   ├─ status=due 时尝试回填: 目标已实现 → 回填真实代码 + status → resolved
  │   │   └─ 回填失败（仍找不到实现） → status: due → fired，记入告警清单
  │   └─ 回填后如有代码变更 → 再次派发 hmos-builder（ROUND+=1）验证
  │
  ├─ BUILD_STATUS=PASS + 回填完成 → SUCCESS
  │
  └─ BUILD_STATUS=FAIL（20 轮仍失败） → 升级处理:
      ├─ 主线程读 agent 返回的 REMAINING_ERRORS + DIAGNOSIS → 调 arkts-knowledge-verifier 诊断
      ├─ verifier 给出 patch 建议 → 主线程派 worker（按 fixer_layer 分轨）应用 patch
      ├─ 再次派发 hmos-builder（ROUND+=1） → 编译通过 → SUCCESS
      └─ 仍失败 → 标记 FAILED（按调用方阶段规则处理）
```


## 构建操作纪律（hmos-fix-build-errors / hmos-builder 的任何构建 subagent 必须遵守）

### Cache Cleanliness

- 首编后所有构建默认**增量**（热 daemon、不 clean）；仅命中腐坏征兆（<1s 空退 / 00303208×2）按 hmos-fix-build-errors 安全阀 `--stop-daemon` 处置。
- `hvigorw clean` 最多执行 **1 次**。禁止 `rm -rf entry/build`（会破坏 hvigor daemon 增量状态）。
- `ohpm install` 只在构建循环开始前执行一次，不在循环内部重复执行。

### Checkpoint 提交

- 每次 `BUILD SUCCESSFUL` 之后必须立刻 `git commit`，提交消息格式：`checkpoint(base-N): build pass after K fixes`。
- 若 linter 回改导致文件变更，用 `git checkout -- <file>` 恢复而非重新编辑。

### CLI 构建降级策略

出现以下情况时禁止继续 CLI 构建，必须**升级到 IDE 构建**：
- `hvigorw` 在 <1 秒内退出且无编译错误行 → Daemon 僵死，重试 1 次后仍失败则升级
- SDK 路径错误 `00303208`/`00303217` 连续出现 2 次 → 升级
- `module.json5` 语法损坏（`00305008`）连续出现 2 次 → 升级且禁止手动修改 module.json5
- 单个文件被 linter 回改超过 3 次 → 升级，由 IDE 环境验证最终状态

### 降级时输出

```
构建环境已不稳定，无法继续 CLI 构建验证。
请在 DevEco Studio IDE 中 Build → Build HAP(s) 验证项目完整性。
```
