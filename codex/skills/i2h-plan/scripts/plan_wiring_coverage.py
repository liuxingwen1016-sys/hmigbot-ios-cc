"""Check explicit iOS component mounts and cross-slice handler ownership."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
import re
import sys


def read_slice_wiring(text):
    scripts = str(Path(__file__).resolve().parents[2] / "arkts-structural-closure/scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from plan_lib.feature_plan_parser import FeaturePlan
    return FeaturePlan.parse(text + "\n").slices.values()


IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
CREATOR = r"(?:F[0-9]{3}|Base)"
TARGET_FIELD = re.compile(
    rf"^-\s+(?:Planned target|目标接线)\s*[:：]\s*(?P<file>[^\s#]+)#(?P<handler>{IDENTIFIER})"
    rf"(?:@(?P<slot>{IDENTIFIER}))?\s*\(file scaffold by (?P<creator>{CREATOR})\)\s*$", re.I)


@dataclass
class Coverage:
    total: int = 0
    matched: int = 0
    errors: list[str] = field(default_factory=list)


def _markdown(path, section=None):
    if not path.is_file():
        return []
    selected = section is None
    fence = None
    lines = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        marker = re.match(r"^(`{3,}|~{3,})", line)
        if marker:
            if fence is None:
                fence = marker[1][0]
            elif marker[1][0] == fence:
                fence = None
            continue
        if fence:
            continue
        if section is not None and re.match(r"^#{1,2}\s", line):
            selected = any(line.startswith("## " + name) for name in section)
        elif selected:
            lines.append(line)
    return lines


def _tables(lines):
    header = None
    for line in lines:
        if not line.startswith("|"):
            header = None
            continue
        cells = [cell.strip().strip("`") for cell in line.strip("|").split("|")]
        if header is None:
            header = [cell.casefold() for cell in cells]
        elif len(cells) == len(header) and not all(re.fullmatch(r":?-+:?", cell) for cell in cells):
            yield dict(zip(header, cells))


def _symbol(value):
    match = re.fullmatch(rf"(?:page_[0-9]{{4}}_)?({IDENTIFIER})(?:\([^\n]*\))?(?:\.ets)?", value)
    return match[1] if match else None


def _page_matches(reference, target):
    if "/" in reference:
        return reference == target
    return _symbol(reference) is not None and _symbol(reference) == _symbol(Path(target).name)


def _valid_file(value):
    path = Path(value)
    return bool(value and not path.is_absolute() and not PureWindowsPath(value).drive
                and ".." not in path.parts and "\\" not in value and "\x00" not in value
                and path.suffix == ".ets")


def _owners(ui_plan, approved):
    owners = defaultdict(set)
    for page, owner, _ in approved:
        if isinstance(page, str) and isinstance(owner, str) and re.fullmatch(r"F[0-9]{3}", owner):
            owners[page].add(owner)
    for row in _tables(_markdown(ui_plan)):
        page, owner = row.get("页面") or row.get("page"), row.get("owning_slice")
        if page and owner and re.fullmatch(r"F[0-9]{3}", owner):
            number = row.get("序号", "")
            if re.fullmatch(r"[0-9]{4}", number):
                page = f"page_{number}_{page}"
            owners[page].add(owner)
    return owners


def _embed_coverage(spec_dir, ui_plan, embeds, approved):
    coverage = Coverage()
    relationships = set()
    manifest = spec_dir / "ui-manifest.md"
    documents = sorted((spec_dir / "ui").glob("page_*.md"))
    owners = _owners(ui_plan, approved)
    output_paths = {page: output for page, _, output in approved if isinstance(output, str) and _valid_file(output)}
    known = set(owners) | set(output_paths) | {document.stem for document in documents}

    def canonical_page(value):
        pages = [page for page in known if page.startswith("page_") and _symbol(page) == _symbol(value)]
        return pages[0] if len(pages) == 1 and "/" not in value and not value.startswith("page_") else value

    for document in (manifest, *documents):
        for row in _tables(_markdown(document, ("子组件嵌入关系", "组件嵌入关系"))):
            parent = row.get("父页面") or (document.stem if document != manifest else None)
            child, slot = row.get("子组件"), row.get("slot")
            if parent and child and slot:
                relationships.add((canonical_page(parent), slot, canonical_page(child)))

    for parent, slot, child in sorted(relationships):
        coverage.total += 1
        parent_path = output_paths.get(parent)
        matches = [(owner, entry) for owner, entry in embeds if entry.builder_name == slot
                   and (entry.parent_file == parent_path if parent_path else _page_matches(parent, entry.parent_file))
                   and _symbol(child) is not None and _symbol(child) == _symbol(entry.replace_with)]
        child_pages = [page for page in owners if _symbol(page) == _symbol(child)
                       and (not child.startswith("page_") or page == child)]
        child_owners = owners[child_pages[0]] if len(child_pages) == 1 else set()
        source_pages = [page for page in known if page.startswith("page_") and _symbol(page) == _symbol(parent)]
        if (len(matches) != 1 or (not parent_path and len(source_pages) > 1) or child_owners != {matches[0][0]}
                or not matches[0][1].resolve_by
                or not _valid_file(matches[0][1].parent_file)):
            coverage.errors.append(f"{parent}#{slot} → {child}: 缺少唯一、有效的子组件所属 Slice 接线")
        else:
            coverage.matched += 1
    return coverage


def _planned_targets(lines):
    for row in _tables(lines):
        if {"file", "handler", "creator_slice"} <= row.keys():
            yield row["file"], row["handler"], row.get("slot", ""), row["creator_slice"]
    for line in lines:
        if re.match(r"^-\s+(?:Planned target|目标接线)\s*[:：]", line, re.I):
            match = TARGET_FIELD.fullmatch(line.replace("`", ""))
            yield match.groups(default="") if match else ("", "", "", "")


def duplicate_embed_edits(embeds, edits):
    slots = {(entry.parent_file, entry.builder_name) for entry in embeds}
    return [edit for edit in edits if (edit.file, edit.slot or edit.handler) in slots]


def _cross_slice_coverage(features, edits, embeds, slice_owners):
    coverage = Coverage()
    claimed = defaultdict(list)
    embedded_slots = defaultdict(list)
    for owner, entry in embeds:
        if _valid_file(entry.parent_file) and entry.builder_name and _symbol(entry.replace_with) and entry.resolve_by:
            embedded_slots[entry.parent_file, entry.builder_name].append(owner)
    for owner, edit in edits:
        key = edit.file, edit.handler, edit.slot
        claimed[key].append(owner)
        if (not _valid_file(edit.file) or not re.fullmatch(IDENTIFIER, edit.handler)
                or not edit.resolve_by or (edit.slot and not re.fullmatch(IDENTIFIER, edit.slot))):
            coverage.errors.append(f"{edit.file}#{edit.handler}: cross_slice_edits 字段不完整")
    for edit in duplicate_embed_edits((entry for _, entry in embeds), (edit for _, edit in edits)):
        coverage.errors.append(f"{edit.file}#{edit.handler}: 组件槽位与 cross_slice_edits 重复登记")
    for key, owners in claimed.items():
        if len(owners) != 1:
            coverage.errors.append(f"{key}: cross_slice_edits 归属冲突或重复")

    expected = defaultdict(set)
    for owner, path in features.items():
        for file, handler, slot, creator in set(_planned_targets(_markdown(path, ("对接点",)))):
            if (not _valid_file(file) or not re.fullmatch(IDENTIFIER, handler) or not re.fullmatch(CREATOR, creator)
                    or (slot and not re.fullmatch(IDENTIFIER, slot))
                    or (creator != "Base" and creator not in slice_owners)):
                coverage.errors.append(f"{path.name}: 目标接线或首建 Slice 无法核验")
                continue
            if owner == creator:
                if owner in claimed.get((file, handler, slot), []):
                    coverage.errors.append(f"{file}#{handler}: 首建 Slice 不应登记跨 Slice 回改")
                continue
            expected[file, handler, slot].add(owner)

    for key, owners in sorted(expected.items()):
        coverage.total += 1
        file, handler, slot = key
        if (len(owners) == 1 and embedded_slots.get((file, slot or handler)) == list(owners) and key not in claimed):
            coverage.matched += 1
        elif len(owners) == 1 and claimed.get(key) == list(owners):
            coverage.matched += 1
        else:
            coverage.errors.append(f"{file}#{handler}{'@' + slot if slot else ''}: 缺少唯一的 owning Slice 回改声明")
    return coverage


def check_wiring(spec_dir, ui_plan, slices, features, approved):
    embeds, edits = [], []
    for owner, path in slices:
        for spec in read_slice_wiring(path.read_text(encoding="utf-8-sig")):
            embeds.extend((owner, entry) for entry in spec.parent_placeholder_replacement)
            edits.extend((owner, entry) for entry in spec.cross_slice_edits)
    return (_embed_coverage(spec_dir, ui_plan, embeds, approved),
            _cross_slice_coverage(features, edits, embeds, {owner for owner, _ in slices}))
