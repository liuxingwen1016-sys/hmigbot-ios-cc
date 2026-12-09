"""Exact sRGB source values shared by Spec and resource conversion."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import re


def argb(components):
    def byte(value):
        try:
            if isinstance(value, str) and re.fullmatch(r'0x[0-9a-fA-F]{2}', value):
                return int(value, 16)
            number = Decimal(str(value))
            if not number.is_finite() or not 0 <= number <= 1:
                raise ValueError('sRGB component is outside 0…1')
            return int((number * 255).to_integral_value(rounding=ROUND_HALF_UP))
        except InvalidOperation as exc:
            raise ValueError('sRGB component is not a literal') from exc

    return '#' + ''.join(f'{byte(components[name]):02X}' for name in ('alpha', 'red', 'green', 'blue'))


def colorset(path):
    """Resolve universal sRGB light/dark declarations; retain ambiguity as a gap."""
    data = json.loads(path.read_bytes())
    rows = data['colors']
    colors = {}
    for row in rows:
        if row.get('idiom') != 'universal':
            continue
        modes = row.get('appearances', [])
        if not modes:
            mode = 'default'
        elif len(modes) == 1 and modes[0].get('appearance') == 'luminosity':
            mode = modes[0].get('value')
            if mode not in {'light', 'dark'}:
                continue
        else:
            if any(item.get('appearance') == 'luminosity' for item in modes):
                raise ValueError('additional color appearance requires a separate context')
            continue
        source = row['color']
        if source.get('color-space') not in {'srgb', 'extended-srgb'}:
            raise ValueError('color source is not sRGB')
        if mode in colors:
            raise ValueError('multiple universal colors for one appearance')
        colors[mode] = argb(source['components'])
    base = colors.get('default')
    palette = {'light': colors.get('light', base), 'dark': colors.get('dark', base)}
    if None in palette.values():
        raise ValueError('source does not resolve both light and dark colors')
    return palette


def swift_color(expression):
    match = re.fullmatch(r'(?:SwiftUI\.)?Color\(\s*(?:\.sRGB\s*,\s*)?([\s\S]*)\)', expression)
    if not match:
        return None
    values = {}
    for token in match[1].split(','):
        field, separator, value = token.partition(':')
        field = field.strip()
        value = value.strip()
        if (not separator or field not in {'red', 'green', 'blue', 'opacity'} or field in values
                or not re.fullmatch(r'(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)', value)):
            return None
        values[field] = value
    if {'red', 'green', 'blue'} <= values.keys():
        try:
            return argb({**values, 'alpha': values.get('opacity', '1')})
        except ValueError:
            return None
    return None
