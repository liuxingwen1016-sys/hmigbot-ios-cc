#!/usr/bin/env python3
"""Preflight the target bundle identity against the local signing profile.

HarmonyOS signing profiles bind the selected app bundle name. The read-only
report keeps the source identity and checks the target profile binding.
"""
from __future__ import annotations

import argparse
import json
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1


def _json5_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def read_bundle_name(app_json: Path) -> str | None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'i2h-spec/scripts'))
    from ios_bundle_identity import bundle_span
    text = _json5_text(app_json)
    start, end = bundle_span(text)
    token = text[start:end]
    value = json.loads(token) if token.startswith('"') else token[1:-1]
    return value if literal_bundle_id(value) else None


def read_signing_profile(build_profile: Path) -> Path | None:
    text = _json5_text(build_profile)
    match = re.search(r"\"profile\"\s*:\s*\"([^\"]+)\"", text)
    if not match:
        return None
    return Path(match.group(1)).expanduser()


def literal_bundle_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9.-]+", value) is not None


def source_bundle_id(source_root: Path) -> str | None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'i2h-spec/scripts'))
    from ios_bundle_identity import Source, resolve_source
    if Source(source_root).discover('project.pbxproj'):
        return resolve_source(source_root)['source_bundle_id']
    candidates = set()
    for path in sorted(source_root.rglob("Info.plist")):
        try:
            with path.open("rb") as handle:
                value = plistlib.load(handle).get("CFBundleIdentifier")
            if literal_bundle_id(value):
                candidates.add(value)
        except (OSError, plistlib.InvalidFileException, ValueError):
            continue
    pattern = re.compile(r"PRODUCT_BUNDLE_IDENTIFIER\s*=\s*([^\s#]+)")
    for path in sorted(source_root.rglob("*.xcconfig")):
        try:
            match = pattern.search(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            continue
        if match:
            value = match.group(1).strip().strip('"')
            if literal_bundle_id(value):
                candidates.add(value)
    return next(iter(candidates)) if len(candidates) == 1 else None


def profile_bundle_name(profile: Path, *, security_bin: str = "security") -> tuple[str | None, str | None]:
    if not profile.is_file():
        return None, "signing profile file not found"
    commands = (
        [security_bin, "cms", "-D", "-i", str(profile)],
        # Verify the signed CMS content without requiring a local trust chain.
        # Package signing and device installation are separate checks.
        ["openssl", "cms", "-verify", "-inform", "DER", "-in", str(profile), "-noverify"],
    )
    diagnostics = []
    for command in commands:
        if shutil.which(command[0]) is None:
            diagnostics.append(f"{command[0]} command not available")
            continue
        try:
            result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            diagnostics.append(f"{command[0]}: {exc}")
            continue
        if result.returncode == 0:
            return bundle_name_from_payload(result.stdout)
        diagnostics.append((result.stderr or f"{command[0]} cms failed").strip())
    return None, " | ".join(diagnostics)


def bundle_name_from_payload(content: str) -> tuple[str | None, str | None]:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        return None, f"invalid signing profile payload: {exc}"
    bundle = payload.get("bundle-info") if isinstance(payload, dict) else None
    value = bundle.get("bundle-name") if isinstance(bundle, dict) else None
    if not isinstance(value, str) or not value:
        return None, "signing profile has no bundle-info.bundle-name"
    return value, None


def approved_target_bundle_id(root: Path) -> str | None:
    path = root / ".migbot/config.json"
    if not path.is_file():
        return None
    if not path.resolve().is_relative_to(root):
        raise ValueError("migration identity config must stay inside the project")
    config = json.loads(path.read_bytes())
    if not isinstance(config, dict):
        raise ValueError("invalid migration identity config")
    if "target_bundle_id" not in config:
        return None
    target = config["target_bundle_id"]
    if config.get("confirmed") is not True or not literal_bundle_id(target):
        raise ValueError("target_bundle_id requires a confirmed literal target identity")
    return target


def evaluate(
    project_root: Path | str,
    *,
    source_root: Path | str | None = None,
    source_id: str | None = None,
    security_bin: str = "security",
) -> dict[str, Any]:
    root = Path(project_root).expanduser().resolve()
    app_json = root / "AppScope/app.json5"
    build_profile = root / "build-profile.json5"
    target_id = read_bundle_name(app_json) if app_json.is_file() else None
    approved_target_id = approved_target_bundle_id(root)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'i2h-spec/scripts'))
    from ios_bundle_identity import enabled, load
    source_policy = load(root) if enabled(root) else None
    if source_policy:
        if source_id and source_id != source_policy['source_bundle_id']:
            raise ValueError('source override contradicts the bound iOS application identity')
        if source_root and Path(source_root).resolve() != Path(source_policy['source_root']):
            raise ValueError('source root differs from bound identity')
        source_id = source_policy['source_bundle_id']
    profile = read_signing_profile(build_profile) if build_profile.is_file() else None
    source_id = source_id or (source_bundle_id(Path(source_root).expanduser().resolve()) if source_root else None)
    source_unresolved = (source_root is not None or source_id is not None or approved_target_id is not None) and not literal_bundle_id(source_id)
    if source_unresolved:
        source_id = None
    profile_id, profile_issue = profile_bundle_name(profile, security_bin=security_bin) if profile else (None, "signing profile path not found")

    issues: list[str] = []
    if not target_id:
        issues.append("target bundleName is missing")
    if profile_issue:
        issues.append(profile_issue)
    if source_unresolved:
        issues.append("source bundle identity unresolved; pass the selected Xcode target's resolved PRODUCT_BUNDLE_IDENTIFIER via --source-bundle-id")
    if approved_target_id and target_id != approved_target_id:
        issues.append("target bundleName differs from the confirmed target_bundle_id")
    if not approved_target_id and source_id and target_id and source_id != target_id:
        issues.append("target bundleName differs from source CFBundleIdentifier")
    if target_id and profile_id and target_id != profile_id:
        issues.append("target bundleName differs from signing profile bundle-name")
    verified_source_example = bool(source_policy and source_policy['identity_origin'] == 'ios-source'
                                   and target_id == source_id)
    if target_id and target_id.startswith("com.example.") and not verified_source_example:
        issues.append("target bundleName is still a template example identity")

    profile_matches_target = bool(target_id and profile_id and target_id == profile_id)
    matches_approval = approved_target_id is None or target_id == approved_target_id
    status = "PASS" if profile_matches_target and not issues else "identity_signing_pending"
    return {
        "schema_version": SCHEMA_VERSION,
        "gate": "i2h-execute.identity-signing-preflight",
        "identity_status": status,
        # Legacy diagnostic installs use the exact app/profile match. A
        # confirmed target also limits diagnostic installs to that identity.
        "signed_install_allowed": profile_matches_target and matches_approval and (
            source_policy is None or target_id == source_policy['expected_bundle_id']),
        "unsigned_compile_allowed": True,
        "source_bundle_id": source_id,
        **({'bundle_identity': source_policy} if source_policy else {}),
        "target_bundle_name": target_id,
        **({"approved_target_bundle_id": approved_target_id} if approved_target_id else {}),
        "signing_profile_path": str(profile) if profile else None,
        "signing_profile_bundle_name": profile_id,
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--source-root")
    parser.add_argument("--source-bundle-id")
    parser.add_argument("--security-bin", default="security")
    parser.add_argument("--output-json", required=True)
    args = parser.parse_args(argv)
    try:
        result = evaluate(
            args.project_root,
            source_root=args.source_root,
            source_id=args.source_bundle_id,
            security_bin=args.security_bin,
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = {'schema_version': SCHEMA_VERSION, 'gate': 'i2h-execute.identity-signing-preflight',
                  'identity_status': 'identity_signing_pending', 'signed_install_allowed': False,
                  'unsigned_compile_allowed': True, 'issues': [str(exc)]}
    output = Path(args.output_json).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["identity_status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
