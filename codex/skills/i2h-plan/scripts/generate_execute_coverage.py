#!/usr/bin/env python3
"""Build the execute requirement index from the approved plan artifacts.

The execute phase consumes ``spec/.i2h/requirements-index.json`` and
``spec/.i2h/plan-coverage.json``.  Older i2h-plan runs only emitted markdown
plans, which left execute with an undocumented, hand-authored input.  This
generator derives both JSON files from feature acceptance criteria and slice
files, and fails closed when the plan is incomplete.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any


AC_RE = re.compile(r"^([A-Z][0-9]{3}-AC[0-9]{2,})\s+(.+)$")
FEATURE_RE = re.compile(r"^[ \t]*-\s*\*\*feature[ _]id\*\*:\s*`?([A-Z][0-9]{3})`?[ \t]*$",
                        re.IGNORECASE | re.MULTILINE)
FEATURE_FILE_RE = re.compile(r"^(?:feat_f?(\d{3})_|F(\d{3})(?:_|$))", re.IGNORECASE)
FEATURE_HEADING_RE = re.compile(r"^#\s+(F[0-9]{3})\b", re.MULTILINE)
SLICE_FEATURE_RE = re.compile(r"^##\s+Slice\s+[^\n(]+\((F[0-9]{3})\)", re.MULTILINE)
MODIFIES_RE = re.compile(r"^\s*-\s+([^#\s].*?)\s*$")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def feature_id_from_spec(path: Path, text: str) -> str | None:
    match = FEATURE_RE.search(text)
    if match:
        return match.group(1).upper()
    match = FEATURE_FILE_RE.match(path.stem)
    if match:
        return "F" + (match.group(1) or match.group(2))
    heading = FEATURE_HEADING_RE.search(text)
    if heading:
        return heading.group(1)
    return None


def feature_id_from_slice(text: str) -> str | None:
    field = re.search(r"^[ \t]*feature_id:\s*(F[0-9]{3})[ \t]*$", text, re.MULTILINE)
    heading = SLICE_FEATURE_RE.search(text)
    if field and heading and field.group(1) != heading.group(1):
        raise ValueError(f"conflicting slice feature IDs: {field.group(1)} and {heading.group(1)}")
    match = field or heading
    return match.group(1) if match else None


def acceptance_checkboxes(text: str):
    """Yield source line, checked flag and text within an acceptance heading."""
    heading = re.compile(r"^(#{1,6})\s+(.+)$")
    tick = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s*(.*?)\s*$")
    fence = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
    depth = None
    block = None
    for number, raw in enumerate(text.splitlines(), 1):
        if marker := fence.match(raw):
            token, remainder = marker.groups()
            if block is None:
                block = token
            elif token[0] == block[0] and len(token) >= len(block) and not remainder.strip():
                block = None
            continue
        if block is not None:
            continue
        if section := heading.match(raw):
            if depth is not None and len(section[1]) <= depth:
                break
            if depth is None and section[2].lower().startswith(("验收标准", "acceptance criteria")):
                depth = len(section[1])
            continue
        if depth is not None and (criterion := tick.match(raw)):
            yield number, criterion[1].lower() == "x", criterion[2]


def _criterion_continuation(lines: list[str], line: int) -> list[str]:
    """Read the indented content belonging to one Markdown checklist item."""
    item = lines[line - 1].expandtabs(4)
    indent = len(item) - len(item.lstrip()) + 2
    continuation = []
    for index in range(line, len(lines)):
        raw = lines[index].expandtabs(4)
        content = raw.strip()
        if not content:
            continue
        if len(raw) - len(raw.lstrip()) < indent:
            break
        continuation.append(content)
    return continuation


def _acceptance_criteria(path: Path, text: str, source_file: str | None = None, *,
                         include_continuations: bool = False) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    lines = text.splitlines() if include_continuations else []
    for line, _, body in acceptance_checkboxes(text):
        match = AC_RE.fullmatch(body)
        if not match:
            continue
        requirement_id, statement = match.groups()
        canonical = f"{requirement_id} {statement}"
        criterion: dict[str, Any] = {
            "requirement_id": requirement_id,
            "statement": statement,
            "source_file": source_file or str(path),
            "digest": _digest(canonical),
        }
        if include_continuations:
            criterion["continuation"] = _criterion_continuation(lines, line)
        result.append(criterion)
    return result


def _slice_packet(path: Path, text: str, feature_id: str, requirement_digests: dict[str, str],
                  source_file: str) -> dict[str, Any]:
    files: list[str] = []
    in_modifies = False
    for raw in text.splitlines():
        line = raw.strip()
        if line == "modifies_files:":
            in_modifies = True
            continue
        if in_modifies and line and not line.startswith("-"):
            in_modifies = False
        if in_modifies:
            match = MODIFIES_RE.match(line)
            if match:
                files.append(match.group(1))

    packet_id = path.stem
    requirement_ids = sorted(requirement_digests)
    return {
        "packet_id": packet_id,
        "feature_id": feature_id,
        "requirement_ids": requirement_ids,
        "requirement_digests": {key: requirement_digests[key] for key in requirement_ids},
        "files": files,
        "source_file": source_file,
    }


def build(project_root: str | Path, *, include_continuations: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    root = Path(project_root).expanduser().resolve()
    feature_dir = root / "spec/baseline/features"
    slice_dir = root / "spec/baseline/plans/slices"
    if not feature_dir.is_dir():
        raise ValueError(f"missing feature directory: {feature_dir}")
    if not slice_dir.is_dir():
        raise ValueError(f"missing slice directory: {slice_dir}")

    requirements: list[dict[str, Any]] = []
    by_feature: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(feature_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        feature_id = feature_id_from_spec(path, text)
        if feature_id is None:
            if path.name.startswith("feat_"):
                raise ValueError(f"cannot determine feature id from {path}")
            continue
        if feature_id in by_feature:
            raise ValueError(f"duplicate feature id {feature_id}: {path}")
        relative_path = str(path.relative_to(root))
        criteria = _acceptance_criteria(path, text, relative_path, include_continuations=include_continuations)
        if not criteria:
            raise ValueError(f"no acceptance criteria found for {feature_id}: {path}")
        by_feature[feature_id] = criteria
        for criterion in criteria:
            row = {
                "requirement_id": criterion["requirement_id"],
                "feature_id": feature_id,
                "status": "active",
                "statement": criterion["statement"],
                "source_file": criterion["source_file"],
                "digest": criterion["digest"],
            }
            if include_continuations:
                row["continuation"] = criterion["continuation"]
            requirements.append(row)

    packets: list[dict[str, Any]] = []
    packet_features: set[str] = set()
    for path in sorted(slice_dir.glob("slice-*.md")):
        text = path.read_text(encoding="utf-8")
        feature_id = feature_id_from_slice(text)
        if feature_id is None:
            raise ValueError(f"cannot determine feature id from {path}")
        if feature_id not in by_feature:
            raise ValueError(f"slice {path.name} has no matching feature spec {feature_id}")
        criteria = by_feature[feature_id]
        relative_path = str(path.relative_to(root))
        packet = _slice_packet(path, text, feature_id,
                               {item["requirement_id"]: item["digest"] for item in criteria}, relative_path)
        packets.append(packet)
        packet_features.add(feature_id)

    missing = sorted(set(by_feature) - packet_features)
    if missing:
        raise ValueError(f"features without plan slices: {', '.join(missing)}")

    requirements.sort(key=lambda item: item["requirement_id"])
    index = {
        "schema_version": 1,
        "source": "i2h-plan/generate_execute_coverage.py",
        "source_project_root": str(root),
        "requirements": requirements,
    }
    coverage = {
        "schema_version": 1,
        "source": "i2h-plan/generate_execute_coverage.py",
        "source_project_root": str(root),
        "packets": packets,
    }
    spec_scripts = Path(__file__).resolve().parents[2] / 'i2h-spec/scripts'
    sys.path.insert(0, str(spec_scripts))
    from source_surface_features import bind_feature_coverage
    return bind_feature_coverage(root, index, coverage)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--requirements-out")
    parser.add_argument("--coverage-out")
    args = parser.parse_args(argv)
    try:
        requirements, coverage = build(args.project_root)
        root = Path(args.project_root).expanduser().resolve()
        out_dir = root / "spec/.i2h"
        req_path = Path(args.requirements_out).expanduser() if args.requirements_out else out_dir / "requirements-index.json"
        cov_path = Path(args.coverage_out).expanduser() if args.coverage_out else out_dir / "plan-coverage.json"
        req_path.parent.mkdir(parents=True, exist_ok=True)
        cov_path.parent.mkdir(parents=True, exist_ok=True)
        req_path.write_text(json.dumps(requirements, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        cov_path.write_text(json.dumps(coverage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"requirements": len(requirements["requirements"]), "packets": len(coverage["packets"]), "requirements_out": str(req_path), "coverage_out": str(cov_path)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
