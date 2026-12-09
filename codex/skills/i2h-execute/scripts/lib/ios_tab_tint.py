"""Versioned background tint for the mounted floating tab capsule."""
import re

from .ios_ui_delivery_gate import _project_file, _read_object
from .ios_ui_relationships import _window_contract, contains_box, hdc_rect


CONTRACT = 'floating-tab-backdrop-tint-v1'
DEFAULT_COLORS = {'light': '#A6FFFFFF', 'dark': '#8C202026'}
RESOURCE = 'i2h_tab_backdrop_tint'
NODE_ID = 'i2h-tab-backdrop-tint'


def rule(colors):
    if (not isinstance(colors, dict) or colors.keys() != DEFAULT_COLORS.keys()
            or any(not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{8}', value)
                   or not 0 < int(value[1:3], 16) < 255 for value in colors.values())):
        raise ValueError('floating tab tint requires translucent ARGB for light and dark')
    return {'contract': CONTRACT, 'colors': {key: value.upper() for key, value in colors.items()},
            'resource': RESOURCE, 'node_id': NODE_ID}


def _color_paths(root, output):
    root = root.resolve()
    source = _project_file(root, output['file']).relative_to(root)
    for index in range(len(source.parts) - 2):
        if source.parts[index:index + 3] == ('src', 'main', 'ets'):
            folder = root.joinpath(*source.parts[:index], 'src/main/resources')
            return {theme: _project_file(root, str(folder / variant / 'element/color.json'))
                    for theme, variant in (('light', 'base'), ('dark', 'dark'))}
    raise ValueError('floating tab owner must be in an ArkTS application module')


def _resource_rows(path):
    data = _read_object(path) if path.is_file() else {'color': []}
    colors = data.get('color')
    if not isinstance(colors, list) or any(not isinstance(row, dict) for row in colors):
        raise ValueError(f'invalid ArkUI color resource: {path}')
    rows = [row for row in colors if row.get('name') == RESOURCE]
    if len(rows) > 1:
        raise ValueError(f'duplicate floating tab tint resource: {path}')
    for other in path.parent.glob('*.json'):
        if other == path:
            continue
        extra_colors = _read_object(other).get('color', [])
        if isinstance(extra_colors, list) and any(
                isinstance(row, dict) and row.get('name') == RESOURCE for row in extra_colors):
            raise ValueError(f'floating tab tint is also declared in {other}')
    return data, rows


def apply_resource_colors(root, output, tint):
    from .ios_ui_dispatch import atomic_write, json_bytes, project_relative

    root = root.resolve()
    paths = _color_paths(root, output)
    changes = {}
    for theme, path in paths.items():
        data, rows = _resource_rows(path)
        expected = tint['colors'][theme]
        if rows:
            rows[0]['value'] = expected
        else:
            data['color'].append({'name': RESOURCE, 'value': expected})
        changes[path] = json_bytes(data)
    for path, content in changes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_bytes() != content:
            atomic_write(path, content)
    return {theme: project_relative(root, path) for theme, path in paths.items()}


def resource_errors(root, output, tint):
    errors = []
    for theme, path in _color_paths(root, output).items():
        _, rows = _resource_rows(path)
        if not rows or rows[0].get('value') != tint['colors'][theme]:
            errors.append(f'{theme} tab tint must use {tint["colors"][theme]} in {path.name}')
    return errors


def observed_tint(tree, bundle, tint, appearance_context, *, allow_backdrop=False):
    """Read the applied ARGB from the current HAP's real active capsule."""
    native = _window_contract()
    window = native.focused_window(tree, bundle)
    attrs = window['attributes']
    records = native._visible_window_records(window, bundle, attrs.get('hostWindowId'))
    rows = [(index, row) for index, row in enumerate(records) if row['attributes'].get('id') == tint['node_id']]
    if len(rows) != 1 or (not allow_backdrop and native._active_modal_index(records) is not None):
        return {'status': 'UNRESOLVED', 'reason': 'mounted tint is missing from the active tab surface'}
    _, layer = rows[0]
    item = layer['attributes']
    parent_index = layer.get('direct_parent')
    parent = records[parent_index] if parent_index is not None else None
    bounds = hdc_rect(item.get('bounds'))
    shell = hdc_rect(parent['attributes'].get('bounds')) if parent else None
    if (not shell or not bounds or parent['attributes'].get('type') != 'Stack'
            or not contains_box(shell, bounds)
            or any(abs(bounds[i] - shell[i]) > max(2, (shell[2 + i % 2] - shell[i % 2]) * 0.02)
                   for i in range(4))
            or item.get('hitTestBehavior') != 'HitTestMode.None'
            or item.get('opacity') not in ('1', '1.0', '1.000000', 1)
            or parent['attributes'].get('opacity') not in ('1', '1.0', '1.000000', 1)):
        return {'status': 'FAIL', 'reason': 'tab tint does not cover the capsule as an independent non-interactive layer'}
    color = item.get('backgroundColor', '').upper()
    scheme = (appearance_context or {}).get('harmony', {}).get('color_scheme')
    expected = {scheme: tint['colors'][scheme]} if scheme in tint['colors'] else tint['colors']
    if color not in expected.values():
        return {'status': 'FAIL', 'observed_argb': color, 'expected_argb': expected,
                'reason': 'mounted tab tint differs from the approved theme value'}
    return {'status': 'PASS', 'observed_argb': color,
            'theme': next(key for key, value in expected.items() if value == color),
            'opacity': round(int(color[1:3], 16) / 255, 6)}
