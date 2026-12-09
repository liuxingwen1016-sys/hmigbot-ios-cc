# Codex 迁移任务执行策略

用 `.migbot/bin/i2h run-task --background` 派发已划定边界、需要跨重试累计用量的非交互任务。先按阶段的正式入口核对前置条件、允许修改的文件和验收范围。带入简短任务 prompt、输入路径、验收标准以及恢复条件。命令返回排队回执后，阶段主线程继续其他工作，到相关产物要合并或验收时再读结果。

| Profile | 用法 |
| --- | --- |
| `search` | 查询 source-index 及相关文件、符号、行号和原始证据 |
| `deterministic` | 限定范围的证据整理。编译、哈希、JSON 合并和其他固定操作直接调用正式脚本 |
| `implementation` | 具备明确写入范围和接受标准的常规实现或复检 |
| `complex` | 已定位的跨模块语义、依赖和疑难失败 |
| `expert` | 明确指派的专项只读诊断 |

模型、推理档位与默认预算来自同目录的 `execution-policy.json`。正式派发和线程恢复均显式使用 Codex CLI 的 `openai` 模型供应方。所有配置默认使用只读文件系统沙箱。`implementation` 与 `complex` 可使用 `--sandbox workspace-write` 执行已经授权的修改。`search`、`deterministic` 和 `expert` 使用只读文件系统沙箱。任务的首次写权限是后续运行的上限。工具的服务端权限由 Codex 管理配置与连接器决定。

```sh
.migbot/bin/i2h run-task --background --stage i2h-spec --task-id F003:source-locations \
  --profile search --prompt-file /path/to/task.txt --dry-run
```

用同一个项目根和任务 ID 继续实际运行、复检或换档。需要恢复最近的会话时加 `--resume`。交接时使用 `--status --summary --task-id <id>` 读取短回执。需要诊断时用 `--status` 查看明细。预检只读。每次实际调用已配置的 Codex CLI，stdout 和 stderr 原样保存在该项目的 `.migbot/execution-ledger/`。

每次后台派发由一个本地 Python 守护进程跟踪，账本只在排队、启动和终态更新。守护进程等待子进程退出、到达限时或收到信号，再读取已有的 JSONL 原件。记账与状态查询的模型调用数为零。阶段编排统一带 `--background`，上下文只保留任务 ID 和短回执。到了依赖交接才读一次 `--status --summary`，需要排查故障时读明细。任务仍在运行时，先做其他可推进的工作，到下一次实际依赖交接再查。重试由调用方依据失败回执与剩余额度决定。

累计限额按首次的本地调用次数、用时和 CLI 报告的 input 加 output token 计算。可收紧首次预算。恢复原线程时，账本保留 CLI 原始累计值，并以两份快照的差值扣账。缓存读取是 input 的子项，推理 token 归属 output。未经计量的中断、失败或计数回退均保留未知状态，后续调用会报告阻断。token 额度在终态可观测，单轮可能超过剩余额度，超出后停止后续调用。超时清理本地进程组。内部模型轮次、供应商账单和远端执行状态以各自的上游记录为准。

持续交互的工作留在当前 Codex 会话。使用现有原生代理派发时，角色按其 TOML 选择，权限继承父会话。受限调用经本入口运行，便于把用量和终态归到稳定任务。固定命令仍由阶段脚本执行。连续两次缺少新证据时改诊断方法，返回已有结果、具体阻点和恢复条件。
