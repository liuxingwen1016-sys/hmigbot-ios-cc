"""Bounded, static checks for relationalStore schema upgrades."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re

from .ios_inventory_resolution import confined_path
from .ios_ui_delivery_gate import IDENTIFIER, _code
from .ui_safearea_foreground import closing_delimiter


_STORE = re.compile(r"\b(?:relationalStore|RdbStore)\b")
_IMPORT = re.compile(r"""\bimport\s*\{([^{}]+)\}\s*from\s*['"]([^'"]+)['"]""")
_CONSTANT = re.compile(rf"\b(?P<export>export\s+)?const\s+(?P<name>{IDENTIFIER})\s*(?::\s*string\s*)?=\s*")
_LITERAL = re.compile(r"""(['"`])((?:\\.|(?!\1)[^\\])*)\1""", re.S)
_CALL = re.compile(
    rf"(?<![\w$.])(?P<store>{IDENTIFIER}(?:\s*\.\s*{IDENTIFIER})*)\s*[?!]?\.\s*"
    r"(?P<method>executeSql|querySql|beginTransaction|commit|rollBack|rollback)\s*\("
)
_SQL_METHOD = re.compile(r"\.\s*(?P<method>executeSql|querySql)\s*\(")
_SQL_NAME = r"""(?:"(?:""|[^"])+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_][\w$]*)"""
_CREATE = re.compile(rf"^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({_SQL_NAME})\s*\((.*)\)\s*;?$", re.I | re.S)
_ALTER = re.compile(rf"^ALTER\s+TABLE\s+({_SQL_NAME})\s+(.*)", re.I | re.S)
_ADD = re.compile(rf"^ADD\s+(?:COLUMN\s+)?({_SQL_NAME})(?=\s|$)", re.I)
_SCHEMA_READ = re.compile(rf"""^PRAGMA\s+(?:table_info|table_xinfo|index_list|foreign_key_list)\s*\(\s*({_SQL_NAME}|'[^']+')\s*\)""", re.I)
_SCHEMA_WRITE = re.compile(rf"^(?:DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?|CREATE\s+(?:UNIQUE\s+)?INDEX\b.*?\bON\s+)({_SQL_NAME})", re.I | re.S)
_CALLABLE = re.compile(rf"\b({IDENTIFIER})\s*\([^(){{}};]*\)\s*(?::\s*[\w.$<>\[\] |]+)?\s*\{{")
_BRANCH = {"if", "while", "for", "switch", "catch", "with"}
_SPACE = re.compile(r"\s*")


def clean_install_tables(inventory):
    """Read explicitly approved first-install scope for named owners and tables."""
    draft = inventory.get("database_migration")
    if draft is None:
        return set()
    approval = inventory.get("approval")
    if (inventory.get("schema_version") != 2 or inventory.get("status") != "approved"
            or not isinstance(approval, dict) or not isinstance(approval.get("confirmation_ref"), str)
            or not approval["confirmation_ref"].strip()):
        raise ValueError("database migration applicability requires the approved UI delivery inventory")
    if not isinstance(draft, dict) or not isinstance(draft.get("stores"), list):
        raise ValueError("database_migration.stores must be an array")
    known = set()
    exempt = set()
    for row in draft["stores"]:
        if not isinstance(row, dict):
            raise ValueError("database migration store must be an object")
        file, tables, mode = (row.get(field) for field in ("owner_file", "tables", "mode"))
        if (not isinstance(file, str) or Path(file).is_absolute() or Path(file).as_posix() != file
                or ".." in Path(file).parts or Path(file).suffix not in {".ets", ".ts"}
                or mode not in ("clean_install_only", "upgrade_required")
                or not isinstance(tables, list) or not tables
                or any(not isinstance(table, str) or not re.fullmatch(r"[A-Za-z_]\w*", table) for table in tables)):
            raise ValueError("database migration store requires owner_file, mode and table names")
        if mode == "clean_install_only" and (not isinstance(row.get("reason"), str) or not row["reason"].strip()):
            raise ValueError("clean_install_only requires the approved reason no old installation can exist")
        for table in tables:
            key = (file, table.lower())
            if key in known:
                raise ValueError("duplicate owner/table in database migration scope")
            known.add(key)
            if mode == "clean_install_only":
                exempt.add(key)
    return exempt


def database_evidence(root, inventory):
    """Validate optional Base-2 declarations while keeping native proof independent."""
    migration = inventory.get("database_migration")
    if not isinstance(migration, dict) or "evidence" not in migration:
        return None
    declared = migration["evidence"]
    if not isinstance(declared, dict):
        raise ValueError("database_migration.evidence must be an object")

    def artifact(row):
        if (not isinstance(row, dict) or not isinstance(row.get("file"), str)
                or Path(row["file"]).is_absolute()):
            raise ValueError("database evidence requires a file and current SHA-256")
        file = confined_path(root, row["file"])
        raw = file.read_bytes()
        if sha256(raw).hexdigest() != row.get("sha256"):
            raise ValueError(f"database evidence SHA mismatch: {row['file']}")
        return raw

    source = declared.get("source_inventory")
    if not isinstance(source, dict) or source.get("file") != "spec/.i2h/resources-inventory.json":
        raise ValueError("database evidence requires the canonical Spec resources inventory")
    spec = json.loads(artifact(source))
    expected = inventory.get("target_input_sha256")
    if (not isinstance(spec, dict) or not isinstance(expected, str)
            or spec.get("target_input_sha256") != expected.removeprefix("sha256:")):
        raise ValueError("database evidence uses a different Spec input")
    persistence = spec.get("persistence")
    source_evidence = persistence.get("evidence") if isinstance(persistence, dict) else None
    if not isinstance(source_evidence, dict):
        raise ValueError("Spec persistence evidence is missing")
    result = {}
    for name, states in (
        ("source_model", ("declared", "review_required", "not_detected")),
        ("source_generated_ddl", ("not_collected", "not_applicable")),
    ):
        state = source_evidence.get(name)
        if not isinstance(state, dict) or state.get("state") not in states:
            raise ValueError(f"missing or invalid Spec persistence state: {name}")
        result[name] = {"state": state["state"]}
    for name in ("target_schema", "target_migration"):
        row = declared.get(name)
        if not isinstance(row, dict) or row.get("state") not in ("not_assessed", "planned", "defined"):
            raise ValueError(f"invalid database evidence state: {name}")
        refs = row.get("artifacts", [])
        if not isinstance(refs, list) or (row["state"] == "defined" and not refs):
            raise ValueError(f"defined {name} requires digest-bound artifacts")
        for ref in refs:
            artifact(ref)
        result[name] = {"state": row["state"], "artifacts": refs}
    runtime = declared.get("runtime_evidence")
    if runtime not in ("not_run", "tracked_by_native_verify"):
        raise ValueError("runtime database evidence must use the existing native Verify path")
    result["runtime_evidence"] = {"state": runtime}
    result["source_inventory"] = source
    return result


def _name(raw):
    return raw.strip('"`[]\'').lower()


def _scopes(code, offsets):
    """Assign lexical block identity to the positions we plan to inspect."""
    braces = iter(re.finditer(r"[{}]", code))
    next_brace = next(braces, None)
    opened = []
    result = {}
    for offset in sorted(set(offsets)):
        while next_brace is not None and next_brace.start() < offset:
            if next_brace[0] == "{":
                opened.append(next_brace.start())
            elif opened:
                opened.pop()
            next_brace = next(braces, None)
        result[offset] = tuple(opened)
    return result


def _literal(text):
    match = _LITERAL.fullmatch(text.strip())
    if not match or (match[1] == "`" and "${" in match[2]):
        return None
    return re.sub(r"""\\(['"`\\])""", r"\1", match[2]).strip()


def _first_argument(text, code, start):
    pos = start
    while pos < len(code) and code[pos] not in ",)":
        if code[pos] in "([{":
            end = closing_delimiter(code, pos + 1, code[pos], {"(": ")", "[": "]", "{": "}"}[code[pos]])
            if end is None:
                return ""
            pos = end
        pos += 1
    return text[start:pos].strip()


def _imported_constants(root, path, text, files):
    for specifiers, module in _IMPORT.findall(text):
        if not module.startswith("."):
            continue
        base = path.parent / module
        paths = [base] if base.suffix else [base.with_suffix(".ets"), base.with_suffix(".ts"), base / "index.ets"]
        known = [candidate.resolve() for candidate in paths
                 if candidate.resolve().is_relative_to(root) and candidate.resolve() in files]
        if len(known) != 1:
            continue
        for specifier in specifiers.split(","):
            match = re.fullmatch(rf"\s*({IDENTIFIER})(?:\s+as\s+({IDENTIFIER}))?\s*", specifier)
            if match:
                yield match[2] or match[1], known[0], match[1]


def _constants(text, code):
    rows = list(_CONSTANT.finditer(code))
    scopes = _scopes(code, (row.start() for row in rows))
    for row in rows:
        # The mask keeps character offsets but blanks the value itself.
        start = row.start()
        equal = code.index("=", start, row.end())
        match = _LITERAL.match(text, _SPACE.match(text, equal + 1).end())
        static = match and re.match(r"[ \t]*(?:[;}]|[\r\n](?!\s*[+.])|$)", text[match.end():])
        yield row["name"], start, scopes[start], bool(row["export"]), _literal(match[0]) if static else None


def _store_identity(value, aliases, scope, offset):
    name = re.sub(r"\s+", "", value)
    targets = {alias for original, alias, blocks, position in aliases
               if original == name and scope[:len(blocks)] == blocks and position < offset}
    return next(iter(targets)) if len(targets) == 1 else name


@dataclass(frozen=True)
class Call:
    offset: int
    scope: tuple[int, ...]
    blocks: tuple[int, ...]
    owner: tuple[int, ...]
    method: str
    store: str
    sql: str | None


def _calls(root, path, source, exports, constants):
    code = _code(source)
    text = _code(source, keep_strings=True)
    if not _STORE.search(code):
        return code, [], False
    imported = defaultdict(list)
    for symbol, owner, name in _imported_constants(root, path, text, exports):
        imported[symbol].extend(exports[owner].get(name, []))
    bindings = list(re.finditer(rf"\bconst\s+({IDENTIFIER})\s*=\s*(this\s*\.\s*{IDENTIFIER})\s*(?=[;\r\n}}])", code))
    methods = {match.end() - 1 for match in _CALLABLE.finditer(code) if match[1] not in _BRANCH}
    calls = list(_CALL.finditer(code))
    scopes = _scopes(code, (row.start() for row in [*calls, *bindings]))
    aliases = [(row[1], re.sub(r"\s+", "", row[2]), scopes[row.start()], row.start()) for row in bindings]
    rows = []
    for call in calls:
        offset = call.start()
        scope = scopes[offset]
        arg = _first_argument(text, code, call.end())
        sql = _literal(arg)
        if sql is None and re.fullmatch(IDENTIFIER, arg):
            matches = [row for row in constants if row[0] == arg and scope[:len(row[2])] == row[2]
                       and (not row[2] or row[1] < offset)]
            if matches:
                depth = max(len(row[2]) for row in matches)
                values = [row[4] for row in matches if len(row[2]) == depth]
            else:
                values = imported[arg]
            if len(values) == 1:
                sql = values[0]
        callable_scope = tuple(block for block in scope if block in methods)
        store = _store_identity(call["store"], aliases, scope, offset)
        owner = scope[:scope.index(callable_scope[0])] if store.startswith("this.") and callable_scope else callable_scope
        rows.append(Call(offset, callable_scope, scope, owner, call["method"], store, sql))
    recognized = {call.start("method") for call in calls}
    unknown_owner = any(
        entry.start("method") not in recognized
        and re.match(r"^(?:CREATE\s+TABLE|ALTER\s+TABLE|PRAGMA\s+table_info)\b",
                     _literal(_first_argument(text, code, entry.end())) or "", re.I)
        for entry in _SQL_METHOD.finditer(code)
    )
    return code, rows, unknown_owner


def _columns(definition):
    # Split only top-level column declarations, respecting defaults and constraints.
    masked = re.sub(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|`[^`]*`|\[[^\]]*\]""", lambda m: " " * len(m[0]), definition)
    starts = [0]
    depth = 0
    for index, value in enumerate(masked):
        depth += (value == "(") - (value == ")")
        if value == "," and depth == 0:
            starts.append(index + 1)
    return {_name(match[1]) for start in starts if (match := re.match(rf"\s*({_SQL_NAME})", definition[start:]))
            and match[1].upper() not in {"CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "CHECK"}}


def _duplicate_columns(code, calls):
    findings = set()
    for initial in re.finditer(r"\bif\s*\(\s*(\w+)\s*<\s*1\s*\)\s*\{", code):
        first_end = closing_delimiter(code, initial.end(), "{", "}")
        if first_end is None:
            continue
        version = re.escape(initial[1])
        first = code[initial.end():first_end]
        if not re.search(rf"\b{version}\s*=\s*1\s*;?\s*$", first):
            continue
        following = re.match(rf"\s*if\s*\(\s*{version}\s*<\s*(?:[2-9]|[1-9]\d+)\s*\)\s*\{{", code[first_end + 1:])
        if following is None:
            continue
        next_start = first_end + 1 + following.end()
        next_end = closing_delimiter(code, next_start, "{", "}")
        if next_end is None or re.search(r"\b(?:if|switch|return|throw)\b|[{}?]", first + code[next_start:next_end]):
            continue
        created = {(call.store, _name(match[1])): _columns(match[2]) for call in calls
                   if initial.end() <= call.offset < first_end and call.method == "executeSql"
                   and (match := _CREATE.fullmatch(call.sql or ""))}
        for call in calls:
            if not (next_start <= call.offset < next_end and call.method == "executeSql"):
                continue
            if (change := _ALTER.match(call.sql or "")) and (added := _ADD.match(change[2])):
                table, column = _name(change[1]), _name(added[1])
                if column in created.get((call.store, table), set()):
                    findings.add(f"{table}.{column}")
    return findings


def _transaction_reads(calls):
    active = {}
    for call in calls:
        key = (call.scope, call.store)
        if call.method == "beginTransaction":
            active[key] = (call.blocks, [])
        elif call.method in {"commit", "rollBack", "rollback"}:
            active.pop(key, None)
        elif key in active and call.method == "executeSql":
            opened, changes = active[key]
            if call.blocks[:len(opened)] == opened:
                if change := (_CREATE.fullmatch(call.sql or "") or _ALTER.match(call.sql or "") or _SCHEMA_WRITE.match(call.sql or "")):
                    changes.append((_name(change[1]), call.blocks))
        elif key in active and call.method == "querySql" and (query := _SCHEMA_READ.match(call.sql or "")):
            table = _name(query[1])
            if any(name == table and call.blocks[:len(blocks)] == blocks for name, blocks in active[key][1]):
                yield call, table


def migration_findings(root, sources, clean_install=()):
    constants = {path: list(_constants(_code(source, keep_strings=True), _code(source)))
                 for path, source in sources.items()}
    exports = {}
    for path, rows in constants.items():
        values = defaultdict(list)
        for name, _, scope, exported, sql in rows:
            if exported and not scope:
                values[name].append(sql)
        exports[path] = values
    issues = []
    for path, source in sources.items():
        def report(code, detail):
            issues.append({"code": code, "unit_id": "runtime.database",
                           "detail": f"{path.relative_to(root).as_posix()}: {detail}"})

        code, calls, unknown_owner = _calls(root, path, source, exports, constants[path])
        writes = [call for call in calls if call.method == "executeSql"]
        creates = {(call.owner, call.store, _name(match[1])) for call in writes
                   if (match := _CREATE.fullmatch(call.sql or ""))}
        upgrades = {(call.owner, call.store, _name(match[1])) for call in writes
                    if (match := _ALTER.match(call.sql or ""))}
        dynamic = {(call.owner, call.store) for call in writes if call.sql is None}
        owner = path.relative_to(root).as_posix()
        exempt = {table for file, table in clean_install if file == owner
                  and sum(created_table == table for _, _, created_table in creates) == 1}
        missing = {key for key in creates - upgrades if key[2] not in exempt}
        upgrade_tables = {table for _, _, table in upgrades}
        for scope, store in sorted({(scope, receiver) for scope, receiver, _ in missing}):
            tables = sorted(table for block, receiver, table in missing
                            if (block, receiver) == (scope, store))
            if (scope, store) in dynamic or unknown_owner or upgrade_tables.intersection(tables):
                report("database_migration_review_required", f"unresolved upgrade SQL or owner for {store}: {', '.join(tables)}")
            else:
                report("database_migration_missing", f"no referenced schema upgrade for {store}: {', '.join(tables)}")
        if unknown_owner and not missing:
            report("database_migration_review_required", "schema SQL uses an unresolved store receiver")
        elif not creates and dynamic and re.search(r"\b(?:getRdbStore|migrateSchema|beginTransaction)\b", code):
            report("database_migration_review_required", "dynamic SQL in opening or migration cannot be classified")
        if duplicates := _duplicate_columns(code, calls):
            report("database_fresh_column_added_twice",
                   "fresh schema creates and then unconditionally adds: " + ", ".join(sorted(duplicates)))
        for call, table in _transaction_reads(calls):
            line = code.count("\n", 0, call.offset) + 1
            report("database_schema_read_in_transaction",
                   f"line {line}: {call.store} probes {table} after changing its schema in an open transaction")
    return issues
