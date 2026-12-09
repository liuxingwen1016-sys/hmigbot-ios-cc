#!/bin/bash
#
# i2h-verify 端到端验证脚本
#
# 用法: bash e2e_verify.sh <ios-root> <harmonyos-root>

set -e

# ============================================================================
# 配置
# ============================================================================

IOS_ROOT="${1}"
HOS_ROOT="${2}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUTPUT_DIR="spec/verify"
VERBOSE="${VERBOSE:-0}"

# 颜色
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# ============================================================================
# 辅助函数
# ============================================================================

log() {
    echo "[$(date '+%H:%M:%S')] $*"
}

success() {
    printf '\033[0;32m✅ %s\033[0m\n' "$*"
}

error() {
    printf '\033[0;31m❌ %s\033[0m\n' "$*" >&2
}

warn() {
    printf '\033[1;33m⚠️  %s\033[0m\n' "$*"
}

section() {
    echo ""
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo "$*"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
}

# ============================================================================
# 参数验证
# ============================================================================

if [ -z "$IOS_ROOT" ] || [ -z "$HOS_ROOT" ]; then
    cat << EOF
用法: $0 <ios-root> <harmonyos-root>

端到端验证脚本，执行 CHECK-1, CHECK-2, CHECK-3（可选）

示例:
    $0 ~/Projects/MyiOSApp ~/Projects/MyHarmonyOSApp

环境变量:
    VERBOSE=1    详细输出
    SKIP_CHECK3=1  跳过 CHECK-3（设备验证）

EOF
    exit 1
fi

# 验证路径存在
if [ ! -d "$IOS_ROOT" ]; then
    error "iOS 项目路径不存在: $IOS_ROOT"
    exit 1
fi

if [ ! -d "$HOS_ROOT" ]; then
    error "HarmonyOS 项目路径不存在: $HOS_ROOT"
    exit 1
fi

# ============================================================================
# 环境检查
# ============================================================================

section "🔍 环境检查"

# 检查必需工具
TOOLS_OK=true

if ! command -v rg &> /dev/null; then
    error "ripgrep (rg) 未安装"
    warn "  安装: brew install ripgrep"
    TOOLS_OK=false
fi

if ! command -v python3 &> /dev/null; then
    error "Python 3 未安装"
    TOOLS_OK=false
fi

# 检查 Python 依赖
if ! python3 -c "import PIL, imagehash" 2>/dev/null; then
    warn "Python 依赖未安装 (Pillow, imagehash)"
    warn "  安装: pip3 install Pillow imagehash"
    warn "  CHECK-3 将无法执行"
fi

if [ "$TOOLS_OK" = false ]; then
    error "环境检查失败，请安装缺失的工具"
    exit 1
fi

success "环境检查通过"

# ============================================================================
# CHECK-1: 静态分析
# ============================================================================

section "📊 CHECK-1: 静态分析"

log "执行 16 项静态检查..."
log "扫描目录: $HOS_ROOT"
CHECK1_RESULT="$OUTPUT_DIR/check1_result.json"
CHECK1_STATUS="ERROR"
ERROR_COUNT=0
WARN_COUNT=0
if CHECK1_LINE=$(python3 "$SCRIPT_DIR/check1_runner.py" --project-root "$HOS_ROOT" \
    --output-dir "$OUTPUT_DIR" --shell-summary); then
    CHECK1_EXIT=0
else
    CHECK1_EXIT=$?
fi
read -r CHECK1_STATUS ERROR_COUNT WARN_COUNT <<< "$CHECK1_LINE"
case "$CHECK1_EXIT:$CHECK1_STATUS" in
    0:PASS) success "CHECK-1: PASS" ;;
    1:FAIL) error "CHECK-1: FAIL" ;;
    *) CHECK1_STATUS="ERROR"; error "CHECK-1: 执行或报告校验失败，见 $OUTPUT_DIR/check1-run-*/invocation.json" ;;
esac
log "   ERROR: ${ERROR_COUNT:-未知}, WARN: ${WARN_COUNT:-未知}"

# ============================================================================
# CHECK-2: App 身份校验
# ============================================================================

section "📄 CHECK-2: App 身份校验"

log "核对 iOS 来源与鸿蒙目标的基础身份配置..."
CHECK2_RESULT="$OUTPUT_DIR/check2_result.json"
IOS_CONFIG="$CHECK2_RESULT"
CHECK2_ARGS=()
[ -z "${I2H_SOURCE_PLIST:-}" ] || CHECK2_ARGS+=(--source-plist "$I2H_SOURCE_PLIST")
[ -z "${I2H_SOURCE_BUNDLE_ID:-}" ] || CHECK2_ARGS+=(--source-bundle-id "$I2H_SOURCE_BUNDLE_ID")
[ -z "${I2H_SOURCE_VERSION:-}" ] || CHECK2_ARGS+=(--source-version "$I2H_SOURCE_VERSION")
[ -z "${I2H_SOURCE_BUILD:-}" ] || CHECK2_ARGS+=(--source-build "$I2H_SOURCE_BUILD")
[ -z "${I2H_SOURCE_ICON_SET:-}" ] || CHECK2_ARGS+=(--source-icon-set "$I2H_SOURCE_ICON_SET")
[ -z "${I2H_ENTRY_MODULE:-}" ] || CHECK2_ARGS+=(--module-root "$I2H_ENTRY_MODULE")
[ -z "${I2H_EXPECTED_APP_NAME:-}" ] || CHECK2_ARGS+=(--expected-app-name "$I2H_EXPECTED_APP_NAME")
if CHECK2_LINE=$(python3 "$SCRIPT_DIR/check2_identity.py" --ios-root "$IOS_ROOT" \
    --project-root "$HOS_ROOT" --output "$CHECK2_RESULT" --shell-summary "${CHECK2_ARGS[@]}"); then
    CHECK2_EXIT=0
else
    CHECK2_EXIT=$?
fi
read -r CHECK2_STATUS CHECK2_ERRORS CHECK2_GAPS BUNDLE_ID SOURCE_BUNDLE_ID <<< "$CHECK2_LINE"
case "$CHECK2_EXIT:$CHECK2_STATUS" in
    0:PASS) success "CHECK-2: PASS（来源及基础配置；未验证签名包和设备身份）" ;;
    1:FAIL) error "CHECK-2: FAIL" ;;
    2:PARTIAL) warn "CHECK-2: PARTIAL（必要输入缺失或无法读取）" ;;
    *) CHECK2_STATUS="PARTIAL"; warn "CHECK-2: 调用未完成，不能通过" ;;
esac
BUNDLE_ID="${BUNDLE_ID:--}"
SOURCE_BUNDLE_ID="${SOURCE_BUNDLE_ID:--}"
log "   报告: $CHECK2_RESULT"

# ============================================================================
# CHECK-3: 视觉对齐（可选）
# ============================================================================

CHECK3_ARGS=()
[ -z "${I2H_HOS_DEVICE:-}" ] || CHECK3_ARGS+=(--hos-device "$I2H_HOS_DEVICE")
[ -z "${I2H_IOS_DEVICE:-}" ] || CHECK3_ARGS+=(--ios-device "$I2H_IOS_DEVICE")
[ -z "${I2H_IOS_DEVICE_TYPE:-}" ] || CHECK3_ARGS+=(--ios-device-type "$I2H_IOS_DEVICE_TYPE")
if CHECK3_LINE=$(python3 "$SCRIPT_DIR/check3_runner.py" --project-root "$HOS_ROOT" \
    --ios-root "$IOS_ROOT" --output-dir "$OUTPUT_DIR" --skip-check3 "${SKIP_CHECK3-0}" \
    --shell-summary "${CHECK3_ARGS[@]}"); then
    CHECK3_EXIT=0
else
    CHECK3_EXIT=$?
fi
read -r CHECK3_STATUS AVG_SIMILARITY <<< "$CHECK3_LINE"
case "$CHECK3_EXIT:$CHECK3_STATUS" in
    0:MEASURED) log "CHECK-3: MEASURED（仅图像测量，未验证状态到达或正式视觉）" ;;
    0:SKIP|0:DEFERRED) warn "CHECK-3: ${CHECK3_STATUS}（未完成视觉验收）" ;;
    *) CHECK3_STATUS="ERROR"; error "CHECK-3: ERROR（不能消费旧报告或推定通过）" ;;
esac
log "本轮机器可读状态: $OUTPUT_DIR/check3-status.json"

# ============================================================================
# 生成最终报告
# ============================================================================

section "📝 生成验证报告"

REPORT_FILE="$OUTPUT_DIR/verify-summary.md"

cat > "$REPORT_FILE" << EOF
# i2h-verify 基础配置预检摘要

**生成时间**: $(date '+%Y-%m-%d %H:%M:%S')
**iOS 项目**: $IOS_ROOT
**HarmonyOS 项目**: $HOS_ROOT

**范围**: 来源与基础配置。未完成同一签名 HAP、设备安装身份回读或完整 Verify；单项视觉检查不能扩展此范围。

---

## 验证结果

| 检查项 | 状态 | 说明 |
|--------|------|------|
| CHECK-1 静态分析 | $CHECK1_STATUS | ERROR: $ERROR_COUNT, WARN: $WARN_COUNT |
| CHECK-2 App 身份 | $CHECK2_STATUS | Bundle ID: $BUNDLE_ID |
| CHECK-3 视觉对齐 | $CHECK3_STATUS | ${AVG_SIMILARITY:--}% |

---

## 详细结果

### CHECK-1: 静态分析

- **结果文件**: $CHECK1_RESULT
- **ERROR 数量**: $ERROR_COUNT
- **WARN 数量**: $WARN_COUNT

### CHECK-2: App 身份校验

- **身份配置报告**: $CHECK2_RESULT
- **目标 Bundle ID**: $BUNDLE_ID
- **来源 Bundle ID**: $SOURCE_BUNDLE_ID
- **范围**: 来源与基础配置；签名包与设备身份未验证

### CHECK-3: 视觉对齐

EOF

if [ "$CHECK3_STATUS" != "MEASURED" ]; then
    echo "- **状态**: $CHECK3_STATUS" >> "$REPORT_FILE"
else
    echo "- **本轮状态及原件路径**: $OUTPUT_DIR/check3-status.json" >> "$REPORT_FILE"
    echo "- **范围**: MEASUREMENT_ONLY，未证明页面到达或正式视觉通过" >> "$REPORT_FILE"
    echo "- **平均相似度**: ${AVG_SIMILARITY}%" >> "$REPORT_FILE"
fi

cat >> "$REPORT_FILE" << EOF

---

## 下一步

EOF

if [ "$CHECK1_STATUS" = "FAIL" ]; then
    cat >> "$REPORT_FILE" << EOF
1. **修复 CHECK-1 的 ERROR 项**
   - 查看详细结果: \`cat $CHECK1_RESULT | jq '.findings[] | select(.level=="ERROR")'\`
   - 根据建议修复代码

EOF
fi

if [ "$CHECK2_STATUS" = "FAIL" ]; then
    cat >> "$REPORT_FILE" << EOF
2. **修复 CHECK-2 的配置问题**
   - 更新 bundleName
   - 更新应用图标

EOF
fi

if [ "$CHECK3_STATUS" = "DEFERRED" ]; then
    cat >> "$REPORT_FILE" << EOF
3. **准备设备后重新执行 CHECK-3**
   - 启动 iOS 设备
   - 连接 HarmonyOS 设备
   - 重新运行: \`bash $(basename "$0") "$IOS_ROOT" "$HOS_ROOT"\`

EOF
fi

cat >> "$REPORT_FILE" << EOF

---

**工具版本**: i2h-verify v1.0
**执行脚本**: $0
EOF

success "报告已生成: $REPORT_FILE"

# ============================================================================
# 总结
# ============================================================================

section "🎊 验证完成"

echo ""
log "验证结果:"
log "  CHECK-1: $CHECK1_STATUS"
log "  CHECK-2: $CHECK2_STATUS"
log "  CHECK-3: $CHECK3_STATUS"
echo ""

if [ "$CHECK1_STATUS" = "PASS" ] && [ "$CHECK2_STATUS" = "PASS" ] && [ "$CHECK3_STATUS" != "ERROR" ]; then
    success "基础配置预检通过（非完整 Verify）"
    log "详细报告: $REPORT_FILE"
    exit 0
else
    warn "验证发现问题，请查看报告"
    log "详细报告: $REPORT_FILE"
    exit 1
fi
