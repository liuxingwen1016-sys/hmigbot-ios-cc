#!/usr/bin/env python3
"""Compose page metadata from native inventory facts and reviewed semantics."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from typing import Any

from runtime_view import atomic_json


FACT_FIELDS = ("view_name", "file_path", "type", "line_count", "declaration_line", "body_line", "body_source",
               "properties", "source_sha256", "ui_obligations")
SEMANTIC_FIELDS = {"purpose", "complexity", "confidence", "navigation_role", "dependencies", "ui_structure",
                   "state_management", "interactions", "conversion_strategy", "ios_source_anchors"}
IDENTITY_FIELDS = {"page_id", "view_name", "file_path"}


def _projection_identity(inventory, native, page_id, projection):
    """A projection may decorate only the exact owning native declaration."""
    source_root = inventory.get("project_root")
    if not isinstance(source_root, str) or not source_root:
        raise ValueError(f"{page_id}: current source root is required for a contract projection")
    root = Path(source_root).expanduser().resolve(strict=True)
    relative = Path(native["file_path"])
    path = (root / relative).resolve(strict=True)
    if relative.is_absolute() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"{page_id}: projected source escapes its native root")
    raw = path.read_bytes()
    normalized = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    if sha256(normalized.encode()).hexdigest() != native.get("source_sha256"):
        raise ValueError(f"{page_id}: native source changed before metadata projection")
    first = native["declaration_line"]
    last = native.get("declaration_end_line") or first + max(native.get("line_count", 1), 1) - 1
    source = {"path": native["file_path"], "lines": [first, last], "sha256": sha256(raw).hexdigest()}
    if (type(first) is not int or type(last) is not int
            or not 1 <= first <= last <= len(normalized.splitlines())):
        raise ValueError(f"{page_id}: native declaration range is invalid")
    contract = projection.get("contract") if isinstance(projection, dict) else None
    if (not isinstance(contract, dict) or contract.get("schema_version") != 2
            or contract.get("page_id") != page_id or contract.get("source") != source):
        raise ValueError(f"{page_id}: contract identity differs from its native declaration")
    if "source_surface" in projection:
        subject = projection["source_surface"]
        if (not isinstance(subject, dict) or subject.get("page_id") != page_id
                or subject.get("view_name") != native["view_name"] or subject.get("source") != source):
            raise ValueError(f"{page_id}: registry subject identity differs from its native declaration")


def merge_semantic_pages(directory: Path, input_hash: str) -> dict[str, Any]:
    if not directory.is_dir():
        raise ValueError(f"semantic page directory does not exist: {directory}")
    pages = []
    shared = None
    for path in sorted(directory.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(record, dict) or record.get("schema_version") != 1
                or record.get("target_input_sha256") != input_hash):
            raise ValueError(f"semantic page must bind the current source input: {path.name}")
        rows = record.get("pages")
        if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
                or rows[0].get("page_id") != path.stem):
            raise ValueError(f"expected one semantic page matching its filename: {path.name}")
        envelope = {key: value for key, value in record.items() if key != "pages"}
        if shared is not None and shared != envelope:
            raise ValueError(f"semantic page metadata disagrees with other page files: {path.name}")
        shared = envelope
        pages.append(rows[0])
    return {**(shared or {"schema_version": 1, "target_input_sha256": input_hash}), "pages": pages}


def compose(inventory: dict[str, Any], semantics: dict[str, Any], *,
            contracts: dict[str, dict] | None = None) -> dict[str, dict[str, Any]]:
    input_hash = inventory.get("target_input_sha256")
    if not isinstance(input_hash, str) or not input_hash or semantics.get("target_input_sha256") != input_hash:
        raise ValueError("page semantics and native inventory must bind the same source input")
    if semantics.get("schema_version") != 1 or not isinstance(semantics.get("pages"), list):
        raise ValueError("expected schema-1 semantic pages")
    facts = {(page["view_name"], page["file_path"]): page for page in inventory["pages"]}
    if len(facts) != len(inventory["pages"]):
        raise ValueError("native inventory contains duplicate page declarations")
    native_ids = {(row["view_name"], row["file_path"]):
                  row.get("page_id") or f"page_{index:04d}_{row['view_name']}"
                  for index, row in enumerate(inventory["pages"], 1)}
    if (len(set(native_ids.values())) != len(native_ids)
            or any(not isinstance(ident, str) or not re.fullmatch(r"page_\d{4}_[A-Za-z][A-Za-z0-9_]*", ident)
                   for ident in native_ids.values())):
        raise ValueError("native inventory contains invalid or duplicate canonical page IDs")
    output = {}
    seen = set()
    for semantic in semantics["pages"]:
        key = (semantic["view_name"], semantic["file_path"])
        page_id = semantic["page_id"]
        if key not in facts or key in seen or page_id in output or not re.fullmatch(r"page_\d{4}_[A-Za-z][A-Za-z0-9_]*", page_id):
            raise ValueError(f"invalid or duplicate page identity: {page_id} {key}")
        if page_id != native_ids[key]:
            raise ValueError(f"semantic page ID does not own this native declaration: {page_id} {key}")
        if set(semantic) - SEMANTIC_FIELDS - IDENTITY_FIELDS:
            raise ValueError(f"page {page_id} has fields owned by the native inventory or capture tools")
        if not isinstance(semantic.get("purpose"), str) or not semantic["purpose"].strip():
            raise ValueError(f"missing purpose for page {page_id}")
        if semantic.get("confidence") not in {"high", "medium", "low"}:
            raise ValueError(f"missing or invalid confidence for page {page_id}")
        if semantic.get("complexity") not in {"simple", "medium", "complex", "very_complex"}:
            raise ValueError(f"missing or invalid complexity for page {page_id}")
        for field, expected in (("ui_structure", dict), ("state_management", dict), ("interactions", list),
                                ("conversion_strategy", dict), ("ios_source_anchors", dict)):
            if not isinstance(semantic.get(field), expected):
                raise ValueError(f"missing or invalid {field} for page {page_id}")
        native = facts[key]
        anchors = {"primary_file": key[1], **semantic["ios_source_anchors"]}
        if anchors["primary_file"] != key[1]:
            raise ValueError(f"primary source anchor does not match page {page_id}")
        meta = {field: native[field] for field in FACT_FIELDS if field in native}
        meta.update({field: value for field, value in semantic.items() if field in SEMANTIC_FIELDS or field == "page_id"})
        if contracts:
            if page_id not in contracts:
                raise ValueError(f"missing current page contract for {page_id}")
            projection = contracts[page_id]
            _projection_identity(inventory, native, page_id, projection)
            contract = projection["contract"]
            if projection.get("source_surface", {}).get("mode") in {"shared_source", "no_product_surface"}:
                # A source subject retains its reviewed semantics and duties;
                # it does not acquire an empty synthetic viewport/target page.
                meta["page_spec_contract"] = {
                    "schema_version": 2, "spec": projection["spec"], "pending_facts": projection["pending_facts"],
                    "source_surface": projection["source_surface"],
                    "registry_sha256": contract["source_surface"]["registry_sha256"],
                }
            else:
                meta.update(ui_structure={"components": contract["components"], "layout": contract["layout"]},
                            state_management={"states": contract["states"]}, interactions=contract["interactions"],
                            page_spec_contract={"schema_version": 2, "spec": projection["spec"],
                                                "pending_facts": projection["pending_facts"],
                                                **({"source_surface": projection["source_surface"],
                                                    "hosted_observations": projection["source_surface"]["hosted_evidence"]["hosted_observations"]}
                                                   if projection.get("source_surface", {}).get("mode") == "hosted_surface" else {}),
                                                **({"safe_area_states": projection["safe_area_states"]}
                                                   if "safe_area_states" in projection else {})})
        meta["target_input_sha256"] = input_hash
        meta["ios_source_anchors"] = anchors
        controls = native.get("ui_obligations", {}).get("accessibility_identifiers", [])
        reviewed = [action.get("identifier") for action in semantic["interactions"] if isinstance(action, dict)]
        meta["accessibility_identifiers"] = sorted({name for name in [*controls, *reviewed] if isinstance(name, str) and name})
        output[page_id] = meta
        seen.add(key)
    if seen != set(facts):
        missing = sorted(f"{name} ({path})" for name, path in set(facts) - seen)
        raise ValueError(f"missing semantics for native pages: {', '.join(missing)}")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", required=True, type=Path)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--semantics", type=Path, help="existing combined schema-1 semantics")
    inputs.add_argument("--semantics-dir", type=Path, help="schema-1 single-page files named by page_id")
    parser.add_argument("--merged-semantics-out", type=Path, help="write the validated combined semantics for consumers")
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--project-root", type=Path, help="project with the current Spec authoring manifest")
    args = parser.parse_args(argv)
    if args.merged_semantics_out is not None and args.semantics_dir is None:
        parser.error("--merged-semantics-out requires --semantics-dir")
    try:
        inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
        if args.semantics_dir is not None:
            semantics = merge_semantic_pages(args.semantics_dir, inventory.get("target_input_sha256"))
        else:
            semantics = json.loads(args.semantics.read_text(encoding="utf-8"))
        project = args.project_root
        if project is None and args.inventory.parent.name == ".i2h" and args.inventory.parent.parent.name == "spec":
            project = args.inventory.resolve().parents[2]
        contracts = {}
        if project is not None:
            from spec_authoring import EVIDENCE, MANIFEST, page_contracts, prepare

            root = project.resolve()
            manifest = root / MANIFEST
            if manifest.is_file() and json.loads(manifest.read_bytes())["schema_version"] == 2:
                if args.inventory.resolve() != (root / EVIDENCE).resolve():
                    raise ValueError("page contract must use the project native inventory")
                contracts = page_contracts(root, prepare(root, 2), enforce_complete=False)
        pages = compose(inventory, semantics, contracts=contracts)
        if args.merged_semantics_out is not None:
            merged = args.merged_semantics_out.resolve()
            inputs_dir = args.semantics_dir.resolve()
            meta_outputs = {(args.output_root / page_id / "meta.json").resolve() for page_id in pages}
            if merged == args.inventory.resolve() or merged.is_relative_to(inputs_dir) or merged in meta_outputs:
                raise ValueError("merged semantics output must be separate from inputs and page metadata")
            atomic_json(merged, semantics)
        for page_id, meta in pages.items():
            path = args.output_root / page_id / "meta.json"
            atomic_json(path, meta)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": "PASS", "pages": len(pages), "output_root": str(args.output_root)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
