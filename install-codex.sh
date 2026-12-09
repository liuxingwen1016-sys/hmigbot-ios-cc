#!/usr/bin/env bash
set -e

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -B "$root/codex-adapter/scripts/install.py" "$@"
