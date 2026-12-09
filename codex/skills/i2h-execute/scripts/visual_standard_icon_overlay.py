#!/usr/bin/env python3
"""Export a same-scale source, target and overlay from a checked native capture."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from lib.ios_stage1_visual_gate import _checked_ref
from lib.ios_ui_delivery_gate import _project_file
from lib.ios_visual_standard import _box
from lib.stage1_visual_report import _alignment, _index, preflight_capture
from lib.visual_review_reuse import image_dimensions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, required=True)
    parser.add_argument('--scope', required=True)
    parser.add_argument('--capture', required=True)
    parser.add_argument('--comparison-id', required=True)
    parser.add_argument('--icon-id', required=True)
    parser.add_argument('--harmony-px', nargs=4, type=int, required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    try:
        from PIL import Image

        root = args.project_root.resolve()
        scope_path = _project_file(root, args.scope)
        scope = json.loads(scope_path.read_bytes())
        capture = json.loads(_project_file(root, args.capture).read_bytes())
        if capture.get('capture_contract') != 'native-arrival-v1' or (
                capture.get('scope_sha256') != sha256(scope_path.read_bytes()).hexdigest()):
            raise ValueError('icon overlay requires the current bound capture index')
        _, plan = _alignment(root, scope)
        approved = plan['visual_standard']['icons'][args.comparison_id][args.icon_id]
        pair, = (pair for pair in scope['pairs'] if any(
            frame['comparison_id'] == args.comparison_id for frame in pair['comparisons']))
        rows, gaps, _ = preflight_capture(root, scope_path, scope,
                                          _index(capture['pairs'], 'pair_id'), bound=True,
                                          expected_hap=capture['expected_hap_sha256'])
        if pair['pair_id'] in gaps or pair['pair_id'] not in rows:
            raise ValueError('icon overlay requires a verified frame and signed installation')
        frame = _index(rows[pair['pair_id']]['frames'], 'comparison_id')[args.comparison_id]
        ios_path = _project_file(root, pair['baseline']['png_path'])
        ios = ios_path.read_bytes()
        if sha256(ios).hexdigest() != pair['baseline']['png_sha256'].removeprefix('sha256:'):
            raise ValueError('source icon screenshot digest changed')
        _, harmony = _checked_ref(root, frame['harmony_png'])
        sizes = [image_dimensions(ios), image_dimensions(harmony)]
        source_box = _box(approved['source_px'], sizes[0], 'source icon')
        target_box = _box(args.harmony_px, sizes[1], 'target icon')
        source = Image.open(BytesIO(ios)).convert('RGB').crop(source_box)
        target = Image.open(BytesIO(harmony)).convert('RGB').crop(target_box)
        target = target.resize(tuple(max(1, round(target.size[i] * sizes[0][i] / sizes[1][i]))
                                     for i in (0, 1)), Image.Resampling.LANCZOS)
        cell = tuple(max(source.size[i], target.size[i]) + 16 for i in (0, 1))
        left = Image.new('RGB', cell, '#bbb')
        right = Image.new('RGB', cell, '#bbb')
        # Align centers without resizing either crop to the other glyph's dimensions.
        for panel, graphic in ((left, source), (right, target)):
            panel.paste(graphic, tuple((cell[i] - graphic.size[i]) // 2 for i in (0, 1)))
        overlay = Image.new('RGB', (3 * cell[0], cell[1]), '#bbb')
        for i, panel in enumerate((left, right, Image.blend(left, right, 0.5))):
            overlay.paste(panel, (i * cell[0], 0))
        destination = _project_file(root, args.out)
        if destination.suffix.lower() != '.png' or not destination.is_relative_to(root / 'spec'):
            raise ValueError('overlay output must be a new PNG under spec/')
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('xb') as output:
            overlay.save(output, format='PNG')
        print(json.dumps({'comparison_id': args.comparison_id, 'icon_id': args.icon_id,
                          'source_px': source_box, 'harmony_px': target_box,
                          'path': destination.relative_to(root).as_posix(),
                          'sha256': sha256(destination.read_bytes()).hexdigest()}))
    except (ImportError, KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(2, f'visual standard icon overlay: {exc}\n')


if __name__ == '__main__':
    main()
