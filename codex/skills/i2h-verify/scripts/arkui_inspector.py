"""Capture the focused app's native ArkUI inspector without rewriting its output."""
from hashlib import sha256
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

_NODE = re.compile(r'^( *)\|-> ([A-Za-z_][A-Za-z0-9_:./<>-]*) childSize:([0-9]+)\s*$')
_KEY = re.compile(r'([A-Za-z][A-Za-z0-9_]*): ?(.*)$')
_BUNDLE = re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+')


def focused_window(raw):
    matches = re.findall(r'^Focus window:\s*([0-9]+)\s*$', raw, re.M)
    if len(matches) != 1:
        raise ValueError('window dump has no unique focused window')
    rows = [parts for line in raw.splitlines()
            if len(parts := line.split()) > 4 and parts[1].isdigit()
            and parts[2].isdigit() and parts[3] == matches[0]]
    if len(rows) != 1 or int(rows[0][2]) <= 0:
        raise ValueError('window dump has no unique focused process')
    return {'name': rows[0][0], 'window_id': int(matches[0]), 'pid': int(rows[0][2])}


def parse_inspector(raw, *, bundle, window_id, pid):
    """Return explicit native attributes; missing keys stay missing.

    This is an ArkUI runtime-property dump, not a screen-reader utterance.
    UINodeCount includes nodes absent from this dump; it is not a coverage count.
    """
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > 4 * 1024 * 1024:
        raise ValueError('invalid or oversized inspector output')
    if not isinstance(bundle, str) or not _BUNDLE.fullmatch(bundle):
        raise ValueError('invalid target bundle')
    if type(window_id) is not int or window_id < 0 or type(pid) is not int or pid <= 0:
        raise ValueError('invalid inspector window identity')
    lines = raw.splitlines()
    starts = [(i, m) for i, line in enumerate(lines) if (m := _NODE.fullmatch(line))]
    if not starts or len(starts) > 20000:
        raise ValueError('inspector output contains no supported node tree')
    header = '\n'.join(lines[:starts[0][0]])
    for key, expected in [('bundleName', bundle), ('WinId', str(window_id)), ('Pid', str(pid))]:
        values = re.findall(r'^' + key + r':\s*([^\n]*)$', header, re.M)
        if values != [expected]:
            raise ValueError('inspector header does not match target ' + key)
    nodes = []
    for index, (start, match) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(lines)
        indent, kind, count = match.groups()
        prefix = indent + ('  | ' if int(count) else '    ')
        attrs = {}; current = None
        for line in lines[start + 1:end]:
            field = _KEY.fullmatch(line[len(prefix):]) if line.startswith(prefix) else None
            if field:
                key, value = field.groups()
                if key in attrs:
                    raise ValueError('duplicate native inspector attribute: ' + key)
                attrs[key] = value; current = key
            elif line.strip():
                # Only native text values may span lines. Never parse their
                # continuation as a property unless the exact native prefix fits.
                if current not in ('text', 'accessibilityText', 'hint'):
                    raise ValueError('unsupported inspector line outside text value')
                attrs[current] += '\n' + line
        required = {'ID', 'compid', 'top', 'left', 'width', 'height', 'visible'}
        if not required <= attrs.keys() or not re.fullmatch(r'[0-9]+', attrs['ID']):
            raise ValueError('incomplete native inspector node')
        for key in ('top', 'left', 'width', 'height'):
            try:
                value = float(attrs[key])
            except ValueError as error:
                raise ValueError('invalid native inspector geometry') from error
            if not math.isfinite(value) or key in ('width', 'height') and value < 0:
                raise ValueError('invalid native inspector geometry')
        nodes.append({'type': kind, 'depth': len(indent) // 2,
                      'child_size': int(count), 'attributes': attrs})
    if len({node['attributes']['ID'] for node in nodes}) != len(nodes):
        raise ValueError('duplicate native inspector node identity')
    return nodes


def capture_arkui_inspector(destination, *, bundle, send):
    """Read one owner-checked window and atomically retain the exact stdout.

    send is the caller's logged HDC transport. It must reject transport errors.
    This function starts no ability, changes no setting, and uses no fallback.
    """
    destination = Path(destination)
    if destination.suffix != '.txt' or not isinstance(bundle, str) or not _BUNDLE.fullmatch(bundle):
        raise ValueError('expected a .txt destination and explicit target bundle')
    before = send('shell', 'hidumper', '-s', 'WindowManagerService', '-a', '-a')
    window = focused_window(before)
    cmdline = send('shell', 'cat', f"/proc/{window['pid']}/cmdline")
    if cmdline.split('\x00')[0].strip() != bundle:
        raise ValueError('focused inspector process belongs to another application')
    output = send('shell', 'hidumper', '-s', 'WindowManagerService', '-a',
                  f"-w {window['window_id']} -inspector")
    nodes = parse_inspector(output, bundle=bundle, window_id=window['window_id'], pid=window['pid'])
    after = send('shell', 'hidumper', '-s', 'WindowManagerService', '-a', '-a')
    if focused_window(after) != window:
        raise ValueError('focused inspector window changed during capture')
    raw = output.encode('utf-8'); temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix='.i2h-inspector-', delete=False) as stream:
            temporary = Path(stream.name); stream.write(raw)
        temporary.replace(destination); temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {'path': destination.name, 'sha256': sha256(raw).hexdigest(), 'window': window,
            'node_count': len(nodes), 'capture_kind': 'native-arkui-inspector-properties'}
