#!/usr/bin/env python3
"""
iOS 静态分析工具

执行通用及 iOS 迁移静态分析检查
"""
import subprocess
import re
import json
import sys
import os
import hashlib
from contextlib import redirect_stdout
from pathlib import Path
from typing import List, Dict, Tuple

import production_scope


# Match quoted literals before reading comment delimiters inside them.
NON_CODE = re.compile(
    r"""//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)|"(?:\\[\s\S]|[^"\\\n])*"|"""
    r"""'(?:\\[\s\S]|[^'\\\n])*'|\x60(?:\\[\s\S]|[^\x60\\])*\x60"""
)

STRING_CODEPOINT_BOUNDARY = re.compile(
    r"\b(?P<function>[A-Za-z_$][\w$]*)\s*\(\s*(?P<value>[A-Za-z_$][\w$]*)\s*:\s*string"
    r"(?:\s*,\s*[A-Za-z_$][\w$]*\s*:\s*number)?\s*\)\s*(?::\s*(?:string|number))?\s*\{"
    r"\s*return\s+(?P<expression>Array\s*\.\s*from\s*\(\s*(?P=value)\s*\)"
    r"\s*\.\s*(?:length\b|slice\s*\(\s*0\s*,[^()]*\)\s*\.\s*join\s*\(\s*\)))"
)

# 检查规则定义
STATIC_CHECKS = [
    # 通用检查（6 项）
    {
        'id': 'COMMON.ANY_TYPE',
        'pattern': r'\bany\b',
        'level': 'ERROR',
        'message': '使用 any 类型，ArkTS 强类型要求不允许',
        'context_check': lambda line: 'any' in line and ':' in line
    },
    {
        'id': 'COMMON.OLD_OHOS_IMPORT',
        'pattern': r'''\bimport\s+(?:[^"'\n]+?\bfrom\s+)?["']@ohos\.''',
        'level': 'WARN',
        'message': '使用旧的 @ohos.* 导入，建议迁移到新 API',
    },
    {
        'id': 'COMMON.SQL_CONCAT',
        'pattern': r'(SELECT|INSERT|UPDATE|DELETE|WHERE).*\+.*["\']',
        'level': 'ERROR',
        'message': 'SQL 拼接，存在 SQL 注入风险',
        'context_check': lambda line: any(kw in line.upper() for kw in ['SELECT', 'INSERT', 'UPDATE', 'DELETE'])
    },
    {
        'id': 'COMMON.AS_ASSERTION',
        'pattern': r'\bas\s+\w+',
        'level': 'WARN',
        'message': '使用 as 类型断言，存在类型安全风险',
        'context_check': lambda line: ' as ' in line
    },
    {
        'id': 'COMMON.EVAL_CALL',
        'pattern': r'\beval\s*\(',
        'level': 'ERROR',
        'message': '使用 eval()，存在动态执行风险',
        'context_check': lambda line: 'eval(' in line
    },
    {
        'id': 'COMMON.ABOUT_TO_APPEAR_ROUTE',
        'pattern': r'aboutToAppear.*pathInfo',
        'level': 'ERROR',
        'message': '在 aboutToAppear 中获取路由参数，生命周期错误',
        'context_check': lambda line: 'aboutToAppear' in line or 'pathInfo' in line
    },

    # iOS 特有检查（10 项）
    {
        'id': 'IOS.FORCE_UNWRAP',
        'pattern': r'\w+!\.',
        'level': 'WARN',
        'message': '使用强制解包 !，可能导致运行时崩溃',
        'context_check': lambda line: '!.' in line or '!' in line
    },
    {
        'id': 'IOS.ESCAPING_CLOSURE',
        'pattern': r'@escaping',
        'level': 'WARN',
        'message': 'Swift 闭包逃逸标记，ArkTS 不需要',
        'context_check': lambda line: '@escaping' in line
    },
    {
        'id': 'IOS.WEAK_UNOWNED',
        'pattern': r'\b(weak|unowned)\b',
        'level': 'WARN',
        'message': 'Swift 内存管理关键字，ArkTS 自动管理',
        'context_check': lambda line: 'weak' in line or 'unowned' in line
    },
    {
        'id': 'IOS.OBJC_INTEROP',
        'pattern': r'@objc',
        'level': 'WARN',
        'message': 'Swift/OC 互操作标记，迁移遗留',
        'context_check': lambda line: '@objc' in line
    },
    {
        'id': 'IOS.AVAILABLE_CHECK',
        'pattern': r'(#available|@available)',
        'level': 'WARN',
        'message': 'iOS 版本检查，HarmonyOS 不适用',
        'context_check': lambda line: 'available' in line
    },
    {
        'id': 'IOS.DISPATCH_QUEUE',
        'pattern': r'DispatchQueue',
        'level': 'ERROR',
        'message': 'GCD 调度队列，必须改为 TaskPool/Worker',
        'context_check': lambda line: 'DispatchQueue' in line
    },
    {
        'id': 'IOS.NOTIFICATION_CENTER',
        'pattern': r'NotificationCenter',
        'level': 'WARN',
        'message': 'iOS 通知中心，需要改为 Emitter',
        'context_check': lambda line: 'NotificationCenter' in line
    },
    {
        'id': 'IOS.USER_DEFAULTS',
        'pattern': r'UserDefaults',
        'level': 'ERROR',
        'message': 'iOS 本地存储，必须改为 Preferences',
        'context_check': lambda line: 'UserDefaults' in line
    },
    {
        'id': 'IOS.UI_FRAMEWORK',
        'pattern': r'import\s+(UIKit|SwiftUI)',
        'level': 'ERROR',
        'message': 'iOS UI 框架，迁移未完成',
        'context_check': lambda line: 'import' in line and ('UIKit' in line or 'SwiftUI' in line)
    },
    {
        'id': 'IOS.SWIFT_STRING_BOUNDARY',
        'pattern': r'Array\s*\.\s*from\b',
        'multiline_pattern': STRING_CODEPOINT_BOUNDARY,
        'level': 'WARN',
        'message': '字符串辅助函数按 Unicode 码点计数或截断；若迁移自 Swift String.count / prefix，请核对字素簇边界',
    }
]


EXCLUDED_DIRS = frozenset({
    'oh_modules', 'node_modules', 'build', '.hvigor', '.git', '.svn',
    '.agents', '.codex', '.claude', '.migbot', '.pytest_cache', '__pycache__',  # codex-keep: exclude tool inputs from both hosts
})


class InputFailure(Exception):
    def __init__(self, code, message, path=None):
        super().__init__(message)
        self.code, self.path = code, path


class IOSStaticAnalyzer:
    """iOS 静态分析器"""

    def __init__(self, project_root: str, production_scope=None):
        self.project_root = Path(project_root).absolute()
        self.production_scope_path = production_scope
        self.production_contract = None
        self._scope_initialized = False
        self.production_scope_active = production_scope is not None
        self._sources: dict[str, tuple[list[str], list[str]]] = {}
        self._texts = {}
        self._snapshot = {}
        self.batch_bytes = 12000
        self.batch_files = 64

    def inventory(self):
        """Enumerate source candidates by documented exclusions, never a build-graph claim."""
        found = {}
        if not self.project_root.is_dir():
            raise InputFailure('ROOT', '项目根不是可读目录', self.project_root)
        standard = self.project_root / production_scope.DEFAULT_SCOPE
        self.production_scope_active = (self.production_scope_path is not None
                                        or standard.exists() or standard.is_symlink())
        try:
            contract = production_scope.resolve(self.project_root, self.production_scope_path)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
            raise InputFailure('PRODUCTION_SCOPE', str(error), self.project_root) from error
        if self._scope_initialized and self.production_contract != contract:
            raise InputFailure('CHANGED', '生产范围或配置在检查期间变化', self.project_root)
        self.production_contract = contract
        self._scope_initialized = True
        roots = ([self.project_root / name for name in contract['source_roots']]
                 if contract else [self.project_root])

        def failed(error):
            raise InputFailure('READ', str(error), error.filename)

        for directory, dirs, names in (entry for source_root in roots
                                      for entry in os.walk(source_root, followlinks=False, onerror=failed)):
            parent = Path(directory)
            keep = []
            for name in sorted(dirs):
                if name in EXCLUDED_DIRS or (parent.name == 'src' and name in {'test', 'ohosTest'}):
                    continue
                path = parent / name
                if path == self.project_root / 'spec/execution/dispatch':
                    continue
                if path.is_symlink():
                    raise InputFailure('SYMLINK', '源码范围包含不支持的链接目录', path)
                keep.append(name)
            dirs[:] = keep
            for name in sorted(names):
                if not name.endswith('.ets'):
                    continue
                path = parent / name
                if path.is_symlink() or not path.is_file():
                    raise InputFailure('SYMLINK', '源码不是普通文件或为符号链接', path)
                try:
                    path.resolve(strict=True).relative_to(self.project_root)
                    stat = path.stat()
                    data = path.read_bytes()
                    data.decode('utf-8')
                except (OSError, UnicodeError, ValueError) as error:
                    raise InputFailure('READ', str(error), path) from error
                signature = (hashlib.sha256(data).hexdigest(), stat.st_dev,
                             stat.st_ino, stat.st_size, stat.st_mtime_ns)
                if str(path) in found and found[str(path)] != signature:
                    raise InputFailure('CHANGED', '重叠生产范围中的源码发生变化', path)
                found[str(path)] = signature
        return found

    def prepare_sources(self):
        try:
            self.project_root = self.project_root.resolve(strict=True)
        except OSError as error:
            raise InputFailure('ROOT', str(error), self.project_root) from error
        self._snapshot = self.inventory()
        if not self._snapshot:
            raise InputFailure('EMPTY', '未找到可检查的 .ets 源码，不能以零命中通过', self.project_root)
        for path, signature in self._snapshot.items():
            try:
                data = Path(path).read_bytes()
                if hashlib.sha256(data).hexdigest() != signature[0]:
                    raise InputFailure('CHANGED', '源码在建立清单期间变化', path)
                self._texts[path] = data.decode('utf-8')
            except (OSError, UnicodeError) as error:
                raise InputFailure('READ', str(error), path) from error

    def source_lines(self, file_path: str) -> tuple[list[str], list[str]]:
        """Return aligned lines for rule context and executable match starts."""
        if file_path not in self._sources:
            source = self._texts[file_path]
            context = list(source)
            code = list(source)
            for token in NON_CODE.finditer(source):
                start, end = token.span()
                blank = ''.join('\n' if char == '\n' else ' ' for char in token.group())
                code[start:end] = blank
                if token.group().startswith('/'):
                    context[start:end] = blank
            self._sources[file_path] = (
                ''.join(context).split('\n'), ''.join(code).split('\n'),
            )
        return self._sources[file_path]

    def search_pattern(self, pattern: str) -> List[Tuple[str, int, str]]:
        """Search an explicit snapshot with structured paths and fail-closed transport."""
        prefix = ['rg', '--json', '--no-config', '--text', '--no-ignore', '--hidden',
                  '--color', 'never', '-e', pattern, '--']
        batches, batch = [], []
        try:
            used = sum(len(arg.encode('utf-8')) + 1 for arg in prefix)
            overhead = used
            for path in sorted(self._snapshot):
                size = len(path.encode('utf-8')) + 1
                if overhead + size > self.batch_bytes:
                    raise InputFailure('ARGUMENT', '单个源码路径超过扫描参数上限', path)
                if batch and (used + size > self.batch_bytes or len(batch) >= self.batch_files):
                    batches.append(batch)
                    batch, used = [], overhead
                batch.append(path)
                used += size
            if batch:
                batches.append(batch)
            matches = []
            for batch in batches:
                result = subprocess.run(prefix + batch, capture_output=True,
                                        text=True, encoding='utf-8', timeout=30)
                if result.returncode not in (0, 1) or result.stderr:
                    raise InputFailure('SEARCH', f'rg 失败（退出 {result.returncode}）：{result.stderr.strip()}')
                batch_matches, ended, opened, seen = [], False, set(), set()
                for row in result.stdout.splitlines():
                    event = json.loads(row)
                    if not isinstance(event, dict) or ended:
                        raise ValueError('无效或 summary 后仍有 rg 输出')
                    kind, data = event.get('type'), event.get('data')
                    if not isinstance(data, dict):
                        raise ValueError('rg data 不是对象')
                    if kind == 'summary':
                        stats = data.get('stats', {})
                        if (opened or type(stats.get('searches')) is not int
                                or stats['searches'] != len(batch)
                                or type(stats.get('matched_lines')) is not int
                                or stats['matched_lines'] != len(batch_matches)
                                or type(stats.get('matches')) is not int
                                or stats['matches'] < len(batch_matches)):
                            raise ValueError('rg summary 不完整或计数矛盾')
                        ended = True
                        continue
                    if kind not in {'begin', 'end', 'match'}:
                        raise ValueError('未知 rg JSON 事件')
                    path = data.get('path', {}).get('text')
                    if path not in batch:
                        raise ValueError('rg 返回清单外路径')
                    if kind == 'begin':
                        if path in seen:
                            raise ValueError('重复 rg 文件事件')
                        opened.add(path)
                        seen.add(path)
                        continue
                    if path not in opened:
                        raise ValueError('rg 文件事件缺少 begin')
                    if kind == 'end':
                        opened.remove(path)
                        continue
                    line, text = data.get('line_number'), data.get('lines', {}).get('text')
                    lines = self._texts[path].split('\n')
                    if (type(line) is not int or not 1 <= line <= len(lines)
                            or not isinstance(text, str)
                            or text.removesuffix('\n') != lines[line - 1]
                            or re.search(pattern, text) is None):
                        raise ValueError('rg 匹配行与冻结源码不一致')
                    batch_matches.append((path, line, text))
                if not ended or bool(batch_matches) != (result.returncode == 0):
                    raise ValueError('rg 输出截断或退出码与匹配不一致')
                matches.extend(batch_matches)
            return matches
        except (OSError, UnicodeError, subprocess.SubprocessError, ValueError, TypeError, AttributeError) as error:
            raise InputFailure('SEARCH', f'无法完成搜索：{error}') from error

    def verify_match(self, check: Dict, file_path: str, line_num: int) -> bool:
        contexts, executable = self.source_lines(file_path)
        context = contexts[line_num - 1]
        code = executable[line_num - 1]
        # For example, SQL rules need literal text but must start in code.
        if not any(code[match.start()].strip() for match in re.finditer(check['pattern'], context)):
            return False
        return 'context_check' not in check or check['context_check'](context)

    def analyze_check(self, check: Dict) -> List[Dict]:
        """执行单个检查"""
        matches = self.search_pattern(check['pattern'])
        if pattern := check.get('multiline_pattern'):
            findings = []
            for path in sorted({path for path, _, _ in matches}):
                raw, executable = self.source_lines(path)
                code = '\n'.join(executable)
                for match in pattern.finditer(code):
                    line = code.count('\n', 0, match.start('expression')) + 1
                    findings.append({'rule_id': check['id'], 'file': path, 'line': line,
                                     'level': check['level'], 'message': check['message'],
                                     'snippet': raw[line - 1].strip(), 'symbol': match['function']})
            return findings
        findings = []

        for file_path, line_num, content in matches:
            # 验证匹配
            if not self.verify_match(check, file_path, line_num):
                continue

            # 记录违规
            findings.append({
                'rule_id': check['id'],
                'file': file_path,
                'line': line_num,
                'level': check['level'],
                'message': check['message'],
                'snippet': content.strip()
            })

        return findings

    def analyze_all(self) -> Dict:
        """执行所有检查"""
        self._sources.clear()
        self._texts.clear()
        self._snapshot.clear()
        self.production_contract = None
        self._scope_initialized = False
        results = {
            'project_root': str(self.project_root),
            'total_checks': len(STATIC_CHECKS),
            'checks': [{k: check[k] for k in ('id', 'level', 'pattern', 'message')}
                       for check in STATIC_CHECKS],
            'findings': [],
            'status': 'BLOCKED',
            'input_error_count': 0,
            'summary': {
                'error_count': 0,
                'warn_count': 0,
                'total_violations': 0
            }
        }
        for row in results['checks']:
            row['rule_id'] = row.pop('id')
            row.update(status='NOT_RUN', violations=None)

        print(f"🔍 开始静态分析: {self.project_root}")
        print(f"   检查规则: {len(STATIC_CHECKS)} 项")
        print()

        try:
            self.prepare_sources()
            results['project_root'] = str(self.project_root)
            for check, row in zip(STATIC_CHECKS, results['checks']):
                print(f"   检查: {check['id']}...", end=' ')
                findings = self.analyze_check(check)
                row.update(status='COMPLETE', violations=len(findings))
                results['findings'].extend(findings)
                print(f"❌ {len(findings)} 个违规" if findings else '✅ 通过')
            if self.inventory() != self._snapshot:
                raise InputFailure('CHANGED', '源码集合或字节在检查期间变化，结果不能通过')
        except InputFailure as error:
            results['input_error_count'] += 1
            results['findings'].append({
                'origin': 'input', 'rule_id': 'INPUT.' + error.code,
                'file': str(error.path or self.project_root), 'line': 0,
                'level': 'ERROR', 'message': str(error), 'snippet': '',
            })
            print(f'❌ 输入或扫描失败：{error}', file=sys.stderr)
        results['source_scope'] = {
            'basis': 'project_source_candidates_by_reserved_directory_exclusions',
            'build_graph_verified': False,
            'excluded_directory_names': sorted(EXCLUDED_DIRS),
            'excluded_test_paths': ['*/src/ohosTest', '*/src/test'],
            'excluded_project_paths': ['spec/execution/dispatch'],
            'symlink_policy': 'reject_unexcluded_source_links',
            'files': [{'path': path, 'sha256': value[0]} for path, value in sorted(self._snapshot.items())],
            'file_count': len(self._snapshot),
            'status': 'BLOCKED' if results['input_error_count'] else 'COMPLETE',
        }
        if self.production_contract is not None or self.production_scope_active:
            results['source_scope'].update(
                basis=production_scope.BASIS, production_scope=self.production_contract,
                inventory_sha256=production_scope.digest(results['source_scope']['files']))

        # 统计
        results['summary']['total_violations'] = len(results['findings'])
        results['summary']['error_count'] = len([f for f in results['findings'] if f['level'] == 'ERROR'])
        results['summary']['warn_count'] = len([f for f in results['findings'] if f['level'] == 'WARN'])
        results['summary']['input_error_count'] = results['input_error_count']
        results['status'] = ('BLOCKED' if results['input_error_count'] else
                             'FAIL' if results['summary']['error_count'] else 'PASS')

        return results

    def print_summary(self, results: Dict):
        """打印分析摘要"""
        print("\n" + "=" * 60)
        print("静态分析结果")
        print("=" * 60)

        summary = results['summary']
        print(f"\n📊 总体统计:")
        print(f"  检查规则:   {results['total_checks']} 项")
        print(f"  总违规数:   {summary['total_violations']} 个")
        print(f"  ERROR:      {summary['error_count']} 个")
        print(f"  WARN:       {summary['warn_count']} 个")

        # 按级别分组
        errors = [f for f in results['findings'] if f['level'] == 'ERROR']
        warns = [f for f in results['findings'] if f['level'] == 'WARN']

        # ERROR 详情
        if errors:
            print(f"\n❌ ERROR 详情 ({len(errors)} 个):")
            for i, finding in enumerate(errors[:10], 1):  # 只显示前 10 个
                print(f"\n  {i}. {finding['rule_id']}")
                print(f"     文件: {finding['file']}:{finding['line']}")
                print(f"     问题: {finding['message']}")
                print(f"     代码: {finding['snippet']}")

            if len(errors) > 10:
                print(f"\n  ... 还有 {len(errors) - 10} 个 ERROR")

        # WARN 摘要
        if warns:
            print(f"\n⚠️  WARN 摘要 ({len(warns)} 个):")
            # 按规则分组
            warn_by_rule = {}
            for warn in warns:
                rule_id = warn['rule_id']
                if rule_id not in warn_by_rule:
                    warn_by_rule[rule_id] = []
                warn_by_rule[rule_id].append(warn)

            for rule_id, rule_warns in warn_by_rule.items():
                print(f"  - {rule_id}: {len(rule_warns)} 个")
                # 显示第一个示例
                first = rule_warns[0]
                print(f"    示例: {first['file']}:{first['line']}")

        # 判定
        print("\n" + "=" * 60)
        if results['status'] == 'BLOCKED':
            print('❌ CHECK-1 判定: BLOCKED（输入或执行不完整）')
        elif summary['error_count'] == 0:
            print("✅ CHECK-1 判定: PASS (ERROR 为 0)")
        else:
            print(f"❌ CHECK-1 判定: FAIL (有 {summary['error_count']} 个 ERROR)")
        print("=" * 60)


def main():
    """主函数"""
    import argparse

    parser = argparse.ArgumentParser(description='iOS 静态分析工具')
    parser.add_argument('project_root', help='项目根目录')
    parser.add_argument('--json', action='store_true', help='输出 JSON 格式')
    parser.add_argument('--output', '-o', help='输出文件路径')
    parser.add_argument('--verbose', '-v', action='store_true', help='详细输出')
    parser.add_argument('--production-scope', help='project-relative production scope contract; default: active .migbot/verify-production-scope.json')

    args = parser.parse_args()

    # 执行分析
    analyzer = IOSStaticAnalyzer(args.project_root, production_scope=args.production_scope)
    if args.json:
        with redirect_stdout(sys.stderr):
            results = analyzer.analyze_all()
    else:
        results = analyzer.analyze_all()

    # 输出结果
    try:
        if args.output and analyzer.production_contract is not None:
            checked = {str(analyzer.project_root / row['path'])
                       for row in analyzer.production_contract['config_inputs']}
            checked.update(analyzer._snapshot)
            if str(Path(args.output).resolve()) in checked:
                raise OSError('report output must not replace a checked production input')
        if args.json:
            output = json.dumps(results, indent=2, ensure_ascii=False)
            if args.output:
                Path(args.output).write_text(output + '\n', encoding='utf-8')
                print(f"结果已保存到: {args.output}", file=sys.stderr)
            print(output)
        else:
            analyzer.print_summary(results)
        if args.output and not args.json:
            # 生成文本报告
            with open(args.output, 'w', encoding='utf-8') as f:
                f.write("# 静态分析报告\n\n")
                f.write(f"项目: {results['project_root']}\n\n")
                f.write(f"## 总体统计\n\n")
                f.write(f"- 检查规则: {results['total_checks']} 项\n")
                f.write(f"- 总违规数: {results['summary']['total_violations']} 个\n")
                f.write(f"- ERROR: {results['summary']['error_count']} 个\n")
                f.write(f"- WARN: {results['summary']['warn_count']} 个\n")
                f.write(f"- 状态: {results['status']}\n\n")

                for finding in results['findings']:
                    f.write(f"## {finding['level']}: {finding['rule_id']}\n\n")
                    f.write(f"- 文件: {finding['file']}:{finding['line']}\n")
                    f.write(f"- 问题: {finding['message']}\n")
                    f.write(f"- 代码: `{finding['snippet']}`\n\n")

            print(f"✅ 报告已保存到: {args.output}")
    except (OSError, UnicodeError) as error:
        print(f'报告写入失败：{error}', file=sys.stderr)
        if args.json:
            results['status'] = 'BLOCKED'
            results['input_error_count'] += 1
            results['findings'].append({'origin': 'input', 'rule_id': 'INPUT.OUTPUT',
                'file': str(args.output), 'line': 0, 'level': 'ERROR',
                'message': str(error), 'snippet': ''})
            results['summary']['error_count'] += 1
            results['summary']['total_violations'] += 1
            results['summary']['input_error_count'] = results['input_error_count']
            print(json.dumps(results, indent=2, ensure_ascii=False))
        sys.exit(2)

    # 返回状态码
    sys.exit(2 if results['status'] == 'BLOCKED' else
             0 if results['status'] == 'PASS' else 1)


if __name__ == '__main__':
    main()
