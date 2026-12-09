#!/usr/bin/env python3
"""
Sweep Resources

用途: 扫描代码中的资源引用，转换缺失的 iOS 资源到 HarmonyOS 格式
"""

import argparse
import json
import sys
import re
from pathlib import Path
from typing import Set, Dict, List, Any

_RESOURCE_TOKENS = re.compile(
    r"""(?P<trivia>\s+|//[^\r\n]*|/\*.*?(?:\*/|\Z))"""
    r"""|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`"""
    r"""|[\w$]+|.""",
    re.DOTALL,
)
_RESOURCE_ARGUMENT = re.compile(r"""(['"])app\.(media|color|string)\.(\w+)\1""")


def resource_reference_offsets(source):
    """Collect the offset and literal argument of actual ArkTS resource calls."""
    tokens = [m for m in _RESOURCE_TOKENS.finditer(source) if m.lastgroup != 'trivia']
    for call, opening, argument, closing in zip(tokens, tokens[1:], tokens[2:], tokens[3:]):
        if (call[0], opening[0], closing[0]) == ('$r', '(', ')'):
            match = _RESOURCE_ARGUMENT.fullmatch(argument[0])
            if match:
                yield call.start(), match[2], match[3]


def resource_references(source):
    for _, kind, name in resource_reference_offsets(source):
        yield kind, name


class ResourceSweeper:
    """资源扫描和转换器"""

    def __init__(self, project_root: str, ios_root: str):
        self.project_root = Path(project_root)
        self.ios_root = Path(ios_root)
        self.hmos_resources = self.project_root / 'entry/src/main/resources'

        self.stats = {
            'total_refs': 0,
            'images': {'found': 0, 'converted': 0, 'missing': 0},
            'colors': {'found': 0, 'converted': 0, 'missing': 0},
            'strings': {'found': 0, 'converted': 0, 'missing': 0}
        }

    def sweep(self, target_dir: str = None) -> Dict[str, Any]:
        """扫描资源引用并转换"""
        print("🔍 开始资源扫描...")

        # 1. 扫描所有 .ets 文件，收集资源引用
        refs = self._collect_resource_refs(target_dir)

        # 2. 检查哪些资源已存在
        existing = self._check_existing_resources(refs)

        # 3. 转换缺失的资源
        missing = self._get_missing_resources(refs, existing)
        converted = self._convert_missing_resources(missing)

        # 4. 生成报告
        report = self._generate_report(refs, existing, converted)

        return report

    def _collect_resource_refs(self, target_dir: str = None) -> Dict[str, Set[str]]:
        """收集所有资源引用"""
        print("\n📂 收集资源引用...")

        search_dir = self.project_root / (target_dir or 'entry/src/main/ets')
        refs = {
            'images': set(),
            'colors': set(),
            'strings': set()
        }

        for ets_file in search_dir.rglob('*.ets'):
            try:
                content = ets_file.read_text(encoding='utf-8')

                for res_type, res_name in resource_references(content):
                    if res_type == 'media':
                        refs['images'].add(res_name)
                    elif res_type == 'color':
                        refs['colors'].add(res_name)
                    elif res_type == 'string':
                        refs['strings'].add(res_name)

            except Exception as e:
                print(f"⚠️  读取文件失败: {ets_file}: {e}")

        self.stats['total_refs'] = sum(len(v) for v in refs.values())

        print(f"  - 图片引用: {len(refs['images'])} 个")
        print(f"  - 颜色引用: {len(refs['colors'])} 个")
        print(f"  - 字符串引用: {len(refs['strings'])} 个")
        print(f"  总计: {self.stats['total_refs']} 个")

        return refs

    def _check_existing_resources(self, refs: Dict[str, Set[str]]) -> Dict[str, Set[str]]:
        """检查哪些资源已存在"""
        print("\n✅ 检查已有资源...")

        existing = {
            'images': set(),
            'colors': set(),
            'strings': set()
        }

        # 检查图片
        media_dir = self.hmos_resources / 'base/media'
        if media_dir.exists():
            for img_name in refs['images']:
                # 检查常见图片格式
                for ext in ['.png', '.jpg', '.jpeg', '.svg']:
                    if (media_dir / f"{img_name}{ext}").exists():
                        existing['images'].add(img_name)
                        break

        # 检查颜色
        color_file = self.hmos_resources / 'base/element/color.json'
        if color_file.exists():
            colors = json.loads(color_file.read_text())
            for color_def in colors.get('color', []):
                color_name = color_def.get('name')
                if color_name in refs['colors']:
                    existing['colors'].add(color_name)

        # 检查字符串
        string_file = self.hmos_resources / 'zh_CN/element/string.json'
        if string_file.exists():
            strings = json.loads(string_file.read_text())
            for str_def in strings.get('string', []):
                str_name = str_def.get('name')
                if str_name in refs['strings']:
                    existing['strings'].add(str_name)

        print(f"  - 已有图片: {len(existing['images'])} 个")
        print(f"  - 已有颜色: {len(existing['colors'])} 个")
        print(f"  - 已有字符串: {len(existing['strings'])} 个")

        return existing

    def _get_missing_resources(self, refs: Dict[str, Set[str]],
                               existing: Dict[str, Set[str]]) -> Dict[str, Set[str]]:
        """获取缺失的资源"""
        missing = {
            'images': refs['images'] - existing['images'],
            'colors': refs['colors'] - existing['colors'],
            'strings': refs['strings'] - existing['strings']
        }

        print(f"\n🔍 缺失资源统计:")
        print(f"  - 缺失图片: {len(missing['images'])} 个")
        print(f"  - 缺失颜色: {len(missing['colors'])} 个")
        print(f"  - 缺失字符串: {len(missing['strings'])} 个")

        return missing

    def _convert_missing_resources(self, missing: Dict[str, Set[str]]) -> Dict[str, Any]:
        """转换缺失的资源"""
        print(f"\n🔄 开始转换缺失资源...")

        converted = {
            'images': [],
            'colors': [],
            'strings': [],
            'failed': []
        }

        # 转换图片
        for img_name in missing['images']:
            result = self._convert_image(img_name)
            if result['success']:
                converted['images'].append(result)
                self.stats['images']['converted'] += 1
            else:
                converted['failed'].append(result)
                self.stats['images']['missing'] += 1

        # 转换颜色
        for color_name in missing['colors']:
            result = self._convert_color(color_name)
            if result['success']:
                converted['colors'].append(result)
                self.stats['colors']['converted'] += 1
            else:
                converted['failed'].append(result)
                self.stats['colors']['missing'] += 1

        # 转换字符串
        for str_name in missing['strings']:
            result = self._convert_string(str_name)
            if result['success']:
                converted['strings'].append(result)
                self.stats['strings']['converted'] += 1
            else:
                converted['failed'].append(result)
                self.stats['strings']['missing'] += 1

        print(f"  ✅ 转换成功: {len(converted['images']) + len(converted['colors']) + len(converted['strings'])} 个")
        print(f"  ❌ 转换失败: {len(converted['failed'])} 个")

        return converted

    def _convert_image(self, img_name: str) -> Dict[str, Any]:
        """转换单个图片"""
        # 在 iOS Assets.xcassets 中查找
        assets_dir = self.ios_root / 'Assets.xcassets'

        if not assets_dir.exists():
            return {
                'success': False,
                'type': 'image',
                'name': img_name,
                'reason': 'iOS Assets.xcassets 不存在'
            }

        # 查找图片资源
        image_set = None
        for imageset in assets_dir.rglob(f"{img_name}.imageset"):
            image_set = imageset
            break

        if not image_set:
            # 尝试其他命名方式
            for imageset in assets_dir.rglob("*.imageset"):
                if img_name.lower() in imageset.name.lower():
                    image_set = imageset
                    break

        if not image_set:
            return {
                'success': False,
                'type': 'image',
                'name': img_name,
                'reason': f'在 iOS 项目中未找到'
            }

        # 复制图片到 HarmonyOS
        source_images = list(image_set.glob('*.png')) + list(image_set.glob('*.jpg'))

        if not source_images:
            return {
                'success': False,
                'type': 'image',
                'name': img_name,
                'reason': '未找到实际图片文件'
            }

        # 使用第一个找到的图片（通常是 @1x）
        source_img = source_images[0]
        target_dir = self.hmos_resources / 'base/media'
        target_dir.mkdir(parents=True, exist_ok=True)

        target_path = target_dir / f"{img_name}{source_img.suffix}"

        # 复制文件
        import shutil
        shutil.copy2(source_img, target_path)

        return {
            'success': True,
            'type': 'image',
            'name': img_name,
            'source': str(source_img),
            'target': str(target_path.relative_to(self.project_root))
        }

    def _convert_color(self, color_name: str) -> Dict[str, Any]:
        """Reuse the defined sRGB channels and alpha for each source appearance."""
        from lib.ios_ui_dispatch import atomic_write, json_bytes

        spec = Path(__file__).resolve().parents[2] / 'i2h-spec/scripts'
        if str(spec) not in sys.path:
            sys.path.insert(0, str(spec))
        from ios_color_values import colorset

        result = {'type': 'color', 'name': color_name}
        candidates = [path for path in self.ios_root.rglob(f'{color_name}.colorset/Contents.json')
                      if path.resolve().is_relative_to(self.ios_root.resolve())]
        try:
            if len(candidates) != 1:
                raise ValueError('源码中缺少唯一可复用的颜色定义')
            palette = colorset(candidates[0])
            writes = {}
            for theme, variant in (('light', 'base'), ('dark', 'dark')):
                path = self.hmos_resources / variant / 'element/color.json'
                data = json.loads(path.read_bytes()) if path.is_file() else {'color': []}
                rows = [item for item in data['color'] if item.get('name') == color_name]
                if len(rows) > 1 or (rows and rows[0].get('value', '').upper() != palette[theme]):
                    raise ValueError(f'已有 {theme} 色值与源码冲突')
                if not rows:
                    data['color'].append({'name': color_name, 'value': palette[theme]})
                    writes[path] = json_bytes(data)
            for path, encoded in writes.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, encoded)
            return {**result, 'success': True, 'value': palette['light'], 'appearances': palette}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {**result, 'success': False, 'reason': str(exc)}

    def _convert_string(self, str_name: str) -> Dict[str, Any]:
        """转换单个字符串"""
        # 在 iOS Localizable.strings 中查找
        strings_file = self.ios_root / 'zh-Hans.lproj/Localizable.strings'

        if not strings_file.exists():
            strings_file = self.ios_root / 'Base.lproj/Localizable.strings'

        if not strings_file.exists():
            # 使用占位符
            return self._add_string_to_json(str_name, f"TODO: {str_name}",
                                           reason='iOS 中未找到，使用占位符')

        # 读取 .strings 文件
        try:
            content = strings_file.read_text(encoding='utf-8')

            # 查找字符串定义 "key" = "value";
            pattern = rf'"{str_name}"\s*=\s*"([^"]+)";'
            match = re.search(pattern, content)

            if match:
                value = match.group(1)
                return self._add_string_to_json(str_name, value)
            else:
                return self._add_string_to_json(str_name, f"TODO: {str_name}",
                                               reason='在 Localizable.strings 中未找到')

        except Exception as e:
            return {
                'success': False,
                'type': 'string',
                'name': str_name,
                'reason': f'读取失败: {e}'
            }

    def _add_string_to_json(self, name: str, value: str, reason: str = None) -> Dict[str, Any]:
        """添加字符串到 string.json"""
        string_file = self.hmos_resources / 'zh_CN/element/string.json'
        string_file.parent.mkdir(parents=True, exist_ok=True)

        # 读取或创建 string.json
        if string_file.exists():
            strings = json.loads(string_file.read_text())
        else:
            strings = {'string': []}

        # 添加新字符串
        strings['string'].append({
            'name': name,
            'value': value
        })

        # 写回文件
        string_file.write_text(json.dumps(strings, indent=2, ensure_ascii=False))

        return {
            'success': True,
            'type': 'string',
            'name': name,
            'value': value,
            'reason': reason
        }

    def _generate_report(self, refs: Dict[str, Set[str]],
                        existing: Dict[str, Set[str]],
                        converted: Dict[str, Any]) -> Dict[str, Any]:
        """生成报告"""
        report = {
            'summary': {
                'total_refs': self.stats['total_refs'],
                'images': self.stats['images'],
                'colors': self.stats['colors'],
                'strings': self.stats['strings']
            },
            'converted': converted,
            'status': 'SUCCESS' if not converted['failed'] else 'PARTIAL'
        }

        return report

def main():
    parser = argparse.ArgumentParser(description='扫描并转换缺失的资源')
    parser.add_argument('--project-root', required=True, help='HarmonyOS 项目根目录')
    parser.add_argument('--ios-root', required=True, help='iOS 项目根目录')
    parser.add_argument('--target-dir', help='指定扫描目录（相对于 project-root）')
    parser.add_argument('--output', help='输出报告文件路径')

    args = parser.parse_args()

    print("=" * 60)
    print("🔍 Resource Sweeper")
    print("=" * 60)
    print(f"HarmonyOS Project: {args.project_root}")
    print(f"iOS Project: {args.ios_root}")
    print("=" * 60)

    # 创建 sweeper
    sweeper = ResourceSweeper(args.project_root, args.ios_root)

    # 执行 sweep
    report = sweeper.sweep(args.target_dir)

    # 输出报告
    if args.output:
        output_file = Path(args.output)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        print(f"\n📄 报告已保存: {args.output}")

    # 打印统计
    print("\n" + "=" * 60)
    print("📊 最终统计:")
    print("=" * 60)
    print(f"  图片 - 转换: {report['summary']['images']['converted']}, "
          f"缺失: {report['summary']['images']['missing']}")
    print(f"  颜色 - 转换: {report['summary']['colors']['converted']}, "
          f"缺失: {report['summary']['colors']['missing']}")
    print(f"  字符串 - 转换: {report['summary']['strings']['converted']}, "
          f"缺失: {report['summary']['strings']['missing']}")
    print("=" * 60)

    if report['status'] == 'SUCCESS':
        print("✅ 所有资源已处理")
        return 0
    else:
        print("⚠️  部分资源转换失败")
        return 0  # 不阻断执行


# SVG validation API (kept separate from the legacy resource converter above).
def svg_problems(path):
    import re as _re, xml.etree.ElementTree as _ET
    p=Path(path); text=p.read_text(encoding='utf-8',errors='ignore'); problems=[]
    try: _ET.fromstring(text)
    except Exception as exc: return [f'parse_error:{exc}']
    if _re.search(r'<(?:/?)[A-Za-z_][\w.-]*:',text): problems.append('svg_namespace_prefixed')
    if _re.search(r'@(?:drawable|dimen|color|string)/',text): problems.append('ios_remnant')
    return problems

def _fix_svg(path):
    import re as _re
    text=Path(path).read_text(encoding='utf-8'); text=_re.sub(r'xmlns:ns0=', 'xmlns=', text); text=text.replace('ns0:',''); Path(path).write_text(text,encoding='utf-8')

def main(argv=None):
    parser=argparse.ArgumentParser(); parser.add_argument('--project-root',required=True); parser.add_argument('--ios-root'); parser.add_argument('--output-json'); parser.add_argument('--output'); parser.add_argument('--all-svg',action='store_true'); parser.add_argument('--fix-svg',action='store_true')
    ns=parser.parse_args(argv); root=Path(ns.project_root); media=root/'entry/src/main/resources/base/media'; media.mkdir(parents=True,exist_ok=True)
    refs = {
        name
        for file in (root / 'entry/src/main/ets').rglob('*.ets')
        for kind, name in resource_references(file.read_text(encoding='utf-8', errors='ignore'))
        if kind == 'media'
    }
    invalid = []
    warnings = []
    for p in sorted(media.glob('*.svg')):
        probs=svg_problems(p); referenced=p.stem in refs
        if ns.fix_svg and any(x.startswith('svg_namespace_prefixed') for x in probs): _fix_svg(p); probs=svg_problems(p)
        if probs:
            row={'file':p.relative_to(root).as_posix(),'problems':probs}
            if referenced:
                invalid.append(row)
            elif ns.all_svg:
                # A renderer-level namespace/parse failure is unsafe even when
                # no current page references the asset; unresolved source
                # resource remnants are recorded as an unreferenced warning.
                if any(x.startswith(('svg_namespace_prefixed', 'parse_error')) for x in probs):
                    invalid.append(row)
                else:
                    warnings.append(row)
    report={'invalid_svg':invalid,'svg_warnings_unreferenced':warnings,'status':'FAIL' if invalid else 'PASS'}
    out=ns.output_json or ns.output
    if out:
        out_path = Path(out)
        if not out_path.is_absolute():
            out_path = root / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return 1 if invalid else 0

if __name__ == '__main__': sys.exit(main())
