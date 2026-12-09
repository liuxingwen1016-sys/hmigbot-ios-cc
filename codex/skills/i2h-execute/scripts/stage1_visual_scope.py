from lib.stage1_visual_scope import *
from lib.stage1_visual_scope import build_scope, main
from lib.ios_stage1_scope import build_scope_from_inventory, has_inventory_authority
import json
import sys
from pathlib import Path
from _launcher import dispatch


def _is_ios(argv):
    return has_inventory_authority(Path(argv[argv.index('--project-root') + 1]).expanduser())


if __name__ == '__main__':
    argv = sys.argv[1:]
    if '--help' in argv or ('--project-root' in argv and _is_ios(argv)):
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument('--project-root', required=True)
        parser.add_argument('--out', required=True)
        parser.add_argument('--wiring-dir')
        parser.add_argument('--inputs-index')
        args = parser.parse_args(argv)
        try:
            result = build_scope_from_inventory(Path(args.project_root), args.wiring_dir)
        except (OSError, ValueError) as exc:
            print(f"stage1_visual_scope BLOCKED: {exc}", file=sys.stderr)
            raise SystemExit(2) from None
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        raise SystemExit(0 if result.get('status') == 'READY' else 2)
    raise SystemExit(dispatch('stage1_visual_scope', fallback=main))
