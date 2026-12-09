#!/usr/bin/env python3
"""Capture an iOS Simulator screenshot and accessibility JSON evidence.

The runner owns the deterministic simulator steps. Accessibility trees are
provided by an XCTest/XCUITest helper through ``--accessibility-command`` or
an already-produced JSON file through ``--accessibility-json``. The runner
never fabricates an accessibility tree when that evidence is unavailable.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence


SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from runtime_view import atomic_json, normalize  # noqa: E402
from ios_evidence_protocol import bundle_identity, sha256_file, source_identity  # noqa: E402
from ios_installed_identity import bind_installed_observations, observe_installed_identity  # noqa: E402
from ios_xctest_accessibility import xcode_project_arguments  # noqa: E402


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_command(command: Sequence[str], *, timeout: float, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def choose_device(xcrun: str, requested: str | None) -> str:
    if requested:
        return requested
    payload = json.loads(run_command([xcrun, "simctl", "list", "devices", "available", "-j"], timeout=30).stdout)
    devices = payload.get("devices", {})
    candidates: list[dict[str, Any]] = []
    for runtime, rows in devices.items():
        if "iOS" not in runtime or not isinstance(rows, list):
            continue
        candidates.extend(row for row in rows if isinstance(row, dict) and "iPhone" in row.get("name", ""))
    booted = next((row for row in candidates if row.get("state") == "Booted" and row.get("udid")), None)
    selected = booted or next((row for row in candidates if row.get("udid")), None)
    if not selected:
        raise RuntimeError("no available iPhone Simulator found")
    return str(selected["udid"])


def ensure_booted(xcrun: str, device: str, timeout: int) -> None:
    state = run_command([xcrun, "simctl", "list", "devices", "-j"], timeout=30).stdout
    payload = json.loads(state)
    current = next(
        (
            row
            for rows in payload.get("devices", {}).values()
            if isinstance(rows, list)
            for row in rows
            if isinstance(row, dict) and row.get("udid") == device
        ),
        None,
    )
    if not current:
        raise RuntimeError(f"Simulator not found: {device}")
    if current.get("state") != "Booted":
        run_command([xcrun, "simctl", "boot", device], timeout=timeout)
    run_command([xcrun, "simctl", "bootstatus", device, "-b"], timeout=timeout)


def find_app(derived_data: Path, explicit: str | None) -> Path:
    if explicit:
        app = Path(explicit).expanduser().resolve()
        if not app.is_dir():
            raise RuntimeError(f"app bundle not found: {app}")
        return app
    apps = sorted(derived_data.glob("Build/Products/*-iphonesimulator/*.app"))
    if not apps:
        raise RuntimeError(f"no Simulator .app found below {derived_data}")
    return apps[0]


def bundle_id(app: Path, explicit: str | None) -> str:
    if explicit:
        return explicit
    info = app / "Info.plist"
    if not info.is_file():
        raise RuntimeError(f"Info.plist not found in app bundle: {app}")
    with info.open("rb") as handle:
        payload = plistlib.load(handle)
    value = payload.get("CFBundleIdentifier")
    if not value:
        raise RuntimeError(f"CFBundleIdentifier missing from {info}")
    return str(value)


def app_identity(app: Path, identifier: str) -> dict[str, str]:
    version = ""
    build = ""
    info = app / "Info.plist"
    if info.is_file():
        with info.open("rb") as handle:
            payload = plistlib.load(handle)
        version = str(payload.get("CFBundleShortVersionString", ""))
        build = str(payload.get("CFBundleVersion", ""))
    return {
        "bundle_id": identifier,
        "version": version,
        "build": build,
        "build_identity": f"{identifier}:{version}:{build}",
    }


def update_snapshot_meta(output_dir: Path, page_id: str, state_id: str, normalized: dict[str, Any]) -> Path | None:
    if output_dir.parent.name != "states":
        return None
    snapshot_root = output_dir.parent.parent
    meta_path = snapshot_root / "meta.json"
    meta: dict[str, Any] = {}
    if meta_path.is_file():
        try:
            value = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                meta = value
        except json.JSONDecodeError:
            meta = {}
    normalized_status = normalized.get("status")
    state_evidence = {
        "status": normalized_status if normalized_status in {"blocked", "captured", "audited"} else ("audited" if not normalized.get("warnings") else "captured"),
        "page_id": page_id,
        "state": state_id,
        "state_id": state_id,
        "captured_at": normalized.get("captured_at"),
        "device": normalized.get("device", {}),
        "device_id": normalized.get("device", {}).get("udid"),
        "app": normalized.get("app", {}),
        "app_identity": normalized.get("app", {}).get("bundle_id"),
        "build_identity": normalized.get("app", {}).get("build_identity"),
        "png_path": (output_dir / "ios-runtime.png").relative_to(snapshot_root).as_posix(),
        "png_sha256": normalized.get("screenshot_sha256"),
        "ui_json_path": (output_dir / "ios-accessibility.json").relative_to(snapshot_root).as_posix(),
        "ui_json_sha256": normalized.get("ui_json_sha256"),
        "source_platform": "ios",
    }
    if normalized.get("blocked_reason"):
        state_evidence["blocked_reason"] = normalized["blocked_reason"]
    if "appearance_context" in normalized:
        state_evidence.update(
            appearance_context=normalized["appearance_context"],
            foreground_receipt_path=(output_dir / "foreground-receipt.json").relative_to(snapshot_root).as_posix(),
            foreground_receipt_sha256=normalized["foreground_receipt_sha256"],
        )
    by_state = meta.get("runtime_evidence_by_state")
    if not isinstance(by_state, dict):
        by_state = {}
    by_state[state_id] = state_evidence
    meta.update({"page_id": page_id, "runtime_evidence_by_state": by_state})
    meta.setdefault("runtime_evidence", state_evidence)
    atomic_json(meta_path, meta)
    return meta_path


def copy_accessibility_json(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise RuntimeError(f"accessibility JSON not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def _observed_appearance(receipt: dict[str, Any]) -> dict[str, str] | None:
    if "appearance_context" not in receipt:
        return None
    context = receipt["appearance_context"]
    if (
        not isinstance(context, dict)
        or context.keys() - {"color_scheme", "app_mode"}
        or context.get("color_scheme") not in ("light", "dark")
        or ("app_mode" in context and context["app_mode"] not in ("system", "light", "dark"))
    ):
        raise RuntimeError("invalid appearance_context in XCTest foreground receipt")
    return context


def validate_foreground_receipt(path: Path, *, bundle_id: str, page_id: str, state_id: str) -> dict[str, Any]:
    """Validate the same-run XCTest readiness receipt before taking a screenshot."""
    if not path.is_file():
        raise RuntimeError(f"foreground receipt not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid foreground receipt: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"invalid foreground receipt object: {path}")
    expected = {
        "schema": "hmigbot-ios-foreground-receipt/1",
        "bundle_id": bundle_id,
        "page_id": page_id,
        "state_id": state_id,
        "state": "runningForeground",
        "ready": True,
    }
    mismatches = [
        f"{key}={payload.get(key)!r} expected {value!r}"
        for key, value in expected.items()
        if payload.get(key) != value
    ]
    if mismatches:
        raise RuntimeError("foreground receipt mismatch: " + ", ".join(mismatches))
    _observed_appearance(payload)
    return payload


def write_foreground_ack(path: Path, *, bundle_id: str, page_id: str, state_id: str, screenshot: Path) -> dict[str, Any]:
    """Publish an atomic same-run screenshot acknowledgement for XCTest.

    The external probe keeps the app alive after writing its receipt.  This
    acknowledgement is the release signal that lets XCTest return without
    tearing down the foreground app before ``simctl io screenshot`` completes.
    """
    payload = {
        "schema": "hmigbot-ios-foreground-ack/1",
        "bundle_id": bundle_id,
        "page_id": page_id,
        "state_id": state_id,
        "screenshot_sha256": sha256_file(screenshot),
        "captured_at": utc_now(),
    }
    atomic_json(path, payload)
    return payload


def capture(args: argparse.Namespace) -> dict[str, Any]:
    navigation = args.navigation_json or ""
    if navigation:
        if not navigation.lstrip().startswith("{"):
            navigation = Path(navigation).expanduser().read_text(encoding="utf-8")
        parsed_navigation = json.loads(navigation)
        if not isinstance(parsed_navigation, dict) or not isinstance(parsed_navigation.get("steps"), list):
            raise RuntimeError("navigation JSON must be an object with a steps array")
    project_root = Path(args.project_root).expanduser().resolve()
    project = Path(args.project).expanduser()
    if not project.is_absolute():
        project = project_root / project
    project = project.resolve()
    project_arguments = xcode_project_arguments(project)
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    xcrun = args.xcrun
    if args.require_device_id and not args.device_id:
        raise RuntimeError("exact simulator UDID is required when --require-device-id is set")
    device = choose_device(xcrun, args.device_id)
    derived_data = Path(args.derived_data).expanduser().resolve()
    source_root = Path(args.source_root).expanduser().resolve() if args.source_root else None
    source_sha256 = source_identity(source_root) if source_root else None

    plan = {
        "project_root": str(project_root),
        "project": str(project),
        "scheme": args.scheme,
        "device_id": device,
        "derived_data": str(derived_data),
        "page_id": args.page_id,
        "state_id": args.state_id,
        "output_dir": str(output_dir),
        "source_sha256": source_sha256,
        "scenario_id": args.scenario_id,
        "configuration_id": args.configuration_id,
        "checkpoint_id": args.checkpoint_id,
    }
    if args.dry_run:
        return {"status": "dry_run", "plan": plan}

    ensure_booted(xcrun, device, args.timeout)
    if not args.skip_build:
        run_command(
            [
                "xcodebuild",
                *project_arguments,
                "-scheme",
                args.scheme,
                "-configuration",
                args.configuration,
                "-destination",
                f"platform=iOS Simulator,id={device}",
                "-derivedDataPath",
                str(derived_data),
                "build",
            ],
            timeout=args.timeout,
        )

    app = find_app(derived_data, args.app_path)
    app_bundle_id = bundle_id(app, args.bundle_id)
    identity = app_identity(app, app_bundle_id)
    identity["bundle_sha256"] = bundle_identity(app)
    run_command([xcrun, "simctl", "install", device, str(app)], timeout=args.timeout)
    run_command([xcrun, "simctl", "launch", device, app_bundle_id], timeout=args.timeout)

    ui_json = output_dir / "ios-accessibility.json"
    screenshot = output_dir / "ios-runtime.png"
    foreground_receipt = output_dir / "foreground-receipt.json"
    foreground_ack = output_dir / "foreground-capture-ack.json"
    receipt_payload: dict[str, Any] | None = None
    build_binding: dict[str, Any] | None = None
    (output_dir / "manifest.json").unlink(missing_ok=True)
    foreground_receipt.unlink(missing_ok=True)
    foreground_ack.unlink(missing_ok=True)
    if args.accessibility_json:
        ui_json.unlink(missing_ok=True)
        copy_accessibility_json(Path(args.accessibility_json).expanduser().resolve(), ui_json)
    elif args.accessibility_command:
        # XCTest tears down the app after the test returns.  Capture as soon as
        # the helper publishes the accessibility tree so the screenshot still
        # belongs to the target page instead of SpringBoard.
        ui_json.unlink(missing_ok=True)
        screenshot.unlink(missing_ok=True)
        foreground_receipt.unlink(missing_ok=True)
        foreground_ack.unlink(missing_ok=True)
        command_env = os.environ.copy()
        command_env.update(
            {
                "I2H_SIMULATOR_UDID": device,
                "I2H_BUNDLE_ID": app_bundle_id,
                "I2H_UI_JSON_OUT": str(ui_json),
                "I2H_PAGE_ID": args.page_id,
                "I2H_STATE_ID": args.state_id,
                # XCTest runners reliably inherit TEST_RUNNER_* values.
                "TEST_RUNNER_I2H_SIMULATOR_UDID": device,
                "TEST_RUNNER_I2H_BUNDLE_ID": app_bundle_id,
                "TEST_RUNNER_I2H_UI_JSON_OUT": str(ui_json),
                "TEST_RUNNER_I2H_PAGE_ID": args.page_id,
                "TEST_RUNNER_I2H_STATE_ID": args.state_id,
                "I2H_NAVIGATION_JSON": navigation,
                "TEST_RUNNER_I2H_NAVIGATION_JSON": navigation,
                "I2H_FOREGROUND_RECEIPT_OUT": str(foreground_receipt),
                "TEST_RUNNER_I2H_FOREGROUND_RECEIPT_OUT": str(foreground_receipt),
                "I2H_FOREGROUND_CAPTURE_ACK_OUT": str(foreground_ack),
                "TEST_RUNNER_I2H_FOREGROUND_CAPTURE_ACK_OUT": str(foreground_ack),
                "I2H_FOREGROUND_ACK_TIMEOUT": str(min(args.timeout, 60)),
                "TEST_RUNNER_I2H_FOREGROUND_ACK_TIMEOUT": str(min(args.timeout, 60)),
            }
        )
        log_path = output_dir / "accessibility-command.log"
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                ["/bin/zsh", "-lc", args.accessibility_command],
                env=command_env,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
            )
            deadline = time.monotonic() + args.timeout
            try:
                while process.poll() is None:
                    if time.monotonic() > deadline:
                        raise RuntimeError(f"accessibility command timed out after {args.timeout}s")
                    if build_binding is None and ui_json.is_file() and foreground_receipt.is_file():
                        receipt_payload = validate_foreground_receipt(
                            foreground_receipt,
                            bundle_id=app_bundle_id,
                            page_id=args.page_id,
                            state_id=args.state_id,
                        )
                        time.sleep(0.25)
                        before = observe_installed_identity(
                            device, app_bundle_id, xcrun=xcrun, timeout=max(0, deadline - time.monotonic()),
                            compute_digest=bundle_identity,
                        )
                        run_command(
                            [xcrun, "simctl", "io", device, "screenshot", str(screenshot)],
                            timeout=max(0, deadline - time.monotonic()),
                        )
                        after = observe_installed_identity(
                            device, app_bundle_id, xcrun=xcrun, timeout=max(0, deadline - time.monotonic()),
                            compute_digest=bundle_identity,
                        )
                        build_binding = bind_installed_observations(
                            before, after, app=app, requested_sha256=identity["bundle_sha256"],
                        )
                        write_foreground_ack(
                            foreground_ack,
                            bundle_id=app_bundle_id,
                            page_id=args.page_id,
                            state_id=args.state_id,
                            screenshot=screenshot,
                        )
                    time.sleep(0.05)
            except BaseException:
                if process.poll() is None:
                    process.kill()
                raise
            finally:
                process.wait(timeout=30)
            if process.returncode != 0:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
                raise RuntimeError(f"accessibility command failed with exit {process.returncode}:\n{tail}")
    else:
        raise RuntimeError("accessibility evidence is required. Pass --accessibility-json or --accessibility-command")
    if not ui_json.is_file():
        raise RuntimeError(f"accessibility command did not create {ui_json}")
    if args.accessibility_json:
        run_command([xcrun, "simctl", "io", device, "screenshot", str(screenshot)], timeout=args.timeout)
    elif build_binding is None:
        raise RuntimeError("XCTest command exited before the same-run foreground capture was acknowledged")

    return write_capture_evidence(args, output_dir=output_dir, device=device, app=app, identity=identity,
                                  source_sha256=source_sha256, receipt_payload=receipt_payload,
                                  build_binding=build_binding)


def write_capture_evidence(
    args: argparse.Namespace, *, output_dir: Path, device: str, app: Path, identity: dict[str, str],
    source_sha256: str | None, receipt_payload: dict[str, Any] | None, build_binding: dict[str, Any] | None,
) -> dict[str, Any]:
    ui_json = output_dir / "ios-accessibility.json"
    screenshot = output_dir / "ios-runtime.png"
    foreground_receipt = output_dir / "foreground-receipt.json"
    foreground_ack = output_dir / "foreground-capture-ack.json"
    appearance = _observed_appearance(receipt_payload) if receipt_payload is not None else None
    if appearance is not None:
        observed = validate_foreground_receipt(
            foreground_receipt, bundle_id=identity["bundle_id"], page_id=args.page_id, state_id=args.state_id
        )
        if observed != receipt_payload:
            raise RuntimeError("XCTest foreground receipt changed during appearance capture")
    if receipt_payload is not None and build_binding is None:
        raise RuntimeError("Foreground capture requires stable actual installed app identity")
    app_info = {**identity, "app_path": str(app)}
    if build_binding is not None:
        after_key = ("after_artifact_validation" if "after_artifact_validation" in build_binding
                     else "after_screenshot")
        app_info = {
            **build_binding[after_key],
            "requested_app_path": build_binding["requested_app_path"],
            "requested_bundle_sha256": build_binding["requested_bundle_sha256"],
        }
    ui_payload = json.loads(ui_json.read_text(encoding="utf-8"))
    captured_nodes = ui_payload.get("nodes", []) if isinstance(ui_payload, dict) else []
    raw = {
        "schema_version": 2,
        "page_id": args.page_id,
        "state_id": args.state_id,
        "captured_at": utc_now(),
        "device": {"udid": device},
        "app": app_info,
        "evidence_identity": {
            "platform": "ios",
            "page_id": args.page_id,
            "state_id": args.state_id,
            "scenario_id": args.scenario_id,
            "configuration_id": args.configuration_id,
            "checkpoint_id": args.checkpoint_id,
            "source_sha256": source_sha256,
            "build_sha256": app_info.get("bundle_sha256"),
            "device_udid": device,
        },
        "screenshot": screenshot.name,
        "ui_json": ui_json.name,
        "nodes": captured_nodes,
    }
    if build_binding is not None:
        raw["build_binding"] = build_binding
    if receipt_payload is not None:
        raw["foreground_receipt"] = foreground_receipt.name
        raw["foreground_ack"] = foreground_ack.name
        if receipt_payload.get("launch_mode"):
            raw["launch_mode"] = receipt_payload["launch_mode"]
        if appearance is not None:
            raw["appearance_context"] = appearance
    if isinstance(ui_payload, dict) and not captured_nodes and isinstance(ui_payload.get("debug_description"), str):
        raw["debug_description"] = ui_payload["debug_description"]
    raw_path = output_dir / "capture.json"
    atomic_json(raw_path, raw)
    normalized = normalize(raw_path)
    if appearance is not None:
        normalized["appearance_context"] = appearance
    normalized_path = output_dir / "runtime-evidence.json"
    atomic_json(normalized_path, normalized)
    snapshot_meta = update_snapshot_meta(output_dir, args.page_id, args.state_id, normalized)
    manifest = {
        "schema": "hmigbot-ios-ui-evidence/1",
        "status": "audited" if not normalized["warnings"] else "captured",
        "page_id": args.page_id,
        "state_id": args.state_id,
        "runtime_evidence": normalized,
        "png_path": screenshot.name,
        "ui_json_path": ui_json.name,
        "png_sha256": normalized.get("screenshot_sha256"),
        "ui_json_sha256": normalized.get("ui_json_sha256"),
        "identity": {
            **normalized.get("evidence_identity", {}),
            "screenshot_sha256": normalized.get("screenshot_sha256"),
            "ui_json_sha256": normalized.get("ui_json_sha256"),
            "foreground_receipt_sha256": normalized.get("foreground_receipt_sha256"),
            "foreground_ack_sha256": normalized.get("foreground_ack_sha256"),
        },
        "artifacts": {
            "screenshot": {"path": screenshot.name, "sha256": normalized.get("screenshot_sha256")},
            "ui_json": {"path": ui_json.name, "sha256": normalized.get("ui_json_sha256")},
        },
    }
    if build_binding is not None:
        manifest["build_binding"] = build_binding
    if receipt_payload is not None:
        if "launch_mode" in raw:
            manifest["launch_mode"] = raw["launch_mode"]
        manifest["artifacts"]["foreground_receipt"] = {
            "path": foreground_receipt.name,
            "sha256": normalized.get("foreground_receipt_sha256"),
        }
        manifest["artifacts"]["foreground_ack"] = {
            "path": foreground_ack.name,
            "sha256": normalized.get("foreground_ack_sha256"),
        }
    atomic_json(output_dir / "manifest.json", manifest)
    return {
        "status": "captured",
        "manifest": str(output_dir / "manifest.json"),
        "snapshot_meta": str(snapshot_meta) if snapshot_meta else None,
        "warnings": normalized["warnings"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--project", required=True, help="explicit .xcodeproj or .xcworkspace path, relative to project root or absolute; no sibling inference")
    parser.add_argument("--scheme", required=True)
    parser.add_argument("--configuration", default="Debug")
    parser.add_argument("--device-id")
    parser.add_argument("--require-device-id", action="store_true", help="reject automatic device selection")
    parser.add_argument("--xcrun", default="xcrun")
    parser.add_argument("--derived-data", default="build/i2h-derived-data")
    parser.add_argument("--app-path")
    parser.add_argument("--bundle-id")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--page-id", required=True)
    parser.add_argument("--state-id", default="normal")
    parser.add_argument("--source-root", help="current read-only iOS source root for evidence binding")
    parser.add_argument("--scenario-id", default="default")
    parser.add_argument("--configuration-id", default="Debug")
    parser.add_argument("--checkpoint-id", help="explicit XCTest/Hypium checkpoint identity")
    parser.add_argument("--accessibility-json")
    parser.add_argument("--accessibility-command")
    parser.add_argument("--navigation-json", help="inline JSON or a JSON file with navigation steps for XCTest")
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args(argv)
    if not args.checkpoint_id:
        args.checkpoint_id = f"{args.page_id}:{args.state_id}"
    try:
        result = capture(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError, plistlib.InvalidFileException) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
