"""Read the project structure used by the installed Phase A linters."""
import json
from pathlib import Path


def project_structure_path(project_root: str) -> Path | None:
    directory = Path(project_root) / "spec/.i2h"
    for name in ("project-skeleton.json", "project-info.json"):
        path = directory / name
        if path.exists() or path.is_symlink():
            return path
    return None


def read_project_structure(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("项目信息应为 JSON 对象")
    if path.name == "project-skeleton.json" and (
        type(data.get("schema_version")) is not int or data["schema_version"] != 1
    ):
        raise ValueError("项目骨架应使用 schema_version 1")
    for field in ("swift_files", "swiftui_views"):
        if not isinstance(data.get(field), list):
            raise ValueError(f"{field} 应为列表")
    uikit = data.get("uikit_viewcontrollers", data.get("uikit_vcs", []))
    if not isinstance(uikit, list):
        raise ValueError("UIKit ViewControllers 应为列表")
    return {**data, "uikit_viewcontrollers": uikit}
