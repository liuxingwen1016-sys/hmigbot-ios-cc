# i2h-verify 快速入门指南

**目标**: 5 分钟内开始验证你的 iOS→HarmonyOS 迁移项目

---

## 🚀 快速开始

### 前置条件

```bash
# 1. 安装依赖
brew install ripgrep libimobiledevice  # macOS
pip3 install Pillow imagehash          # Python 包

# 2. 验证安装
which rg xcrun hdc
python3 -c "import PIL, imagehash; print('OK')"
```

### 基本用法

```bash
# 进入项目目录
cd /path/to/hmigbot-ios/migbot/skills/i2h-verify

# 设置路径变量
export IOS_ROOT="/path/to/your/ios/project"
export HOS_ROOT="/path/to/your/harmonyos/project"
```

---

## ✅ CHECK-1: 静态分析（2分钟）

**一键执行**:

```bash
python3 scripts/ios_static_analyzer.py "$HOS_ROOT"
```

**查看结果**:
- 终端输出：ERROR 和 WARN 统计
- JSON 结果：`-o result.json`

**快速修复**:
- ERROR 必须修复
- WARN 建议修复

---

## ✅ CHECK-2: App 身份校验（1分钟）

**一键执行**:

```bash
# 1. 解析 iOS 配置
python3 scripts/ios_config_parser.py "$IOS_ROOT" --json > ios_config.json

# 2. 检查关键项
cat ios_config.json | jq '.info_plist | {bundle_id, display_name, version}'
```

**手动验证**:
对比 HarmonyOS `AppScope/app.json5`:
- bundleName 不是 `com.example.*`
- vendor 不是 `example`
- 版本号一致

---

## ✅ CHECK-3: 视觉对齐（5-10分钟）

**前提**:
- iOS 模拟器或真机正在运行
- HarmonyOS 设备已连接

**一键执行**:

```bash
python3 scripts/check3_runner.py \
    --ios-root "$IOS_ROOT" \
    --project-root "$HOS_ROOT" \
    --output-dir spec/verify
```

**查看结果**:

```bash
# 查看报告
cat spec/verify/ui-comparison.md

# 查看截图
open spec/verify/screenshots/ios/
open spec/verify/screenshots/harmonyos/
```

**快速诊断**:
- 原始相似度不论分数：仅测量，不代表正式视觉 PASS
- 平均相似度 85-95%: ⚠️ 轻微差异
- 平均相似度 <85%：测量差异线索，不能单独判功能失败

---

## ⚡ 最小可用示例

**只验证静态分析**（最快）:

```bash
cd /path/to/hmigbot-ios/migbot/skills/i2h-verify

# 静态分析
python3 scripts/ios_static_analyzer.py --json \
    /path/to/harmonyos/project \
    -o check1_result.json

# 查看结果
cat check1_result.json | jq '.summary'
```

**完整验证**（包含截图对比）:

```bash
# 1. 检测设备
python3 scripts/ios_device_checker.py

# 2. 执行完整 CHECK-3
python3 scripts/check3_runner.py \
    --ios-root /path/to/ios \
    --project-root /path/to/harmonyos \
    --verbose

# 3. 查看报告
cat spec/verify/ui-comparison.md
```

---

## 🎯 真实项目试点步骤

### Step 1: 准备（1分钟）

```bash
# 克隆或进入项目
cd ~/Codes/ios2harmony/hmigbot-ios

# 设置路径
export IOS_ROOT="你的iOS项目路径"
export HOS_ROOT="你的HarmonyOS项目路径"

# 验证路径
ls "$IOS_ROOT/Info.plist"
ls "$HOS_ROOT/AppScope/app.json5"
```

### Step 2: 快速检查（3分钟）

```bash
cd migbot/skills/i2h-verify

# 1. 静态分析
echo "🔍 执行静态分析..."
python3 scripts/ios_static_analyzer.py --json "$HOS_ROOT" -o /tmp/check1.json

# 2. 查看 ERROR 数量
ERROR_COUNT=$(cat /tmp/check1.json | jq '.summary.error_count')
echo "ERROR 数量: $ERROR_COUNT"

if [ "$ERROR_COUNT" -eq 0 ]; then
    echo "✅ CHECK-1 通过"
else
    echo "❌ CHECK-1 失败，需要修复 $ERROR_COUNT 个 ERROR"
    cat /tmp/check1.json | jq '.findings[] | select(.level=="ERROR")'
fi
```

### Step 3: 配置检查（1分钟）

```bash
# 解析 iOS 配置
python3 scripts/ios_config_parser.py "$IOS_ROOT" --json > /tmp/ios_config.json

# 显示关键信息
echo "iOS 配置:"
cat /tmp/ios_config.json | jq '.info_plist | {bundle_id, display_name, version}'

echo ""
echo "HarmonyOS 配置:"
cat "$HOS_ROOT/AppScope/app.json5" | grep -E "(bundleName|vendor|versionName)" | head -3
```

### Step 4: 视觉验证（可选，10分钟）

```bash
# 检测设备
python3 scripts/ios_device_checker.py

# 如果有设备，执行截图对比
python3 scripts/check3_runner.py \
    --ios-root "$IOS_ROOT" \
    --project-root "$HOS_ROOT" \
    --verbose

# 查看结果
cat spec/verify/ui-comparison.md
```

---

## 📊 快速基础配置诊断

直接使用已交付入口，避免复制另一份会漂移的身份判断：

```bash
SKIP_CHECK3=1 bash scripts/e2e_verify.sh "$IOS_ROOT" "$HOS_ROOT"
```

摘要在 `spec/verify/verify-summary.md`；CHECK-1 使用本次结构化静态结果，CHECK-2 核对来源与鸿蒙基础配置。缺少目标配置不会通过，模板身份会失败。该入口的成功只覆盖摘要中声明的基础配置范围，不证明签名、设备安装身份或完整 Verify。

多 target、未解析的 Xcode 变量、Spec 预期名称和图标集选择参数见 [静态分析与身份合同](references/static-and-identity.md)。不要以 ios_config_parser.py 只读来源的结果替代目标检查。

---

## 🔧 故障排除

### 问题 1: rg 命令未找到

```bash
brew install ripgrep
```

### 问题 2: PIL/imagehash 未安装

```bash
pip3 install Pillow imagehash
```

### 问题 3: iOS 设备未检测到

```bash
# 模拟器
xcrun simctl list devices | grep Booted

# 真机
brew install libimobiledevice
idevice_id -l
```

### 问题 4: HarmonyOS 设备未检测到

```bash
hdc list targets

# 如果是 Empty，检查：
# 1. 设备是否连接
# 2. hdc 是否在 PATH 中
```

---

## 📝 输出文件位置

```
spec/verify/
├── check1_result.json              # CHECK-1 结果
├── ios_config.json                 # iOS 配置
├── ui-comparison.md                # CHECK-3 报告
└── screenshots/
    ├── ios/                        # iOS 截图
    ├── harmonyos/                  # HarmonyOS 截图
    └── comparison/
        └── comparison-results.json # 对比结果
```

---

## ⚡ 一键验证（最快方式）

```bash
# 设置一次
export IOS_ROOT="/path/to/ios"
export HOS_ROOT="/path/to/harmonyos"

# 每次验证
cd /path/to/hmigbot-ios/migbot/skills/i2h-verify && \
python3 scripts/ios_static_analyzer.py "$HOS_ROOT" && \
echo "✅ 验证完成"
```

---

**版本**: v1.0  
**更新时间**: 2024-11-04  
**适用于**: i2h-verify Phase 1-4


### 原始测量入口与正式视觉的边界

`check3_runner.py` 仅作本轮原始截图测量。使用 `--project-root`、`--ios-root`、`--output-dir`，可显式传入 `--hos-device`、`--ios-device`、`--ios-device-type simulator|physical`；显式目标需在线，禁止首个设备/HAP推断。调用者按既有项目保护流程准备前台，采集器不安装、启动、导航或重置应用。文件名不是页面到达证明。

每轮独立 check3-run-* 保留原件、退出码和日志；根 `check3-status.json` 机器可读区分 MEASURED/SKIP/DEFERRED/ERROR。任何旧报告、非零子退出、超时或不完整比较不能通过。进程组超时终止，默认300秒，可选1..1800秒。HDC宿主服务可能按SDK机制自启，标记 `host_hdc_service_may_autostart=true`；不允许安装/启动应用或业务状态写入，不停止共享服务。

测量完成时返回 `MEASURED`、`formal_visual_verified=false` 和 `recorded_state_arrival=false`。正式 CHECK-3 从当前批准范围逐态核对原图、原树、前台到达与同一签名包及设备。pHash 和 SSIM 用于诊断。

旧端到端脚本以 SKIP_CHECK3 控制：缺省/0启用，1明确跳过，空串/其它值ERROR。I2H_HOS_DEVICE、I2H_IOS_DEVICE、I2H_IOS_DEVICE_TYPE用于显式选择。CHECK-1/2非PASS或CHECK-3 ERROR时整轮非零；MEASURED/SKIP/DEFERRED的0只声明基础配置范围，不代表完整Verify。
