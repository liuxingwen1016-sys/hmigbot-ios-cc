#!/usr/bin/env python3
"""Bind an observed ArkUI navigation avoid area to a verified native capture."""
import argparse
import json
from pathlib import Path

from lib.ios_global_layout import read_bottom_log
from lib.ios_stage1_visual_gate import _checked_json, _checked_ref, _index
from lib.ios_ui_delivery_gate import _project_file
from lib.ios_ui_dispatch import digest, json_bytes, sha256
from lib.stage1_visual_report import preflight_capture, reference
from lib.visual_review_reuse import image_dimensions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, required=True)
    parser.add_argument('--scope', required=True)
    parser.add_argument('--capture', required=True)
    parser.add_argument('--comparison-id', required=True)
    parser.add_argument('--native-log', required=True, help='window telemetry log, relative to spec/')
    parser.add_argument('--out', required=True, help='new record, relative to spec/')
    args = parser.parse_args()
    try:
        root = args.project_root.resolve()
        scope_path = _project_file(root, args.scope)
        scope_bytes = scope_path.read_bytes()
        scope = json.loads(scope_bytes)
        capture = json.loads(_project_file(root, args.capture).read_bytes())
        if (capture.get('capture_contract') != 'native-arrival-v1'
                or digest(capture.get('scope_sha256')) != sha256(scope_bytes)):
            raise ValueError('bottom inset requires the approved native capture index')
        pair, = (row for row in scope['pairs'] if any(
            frame['comparison_id'] == args.comparison_id for frame in row['comparisons']))
        pair_id = pair['pair_id']
        captured = _index(capture['pairs'], 'pair_id')
        ready, _, _ = preflight_capture(root, scope_path, scope, {pair_id: captured[pair_id]}, bound=True,
                                        expected_hap=digest(capture['expected_hap_sha256']))
        if pair_id not in ready:
            raise ValueError('bottom inset requires a verified HAP and actual native arrival')
        receipt = _checked_json(root, ready[pair_id]['arrival_receipt'])
        install = _checked_json(root, receipt['install_receipt'])
        frame = _index(ready[pair_id]['frames'], 'comparison_id')[args.comparison_id]
        _, image = _checked_ref(root, frame['harmony_png'])
        run, bundle = receipt['capture_run_id'], pair['target_observation']['bundle']
        log_ref = reference(root, args.native_log)
        _, log = _checked_ref(root, log_ref)
        telemetry = read_bottom_log(log, run, bundle, args.comparison_id)
        width, height = image_dimensions(image)
        inset = telemetry.get('inset_px')
        if telemetry.get('display_px') != [width, height] or type(inset) is not int or not 0 <= inset <= 0.15 * height:
            raise ValueError('native bottom inset and captured display differ')
        data = {
            'contract': 'native-bottom-safe-area-v1', 'method': 'window.getWindowAvoidArea(TYPE_NAVIGATION_INDICATOR)',
            'hap_sha256': digest(install['hap_sha256']), 'device_id': receipt['device_id'], 'capture_run_id': run,
            'comparison_id': args.comparison_id, 'display_px': [width, height], 'inset_px': inset, 'log': log_ref,
            'harmony_tree_sha256': digest(frame['harmony_xml']['sha256']),
            'harmony_png_sha256': digest(frame['harmony_png']['sha256']),
        }
        out = _project_file(root / 'spec', args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open('xb') as stream:
            stream.write(json_bytes(data))
        print(json.dumps({'harmony_probe': reference(root, args.out), 'harmony_band_px': [0, height - inset, width, height]}))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(2, f'bottom safe area BLOCKED: {exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
