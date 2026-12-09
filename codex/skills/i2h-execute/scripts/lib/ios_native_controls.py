"""Versioned, independently materialized native controls for the existing page contract.

Only resolved source/evidence values become ArkUI attributes. This is code generation,
not an appearance verdict. Business state and handlers remain on the page owner.
"""
from hashlib import sha256
from pathlib import Path
import json
import math
import re

TEMPLATES = Path(__file__).resolve().parents[1] / 'templates' / 'native-controls'
CAPABILITIES = {
    'text': ('Text', 'Text', 'Text.ets'),
    'button.text': ('Button', 'Button', 'Button.ets'),
    'text_field': ('TextField', 'TextInput', 'TextField.ets'),
    'secure_field': ('SecureField', 'TextInput', 'SecureField.ets'),
    'text_editor': ('TextEditor', 'TextArea', 'TextEditor.ets'),
    'toggle.switch': ('Toggle', 'Toggle', 'Toggle.ets'),
    'slider.linear': ('Slider', 'Slider', 'Slider.ets'),
    'stepper.actions': ('Stepper', 'Row', 'Stepper.ets'),
    'picker.menu': ('Picker', 'Select', 'Picker.ets'),
    'date_picker.date': ('DatePicker', 'DatePicker', 'DatePicker.ets'),
    'progress.linear': ('ProgressView', 'Progress', 'Progress.ets'),
    'progress.spinner': ('ProgressView', 'LoadingProgress', 'Spinner.ets'),
}
COMMON = {'width', 'height', 'padding', 'borderRadius', 'backgroundColor', 'opacity'}
TEXT = {'fontSize', 'fontColor', 'fontWeight', 'lineHeight'}
ATTRIBUTES = {
    'text': COMMON | TEXT,
    'button.text': COMMON | TEXT,
    'text_field': COMMON | TEXT | {'placeholderFont', 'placeholderColor'},
    'secure_field': COMMON | TEXT | {'placeholderFont', 'placeholderColor'},
    'text_editor': COMMON | TEXT | {'placeholderFont', 'placeholderColor'},
    'toggle.switch': COMMON | {'selectedColor', 'switchPointColor'},
    'slider.linear': COMMON | {'trackColor', 'selectedColor', 'blockColor', 'trackThickness'},
    'stepper.actions': COMMON,
    'picker.menu': COMMON | {'font', 'fontColor'},
    'date_picker.date': COMMON,
    'progress.linear': COMMON | {'color'},
    'progress.spinner': COMMON | {'color'},
}
COLOR = {'fontColor', 'placeholderColor', 'backgroundColor', 'selectedColor',
         'switchPointColor', 'trackColor', 'blockColor', 'color'}
# Optional schema-1 extension. Keep the legacy catalogue stable so existing
# authoring inputs, frozen plans and generated controls retain their identities.
LIVE_KINDS = {'text', 'text_editor', 'button.text'}
LIVE_TYPES = {'fontSize': 'number', 'fontColor': 'ResourceColor', 'fontFamily': 'string'}
TEXT_LITERALS = {'fontFamily', 'textAlign'}
TEXT_ALIGN = {'Start', 'Center', 'End', 'JUSTIFY', 'LEFT', 'RIGHT'}
COPY_OPTIONS = {'None', 'InApp', 'LocalDevice'}
RESERVED_PARAMETERS = set('''
    abstract any as assert asserts async await bigint boolean break case catch class
    const constructor continue debugger declare default delete do else enum eval
    export extends false finally for from function get global if implements import
    in infer instanceof interface intrinsic is keyof let module namespace never new
    null number object of out override package private protected prototype public
    readonly require return satisfies set static string struct super switch symbol
    text value placeholder isEnabled onValueChange onActivate
    this throw true try type typeof undefined unique unknown using var void while
    with yield arguments build aboutToAppear aboutToDisappear onPageShow onPageHide
    onBackPress onNewWant onMemoryLevel onConfigurationUpdated onWillApplyTheme
    aboutToReuse aboutToRecycle onDidBuild onLayout onMeasure onMeasureSize
    onPlaceChildren getUIContext getUniqueId getDialogController queryNavDestinationInfo
    queryNavigationInfo freezeWhenInactive reuseId id key restoreId width height
    size constraintSize layoutWeight padding margin safeAreaPadding expandSafeArea
    background backgroundColor backgroundImage backgroundImageSize backgroundImagePosition
    foregroundColor opacity visibility enabled position markAnchor offset align
    alignRules direction zIndex aspectRatio displayPriority flexGrow flexShrink
    flexBasis alignSelf layoutDirection border borderWidth borderColor borderStyle
    borderRadius shadow blur backdropBlur linearGradient radialGradient sweepGradient
    transform translate scale rotate transition clip mask renderGroup geometryTransition
    focusable defaultFocus groupDefaultFocus focusOnTouch tabIndex accessibilityText
    accessibilityDescription accessibilityLevel accessibilityGroup monopolizeEvents
    hitTestBehavior responseRegion draggable dragPreview animation stateStyles
    attributeModifier customProperty onClick onTouch onAppear onDisAppear onAreaChange
    onSizeChange onVisibleAreaChange onFocus onBlur onKeyEvent onHover onDragStart
    onDragEnter onDragMove onDragLeave onDrop gesture priorityGesture parallelGesture
    toString valueOf hasOwnProperty isPrototypeOf propertyIsEnumerable toLocaleString
'''.split()) | COMMON | TEXT | TEXT_LITERALS | {'copyOption'}


def _binding_parameters(control):
    """Validate identifiers and fixed types; source expressions are never code."""
    rows = control.get('bindings', [])
    if not isinstance(rows, list) or (rows and control['kind'] not in LIVE_KINDS):
        raise ValueError('native_control bindings require a supported live text kind and an array')
    properties = [item['property'] for item in control['style']]
    if not rows and not set(properties) & (TEXT_LITERALS | {'copyOption'}):
        return rows
    existing = set()
    if rows:
        template = TEMPLATES / CAPABILITIES[control['kind']][2]
        existing = set(re.findall(r'@(?:Param|Event)\s+(\w+)', template.read_text(encoding='utf-8')))
    pending = {item['property'] for item in control['pending']}
    parameters = set()
    for row in rows:
        if (not isinstance(row, dict)
                or set(row) != {'property', 'parameter', 'origin', 'source_expression', 'source'}
                or not isinstance(row['property'], str) or row['property'] not in LIVE_TYPES
                or not isinstance(row['origin'], str) or row['origin'] not in {'declared', 'inherited'}):
            raise ValueError('native_control binding needs a declared/inherited supported property and source evidence')
        name, prop = row['parameter'], row['property']
        if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name)
                or '__' in name or name in RESERVED_PARAMETERS | existing or name in parameters):
            raise ValueError('native_control parameter must be a unique non-reserved component identifier')
        expression, evidence = row['source_expression'], row['source']
        if (not isinstance(expression, str) or not expression.strip()
                or re.match(r'(?i)^(?:todo|tbd|unknown|待补|待填)(?:\b|[:：]|$)', expression.strip())
                or not isinstance(evidence, dict) or set(evidence) != {'path', 'lines', 'sha256'}
                or not isinstance(evidence['path'], str) or not evidence['path'].strip()
                or not isinstance(evidence['sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', evidence['sha256'])
                or not isinstance(evidence['lines'], list) or len(evidence['lines']) != 2
                or any(type(n) is not int for n in evidence['lines'])
                or not 1 <= evidence['lines'][0] <= evidence['lines'][1]):
            raise ValueError('native_control binding requires a source expression and concrete source reference')
        if prop in properties or prop in pending:
            raise ValueError('native_control binding conflicts with a literal, binding or pending property')
        properties.append(prop)
        parameters.add(name)
    # Only new literal properties add new constraints; old contracts stay intact.
    for prop in TEXT_LITERALS | {'copyOption'}:
        if properties.count(prop) > 1 or (prop in properties and prop in pending):
            raise ValueError('native_control new literal conflicts with a duplicate or pending property')
    return rows


def catalogue():
    return [{'kind': kind, 'source_api': 'SwiftUI.' + row[0], 'target_primitive': row[1],
             'properties': sorted(ATTRIBUTES[kind]), 'template_sha256': sha256((TEMPLATES / row[2]).read_bytes()).hexdigest()}
            for kind, row in CAPABILITIES.items()]


def template_ref(control):
    validate_control(control)
    file = TEMPLATES / CAPABILITIES[control['kind']][2]
    return {'path': file.relative_to(TEMPLATES.parents[1]).as_posix(), 'sha256': sha256(file.read_bytes()).hexdigest()}


def validate_control(control):
    required = {'schema_version', 'kind', 'source_api', 'style', 'pending'}
    if (not isinstance(control, dict) or not required <= control.keys()
            or control.keys() - required - {'source_style_id', 'bindings'}
            or type(control['schema_version']) is not int or control['schema_version'] != 1):
        raise ValueError('native_control requires version 1, kind, source_api, ordered style and pending')
    kind = control['kind']
    if kind not in CAPABILITIES or control['source_api'] != 'SwiftUI.' + CAPABILITIES[kind][0]:
        raise ValueError('native_control kind must name a supported native API and variant')
    if 'source_style_id' in control and (not isinstance(control['source_style_id'], str)
            or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*', control['source_style_id'])):
        raise ValueError('native_control source_style_id needs an existing source style identifier')
    if not isinstance(control['style'], list) or not isinstance(control['pending'], list):
        raise ValueError('native_control style and pending must be arrays')
    if not control['style'] and not control['pending'] and not control.get('bindings'):
        raise ValueError('native_control must resolve source styles or explicitly record the evidence gap')
    for item in control['pending']:
        if not isinstance(item, dict) or set(item) != {'property', 'reason'} or not all(
                isinstance(v, str) and v.strip() for v in item.values()):
            raise ValueError('native_control pending needs a property and evidence gap')
    extra = TEXT_LITERALS if kind in LIVE_KINDS else set()
    if kind == 'text':
        extra = extra | {'copyOption'}
    for item in control['style']:
        if (not isinstance(item, dict) or set(item) != {'property', 'value', 'origin', 'source'}
                or item['property'] not in ATTRIBUTES[kind] | extra
                or item['origin'] not in {'declared', 'inherited'}):
            raise ValueError('native_control style needs supported resolved source properties; observed/default values stay pending')
        name, value = item['property'], item['value']
        if name == 'fontFamily':
            valid = (isinstance(value, str) and bool(value.strip())
                     and not re.search(r'[\x00-\x1f\x7f\u2028\u2029]|__[A-Z_]+__', value))
        elif name == 'textAlign':
            valid = isinstance(value, str) and value in TEXT_ALIGN
        elif name == 'copyOption':
            valid = isinstance(value, str) and value in COPY_OPTIONS
        elif name in COLOR:
            valid = isinstance(value, str) and bool(re.fullmatch(r'#[0-9a-fA-F]{8}', value))
        elif name == 'fontWeight':
            valid = type(value) is int and value in range(100, 1000, 100)
        elif name == 'placeholderFont':
            valid = isinstance(value, dict) and set(value) == {'size'} and _number(value['size']) and value['size'] > 0
        elif name == 'font':
            valid = (isinstance(value, dict) and bool(value) and not (value.keys() - {'size', 'weight'})
                     and ('size' not in value or (_number(value['size']) and value['size'] > 0))
                     and ('weight' not in value or (type(value['weight']) is int and value['weight'] in range(100, 1000, 100))))
        elif name == 'padding':
            valid = isinstance(value, dict) and set(value) == {'top', 'bottom', 'left', 'right'} and all(
                _number(v) and v >= 0 for v in value.values())
        else:
            valid = _number(value) and value >= 0 and (name != 'opacity' or value <= 1)
        if not valid:
            raise ValueError(f'native_control invalid {name} value; colors use #AARRGGBB and lengths use projected vp')
    _binding_parameters(control)
    return control


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def render(symbol, control):
    validate_control(control)
    if not isinstance(symbol, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', symbol):
        raise ValueError('native control output needs a concrete component identifier')
    attributes, text_attributes = [], []
    for row in control['style']:
        value = json.dumps(row['value'], ensure_ascii=False, separators=(',', ':'))
        if row['property'] in {'textAlign', 'copyOption'}:
            prefix = 'TextAlign' if row['property'] == 'textAlign' else 'CopyOptions'
            value = prefix + '.' + row['value']
        destination = text_attributes if control['kind'] == 'button.text' and row['property'] in TEXT | TEXT_LITERALS else attributes
        destination.append(f"      .{row['property']}({value})")
    for row in control.get('bindings', []):
        destination = text_attributes if control['kind'] == 'button.text' else attributes
        destination.append(f"      .{row['property']}(this.{row['parameter']})")
    if 'source_style_id' in control:
        attributes.append('      .id(' + json.dumps(control['source_style_id']) + ')')
    template = TEMPLATES / CAPABILITIES[control['kind']][2]
    text = template.read_text(encoding='utf-8')
    if control.get('bindings'):
        anchor = '  build() {'
        if text.count(anchor) != 1:
            raise ValueError('native control template needs exactly one parameter insertion anchor')
        parameters = ''.join(f"  @Require @Param {row['parameter']}: {LIVE_TYPES[row['property']]}\n"
                             for row in control['bindings'])
        text = text.replace(anchor, parameters + anchor, 1)
    if (text.count('__SYMBOL__') != 1 or text.count('__STYLES__') != 1
            or text.count('__TEXT_STYLES__') != int(control['kind'] == 'button.text')
            or set(re.findall(r'__[A-Z_]+__', text)) - {'__SYMBOL__', '__STYLES__', '__TEXT_STYLES__'}):
        raise ValueError('native control template has unexpected generation slots')
    return (text.replace('__SYMBOL__', symbol)
            .replace('__STYLES__', '\n'.join(attributes)).replace('__TEXT_STYLES__', '\n'.join(text_attributes)).encode('utf-8'))


def node_controls(plan):
    return [node for node in (plan or {}).get('nodes', ()) if 'native_control' in node]


def output_file(root, owner, symbol):
    path = (root / owner['file']).resolve()
    ets = next((p for p in path.parents if p.parts[-3:] == ('src', 'main', 'ets')), None)
    if ets is None or not path.is_relative_to(root):
        raise ValueError('native control owner must be inside an ArkTS module')
    target = (ets / 'common' / 'i2h-native' / (symbol + '.ets')).resolve()
    if not target.is_relative_to(root):
        raise ValueError('native control output escapes the project')
    return target


def implementation_gaps(root, unit):
    """Called by normal G0 in addition to page mount/state/handler checks."""
    from .ios_ui_delivery_gate import _imports
    host = (root / unit['output']['file']).resolve()
    for node in node_controls(unit.get('page_ui_contract')):
        symbol, control = node['component'], node['native_control']
        if node.get('native_control_template') != template_ref(control):
            yield f"{node['id']}: native control template differs from the approved plan"
        target = output_file(root, unit['output'], symbol)
        expected = render(symbol, control)
        if not target.is_file() or target.read_bytes() != expected:
            yield f"{node['id']}: source-bound native control file is missing or changed"
        elif symbol not in _imports(root, host.read_text(encoding='utf-8'), host, target, symbol):
            yield f"{node['id']}: native control is not imported from its generated implementation"
        if control['pending']:
            yield f"{node['id']}: native control has unresolved source styles: " + ', '.join(r['property'] for r in control['pending'])
