#!/usr/bin/env python3
"""Derive an evidence-bound iOS fixed-geometry layout scale.

The result is guidance for the converter. It never rewrites target source and
does not scale typography, dynamic content, safe areas, or percentage layouts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from lib.ios_ui_relationships import XCUI_NODE


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _walk(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _frame_width(frame: Any) -> float | None:
    if isinstance(frame, dict):
        values = (frame.get("x", 0), frame.get("y", 0), frame.get("width"), frame.get("height"))
    elif isinstance(frame, (list, tuple)) and len(frame) >= 4:
        values = tuple(frame[:4])
    else:
        return None
    if any(isinstance(value, bool) for value in values):
        return None
    try:
        x, y, width, height = map(float, values)
    except (TypeError, ValueError):
        return None
    if all(math.isfinite(value) for value in (x, y, width, height)) and width > 0 and height > 0:
        return width
    return None


def _frame_widths(payload: Any) -> list[float]:
    return [width for node in _walk(payload) if (width := _frame_width(node.get("frame"))) is not None]


def source_width(payload: Any) -> tuple[float, str]:
    if not isinstance(payload, dict):
        raise ValueError("expected an accessibility JSON object")
    if "debug_description" in payload:
        description = payload["debug_description"]
        if not isinstance(description, str):
            raise ValueError("expected an XCUI debug description string")
        windows: list[tuple[float, ...]] = []
        in_subtree = False
        for line in description.splitlines():
            if line.strip() == "Element subtree:":
                in_subtree = True
            if in_subtree and line.strip() in {"Path to element:", "Query chain:"}:
                break
            node = XCUI_NODE.match(line) if in_subtree else None
            if in_subtree and line.lstrip().startswith("Window (Main)") and node is None:
                raise ValueError("XCUI main window has an invalid node or frame")
            if node is not None and node["role"] == "Window (Main)":
                windows.append(tuple(float(node[index]) for index in range(3, 7)))
        if len(windows) != 1:
            raise ValueError("expected exactly one XCUI main window in Element subtree")
        frame = windows[0]
        if not all(math.isfinite(value) for value in frame) or frame[2] <= 0 or frame[3] <= 0:
            raise ValueError("XCUI main window must have a finite positive frame")
        return frame[2], "xcui_main_window"
    if "viewport" in payload:
        width = _frame_width(payload["viewport"])
        if width is None:
            raise ValueError("explicit accessibility viewport must have a finite positive frame")
        return width, "explicit_viewport"
    # Retain the established inference for legacy structured frame-only dumps.
    # New XCUI evidence never falls back to an oversized descendant or another tree.
    widths = _frame_widths(payload)
    if not widths:
        raise ValueError("no positive accessibility frames found")
    return max(widths), "legacy_structured_frame_maximum"


def derive(source_width_pt: float, target_width_vp: float, source_path: Path | None = None) -> dict[str, Any]:
    if any(isinstance(value, bool) or not math.isfinite(value) or value <= 0
           for value in (source_width_pt, target_width_vp)):
        raise ValueError("source and target widths must be finite and positive")
    scale = target_width_vp / source_width_pt
    if not 0.5 <= scale <= 2.0:
        raise ValueError("derived layout scale is outside the supported range 0.5..2.0")
    result: dict[str, Any] = {
        "schema_version": 1,
        "tool_version": "i2h-layout-scale/1.1",
        "status": "PASS",
        "scope": "ios_fixed_geometry_only",
        "source_reference_width_pt": source_width_pt,
        "target_logical_width_vp": target_width_vp,
        "layout_scale": scale,
        "scale_formula": "target_logical_width_vp / source_reference_width_pt",
        "excluded_from_scaling": [
            "typography",
            "dynamic_content_height",
            "safe_area_and_system_bars",
            "percentage_layout",
            "hit_targets_without_geometry_evidence",
        ],
    }
    if source_path is not None:
        result["source_accessibility_json"] = str(source_path)
        result["source_accessibility_json_sha256"] = _sha256(source_path)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-reference-width-pt", type=float)
    source.add_argument("--ios-accessibility-json")
    parser.add_argument("--target-logical-width-vp", type=float, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    try:
        source_path: Path | None = None
        width_basis = "explicit_source_reference_width"
        if args.ios_accessibility_json:
            source_path = Path(args.ios_accessibility_json).expanduser().resolve()
            payload = json.loads(source_path.read_text(encoding="utf-8"))
            width, width_basis = source_width(payload)
        else:
            width = args.source_reference_width_pt
        result = derive(width, args.target_logical_width_vp, source_path)
        result["source_width_basis"] = width_basis
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
    output = Path(args.out).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "status": result["status"], "layout_scale": result["layout_scale"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
