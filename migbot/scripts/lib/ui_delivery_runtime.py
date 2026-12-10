"""Stage and verify the packaged iOS UI delivery runtime before installing it."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


EXECUTE_SKILL = 'i2h-execute'
UI_GATE_ENTRIES = {
    'apply_writeback.py': ('--project-root', '--merge-evidence'),
    'build_writeback.py': ('--project-root', '--claims-only'),
    'lint_execute_coverage.py': ('--final', '--report-only'),
    'capability_gate.py': ('--project-root', '--output-json'),
    'ui_stage1_gate.py': ('--project-root', '--output-json'),
    'ui_delivery_gate.py': ('--project-root', '--output-json'),
    'ui_dispatch.py': ('prepare', 'check-inputs', 'complete', 'reuse-metadata'),
    'stage1_acceptance.py': ('--project-root', '--kind', '--build-receipt'),
    'stage1_visual_scope.py': ('--project-root', '--out'),
    'stage1_visual_report.py': ('--scope', 'assemble', 'capture-index', 'review-worklist'),
    'ui_relationships.py': ('--comparison-id', '--harmony-tree'),
    'host_build_checkpoint.py': ('--project-root', '--log', '--out'),
    'ui_obligation_gate.py': ('--project-root', '--inventory', '--output-json'),
    'immersive_safearea_gate.py': ('--project-root', '--output-json'),
    'ui_delivery_inputs.py': ('--project-root', '--inventory', '--no-working-copies', '--supplemental-capture-manifest'),
    'ui_inventory_resolution.py': ('--baseline', '--proof', '--out', '--validate-approved'),
}
UI_GATE_FILES = {
    *UI_GATE_ENTRIES,
    '_launcher.py',
    'lib/__init__.py',
    'lib/build_writeback.py',
    'lib/execute_claims.py',
    'lib/lint_execute_coverage.py',
    'lib/ios_stage1_scope.py',
    'lib/ios_inventory_resolution.py',
    'lib/ios_swift_declaration_scope.py',
    'lib/host_build_exchange.py',
    'lib/host_verify_handoff.py',
    'lib/ios_stage1_acceptance.py',
    'lib/ios_stage1_progress.py',
    'lib/ios_stage1_summary.py',
    'lib/ios_stage1_visual_gate.py',
    'lib/ios_ui_delivery_gate.py',
    'lib/ios_ui_dispatch.py',
    'lib/ios_ui_relationships.py',
    'lib/stage1_contract.py',
    'lib/stage1_reachability.py',
    'lib/stage1_visual_scope.py',
    'lib/stage1_visual_report.py',
    'lib/stage1_visual_acceptance.py',
    'lib/stage1_wiring_checks.py',
    'lib/ui_stage1_gate.py',
    'lib/ui_delivery_inputs_ios.py',
    'lib/ui_safearea_foreground.py',
    'lib/ui_floating_tabbar.py',
    'lib/ui_navigation_wiring.py',
    'lib/visual_review_reuse.py',
    'lib/visual_review_runner.py',
}
_AUTHORITY_RUNTIME = {'ui_inventory_resolution.py', 'lib/ios_inventory_resolution.py',
                      'lib/ios_swift_declaration_scope.py'}
_CONTRACT_RUNTIME = {'lib/contract_conversion.py', 'lib/contract_device.py', 'lib/contract_unit.mjs'}
_HOST_CHAIN_RUNTIME = 'lib/ui_host_chain.py'
_RENDERED_TEXT_RUNTIME = 'lib/ios_rendered_text.py'
_RDB_MIGRATION_RUNTIME = 'lib/rdb_migration.py'
_CHECK3_ALIGNMENT_RUNTIME = {'lib/ios_alignment.py', 'lib/ios_visible_row_gap.py'}
_CHECK3_ITEMS_RUNTIME = 'lib/check3_items.py'
_CONFIRMATION_STYLE_RUNTIME = 'lib/ios_confirmation_style.py'
_VISUAL_STANDARD_RUNTIME = 'lib/ios_visual_standard.py'
_ROLLING_CALENDAR_RUNTIME = 'lib/ios_rolling_calendar.py'
_VISUAL_RENDERING_RUNTIME = 'lib/ios_visual_rendering.py'
_TAB_TINT_RUNTIME = 'lib/ios_tab_tint.py'
_TEXT_STYLE_RUNTIME = 'lib/ios_text_style.py'
_GLOBAL_LAYOUT_RUNTIME = 'lib/ios_global_layout.py'
_GAP_OBSERVATIONS_RUNTIME = 'lib/ios_spacing_observations.py'
_GLASS_BUTTON_TEMPLATE = 'templates/I2HGlassButtonModifier.ets'
_GLASS_BUTTON_APPROVAL = 'lib/ios_glass_button_approval.py'
_NATIVE_STYLE_RECIPES = 'lib/ios_style_recipes.py'
_NATIVE_CONTROLS = 'lib/ios_native_controls.py'
_NATIVE_CONTROL_TEMPLATES = {
    'templates/native-controls/' + name + '.ets' for name in (
        'Text', 'Button', 'TextField', 'SecureField', 'TextEditor', 'Toggle',
        'Slider', 'Stepper', 'Picker', 'DatePicker', 'Progress', 'Spinner')
}


def stage_execute_skill(source: Path, target: Path) -> None:
    """Verify a project-local copy before replacing the installed skill."""
    scripts = source / 'scripts'

    def exclude(directory, names):
        ignored = {'__pycache__'}
        if Path(directory) == scripts:
            ignored.add('bin')  # obsolete shared Android Nuitka distribution
        return ignored.intersection(names)

    shutil.copytree(source, target, ignore=exclude)
    staged = target / 'scripts'
    manifest = json.loads((staged / 'ui-delivery-runtime.json').read_text(encoding='utf-8'))
    checksums = manifest.get('sha256') if isinstance(manifest, dict) else None
    version = manifest.get('schema_version') if isinstance(manifest, dict) else None
    if not isinstance(checksums, dict) or type(version) is not int or version not in (1, 2):
        raise ValueError('invalid UI delivery runtime manifest')
    expected_files = UI_GATE_FILES - _AUTHORITY_RUNTIME if version == 1 else UI_GATE_FILES
    rendered_text = staged / _RENDERED_TEXT_RUNTIME
    if rendered_text.exists() or rendered_text.is_symlink():
        if version == 1:
            raise ValueError('rendered text replay requires schema-2 runtime checksums')
        expected_files = expected_files | {_RENDERED_TEXT_RUNTIME}
    rdb_migration = staged / _RDB_MIGRATION_RUNTIME
    if rdb_migration.exists() or rdb_migration.is_symlink():
        if version == 1:
            raise ValueError('RDB migration checks require schema-2 runtime checksums')
        expected_files = expected_files | {_RDB_MIGRATION_RUNTIME}
    if any((staged / name).exists() or (staged / name).is_symlink() for name in _CHECK3_ALIGNMENT_RUNTIME):
        if version == 1:
            raise ValueError('CHECK-3 alignment requires schema-2 runtime checksums')
        expected_files |= _CHECK3_ALIGNMENT_RUNTIME
    item_runtime = staged / _CHECK3_ITEMS_RUNTIME
    if item_runtime.exists() or item_runtime.is_symlink():
        if not _CHECK3_ALIGNMENT_RUNTIME <= expected_files:
            raise ValueError('CHECK-3 items require the alignment core')
        expected_files |= {_CHECK3_ITEMS_RUNTIME}
    if (staged / _CONFIRMATION_STYLE_RUNTIME).exists():
        if version == 1:
            raise ValueError('confirmation style requires schema-2 runtime checksums')
        expected_files.add(_CONFIRMATION_STYLE_RUNTIME)
    if (staged / _VISUAL_STANDARD_RUNTIME).exists():
        if not _CHECK3_ALIGNMENT_RUNTIME <= expected_files:
            raise ValueError('visual standard runtime requires the alignment core')
        expected_files.add(_VISUAL_STANDARD_RUNTIME)
    if (staged / _ROLLING_CALENDAR_RUNTIME).exists():
        if _VISUAL_STANDARD_RUNTIME not in expected_files:
            raise ValueError('rolling calendar requires the visual standard runtime')
        expected_files.add(_ROLLING_CALENDAR_RUNTIME)
    if (staged / _VISUAL_RENDERING_RUNTIME).exists():
        if _VISUAL_STANDARD_RUNTIME not in expected_files:
            raise ValueError('visual rendering requires the visual standard runtime')
        expected_files.add(_VISUAL_RENDERING_RUNTIME)
    if (staged / _TAB_TINT_RUNTIME).exists():
        if not _CHECK3_ALIGNMENT_RUNTIME <= expected_files:
            raise ValueError('floating tab tint requires the alignment core')
        expected_files.add(_TAB_TINT_RUNTIME)
    if (staged / _TEXT_STYLE_RUNTIME).exists():
        if _VISUAL_STANDARD_RUNTIME not in expected_files:
            raise ValueError('text style checks require the visual standard runtime')
        expected_files.add(_TEXT_STYLE_RUNTIME)
    if (staged / _GLOBAL_LAYOUT_RUNTIME).exists():
        if _VISUAL_STANDARD_RUNTIME not in expected_files:
            raise ValueError('global layout checks require the visual standard runtime')
        expected_files.add(_GLOBAL_LAYOUT_RUNTIME)
    gap_observations = staged / _GAP_OBSERVATIONS_RUNTIME
    if gap_observations.exists() or gap_observations.is_symlink():
        if version == 1:
            raise ValueError('native gap observations require schema-2 runtime checksums')
        expected_files |= {_GAP_OBSERVATIONS_RUNTIME}
    glass_button = staged / _GLASS_BUTTON_TEMPLATE
    has_glass_button = glass_button.exists() or glass_button.is_symlink()
    if has_glass_button:
        if version == 1:
            raise ValueError('glass button generation requires schema-2 runtime checksums')
        expected_files |= {_GLASS_BUTTON_TEMPLATE}
    if (staged / _GLASS_BUTTON_APPROVAL).exists():
        if _VISUAL_STANDARD_RUNTIME not in expected_files:
            raise ValueError('glass button approvals require the visual standard runtime')
        expected_files |= {_GLASS_BUTTON_APPROVAL}
    if (staged / _NATIVE_STYLE_RECIPES).exists():
        if version == 1:
            raise ValueError('native style recipe routing requires schema-2 runtime checksums')
        expected_files |= {_NATIVE_STYLE_RECIPES}
    if (staged / _NATIVE_CONTROLS).exists():
        if version == 1:
            raise ValueError('native component generation requires schema-2 runtime checksums')
        expected_files.add(_NATIVE_CONTROLS)
        expected_files |= _NATIVE_CONTROL_TEMPLATES
    root_repair = 'lib/root_repair.py'
    if (staged / root_repair).exists() or (staged / root_repair).is_symlink():
        if version == 1:
            raise ValueError('root repair requires schema-2 runtime checksums')
        expected_files = expected_files | {root_repair}
    if version == 1 and any((staged / name).exists() or (staged / name).is_symlink() for name in _AUTHORITY_RUNTIME):
        raise ValueError('UI inventory authority files require schema-2 runtime checksums')
    if any((staged / name).exists() or (staged / name).is_symlink() for name in _CONTRACT_RUNTIME):
        if version != 2 or not all((staged / name).is_file() for name in _CONTRACT_RUNTIME):
            raise ValueError('contract-driven conversion requires the complete schema-2 execution runtime')
        expected_files |= _CONTRACT_RUNTIME
    if (staged / _HOST_CHAIN_RUNTIME).exists() or (staged / _HOST_CHAIN_RUNTIME).is_symlink():
        if version!=2:
            raise ValueError('host-chain contracts require schema-2 runtime checksums')
        expected_files.add(_HOST_CHAIN_RUNTIME)
    if (staged / 'lib/ui_design_review.py').exists():
        if version != 2:
            raise ValueError('UI-first design review requires schema-2 runtime checksums')
        expected_files.add('lib/ui_design_review.py')
    if (staged / 'lib/ui_reuse_context.py').exists():
        if version != 2:
            raise ValueError('UI reuse context requires schema-2 runtime checksums')
        expected_files.add('lib/ui_reuse_context.py')
    if set(checksums) != expected_files:
        missing = sorted(expected_files - checksums.keys())
        unexpected = sorted(checksums.keys() - expected_files)
        raise ValueError(f'invalid UI delivery runtime manifest (missing: {missing}, unexpected: {unexpected})')
    for name, expected in checksums.items():
        if hashlib.sha256((staged / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f'UI delivery runtime checksum mismatch: {name}')
    for entry, expected_help in UI_GATE_ENTRIES.items():
        if entry not in expected_files:
            continue
        if has_glass_button and entry == 'ui_dispatch.py':
            expected_help += ('apply-glass-button-style',)
        if _NATIVE_CONTROLS in expected_files and entry == 'ui_dispatch.py':
            expected_help += ('apply-native-controls',)
        if 'lib/ui_design_review.py' in expected_files and entry == 'ui_dispatch.py':
            expected_help += ('design-task', 'design-review', 'design-status')
        if _CONTRACT_RUNTIME <= expected_files and entry == 'ui_dispatch.py':
            expected_help += ('contract-plan', 'contract-run', 'contract-assess')
        if _CHECK3_ITEMS_RUNTIME in expected_files and entry == 'stage1_visual_report.py':
            expected_help += ('repair-preflight', 'diagnose-items', 'progress')
        result = subprocess.run(
            [sys.executable, '-E', '-B', '-X', 'utf8', str(staged / entry), '--help'],
            cwd=target, capture_output=True, text=True, encoding='utf-8', timeout=20,
        )
        if result.returncode or any(flag not in result.stdout for flag in expected_help):
            raise ValueError(f'UI delivery runtime preflight failed for {entry}: {result.stderr.strip()}')
    with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
        for kind in ('summary', 'next'):
            result = subprocess.run(
                [sys.executable, '-E', '-B', '-X', 'utf8', str(staged / 'stage1_acceptance.py'),
                 '--project-root', temporary, '--kind', kind],
                cwd=target, capture_output=True, text=True, encoding='utf-8', timeout=20,
            )
            try:
                report = json.loads(result.stdout)
            except json.JSONDecodeError as exc:
                raise ValueError(f'UI Stage-1 {kind} runtime preflight failed: {result.stderr.strip()}') from exc
            if (result.returncode != 2 or not isinstance(report, dict)
                    or report.get('policy_gate') != f'execute.stage1-{kind}'
                    or report.get('status') != 'BLOCKED' or report.get('stage1_complete') is not False):
                raise ValueError(f'UI Stage-1 {kind} runtime preflight must report an incomplete project')
