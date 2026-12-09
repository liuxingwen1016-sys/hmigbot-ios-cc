# 设备验证

依据开始时的用户选择，仅对已选项按 CHECK-3 → CHECK-4 的相对顺序串行执行。两项均选时执行 CHECK-3 → 静默 5 秒 → CHECK-4；只选一项时直接执行该项。两项均未选则不进入本文件的设备流程。CHECK-5 另按 [行为验证](check5-behavior-verify.md) 执行；它不沿用下面 CHECK-3/4 的设备前置短路条件。

每项只读取自身所需输入和 verifier 当前 SKILL.md。未选项不要求设备、源码或报告，其状态为 SKIP（用户未选择）。各已选 verifier 内部必要的准备、测试设计、构建和修复仍按自身契约执行。

---

## CHECK-3 视觉对齐

### 原始测量入口与正式视觉的边界

`check3_runner.py` 仅作本轮原始截图测量。使用 `--project-root`、`--ios-root`、`--output-dir`，可显式传入 `--hos-device`、`--ios-device`、`--ios-device-type simulator|physical`；显式目标需在线，禁止首个设备/HAP推断。调用者按既有项目保护流程准备前台，采集器不安装、启动、导航或重置应用。文件名不是页面到达证明。

每轮独立 check3-run-* 保留原件、退出码和日志；根 `check3-status.json` 机器可读区分 MEASURED/SKIP/DEFERRED/ERROR。任何旧报告、非零子退出、超时或不完整比较不能通过。进程组超时终止，默认300秒，可选1..1800秒。HDC宿主服务可能按SDK机制自启，标记 `host_hdc_service_may_autostart=true`；不允许安装/启动应用或业务状态写入，不停止共享服务。

测量完成时返回 `MEASURED`、`formal_visual_verified=false` 和 `recorded_state_arrival=false`。正式 CHECK-3 从当前批准范围逐态核对原图、原树、前台到达与同一签名包及设备。pHash 和 SSIM 用于诊断。

旧端到端脚本以 SKIP_CHECK3 控制：缺省/0启用，1明确跳过，空串/其它值ERROR。I2H_HOS_DEVICE、I2H_IOS_DEVICE、I2H_IOS_DEVICE_TYPE用于显式选择。CHECK-1/2非PASS或CHECK-3 ERROR时整轮非零；MEASURED/SKIP/DEFERRED的0只声明基础配置范围，不代表完整Verify。

**实现方式**：在 i2h-verify 主对话中执行双端截图对比，不依赖 arkts-visual-verify。

### 前置条件

#### iOS 设备检测

**iOS 模拟器**：
```bash
# 检测运行中的模拟器
xcrun simctl list devices | grep "Booted"

# 获取设备 ID
ios_device=$(xcrun simctl list devices | grep "Booted" | head -1 | sed -E 's/.*\(([^)]+)\).*/\1/')
```

**iOS 真机**（需要 libimobiledevice）：
```bash
# 检测连接的真机
idevice_id -l

# 获取设备 ID
ios_device=$(idevice_id -l | head -1)
```

**工具检测**：
```bash
# 模拟器工具（系统自带）
which xcrun  # /usr/bin/xcrun

# 真机工具（可选，需要安装）
which idevice_id  # /usr/local/bin/idevice_id
which idevicescreenshot
```

#### HarmonyOS 设备检测

```bash
# 检测连接的设备
hdc list targets

# 获取设备 ID
hos_device=$(hdc list targets | grep -v "Empty" | head -1)
```

### 设备可用性判定

| iOS | HarmonyOS | 结果 |
|-----|----------|------|
| ✅ 可用 | ✅ 可用 | 继续执行 |
| ❌ 不可用 | ✅ 可用 | DEFERRED (iOS 设备不可用) |
| ✅ 可用 | ❌ 不可用 | DEFERRED (HarmonyOS 设备不可用) |
| ❌ 不可用 | ❌ 不可用 | DEFERRED (双端设备都不可用) |

**DEFERRED 时的操作**：
1. 将设备诊断写入 `spec/verify/check3/diagnostic-ui-comparison.md`。
2. 说明缺失的设备和恢复条件
3. 退出 CHECK-3，继续其他检查项

### 执行流程

#### Step 1: 准备工作

```bash
# 创建截图目录
mkdir -p spec/verify/screenshots/ios
mkdir -p spec/verify/screenshots/harmonyos
mkdir -p spec/verify/screenshots/comparison

# 读取页面列表
python3 << 'EOF'
import json
from pathlib import Path

pages = []

# 1. 从 ui-manifest.md 提取页面
manifest_path = Path("spec/baseline/ui-manifest.md")
if manifest_path.exists():
    with open(manifest_path) as f:
        content = f.read()
        import re
        pages = re.findall(r'##\s+(\w+View|\w+Page)', content)

# 2. 扩展：纳入 gate-release 放行项
gate_release = Path("spec/gate-release/verify-focus.json")
if gate_release.exists():
    with open(gate_release) as f:
        data = json.load(f)
        for item in data.get("items", []):
            pages.extend(item.get("pages", []))

# 去重
pages = list(set(pages))

# 输出
with open("spec/verify/.page-list.txt", "w") as f:
    f.write("\n".join(pages))

print(f"📋 待验证页面: {len(pages)}")
for page in pages:
    print(f"  - {page}")
EOF
```

#### Step 2: iOS 端按批准状态取证

使用已授权的固定设备、应用和批准的逐状态清单。通过真实用户入口和 UI 导航到达
每个状态，核对状态控件及夹具后再截图，记录源构建、状态、账号/数据条件、入口与
原始截图摘要。没有到达的状态保留 BLOCKED，不能只循环页面名称给同一屏截图换名。
正式参考和隔离参考分别标记；旧包或不匹配样本仅作为历史参考。

#### Step 3: HarmonyOS 端按批准状态取证

仅在场景要求冷启动时停止并重新启动测试应用，然后通过真实 UI 操作到达批准状态。
不得新增隐藏页面参数或测试专用入口来取得通过。固定选择已授权设备、明确的目标包，
不自动安装目录中找到的第一个 HAP。包的安装、设备或范围授权不能由文件发现代替。

使用随包 `uitest_checkpoint.py` 等待并保存实际原生树和截图，再用批准状态的
`target_observation`（包名、原生路由、稳定控件 present/absent）生成与原树摘要绑定的
到达证据。业务语义页面名与原生路由可以不同；同一 RootView 下的不同状态需通过实际
可见控件区分。截图文件名及调用方传入的 page/state 标签都不能单独证明页面到达。
详见 [原生场景与页面状态证据合同](native-scenario-receipts.md)。

未观察到预期状态、外部窗口占焦、取证失败或原始文件摘要变化时保留阻断/失败及真实
诊断，不修改期望值、删除状态或用历史截图补成当前通过。采集可按页复用会话，证据仍
逐状态保存；重复树摘要本身不证明错误，需结合批准断言和实际输入核对。

#### Step 4 计算辅助图像指标

使用 Python 脚本计算相似度（感知哈希算法）：

```python
# scripts/compare_screenshots.py
#!/usr/bin/env python3
"""
iOS vs HarmonyOS 截图相似度对比
"""
import sys
import json
from pathlib import Path

try:
    from PIL import Image
    import imagehash
except ImportError:
    print("错误: 需要安装 PIL 和 imagehash")
    print("运行: pip3 install Pillow imagehash")
    sys.exit(1)

def calculate_similarity(img1_path, img2_path):
    """计算两张图片的相似度（百分比）"""
    try:
        img1 = Image.open(img1_path)
        img2 = Image.open(img2_path)
        
        # 计算感知哈希
        hash1 = imagehash.phash(img1, hash_size=16)
        hash2 = imagehash.phash(img2, hash_size=16)
        
        # 计算汉明距离
        distance = hash1 - hash2
        
        # 转换为相似度百分比（16x16 = 256 位哈希）
        max_distance = 256
        similarity = (max_distance - distance) / max_distance * 100
        
        return {
            "similarity": round(similarity, 2),
            "distance": int(distance),
            "status": "match" if similarity >= 95 else "diff",
            "hash1": str(hash1),
            "hash2": str(hash2)
        }
    except Exception as e:
        return {
            "similarity": 0,
            "distance": 256,
            "status": "error",
            "error": str(e)
        }

def main():
    if len(sys.argv) < 3:
        print("用法: compare_screenshots.py <ios_dir> <hos_dir>")
        sys.exit(1)
    
    ios_dir = Path(sys.argv[1])
    hos_dir = Path(sys.argv[2])
    
    results = []
    
    # 遍历所有 iOS 截图
    for ios_img in sorted(ios_dir.glob("*.png")):
        page_name = ios_img.stem
        hos_img = hos_dir / ios_img.name
        
        if not hos_img.exists():
            results.append({
                "page": page_name,
                "status": "missing_hos",
                "similarity": 0,
                "message": "HarmonyOS 截图缺失"
            })
            continue
        
        # 计算相似度
        result = calculate_similarity(str(ios_img), str(hos_img))
        result["page"] = page_name
        result["ios_path"] = str(ios_img)
        result["hos_path"] = str(hos_img)
        
        results.append(result)
    
    # 输出 JSON 结果
    output = {
        "total": len(results),
        "matched": len([r for r in results if r.get("similarity", 0) >= 95]),
        "avg_similarity": sum(r.get("similarity", 0) for r in results) / len(results) if results else 0,
        "results": results
    }
    
    print(json.dumps(output, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()
```

**执行对比**：
```bash
echo "🔍 计算相似度中..."
python3 scripts/compare_screenshots.py \
    spec/verify/screenshots/ios \
    spec/verify/screenshots/harmonyos \
    > spec/verify/check3/diagnostic-comparison-results.json

echo "✅ 对比完成"
```

#### Step 5: 生成详细报告

```python
# scripts/generate_ui_report.py
#!/usr/bin/env python3
"""生成 UI 对比验证报告"""
import json
from pathlib import Path
from datetime import datetime

def generate_report(results_file, output_file):
    with open(results_file) as f:
        data = json.load(f)
    
    total = data['total']
    matched = data['matched']
    avg_similarity = data['avg_similarity']
    results = data['results']
    
    # 生成 Markdown 报告
    report = f"""# UI 对比验证报告

生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

## 执行状态
✅ 已完成 - 双端自动截图对比

## 总体统计

- 对比页面数: {total}
- 高度匹配 (≥95%): {matched} 页
- 平均相似度: {avg_similarity:.1f}%
- 匹配率: {matched}/{total} ({matched/total*100:.1f}%)

## 分页对比结果

"""
    
    # 按相似度排序
    results.sort(key=lambda x: x.get('similarity', 0), reverse=True)
    
    for result in results:
        page = result['page']
        similarity = result.get('similarity', 0)
        status = result.get('status', 'unknown')
        
        if status == 'missing_hos':
            report += f"""### {page}
❌ **HarmonyOS 截图缺失**

- iOS 截图: 存在
- HarmonyOS 截图: 不存在
- 问题: 页面可能未实现或无法访问

**建议**: 检查页面是否已正确迁移

---

"""
        elif status == 'error':
            report += f"""### {page}
⚠️  **对比出错**

- 错误: {result.get('error', '未知错误')}

---

"""
        else:
            icon = "✅" if similarity >= 95 else "⚠️" if similarity >= 85 else "❌"
            level = "高度匹配" if similarity >= 95 else "良好" if similarity >= 85 else "差异较大"
            
            report += f"""### {page}
{icon} **相似度: {similarity}%** ({level})

- iOS: `{result['ios_path']}`
- HarmonyOS: `{result['hos_path']}`
- 汉明距离: {result.get('distance', 'N/A')}

"""
            if similarity < 95:
                if similarity >= 85:
                    report += """**差异分析**: 轻微差异，可能是字体、间距等细节问题

**建议**: 
- 检查字体大小和间距设置
- 确认颜色值完全一致
- 调整布局细节

"""
                else:
                    report += """**差异分析**: 差异较大，需要重点关注

**建议**:
- 检查页面布局结构是否一致
- 确认所有元素都已正确渲染
- 对比具体差异点并逐项修复

"""
            report += "---\n\n"
    
    # 总体评估
    report += f"""## 总体评估

"""
    if avg_similarity >= 95:
        report += f"""✅ **优秀** - UI 高度一致

平均相似度达到 {avg_similarity:.1f}%，说明 HarmonyOS 版本的 UI 还原度非常高。

**下一步**: 可以继续其他验证项（CHECK-4 单元测试等）
"""
    elif avg_similarity >= 85:
        report += f"""⚠️  **良好** - 有轻微差异

平均相似度 {avg_similarity:.1f}%，整体还原度良好，但存在一些细节差异需要优化。

**建议**:
- 检查字体大小和间距
- 确认颜色值完全一致
- 调整布局细节

**下一步**: 可以选择：
1. 接受当前结果，继续 CHECK-4
2. 优化 UI 差异后重新验证
"""
    else:
        report += f"""❌ **需改进** - 差异较大

平均相似度仅 {avg_similarity:.1f}%，需要重点关注 UI 一致性。

**优先改进页面**:
"""
        for r in results:
            if r.get('similarity', 0) < 85:
                report += f"- **{r['page']}**: {r.get('similarity', 0)}%\n"
        
        report += """
**下一步**: 建议优化 UI 差异后再继续后续验证
"""
    
    # 写入文件
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(report)
    
    return {
        'total': total,
        'matched': matched,
        'avg_similarity': avg_similarity
    }

if __name__ == "__main__":
    stats = generate_report(
        'spec/verify/check3/diagnostic-comparison-results.json',
        'spec/verify/check3/diagnostic-ui-comparison.md'
    )
    print(f"✅ 报告已生成")
    print(f"   总体相似度: {stats['avg_similarity']:.1f}%")
    print(f"   匹配页面: {stats['matched']}/{stats['total']}")
```

### 状态判定

正式 CHECK-3 以 `stage1_acceptance.py --kind visual` 归档的逐态比较为准。Verify 报告绑定当前批准范围和归档的比较摘要。使用 `.migbot/bin/i2h run-pipeline --project-root . --status` 查看 `verification.visual_evidence`、失败配对和双端原件索引。

| 实际结果 | CHECK-3 状态 |
|---|---|
| 全部批准配对已绑定同一签名包与设备，且通过外观、关系及视口重放 | PASS |
| 任一批准配对有已证实的差异 | FAIL，记录原件和原因 |
| 设备不可用或关键原件缺失、无效 | 保持未通过，记录阻塞或未验证原因 |

---

## CHECK-4：单元测试

执行 [Verify 主技能的 CHECK-4](../SKILL.md#check-4单元测试)。iOS 源端使用 Swift/Objective-C 实现、原生测试与源锚点确认行为，目标在授权设备上执行签名 Hypium 测试 HAP。每个运行组保存当前包摘要、设备、独立注册清单及原始日志。按 [统计合同](../../arkts-ut-verifier/references/result-statistics.md) 对账逻辑义务。

CHECK-4 和 CHECK-5 的原生 Hypium 回放均核对日志中唯一的 reporter 状态、耗时和 delegator 退出记录。三项缺失、重复或格式无效时重新采集原生日志。Reporter 的 `-1` 在日志确认有断言失败且 delegator 正常结束时表示已完成的失败运行，各用例按实际终态记录。

### CHECK-4 回执

在执行前从测试注册或 dryRun 保存每组独立注册 ID 数组，并从已批准范围保存 `metrics-input.json` 的逻辑 AC、用例、适用组及经核实的断言质量和接线字段。归档实际运行证据后，写入 `spec/verify/ut/native-ut-checkpoint.json` 并在本次 `verify-report.md` 追加一行 `native-ut-checkpoint-sha256: <清单文件SHA-256>`。

```json
{
  "schema_version": 1,
  "groups": [
    {
      "group_id": "real",
      "run": {"path": "spec/verify/ut/round-1/real/native-results.json", "sha256": "<SHA-256>"},
      "test_hap": {"path": "spec/verify/ut/round-1/entry-test-signed.hap", "sha256": "<SHA-256>"},
      "registered_ids": {"path": "spec/verify/ut/round-1/real/registered-ids.json", "sha256": "<SHA-256>"}
    }
  ],
  "metrics_input": {"path": "spec/verify/ut/round-1/metrics-input.json", "sha256": "<SHA-256>"}
}
```

路径使用项目相对路径，摘要为文件字节的小写 SHA-256。`native-results.json` 包含 `app_hap_sha256`、`test_hap_sha256`、`device`、实际 `exit_code` 及同目录 `hypium.log` 的 `log_sha256`。每组有独立原始日志，主 HAP 和设备与已绑定的 Verify 主机安装回执一致。`metrics_input` 使用 [统计合同](../../arkts-ut-verifier/references/result-statistics.md#确定性计算输入) 的格式，运行组结果从原始日志重新计算。诊断阶段可暂缺 `metrics_input`，原生 RED/ERROR 仍可重放和归档；提交 PASS 需要完整指标及全组 GREEN。

同一个 CHECK-4 清单中的不同组需要可区分的原始运行证据。校验签名包、设备与日志摘要后，发现重复日志摘要会拒绝整份清单并报告涉及的组。不同组可以包含同名用例及相同结果。单独重放其他轮次的清单仍按各自范围处理。

有现行批准的验收 Plan 时，其 Hypium 绑定是完整 CHECK-4 的最小逻辑范围。回放检查指标里的 AC、设计用例与原始日志里的 suite。漏掉任一批准绑定、使用范围外 AC 或实测 suite 不符时报告 `approved_design_scope`。实际 RED 或 ERROR 仍保留 FAIL。

已核验的 RED 或 ERROR 用例可在 `nonpassing_cases[].reporter_message` 中带有 Hypium 终态的首行错误消息。只采集与同一套件、用例和终态明确对应的消息，显示最多 512 个字符。完整文本和未识别格式仍保留在原始日志中。验收状态、计数与质量指标按原有规则计算。

## 设备交接纪律

### 串行执行顺序

已选项按固定顺序串行执行：CHECK-3 → CHECK-4

### 设备释放确认

前一 verifier 真实退出并释放设备后，静默 5 秒，再启动下一项：

```bash
# CHECK-3 执行完成
echo "✅ CHECK-3 视觉对齐完成"
sleep 5

# 确认设备释放
hdc list targets  # 验证设备仍可用

# 启动 CHECK-4
echo "🚀 开始 CHECK-4 单元测试"
```

### 设备占用冲突处理

如果检测到设备被占用：
1. 等待最多 30 秒
2. 仍被占用 → 记录冲突，该项记 PARTIAL
3. 保留已确认的结果，注明设备冲突原因

---

## 实现脚本建议

| 脚本 | 作用 | 优先级 |
|------|------|--------|
| `scripts/ios_device_checker.py` | 检测 iOS 设备（模拟器/真机）| ⭐⭐⭐⭐⭐ |
| `scripts/ios_screenshot.py` | iOS 截图采集 | ⭐⭐⭐⭐⭐ |
| `scripts/harmonyos_screenshot.py` | HarmonyOS 截图采集 | ⭐⭐⭐⭐⭐ |
| `scripts/compare_screenshots.py` | 图像相似度对比 | ⭐⭐⭐⭐⭐ |
| `scripts/generate_ui_report.py` | 生成 UI 对比报告 | ⭐⭐⭐⭐⭐ |

---

**版本**: v1.0  
**创建时间**: 2024-11-03  

