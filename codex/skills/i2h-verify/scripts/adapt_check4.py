#!/usr/bin/env python3
"""
CHECK-4 参数适配脚本

提供 iOS 源测试文件统计和兼容参数元数据。
"""
import json
from pathlib import Path
from typing import Dict


LEGACY_GENERATOR_DISABLED = (
    "旧版 CHECK-4 脚本生成已停用。请按 i2h-verify 的 CHECK-4 指引，"
    "使用已安装的 Python 工具和签名 Hypium 测试 HAP。"
)


class Check4Adapter:
    """CHECK-4 参数适配器"""

    def __init__(self, ios_root: str, harmonyos_root: str):
        self.ios_root = Path(ios_root)
        self.harmonyos_root = Path(harmonyos_root)

    def adapt_params(self, mode: str = 'verify_fix') -> Dict:
        """
        适配参数为 arkts-ut-verifier 格式

        Args:
            mode: 验证模式 (verify_fix / verify_only)

        Returns:
            适配后的参数字典
        """
        params = {
            # iOS 源码路径（映射到 android_source_root）
            'ios_source_root': str(self.ios_root),
            'android_source_root': str(self.ios_root),  # 兼容旧参数名

            # HarmonyOS 工程路径
            'harmonyos_root': str(self.harmonyos_root),
            'arkts_root': str(self.harmonyos_root),  # 兼容旧参数名

            # 模式
            'mode': mode,

            # 跳过 Android Oracle 采集
            'skip_oracle': True,

            # 测试框架
            'test_framework': 'xctest',

            # 输出目录
            'out': str(self.harmonyos_root / 'spec/verify/ut'),

            # 环境变量设置
            'env': {
                'UT_ANDROID_ORACLE': 'off',
                'IOS_MODE': 'true'
            }
        }

        return params

    def generate_call_script(self, mode: str = 'verify_fix', output_file: str = None) -> str:
        """Reject calls to the retired shell generator before any output is written."""
        raise ValueError(LEGACY_GENERATOR_DISABLED)

    def check_ios_tests(self) -> Dict:
        """
        检查 iOS 测试文件

        Returns:
            测试文件信息
        """
        test_info = {
            'unit_tests': [],
            'ui_tests': [],
            'total': 0
        }

        # 查找单元测试
        for test_dir in self.ios_root.rglob('*Tests'):
            if test_dir.is_dir() and 'UI' not in test_dir.name:
                test_files = list(test_dir.glob('*.swift'))
                test_info['unit_tests'].extend([str(f) for f in test_files])

        # 查找 UI 测试
        for test_dir in self.ios_root.rglob('*UITests'):
            if test_dir.is_dir():
                test_files = list(test_dir.glob('*.swift'))
                test_info['ui_tests'].extend([str(f) for f in test_files])

        test_info['total'] = len(test_info['unit_tests']) + len(test_info['ui_tests'])

        return test_info

    def generate_summary(self) -> str:
        """生成适配摘要"""
        params = self.adapt_params()
        test_info = self.check_ios_tests()

        summary = f"""# CHECK-4 参数适配摘要

## iOS 项目信息

- **iOS 源码路径**: {params['ios_source_root']}
- **测试文件总数**: {test_info['total']}
  - 单元测试: {len(test_info['unit_tests'])}
  - UI 测试: {len(test_info['ui_tests'])}

## HarmonyOS 项目信息

- **工程路径**: {params['harmonyos_root']}
- **输出目录**: {params['out']}

## 适配配置

- **测试框架**: XCTest
- **验证模式**: {params['mode']}
- **跳过 Oracle**: {params['skip_oracle']}

## CHECK-4 执行入口

本摘要只报告 iOS 源测试和兼容元数据。XCTest 提供源端证据，HarmonyOS 目标使用签名 Hypium 测试 HAP。

在已安装技能目录的 arkts-ut-verifier/scripts 中使用 Python 命令：

1. 使用 feature_inputs.py --project-root <根目录> 和 ac_inputs.py --feature-file <主规格> --feature-id <ID> 生成测试输入。
2. 使用 generation_inventory.py --feature-inputs <清单> --registered-ids <ID数组> 核对生成记录和实际注册清单。
3. 用签名 HAP 在选定设备实跑后，使用 hypium_results.py parse --log <原始日志> --expected-ids <ID数组> 解析结果，再用 hypium_results.py metrics --input <指标输入> 统计结果。
4. 使用 i2h-plan/scripts/acceptance_plan.py evaluate-hypium --draft <AC绑定> --run <回执> --signed-hap <应用HAP> --signed-test-hap <测试HAP> --device <ID> 复核现有证据。

旧 --generate-script 入口退出 2。完整执行条件见 i2h-verify 的 CHECK-4 指引。

## 状态判定

根据 `spec/verify/ut/ut-report.md` 判定：

- **PASS**: 全范围实际 GREEN，无未验证设计点
- **FAIL**: 有实际 RED、ERROR 或最终 FAIL
- **PARTIAL**: CONVERGED、缺证据或尚未复测

---

**生成时间**: {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
"""

        return summary


def main():
    """主函数"""
    import argparse

    parser = argparse.ArgumentParser(description='CHECK-4 参数适配脚本')
    parser.add_argument('ios_root', help='iOS 项目根目录')
    parser.add_argument('harmonyos_root', help='HarmonyOS 项目根目录')
    parser.add_argument('--mode', default='verify_fix',
                       choices=['verify_fix', 'verify_only'],
                       help='验证模式 (默认: verify_fix)')
    parser.add_argument('--generate-script', metavar='FILE',
                       help='已停用的旧参数，指定后退出 2')
    parser.add_argument('--check-tests', action='store_true',
                       help='检查 iOS 测试文件')
    parser.add_argument('--summary', action='store_true',
                       help='生成适配摘要')
    parser.add_argument('--json', action='store_true',
                       help='JSON 格式输出')

    args = parser.parse_args()
    if args.generate_script is not None:
        parser.error(LEGACY_GENERATOR_DISABLED)

    adapter = Check4Adapter(args.ios_root, args.harmonyos_root)

    if args.check_tests:
        test_info = adapter.check_ios_tests()
        if args.json:
            print(json.dumps(test_info, indent=2, ensure_ascii=False))
        else:
            print(f"iOS 测试文件统计:")
            print(f"  单元测试: {len(test_info['unit_tests'])}")
            print(f"  UI 测试: {len(test_info['ui_tests'])}")
            print(f"  总计: {test_info['total']}")

    elif args.summary:
        summary = adapter.generate_summary()
        print(summary)

    else:
        # 默认：输出适配参数
        params = adapter.adapt_params(args.mode)
        if args.json:
            print(json.dumps(params, indent=2, ensure_ascii=False))
        else:
            print("CHECK-4 适配参数:")
            for key, value in params.items():
                if key != 'env':
                    print(f"  {key}: {value}")
            print("\n环境变量:")
            for key, value in params.get('env', {}).items():
                print(f"  {key}={value}")


if __name__ == '__main__':
    main()
