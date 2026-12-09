"""Launch the bundled Android source helper when invoked as a script."""

import os
from pathlib import Path
import platform
import subprocess
import sys


def bundled_binary() -> Path | None:
    system = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(platform.system())
    if system is None:
        return None
    architecture = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    name = "_entry.exe" if system == "windows" else "_entry.bin"
    return Path(os.path.abspath(__file__)).parent / "bin" / f"{system}-{architecture}" / "_entry.dist" / name


def main() -> int:
    binary = bundled_binary()
    if binary is None:
        print(f"unsupported platform: {platform.system()}", file=sys.stderr)
        return 2
    target = binary.parent.parent.name
    if not binary.is_file():
        print(f"no bundled binary for {target} at {binary}", file=sys.stderr)
        return 2
    if target.startswith("macos-"):
        try:
            subprocess.run(["xattr", "-dr", "com.apple.quarantine", binary.parent],
                           check=False, capture_output=True)
        except OSError:
            pass
    os.environ.setdefault("ARKTS_SKILL_DIR", str(Path(os.path.abspath(__file__)).parent))
    command = [str(binary), "android_source", *sys.argv[1:]]
    if target.startswith("windows-"):
        return subprocess.run(command).returncode
    os.execv(binary, command)


if __name__ == "__main__":
    sys.exit(main())
