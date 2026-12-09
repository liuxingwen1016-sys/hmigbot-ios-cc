"""Source-bound SwiftData and Core Data facts for a migration plan."""
from __future__ import annotations

import hashlib
from pathlib import Path
import plistlib
import re
from xml.etree import ElementTree


_EXCLUDED = {".git", ".migbot", ".i2h", "spec", "build", "DerivedData", "Tests"}
_PERSISTENCE_IMPORTS = {"SwiftData", "CoreData", "RealmSwift", "Realm", "GRDB", "SQLite", "FMDB", "WCDBSwift"}
_SWIFT_MODIFIER = r"(?:private|fileprivate|internal|public|open|final|static|class|lazy|weak|unowned|nonisolated)"
_MODEL = re.compile(rf"@(?:SwiftData\.)?Model\s+(?:{_SWIFT_MODIFIER}\s+)*(?P<kind>class)\s+\w+")
_FIELD = re.compile(
    rf"(?P<prefix>(?:(?:@(?:SwiftData\.)?(?:Attribute|Relationship|Transient)\b"
    rf"(?:\s*\([^(){{}}]*\))?|\b{_SWIFT_MODIFIER})\s+)*)\b(?:var|let)\s+(?P<name>[^\W\d]\w*)"
)


def model_input_files(root: Path) -> list[Path]:
    """Include declarative model, mapping and active version files in source hashes."""
    files = [
        *(path for path in root.rglob("contents") if path.parent.suffix in {".xcdatamodel", ".xcmappingmodel"}),
        *(path for path in root.rglob(".xccurrentversion") if path.parent.suffix == ".xcdatamodeld"),
    ]
    return sorted(path for path in files if path.is_file() and path.resolve().is_relative_to(root)
                  and _EXCLUDED.isdisjoint(path.relative_to(root).parts))


def _ref(root, path, raw, line=None):
    item = {"file": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(raw).hexdigest()}
    if line is not None:
        item["line"] = line
    return item


def _swift_fields(source, declaration, known_models):
    code = source.owned_text(declaration, code=True)
    for match in _FIELD.finditer(code):
        if not source.is_direct_member(match.start("name"), declaration):
            continue
        start = match.end()
        end = source._property_end(start)
        masked = source.lex.code[start:end]
        equal = source._top_equals(masked)
        annotation = source.lex.uncommented[start:start + equal if equal is not None else end].strip()
        field_type = annotation[1:].strip() if annotation.startswith(":") else None
        value = source.lex.uncommented[start + equal + 1:end].strip() if equal is not None else None
        attributes = source.lex.uncommented[match.start("prefix"):match.end("prefix")]
        modifiers = re.sub(r"@(?:\w+\.)?\w+(?:\s*\([^()]*\))?", "", attributes)
        tail = code[end:].lstrip()
        computed = (equal is None and tail.startswith("{")
                    and not re.match(r"(?:willSet|didSet)\b", tail[1:].lstrip()))
        related = re.fullmatch(r"(?:\[\s*)?([A-Za-z_][\w.]*)\s*\]?\??", field_type or "")
        known_relationship = bool(related and related[1] in known_models)
        if re.search(r"\b(?:static|class)\b", modifiers):
            kind = "static"
        elif re.search(r"@(?:SwiftData\.)?Transient\b", attributes):
            kind = "transient"
        elif computed:
            kind = "computed"
        elif known_relationship or re.search(r"@(?:SwiftData\.)?Relationship\b", attributes):
            kind = "relationship"
        else:
            kind = "attribute" if field_type or value else "unknown"
        row = {"name": match["name"], "kind": kind, "type": field_type, "default": value,
               "line": source.text.count("\n", 0, match.start("name")) + 1}
        if re.search(r"@(?:SwiftData\.)?Attribute\s*\([^)]*\.unique\b", attributes):
            row["uniqueness"] = "declared"
        if kind == "relationship":
            delete = re.search(r"\bdeleteRule\s*:\s*\.(\w+)", attributes)
            inverse = re.search(r"\binverse\s*:\s*(\\[\w.]+)", attributes)
            row.update(destination=related[1] if related else None, delete_rule=delete[1] if delete else None,
                       inverse=inverse[1] if inverse else None)
        yield row


def _swift_data(root, parsed):
    models = []
    versions = []
    migrations = []
    dependencies = set()
    for path, source in parsed.items():
        code = source.lex.code
        imports = set(re.findall(r"(?m)^\s*import\s+(\w+)", code)) & _PERSISTENCE_IMPORTS
        dependencies.update(imports)
        model_offsets = {match.start("kind") for match in _MODEL.finditer(code)
                         if "SwiftData" in imports or match[0].startswith("@SwiftData.")}
        file_ref = None
        for declaration in source.declarations:
            bases = {base.rsplit(".", 1)[-1] for base in declaration["bases"]}
            if not (bases & {"VersionedSchema", "SchemaMigrationPlan"} or declaration["start_offset"] in model_offsets):
                continue
            if file_ref is None:
                file_ref = _ref(root, path, path.read_bytes())
            raw_ref = {**file_ref, "line": declaration["line"]}
            name = declaration["qualified_name"]
            if declaration["start_offset"] in model_offsets:
                models.append((source, declaration, name, raw_ref))
            if "VersionedSchema" in bases:
                version = re.search(
                    r"\bversionIdentifier\s*:\s*Schema\.Version\s*=\s*(?:Schema\.Version|\.init)\s*"
                    r"\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", source.owned_text(declaration, code=True)
                )
                versions.append({"name": name, "version": ".".join(version.groups()) if version else None,
                                 "source_ref": raw_ref})
            if "SchemaMigrationPlan" in bases:
                body = source.owned_text(declaration, code=True)
                shapes = sorted(set(re.findall(r"\.(lightweight|custom)\s*\(", body)))
                migrations.append({"name": name, "declared_stage_kinds": shapes, "source_ref": raw_ref})
    known = {name for _, _, name, _ in models}
    for name in set(name.rsplit(".", 1)[-1] for name in known):
        if sum(candidate.rsplit(".", 1)[-1] == name for _, _, candidate, _ in models) == 1:
            known.add(name)
    rows = [{"name": name, "source_ref": ref, "fields": list(_swift_fields(source, declaration, known)),
             "primary_key": "unknown"}
            for source, declaration, name, ref in models]
    return {"models": rows, "versions": versions, "migration_plans": migrations}, dependencies


def _entity(node):
    attributes = [
        {"name": field.get("name"), "type": field.get("attributeType"), "optional": field.get("optional"),
         "default": field.get("defaultValueString"), "transient": field.get("transient")}
        for field in node.findall("attribute")
    ]
    relationships = [
        {"name": field.get("name"), "destination": field.get("destinationEntity"),
         "inverse": field.get("inverseName"), "delete_rule": field.get("deletionRule"),
         "min_count": field.get("minCount"), "max_count": field.get("maxCount"), "ordered": field.get("ordered"),
         "optional": field.get("optional"), "to_many": field.get("toMany")}
        for field in node.findall("relationship")
    ]
    unique = [[item.get("value") for item in group.findall("constraint") if item.get("value")]
              for group in node.findall("uniquenessConstraints/uniquenessConstraint")]
    return {"name": node.get("name"), "managed_class": node.get("representedClassName"),
            "parent_entity": node.get("parentEntity"), "primary_key": "unknown",
            "attributes": attributes, "relationships": relationships, "uniqueness_constraints": unique}


def _core_data(root, files):
    versions = []
    selections = []
    mappings = []
    diagnostics = []
    for path in sorted(files):
        raw = path.read_bytes()
        ref = _ref(root, path, raw)
        try:
            if path.name == ".xccurrentversion":
                selection = plistlib.loads(raw)
                value = selection.get("_XCCurrentVersionName") if isinstance(selection, dict) else None
                if (not isinstance(value, str) or Path(value).name != value
                        or path.parent / value / "contents" not in files):
                    raise ValueError("active model version is missing or unresolved")
                selections.append({"bundle": path.parent.relative_to(root).as_posix(),
                                   "version": value, "source_ref": ref})
                continue
            model = ElementTree.fromstring(raw)
            if path.parent.suffix == ".xcmappingmodel":
                mappings.append({"name": path.parent.name, "source_ref": ref})
                continue
            if model.tag != "model":
                raise ValueError("expected a Core Data model")
            versions.append({
                "name": path.parent.name, "bundle": path.parent.parent.relative_to(root).as_posix(),
                "declared_version": model.get("userDefinedModelVersionIdentifier"),
                "entities": [_entity(node) for node in model.findall("entity")], "source_ref": ref,
            })
        except (ElementTree.ParseError, ValueError, plistlib.InvalidFileException) as exc:
            diagnostics.append({"code": "persistence_input_unresolved", "detail": str(exc), "source_ref": ref})
    return {"versions": versions, "current_versions": selections, "migration_mappings": mappings}, diagnostics


def collect(root, parsed, model_files):
    swift, dependencies = _swift_data(root, parsed)
    core, diagnostics = _core_data(root, set(model_files))
    supported = bool(swift["models"] or core["versions"])
    pending = sorted(dependencies - {"SwiftData", "CoreData"})
    return {
        "schema_version": 1,
        "swift_data": swift,
        "core_data": core,
        "recognized_dependencies": sorted(dependencies),
        "dependencies_to_review": pending,
        "diagnostics": diagnostics,
        "evidence": {
            "source_model": {"state": "declared" if supported else "review_required" if dependencies or model_files else "not_detected"},
            "source_generated_ddl": {"state": "not_collected" if supported or dependencies or model_files else "not_applicable"},
            "target_schema": {"state": "not_assessed"},
            "target_migration": {"state": "not_assessed"},
            "runtime_evidence": {"state": "not_run"},
        },
    }
