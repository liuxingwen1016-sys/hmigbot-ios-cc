# iOS 采集与静态分析并行

在已经确认 iOS 源、指定模拟器和采集状态后，由可访问 CoreSimulator 的宿主启动作业。每个作业使用单独的输出目录和临时 DerivedData。批量采集器在指定模拟器安装本次构建的应用，将安装日志写入 `simctl-install.log`，随后由 XCTest 执行真实导航、控件锚点和前台截图握手。

诊断或补采前使用 `ios_runtime_capture_plan.py --output-manifest-only`，将状态回执留在本次输出目录。正式采集交接沿用项目内原文件。补采需要进入批准范围时，按逐状态导入合同提交本次输出清单。

直接调用 `ios_runtime_capture_plan.py` 采集夹具时，先在同一组参数末尾追加
`--validate-only`。这一步校验计划及合批参数、源工程与测试文件、状态输出路径，
在启动设备或准备夹具之前返回 JSON。取得 `status=validated` 后，去掉该参数执行采集。
模拟器在线、构建与实际到态由采集阶段检查。

```bash
python3 .agents/skills/i2h-spec/scripts/ios_capture_job.py start \
  --reuse-existing \
  --job source-baseline --plan spec/.i2h/ios-runtime-capture-plan.json \
  --source-root ../demo-ios --xcode-project DemoApp.xcodeproj --scheme DemoApp \
  --device-id "$IOS_SIMULATOR_UDID" --bundle-id com.example.demoapp \
  --configuration-id DemoApp.Debug.uitesting --scenario-id demoapp-smoke \
  --xctest-target DemoAppUITests --xctest-test-source Tests/UITests/DemoAppUITests.swift
```

作业启动后继续处理不依赖源端截图的静态提取与分析。独立工作保持原写入范围，不改已冻结的采集计划或作业输出。需要运行时树时用同一作业名等待并发布。
断点恢复时，使用同样的 `start --reuse-existing` 参数。冻结计划、源路径和字节摘要、设备和采集器摘要
一致时返回原启动回执或已有终态。再用 `join` 观察活动状态、读取结果或发布。
输入变化时用新的作业名安排已批准的采集。原有作业没有启动或终态回执时，返回诊断，保留其现场。
新作业在采集开始和正式交接时复核 Swift、XCTest 与其余源文件字节。旧回执可沿用原有
`join` 入口查看；它的历史输入范围以原回执为准。

```bash
python3 .agents/skills/i2h-spec/scripts/ios_capture_job.py join \
  --job source-baseline --publish
```

退出码 124 表示本次观察到期，保留原作业继续等待。受限调用方无法查看宿主进程时，状态为 `AWAITING_RECEIPT`。退出码 2 时读取 `worker.log` 和结果，保留阻断状态。完整与部分完成的正式作业均通过摘要校验后发布原始清单到规范交接路径。部分完成仍返回 2。Execute 复核冻结作业回执及全部状态，仅使用已采齐的状态，原样保留每个受阻项。后续补采使用不同作业和正式补充清单。判图仍需签名目标包、实际到达和原图证据，按原有门禁进入。

原作业有 `partial` 终态时，可从原计划生成仅包含受阻状态的补采计划。命令复核终态、输入摘要、两份计划、清单状态、状态顺序和当前 iOS 源指纹。原作业已标记采集成功的状态仍以 Execute 对原始证据的复核结果为准。

```bash
python3 .agents/skills/i2h-spec/scripts/ios_capture_job.py retry-plan \
  --job source-baseline --out spec/execution/ios-capture-retry.json
```

省略 `--out` 可将计划 JSON 输出到标准输出。指定 `--out` 时使用项目内的新文件。补采状态保留原计划的导航、启动与取证参数。解决阻断原因后复用原 `start` 参数，将 `--job` 改成新作业名，将 `--plan` 改成补采计划。新作业运行 `join` 查看结果，保留原作业的正式发布清单。从新作业的 `states/capture-plan-manifest.json` 获取补充清单，交由 Execute 的 `--supplemental-capture-manifest` 入口验证和导入。

两个派生工程确认同一只读 iOS 源、同一模拟器与采集配置，并使用相同的批准采集计划时，可以显式复用原作业的完整源证据。先在新工程确认 `.migbot/config.json` 的 iOS 源绑定，并准备当前工程内的采集计划。

```bash
python3 .agents/skills/i2h-spec/scripts/ios_capture_job.py adopt \
  --previous-project-root /absolute/path/to/previous-project \
  --job source-baseline --plan spec/.i2h/ios-runtime-capture-plan.json \
  --configuration Debug --xctest-target DemoAppUITests \
  --xctest-test-source Tests/UITests/DemoAppUITests.swift --dry-run
```

`REUSE_VERIFIED` 表示原终态、源指纹、设备与构建配置、逐态导航和提取参数、原图、控件树及前台凭证均通过检查。各状态指定自己的提取命令时，未使用的计划级回退命令可随项目路径变化。去掉 `--dry-run` 会完整复制所需文件并原子发布交接，已有不同内容的交接继续保留。同一原作业及计划重试时复核已复制的文件。清单的 `capture_origin` 保留原采集时间及凭证摘要，并标记 `fresh_recapture: false`。目标包、目标设备运行和判图仍以本轮 Verify 证据验收。部分采集、源或夹具变化时继续使用原采集或补采入口。

重试复用或导入 Execute 前，复用目录必须只包含当前每个状态的证据文件，路径须保留为项目内的普通文件。直接采集发布与复用共用项目交接锁，已有复用交接时保留其原文件。另行采集的结果可用 `--output-manifest-only` 写入独立目录。

对加载中等瞬时状态，可在采集计划的对应状态设置 `"capture_mode": "xctest_app"`，并提供实际导航和至少一个状态锚点。批量探针在应用前台采图和取树，随后复查锚点，主机核对回执绑定的两份文件摘要。锚点消失或摘要不匹配时保留阻断。稳定状态可沿用 Simulator 全屏抓图。应用级取证用于应用内状态，系统 UI 仍使用原设备取证流程。

对于点按后等待业务异步结果的状态，在该状态的 `navigation` 内添加 `anchor_wait_seconds`，范围大于 0 且最多 8 秒。锚点同时满足时立即继续采图和取树，采图后仍复查原锚点。瞬时状态省略该字段以沿用立即检查。可对开关等锚点额外声明字符串 `value`，例如 `"0"` 表示关闭。应用锚点超时保留缺口，系统权限弹窗由操作者处理。

依赖持久化存储的状态可在同一批次指定 `"launch_mode": "standard"`。探针按原应用方式启动，既有状态省略时沿用 `--uitesting`。如显式指定，主机校验前台回执的启动模式与计划一致，并将该模式写入状态清单。普通启动的运行输入由实际应用夹具提供，状态仍需满足批准的原生锚点。
