#!/usr/bin/env python3
"""Dependency-grouped P1 dispatch helper for 模型 orchestration.

This module does not write plan files.  It returns worker results in stable
input order so the main thread can perform one merge, lint, and gate pass.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable, Iterable

_root = Path(__file__).resolve().parents[3]
for _shared in (_root.parent / ".migbot/bin/scripts/pipeline", _root / "bin/scripts/pipeline"):
    if _shared.is_dir() and str(_shared) not in sys.path:
        sys.path.insert(0, str(_shared))

from bounded_workers import batch_items, run_bounded  # type: ignore


def dependency_groups(items: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Topologically batch features by ``depends_on`` with stable ordering."""
    pending = {}
    dependencies = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"items[{index}]: expected an object")
        key = item.get("feature_id") or item.get("id")
        if type(key) not in (str, int) or not str(key).strip() or str(key) in {"base", ""}:
            raise ValueError(f"items[{index}]: expected a feature_id or id")
        key = str(key)
        if key in pending:
            raise ValueError(f"duplicate dependency node: {key}")
        deps = item.get("depends_on", [])
        if not isinstance(deps, list) or any(type(dep) not in (str, int) for dep in deps):
            raise ValueError(f"{key}.depends_on: expected a list of node IDs")
        pending[key] = dict(item)
        dependencies[key] = {str(dep) for dep in deps} - {"base", ""}
    for key, deps in dependencies.items():
        unknown = deps.difference(pending)
        if unknown:
            raise ValueError(f"{key}.depends_on: unknown nodes {', '.join(sorted(unknown))}")
    completed: set[str] = set()
    groups: list[list[dict[str, Any]]] = []
    while pending:
        ready = sorted(key for key in pending if dependencies[key] <= completed)
        if not ready:
            blocked = ', '.join(sorted(pending))
            raise ValueError(f"dependency cycle blocks nodes: {blocked}")
        groups.append([pending.pop(key) for key in ready])
        completed.update(ready)
    return groups


def dispatch_p1(
    items: Iterable[dict[str, Any]],
    worker: Callable[[dict[str, Any], Path], Any],
    *,
    checkpoint_dir: str | Path,
    max_workers: int = 4,
    retries: int = 2,
) -> dict[str, Any]:
    """Dispatch each dependency group in parallel and join deterministically."""
    all_results: dict[str, Any] = {}
    all_failures: dict[str, str] = {}
    all_checkpoints: dict[str, Any] = {}
    try:
        groups = dependency_groups(items)
    except ValueError as error:
        return {"status": "BLOCKED", "dependency_errors": [str(error)], "groups": 0,
                "completed": 0, "failed": 0, "results": {}, "failures": {}, "checkpoints": {}}
    for index, group in enumerate(groups, 1):
        outcome = run_bounded(
            group,
            worker,
            max_workers=max_workers,
            retries=retries,
            checkpoint_dir=Path(checkpoint_dir) / f"group-{index}",
        )
        all_results.update(outcome["results"])
        all_failures.update(outcome["failures"])
        all_checkpoints.update(outcome["checkpoints"])
    return {
        "status": "complete" if not all_failures else "partial",
        "groups": len(groups),
        "completed": len(all_results),
        "failed": len(all_failures),
        "results": all_results,
        "failures": all_failures,
        "checkpoints": all_checkpoints,
    }


__all__ = ["batch_items", "dependency_groups", "dispatch_p1"]
