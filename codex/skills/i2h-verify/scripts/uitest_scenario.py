"""Incremental native scenario receipts and bounded, hash-bound layout projections."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tempfile

PLAN_SCRIPTS = Path(__file__).resolve().parents[2] / 'i2h-plan/scripts'
sys.path.insert(0, str(PLAN_SCRIPTS))
from native_scenario_evidence import (CONTRACT, CAUSES, _attribute_bool, checked_layout, focused_window,
                                      validate_bundle)


def _validated_context(context):
    """Reject a blank bundle or an unsigned runner context before any receipt exists."""
    if not isinstance(context, dict) or not context.get('device'):
        raise ValueError('signed package, device, runner and fixture context required')
    validate_bundle(context.get('bundle'))
    if (any(re.fullmatch('[0-9a-f]{64}', str(context.get(k, ''))) is None
            for k in ('hap_sha256', 'runner_sha256', 'fixture_sha256'))
            or set(context) & {'cases', 'planned_cases', 'evidence_contract', 'case_fixture_setup'}):
        raise ValueError('signed package, device, runner and fixture context required')
    return context


def _resume_helpers():
    """Reuse the replay contract that also admits the finished chain."""
    if str(PLAN_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(PLAN_SCRIPTS))
    from acceptance_plan import RESUME_CONTEXT, load_run, resume_prefix
    return RESUME_CONTEXT, load_run, resume_prefix


class ScenarioRecorder:
    def __init__(self, run_dir, context, planned_cases, *, output='results.json'):
        self.input_root = Path(run_dir).absolute()
        self.root = Path(run_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        if (not isinstance(planned_cases, list) or not planned_cases
                or any(not isinstance(n, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', n) is None for n in planned_cases)
                or len(set(planned_cases)) != len(planned_cases)):
            raise ValueError('ordered unique planned cases required')
        context = _validated_context(context)
        self.path = self.root / output
        if self.path.parent != self.root or self.path.is_symlink() or self.path.exists():
            raise ValueError('write a new receipt in its run directory')
        self.data = {**context, 'schema_version': 1, 'evidence_contract': CONTRACT,
                     'planned_cases': list(planned_cases), 'cases': {}, 'case_fixture_setup': {}}
        self.active = None
        self.paused = False
        self._save()

    def _save(self):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.root, delete=False) as f:
                temporary = Path(f.name)
                json.dump(self.data, f, ensure_ascii=False, indent=2)
                f.write('\n')
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def fixture(self, scenario, *, ready, reason=''):
        if self.paused:
            raise ValueError('a paused checkpoint accepts no further fixture records')
        if (scenario not in self.data['planned_cases'] or scenario in self.data['cases']
                or scenario in self.data['case_fixture_setup'] or type(ready) is not bool
                or (not ready and (not isinstance(reason, str) or not reason.strip()))):
            raise ValueError('fixture must precede a unique planned scenario')
        self.data['case_fixture_setup'][scenario] = {'status': 'PASS' if ready else 'FAIL',
                                                    **({'reason': reason} if not ready else {})}
        self._save()
        return ready

    @contextmanager
    def case(self, scenario):
        if self.paused:
            raise ValueError('a paused checkpoint accepts no further scenarios')
        if (self.active is not None or scenario not in self.data['planned_cases']
                or scenario in self.data['cases']
                or self.data['case_fixture_setup'].get(scenario, {}).get('status') == 'FAIL'):
            raise ValueError('scenario already run, unknown, active or fixture rejected')
        self.active = scenario
        case = {'status': 'ERROR', 'reason': 'scenario interrupted before terminal result',
                'passed_steps': [], 'evidence': {}, 'failure_diagnostic': {'stage': 'runner'}}
        self.data['cases'][scenario] = case
        self._save()
        try:
            yield self
            if not case['passed_steps']:
                raise ValueError('a passing scenario requires observed steps')
            for ref in case['evidence'].values():
                checked_layout(self.root, ref, self.data['bundle'])
            case['status'] = 'PASS'
            case.pop('reason', None)
            case.pop('failure_diagnostic', None)
        except BaseException as error:
            case['status'] = 'FAIL' if isinstance(error, AssertionError) else 'ERROR'
            case['reason'] = f'{type(error).__name__}: {error}'
            if isinstance(getattr(error, 'diagnostic', None), dict):
                case['checkpoint_diagnostic'] = error.diagnostic
                case['failure_diagnostic'] = {'stage': 'checkpoint'}
            if getattr(error, 'windows', None):
                case['focused_windows'] = error.windows
                case['failure_diagnostic'] = {'stage': 'foreground'}
            raise
        finally:
            self.active = None
            self._save()

    def step(self, name, layout, *, checkpoint):
        if (self.active is None or not isinstance(name, str)
                or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name) is None
                or not isinstance(checkpoint, str) or not checkpoint.strip() or len(checkpoint) > 128):
            raise ValueError('an active scenario and explicit semantic step/checkpoint required')
        if self.paused:
            raise ValueError('a paused checkpoint accepts no further steps')
        case = self.data['cases'][self.active]
        if name in case['evidence']:
            raise ValueError('duplicate semantic step')
        # A relative layout would silently resolve against the caller's cwd, so
        # demand an absolute in-run path and say so.
        if not isinstance(layout, (str, Path)) or not Path(layout).is_absolute():
            raise ValueError('step layout must be an absolute path inside this run, not a relative one')
        path = Path(layout)
        base = next((base for base in (self.input_root, self.root) if path.is_relative_to(base)), None)
        if base is None:
            raise ValueError('step layout must be an absolute path inside this run')
        lexical = self.root / path.relative_to(base)
        if (not lexical.resolve(strict=True).is_relative_to(self.root)
                or any(p.is_symlink() for p in (lexical, *lexical.parents)
                       if p != self.root and p.is_relative_to(self.root))):
            raise ValueError('step layout must not use symbolic links')
        ref = {'layout': path.relative_to(base).as_posix(), 'layout_sha256': sha256(path.read_bytes()).hexdigest(),
               'checkpoint': checkpoint}
        checked_layout(self.root, ref, self.data['bundle'])
        case['passed_steps'].append(name)
        case['evidence'][name] = ref
        self._save()

    def pause(self, *, fixture_ready):
        """Freeze a readable receipt at a clean scenario boundary without losing evidence.

        The full planned denominator, every per-scenario fixture receipt and the
        observed step evidence stay in place; only the boundary markers are added.
        """
        if fixture_ready is not True:
            raise ValueError('pause requires fixture_ready=True after re-observing the boundary fixture')
        if self.paused:
            raise ValueError('this receipt is already paused at a scenario boundary')
        if self.active is not None:
            raise ValueError('cannot pause while a scenario is active; finish or fail it first')
        planned = self.data['planned_cases']
        completed = list(self.data['cases'])
        if not completed or len(completed) >= len(planned) or completed != planned[:len(completed)]:
            raise ValueError('pause requires a non-empty, unfinished ordered passing prefix')
        for scenario in completed:
            case = self.data['cases'][scenario]
            if case.get('status') != 'PASS':
                raise ValueError('pause requires every completed scenario to have passed')
            for ref in case.get('evidence', {}).values():
                checked_layout(self.root, ref, self.data['bundle'])
        setups = self.data['case_fixture_setup']
        if (not isinstance(setups, dict) or set(setups) - set(completed)
                or any(not isinstance(setup, dict) or setup.get('status') != 'PASS'
                       for setup in setups.values())):
            raise ValueError('pause rejects failed or unrun fixture records at a clean boundary')
        self.data['status'] = 'PAUSED_AT_SCENARIO_BOUNDARY'
        self.data['next_scenario'] = planned[len(completed)]
        self.data['fixture_setup'] = {'status': 'PASS'}
        self.paused = True
        self._save()
        return self.path

    @classmethod
    def resume(cls, run_dir, context, checkpoint, *, fixture_ready):
        """Start a fresh suffix run from a paused checkpoint without rewriting the parent."""
        if fixture_ready is not True:
            raise ValueError('resume requires fixture_ready=True before starting a new run')
        context = _validated_context(context)
        resume_context, load_run, resume_prefix = _resume_helpers()
        previous = load_run(Path(checkpoint))
        for key in (*resume_context, 'bundle'):
            if key != 'evidence_contract' and previous.data.get(key) != context.get(key):
                raise ValueError('resumed run context differs from its checkpoint')
        if previous.data.get('evidence_contract') != CONTRACT:
            raise ValueError('resume requires a native scenario receipt checkpoint')
        completed = resume_prefix(previous.data, {**context, 'evidence_contract': CONTRACT},
                                  previous.data['planned_cases'])
        resumed = cls(run_dir, context, previous.data['planned_cases'][len(completed):])
        resumed.data['resume_from'] = {**previous.reference(), 'prior_passes': completed}
        resumed.data['fixture_setup'] = {'status': 'PASS'}
        resumed._save()
        return resumed


class RecordNotObserved(AssertionError):
    pass


def reveal_record(read_layout, ready, reveal, *, bundle, max_actions=6):
    """Observe before and after approved search/scroll actions; never credit an invisible save."""
    if type(max_actions) is not int or not 0 <= max_actions <= 30:
        raise ValueError('max_actions must be between 0 and 30')
    previous = None
    for action in range(max_actions + 1):
        tree = read_layout()
        focused_window(tree, bundle)
        if ready(tree):
            return {'tree': tree, 'actions': action}
        digest = sha256(json.dumps(tree, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if digest == previous or action == max_actions:
            raise RecordNotObserved('record not observed after bounded UI reveal; storage outcome is unproven')
        previous = digest
        reveal(action + 1)


def _projection_visible(attributes):
    """Read one node's own visible flag: absent means unknown, an illegal value hides its subtree."""
    if 'visible' not in attributes:
        return None
    try:
        return _attribute_bool(attributes, 'visible')
    except ValueError:
        return False


def _projected_source(path, run_root):
    """Resolve the raw artifact and the name a model may see; never a host absolute path."""
    given = Path(path)
    if run_root is None:
        # Keep the caller's own relative name for compatibility; an absolute or
        # traversal-heavy input degrades to its basename instead of leaking a host path.
        name = given.name if given.is_absolute() or '..' in given.parts else given.as_posix()
        return given, name
    input_root = Path(run_root).absolute()
    if input_root.is_symlink():
        raise ValueError('run_root must be the run directory itself, not a symbolic link')
    root = input_root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('run_root must be a run directory')
    if given.is_absolute():
        # A platform parent alias may spell the very same run root differently (macOS resolves
        # /var to /private/var), so an absolute input is measured against both spellings. Taking
        # the run-relative name instead of resolving the input first keeps in-run symlinks visible.
        for base in (input_root, root):
            if given.is_relative_to(base):
                relative = given.relative_to(base)
                break
        else:
            raise ValueError('layout must stay inside the run root')
    else:
        relative = given
    if '..' in relative.parts:
        raise ValueError('layout must stay inside the run root')
    # Re-anchor on the canonical root, then audit that spelling for links and escapes.
    lexical = root / relative
    if lexical.is_symlink() or any(part.is_symlink() for part in lexical.parents
                                   if part != root and part.is_relative_to(root)):
        raise ValueError('layout must not use symbolic links inside the run root')
    resolved = lexical.resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError('layout must be a readable file inside the run root')
    return resolved, lexical.relative_to(root).as_posix()


def project_layout(path, *, bundle, watched_ids=(), max_nodes=80, max_text=160, run_root=None):
    """Bound model input, retain the raw artifact and disclose every truncation."""
    if (type(max_nodes) is not int or not 1 <= max_nodes <= 200
            or type(max_text) is not int or not 1 <= max_text <= 1000):
        raise ValueError('invalid projection limits')
    if (not isinstance(watched_ids, (tuple, list)) or len(watched_ids) > 16
            or any(not isinstance(i, str) or not i.strip() or len(i) > 128 for i in watched_ids)
            or len(set(watched_ids)) != len(watched_ids)):
        raise ValueError('projection accepts at most 16 unique watched IDs')
    validate_bundle(bundle)
    path, raw_path = _projected_source(path, run_root)
    raw = path.read_bytes()
    tree = json.loads(raw)
    window = focused_window(tree, bundle)
    window_attrs = window['attributes']
    window_bundle, window_host = window_attrs.get('bundleName'), window_attrs.get('hostWindowId')
    nodes, total, matched = [], 0, set()
    stack = [(window, window_bundle, window_host)]
    while stack:
        node, inherited_bundle, inherited_host = stack.pop()
        attrs = node.get('attributes', {})
        bundle_name = attrs.get('bundleName', inherited_bundle)
        host_window = attrs.get('hostWindowId', inherited_host)
        # Only the approved bundle and native window, and never a nested extension, project.
        if bundle_name != window_bundle or host_window != window_host or attrs.get('type') == 'UIExtensionComponent':
            continue
        visible = _projection_visible(attrs)
        if visible is False:
            continue
        stack.extend((child, bundle_name, host_window) for child in reversed(node.get('children', [])))
        if visible is not True or not (attrs.get('id') or attrs.get('text')):
            continue
        if watched_ids and attrs.get('id') not in watched_ids:
            continue
        total += 1
        matched.add(attrs.get('id'))
        if len(nodes) == max_nodes:
            continue
        row = {k: attrs[k] for k in ('id', 'type', 'text', 'bounds', 'origBounds', 'enabled',
                                   'clickable', 'checked', 'selected') if k in attrs}
        if isinstance(row.get('text'), str) and len(row['text']) > max_text:
            row['text'] = row['text'][:max_text]
            row['text_truncated'] = True
        nodes.append(row)
    return {'projection_only': True, 'raw_path': raw_path, 'raw_sha256': sha256(raw).hexdigest(),
            'bundle': bundle, 'page_path': window['attributes']['pagePath'], 'nodes': nodes,
            'omitted_nodes': total - len(nodes), 'missing_ids': [i for i in watched_ids if i not in matched]}
