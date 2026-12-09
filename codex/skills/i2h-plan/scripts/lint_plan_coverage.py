#!/usr/bin/env python3
"""
i2h-plan Coverage Linter

检查 i2h-plan 产出的完整性和覆盖率，对应 SKILL.md §7 的 12 项校验。

Usage:
    python3 lint_plan_coverage.py <project_root>

Exit codes:
    0 - 所有校验通过
    1 - 有校验失败（阻断级别）
    2 - 有警告（非阻断）
"""

import sys
import os
import json
import re
from pathlib import Path, PureWindowsPath
from typing import Dict, List, Set, Tuple, Optional
from dataclasses import dataclass, field

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))
from generate_execute_coverage import feature_id_from_slice, feature_id_from_spec
from plan_wiring_coverage import check_wiring

_PAGE_ID = re.compile(r"(page_[0-9]{4})(?:_([A-Za-z_]\w*))?")
_PAGE_TOKEN = re.compile(r"\b" + _PAGE_ID.pattern + r"\b")
_VIEW_SYMBOL = re.compile(r"[A-Za-z_]\w*")
_YAML_QUOTED = r'''(?:"(?:[^"\\]|\\.)*"|'(?:[^']|'')*')'''


def _yaml_value(raw: str) -> str:
    """Trim a YAML line comment while preserving quoted content."""
    for match in re.finditer(rf"{_YAML_QUOTED}|(?<!\S)#.*$", raw):
        if match[0].startswith("#"):
            return raw[:match.start()].strip()
    return raw.strip()


def _yaml_scalar(raw: str) -> str:
    value = _yaml_value(raw)
    if value.startswith(('"', "'")):
        if not re.fullmatch(_YAML_QUOTED, value):
            raise ValueError(f"YAML 引号不完整: {value!r}")
        return json.loads(value) if value.startswith('"') else value[1:-1].replace("''", "'")
    return value


def _flow_fields(raw: str) -> list[str]:
    """Split a bracketed inline list or record without splitting quoted paths."""
    fields = []
    start = 0
    for match in re.finditer(rf"{_YAML_QUOTED}|[,\"']", raw):
        if match[0] == ',':
            fields.append(raw[start:match.start()].strip())
            start = match.end()
        elif len(match[0]) == 1:
            raise ValueError("YAML 列表或对象中的引号不完整")
    if last := raw[start:].strip():
        fields.append(last)
    if any(not field for field in fields):
        raise ValueError("YAML 列表或对象包含空条目")
    return fields


def _relative_anchor_path(value: str) -> Path:
    path = Path(value)
    if (not value.strip() or not path.parts or path.is_absolute() or PureWindowsPath(value).drive
            or '..' in path.parts or '\\' in value or '\x00' in value):
        raise ValueError(f"anchor 必须使用根目录内的相对路径: {value!r}")
    return path


@dataclass
class CoverageResult:
    """覆盖率校验结果"""
    name: str
    passed: bool
    actual: int
    total: int
    threshold: float
    blocking: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    evaluated: bool = True

    @property
    def percentage(self) -> float:
        return (self.actual / self.total * 100) if self.total > 0 else 100.0

    @property
    def status_icon(self) -> str:
        if not self.evaluated:
            return "—"
        if self.passed:
            return "✅"
        elif self.blocking:
            return "❌"
        else:
            return "⚠️"


class PlanCoverageLinter:
    """Plan 覆盖率检查器"""

    # 白名单 trigger_condition 格式（正则表达式）
    TRIGGER_WHITELIST = [
        r'^D-\d+ chosen$',  # D-{N} chosen
        r'^.+ 实现 .+$',  # <path> 实现 <symbol>
        r'^.+ SDK 入仓$',  # <业务类别> SDK 入仓
        r'^.+ 上线$',  # <api-endpoint> 上线
        r'^.+ 就绪$',  # <resource-id> 就绪
        r'^Slice \d+ Step (3c|3d)$',  # Slice {N} Step {3c|3d}
        r'^Slice \d+ Step 3a 确认$',  # Slice {N} Step 3a 确认
        r'^.+ 翻译就绪$',  # <locale> 翻译就绪
    ]

    # 黑名单关键词（模糊匹配）
    TRIGGER_BLACKLIST = [
        '等真机', '真机联调', '等设备就绪',
        '等 SDK', 'SDK 接入后', '待 SDK',
        '联调时', '联调后', '联调阶段',
        '上线前', '上线时补',
        '后续', '稍后', '暂时', '先这样', '回头'
    ]

    # iOS 源码锚点 role 类型
    IOS_ANCHOR_ROLES = [
        'view', 'view_controller', 'viewmodel', 'store',
        'service', 'repository', 'manager', 'coordinator',
        'delegate', 'util', 'data_model'
    ]

    def __init__(self, project_root: str):
        self.project_root = Path(project_root)
        self.spec_dir = self.project_root / "spec" / "baseline"
        self.plans_dir = self.spec_dir / "plans"
        self.results: List[CoverageResult] = []
        self.findings: List[Dict] = []

    def run_all_checks(self) -> bool:
        """运行所有校验，返回是否全部通过"""
        self.results.clear()
        self.findings.clear()
        print("🔍 开始 i2h-plan 覆盖率校验...\n")

        # 前置检查：必需文件存在
        if not self._check_required_files():
            return False

        # 1. P0 功能覆盖率
        self._check_p0_feature_coverage()

        # 2. P1 功能覆盖率
        self._check_p1_feature_coverage()

        # 3. UI 页面覆盖率
        manifest_pages = self._check_ui_page_coverage()

        # 4. Placeholder trigger 白名单率
        self._check_placeholder_triggers()

        # 5. Complex Slice anchor 完整率
        self._check_complex_slice_anchors()

        # 6. 对接点归属率
        self._check_integration_points_attribution()

        # Both checks consume the same slice wiring declarations.
        self.results.extend(self.wiring_coverage(manifest_pages))

        # 8. 数据链路层扇出完整率
        self._check_data_chain_coverage()

        # 9. 骨架审计预演（WARN）
        self._check_skeleton_audit()

        # 10. 分层校验（5 项）
        self._check_layered_validation(manifest_pages)

        # 11. 功能分组校验
        self._check_group_validation()

        structural_findings = [row for row in self.findings if not row["code"].startswith("UI.")]
        if structural_findings:
            self.results.append(CoverageResult(
                name="解析结构校验", passed=False, actual=0, total=len(structural_findings),
                threshold=100.0, blocking=True,
                errors=[f"{row['code']}: {row['message']}" for row in structural_findings],
            ))

        # 输出结果
        self._print_results()

        # 判断是否通过
        has_blocking_failure = any(not r.passed and r.blocking for r in self.results)
        has_warning = any(not r.passed and not r.blocking for r in self.results)

        if has_blocking_failure:
            return False
        elif has_warning:
            sys.exit(2)  # 有警告但不阻断
        else:
            return True

    def _check_required_files(self) -> bool:
        """检查必需文件是否存在"""
        required_files = [
            self.spec_dir / "feature-index.md",
            self.spec_dir / "ui-manifest.md",
            self.plans_dir / "ui-plan.md",
            self.plans_dir / "feature-plan.md",
        ]

        missing = [f for f in required_files if not f.exists()]
        if missing:
            print("❌ 缺少必需文件：")
            for f in missing:
                print(f"   - {f.relative_to(self.project_root)}")
            return False
        return True

    def _check_p0_feature_coverage(self):
        """1. P0 功能覆盖率 = 100%"""
        features = self._parse_feature_index()
        p0_features = {fid for fid, data in features.items() if data['priority'] == 'P0'}
        covered = self._get_covered_features()

        p0_covered = p0_features & covered
        missing = p0_features - covered

        result = CoverageResult(
            name="P0 功能覆盖率",
            passed=(len(missing) == 0),
            actual=len(p0_covered),
            total=len(p0_features),
            threshold=100.0,
            blocking=True
        )

        if missing:
            result.errors = [f"缺失 P0 功能: {', '.join(sorted(missing))}"]

        self.results.append(result)

    def _check_p1_feature_coverage(self):
        """2. P1 功能覆盖率 ≥ 80%"""
        features = self._parse_feature_index()
        p1_features = {fid for fid, data in features.items() if data['priority'] == 'P1'}
        covered = self._get_covered_features()

        p1_covered = p1_features & covered
        coverage = len(p1_covered) / len(p1_features) * 100 if p1_features else 100.0

        result = CoverageResult(
            name="P1 功能覆盖率",
            passed=(coverage >= 80.0),
            actual=len(p1_covered),
            total=len(p1_features),
            threshold=80.0,
            blocking=False
        )

        if not result.passed:
            missing = p1_features - covered
            result.warnings = [f"P1 功能覆盖率不足 80%，缺失: {', '.join(sorted(missing))}"]

        self.results.append(result)

    def _check_ui_page_coverage(self) -> Dict[str, Dict]:
        """3. 检查批准范围内所有必需页面；保留旧计划的无歧义编号。"""
        manifest_pages = self._parse_ui_manifest()
        plan_pages = self._parse_ui_plan()
        required = {alias: row["canonical_id"] for alias, row in manifest_pages.items() if row["required"]}
        missing = {name for alias, name in required.items() if name not in plan_pages and alias not in plan_pages}
        invalid = any(row["code"].startswith("UI.") for row in self.findings)

        result = CoverageResult(
            name="UI 页面覆盖率",
            passed=not missing and not invalid,
            actual=len(required) - len(missing),
            total=len(required),
            threshold=100.0,
            blocking=True
        )

        if missing:
            result.errors = [f"缺失 required 页面: {', '.join(sorted(missing))}"]
        if invalid:
            result.errors.extend(f"{row['code']}: {row['message']}"
                                 for row in self.findings if row["code"].startswith("UI."))
        result.warnings.append(f"源码总计 {len(manifest_pages)} 页面: {len(required)} required, "
                               f"{len(manifest_pages) - len(required)} excluded (required=false)")

        self.results.append(result)
        return manifest_pages

    def _check_placeholder_triggers(self):
        """4. Placeholder trigger 白名单率 = 100%"""
        registry_path = self.project_root / "spec" / "placeholder-registry.md"
        if not registry_path.exists():
            # 无 placeholder 视为通过
            result = CoverageResult(
                name="Placeholder trigger 白名单率",
                passed=True,
                actual=0,
                total=0,
                threshold=100.0,
                blocking=True
            )
            result.warnings = ["无 placeholder-registry.md（无占位）"]
            self.results.append(result)
            return

        placeholders = self._parse_placeholder_registry(registry_path)
        total = len(placeholders)
        invalid = []

        for pid, data in placeholders.items():
            trigger = data.get('trigger_condition', '')

            # 检查白名单
            if not self._is_trigger_whitelisted(trigger):
                # 检查黑名单
                for keyword in self.TRIGGER_BLACKLIST:
                    if keyword in trigger:
                        invalid.append(f"{pid}: 包含黑名单关键词 '{keyword}'")
                        break
                else:
                    invalid.append(f"{pid}: 不符合白名单格式 '{trigger}'")

        result = CoverageResult(
            name="Placeholder trigger 白名单率",
            passed=(len(invalid) == 0),
            actual=total - len(invalid),
            total=total,
            threshold=100.0,
            blocking=True
        )

        if invalid:
            result.errors = invalid

        self.results.append(result)

    def _check_complex_slice_anchors(self):
        """5. Complex Slice anchor 完整率 = 100%"""
        slices = self._parse_slices()
        complex_slices = [(sid, data) for sid, data in slices.items()
                         if data.get('complexity') == 'complex']

        if not complex_slices:
            result = CoverageResult(
                name="Complex Slice anchor 完整率",
                passed=True,
                actual=0,
                total=0,
                threshold=100.0,
                blocking=True
            )
            result.warnings = ["无 complex slice"]
            self.results.append(result)
            return

        errors = []
        passed = 0
        try:
            ios_root = self._confirmed_ios_root()
        except (OSError, ValueError, RuntimeError) as exc:
            ios_root = None
            errors.append(str(exc))
        features = self._parse_feature_specs()
        for sid, data in complex_slices:
            try:
                count, source = self._parse_anchor_ref(data['ios_source_anchors_ref'])
                if count <= 0:
                    raise ValueError('complexity=complex 但 anchor count=0')
                if ios_root is None:
                    continue
                feature = features.get(data.get('feature_id'))
                spec_path = self._owned_feature_spec(source, feature)
                anchors = self._parse_ios_source_anchors(spec_path)
                if len(anchors) != count:
                    raise ValueError(f"anchor count 不匹配 (spec={len(anchors)}, slice={count})")
                primary_files = set()
                for anchor in anchors:
                    role = anchor.get('role')
                    if role is not None and role not in self.IOS_ANCHOR_ROLES:
                        raise ValueError(f"anchor role {role!r} 不合法")
                    raw = anchor['path']
                    path = (ios_root / _relative_anchor_path(raw)).resolve()
                    if not path.is_relative_to(ios_root):
                        raise ValueError(f"anchor 路径越过 iOS 根目录: {raw!r}")
                    if not path.is_file():
                        raise ValueError(f"iOS anchor 文件不存在: {raw!r}")
                    if role is None:
                        if path in primary_files:
                            raise ValueError(f"ios_source_anchors.primary_files 路径重复: {raw!r}")
                        primary_files.add(path)
            except (OSError, ValueError, RuntimeError) as exc:
                errors.append(f"Slice {sid}: {exc}")
            else:
                passed += 1

        result = CoverageResult(
            name="Complex Slice anchor 完整率",
            passed=(len(errors) == 0),
            actual=passed,
            total=len(complex_slices),
            threshold=100.0,
            blocking=True,
            errors=errors
        )

        self.results.append(result)

    def _confirmed_ios_root(self) -> Path:
        root = self.project_root.resolve(strict=True)
        config_path = root / '.migbot/config.json'
        if config_path.parent.is_symlink() or config_path.is_symlink() or not config_path.is_file():
            raise ValueError('Complex Slice anchor 需要项目内 i2h-init 已确认的配置')
        config = json.loads(config_path.read_text(encoding='utf-8'))
        if (not isinstance(config, dict) or config.get('confirmed') is not True
                or config.get('source_platform', 'ios') != 'ios'
                or not isinstance(config.get('ios'), str) or not config['ios'].strip()):
            raise ValueError('Complex Slice anchor 需要 i2h-init 已确认的 iOS 根目录')
        harmony = config.get('harmonyos') or '.'
        if not isinstance(harmony, str) or (root / Path(harmony).expanduser()).resolve() != root:
            raise ValueError('i2h-init 已确认的 HarmonyOS 项目与当前项目不匹配')
        ios = (root / Path(config['ios']).expanduser()).resolve()
        if not ios.is_dir():
            raise ValueError('i2h-init 已确认的 iOS 根目录不存在')
        return ios

    def _owned_feature_spec(self, reference: str, feature: dict | None) -> Path:
        if not feature:
            raise ValueError('引用需要本切片 F-ID 对应的 feature Spec')
        root = self.project_root.resolve(strict=True)
        baseline = root / 'spec' / 'baseline'
        expected = baseline / 'features' / feature['file']
        if reference:
            relative = _relative_anchor_path(reference)
            base = root if relative.parts[:2] == ('spec', 'baseline') else baseline
            if base / relative != expected:
                raise ValueError(f"引用必须指向本切片的 feature Spec: {reference!r}")
        path = expected.resolve()
        if path != expected or not path.is_file():
            raise ValueError(f"feature Spec 不是项目内的普通文件: {feature['file']!r}")
        return path

    def _check_integration_points_attribution(self):
        """6. Check that the owning slice references each integration section."""
        features = self._parse_feature_specs()
        sections = self._extract_integration_sections(features)
        errors = []
        credited = set()
        for sid, slice_data in self._parse_slices().items():
            refs = slice_data['integration_points_refs']
            if not refs:
                continue
            fid = slice_data.get('feature_id')
            try:
                if len(refs) != 1:
                    raise ValueError('字段出现多次')
                value = _yaml_scalar(refs[0])
                if value.casefold() in {'', 'null', '~'}:
                    continue
                reference, _, fragment = value.partition('#')
                if not reference or fragment != '对接点':
                    raise ValueError('必须指向 feature Spec 的 #对接点 段')
                self._owned_feature_spec(reference, features.get(fid))
                if fid not in sections:
                    raise ValueError('feature Spec 没有对接点段')
            except (OSError, ValueError, RuntimeError) as exc:
                errors.append(f"Slice {sid} integration_points_ref: {exc}")
            else:
                credited.add(fid)

        errors.extend(
            f"{fid} 未归属对接点段，需要指向 {sections[fid]}#对接点"
            for fid in sorted(sections.keys() - credited)
        )
        self.results.append(CoverageResult(
            name="对接点归属率（段落引用）",
            passed=not errors,
            actual=len(credited),
            total=len(sections),
            threshold=100.0,
            blocking=True,
            errors=errors,
        ))

    def wiring_coverage(self, manifest_pages=None):
        if manifest_pages is None:
            manifest_pages = self._parse_ui_manifest()
        slices = [(row['feature_id'], row['_path']) for row in self._parse_slices().values() if row['feature_id']]
        approved = [(row['canonical_id'], row.get('owning_slice'), row.get('output_file'))
                    for row in manifest_pages.values()]
        features = {fid: self.spec_dir / 'features' / metadata['file']
                    for fid, metadata in self._parse_feature_specs().items()}
        coverage = check_wiring(self.spec_dir, self.plans_dir / 'ui-plan.md', slices,
                                features, approved)
        results = []
        for name, result in zip(("组件嵌入归属率", "跨切片接线归属检测"), coverage):
            evaluated = bool(result.total or result.errors)
            results.append(CoverageResult(
                name=name, passed=not result.errors, actual=result.matched, total=result.total,
                threshold=100.0, blocking=True, errors=result.errors, evaluated=evaluated,
                warnings=[] if evaluated else ["未评估：没有可核验的显式接线归属输入"],
            ))
        return results

    def _check_data_chain_coverage(self):
        """8. 数据链路层扇出完整率 = 100%（chain-auth 存在时）"""
        chain_auth_path = self.spec_dir / "api-inventory" / "data-chains" / "chain-auth.md"

        if not chain_auth_path.exists():
            result = CoverageResult(
                name="数据链路层扇出完整率",
                passed=True,
                actual=0,
                total=0,
                threshold=100.0,
                blocking=True
            )
            result.warnings = ["无 chain-auth.md（不适用）"]
            self.results.append(result)
            return

        # 提取 chain-auth 中的层清单（L0-L7）
        layers = self._parse_chain_auth_layers(chain_auth_path)

        # 检查每层是否有对应的 data_chain_refs
        base_plan = self._parse_base_plan()
        slices = self._parse_slices()

        uncovered_layers = []
        for layer in layers:
            # 检查 base tasks
            has_ref_in_base = any(
                f'chain-auth {layer}' in task.get('data_chain_refs', '')
                for task in base_plan
            )

            # 检查 slices
            has_ref_in_slice = any(
                f'chain-auth {layer}' in data.get('data_chain_refs', '')
                for data in slices.values()
            )

            if not has_ref_in_base and not has_ref_in_slice:
                uncovered_layers.append(layer)

        result = CoverageResult(
            name="数据链路层扇出完整率",
            passed=(len(uncovered_layers) == 0),
            actual=len(layers) - len(uncovered_layers),
            total=len(layers),
            threshold=100.0,
            blocking=True
        )

        if uncovered_layers:
            result.errors = [f"未覆盖层: {', '.join(uncovered_layers)}"]

        self.results.append(result)

    def _check_skeleton_audit(self):
        """9. 骨架审计预演（WARN，不阻断）"""
        registry_path = self.project_root / "spec" / "placeholder-registry.md"
        if not registry_path.exists():
            result = CoverageResult(
                name="骨架审计预演",
                passed=True,
                actual=0,
                total=0,
                threshold=0.0,
                blocking=False
            )
            result.warnings = ["无 placeholder-registry.md"]
            self.results.append(result)
            return

        placeholders = self._parse_placeholder_registry(registry_path)

        # 按文件统计 placeholder 数量
        file_counts: Dict[str, int] = {}
        for data in placeholders.values():
            location = data.get('location', '')
            # 提取文件路径（去除行号和锚点）
            file_path = re.sub(r'[:#].*$', '', location)
            file_counts[file_path] = file_counts.get(file_path, 0) + 1

        # 检查是否有文件 ≥5 个 placeholder
        high_density = {f: c for f, c in file_counts.items() if c >= 5}

        result = CoverageResult(
            name="骨架审计预演",
            passed=(len(high_density) == 0),
            actual=len(file_counts) - len(high_density),
            total=len(file_counts),
            threshold=0.0,
            blocking=False
        )

        if high_density:
            result.warnings = [
                f"高密度占位文件 (≥5 P-ID): {f} ({c} 个)"
                for f, c in high_density.items()
            ]

        self.results.append(result)

    def _check_layered_validation(self, ui_manifest: Dict[str, Dict]):
        """10. 分层校验（5 项）"""
        errors = []

        # 10.1 索引条目 ↔ slices/ 文件一一对应
        feature_plan_path = self.plans_dir / "feature-plan.md"
        if feature_plan_path.exists():
            indexed_slices = self._extract_indexed_slices(feature_plan_path)
            actual_files = set((self.plans_dir / "slices").glob("slice-*.md"))
            actual_slice_ids = {f.stem for f in actual_files}

            missing_files = indexed_slices - actual_slice_ids
            extra_files = actual_slice_ids - indexed_slices

            if missing_files:
                errors.append(f"索引有但文件缺失: {', '.join(missing_files)}")
            if extra_files:
                errors.append(f"文件有但索引缺失: {', '.join(extra_files)}")

        # 10.2 spec_refs 路径存在
        slices = self._parse_slices()
        for sid, data in slices.items():
            spec_refs = data.get('spec_refs', [])
            for ref in spec_refs:
                ref_path = self.spec_dir / ref.split('#')[0]  # 去除锚点
                if not ref_path.exists():
                    errors.append(f"Slice {sid}: spec_ref 路径不存在 '{ref}'")

        # 10.3 索引 complexity 快照与 feature spec 一致
        features = self._parse_feature_specs()
        for sid, data in slices.items():
            fid = data.get('feature_id')
            if fid in features:
                slice_complexity = data.get('complexity')
                spec_complexity = features[fid].get('complexity')
                if slice_complexity != spec_complexity:
                    errors.append(
                        f"Slice {sid}: complexity 不一致 "
                        f"(slice={slice_complexity}, spec={spec_complexity})"
                    )

        # 10.4 slice 文件零 spec 复述（行数启发式）
        for sid, data in slices.items():
            slice_path = data.get('_path')
            if slice_path and slice_path.exists():
                line_count = len(slice_path.read_text().splitlines())
                if line_count > 200:  # 启发式阈值
                    errors.append(f"Slice {sid}: 行数过多 ({line_count} 行，疑似复述 spec)")

        # 10.5 状态交叉：implemented feature 的 owned 页不得 pending
        feature_index = self._parse_feature_index()
        for fid, fdata in feature_index.items():
            if fdata.get('status') == 'implemented':
                owned_pages = [pid for pid, pdata in ui_manifest.items()
                              if pdata.get('owning_slice') == fid]
                pending_pages = [pid for pid in owned_pages
                                if ui_manifest[pid].get('status') == 'pending']
                if pending_pages:
                    errors.append(
                        f"F{fid}: status=implemented 但 owned 页仍 pending "
                        f"({', '.join(pending_pages)})"
                    )

        result = CoverageResult(
            name="分层校验（5 项）",
            passed=(len(errors) == 0),
            actual=5 - min(len(errors), 5),
            total=5,
            threshold=100.0,
            blocking=True,
            errors=errors[:10]  # 限制显示前 10 个错误
        )

        self.results.append(result)

    def _check_group_validation(self):
        """11. 功能分组校验"""
        slices = self._parse_slices()
        errors = []
        groups = {int(sid): data['parallel_group'] for sid, data in slices.items()}
        feature_slices: dict[str, list[int]] = {}
        for sid, data in slices.items():
            feature = data.get('feature_id')
            if feature:
                feature_slices.setdefault(feature, []).append(int(sid))
        dependencies = {}

        # 11.1 最早可行组：每个 slice 排入 max(依赖组号)+1 组
        for sid, data in slices.items():
            number = int(sid)
            dependencies[number] = set()
            for dep in data.get('depends_on', []):
                if dep.lower() == 'base':
                    continue
                if re.fullmatch(r'F[0-9]{3}', dep, re.I):
                    matches = feature_slices.get(dep.upper(), [])
                    if len(matches) > 1:
                        errors.append(f"Slice {sid}: 依赖 {dep!r} 对应多个切片 {matches}")
                        continue
                    dependency = matches[0] if matches else None
                else:
                    match = re.fullmatch(r'(?:Slice\s+)?(\d+)', dep, re.I)
                    dependency = int(match[1]) if match else None
                if dependency not in groups:
                    errors.append(f"Slice {sid}: 未知的依赖 {dep!r}")
                    continue
                dependencies[number].add(dependency)
                if groups[dependency] >= groups[number]:
                    category = "同组" if groups[dependency] == groups[number] else "后组"
                    errors.append(f"Slice {sid}: parallel_group={groups[number]} 依赖{category} Slice {dependency}"
                                  f"(G{groups[dependency]})")
            if groups[number] < 1:
                errors.append(f"Slice {sid}: parallel_group={groups[number]} < 最早可行组 1")

        # 11.2 组容量上限：每组 ≤ 8
        group_counts: Dict[int, int] = {}
        for group in groups.values():
            group_counts[group] = group_counts.get(group, 0) + 1

        for group, count in group_counts.items():
            if count > 8:
                errors.append(f"Group {group}: {count} 个 slices > GROUP_HARD_LIMIT(8)")

        # 11.3 size-1 组处理
        index = self.plans_dir / "feature-plan.md"
        content = index.read_text(encoding="utf-8") if index.is_file() else ""
        summary = re.search(r'^##\s+Summary\s*\n(.*?)(?=^##\s|\Z)', content, re.M | re.S)
        exception_block = re.search(r'^([ \t]*)size1_exceptions:[ \t]*(?:#.*)?\n((?:\1[ \t]+-\s+.+\n?)*)',
                                    summary[1] if summary else "", re.M)
        documented = set()
        if exception_block:
            for line in exception_block[2].splitlines():
                entry = re.fullmatch(
                    r'\s*-\s*\{\s*group:\s*(\d+)\s*,\s*merge_candidates:\s*\[\s*\]'
                    r'(?:\s*,\s*reason:\s*.+?)?\s*\}\s*(?:#.*)?', line)
                if not entry:
                    errors.append(f"无效的 size1_exceptions 条目: {line.strip()}")
                    continue
                group = int(entry[1])
                if group in documented or group_counts.get(group) != 1:
                    errors.append(f"Group {group}: 重复或不适用的 size1_exceptions")
                documented.add(group)
        ordered_groups = sorted(group_counts)
        for number, group in sorted(groups.items()):
            if group_counts[group] != 1:
                continue
            if group not in documented:
                errors.append(f"Group {group}: size-1 组缺少 Summary 例外")
                continue
            position = ordered_groups.index(group)
            neighbors = ordered_groups[max(0, position - 1):position] + ordered_groups[position + 1:position + 2]
            lower = max((groups[dep] for dep in dependencies[number]), default=0)
            upper = min((groups[other] for other in dependencies if number in dependencies[other]),
                        default=float("inf"))
            mergeable = [candidate for candidate in neighbors
                         if lower < candidate < upper and group_counts[candidate] < 8]
            if mergeable:
                errors.append(f"Group {group}: size-1 组可并入 {mergeable}，Summary 例外不成立")

        result = CoverageResult(
            name="功能分组校验",
            passed=(len(errors) == 0),
            actual=3 - min(len(errors), 3),
            total=3,
            threshold=100.0,
            blocking=True,
            errors=errors
        )

        self.results.append(result)

    # ========== 辅助解析方法 ==========

    def _parse_feature_index(self) -> Dict[str, Dict]:
        """Read feature declarations and their metadata from the index."""
        path = self.spec_dir / "feature-index.md"
        if not path.exists():
            return {}

        priorities: dict[str, set[str]] = {}
        feature_id = re.compile(r"F[0-9]{3}")
        heading = re.compile(
            r"^#{3,6}\s+(F[0-9]{3})(?![ \t]*[-–—~～至][ \t]*F[0-9]{3}\b)(?=$|[ \t:：–—-])"
        )
        metadata = re.compile(
            r"^(?:[-*+]\s+)?(?:\*\*)?(?:priority|优先级)(?:\*\*)?\s*[:：]\s*(.*)$",
            re.IGNORECASE,
        )
        compact = re.compile(r"(?:[-*+]\s+)?(F[0-9]{3})\s+(P[0-3])")
        current_fid = None
        columns = None
        fence = None

        def record(fid: str, value: str = "") -> None:
            found = priorities.setdefault(fid, set())
            priority = re.match(r"(P[0-3])(?=$|[\s(（])", value.strip().strip("`*_"))
            if priority:
                found.add(priority[1])

        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            marker = re.match(r"^(`{3,}|~{3,})(.*)$", line)
            if fence:
                if marker and marker[1].startswith(fence) and not marker[2].strip():
                    fence = None
                continue
            if marker:
                fence = marker[1]
                columns = None
                continue
            if line.startswith("#"):
                match = heading.match(line)
                current_fid = match[1] if match else None
                if current_fid:
                    record(current_fid)
            if "|" in line:
                cells = [cell.strip().strip("`*_").strip()
                         for cell in re.split(r"(?<!\\)\|", line.strip("|"))]
                labels = [cell.casefold() for cell in cells]
                id_column = next((i for i, label in enumerate(labels)
                                  if label in {"id", "feature id", "f-id", "功能 id", "功能编号"}), None)
                priority_column = next((i for i, label in enumerate(labels)
                                        if label in {"priority", "优先级"}), None)
                if id_column is not None and priority_column is not None:
                    columns = (id_column, priority_column)
                elif columns and len(cells) > max(columns) and feature_id.fullmatch(cells[columns[0]]):
                    record(cells[columns[0]], cells[columns[1]])
                continue
            columns = None
            if match := compact.fullmatch(line):
                current_fid = None
                record(match[1], match[2])
            elif current_fid and (match := metadata.match(line)):
                record(current_fid, match[1])

        for fid, values in priorities.items():
            if len(values) > 1:
                finding = {"code": "IOS.CONFLICTING_FEATURE_PRIORITY", "severity": "blocking",
                           "message": f"Feature {fid} 优先级不一致: {', '.join(sorted(values))}"}
                if finding not in self.findings:
                    self.findings.append(finding)
        return {fid: {"priority": min(values, default="P1")} for fid, values in priorities.items()}

    def _get_covered_features(self) -> Set[str]:
        """获取已覆盖的功能 ID"""
        slices = self._parse_slices()
        return {data.get('feature_id') for data in slices.values()
                if data.get('feature_id')}

    def _ui_finding(self, path: Path, code: str, message: str) -> None:
        self.findings.append({"code": f"UI.{code}", "file": path.relative_to(self.project_root).as_posix(),
                              "message": message, "severity": "blocking"})

    def _parse_approved_ui_pages(self, path: Path) -> Dict[str, Dict]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._ui_finding(path, "APPROVED_INVENTORY_UNREADABLE", f"Approved inventory JSON: {exc}")
            return {}
        if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
                or data["schema_version"] != 2 or data.get("status") not in ("draft", "validated", "approved")):
            self._ui_finding(path, "MALFORMED_APPROVED_INVENTORY", "Expected a schema-2 UI inventory")
            return {}
        units = data.get("units")
        if not isinstance(units, list) or not units:
            self._ui_finding(path, "INVALID_UNITS", "Approved inventory has invalid or empty units")
            return {}

        pages: Dict[str, Dict] = {}
        for index, unit in enumerate(units):
            name = unit.get("page_id") if isinstance(unit, dict) else None
            match = _PAGE_ID.fullmatch(name) if isinstance(name, str) else None
            if not match:
                self._ui_finding(path, "UNRESOLVABLE_PAGE_ID", f"Unresolvable page_id at unit {index}: {name!r}")
                continue
            alias = match[1]
            if alias in pages:
                self._ui_finding(path, "DUPLICATE_NORMALIZED_PAGE_ID",
                                 f"Duplicate page_id {alias}: {pages[alias]['canonical_id']} and {name}")
                continue
            required = unit.get("required", True)
            if type(required) is not bool:
                self._ui_finding(path, "INVALID_REQUIRED_FLAG", f"Unit {name} has a non-boolean required flag")
                continue
            output = unit.get("output")
            pages[alias] = {"canonical_id": name, "required": required, "owning_slice": unit.get("owning_slice"),
                            "output_file": output.get("file") if isinstance(output, dict) else None,
                            "status": "active" if required else "skipped"}
        return pages

    def _parse_ui_manifest(self) -> Dict[str, Dict]:
        """Use the approved page set, formal UI files, or the legacy manifest."""
        approved = self.spec_dir / "ui-delivery-approved.json"
        if approved.exists() or approved.is_symlink():
            return self._parse_approved_ui_pages(approved)

        pages: Dict[str, Dict] = {}
        for doc in sorted((self.spec_dir / "ui").glob("page_*.md")):
            match = _PAGE_ID.fullmatch(doc.stem)
            if not match:
                continue
            if match[1] in pages:
                self._ui_finding(doc, "DUPLICATE_NORMALIZED_PAGE_ID", f"Duplicate formal UI page {match[1]}")
                continue
            pages[match[1]] = {"canonical_id": doc.stem, "required": True, "status": "active"}
        if pages:
            return pages

        path = self.spec_dir / "ui-manifest.md"
        if not path.is_file():
            return {}
        for line in path.read_text(encoding="utf-8").splitlines():
            match = _PAGE_TOKEN.search(line)
            if not match or (match[2] is None and not line.lstrip().startswith(("|", "-", "*", "+"))):
                continue
            name, alias = match[0], match[1]
            current = pages.get(alias)
            if current and name == alias:
                continue
            if current and current["canonical_id"] not in (alias, name):
                self._ui_finding(path, "DUPLICATE_NORMALIZED_PAGE_ID", f"Duplicate legacy UI page {alias}")
                continue
            skipped = "skipped" in line.lower()
            pages[alias] = {"canonical_id": name, "required": not skipped,
                            "status": "skipped" if skipped else "active"}
        return pages

    def _parse_ui_plan(self) -> Set[str]:
        """Keep the class identity from explicit IDs and numbered plan tables."""
        path = self.plans_dir / "ui-plan.md"
        if not path.exists():
            return set()

        pages = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("#"):
                continue
            if line.startswith("|"):
                cells = [cell.strip().strip("`") for cell in line.strip("|").split("|")]
                alias = re.fullmatch(r"(?:page_)?([0-9]{4})", cells[0])
                if alias:
                    name = f"page_{alias[1]}"
                    if len(cells) > 1 and _VIEW_SYMBOL.fullmatch(cells[1]):
                        name += f"_{cells[1]}"
                    pages.add(name)
                    continue
            if match := _PAGE_TOKEN.search(line):
                pages.add(match[0])
            elif line.startswith(("-", "*", "+")) and (number := re.search(r"\b([0-9]{4})\b", line)):
                pages.add(f"page_{number[1]}")
        return pages

    def _parse_placeholder_registry(self, path: Path) -> Dict[str, Dict]:
        """解析 placeholder-registry.md"""
        if not path.exists():
            return {}

        placeholders = {}
        lines = path.read_text().splitlines()

        # 跳过到表格部分
        in_table = False
        for line in lines:
            if line.startswith('| P-ID'):
                in_table = True
                continue
            if not in_table or not line.startswith('|'):
                continue
            if line.startswith('|---'):
                continue

            # 解析表格行
            parts = [p.strip() for p in line.split('|')[1:-1]]
            if len(parts) >= 4:
                pid = parts[0]
                placeholders[pid] = {
                    'location': parts[1],
                    'trigger_condition': parts[2],
                    'status': parts[3],
                    'kind': parts[4] if len(parts) > 4 else '',
                    'resolve_by': parts[5] if len(parts) > 5 else ''
                }

        return placeholders

    def _is_trigger_whitelisted(self, trigger: str) -> bool:
        """检查 trigger 是否符合白名单格式"""
        return any(re.match(pattern, trigger) for pattern in self.TRIGGER_WHITELIST)

    def _parse_slices(self) -> Dict[str, Dict]:
        """解析所有 slice 文件"""
        slices_dir = self.plans_dir / "slices"
        if not slices_dir.exists():
            return {}

        slices = {}
        for slice_file in sorted(slices_dir.glob("slice-*.md")):
            # 提取 slice ID
            match = re.search(r'slice-(\d+)-', slice_file.name)
            if not match:
                continue

            sid = match.group(1)
            content = slice_file.read_text()

            # 解析 YAML 头部
            yaml_match = re.search(r'```yaml\n(.*?)\n```', content, re.DOTALL)
            data = {'_path': slice_file}

            if yaml_match:
                yaml_content = yaml_match.group(1)
                for line in yaml_content.splitlines():
                    if ':' in line:
                        key, value = line.split(':', 1)
                        data[key.strip()] = value.strip()

            # 解析其他字段
            try:
                data['feature_id'] = feature_id_from_slice(content)
            except ValueError as exc:
                finding = {"code": "IOS.AMBIGUOUS_SLICE_FEATURE_ID", "severity": "blocking",
                           "message": f"{slice_file.name}: {exc}"}
                if finding not in self.findings:
                    self.findings.append(finding)
                data['feature_id'] = None
            data['complexity'] = self._extract_field(content, 'complexity')
            data['parallel_group'] = int(self._extract_field(content, 'parallel_group') or 0)
            data['depends_on'] = self._extract_list_field(content, 'depends_on')
            anchor_ref = re.search(r'^[ \t]*ios_source_anchors_ref:[ \t]*(.*)', content, re.MULTILINE)
            data['ios_source_anchors_ref'] = anchor_ref[1] if anchor_ref else ''
            data['integration_points_refs'] = re.findall(
                r'^[ \t]*integration_points_ref:[ \t]*(.*)', content, re.MULTILINE)

            slices[sid] = data

        return slices

    def _extract_field(self, content: str, field: str) -> Optional[str]:
        """从内容中提取字段值"""
        labels = r"(?:complexity|复杂度)" if field == "complexity" else re.escape(field)
        match = re.search(rf"^[ \t]*-[ \t]*(?P<bold>\*\*|){labels}(?P=bold):[ \t]*`?(\w+)`?(?:\s|$)",
                          content, re.MULTILINE | re.IGNORECASE)
        if match:
            return match.group(2)
        match = re.search(rf'{re.escape(field)}:\s*(\S+)', content)
        return match.group(1) if match else None

    def _extract_list_field(self, content: str, field: str) -> List[str]:
        """从内容中提取列表字段"""
        match = re.search(rf'{field}:\s*\[(.*?)\]', content)
        if match:
            return [value for value in (item.strip().strip('"\'') for item in match.group(1).split(',')) if value]
        return []

    @staticmethod
    def _parse_anchor_ref(raw: str) -> tuple[int, str]:
        """Read the indexed reference and the two legacy spellings."""
        raw = _yaml_value(raw)
        if raw.startswith('{'):
            if not raw.endswith('}'):
                raise ValueError('ios_source_anchors_ref 对象缺少右括号')
            fields = {}
            for field in _flow_fields(raw[1:-1]):
                key, sep, value = field.partition(':')
                if not sep or key.strip() in fields:
                    raise ValueError('ios_source_anchors_ref 字段无效或重复')
                fields[key.strip()] = _yaml_scalar(value)
            count = fields.get('count', '')
            source = fields.get('source', '')
            if not re.fullmatch(r'[0-9]+', count) or not source:
                raise ValueError('ios_source_anchors_ref 需要整数 count 和 feature Spec source')
            return int(count), source
        if raw.startswith('['):
            if not raw.endswith(']'):
                raise ValueError('ios_source_anchors_ref 列表缺少右括号')
            return len(_flow_fields(raw[1:-1])), ''
        count = re.search(r'\bcount\s*[:=]\s*([0-9]+)(?=\s|,|$)', raw)
        source = re.search(rf'\bsource\s*[:=]\s*({_YAML_QUOTED}|[^,]+)', raw)
        return int(count[1]) if count else 0, _yaml_scalar(source[1]) if source else ''

    def _parse_ios_source_anchors(self, spec_path: Path) -> List[Dict]:
        """Read the mapping emitted by Spec and the older list of typed anchors."""
        lines = spec_path.read_text(encoding='utf-8-sig').splitlines()
        headers = [(i, match) for i, line in enumerate(lines)
                   if (match := re.fullmatch(r"( *)ios_source_anchors:[ \t]*(.*)", line))]
        if not headers:
            return []
        if len(headers) != 1:
            raise ValueError('feature Spec 存在多个 ios_source_anchors')
        index, header = headers[0]
        if _yaml_value(header[2]):
            raise ValueError('ios_source_anchors 必须使用模板的映射或锚点列表')
        block = []
        for line in lines[index + 1:]:
            value = _yaml_value(line)
            if not value:
                continue
            indent = len(line) - len(line.lstrip(' '))
            if indent < len(header[1]) or (indent == len(header[1]) and not value.startswith('- ')):
                break
            block.append((indent, value))
        if not block:
            return []

        indent, first = block[0]
        if first.startswith('- '):
            return self._parse_typed_anchors(block, indent)

        primary = [(index, value.partition(':')[2]) for index, (depth, value) in enumerate(block)
                   if depth == indent and value.partition(':')[0] == 'primary_files']
        if len(primary) != 1:
            raise ValueError('ios_source_anchors 需要一个 primary_files 列表')
        index, inline = primary[0]
        inline = inline.strip()
        if inline:
            if not (inline.startswith('[') and inline.endswith(']')):
                raise ValueError('ios_source_anchors.primary_files 必须是列表')
            paths = _flow_fields(inline[1:-1])
        else:
            paths = []
            for depth, value in block[index + 1:]:
                if depth < indent or (depth == indent and not value.startswith('- ')):
                    break
                if not value.startswith('- '):
                    raise ValueError('ios_source_anchors.primary_files 必须是路径列表')
                paths.append(value[2:])
        return [{'path': _yaml_scalar(path)} for path in paths]

    @staticmethod
    def _parse_typed_anchors(block: List[Tuple[int, str]], indent: int) -> List[Dict]:
        records: List[List[str]] = []
        for depth, value in block:
            if depth == indent and value.startswith('- '):
                entry = value[2:].strip()
                if entry.startswith('{') and entry.endswith('}'):
                    records.append(_flow_fields(entry[1:-1]))
                else:
                    records.append([entry])
            elif depth > indent and records:
                records[-1].append(value)
            else:
                raise ValueError('ios_source_anchors 锚点列表结构无效')
        anchors = []
        for record in records:
            anchor = {}
            for field in record:
                key, sep, value = field.partition(':')
                if not sep or key.strip() in anchor:
                    raise ValueError('ios_source_anchors 锚点字段无效或重复')
                anchor[key.strip()] = _yaml_scalar(value)
            if not anchor.get('path') or not anchor.get('role'):
                raise ValueError('旧版 ios_source_anchors 锚点需要 path 和 role')
            anchors.append(anchor)
        return anchors

    def _extract_integration_sections(self, features: Dict[str, Dict]) -> Dict[str, str]:
        """Locate template headings without interpreting the handler descriptions."""
        sections = {}
        for fid, feature in features.items():
            spec = self.spec_dir / 'features' / feature['file']
            fence = None
            for line in spec.read_text(encoding='utf-8-sig').splitlines():
                marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
                if fence:
                    if marker and marker[1].startswith(fence) and not marker[2].strip():
                        fence = None
                    continue
                if marker:
                    fence = marker[1]
                elif re.match(r'^ {0,3}##[ \t]+对接点(?:$|[\s（(:：])', line):
                    sections[fid] = spec.relative_to(self.project_root).as_posix()
                    break
        return sections

    def _parse_chain_auth_layers(self, path: Path) -> List[str]:
        """解析 chain-auth.md 的层清单"""
        # 简化实现，返回 L0-L7
        return [f'L{i}' for i in range(8)]

    def _parse_base_plan(self) -> List[Dict]:
        """解析 base-plan.md"""
        path = self.plans_dir / "base-plan.md"
        if not path.exists():
            return []

        tasks = []
        current_task = None

        for line in path.read_text().splitlines():
            if line.startswith('- Base-'):
                if current_task:
                    tasks.append(current_task)
                current_task = {'data_chain_refs': ''}
            elif current_task and 'data_chain_refs:' in line:
                match = re.search(r'data_chain_refs:\s*(.+)', line)
                if match:
                    current_task['data_chain_refs'] = match.group(1)

        if current_task:
            tasks.append(current_task)

        return tasks

    def _parse_feature_specs(self) -> Dict[str, Dict]:
        """解析所有 feature spec 文件"""
        features_dir = self.project_root.resolve() / "spec/baseline/features"
        if not features_dir.exists():
            return {}
        if features_dir.resolve() != features_dir:
            finding = {"code": "IOS.FEATURE_SPEC_PATH_INVALID", "severity": "blocking",
                       "message": "features 目录必须位于项目内且不能经过符号链接"}
            if finding not in self.findings:
                self.findings.append(finding)
            return {}

        features = {}
        for spec_file in sorted(features_dir.glob("*.md")):
            if spec_file.is_symlink() or not spec_file.is_file():
                finding = {"code": "IOS.FEATURE_SPEC_PATH_INVALID", "severity": "blocking",
                           "message": f"feature Spec 不是项目内的普通文件: {spec_file.name!r}"}
                if finding not in self.findings:
                    self.findings.append(finding)
                continue
            content = spec_file.read_text(encoding="utf-8")
            fid = feature_id_from_spec(spec_file, content)
            if not fid:
                continue
            if fid in features:
                finding = {"code": "IOS.AMBIGUOUS_FEATURE_ID", "severity": "blocking",
                           "message": f"Feature {fid} 重复: {features[fid]['file']} 和 {spec_file.name}"}
                if finding not in self.findings:
                    self.findings.append(finding)
                continue
            features[fid] = {"complexity": self._extract_field(content, "complexity"), "file": spec_file.name}

        return features

    def _extract_indexed_slices(self, feature_plan_path: Path) -> Set[str]:
        """从 feature-plan.md 提取索引的 slice IDs"""
        content = feature_plan_path.read_text()
        indexed = set()

        for line in content.splitlines():
            match = re.search(r'plans/slices/(slice-\d+-F\d{3})\.md', line)
            if match:
                indexed.add(match.group(1))

        return indexed

    def _print_results(self):
        """打印校验结果"""
        print("\n📊 覆盖率校验结果\n")
        print("=" * 80)

        for result in self.results:
            print(f"\n{result.status_icon} {result.name}")
            if result.total > 0:
                print(f"   覆盖率: {result.actual}/{result.total} ({result.percentage:.1f}%)")
                if result.threshold > 0:
                    print(f"   阈值: {result.threshold:.0f}%")

            if result.errors:
                print("   ❌ 错误:")
                for error in result.errors[:5]:  # 限制显示前 5 个
                    print(f"      - {error}")
                if len(result.errors) > 5:
                    print(f"      ... 还有 {len(result.errors) - 5} 个错误")

            if result.warnings:
                print("   ⚠️  警告:")
                for warning in result.warnings[:5]:
                    print(f"      - {warning}")
                if len(result.warnings) > 5:
                    print(f"      ... 还有 {len(result.warnings) - 5} 个警告")

        print("\n" + "=" * 80)

        # 统计
        passed = sum(1 for r in self.results if r.evaluated and r.passed)
        failed = sum(1 for r in self.results if not r.passed)
        blocking = sum(1 for r in self.results if not r.passed and r.blocking)
        warnings = sum(1 for r in self.results if not r.passed and not r.blocking)

        print(f"\n✅ 通过: {passed}")
        print(f"❌ 失败: {failed} (阻断: {blocking}, 警告: {warnings})")

        if blocking > 0:
            print("\n🔴 存在阻断级别的失败，plan 不可输出")
        elif warnings > 0:
            print("\n⚠️  存在警告，建议修复后继续")
        else:
            print("\n🎉 所有校验通过！")


def main():
    if len(sys.argv) != 2:
        print("Usage: python3 lint_plan_coverage.py <project_root>")
        sys.exit(1)

    project_root = sys.argv[1]

    if not os.path.isdir(project_root):
        print(f"❌ 错误: 目录不存在: {project_root}")
        sys.exit(1)

    linter = PlanCoverageLinter(project_root)
    success = linter.run_all_checks()

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
