"""Bind reusable icon artwork and measure tab backdrop contrast."""
from io import BytesIO
import json
import re
from pathlib import Path
from xml.etree import ElementTree

from .ios_alignment import read_ref
from .ios_ui_relationships import _source_tab_capsule, _window_contract, collect_ios, contains_box, hdc_rect
from .visual_review_reuse import image_dimensions


def approved_artwork(root, row, owners, screenshot_digests):
    if (not isinstance(row, dict)
            or set(row) != {'origin', 'ref', 'target_media', 'node_id', 'owner_unit'}
            or row['owner_unit'] not in owners or row['origin'] not in {'app_source', 'licensed_equivalent'}
            or not re.fullmatch(r'[a-z][a-z0-9_]*', row['target_media'])
            or not re.fullmatch(r'i2h-icon-[a-f0-9]{12}', row['node_id'])):
        raise ValueError('reusable artwork must bind its provenance, owner, media name and mounted Image ID')
    ref = row['ref']
    suffix = Path(ref['path']).suffix.lower()
    if ref['sha256'].removeprefix('sha256:') in screenshot_digests or suffix not in {'.png', '.svg'}:
        raise ValueError('reusable icon artwork requires an original PNG or SVG resource')
    raw = read_ref(root, ref)
    if suffix == '.png':
        if not raw.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('icon artwork bytes are not PNG')
        image_dimensions(raw)
    else:
        try:
            tag = ElementTree.fromstring(raw).tag
        except ElementTree.ParseError as exc:
            raise ValueError('icon artwork is not valid SVG') from exc
        if tag not in {'svg', '{http://www.w3.org/2000/svg}svg'}:
            raise ValueError('icon artwork is not SVG')
    return row


def icon_sizes(root, baseline, icons):
    source = {key: read_ref(root, {'path': baseline[f'{key}_path'], 'sha256': baseline[f'{key}_sha256']})
              for key in ('png', 'ui_json')}
    viewport, _ = collect_ios(json.loads(source['ui_json']))
    if viewport is None:
        return {}
    pixels = image_dimensions(source['png'])
    scale = [(viewport[axis + 2] - viewport[axis]) / pixels[axis] for axis in range(2)]
    return {
        ident: [round((row['source_px'][axis + 2] - row['source_px'][axis]) * scale[axis], 4) for axis in range(2)]
        for ident, row in icons.items()
    }


def artwork_size_contract(root, baseline, glyph):
    """Derive the mounted PNG canvas from approved visible ink, preserving transparent padding."""
    from PIL import Image

    size, = icon_sizes(root, baseline, {'glyph': glyph}).values()
    artwork = glyph['artwork']
    if Path(artwork['ref']['path']).suffix.lower() != '.png':
        return {'status': 'RUNTIME_REQUIRED', 'visible_size_pt': size,
                'reason': 'SVG visible ink needs same-state rendering evidence'}
    image_raw = read_ref(root, artwork['ref'])
    with Image.open(BytesIO(image_raw)) as image:
        alpha = image.convert('RGBA').getchannel('A')
        visible = alpha.getbbox()
        if visible is None:
            raise ValueError('approved icon artwork has no visible pixels')
        original = image.size
    screenshot = read_ref(root, {'path': baseline['png_path'], 'sha256': baseline['png_sha256']})
    tree = read_ref(root, {'path': baseline['ui_json_path'], 'sha256': baseline['ui_json_sha256']})
    viewport, _ = collect_ios(json.loads(tree))
    pixels = image_dimensions(screenshot)
    ratios = [original[axis] / (visible[axis + 2] - visible[axis]) for axis in range(2)]
    return {'status': 'SOURCE_BOUND', 'visible_size_pt': size,
            'canvas_size_pt': [size[axis] * ratios[axis] for axis in range(2)],
            'source_pixel_uncertainty_pt': [
                (viewport[axis + 2] - viewport[axis]) / pixels[axis] * ratios[axis] for axis in range(2)],
            'original_canvas_px': list(original), 'original_ink_px': list(visible)}


def check_artwork_delivery(root, source, unit, icons, *, size_contracts=None):
    """Reuse the existing mounted Image gate, then verify output media bytes."""
    from ui_obligation_gate import _icon_media_dirs, _rendered_asset_icons, check_asset_icons
    from .ios_ui_dispatch import digest, sha256

    artwork = {row['node_id']: row for row in icons}
    obligations = {'asset_icon_fidelity': [
        {'icon_id': name, 'source_asset': row['ref']['path'], 'target_media': row['target_media']}
        for name, row in artwork.items()
    ]}
    findings = check_asset_icons(root, source, {**unit, 'source_obligations': obligations}, check_media=False)
    geometry = {}
    _rendered_asset_icons(root, source, unit['output'], geometry=geometry)
    for ident in artwork:
        mounted = geometry.get(ident, [])
        if len(mounted) != 1:
            continue  # The existing mounted-image gate records missing and duplicate bindings.
        dimensions = mounted[0]
        if any(dimensions[axis] is None for axis in ('width', 'height')):
            findings.append({'code': 'approved_icon_size_unverified', 'unit_id': unit['unit_id'],
                             'detail': f'{ident} requires source-bound explicit Image width and height'})
            continue
        if dimensions['geometry_modifiers']:
            findings.append({'code': 'approved_icon_geometry_transform', 'unit_id': unit['unit_id'],
                             'detail': f'{ident} transforms the approved original artwork geometry'})
        for contract in (size_contracts or {}).get(ident, ()):
            if contract['status'] != 'SOURCE_BOUND':
                continue
            if any(abs(dimensions[axis] - contract['canvas_size_pt'][index])
                   > contract['source_pixel_uncertainty_pt'][index] + 0.0001
                   for index, axis in enumerate(('width', 'height'))):
                findings.append({'code': 'approved_icon_source_size_mismatch', 'unit_id': unit['unit_id'],
                                 'detail': f'{ident} does not preserve the approved original visible dimensions'})
                break
    directories = _icon_media_dirs(root, unit['output'])
    for row in artwork.values():
        media = row['target_media']
        suffix = Path(row['ref']['path']).suffix.lower()
        paths = [path for folder in directories for path in folder.glob(f'{media}.*') if path.is_file()]
        if (len(paths) != 1 or paths[0].suffix.lower() != suffix or not paths[0].resolve().is_relative_to(root)
                or sha256(paths[0].read_bytes()) != digest(row['ref']['sha256'])):
            findings.append({'code': 'approved_icon_artwork_mismatch', 'unit_id': unit['unit_id'],
                             'detail': f'app.media.{media} does not bind the approved icon artwork bytes'})
    return findings


_PATCHES = {'exposed_light', 'exposed_dark', 'under_tab_light', 'under_tab_dark'}


def _pixel_box(view, shape, bounds):
    if view is None or not contains_box(view, bounds):
        raise ValueError('tab capsule lies outside the native viewport')
    return [
        round((value - view[axis % 2]) * shape[axis % 2] / (view[axis % 2 + 2] - view[axis % 2]))
        for axis, value in enumerate(bounds)
    ]


def _source_capsule(tree, shape):
    buttons = []
    view, _ = collect_ios(tree, native_tab_buttons=buttons)
    native = _source_tab_capsule(tree, view, buttons)
    if not native:
        raise ValueError('material calibration needs an unambiguous native source capsule')
    return _pixel_box(view, shape, native[1])


def _target_capsule(tree, bundle, identifier):
    native = _window_contract()
    window = native.focused_window(tree, bundle)
    attrs = window['attributes']
    records = native._visible_window_records(window, bundle, attrs.get('hostWindowId'))
    if native._active_modal_index(records) is not None:
        raise ValueError('material calibration requires the tab surface in the active window')
    boxes = [hdc_rect(row['attributes'].get('bounds')) for row in records
             if row['attributes'].get('id') == identifier]
    if len(boxes) != 1 or not boxes[0]:
        raise ValueError('material calibration needs the mounted target capsule')
    return boxes[0]


def _read_patches(raw, patches, capsule):
    from PIL import Image, ImageStat
    from .ios_visual_standard import _box

    if not isinstance(patches, dict) or set(patches) != _PATCHES:
        raise ValueError('material calibration requires four distinct neutral patches')
    with Image.open(BytesIO(raw)) as image:
        reference = image.convert('RGB')
        levels = {}
        for name, value in patches.items():
            box = _box(value, image.size, name)
            x1, y1, x2, y2 = box
            overlaps = max(x1, capsule[0]) < min(x2, capsule[2]) and max(y1, capsule[1]) < min(y2, capsule[3])
            if (x2 - x1 < 8 or y2 - y1 < 8 or
                    (name.startswith('under_tab') and not contains_box(capsule, box)) or
                    (name.startswith('exposed') and overlaps)):
                raise ValueError('material patches must be within their exposed or covered areas')
            sample = reference.crop(box)
            channels = ImageStat.Stat(sample).median
            luma = ImageStat.Stat(sample.convert('L'))
            if max(channels) - min(channels) > 12 or luma.stddev[0] > 5:
                raise ValueError('material patch has mixed foreground or backdrop detail')
            levels[name] = luma.median[0]
    exposed = levels['exposed_light'] - levels['exposed_dark']
    covered = levels['under_tab_light'] - levels['under_tab_dark']
    if exposed < 32 or not 0 <= covered <= exposed:
        raise ValueError('material patches do not isolate stable light and dark backdrop tones')
    return {'levels': levels, 'contrast_retained': round(covered / exposed, 6)}


def material_rules(root, entries, frames, required_pairs):
    if not isinstance(entries, dict) or entries.keys() - set(required_pairs):
        raise ValueError('material calibration requires approved material comparisons')
    rules = {}
    for cid, row in entries.items():
        pair, frame = frames[cid]
        if (not isinstance(row, dict) or set(row) != {'ios', 'harmony', 'target_capsule_id', 'tolerance'}
                or not isinstance(row['target_capsule_id'], str) or not row['target_capsule_id'].strip()
                or type(row['tolerance']) not in (float, int) or not 0 < row['tolerance'] < 1
                or frame.get('ios_region_px') is not None or not pair.get('target_observation')):
            raise ValueError('material calibration requires full native comparison, tab ID and approved tolerance')
        baseline = pair['baseline']
        read = {key: read_ref(root, {'path': baseline[f'{key}_path'], 'sha256': baseline[f'{key}_sha256']})
                for key in ('png', 'ui_json')}
        capsule = _source_capsule(json.loads(read['ui_json']), image_dimensions(read['png']))
        try:
            source = _read_patches(read['png'], row['ios'], capsule)
        except ImportError as exc:
            raise ValueError('material calibration requires Pillow to read both original screenshots') from exc
        rules[cid] = {**row, 'source': source}
    return rules


def material_result(rule, harmony_image, harmony_tree, bundle):
    try:
        box = _target_capsule(harmony_tree, bundle, rule['target_capsule_id'])
        harmony = _read_patches(harmony_image, rule['harmony'], box)
        ios = rule['source']
        if any(abs(ios['levels'][name] - harmony['levels'][name]) > 12
               for name in ('exposed_light', 'exposed_dark')):
            raise ValueError('source and target material backdrop tones differ')
    except (ImportError, OSError, ValueError) as exc:
        return {'status': 'UNRESOLVED', 'reason': str(exc)}
    a, b = ios['contrast_retained'], harmony['contrast_retained']
    delta = round(b - a, 6)
    extra_tint = round(1 - a / b, 6) if b > a else None
    return {'status': 'PASS' if abs(delta) <= rule['tolerance'] else 'FAIL',
            'ios': ios, 'harmony': harmony, 'delta': delta, 'tolerance': rule['tolerance'],
            'additional_tint_estimate': extra_tint}
