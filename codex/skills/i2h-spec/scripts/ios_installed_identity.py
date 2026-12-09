#!/usr/bin/env python3
"""Query and validate actual installed app bundle identity in iOS Simulator.

This module provides generic helpers for querying the actual installed app bundle
via official xcrun simctl get_app_container and validating its Info.plist metadata.
Used by ios_runtime_capture to bind manifests to the true installed binary digest
rather than the requested input app.
"""
from __future__ import annotations

import plistlib
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from xml.parsers.expat import ExpatError


def query_installed_app_path(
    udid: str, bundle_id: str, *, xcrun: str = "xcrun", timeout: float = 30,
) -> Path | None:
    """Query the actual installed app bundle path via xcrun simctl get_app_container.

    Args:
        udid: Simulator UDID
        bundle_id: App bundle identifier to query
        xcrun: Path to xcrun command (default: "xcrun")
        timeout: Simulator query time budget in seconds

    Returns:
        Path to installed .app bundle if found and valid, None otherwise
    """
    try:
        result = subprocess.run(
            [xcrun, "simctl", "get_app_container", udid, bundle_id, "app"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=True,
        )
        app_path_str = result.stdout.strip()
        if not app_path_str:
            return None
        app_path = Path(app_path_str).expanduser().resolve()
        if app_path.is_dir():
            return app_path
        return None
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return None


def validate_installed_identity(
    app_path: Path,
    expected_bundle_id: str,
    *,
    compute_digest: Callable[[Path], str] | None = None,
) -> dict[str, Any]:
    """Read and validate installed app's Info.plist identity.

    Validates that the actual installed bundle matches expected identity and has
    proper version/build metadata. Raises RuntimeError on validation failures.

    Args:
        app_path: Path to installed .app bundle
        expected_bundle_id: Expected bundle identifier (must match Info.plist)
        compute_digest: Optional callable to compute bundle digest (e.g., bundle_identity)

    Returns:
        Dict with bundle_id, version, build, build_identity, app_path, and optionally bundle_sha256

    Raises:
        RuntimeError: If Info.plist is missing, not a dict, bundle_id mismatches, or version/build are invalid
    """
    info = app_path / "Info.plist"
    if not info.is_file():
        raise RuntimeError(f"Info.plist not found in installed app: {app_path}")

    try:
        with info.open("rb") as handle:
            payload = plistlib.load(handle)
    except (plistlib.InvalidFileException, ExpatError) as exc:
        raise RuntimeError(f"Malformed Info.plist in installed app: {app_path}") from exc

    # Validate plist root is a mapping
    if not isinstance(payload, dict):
        raise RuntimeError(f"Info.plist root must be a dictionary, got {type(payload).__name__} at {app_path}")

    # Extract and validate metadata fields
    version_raw = payload.get("CFBundleShortVersionString")
    build_raw = payload.get("CFBundleVersion")
    actual_bundle_id_raw = payload.get("CFBundleIdentifier")

    # Validate bundle_id is a nonempty string
    if not isinstance(actual_bundle_id_raw, str) or not actual_bundle_id_raw.strip():
        raise RuntimeError(
            f"CFBundleIdentifier must be a nonempty string, got {type(actual_bundle_id_raw).__name__} "
            f"value {actual_bundle_id_raw!r} at {app_path}"
        )
    actual_bundle_id = actual_bundle_id_raw.strip()

    # Validate requested bundle_id matches actual Info.plist
    if actual_bundle_id != expected_bundle_id:
        raise RuntimeError(
            f"Installed bundle_id mismatch: expected {expected_bundle_id!r}, "
            f"actual {actual_bundle_id!r} at {app_path}"
        )

    # Validate version is a nonempty string
    if not isinstance(version_raw, str) or not version_raw.strip():
        raise RuntimeError(
            f"CFBundleShortVersionString must be a nonempty string, got {type(version_raw).__name__} "
            f"value {version_raw!r} at {app_path}"
        )
    version = version_raw.strip()

    # Validate build is a nonempty string
    if not isinstance(build_raw, str) or not build_raw.strip():
        raise RuntimeError(
            f"CFBundleVersion must be a nonempty string, got {type(build_raw).__name__} "
            f"value {build_raw!r} at {app_path}"
        )
    build = build_raw.strip()

    identity = {
        "bundle_id": actual_bundle_id,
        "version": version,
        "build": build,
        "build_identity": f"{actual_bundle_id}:{version}:{build}",
        "app_path": str(app_path),
    }

    if compute_digest is not None:
        identity["bundle_sha256"] = compute_digest(app_path)

    return identity


def observe_installed_identity(
    udid: str, bundle_id: str, *, xcrun: str, timeout: float, compute_digest: Callable[[Path], str],
) -> dict[str, str]:
    installed = query_installed_app_path(udid, bundle_id, xcrun=xcrun, timeout=min(30, timeout))
    if installed is None:
        raise RuntimeError(f"Cannot find actual installed app for {bundle_id} on {udid}")
    return {
        **validate_installed_identity(installed, bundle_id, compute_digest=compute_digest),
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }


def bind_installed_observations(
    before: dict[str, str], after: dict[str, str], *, app: Path, requested_sha256: str,
    artifact_validation: bool = False,
) -> dict[str, Any]:
    for field, label in (
        ("app_path", "path"),
        ("bundle_sha256", "bundle digest"),
        ("build_identity", "build metadata"),
    ):
        if before[field] != after[field]:
            raise RuntimeError(f"Installed app identity changed during capture ({label} changed during capture)")
    phase = "artifact_validation" if artifact_validation else "screenshot"
    return {
        "requested_app_path": str(app),
        "requested_bundle_sha256": requested_sha256,
        "actual_installed_app_path": after["app_path"],
        "actual_installed_bundle_sha256": after["bundle_sha256"],
        f"before_{phase}": before,
        f"after_{phase}": after,
        "binding_stable": True,
        "binding_method": ("foreground_receipt_artifact_double_check" if artifact_validation
                           else "foreground_receipt_double_check"),
    }
