# Codex 运行约定

- 先读取当前阶段 skill 的 `SKILL.md`，再执行其脚本和验收步骤。
- `$i2h-init`、`$i2h-run`、`$i2h-build` 和 `$i2h-verify` 是项目入口。Verify 支持 `full`、`behavior` 和 `recheck`。
- 迁移、视觉判图、补判与验收均使用 Codex、项目安装脚本和 DevEco 等本地工具。正式编排使用 Codex CLI 的 OpenAI 路由。
- 子代理使用宿主的 `spawn_agent` 工具，角色定义位于 `.codex/agents/*.toml`。宿主无法选择角色时，读取 TOML 并按其角色协议执行。运行时脚本使用目标项目的 `.migbot/bin/i2h`。
- 阶段标记、恢复检查和 P0/P1/P2 验收契约保持源侧定义。不要以文件存在代替 hash、marker 和报告检查。
