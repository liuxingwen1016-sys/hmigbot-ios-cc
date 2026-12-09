"""Check explicit source text styles and separately review sampled colors."""
from io import BytesIO
import re

from .ios_alignment import read_ref
from .ios_ui_delivery_gate import _project_file, _read_object
from .ios_ui_relationships import _window_contract, contains_box, hdc_rect
from .ui_floating_tabbar import mounted_text_styles


COLOR_TOLERANCE = 12
SIGNED_FRAME_SAMPLING = 'signed-frame-v1'


def _target_palette(root, output, expression):
    literal = expression.strip("'\"")
    if re.fullmatch(r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?', literal):
        value = literal.upper()
        argb = '#FF' + value[1:] if len(value) == 7 else value
        return dict.fromkeys(('light', 'dark'), argb)
    resource = re.fullmatch(r"""\$r\(\s*(['"])app\.color\.([a-z][a-z0-9_]*)\1\s*\)""", expression)
    if not resource:
        return {}
    from ui_obligation_gate import _icon_media_dirs

    dirs = _icon_media_dirs(root, output)
    if not dirs:
        return {}
    resources = dirs[0].parent.parent
    colors = {}
    for mode, variant in (('light', 'base'), ('dark', 'dark')):
        folder = _project_file(root, str(resources / variant / 'element'))
        values = [row['value'] for path in folder.glob('*.json')
                  for row in _read_object(path).get('color', ()) if row.get('name') == resource[2]]
        if len(values) > 1 or (mode == 'light' and not values):
            raise ValueError(f'color resource app.color.{resource[2]} is missing or ambiguous in {variant}')
        plain = values[0].upper() if values else colors['light']
        colors[mode] = '#FF' + plain[1:] if re.fullmatch(r'#[0-9A-F]{6}', plain) else plain
    return colors


def _font_size(expression):
    value = re.fullmatch(r"""(['"]?)([0-9]+(?:\.[0-9]+)?)(?:fp)?\1""", expression.strip())
    return float(value[2]) if value else None


def check_exact_styles(root, output, facts):
    known = {row.get('target_id', row['id']): row for row in facts if any(
        'values' in row[role]['color'] or 'value_pt' in row[role]['size']
        for role in ('text', 'placeholder') if role in row)}
    if not known:
        return []
    nodes = mounted_text_styles(root, output, known)
    errors = []
    for ident, row in known.items():
        rendered = nodes.get(ident, [])
        expected = {'Text'} if row['control'] == 'Text' else {'TextInput', 'TextArea'}
        if not rendered or any(node.name not in expected for node in rendered):
            errors.append(f'{ident} needs one mounted {row["control"]} style binding')
            continue
        if len(rendered) > 1:
            declaration = rendered[0].declaration
            if declaration is None or any(node.declaration != declaration for node in rendered):
                errors.append(f'{ident} repeated style bindings need one proven target source declaration')
                continue
        for node in rendered:
            for role in ('text', 'placeholder'):
                if role not in row:
                    continue
                style = row[role]
                placeholder = role == 'placeholder'
                prop = 'placeholderColor' if placeholder else 'fontColor'
                if (values := style['color'].get('values')) and _target_palette(
                        root, output, node.modifiers.get(prop, '')) != values:
                    errors.append(f'{ident} {prop} must directly reuse the source light and dark ARGB values {values}')
                if size := style['size'].get('value_pt'):
                    if placeholder:
                        match = re.search(r'[{,]\s*size\s*:\s*([^},]+)', node.modifiers.get('placeholderFont', ''))
                        actual = _font_size(match[1]) if match else None
                    else:
                        actual = _font_size(node.modifiers.get('fontSize', ''))
                    if actual != size:
                        prop = 'placeholderFont.size' if placeholder else 'fontSize'
                        errors.append(f'{ident} {prop} must retain the source size {size} pt')
    return errors


def _pixel_color(image, coords):
    from PIL import Image, ImageStat
    from .ios_visual_standard import _box

    with Image.open(BytesIO(image)) as raw:
        x1, y1, x2, y2 = _box(coords, raw.size, 'sampled text color')
        if (x2 - x1) * (y2 - y1) < 4:
            raise ValueError('sampled text color needs at least four interior pixels')
        stat = ImageStat.Stat(raw.convert('RGB').crop(coords))
        if max(stat.stddev) > 6:
            raise ValueError('sample mixes glyph edges and background')
        return stat.median


def build_samples(root, entries, frames, units):
    if not isinstance(entries, list):
        raise ValueError('sampled text colors must list approved text roles')
    samples = {}
    keys = set()
    target_roles = set()
    fields = {'comparison_id', 'owner_unit', 'style_id', 'role', 'target_id', 'ios_px'}
    for row in entries:
        if not isinstance(row, dict) or row.keys() not in (fields, fields | {'harmony_px'}):
            raise ValueError('sampled text color needs an approved page, role and source pixel region')
        comparison = row['comparison_id']
        if comparison not in frames:
            raise ValueError('sample belongs to an unapproved comparison')
        pair, frame = frames[comparison]
        owner, ident, role = row['owner_unit'], row['style_id'], row['role']
        if (owner not in pair['implementation_units'] or role not in {'text', 'placeholder'}
                or not isinstance(row['target_id'], str) or not row['target_id'].strip()
                or frame.get('ios_region_px') or not pair.get('target_observation')):
            raise ValueError('sample must bind an approved owner and full-frame text role')
        styles = units[owner].get('source_obligations', {}).get('text_style_fidelity', [])
        fact = next((item for item in styles if item['id'] == ident), {})
        style = fact.get(role)
        key = (comparison, owner, ident, role)
        if not style or 'values' in style['color'] or key in keys:
            raise ValueError('sampled color requires a unique text role without a resolved source color')
        keys.add(key)
        target_role = (comparison, row['target_id'], role)
        if 'harmony_px' not in row:
            if target_role in target_roles:
                raise ValueError('signed-frame text sampling requires unique target control roles')
            target_roles.add(target_role)
        source = pair['baseline']
        original = read_ref(root, {'path': source['png_path'], 'sha256': source['png_sha256']})
        try:
            rgb = _pixel_color(original, row['ios_px'])
        except ImportError as exc:
            raise ValueError('sampled text color needs Pillow') from exc
        types = ['Text'] if fact.get('control') == 'Text' else ['TextInput', 'TextArea']
        samples.setdefault(comparison, []).append({
            **row, 'source_rgb': rgb, 'tolerance': COLOR_TOLERANCE, 'target_types': types,
            **({'target_sampling': SIGNED_FRAME_SAMPLING} if 'harmony_px' not in row else {}),
            **({'placeholder_text': style['text']} if role == 'placeholder' else {}),
        })
    return samples


def _check_target_sample(tree, bundle, sample):
    native = _window_contract()
    window = native.focused_window(tree, bundle)
    attrs = window['attributes']
    records = native._visible_window_records(window, bundle, attrs.get('hostWindowId'))
    active = native._active_modal_index(records)
    indices = range(len(records)) if active is None else native._subtree(records, active)
    nodes = [records[index]['attributes'] for index in indices
             if records[index]['attributes'].get('id') == sample['target_id']]
    if len(nodes) != 1 or nodes[0].get('type') not in sample['target_types']:
        raise ValueError('sample lacks the approved active text control')
    node = nodes[0]
    if (sample['role'] == 'placeholder'
            and (node.get('text') or node.get('hint') != sample['placeholder_text'])):
        raise ValueError('sample does not show the approved empty-input placeholder')
    bounds = hdc_rect(node.get('bounds'))
    if not bounds or not contains_box(bounds, sample['harmony_px']):
        raise ValueError('sample lies outside the active text control')


def assess_sampled_colors(samples, target, tree, bundle, reviewed_points=None):
    expected = {(row['target_id'], row['role']) for row in samples
                if row.get('target_sampling') == SIGNED_FRAME_SAMPLING}
    if reviewed_points is None:
        reviewed_points = []
    if not isinstance(reviewed_points, list):
        raise ValueError('signed-frame text sample points must be a list')
    regions = {}
    for row in reviewed_points:
        if (not isinstance(row, dict) or row.keys() != {'target_id', 'role', 'harmony_px'}
                or not isinstance(row['target_id'], str) or not isinstance(row['role'], str)):
            raise ValueError('invalid signed-frame text sample point')
        key = (row['target_id'], row['role'])
        if key not in expected or key in regions:
            raise ValueError('signed-frame text samples must bind unique approved target roles')
        regions[key] = row['harmony_px']
    results = []
    for sample in samples:
        try:
            if sample.get('target_sampling') == SIGNED_FRAME_SAMPLING:
                key = (sample['target_id'], sample['role'])
                if key not in regions:
                    raise ValueError('current signed frame is missing the approved text role sample')
                sample = {**sample, 'harmony_px': regions[key]}
            rgb = _pixel_color(target, sample['harmony_px'])
            _check_target_sample(tree, bundle, sample)
            delta = max(abs(actual - wanted) for actual, wanted in zip(rgb, sample['source_rgb']))
            observed = {'status': 'PASS' if delta <= sample['tolerance'] else 'FAIL',
                        'target_rgb': rgb, 'max_channel_delta': delta}
        except (ImportError, OSError, ValueError) as exc:
            observed = {'status': 'UNRESOLVED', 'reason': str(exc)}
        results.append({**sample, 'basis': 'sampled_pixels', **observed})
    return results
