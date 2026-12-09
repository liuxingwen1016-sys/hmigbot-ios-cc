"""Read individual Hypium outcomes from a complete native runner log."""
from collections import Counter
import re


SUMMARY = re.compile(
    r'^OHOS_REPORT_RESULT: stream=Tests run: (\d+), Failure: (\d+), Error: (\d+), Pass: (\d+), Ignore: (\d+)\s*$',
    re.MULTILINE,
)
OUTCOMES = {0: 'PASS', -1: 'ERROR', -2: 'FAIL', -3: 'SKIP', -4: 'SKIP'}


def has_run_completion(log: str, failures: int, *, require_delegator: bool) -> bool:
    """Check the reporter trailer and, for native receipts, the device runner exit."""
    codes = re.findall(r'^[ \t]*OHOS_REPORT_CODE\b[^\r\n]*', log, re.MULTILINE)
    times = re.findall(r'^[ \t]*OHOS_REPORT_STATUS:[ \t]*taskconsuming\b[^\r\n]*', log, re.MULTILINE)
    exits = re.findall(r'^[ \t]*TestFinished-ResultCode\b[^\r\n]*', log, re.MULTILINE)
    if len(codes) != 1 or len(times) != 1 or not re.fullmatch(
        r'OHOS_REPORT_STATUS: taskconsuming=\d+(?:\.\d+)?[ \t]*', times[0]
    ):
        return False
    code = codes[0].rstrip(' \t')
    # The reporter uses -1 for a completed assertion failure. The delegator
    # still closes successfully and the case remains failed.
    failed = code == 'OHOS_REPORT_CODE: -1' and failures > 0
    if code != 'OHOS_REPORT_CODE: 0' and not failed:
        return False
    if require_delegator or failed or exits:
        return len(exits) == 1 and exits[0].rstrip(' \t') == 'TestFinished-ResultCode: 0'
    return True


def hook_failure_messages(log: str) -> list[str]:
    """Read native suite/lifecycle errors emitted outside individual case events."""
    records = re.finditer(
        r'OHOS_REPORT_STATUS: (.*?)'
        r'(?=OHOS_REPORT_(?:STATUS(?:_CODE)?|RESULT|CODE|SUM):|TestFinished-Result(?:Code|Msg):|\Z)',
        log, re.DOTALL,
    )
    # Hypium appends this literal suffix to error.message, which may contain
    # newlines or start with "key=value". Neither shape makes it a normal field.
    # An indistinguishable hook-shaped stream is also unsafe as clean evidence.
    return [record[1].strip() for record in records if re.search(
        r', error in (?:beforeAll|afterAll|beforeEach|afterEach) function\s*$', record[1])]


def parse_hypium(log: str) -> dict:
    hook_errors = hook_failure_messages(log)
    if hook_errors:
        raise ValueError('Hypium lifecycle hook failed: ' + '; '.join(hook_errors))
    summaries = SUMMARY.findall(log)
    if len(summaries) != 1:
        raise ValueError('expected exactly one Hypium result summary')
    total, failed, errors, passed, ignored = map(int, summaries[0])
    if not total:
        raise ValueError('Hypium execution did not produce test results')
    fields, active, cases = {}, set(), {}
    for line in log.splitlines():
        if line.startswith('OHOS_REPORT_STATUS: '):
            key, _, value = line.removeprefix('OHOS_REPORT_STATUS: ').partition('=')
            if key in ('class', 'test'):
                fields[key] = value
        elif line.startswith('OHOS_REPORT_STATUS_CODE: '):
            code = int(line.removeprefix('OHOS_REPORT_STATUS_CODE: '))
            identity = (fields.pop('class', ''), fields.pop('test', ''))
            if not all(identity) or identity in cases:
                raise ValueError(f'invalid or duplicate Hypium case: {identity}')
            if code == 1 and identity not in active:
                active.add(identity)
            elif code in OUTCOMES and identity in active:
                active.remove(identity)
                cases[identity] = OUTCOMES[code]
            else:
                raise ValueError(f'unmatched Hypium status {code}: {identity}')
    counts = Counter(cases.values())
    if active or len(cases) != total or [counts[key] for key in ('FAIL', 'ERROR', 'PASS', 'SKIP')] != [
        failed, errors, passed, ignored
    ]:
        raise ValueError('Hypium cases disagree with the result summary')
    if not has_run_completion(log, counts['FAIL'], require_delegator=True):
        raise ValueError('Hypium reporter or delegator completion is missing or invalid')
    return {'counts': dict(counts), 'cases': [
        {'suite': suite, 'test': test, 'status': status} for (suite, test), status in cases.items()
    ]}
