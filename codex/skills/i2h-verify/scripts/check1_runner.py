#!/usr/bin/env python3
"""Run CHECK-1 and consume only a fresh, internally consistent JSON report."""
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from ios_static_analyzer import STATIC_CHECKS
import production_scope


REPORT_PATH = Path('spec/verify/check1/check1_result.json')
LEGACY_REPORT_PATH = Path('spec/verify/check1_result.json')


def integer(value):
    return type(value) is int and value >= 0


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field')
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(f'Nonfinite JSON: {value}')


def parse_report(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=reject_constant)


def validate_report(report, root, returncode):
    """Report claims cannot override process failure or missing checks."""
    if not isinstance(report, dict) or report.get('project_root') != str(root):
        raise ValueError('Report root differs from this invocation')
    rules = {row['id']: row for row in STATIC_CHECKS}
    checks, findings, summary = report['checks'], report['findings'], report['summary']
    if (type(report['total_checks']) is not int or report['total_checks'] != len(rules)
            or not isinstance(checks, list) or len(checks) != len(rules)
            or not isinstance(findings, list) or not isinstance(summary, dict)):
        raise ValueError('Incomplete report structure')
    if {row['rule_id'] for row in checks} != set(rules):
        raise ValueError('Missing or duplicate rule IDs')
    inputs = report['input_error_count']
    if not integer(inputs) or not integer(summary.get('input_error_count')) or summary['input_error_count'] != inputs:
        raise ValueError('Invalid input error count')
    scope = report['source_scope']
    if not isinstance(scope, dict):
        raise ValueError('Source scope must be an object')
    if scope['basis'] not in {'project_source_candidates_by_reserved_directory_exclusions', production_scope.BASIS} or scope['build_graph_verified'] is not False:
        raise ValueError('Unknown source scope contract')
    if not isinstance(scope['files'], list) or type(scope['file_count']) is not int or scope['file_count'] != len(scope['files']):
        raise ValueError('Invalid source scope')
    paths = set()
    for row in scope['files']:
        path = Path(row['path'])
        path.relative_to(root)
        digest = row['sha256']
        if str(path) in paths or not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('Invalid source inventory')
        paths.add(str(path))
    if scope['basis'] == production_scope.BASIS and not inputs:
        production_scope.validate(root, scope)
    elif not inputs and production_scope.scope_path(root) is not None:
        raise ValueError('legacy report cannot replace the active production scope contract')
    counts, by_rule, input_findings = collections.Counter(), collections.Counter(), 0
    for row in findings:
        if row['level'] not in {'ERROR', 'WARN'}:
            raise ValueError('Invalid finding severity')
        counts[row['level']] += 1
        if row.get('origin') == 'input':
            if row['level'] != 'ERROR' or not row['rule_id'].startswith('INPUT.') or type(row['line']) is not int or row['line'] != 0:
                raise ValueError('Invalid input diagnostic')
            input_findings += 1
        else:
            rule = rules[row['rule_id']]
            if (row['level'] != rule['level'] or row['file'] not in paths
                    or type(row['line']) is not int or row['line'] <= 0):
                raise ValueError('Invalid code diagnostic')
            by_rule[row['rule_id']] += 1
    if inputs != input_findings:
        raise ValueError('Input diagnostics do not match count')
    for key, wanted in [('error_count', counts['ERROR']), ('warn_count', counts['WARN']),
                        ('total_violations', len(findings))]:
        if not integer(summary[key]) or summary[key] != wanted:
            raise ValueError('Summary differs from findings')
    for row in checks:
        if row['level'] != rules[row['rule_id']]['level']:
            raise ValueError('Rule severity changed')
        if row['status'] == 'COMPLETE':
            if not integer(row['violations']) or row['violations'] != by_rule[row['rule_id']]:
                raise ValueError('Rule finding count differs')
        elif row['status'] != 'NOT_RUN' or row['violations'] is not None or not inputs:
            raise ValueError('Invalid incomplete rule')
    if inputs:
        if returncode != 2 or report['status'] != 'BLOCKED' or scope['status'] != 'BLOCKED':
            raise ValueError('Input failure was not blocked')
        return 'ERROR'
    expected = 'FAIL' if counts['ERROR'] else 'PASS'
    if (report['status'] != expected or returncode != (1 if counts['ERROR'] else 0)
            or scope['status'] != 'COMPLETE' or not paths
            or any(row['status'] != 'COMPLETE' for row in checks)):
        raise ValueError('Exit status and complete report disagree')
    return expected


def replay_check1(root, lines):
    """Check the archived CHECK-1 claim against a fresh read-only scan."""
    archive = root / REPORT_PATH
    try:
        mode = archive.lstat().st_mode
    except FileNotFoundError:
        archive = root / LEGACY_REPORT_PATH
        try:
            mode = archive.lstat().st_mode
        except FileNotFoundError as error:
            raise ValueError('Static analysis report is missing') from error
    if not stat.S_ISREG(mode) or archive.resolve(strict=True) != archive:
        raise ValueError('Static analysis archive must be a project-local regular file')
    raw = archive.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    bindings = [line for line in lines if line.lstrip().startswith('static-analysis-sha256:')]
    if bindings and bindings != [f'static-analysis-sha256: {digest}']:
        raise ValueError('Static analysis digest is missing, duplicated or different')
    archived = parse_report(raw)
    validate_report(archived, root, 0)
    arguments = []
    if archived['source_scope']['basis'] == production_scope.BASIS:
        arguments = ['--production-scope', archived['source_scope']['production_scope']['scope_file']['path']]
    try:
        process = subprocess.run(
            [sys.executable, '-B', str(Path(__file__).with_name('ios_static_analyzer.py')),
             str(root), '--json', *arguments], capture_output=True, timeout=180, check=False)
    except subprocess.TimeoutExpired as error:
        raise ValueError('Static analysis replay timed out') from error
    current = parse_report(process.stdout)
    if validate_report(current, root, process.returncode) != 'PASS':
        raise ValueError(f'Static analysis replay returned {current["status"]}')
    # Rule findings can arrive in different orders without changing their contents.
    old_findings = collections.Counter(json.dumps(row, sort_keys=True) for row in archived.pop('findings'))
    new_findings = collections.Counter(json.dumps(row, sort_keys=True) for row in current.pop('findings'))
    if archived != current or old_findings != new_findings:
        raise ValueError('Static analysis archive differs from current replay')
    if archive.read_bytes() != raw:
        raise ValueError('Static analysis archive changed during replay')
    return {'status': 'PASS', 'path': archive.relative_to(root).as_posix(), 'report_sha256': digest,
            'source_file_count': current['source_scope']['file_count'],
            'error_count': current['summary']['error_count'], 'warn_count': current['summary']['warn_count']}


def run_check1(project_root, output_dir, production_scope_file=None):
    root = Path(project_root).resolve()
    output = Path(output_dir).resolve()
    result = {'status': 'ERROR', 'error_count': 0, 'warn_count': 0,
              'checker_exit_code': None, 'project_root': str(root), 'report': None}
    folder = None
    try:
        try:
            binding = production_scope.resolve(root, production_scope_file)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError):
            binding = None  # The scanner still produces its structured BLOCKED input report.
        if (production_scope_file is not None
                and (root / production_scope_file).resolve() == output / 'check1_result.json'):
            raise ValueError('report output must not replace its production scope input')
        if binding and str(output / 'check1_result.json') in {
                str(root / row['path']) for row in binding['config_inputs']}:
            raise ValueError('report output must not replace a production configuration')
        output.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix='check1-run-', dir=output))
        result['invocation_directory'] = str(folder)
        final = output / 'check1_result.json'
        if final.exists() or final.is_symlink():
            os.replace(final, folder / 'previous-check1-result')
        report_path = folder / 'report.json'
        with (folder / 'stdout.log').open('w') as stdout, (folder / 'stderr.log').open('w') as stderr:
            process = subprocess.run(
                [sys.executable, '-B', str(Path(__file__).with_name('ios_static_analyzer.py')),
                 str(root), '--json', '--output', str(report_path),
                 *(['--production-scope', production_scope_file] if production_scope_file is not None else [])],
                stdout=stdout, stderr=stderr, timeout=180, check=False)
        result['checker_exit_code'] = process.returncode
        report = parse_report(report_path.read_bytes())
        result['status'] = validate_report(report, root, process.returncode)
        result.update(error_count=report['summary']['error_count'], warn_count=report['summary']['warn_count'])
        temporary = folder / 'validated-report.json'
        shutil.copyfile(report_path, temporary)
        os.replace(temporary, final)
        result['report'] = str(final)
        result['report_sha256'] = hashlib.sha256(final.read_bytes()).hexdigest()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        result.update(status='ERROR', diagnostic=str(error))
    if folder is not None:
        try:
            (folder / 'invocation.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        except OSError as error:
            result.update(status='ERROR', diagnostic=f'Cannot preserve invocation: {error}')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', required=True)
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--shell-summary', action='store_true')
    parser.add_argument('--production-scope', help='project-relative production scope contract; active default is used automatically')
    args = parser.parse_args()
    result = run_check1(args.project_root, args.output_dir, args.production_scope)
    if args.shell_summary:
        print(result['status'], result['error_count'], result['warn_count'])
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit({'PASS': 0, 'FAIL': 1, 'ERROR': 2}[result['status']])


if __name__ == '__main__':
    main()
