#!/usr/bin/env python3
"""Prepare scoped Spec author inputs and check their final handoff."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from runtime_view import atomic_json
from ios_page_contract import (
    BLOCK as PAGE_BLOCK, form_layout_states, safe_area_states, source_inputs, validate as validate_page_contract,
)

SKILLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILLS / "i2h-plan/scripts"))
from generate_execute_coverage import AC_RE, acceptance_checkboxes, feature_id_from_spec

MANIFEST = "spec/.i2h/spec-authoring.json"
EVIDENCE = "spec/.i2h/resources-inventory.json"
FEATURE_HEADING = re.compile(r"^ {0,3}#{2,6}\s+(F\d{3})(?=\s|[:：]|$)", re.MULTILINE)
ACTION_ID = re.compile(r"F\d{3}-A\d{2,}")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
PHASES = {"request", "completion", "failure", "cancellation"}


def reference(root, path):
    candidate = (root / path).resolve(strict=True)
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise ValueError(f"spec evidence escapes its root or is not a file: {path}")
    return {"path": candidate.relative_to(root).as_posix(), "sha256": sha256(candidate.read_bytes()).hexdigest()}


def encoded(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _features(root):
    index = root / "spec/baseline/feature-index.md"
    text = index.read_text(encoding="utf-8") if index.is_file() else ""
    headings = list(FEATURE_HEADING.finditer(text))
    declared = [match[1] for match in headings]
    if len(set(declared)) != len(declared):
        raise ValueError("duplicate feature ID in the Spec index")
    items = {ident: {"id": ident, "kind": "feature", "spec": None, "acceptance": []} for ident in declared}
    for position, heading in enumerate(headings):
        end = headings[position + 1].start() if position + 1 < len(headings) else len(text)
        items[heading[1]]["index_section"] = {
            **reference(root, index), "lines": [text.count("\n", 0, heading.start()) + 1, len(text[:end].splitlines())],
        }
    seen = set()
    for path in sorted((root / "spec/baseline/features").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        feature = feature_id_from_spec(path, text)
        if feature is None:
            continue
        if feature in seen:
            raise ValueError(f"duplicate feature Spec: {feature}")
        seen.add(feature)
        criteria = []
        for line, _, content in acceptance_checkboxes(text):
            if not (criterion := AC_RE.fullmatch(content)):
                raise ValueError(f"acceptance criterion needs a stable ID: {path.name}:{line}")
            name, statement = criterion.groups()
            criteria.append({"id": name, "line": line, "statement": statement})
        items[feature] = {**items.get(feature, {}), "id": feature, "kind": "feature",
                          "spec": reference(root, path), "acceptance": criteria}
    names = [row["id"] for value in items.values() for row in value["acceptance"]]
    if len(set(names)) != len(names):
        raise ValueError("duplicate acceptance criterion ID")
    return list(items.values())


def _observations(root, page_id):
    folder = root / "spec/baseline/ui-snapshots" / page_id
    if not folder.is_dir():
        return []
    sys.path.insert(0, str(SKILLS / "i2h-execute/scripts"))
    from lib.stage1_visual_scope import baseline, read_snapshot_meta

    meta = read_snapshot_meta(folder) if any(folder.glob("*meta.json")) else {}
    by_state = meta.get("runtime_evidence_by_state", {})
    if not isinstance(by_state, dict):
        raise ValueError(f"invalid runtime evidence list for {page_id}")
    rows = []
    for state, evidence in sorted(by_state.items()):
        try:
            if not isinstance(evidence, dict):
                raise ValueError("invalid runtime evidence state")
            capture = baseline(root, {"page_id": page_id, "state_id": state,
                                      "fixture_capture_sha256": evidence.get("fixture_capture_sha256")})
            if capture["evidence_kind"] != "ios-accessibility-json":
                raise ValueError("native iOS screenshot and tree required")
            image = reference(root, capture["png_path"])
            tree = reference(root, capture["ui_json_path"])
        except (OSError, ValueError, TypeError, KeyError) as exc:
            rows.append({"state_id": state, "status": "unavailable", "reason": str(exc)})
        else:
            rows.append({"state_id": state, "status": "observed", "image": image, "tree": tree})
    return rows


def prepare(project: Path, version: int | None = None, *, safe_area_required: bool | None = None,
            form_layout_required: bool | None = None, native_controls_required: bool | None = None) -> dict:
    root = project.resolve(strict=True)
    previous_path = root / MANIFEST
    previous = json.loads(previous_path.read_bytes()) if previous_path.is_file() else None
    if version is None:
        version = previous["schema_version"] if previous is not None else 2
    if type(version) is not int or version not in {1, 2}:
        raise ValueError("unsupported Spec authoring manifest version")
    if safe_area_required is None:
        safe_area_required = version == 2 and (previous is None or previous.get("safe_area_contract") == 1)
    if form_layout_required is None:
        form_layout_required = version == 2 and (previous is None or previous.get("form_layout_contract") == 1)
    if native_controls_required is None:
        native_controls_required = version == 2 and (previous is None or previous.get('native_controls_contract') == 1)
    if (safe_area_required or form_layout_required or native_controls_required) and version != 2:
        raise ValueError("safe area, Form and native control authoring require the version-2 page contract")
    inventory_ref = reference(root, EVIDENCE)
    inventory = json.loads((root / EVIDENCE).read_bytes())
    source = Path(inventory["project_root"]).resolve(strict=True)
    pages = []
    identifiers = set()
    page_ids = set()
    for index, row in enumerate(inventory["pages"], 1):
        name, file = row["view_name"], row["file_path"]
        page_id = row.get("page_id") or f"page_{index:04d}_{name}"
        if not re.fullmatch(r"page_\d{4}_[A-Za-z][A-Za-z0-9_]*", page_id):
            raise ValueError(f"invalid page identity: {page_id}")
        identity = (name, file, row["declaration_line"])
        if identity in identifiers or page_id in page_ids:
            raise ValueError(f"duplicate native page declaration: {identity}")
        identifiers.add(identity)
        page_ids.add(page_id)
        anchor = reference(source, file)
        # The existing native inventory hashes UTF-8 text with normalized newlines.
        native_hash = sha256((source / file).read_text(encoding="utf-8").encode()).hexdigest()
        if native_hash != row["source_sha256"]:
            raise ValueError(f"source changed since native inventory: {file}")
        spec = root / "spec/baseline/ui" / f"{page_id}.md"
        pages.append({
            "id": page_id, "kind": "page", "name": name, "source": {**anchor, "line": row["declaration_line"]},
            "view_type": row["type"], "spec": reference(root, spec) if spec.is_file() else None,
            "observations": _observations(root, page_id),
            "style_candidates": row.get("ui_obligations", {}).get("style_candidates", []),
            "required_fields": ["structure", "state", "interactions", "target_mapping"],
        })
        if version == 2:
            pages[-1]["page_contract_input"] = source_inputs(source, row, include_native_controls=native_controls_required)
            if pages[-1]['page_contract_input'].get('native_control_candidates'):
                pages[-1]['native_control_authoring'] = {
                    'field': 'components[].native_control', 'contract_version': 1,
                    'selection': 'Choose the actual source variant; each selected node has its own output component.',
                    'style': 'Resolve declared/inherited values from the bound source; keep ordered modifiers. '
                             'Record unsupported, dynamic, observed or default values pending until their existing evidence contract resolves them.',
                    'integration': 'Plan preserves owner/state/handler bindings; Execute materializes one file per selected control. '
                                   'Use existing original-artwork, glass, Form and Tab recipes for their own source variants.',
                }
            pages[-1]["required_fields"] = ["components", "layout", "states", "interactions", "native_facts"]
            if safe_area_required:
                pages[-1]["required_fields"].append("safe_area")
            if form_layout_required and any(row["trigger_id"] == "native_form" for row in pages[-1]["style_candidates"]):
                pages[-1]["required_fields"].append("form_layout")
    payload = {
        "schema_version": version, "status": "AUTHORING_INPUT", "inventory": inventory_ref,
        "target_input_sha256": inventory["target_input_sha256"],
        "pages": pages, "features": _features(root),
        **({"safe_area_contract": 1} if safe_area_required else {}),
        **({"form_layout_contract": 1} if form_layout_required else {}),
        **({'native_controls_contract': 1} if native_controls_required else {}),
    }
    from ios_bundle_identity import bind as bind_identity
    bind_identity(root, payload)
    from component_choices import STATE as CHOICES, reference as choice_reference
    if (root / CHOICES).exists() or (root / CHOICES).is_symlink():
        payload["component_choices"] = choice_reference(root)
    applicability = root / "spec/.i2h/source-surface-applicability.json"
    if applicability.exists() or applicability.is_symlink():
        from source_surface_applicability import bind_authoring, load_registry
        bind_authoring(payload, load_registry(root, inventory))
    return {**payload, "inventory_sha256": sha256(encoded(payload)).hexdigest()}


def _blocks(text, selected):
    marker, kind, offset, contents = "", "", 0, []
    for line, raw in enumerate(text.splitlines(), 1):
        fence = FENCE.match(raw)
        if marker:
            if fence and fence[1].startswith(marker) and not fence[2].strip():
                if kind in selected:
                    yield kind, offset, line, json.loads("\n".join(contents))
                marker, contents = "", []
            elif kind in selected:
                contents.append(raw)
        elif fence:
            marker, kind, offset = fence[1], fence[2].strip(), line
    if marker and kind in selected:
        raise ValueError(f"unclosed {kind} at line {offset}")


def _actions(root, manifest, source):
    definitions, uses = {}, []
    acceptance = {row["id"] for feature in manifest["features"] for row in feature["acceptance"]}
    for doc in [*manifest["pages"], *manifest["features"]]:
        if doc["spec"] is None:
            continue
        path = doc["spec"]["path"]
        for kind, line, _, data in _blocks((root / path).read_text(encoding="utf-8"), {"action-contract", "action-use"}):
            where = f"{path}:{line}"
            ident = data.get("action_id") if isinstance(data, dict) else None
            if not isinstance(ident, str) or not ACTION_ID.fullmatch(ident):
                raise ValueError(f"invalid action ID at {where}")
            if kind == "action-use":
                acs = data.get("acceptance")
                if (set(data) != {"action_id", "acceptance"} or not isinstance(acs, list) or not acs
                        or any(not isinstance(ac, str) or ac not in acceptance for ac in acs)):
                    raise ValueError(f"action use needs existing acceptance IDs at {where}")
                uses.append({"action_id": ident, "acceptance": acs, "document": doc["id"], "reference": where})
                continue
            phases, anchor = data.get("effects"), data.get("source")
            if (set(data) != {"action_id", "source", "effects"} or doc["kind"] != "feature"
                    or not ident.startswith(doc["id"] + "-") or ident in definitions):
                raise ValueError(f"action needs one owning feature definition: {ident} at {where}")
            if (not isinstance(phases, dict) or set(phases) != PHASES
                    or any(not isinstance(text, str) or not text.strip() for text in phases.values())):
                raise ValueError(f"action needs request, completion, failure and cancellation effects at {where}")
            if not isinstance(anchor, dict) or set(anchor) != {"path", "line", "end_line", "sha256"}:
                raise ValueError(f"action needs a source span at {where}")
            source_ref = reference(source, anchor["path"])
            maximum = len((source / source_ref["path"]).read_text(encoding="utf-8").splitlines())
            if (source_ref["sha256"] != anchor["sha256"] or type(anchor["line"]) is not int
                    or type(anchor["end_line"]) is not int or not 1 <= anchor["line"] <= anchor["end_line"] <= maximum):
                raise ValueError(f"action source span is stale or invalid at {where}")
            definitions[ident] = {**data, "reference": where}
    for use in uses:
        if use["action_id"] not in definitions:
            raise ValueError(f"action use has no owning definition: {use['action_id']} at {use['reference']}")
    return {"definitions": definitions, "uses": uses}


def page_contracts(root, manifest, *, enforce_complete=True):
    if manifest["schema_version"] == 1:
        return {}
    acceptance = {row["id"] for feature in manifest["features"] for row in feature["acceptance"]}
    result = {}
    for page in manifest["pages"]:
        page_id = page["id"]
        spec = page.get("spec")
        raw = (root / spec["path"]).read_bytes() if spec else b""
        if spec and sha256(raw).hexdigest() != spec["sha256"]:
            raise ValueError(f"{page_id} changed while reading its page contract")
        blocks = list(_blocks(raw.decode("utf-8"), {PAGE_BLOCK}))
        if len(blocks) != 1:
            raise ValueError(f"{page_id} needs exactly one {PAGE_BLOCK} block in its page Spec")
        _, first, last, data = blocks[0]
        pending = validate_page_contract(data, page_id, page["page_contract_input"], acceptance)
        areas = safe_area_states(data, page, required=manifest.get("safe_area_contract") == 1,
                                 enforce_complete=enforce_complete)
        forms = form_layout_states(data, page, required=manifest.get("form_layout_contract") == 1,
                                   enforce_complete=enforce_complete)
        if pending and enforce_complete:
            raise ValueError(f"{page_id} has unresolved native facts: {', '.join(pending)}")
        result[page_id] = {"spec": {**spec, "lines": [first, last]}, "contract": data, "pending_facts": pending,
                           **({"safe_area_states": areas} if areas else {}),
                           **({"form_layout_states": forms} if forms else {}),
                           **({"source_surface": page["source_surface"]} if "source_surface" in page else {})}
    if "source_surface" in manifest:
        from source_surface_applicability import validate_consumers
        inventory = json.loads((root / EVIDENCE).read_bytes())
        actions = _actions(root, manifest, Path(inventory["project_root"]).resolve(strict=True))
        validate_consumers(manifest["source_surface"], result, acceptance, actions)
    return result


def check(project: Path, manifest_path: Path, *, source_authoritative=False) -> dict:
    root = project.resolve(strict=True)
    from component_choices import check as check_component_choices
    selections = check_component_choices(root, require_complete=True)
    if source_authoritative:
        from source_authoritative_handoff import authorization
        authorization(root)
    stored = json.loads(manifest_path.read_bytes())
    current = prepare(root, stored["schema_version"], safe_area_required=stored.get("safe_area_contract") == 1,
                      form_layout_required=stored.get("form_layout_contract") == 1,
                      native_controls_required=stored.get('native_controls_contract') == 1)
    changed = encoded(current) != encoded(stored) if source_authoritative else current != stored
    if changed:
        raise ValueError("Spec authoring inputs changed; refresh the current manifest and review affected documents")
    if source_authoritative:
        if current['schema_version'] != 2 or not current['pages']:
            raise ValueError('source-authoritative readiness requires complete schema2 contracts')
        if any(current.get(key) != 1 for key in ('safe_area_contract', 'form_layout_contract')):
            raise ValueError('source readiness must retain required safe-area/Form assessment groups')
        for name in ('ui-manifest.md', 'feature-index.md', 'feature-base.md'):
            path = root / 'spec/baseline' / name
            if not path.is_file() or not path.read_text(encoding='utf-8').strip():
                raise ValueError('source readiness is missing ' + name)
        declared = set(FEATURE_HEADING.findall((root / 'spec/baseline/feature-index.md').read_text(encoding='utf-8')))
        if (not current['features'] or any('index_section' not in row for row in current['features'])
                or declared != {row['id'] for row in current['features']}):
            raise ValueError('source readiness needs an explicit complete Feature index')
        if any(not ac['id'].startswith(row['id'] + '-AC')
               for row in current['features'] for ac in row['acceptance']):
            raise ValueError('source readiness acceptance must belong to its actual owning Feature')
    missing = [row["id"] for row in [*current["pages"], *current["features"]] if row["spec"] is None]
    if missing:
        raise ValueError(f"missing Spec documents: {', '.join(missing)}")
    if empty := [row["id"] for row in current["features"] if not row["acceptance"]]:
        raise ValueError(f"missing acceptance criteria: {', '.join(empty)}")
    if any("index_section" in row for row in current["features"]):
        if extra := [row["id"] for row in current["features"] if "index_section" not in row]:
            raise ValueError(f"feature Specs outside the index: {', '.join(extra)}")
    expected = {row["spec"]["path"] for row in current["pages"]}
    actual = {path.relative_to(root).as_posix() for path in (root / "spec/baseline/ui").glob("page_*.md")}
    if actual != expected:
        raise ValueError(f"unexpected page Specs: {', '.join(sorted(actual - expected))}")
    inventory = json.loads((root / EVIDENCE).read_bytes())
    if source_authoritative:
        from source_authoritative_handoff import source_inputs as verify_source_inputs
        verify_source_inputs(root, inventory, current)
    contracts = page_contracts(root, current, enforce_complete=not source_authoritative)
    semantics = root / "spec/.i2h/ios-page-semantics.json"
    if source_authoritative and not semantics.is_file():
        raise ValueError('source readiness requires complete current page semantics')
    if semantics.is_file():
        from ios_page_meta import compose

        merged = compose(inventory, json.loads(semantics.read_bytes()), contracts=contracts)
        if set(merged) != {row["id"] for row in current["pages"]}:
            raise ValueError("page semantics do not use the same IDs as the authoring inventory")
    actions = _actions(root, current, Path(inventory["project_root"]).resolve(strict=True))
    return {"status": "SOURCE_READY_RUNTIME_PENDING" if source_authoritative else "PASS", "inventory_sha256": current["inventory_sha256"],
            **({'bundle_identity': current['bundle_identity']} if 'bundle_identity' in current else {}),
            "page_contract_version": current["schema_version"], "page_contracts": contracts,
            "pages": len(current["pages"]), "features": len(current["features"]), "actions": actions,
            **({"component_choices": selections["reference"], "component_selections": selections["selections"]}
               if selections["selections"] else {}),
            **({"source_surface": current["source_surface"]} if "source_surface" in current else {}),
            **({'source_ready': True, 'runtime_verified': False,
                'source_validation': 'Complete selected source/semantics/Feature/AC/action/consumer/hosted validation; native evidence remains pending.'}
               if source_authoritative else {})}


def page_actions(root: Path, report: dict | None = None) -> dict:
    manifest = root / MANIFEST
    if not (manifest.exists() or manifest.is_symlink()):
        return {}
    actions = (report or check(root, manifest))["actions"]
    pages = {}
    for use in actions["uses"]:
        if not use["document"].startswith("page_"):
            continue
        ident = use["action_id"]
        definition = actions["definitions"][ident]
        owned = pages.setdefault(use["document"], {})
        if ident not in owned:
            bindings = {}
            for kind, row in (("definition", definition), ("use", use)):
                location, line = row["reference"].rsplit(":", 1)
                bindings[kind] = {**reference(root, location), "line": int(line)}
            owned[ident] = {"id": ident, "effects": definition["effects"], "specs": bindings,
                            "acceptance": []}
        row = owned[ident]
        row["acceptance"] = sorted(set(row["acceptance"]) | set(use["acceptance"]))
    return {page: list(actions.values()) for page, actions in pages.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "check"))
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--page-contract-version", type=int, choices=(1, 2),
                        help="choose the page contract for prepare")
    parser.add_argument("--with-safe-area", action="store_true", default=None,
                        help="include per-state safe area requirements in an existing version-2 authoring manifest")
    parser.add_argument("--with-form-layout", action="store_true", default=None,
                        help="include per-state native Form requirements in an existing version-2 authoring manifest")
    parser.add_argument('--with-native-controls', action='store_true', default=None,
                        help='expose individually source-bound native controls through incremental Spec authoring')
    args = parser.parse_args(argv)
    manifest = args.manifest or args.project_root / MANIFEST
    try:
        if args.command == 'prepare':
            from ios_bundle_identity import enabled, local, STATE, prepare as prepare_identity
            identity_root = args.project_root.resolve(strict=True)
            if enabled(identity_root) and not local(identity_root, STATE).exists():
                prepare_identity(identity_root)
        result = (prepare(args.project_root, args.page_contract_version, safe_area_required=args.with_safe_area,
                          form_layout_required=args.with_form_layout, native_controls_required=args.with_native_controls)
                  if args.command == "prepare"
                  else check(args.project_root, manifest))
        if args.command == "prepare":
            atomic_json(manifest, result)
            result = {"status": result["status"], "inventory_sha256": result["inventory_sha256"],
                      "pages": len(result["pages"]), "features": len(result["features"]), "manifest": str(manifest)}
        else:
            result["page_contracts"] = sorted(result["page_contracts"])
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"Spec authoring BLOCKED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
