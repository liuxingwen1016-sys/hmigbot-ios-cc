"""Conservative line-preserving view of a selected Swift compilation."""

from hashlib import sha256
from pathlib import Path
import re

from ios_declaration_scope import lex_swift

DIRECTIVE = re.compile(r'^\s*#(if|elseif|else|endif)\b(.*)$')
TEST = re.compile(r'(os|arch|targetEnvironment)\s*\(\s*([A-Za-z0-9_]+)\s*\)')
TOKEN = re.compile(r'\s*(\|\||&&|[!()]|[A-Za-z_]\w*)', re.ASCII)


def _condition(expression: str, membership: dict) -> bool | None:
    context = membership['swift_driver']
    if not context['conditions_resolvable'] or len(expression) > 500:
        return None
    tests = {}

    def literal(match: re.Match) -> str:
        kind, argument = match.groups()
        choices = {
            'os': {'iOS', 'macOS', 'tvOS', 'watchOS', 'visionOS', 'Linux', 'Windows', 'FreeBSD',
                   'OpenBSD', 'Android', 'PS4', 'Cygwin', 'Haiku', 'WASI'},
            'arch': {'arm64', 'arm', 'x86_64', 'i386', 'powerpc64', 'powerpc64le', 's390x',
                     'wasm32', 'wasm64', 'riscv64', 'arm64e'},
            'targetEnvironment': {'simulator', 'macCatalyst'},
        }
        if argument not in choices[kind]:
            raise ValueError('unknown platform condition')
        actual = {'os': 'iOS', 'arch': membership['architecture'],
                  'targetEnvironment': 'simulator' if context['triple'].endswith('-simulator') else None}
        key = f'__i2h_platform_{len(tests)}'
        while key in expression or key in context['defines']:
            key += '_'
        tests[key] = actual[kind] == argument
        return key

    try:
        text = TEST.sub(literal, expression.strip())
        tokens, position = [], 0
        while position < len(text):
            match = TOKEN.match(text, position)
            if match is None:
                return None
            tokens.append(match[1])
            position = match.end()

        def take(expected: str) -> bool:
            if tokens and tokens[-1] == expected:
                tokens.pop()
                return True
            return False

        def atom() -> bool:
            if take('!'):
                return not atom()
            if take('('):
                result = disjunction()
                if not take(')'):
                    raise ValueError('unclosed Swift condition')
                return result
            name = tokens.pop()
            if not re.fullmatch(r'[A-Za-z_]\w*', name):
                raise ValueError('unsupported Swift condition')
            return tests.get(name, name == 'true' or name in context['defines'] and name != 'false')

        def conjunction() -> bool:
            result = atom()
            while take('&&'):
                result = atom() and result
            return result

        def disjunction() -> bool:
            result = conjunction()
            while take('||'):
                result = conjunction() or result
            return result

        tokens.reverse()
        result = disjunction()
        return None if tokens else result
    except (IndexError, ValueError, RecursionError):
        return None


def _and(left: bool | None, right: bool | None) -> bool | None:
    if left is False or right is False:
        return False
    return None if left is None or right is None else True


def _not(value: bool | None) -> bool | None:
    return None if value is None else not value


def _extend(ranges: list[list[int]], line: int) -> None:
    if ranges and ranges[-1][1] == line - 1:
        ranges[-1][1] = line
    else:
        ranges.append([line, line])


def _source(raw: bytes) -> str:
    return raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')


def project(raw: bytes, membership: dict) -> dict:
    """Classify supported conditions, leaving unproven branches out of UI discovery."""
    active = True
    stack = []
    excluded, unresolved, unknown_conditions = [], [], []
    for line, code in enumerate(lex_swift(_source(raw)).code.split('\n'), 1):
        if match := DIRECTIVE.fullmatch(code):
            kind, expression = match.groups()
            _extend(excluded, line)
            if kind in {'if', 'elseif'}:
                condition = _condition(expression, membership)
                if condition is None:
                    unknown_conditions.append(line)
            if kind == 'if':
                stack.append((active, _not(condition), False))
                active = _and(active, condition)
                continue
            if not stack:
                raise ValueError(f'unmatched Swift build directive on line {line}')
            parent, remaining, saw_else = stack.pop()
            if kind == 'endif':
                active = parent
            else:
                if saw_else:
                    raise ValueError(f'Swift branch follows #else on line {line}')
                decision = True if kind == 'else' else condition
                active = _and(parent, _and(remaining, decision))
                stack.append((parent, _and(remaining, _not(decision)), kind == 'else'))
        elif active is not True:
            _extend(excluded, line)
            if active is None:
                _extend(unresolved, line)
    if stack:
        raise ValueError('unclosed Swift build directive')
    return {'schema_version': 1, 'sha256': sha256(raw).hexdigest(),
            'excluded_lines': excluded, 'unresolved_lines': unresolved,
            'unknown_conditions': unknown_conditions}


def projections(root: Path, membership: dict) -> dict:
    return {file: project((root / file).read_bytes(), membership)
            for file in membership['swift_source_files']}


def selected_source(raw: bytes, projection: dict) -> str:
    if projection['schema_version'] != 1 or sha256(raw).hexdigest() != projection['sha256']:
        raise ValueError('selected Swift source changed since the Spec compiler scan')
    lines = _source(raw).split('\n')
    previous = 0
    for start, end in projection['excluded_lines']:
        if not previous < start <= end <= len(lines):
            raise ValueError('invalid Swift compiler line ranges')
        lines[start - 1:end] = [' ' * len(line) for line in lines[start - 1:end]]
        previous = end
    return '\n'.join(lines)
