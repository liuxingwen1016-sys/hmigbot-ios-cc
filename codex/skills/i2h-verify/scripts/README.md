# i2h-verify Scripts

i2h-verify 的辅助脚本工具集

---

## 📋 脚本清单

| 脚本 | 功能 | 优先级 |
|------|------|--------|
| ios_device_checker.py | iOS 设备检测 | ⭐⭐⭐⭐⭐ |
| ios_config_parser.py | iOS 配置解析 | ⭐⭐⭐⭐⭐ |
| ios_static_analyzer.py | iOS 静态分析 | ⭐⭐⭐⭐⭐ |
| compare_screenshots.py | 截图相似度对比 | ⭐⭐⭐⭐⭐ |
| generate_ui_report.py | UI 对比报告生成 | ⭐⭐⭐⭐⭐ |
| uitest_action.py | 原生前台/可见控件定位与严格布尔读数 | ⭐⭐⭐⭐ |
| uitest_checkpoint.py | 捕获已就绪 checkpoint 并写出到达回执 | ⭐⭐⭐⭐⭐ |
| uitest_scenario.py | 原生场景逐步骤证据记录（native-scenario-v2） | ⭐⭐⭐⭐⭐ |
| repair_triage.py | report-only 修复分诊与复查范围 | ⭐⭐⭐ |
| adapt_check4.py | XCTest 源文件统计与兼容参数元数据 | |

原生 UITest 运行与分诊脚本的回执合同、夹具语义和场景步骤约定见
[native-scenario-receipts.md](../references/native-scenario-receipts.md)。

---

## 🚀 使用方法

### 1. ios_device_checker.py

**功能**: 检测 iOS 模拟器和真机设备

**用法**:
```bash
# 检测所有设备（默认输出）
python3 ios_device_checker.py

# JSON 输出
python3 ios_device_checker.py --json

# 静默模式（只输出 UDID）
python3 ios_device_checker.py --quiet

# 指定设备类型
python3 ios_device_checker.py --type simulator
python3 ios_device_checker.py --type physical
```

**依赖**:
- xcrun (macOS 自带，用于模拟器)
- libimobiledevice (可选，用于真机)
  ```bash
  brew install libimobiledevice
  ```

---

### 2. ios_config_parser.py

**功能**: 解析 iOS Info.plist 和 Assets.xcassets

**用法**:
```bash
# 解析所有配置
python3 ios_config_parser.py /path/to/ios/project

# 只解析 Info.plist
python3 ios_config_parser.py /path/to/ios/project --plist-only

# 只解析 AppIcon
python3 ios_config_parser.py /path/to/ios/project --icon-only

# JSON 输出
python3 ios_config_parser.py /path/to/ios/project --json
```

**依赖**:
- Python 标准库 (plistlib, json)
- 支持 XML 和 Binary plist 格式

---

### 3. ios_static_analyzer.py

**功能**: 执行 15 项静态分析检查

**用法**:
```bash
# 分析项目
python3 ios_static_analyzer.py /path/to/harmonyos/project

# JSON 输出
python3 ios_static_analyzer.py /path/to/harmonyos/project --json

# 保存结果
python3 ios_static_analyzer.py --json /path/to/harmonyos/project -o result.json

# 详细输出
python3 ios_static_analyzer.py /path/to/harmonyos/project -v
```

**检查规则**:
- 6 项通用检查（any 类型、SQL 拼接、eval 等）
- 9 项 iOS 特有检查（强制解包、DispatchQueue、UserDefaults 等）

**依赖**:
- ripgrep (rg)
  ```bash
  brew install ripgrep
  ```

---

### 4. compare_screenshots.py

**功能**: 对比 iOS 和 HarmonyOS 截图相似度

**用法**:
```bash
# 对比截图
python3 compare_screenshots.py ios_screenshots/ harmonyos_screenshots/

# JSON 输出
python3 compare_screenshots.py ios_screenshots/ harmonyos_screenshots/ --json

# 保存结果
python3 compare_screenshots.py ios_screenshots/ harmonyos_screenshots/ -o result.json

# 自定义哈希大小
python3 compare_screenshots.py ios_screenshots/ harmonyos_screenshots/ --hash-size 32

# 使用证据绑定的应用内容区域，同时保留全屏指标
python3 compare_screenshots.py ios_screenshots/ harmonyos_screenshots/ \
  --regions-manifest content-regions.json --json -o comparison_results.json
```

**算法**:
- 感知哈希 (Perceptual Hash)
- 汉明距离计算
- 相似度阈值：≥95% 高度匹配，≥85% 良好，<85% 差异较大
- `--regions-manifest` 使用 `i2h-visual-regions/1` 清单为每页指定 iOS/Harmony
  的应用内容矩形，并校验两张截图的 SHA-256。输出同时保留 `avg_similarity`
  全屏原始指标和 `content_avg_similarity` 应用内容指标。清单缺页、矩形越界或
  截图哈希不一致时 content gate 失败，不能用裁剪结果掩盖全屏差异。

清单最小形态如下。矩形坐标使用各自截图的像素坐标，系统栏矩形只作为报告元数据，
不会从原始全屏指标中删除。

```json
{
  "schema": "i2h-visual-regions/1",
  "pages": {
    "Home": {
      "source_content_rect": [0, 120, 1206, 2380],
      "target_content_rect": [0, 96, 1280, 2520],
      "source_system_chrome_rects": [[0, 0, 1206, 120]],
      "target_system_chrome_rects": [[0, 0, 1280, 96]],
      "evidence": {
        "source_screenshot_sha256": "...",
        "target_screenshot_sha256": "..."
      }
    }
  }
}
```

**依赖**:
- Pillow
- imagehash
  ```bash
  pip3 install Pillow imagehash
  ```

---

### 5. generate_ui_report.py

**功能**: 根据对比结果生成详细的 Markdown 报告

**用法**:
```bash
# 生成报告
python3 generate_ui_report.py comparison_results.json ui_comparison.md

# 打印报告到控制台
python3 generate_ui_report.py comparison_results.json ui_comparison.md --print
```

**输出**:
- 总体统计
- 分页对比结果
- 差异分析
- 修复建议
- CHECK-3 判定

---

### 6. 原生 UITest 脚本（uitest_scenario.py / uitest_action.py / uitest_checkpoint.py）

**功能**: 逐步骤记录原生场景证据、核对前台与可见控件、在场景边界暂停/续跑

**用法**:
```python
from uitest_scenario import ScenarioRecorder, project_layout

# 记录：fixture 先于场景，step 只用本次 run 内的绝对路径
recorder = ScenarioRecorder(run_dir, context, approved_cases)
recorder.fixture("save_record", ready=True)
with recorder.case("save_record"):
    recorder.step("record-visible", path, checkpoint="saved-list-row")

# 场景边界暂停/续跑：fixture_ready 必须是重新观察后的真实布尔值
checkpoint = recorder.pause(fixture_ready=True)
resumed = ScenarioRecorder.resume(run_dir, context, checkpoint, fixture_ready=True)

# 投影：默认绝对输入只显示 basename，普通相对输入保留；run_root 输出 run 相对名
projected = project_layout(tree_path, bundle="com.example.test", watched_ids=("savedRecord",))
in_run = project_layout(tree_path, bundle="com.example.test", run_root=run_dir)
```

**说明**:
- `step` 的 `layout` 必须是本次 run 内的绝对路径；相对路径会被拒绝，避免按调用方 cwd 静默解析成别的文件。
- `project_layout` 的 `raw_path` 不写宿主绝对路径：绝对输入取 basename，普通相对输入按原样保留；传 `run_root` 时按 run 目录解析并输出 run 相对名。SHA-256 与原件由宿主保留和复算，原件不变。
- `pause` 保留完整 `planned_cases` 分母、逐场景 fixture 与全部步骤证据，只追加边界标记；`resume` 只列出本次剩余场景，并按原合同携带 `resume_from` 和运行上下文摘要（如 `visual_scope_sha256`）。
- `uitest_action` 只从本安装的 sibling `skills/i2h-plan/scripts` 解析共享合同 `native_scenario_evidence`；找不到时明确 `ImportError`，不搜索其他工程或父目录，也不复用别处缓存的同名模块。
- 前台判定、投影合同与分段边界细节见 [native-scenario-receipts.md](../references/native-scenario-receipts.md)。

**注意**: 这些脚本的离线回归不接触任何设备。工具测试通过只说明路径解析、投影和回执结构正确，不等于在应用与设备上完成 Verify；真机结论仍以本轮签名包、设备和原始布局证据为准。

---

## 🔄 完整工作流

### CHECK-1: 静态分析

```bash
# 执行静态分析
python3 ios_static_analyzer.py --json /path/to/harmonyos/project -o check1_result.json

# 查看结果
cat check1_result.json | jq '.summary'
```

### CHECK-2: App 身份校验

```bash
# 解析 iOS 配置
python3 ios_config_parser.py /path/to/ios/project --json > ios_config.json

# 对比 HarmonyOS 配置（在主程序中实现）
```

### CHECK-3: 视觉对比

```bash
# 1. 检测设备
python3 ios_device_checker.py

# 2. 截图（使用 Shell 脚本）
# iOS: xcrun simctl io <device> screenshot <file>
# HarmonyOS: hdc shell snapshot_display -f <path>

# 3. 对比截图
python3 compare_screenshots.py \
    spec/verify/screenshots/ios \
    spec/verify/screenshots/harmonyos \
    -o comparison_results.json

# 4. 生成报告
python3 generate_ui_report.py \
    comparison_results.json \
    spec/verify/ui_comparison.md
```

---

## 📦 依赖安装

### macOS

```bash
# 安装 Homebrew 工具
brew install ripgrep libimobiledevice

# 安装 Python 包
pip3 install Pillow imagehash
```

### 验证安装

```bash
# 检查 rg
which rg

# 检查 xcrun
which xcrun

# 检查 idevice (可选)
which idevice_id

# 检查 Python 包
python3 -c "import PIL, imagehash; print('OK')"
```

---

## 🧪 测试

每个脚本都可以独立测试：

```bash
# 测试设备检测
python3 ios_device_checker.py --json

# 测试配置解析（需要 iOS 项目）
python3 ios_config_parser.py /path/to/ios/project

# 测试静态分析（需要 HarmonyOS 项目）
python3 ios_static_analyzer.py /path/to/harmonyos/project

# 测试截图对比（需要截图目录）
python3 compare_screenshots.py test_ios/ test_harmonyos/
```

---

## 📝 返回状态码

退出码按各命令的合同解释。`0` 仅表示本次命令完成了其声明的工作。以实际报告记录发现、失败或未验证项。参数解析错误通常返回 `2`。

`adapt_check4.py` 提供 `--check-tests`、`--summary` 和兼容参数输出。显式指定旧 `--generate-script` 时返回 `2`，已有文件予以保留。HarmonyOS 测试执行和原始 Hypium 结果复核见 [CHECK-4](../SKILL.md#check-4单元测试)。

可用于脚本自动化：

```bash
if python3 ios_static_analyzer.py /path/to/project; then
    echo "静态分析通过"
else
    echo "静态分析失败"
fi
```

---

## 🔍 调试

使用 `-v` 或 `--verbose` 选项获取详细输出：

```bash
python3 ios_static_analyzer.py /path/to/project -v
```

使用 `--json` 选项输出机器可读格式：

```bash
python3 ios_device_checker.py --json | jq .
```

---

## 📚 参考文档

- [static-and-identity.md](../references/static-and-identity.md) - CHECK-1/2 规则
- [device-verification.md](../references/device-verification.md) - CHECK-3 实现
- [ios-specific-checks.md](../references/ios-specific-checks.md) - iOS 特有检查
- [native-scenario-receipts.md](../references/native-scenario-receipts.md) - 原生场景、夹具与到达证据

---

**版本**: v1.0  
**创建时间**: 2024-11-04  

## 影响分诊

`scripts/repair_triage.py` 读取现有验证 findings 和可选计划，输出 report-only 的 P0/P1/P2 修复优先级及受影响复查范围。未知所有权会扩大到 full_ui，结果不会修改原始验收状态。

`--findings` 可直接接收 CHECK-3 的逐态视觉比较报告或 CHECK-5 的 `behavior-summary.json`。用 `--plan` 提供对应的视觉范围或验收 Plan 时，工具先核对报告中的文件摘要，再按视觉 pair 的实现单元或行为条款和场景 ID 关联。已通过项不进入修复列表，视觉范围内缺失的 pair 保留为待取证。行为条款缺绑定同样归到证据补齐，其他未确诊结果保留原有状态。输出包含输入摘要，供后续复查确认同一份报告。

正式视觉组装报告使用与验收相同的只读重放。`--plan` 指向项目 `spec` 下的视觉范围时自动找到项目根，也可以显式传 `--project-root`。重放确认同一签名安装上的界面差异后才指派应用侧。比较缺项、重复、结论矛盾或证据摘要变化时保留原 pair，写明待复采原因。仅有导出的报告与范围时，可核对比较清单和子项结论，原始证据由项目内的正式重放复核。

`--findings` 也可直接传 `stage1_acceptance.py --kind visual` 的正式回执或只读评估。`--plan` 与 `--comparison-report` 显式指定的文件优先。省略时，工具读取同目录的 `scope.json`，并依次尝试 `comparison-report.json` 和 `visual-report.json`，选择与回执摘要相符的比较报告。文件以原始字节核对 SHA-256，然后重放并比对当前结果。缺件、摘要不符或回放不一致时退出码为 2。输出路径须独立于三份输入原件及其符号链接和硬链接。每次调用在独立 Python 进程中运行。

已正式重放的失败 pair 在 `comparison_details` 中保留逐比较的结论和原件索引。`visual_issues` 逐项记录已验证的外观或几何差异、可证明的定位缺口、待确认锚点和证据缺项。定位缺口需要已批准活动层中的原生控件、两端唯一同标识及同语义，未决锚点数量本身不能证明产品缺失。外观和定位问题同存时按各项的 `repair_route` 分派。脱离项目的输入只能做范围与结论复核。

`visual_recheck` 汇总同一配对的取证或复算动作，列出触发条件、批准范围、已有安装身份和覆盖分母。相同测量和已批准的单一实现 owner 可以归为同一修复候选。组内保留每条证据和原裁决。换包或换设备后需要当前安装的完整采集。工作清单供准备复测使用，不单独改变任何验收结果。输出可选新文件或已有分诊报告，原件、其他报告、符号链接及硬链接受保护。

CHECK-5 分诊会从报告或 Plan 所在的 `spec` 目录定位工程，也可显式传 `--project-root`。工具校验当前批准 Plan，并复用正式 CHECK-5 入口重放签名包与原生回执。回放一致时，`behavior_replay.status` 为 `REPLAYED`，每条证据缺口包含经摘要确认的原条款和判据。回放缺件或结果不一致时退出码为 2。仅有导出的报告与 Plan 时，输出明确标记为 `DETACHED`，可查阅报告记载的缺口。
