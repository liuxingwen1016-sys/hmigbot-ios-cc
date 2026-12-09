"""Read actual UIKit Home Screen quick-action declarations."""
from hashlib import sha256
import plistlib
import re

try:
    from ios_declaration_scope import SwiftSource
except ImportError:
    from .ios_declaration_scope import SwiftSource


def source_quick_actions(root, inputs):
    results = []
    for path in sorted(set(inputs)):
        if path.name != 'Info.plist' and path.suffix.lower() not in {'.swift', '.m', '.mm'}:
            continue
        raw = path.read_bytes()
        record = {'file': path.relative_to(root).as_posix(), 'sha256': sha256(raw).hexdigest()}
        if path.name == 'Info.plist':
            try:
                info = plistlib.loads(raw)
            except (ValueError, TypeError, plistlib.InvalidFileException):
                continue
            items = info.get('UIApplicationShortcutItems') if isinstance(info, dict) else None
            if isinstance(items, list) and items:
                actions = [{key.removeprefix('UIApplicationShortcutItem'): value
                            for key, value in item.items() if key.startswith('UIApplicationShortcutItem')
                            and key != 'UIApplicationShortcutItemUserInfo' and isinstance(value, str)}
                           for item in items if isinstance(item, dict)]
                results.append({**record, 'kind': 'static', 'actions': actions})
        else:
            code = SwiftSource(raw.decode('utf-8', errors='replace')).lex.code
            if re.search(r'\bUIApplicationShortcutItem\s*(?:\(|alloc\b)', code):
                results.append({**record, 'kind': 'dynamic'})
    return results
