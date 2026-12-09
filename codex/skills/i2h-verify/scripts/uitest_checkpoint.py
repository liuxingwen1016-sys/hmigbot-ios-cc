"""Capture a ready HarmonyOS checkpoint with a project's native UITest runner."""
from collections.abc import Callable, Collection
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
from subprocess import TimeoutExpired
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time
from uuid import uuid4
import warnings

from uitest_action import ForegroundError, _bounds, _is_focused, _toggle_state, native, require_focused_app


_MAX_WATCHED_IDS = 16
_MAX_MATCHES_PER_ID = 3
_MAX_MODAL_ANCESTORS = 4
_MODAL_TYPES = {'SheetWrapper', 'SheetPage', 'ModalPage', 'AlertDialog', 'ActionSheet', 'Dialog', 'Popup'}


class CheckpointTimeout(RuntimeError):
    """The authorized application was visible, but the expected state never arrived."""

    def __init__(self, *args, diagnostic=None):
        super().__init__(*args)
        self.diagnostic = diagnostic


class _EmptyLayoutOutput(RuntimeError):
    """The layout command returned normally without acknowledging any file."""


def _normalized_watched_ids(watched_ids):
    if watched_ids is None:
        return ()
    if (not isinstance(watched_ids, Collection) or isinstance(watched_ids, (str, bytes))
            or len(watched_ids) > _MAX_WATCHED_IDS
            or any(not isinstance(value, str) or not value.strip() or len(value) > 128
                   for value in watched_ids)):
        raise ValueError('watched_ids must contain up to 16 nonblank IDs of at most 128 characters')
    return tuple(sorted(set(watched_ids)))


def _observed_flag(value):
    """Read one dumped flag strictly: the native bool or 'true'/'false', never 1/0."""
    return {'true': True, 'false': False}.get(_toggle_state(value))


def _checkpoint_timeout(message, tree, bundle, watched_ids, stage):
    if not watched_ids:
        return CheckpointTimeout(message)

    matches = {node_id: [] for node_id in watched_ids}
    truncated = set()
    modal_index = 0

    def visit(node, window_id, modal_ancestors):
        nonlocal modal_index
        if not isinstance(node, dict):
            return
        attrs = node.get('attributes', {})
        if (not isinstance(attrs, dict) or _observed_flag(attrs.get('visible')) is False
                or attrs.get('bundleName') not in (None, '', bundle)
                or (window_id and attrs.get('hostWindowId') not in (None, '', window_id))
                or attrs.get('type') == 'UIExtensionComponent'):
            return

        kind = attrs.get('type')
        if isinstance(kind, str) and kind in _MODAL_TYPES:
            modal_index += 1
            modal_ancestors = (*modal_ancestors, {'type': kind, 'index': modal_index})[-_MAX_MODAL_ANCESTORS:]
        if _observed_flag(attrs.get('visible')) is True:
            for node_id in watched_ids:
                if node_id not in (attrs.get('id'), attrs.get('key')):
                    continue
                raw_bounds = attrs.get('bounds')
                bounds = _bounds(attrs) if isinstance(raw_bounds, str) and len(raw_bounds) <= 64 else None
                observation = {
                    'type': kind if isinstance(kind, str) and re.fullmatch(r'[A-Za-z_][\w.-]{0,63}', kind) else None,
                    'bounds': list(bounds) if bounds else None,
                    'enabled': _observed_flag(attrs.get('enabled')),
                    'clickable': _observed_flag(attrs.get('clickable')),
                    'modal_ancestors': list(modal_ancestors),
                }
                if observation not in matches[node_id]:
                    if len(matches[node_id]) == _MAX_MATCHES_PER_ID:
                        truncated.add(node_id)
                    else:
                        matches[node_id].append(observation)
        children = node.get('children')
        if isinstance(children, list):
            for child in children:
                visit(child, window_id, modal_ancestors)

    for window in tree.get('children', []):
        attrs = window.get('attributes', {})
        if attrs.get('bundleName') == bundle and _is_focused(attrs) and attrs.get('pagePath'):
            visit(window, attrs.get('hostWindowId'), ())

    return CheckpointTimeout(message, diagnostic={
        'stage': stage,
        'matched': {node_id: observations for node_id, observations in matches.items() if observations},
        'missing_ids': [node_id for node_id, observations in matches.items() if not observations],
        'truncated_ids': sorted(truncated),
    })


def core_vision_ocr_preflight(send: Callable[..., str]) -> dict | None:
    """Return a known environment block for Core Vision Kit OCR on an emulator."""
    model = send('shell', 'param', 'get', 'const.product.model').strip()
    if model.casefold() != 'emulator':
        return None
    return {
        'status': 'BLOCKED',
        'reason': 'Core Vision Kit OCR requires a supported device. This target reports model emulator.',
        'device_capability': 'core_vision_ocr',
        'failure_diagnostic': {
            'stage': 'device_preflight',
            'device_model': model,
            'reference': 'https://developer.huawei.com/consumer/en/doc/doccenter-capabilities/core-vision-introduction/',
        },
    }


def _remove_remote_capture(remote, send):
    message = send('shell', 'rm', '-f', remote)
    if isinstance(message, str) and hdc_failure_details(0, message, '') is not None:
        raise RuntimeError('device rejected removal of the capture artifact')


def capture_uitest_artifact(destination, *, kind, send, layout_mode="standard", layout_attributes=()):
    """Download one capture and retire only the remote file created for this call.

    send must run HDC on the authorized device with its normal timeout and
    logging, raising on transport and device-command errors.
    extended requests native dumpLayout -a attributes without translating the
    returned tree or inferring unavailable accessibility/appearance values.
    layout_attributes requests native -e fields on devices that support them;
    unsupported options fail without silently falling back to a weaker capture.
    """
    if layout_mode not in {'standard', 'extended'}:
        raise ValueError('layout_mode must be standard or extended')
    if kind != 'layout' and layout_mode != 'standard':
        raise ValueError('layout_mode applies only to layout captures')
    if (not isinstance(layout_attributes, (tuple, list)) or len(layout_attributes) > 16
            or any(not isinstance(name, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', name)
                   for name in layout_attributes) or len(set(layout_attributes)) != len(layout_attributes)):
        raise ValueError('layout_attributes must be at most 16 distinct native attribute names')
    if kind != 'layout' and layout_attributes:
        raise ValueError('layout_attributes applies only to layout captures')
    destination = Path(destination)
    suffix = destination.suffix.lower()
    if kind == 'layout' and suffix == '.json':
        command = ('uitest', 'dumpLayout')
        if layout_mode == 'extended':
            command += ('-a',)
        if layout_attributes:
            command += ('-e', ','.join(layout_attributes))
        command += ('-p',)
    elif kind == 'image' and suffix in ('.png', '.jpeg', '.jpg'):
        command = ('snapshot_display', '-f')
    else:
        raise ValueError('expected a JSON layout or PNG/JPEG image destination')
    remote = f'/data/local/tmp/i2h-uitest-{uuid4().hex}{suffix}'
    capture_confirmed = False
    try:
        with TemporaryDirectory(dir=destination.parent, prefix='.i2h-uitest-') as temporary:
            local = Path(temporary) / destination.name
            message = send('shell', *command, remote)
            if kind == 'image' and hdc_failure_details(0, message, '') is not None:
                raise RuntimeError(f'Screenshot command rejected the requested image: {message.strip()}')
            if kind == 'layout' and not any(
                line.removeprefix('DumpLayout saved to:').strip() == remote
                for line in message.splitlines() if line.startswith('DumpLayout saved to:')
            ):
                failure = _EmptyLayoutOutput if message == '' else RuntimeError
                raise failure(f'UITest did not confirm the requested layout: {message.strip()}')
            capture_confirmed = True
            send('file', 'recv', remote, str(local))
            raw = local.read_bytes()
            if kind == 'layout':
                payload = json.loads(raw)
                if not isinstance(payload, dict) or not ('children' in payload or 'attributes' in payload):
                    raise ValueError('downloaded file is not a UITest layout')
            else:
                signature = b'\x89PNG\r\n\x1a\n' if suffix == '.png' else b'\xff\xd8\xff'
                if not raw.startswith(signature):
                    raise ValueError('downloaded screenshot has the wrong image format')
                payload = destination
            local.replace(destination)
    except (OSError, RuntimeError, TimeoutExpired, ValueError, KeyboardInterrupt) as error:
        error.remote_uitest_artifact = remote
        if hasattr(error, 'add_note'):
            error.add_note(f'UITest remote artifact, if present: {remote}')
        if capture_confirmed:
            try:
                _remove_remote_capture(remote, send)
            except (OSError, RuntimeError, TimeoutExpired, ValueError):
                error.remote_uitest_cleanup = 'FAILED'
                if hasattr(error, 'add_note'):
                    error.add_note('Removal of the confirmed remote UITest capture failed')
            else:
                error.remote_uitest_cleanup = 'REMOVED'
        raise
    try:
        _remove_remote_capture(remote, send)
    except (OSError, RuntimeError, TimeoutExpired, ValueError) as error:
        warnings.warn(f'UITest evidence saved locally, remote cleanup failed for {remote}: {error}',
                      RuntimeWarning, stacklevel=2)
    return payload


def _write_evidence(path, data):
    with NamedTemporaryFile(dir=path.parent, mode='wb', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def write_visual_arrival(spec_root, destination, *, pair, capture_run_id, device_id,
                         screenshot, layout, matched_tree, build_receipt, install_receipt,
                         landing_evidence=None, appearance_context=None, pre_capture_tree=None,
                         background_rows=None):
    """Bind confirmed native artifacts and any appearance observed for those frames."""
    root = Path(spec_root).resolve()
    destination = Path(destination).resolve()
    destination.relative_to(root)

    def artifact(path):
        path = Path(path).resolve()
        name = path.relative_to(root).as_posix()
        data = path.read_bytes()
        if not data:
            raise ValueError(f'empty visual artifact: {name}')
        return {'path': name, 'sha256': hashlib.sha256(data).hexdigest()}, data

    if not all(isinstance(value, str) and value.strip() for value in (capture_run_id, device_id)):
        raise ValueError('visual arrival requires capture run and device identities')
    if appearance_context is not None and (
        not isinstance(appearance_context, dict)
        or appearance_context.keys() - {'color_scheme', 'app_mode'}
        or appearance_context.get('color_scheme') not in ('light', 'dark')
        or ('app_mode' in appearance_context and appearance_context['app_mode'] not in ('system', 'light', 'dark'))
    ):
        raise ValueError('invalid observed appearance_context for the native arrival')
    appearance = {'appearance_context': dict(appearance_context)} if appearance_context is not None else {}
    tree_ref, raw_layout = artifact(layout)
    if json.loads(raw_layout) != matched_tree:
        raise ValueError('saved layout differs from the state-ready tree')
    predicate = pair.get('target_observation')
    if predicate is not None:
        if not isinstance(pre_capture_tree, dict):
            raise ValueError('approved visual arrival requires the pre-capture native tree')
        before = native.observe_state(pre_capture_tree, predicate, include_active_layer=True,
                                      background_rows=background_rows)
        observed = native.observe_state(matched_tree, predicate, include_active_layer=True,
                                        background_rows=background_rows)
        if before['active_layer'] != observed['active_layer']:
            raise ValueError('active native layer changed during screenshot')
        identity = {'declared_page_id': pair['page_id'], 'declared_state_id': pair['state_id'],
                    'page_state_observation': {**observed, 'layout_sha256': tree_ref['sha256']}}
        raw_before = (json.dumps(pre_capture_tree, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
        before_sha = hashlib.sha256(raw_before).hexdigest()
        before_path = destination.with_name(f'{destination.stem}.before-{before_sha}.json')
        identity['pre_capture_tree'] = {'path': before_path.relative_to(root).as_posix(), 'sha256': before_sha}
        identity['pre_capture_observation'] = {**before, 'layout_sha256': before_sha}
    else:
        identity = {'observed_page_id': pair['page_id'], 'observed_state_id': pair['state_id'],
                    'identity_origin': 'legacy_runner_declared_not_native_observation'}
    screenshot_ref, _ = artifact(screenshot)
    build_ref, _ = artifact(build_receipt)
    install_ref, _ = artifact(install_receipt)
    landing_ref = artifact(landing_evidence)[0] if landing_evidence else tree_ref
    receipt = {
        'status': 'PASS', 'pair_id': pair['pair_id'], 'arrival_mode': pair['arrival_mode'],
        **identity,
        'capture_run_id': capture_run_id, 'device_id': device_id,
        'build_receipt': build_ref, 'install_receipt': install_ref, 'landing_evidence': landing_ref,
        'frames': [{'comparison_id': frame['comparison_id'], 'harmony_png': screenshot_ref,
                    'harmony_xml': tree_ref, **appearance} for frame in pair['comparisons']],
    }
    if predicate is not None:
        _write_evidence(before_path, raw_before)
    _write_evidence(destination, (json.dumps(receipt, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
    return receipt


def _status_bar_only_layout(tree):
    windows = tree.get('children', [])
    if len(windows) != 1:
        return False
    window = windows[0]
    attrs = window.get('attributes', {})
    bars = window.get('children', [])
    if (attrs.get('bundleName') != 'com.ohos.sceneboard'
            or attrs.get('type') != 'WindowScene' or attrs.get('focused') != 'false'
            or attrs.get('pagePath') != '' or attrs.get('hitTestBehavior') != 'HitTestMode.None'
            or attrs.get('clickable') != 'false' or not isinstance(bars, list) or len(bars) != 1
            or not isinstance(bars[0], dict)):
        return False
    bar = bars[0].get('attributes', {})
    root = tree.get('attributes', {})
    bounds = attrs.get('bounds')
    if (not isinstance(root, dict) or not isinstance(bar, dict)
            or bar.get('id') != 'StatusBarBox' or bar.get('type') != '__Common__'
            or bar.get('focused') != 'false' or bar.get('clickable') != 'false'
            or not isinstance(bounds, str) or bounds != bar.get('bounds')
            or bounds != root.get('bounds')):
        return False
    box = _bounds(attrs)
    return box is not None and box[:2] == (0, 0) and box[2] > box[3]


def capture_checkpoint(
    name: str,
    *,
    bundle: str,
    read_layout: Callable[[str], dict],
    is_ready: Callable[[dict], bool],
    capture_image: Callable[[str], None],
    approved_images: Collection[str] | None,
    record_arrival: Callable[..., None] | None = None,
    timeout: float = 8,
    interval: float = 0.15,
    image_ready_seconds: float = 0,
    watched_ids: Collection[str] | None = None,
    target_observation: dict | None = None,
    background_rows: dict[str, str] | None = None,
) -> dict:
    """Return the matched tree and capture an image only in the requested scope.

    The adapter persists each layout at the checkpoint name, replacing prior
    samples, and sets its own transport timeout. With an arrival callback,
    the same readiness predicate and app focus must hold after the screenshot.
    The callback receives the post-capture tree persisted by the adapter.
    With target_observation, both samples must satisfy the approved predicate
    in the same active modal layer. The callback also receives pre_capture_tree.
    With background_rows, both samples must match the approved backdrop fixture.
    The deadline bounds readiness polling. Synchronous capture and confirmation
    commands already started use the adapter's transport timeout. An empty
    dumpLayout reply or an isolated system status-bar dump may trigger one
    shared layout retry before the original deadline. If it interrupts image
    confirmation, a new image and confirmation must finish within that deadline
    before recording an arrival.
    Optional watched IDs add geometry from the last focused observation to
    CheckpointTimeout.diagnostic.
    """
    if not math.isfinite(timeout) or not math.isfinite(interval) or timeout <= 0 or interval <= 0:
        raise ValueError('checkpoint timeout and interval must be finite and positive')
    if not math.isfinite(image_ready_seconds) or not 0 <= image_ready_seconds < timeout:
        raise ValueError('image readiness duration must be nonnegative and less than the timeout')
    watched_ids = _normalized_watched_ids(watched_ids)
    if background_rows and target_observation is None:
        raise ValueError('visual background rows require an approved target observation')
    if target_observation is not None:
        target_observation = native.validate_state_predicate(target_observation)
        if target_observation['bundle'] != bundle or record_arrival is None:
            raise ValueError('approved visual checkpoint requires its target bundle and an arrival callback')
    wants_image = approved_images is None or name in approved_images
    ready_since = None
    deadline = time.monotonic() + timeout
    retry_used = False
    recapturing = False

    def wait_for_layout_retry():
        nonlocal retry_used, ready_since
        if retry_used or deadline - time.monotonic() <= interval:
            return False
        retry_used = True
        ready_since = None
        time.sleep(interval)
        return time.monotonic() < deadline

    def read_focused_layout():
        try:
            sample = read_layout(name)
        except _EmptyLayoutOutput:
            if not wait_for_layout_retry():
                raise
            return None
        try:
            require_focused_app(sample, bundle)
        except ForegroundError as error:
            if (error.windows or retry_used or not _status_bar_only_layout(sample)
                    or not wait_for_layout_retry()):
                raise
            return None
        return sample

    def approved_observation(tree):
        try:
            return native.observe_state(tree, target_observation, include_active_layer=True,
                                        background_rows=background_rows)
        except ValueError:
            return None

    while True:
        tree = read_focused_layout()
        if tree is None:
            continue
        ready = is_ready(tree)
        before = approved_observation(tree) if target_observation is not None and ready else None
        ready = ready and (target_observation is None or before is not None)
        now = time.monotonic()
        if ready and now <= deadline:
            if not wants_image:
                return tree
            if ready_since is None:
                ready_since = now
            if now - ready_since >= image_ready_seconds:
                pre_capture_tree = deepcopy(tree) if before is not None else None
                capture_image(name)
                if record_arrival is None:
                    return tree
                if recapturing and time.monotonic() >= deadline:
                    raise _checkpoint_timeout(f'expected app state did not become ready: {name}',
                                              tree, bundle, watched_ids, 'post_image_confirmation')
                confirmed = read_focused_layout()
                if confirmed is None:
                    recapturing = True
                    continue
                if not is_ready(confirmed):
                    raise _checkpoint_timeout(f'expected app state changed during image capture: {name}',
                                              confirmed, bundle, watched_ids, 'post_image_confirmation')
                if before is not None:
                    after = approved_observation(confirmed)
                    if after is None or before['active_layer'] != after['active_layer']:
                        raise _checkpoint_timeout(f'approved native state or active layer changed during image capture: {name}',
                                                  confirmed, bundle, watched_ids, 'post_image_confirmation')
                if recapturing and time.monotonic() > deadline:
                    raise _checkpoint_timeout(f'expected app state did not become ready: {name}',
                                              confirmed, bundle, watched_ids, 'post_image_confirmation')
                if pre_capture_tree is not None:
                    record_arrival(name, confirmed, pre_capture_tree=pre_capture_tree)
                else:
                    record_arrival(name, confirmed)
                return confirmed
        else:
            ready_since = None
        remaining = deadline - now
        if remaining > 0:
            time.sleep(min(interval, remaining))
            if time.monotonic() < deadline:
                continue
        raise _checkpoint_timeout(f'expected app state did not become ready: {name}',
                                  tree, bundle, watched_ids, 'readiness_poll')


def device_timeout_details(error: TimeoutExpired) -> dict:
    """Record transport timeout metadata without copying command input text."""
    result = {'seconds': error.timeout}
    if remote := getattr(error, 'remote_uitest_artifact', None):
        result['remote_uitest_artifact'] = remote
    if cleanup := getattr(error, 'remote_uitest_cleanup', None):
        result['remote_uitest_cleanup'] = cleanup
    return result



def hdc_failure_details(returncode: int, stdout: str, stderr: str) -> dict | None:
    """Classify HDC device-control failures, including HDC's zero-exit errors."""
    transcript = f'{stdout}\n{stderr}'
    error = re.search(r'^\s*(?:\[Fail\]|error\s*:)', transcript, re.I | re.M)
    if returncode == 0 and error is None:
        return None

    if re.search(r'^\s*Error Code:\s*10106102\b', transcript, re.M):
        return {'kind': 'device_screen_locked', 'code': '10106102', 'exit_code': returncode}
    if re.search(r'^\s*\[Fail\]\[E001005\]', transcript, re.I | re.M):
        return {'kind': 'device_disconnected', 'code': 'E001005', 'exit_code': returncode}
    return {'kind': 'hdc_command_failed', 'exit_code': returncode}
