# hmigbot-ios Codex 工具包

`codex-adapter/scripts/convert.py` 从 `migbot/` 及适配规则生成本目录。更新业务流程时修改 `migbot/` 源文件，更新 Codex 语义时修改 `codex-adapter/` 中的规则。

## 使用

在工具包根目录运行安装脚本。需要 Python 3.10+。

```bash
./install-codex.sh --project /path/to/HarmonyOSProject --ios /path/to/iOSApp
```

Windows 提供 `./install-codex.ps1 -Project C:\path\to\HarmonyOSProject -Ios C:\path\to\iOSApp` 安装入口，Windows 原生构建和设备流程待实测。旧版手动安装的工程可用 `--adopt-existing`（PowerShell 为 `-AdoptExisting`）接管分发包同名技能与角色。

在 Codex 中打开目标工程，调用 `$i2h-init` 确认路径与应用配置，随后调用 `$i2h-run`。`$i2h-build` 使用项目配置的 Hvigor。`$i2h-verify full` 编排所有本次所选检查，`$i2h-verify behavior` 验证首轮功能场景，`$i2h-verify recheck` 使用首轮回执复检指定场景。

用 `$i2h-run --unattended` 或已安装的 `.migbot/bin/i2h run-pipeline` 单独运行五阶段，先加 `--status` 可查看当前证据和续跑位置。[编排用法](../docs/i2h-run-guide.md)

无人值守执行使用 macOS 和 Linux 的 POSIX 文件锁、文件描述符传递与进程组回收。Windows 的 PowerShell 安装入口和可选静态 CI 适用于安装与合同检查。

安装器部署 `.agents/skills`、`.codex/agents` 及 `.migbot/bin`、`.migbot/mappings`。安装前检查 UI 交付运行时的哈希和入口；项目自定义配置与 Hooks 保留。上游 i2h 生命周期处理器仅读取并丢弃输入，Codex 工具包不注册该处理器。

`codex/commands` 保留入口的可读归档。阶段状态以哈希和报告校验结果为准，带运行时要求的验收还需同一签名 HAP 与设备的实际证据。

Execute 编译可使用 `host_build_checkpoint.py --serve-builds` 和 `--request-build` 在受限会话与宿主之间回放编译结果。详细入口位于 [宿主编译检查点](skills/i2h-execute/references/build-loop.md)。

## Spec 资源证据

`i2h-spec` 的 `ui_evidence.py` 按源文件和语言保留 `.strings`、`.xcstrings` 与 `.stringsdict` 的键、变体、原始路径和摘要，也记录 TTF/OTF、`UIAppFonts` 和 Swift 主题表达式。骨架索引资源来源，`values.json` 保留字体和完整本地化条目，`design-tokens.json` 保留主题表达式。在 `usage.json` 中看到 `ambiguous_localization_source` 时，按消费该字符串的目标和表选择源码。资源变化纳入 `target_input_sha256`，以便重新生成证据与索引。

## 视觉证据与旧项目升级

使用批准谓词的视觉回执会核对 HAP 内的包名和版本、宿主签名与安装原件，以及截图和截图前后两份原生树摘要。两份树必须满足同一批准谓词并处于同一活动层。严格历史回执缺少截图前原树时需要重采。采集汇总按当前批准的 `pair_id` 校验每项结果，同一轮必须使用一个 HAP 和一个设备。关系匹配使用实际活动模态层。裁切、视口和状态栏诊断继续从完整原树读取。

旧 Plan 可以保留缺项或 `null` 的 `verification_states`。需要运行时 Plan 的新验证必须提供有效列表。旧版 G0 只有在完整复算与原件逐字节一致时才可重用，升级保留原 G0 文件。

macOS 是 CI 默认必跑平台，Windows 和 Linux 可从 `workflow_dispatch` 手动选跑。静态搜索需要 `rg`，CI 使用 UTF-8。[CI 工作流](../.github/workflows/ios-contracts.yml)

## 重新生成

```bash
python3 codex-adapter/scripts/convert.py --dry-run
python3 codex-adapter/scripts/convert.py
python3 codex-adapter/scripts/verify.py --codex-dir codex
```

重新生成需要 PyYAML。查看 `MIGRATION-REPORT.md` 中的自动改写和结构校验，以及 [Codex 与 CC 能力对比](../docs/codex-cc-capabilities.md) 和 [融合记录](../docs/codex-i2h-integration.md)。
