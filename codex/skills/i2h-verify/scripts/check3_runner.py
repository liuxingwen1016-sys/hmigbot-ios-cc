#!/usr/bin/env python3
"""Isolated legacy screenshot measurement; never formal visual acceptance."""
import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time


class Deferred(ValueError):
    pass


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.:_-]{7,127}', value) is not None


def query(command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    if result.returncode or result.stderr.strip():
        raise ValueError('Device enumeration failed: ' + command[0])
    return result.stdout


def targets(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or lines in [['Empty'], ['[Empty]']]:
        return []
    if any(not identifier(line) for line in lines) or len(lines) != len(set(lines)):
        raise ValueError('Ambiguous or invalid device list')
    return lines


def ios_targets(kind):
    if kind == 'physical':
        return targets(query(['idevice_id', '-l']))
    data = json.loads(query(['xcrun', 'simctl', 'list', 'devices', 'booted', '-j']))
    if not isinstance(data, dict) or not isinstance(data.get('devices'), dict):
        raise ValueError('Invalid simulator inventory')
    selected = []
    for rows in data['devices'].values():
        if not isinstance(rows, list):
            raise ValueError('Invalid simulator list')
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get('state'), str)
                    or not identifier(row.get('udid')) or type(row.get('isAvailable', True)) is not bool):
                raise ValueError('Invalid simulator entry')
            if row['state'] == 'Booted' and row.get('isAvailable', True):
                selected.append(row['udid'])
    if len(selected) != len(set(selected)):
        raise ValueError('Duplicate simulator identity')
    return selected


def select_devices(hos=None, ios=None, kind=None):
    if bool(ios) != bool(kind) or (kind is not None and kind not in {'simulator', 'physical'}):
        raise ValueError('Explicit iOS selection requires ID and type')
    if (hos is not None and not identifier(hos)) or (ios is not None and not identifier(ios)):
        raise ValueError('Invalid explicit device identifier')
    try:
        devices = targets(query(['hdc', 'list', 'targets']))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise Deferred(str(error)) from error
    if (hos and hos not in devices) or (not hos and len(devices) != 1):
        raise Deferred('HDC target offline, missing or ambiguous')
    hos = hos or devices[0]
    if ios:
        if ios not in ios_targets(kind):
            raise ValueError('Selected iOS target is unavailable')
    else:
        try:
            candidates = [(device, category) for category in ['simulator', 'physical']
                          for device in ios_targets(category)]
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise Deferred('Cannot fully enumerate iOS targets: ' + str(error)) from error
        if len(candidates) != 1:
            raise Deferred('iOS target missing or ambiguous')
        ios, kind = candidates[0]
    return {'hos_device': hos, 'ios_device': ios, 'ios_device_type': kind}


def recheck(selected):
    if selected['hos_device'] not in targets(query(['hdc', 'list', 'targets'])):
        raise ValueError('Selected HDC target went offline')
    if selected['ios_device'] not in ios_targets(selected['ios_device_type']):
        raise ValueError('Selected iOS target went offline')


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def number(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 100


def checked_file(path, folder):
    path = Path(path)
    resolved = path.resolve(strict=True)
    relative = path.absolute().relative_to(folder)
    current = folder
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('Linked measurement artifact')
    resolved.relative_to(folder)
    if not resolved.is_file():
        raise ValueError('Missing measurement artifact')
    return resolved


def validate_measurement(folder):
    folder = Path(folder).resolve()
    report = checked_file(folder / 'screenshots/comparison/comparison-results.json', folder)
    value = json.loads(report.read_text(encoding='utf-8'), object_pairs_hook=unique_object,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    summary, rows = value['summary'], value['comparisons']
    if not isinstance(summary, dict) or not isinstance(rows, list) or not rows:
        raise ValueError('Empty or malformed comparison report')
    if type(summary['total']) is not int or summary['total'] != len(rows):
        raise ValueError('Invalid comparison count')
    counts, scores = Counter(), []
    for row in rows:
        if not isinstance(row, dict) or row.get('status') not in {'match', 'similar', 'different'} or not number(row.get('similarity')):
            raise ValueError('Invalid comparison item')
        counts[row['status']] += 1
        scores.append(row['similarity'])
        for key, category in [('ios_path', 'ios'), ('harmonyos_path', 'harmonyos')]:
            path = Path(row[key])
            if not path.is_absolute():
                path = folder / path
            path = checked_file(path, folder)
            path.relative_to(folder / 'screenshots' / category)
            if path.suffix.lower() not in {'.png', '.jpeg', '.jpg'} or path.stat().st_size == 0:
                raise ValueError('Invalid screenshot artifact')
    for key, expected in [('matched', counts['match']), ('similar', counts['similar']),
                          ('different', counts['different']), ('error', 0), ('missing_harmonyos', 0)]:
        if type(summary[key]) is not int or summary[key] != expected:
            raise ValueError('Comparison counters disagree')
    average = summary['avg_similarity']
    if not number(average) or not math.isclose(average, round(sum(scores) / len(scores), 2), rel_tol=0, abs_tol=0.005000001):
        raise ValueError('Comparison mean disagrees')
    return average


def stop_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        process.wait()
        return
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        # Do not reap the group leader yet: its PID must not be reused before KILL.
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            process.wait()
            return
        except PermissionError:
            # A denied existence probe is not evidence that descendants have exited.
            pass
        time.sleep(0.05)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def run_measurement(project, source, output, *, skip='0', hos=None, ios=None, kind=None, timeout=300):
    result = {'status': 'ERROR', 'result_scope': 'MEASUREMENT_ONLY', 'formal_visual_verified': False,
              'foreground_capture_only': True, 'recorded_state_arrival': False,
              'host_hdc_service_may_autostart': True, 'avg_similarity': None, 'child_exit_code': None}
    folder, process = None, None
    try:
        output = Path(output).resolve()
        output.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix='check3-run-', dir=output))
        result['run_directory'] = str(folder)
        if skip not in {'0', '1'} or type(timeout) is not int or not 1 <= timeout <= 1800:
            raise ValueError('Invalid SKIP_CHECK3 or capture timeout')
        if sys.version_info < (3, 10):
            raise ValueError('Requires Python 3.10+')
        if skip == '1':
            result.update(status='SKIP', reason='Explicit SKIP_CHECK3=1')
        else:
            if os.name != 'posix' or sys.version_info < (3, 10):
                raise ValueError('Requires Python 3.10+ and POSIX process groups')
            project, source = Path(project).resolve(strict=True), Path(source).resolve(strict=True)
            if not project.is_dir() or not source.is_dir():
                raise ValueError('Invalid source/project root')
            selected = select_devices(hos, ios, kind)
            result['selection'] = selected
            recheck(selected)
            command = ['bash', str(Path(__file__).with_name('run_check3.sh')), '--ios-root', str(source),
                       '--harmonyos-root', str(project), '--output', str(folder),
                       '--hos-device', selected['hos_device'], '--ios-device', selected['ios_device'],
                       '--ios-device-type', selected['ios_device_type']]
            with (folder / 'stdout.log').open('w') as stdout, (folder / 'stderr.log').open('w') as stderr:
                process = subprocess.Popen(command, cwd=project, stdout=stdout, stderr=stderr, start_new_session=True)
                try:
                    result['child_exit_code'] = process.wait(timeout=timeout)
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    try:
                        stop_group(process)
                    finally:
                        # Preserve the real exit even if the host rejects a later group probe.
                        if process.poll() is None:
                            process.kill()
                            process.wait()
                        result['child_exit_code'] = process.returncode
                    raise ValueError('Capture timed out or interrupted')
            if result['child_exit_code'] != 0:
                raise ValueError('Capture subprocess failed')
            recheck(selected)
            result['avg_similarity'] = validate_measurement(folder)
            result['status'] = 'MEASURED'
    except Deferred as error:
        result.update(status='DEFERRED', reason=str(error))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        result.update(status='ERROR', reason=str(error))
    if folder is not None:
        try:
            payload = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
            (folder / 'invocation.json').write_text(payload, encoding='utf-8')
            final = output / 'check3-status.json'
            if final.is_dir():
                raise OSError('Status output is not a file')
            if final.exists() or final.is_symlink():
                os.replace(final, folder / 'previous-check3-status.json')
            temporary = folder / 'status.json'
            temporary.write_text(payload, encoding='utf-8')
            os.replace(temporary, final)
        except OSError as error:
            result.update(status='ERROR', reason='Cannot preserve measurement status: ' + str(error))
    return result


def main():
    if os.name == 'posix':
        def interrupted(signum, frame):
            raise KeyboardInterrupt()
        signal.signal(signal.SIGTERM, interrupted)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', required=True)
    parser.add_argument('--ios-root', required=True)
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--skip-check3', default='0')
    parser.add_argument('--hos-device')
    parser.add_argument('--ios-device')
    parser.add_argument('--ios-device-type')
    parser.add_argument('--timeout', type=int, default=300)
    parser.add_argument('--shell-summary', action='store_true')
    args = parser.parse_args()
    result = run_measurement(args.project_root, args.ios_root, args.output_dir, skip=args.skip_check3,
                             hos=args.hos_device, ios=args.ios_device, kind=args.ios_device_type, timeout=args.timeout)
    if args.shell_summary:
        print(result['status'], result['avg_similarity'] if result['avg_similarity'] is not None else '-')
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(2 if result['status'] == 'ERROR' else 0)


if __name__ == '__main__':
    main()
