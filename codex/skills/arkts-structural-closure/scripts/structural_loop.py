# Launch the original structural engine from the bundled platform distribution.
import os
import platform
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_OS = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}.get(platform.system())
_ARCH = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
if _OS is None:
    sys.stderr.write("unsupported platform: %s\n" % platform.system())
    sys.exit(2)
_DIST = os.path.join(_HERE, "bin", "%s-%s" % (_OS, _ARCH), "_entry.dist")
# Nuitka names the standalone binary <name>.exe on Windows, <name>.bin elsewhere.
_EXE = os.path.join(_DIST, "_entry" + (".exe" if _OS == "windows" else ".bin"))
if not os.path.exists(_EXE):
    sys.stderr.write("no bundled binary for %s-%s at %s\n" % (_OS, _ARCH, _EXE))
    sys.exit(2)
if _OS == "macos":  # idempotent; failure must not block execution
    try:
        subprocess.run(["xattr", "-dr", "com.apple.quarantine", _DIST],
                       check=False, capture_output=True)
    except OSError:
        pass
os.environ.setdefault("ARKTS_SKILL_DIR", _HERE)  # let bundled lib modules locate the real scripts/ dir
if sys.argv[1:2] == ["iterate"]:
    sys.path.insert(0, _HERE)
    from ios_fv_scope import scoped_iteration
    _scoped = scoped_iteration(_EXE, sys.argv[1:])
    if _scoped is not None:
        sys.exit(_scoped)
    from loop_comparison import run_native_iteration
    sys.exit(run_native_iteration(_EXE, sys.argv[1:]))
elif sys.argv[1:2] == ["finalize"]:
    sys.path.insert(0, _HERE)
    from ios_fv_scope import require_current_finalization
    try:
        require_current_finalization(sys.argv[2:])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as error:
        sys.stderr.write("FV-1 finalization blocked: %s\n" % error)
        sys.exit(3)
_argv = [_EXE, "structural_loop", *sys.argv[1:]]
if _OS == "windows":
    sys.exit(subprocess.run(_argv).returncode)
os.execv(_EXE, _argv)
