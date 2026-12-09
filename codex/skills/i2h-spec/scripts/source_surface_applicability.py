"""Evidence-bound source subjects; no registry keeps the existing UI contract.

This is not an automatic page classifier or an exclusion approval mechanism.
Schema 2 adds bounded carrier/mount and source-to-Feature proofs.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re

REGISTRY = "spec/.i2h/source-surface-applicability.json"
EVIDENCE = "spec/.i2h/resources-inventory.json"
NON_UI = frozenset({"shared_source", "no_product_surface"})
UI_MODES = frozenset({"self_surface", "hosted_surface"})
MODES = frozenset({"self_surface", "hosted_surface", "shared_source", "no_product_surface", "pending"})
CLASSES = frozenset({"active_standalone", "embedded_host", "base_controller", "uninstantiated_candidate",
                     "library_internal_only", "conditional_debug_only", "ambiguous_pending"})
REVIEW_KINDS = frozenset({"navigation", "state", "layout", "modifier_chains", "list", "composition", "lifecycle", "data"})
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
PAGE = re.compile(r"page_\d{4}_[A-Za-z][A-Za-z0-9_]*")
SHA = re.compile(r"[a-f0-9]{64}")


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


class SourceSurfaceError(ValueError):
    """Carry evidence-preserving diagnosis without changing gate failure semantics."""

    def __init__(self, message, *, code="EVIDENCE.SOURCE_SURFACE.CONTRACT_INVALID",
                 category="evidence", subjects=(), evidence=(), repairs=()):
        super().__init__("source surface applicability: " + message)
        self.failure_code = code
        self.failure_category = category
        self.failure_subjects = list(subjects)
        self.failure_evidence = list(evidence)
        self.repair_steps = list(repairs)


def _error(message):
    raise SourceSurfaceError(message)


def _capability_error(code, detail, subjects=()):
    if not code.startswith('TOOL.'):
        code = 'TOOL.SOURCE_SURFACE.' + code
    raise SourceSurfaceError(detail, code=code, category="tool", subjects=subjects,
        repairs=[{"action": "补齐证据所指向的工具表示或校验能力，保留原源码及原件身份",
                  "owner": "agent", "validation": "判别测试、原校验入口及普通消费链路复验"}])


def _fields(value, required, label, optional=()):
    if not isinstance(value, dict) or set(value) - set(required) - set(optional) or set(required) - set(value):
        _error(label + " has missing or unsupported fields")


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value.strip().lower() not in {"todo", "tbd", "pass", "pending", "unknown"}


def _strings(value, label, *, nonempty=False):
    if (not isinstance(value, list) or any(not _text(x) for x in value)
            or len(set(value)) != len(value) or (nonempty and not value)):
        _error(label + " needs unique, explicit identifiers")


def _unique(rows, key, label):
    if not isinstance(rows, list):
        _error(label + " must be an array")
    result = {}
    for row in rows:
        ident = row.get(key) if isinstance(row, dict) else None
        if not _text(ident) or ident in result:
            _error(label + " contains a missing or duplicate " + key)
        result[ident] = row
    return result


def _json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                _error("duplicate JSON key: " + key)
            result[key] = value
        return result
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=pairs)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        _error(f"cannot read {path.name}: {exc}")


def _path(root, value):
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        _error("evidence path must be relative")
    try:
        path = (root / value).resolve(strict=True)
    except OSError as exc:
        _error(f"evidence file is unavailable: {value}: {exc}")
    if not path.is_relative_to(root) or not path.is_file():
        _error("evidence path escapes its root")
    return path


def _ref(root, ref):
    _fields(ref, {"path", "sha256"}, "file reference")
    if not isinstance(ref["sha256"], str) or not SHA.fullmatch(ref["sha256"]):
        _error("file reference needs an actual SHA-256")
    path = _path(root, ref["path"])
    if sha256(path.read_bytes()).hexdigest() != ref["sha256"]:
        _error("stale evidence reference: " + ref["path"])
    return path


def _source(root, ref):
    _fields(ref, {"path", "lines", "sha256"}, "source anchor")
    path = _ref(root, {k: ref[k] for k in ("path", "sha256")})
    lines = ref["lines"]
    text = path.read_text(encoding="utf-8").splitlines()
    if (not isinstance(lines, list) or len(lines) != 2 or any(type(x) is not int for x in lines)
            or not 1 <= lines[0] <= lines[1] <= len(text)):
        _error("source anchor has an invalid line range")
    return "\n".join(text[lines[0] - 1:lines[1]])


def _inside(inner, outer):
    return (inner["path"] == outer["path"] and inner["sha256"] == outer["sha256"]
            and outer["lines"][0] <= inner["lines"][0] <= inner["lines"][1] <= outer["lines"][1])


def _primary(source, row):
    path = _path(source, row["file_path"])
    raw = path.read_bytes()
    normalized = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    if sha256(normalized.encode()).hexdigest() != row["source_sha256"]:
        _error("native source changed: " + row["file_path"])
    start = row["declaration_line"]
    end = row.get("declaration_end_line") or start + max(row.get("line_count", 1), 1) - 1
    ref = {"path": row["file_path"], "lines": [start, end], "sha256": sha256(raw).hexdigest()}
    _source(source, ref)
    return ref


def _code(text):
    # Reuse the installed nested-comment/raw-string lexer. Partial proof spans
    # may have unmatched outer braces, so delimiter diagnostics belong to the
    # full owning-declaration check below rather than this trivia projection.
    from ios_declaration_scope import lex_swift
    code = lex_swift(text).code
    return re.sub(r"'(?:\\.|[^'\\])*'", lambda match: re.sub(r"[^\r\n]", " ", match[0]), code)


def _owning_code(source, row, selector):
    """Return only this declaration's direct-member code, preserving offsets."""
    from ios_declaration_scope import SwiftSource
    ref, name = row["source"], row["view_name"].rsplit(".", 1)[-1]
    _source(source, ref)
    path = _path(source, ref["path"])
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".swift":
        parsed = SwiftSource(text)
        declarations = [item for item in parsed.declarations
                        if item["kind"] == "class" and item["name"] == name
                        and item["line"] == ref["lines"][0] and item["end_line"] is not None
                        and item["end_line"] <= ref["lines"][1]]
        if len(declarations) != 1:
            _error("unsupported or ambiguous Swift owning declaration")
        declaration, = declarations
        if parsed.scope_diagnostics(declaration):
            _error("unsupported/unresolved lexical or compiler scope in owning declaration")
        for extension in [item for item in parsed.declarations if item["kind"] == "extension" and item["name"] == name]:
            if extension["end_offset"] is None or parsed.scope_diagnostics(extension):
                _error("unsupported unresolved extension outside the frozen owning declaration")
            if _method_bodies(parsed.owned_text(extension, code=True), selector,
                              is_direct=lambda offset: parsed.is_direct_member(offset, extension)):
                _error("unsupported selector extension outside the frozen owning declaration")
        # owned_text intentionally knows same-file extensions; they are not
        # part of this proof's frozen primary declaration and stay masked.
        owned = list(re.sub(r"[^\r\n]", " ", parsed.lex.code))
        start, stop = declaration["start_offset"], declaration["end_offset"]
        primary = parsed.owned_text(declaration, code=True)
        owned[start:stop] = primary[start:stop]
        return "".join(owned), lambda offset: start <= offset < stop and parsed.is_direct_member(offset, declaration)
    if path.suffix not in {".m", ".mm"}:
        _error("unsupported owning implementation source language")
    code = _code(text)
    tokens = list(re.finditer(r"@(interface|implementation|protocol)\s+([A-Za-z_]\w*)\b|@end\b", code))
    opened, implementations = None, []
    for token in tokens:
        if token[1] is not None:
            if opened is not None:
                _error("unsupported nested Objective-C declaration")
            opened = token
        elif opened is not None:
            if opened[1] == "implementation" and opened[2] == name:
                if re.match(r"\s*\(", code[opened.end():]):
                    _error("unsupported Objective-C category owning declaration")
                implementations.append((opened, token))
            opened = None
    if len(implementations) != 1:
        _error("unsupported or ambiguous Objective-C owning implementation")
    start, stop = implementations[0]
    first = text.count("\n", 0, start.start()) + 1
    last = text.count("\n", 0, stop.start()) + 1
    if not ref["lines"][0] <= first <= last <= ref["lines"][1]:
        _error("Objective-C implementation is outside the frozen owning declaration")
    owned = list(re.sub(r"[^\r\n]", " ", code))
    owned[start.end():stop.start()] = code[start.end():stop.start()]
    owned = "".join(owned)
    def direct(offset):
        if not start.end() <= offset < stop.start():
            return False
        prefix = owned[start.end():offset]
        return prefix.count("{") == prefix.count("}")
    return owned, direct


def _method_bodies(code, selector, *, is_direct=None):
    pattern = (rf"[-+]\s*\([^)]*\)\s*{selector}(?!\w)[^{{;]*\{{"
               rf"|\bfunc\s+{selector}\s*\([^{{}}]*\)[^{{;]*\{{")
    bodies = []
    for match in re.finditer(pattern, code):
        if is_direct is not None and not is_direct(match.start()):
            continue
        depth, start = 1, match.end()
        for end in range(start, len(code)):
            depth += (code[end] == "{") - (code[end] == "}")
            if depth == 0:
                bodies.append(code[start:end])
                break
        else:
            _error("consumer selector body is incomplete")
    return bodies


def _skip_space(code, position):
    while position < len(code) and code[position].isspace():
        position += 1
    return position


def _parts(code, raw):
    """Split supported parameter/argument lists, preserving literal presence."""
    from ios_declaration_scope import lex_swift
    if not raw.strip():
        return []
    pairs, result, start, position = lex_swift(code).pairs, [], 0, 0
    while position < len(code):
        if code[position] in "([{":
            if position not in pairs:
                _error("unsupported unbalanced argument syntax")
            position = pairs[position] + 1
        elif code[position] == ",":
            result.append((code[start:position], raw[start:position]))
            start, position = position + 1, position + 1
        else:
            position += 1
    result.append((code[start:], raw[start:]))
    if any(not source.strip() for _, source in result):
        _error("unsupported empty/trailing parameter or argument")
    return result


def _swift_labels(code, raw, *, declaration):
    labels = []
    for part, original in _parts(code, raw):
        if declaration:
            if any(token in part for token in ("<", "=", "...")):
                _error("unsupported generic/default/variadic Swift parameter")
            left, colon, _ = part.partition(":")
            names = left.split()
            if (not colon or len(names) not in {1, 2} or any(not IDENT.fullmatch(name) for name in names)
                    or names[0] in {"isolated", "borrowing", "consuming", "sending", "inout"}):
                _error("unsupported Swift external argument labels")
            labels.append(names[0])
        else:
            match = re.match(r"\s*([A-Za-z_]\w*)\s*:", part)
            if match:
                labels.append(match[1])
            elif ":" in part and not part.lstrip().startswith(("(", "[", "{")):
                _error("unsupported ambiguous Swift argument expression")
            else:
                labels.append("_")
    return labels


def _method_records(code, raw, base, direct, language):
    """Parse only direct, supported declarations with this exact basename."""
    from ios_declaration_scope import lex_swift
    pairs, methods = lex_swift(code).pairs, []
    pattern = rf"\bfunc\s+{re.escape(base)}(?!\w)" if language == "swift" else r"[-+]\s*\("
    for match in re.finditer(pattern, code):
        if not direct(match.start()):
            continue
        if language == "swift":
            opening = _skip_space(code, match.end())
            if opening >= len(code) or code[opening] != "(" or opening not in pairs:
                _error("unsupported generic or incomplete Swift method signature")
            closing = pairs[opening]
            labels = _swift_labels(code[opening+1:closing], raw[opening+1:closing], declaration=True)
            identity = base + "(" + "".join(label + ":" for label in labels) + ")"
            boundary = max(code.rfind(char, 0, match.start()) for char in "{};\n") + 1
            modifiers = code[boundary:match.start()]
            kind = "static" if re.search(r"\bstatic\b", modifiers) else (
                "class" if re.search(r"\bclass\b", modifiers) else "instance")
            cursor = closing + 1
        else:
            opening = code.find("(", match.start(), match.end())
            if opening not in pairs:
                _error("unsupported Objective-C return type")
            cursor = _skip_space(code, pairs[opening] + 1)
            name = re.match(r"[A-Za-z_]\w*", code[cursor:])
            if not name or name[0] != base:
                continue
            cursor = _skip_space(code, cursor + len(base))
            labels, kind = [], code[match.start()]
            while cursor < len(code) and code[cursor] == ":":
                labels.append(base if not labels else next_label)
                cursor = _skip_space(code, cursor + 1)
                if cursor not in pairs or code[cursor] != "(":
                    _error("unsupported Objective-C parameter type/macro")
                cursor = _skip_space(code, pairs[cursor] + 1)
                parameter = re.match(r"[A-Za-z_]\w*", code[cursor:])
                if not parameter:
                    _error("unsupported Objective-C parameter name/macro")
                cursor = _skip_space(code, cursor + len(parameter[0]))
                following = re.match(r"([A-Za-z_]\w*)\s*:", code[cursor:])
                if following:
                    next_label = following[1]
                    cursor += following[0].rfind(":")
                else:
                    break
            identity = "".join(label + ":" for label in labels) if labels else base
        cursor = _skip_space(code, cursor)
        if language == "swift":
            while cursor < len(code) and code[cursor] not in "{;":
                cursor += 1
        if cursor >= len(code) or code[cursor] != "{" or cursor not in pairs:
            _error("unsupported/incomplete direct method body")
        end = pairs[cursor]
        methods.append({"identity": identity, "kind": kind,
                        "body": code[cursor+1:end], "raw": raw[cursor+1:end]})
    return methods


def _select_method(methods, requested, language):
    expected_kind = None
    if language == "objc" and requested[:1] in {"+", "-"}:
        expected_kind, requested = requested[0], requested[1:]
    available = [row for row in methods if expected_kind is None or row["kind"] == expected_kind]
    exact = [row for row in available if row["identity"] == requested]
    if exact:
        selected = exact
    elif IDENT.fullmatch(requested):
        # Legacy basenames can denote an argument method only when unique.
        selected = available
    else:
        selected = []
    if len(selected) != 1:
        _error("missing or ambiguous complete selector/argument-label signature")
    return selected[0]


def _call_targets(code, raw, base, receiver, language, *, direct_only):
    from ios_declaration_scope import lex_swift
    pairs, targets = lex_swift(code).pairs, []
    if language == "swift":
        pattern = rf"\b{re.escape(receiver)}\s*\.\s*{re.escape(base)}(?!\w)\s*\("
    else:
        pattern = rf"\[\s*{re.escape(receiver)}\s+{re.escape(base)}(?!\w)"
    for match in re.finditer(pattern, code):
        prefix = code[:match.start()]
        if direct_only and prefix.count("{") != prefix.count("}"):
            continue
        if language == "swift":
            opening = code.find("(", match.start(), match.end())
            if opening not in pairs:
                _error("unsupported Swift invocation argument scope")
            end = pairs[opening]
            labels = _swift_labels(code[opening+1:end], raw[opening+1:end], declaration=False)
            targets.append(base + "(" + "".join(label + ":" for label in labels) + ")")
        else:
            opening, cursor = match.start(), _skip_space(code, match.end())
            if opening not in pairs:
                _error("unsupported Objective-C message scope")
            end = pairs[opening]
            if cursor == end:
                targets.append(base)
                continue
            if code[cursor] != ":":
                _error("unsupported Objective-C invocation selector")
            labels, argument = [base], cursor + 1
            cursor += 1
            while cursor < end:
                if code[cursor] in "([{":
                    if cursor not in pairs:
                        _error("unsupported Objective-C argument scope")
                    cursor = pairs[cursor] + 1
                    continue
                if code[cursor] in "?,":
                    _error("unsupported Objective-C conditional/variadic argument")
                following = re.match(r"([A-Za-z_]\w*)\s*:", code[cursor:])
                if following:
                    if not raw[argument:cursor].strip():
                        _error("empty Objective-C selector argument")
                    labels.append(following[1])
                    cursor += len(following[0])
                    argument = cursor
                else:
                    cursor += 1
            if not raw[argument:end].strip():
                _error("empty Objective-C selector argument")
            targets.append("".join(label + ":" for label in labels))
    return targets


def _consumer_proof(source, subject, consumer, duty):
    proof = duty["consumer_proof"]
    _fields(proof, {"kind", "source", "subject_symbol", "consumer_symbol", "selector"}, "consumer proof")
    requested = proof["selector"]
    language = "swift" if Path(subject["source"]["path"]).suffix == ".swift" else "objc"
    if (not isinstance(requested, str)
            or not re.fullmatch(r"[+-]?[A-Za-z_]\w*(?::(?:[A-Za-z_]\w*:)*)?|\w+\((?:(?:[A-Za-z_]\w*):)*\)", requested)
            or proof["subject_symbol"] != subject["view_name"] or proof["consumer_symbol"] != consumer["view_name"]):
        _error("consumer proof names a different source subject, consumer or selector")
    if (Path(consumer["source"]["path"]).suffix == ".swift") != (language == "swift"):
        _error("unsupported mixed-language selector proof")
    base = requested.lstrip("+-").split("(", 1)[0].split(":", 1)[0]
    text = _code(_source(source, proof["source"]))
    if proof["source"]["path"] not in {consumer["source"]["path"], *consumer.get("supporting_paths", [])}:
        _error("consumer proof must be in its owning implementation/header")
    name, child, selector = map(re.escape, (proof["subject_symbol"], proof["consumer_symbol"], base))
    parent_code, parent_direct = _owning_code(source, subject, selector)
    own_code, own_direct = _owning_code(source, consumer, selector)
    from ios_declaration_scope import lex_swift
    parent_raw = lex_swift(_path(source, subject["source"]["path"]).read_text(encoding="utf-8")).uncommented
    own_raw = lex_swift(_path(source, consumer["source"]["path"]).read_text(encoding="utf-8")).uncommented
    parent = _select_method(_method_records(parent_code, parent_raw, base, parent_direct, language), requested, language)
    if proof["kind"] == "inherits":
        if not re.search(rf"@interface\s+{child}\s*:\s*{name}\b|\bclass\s+{child}\s*:\s*{name}\b", text):
            _error("consumer does not inherit this source subject at the reviewed anchor")
        # An overriding empty method must not be mistaken for the parent's behavior.
        methods = [row for row in _method_records(own_code, own_raw, base, own_direct, language)
                   if row["identity"] == parent["identity"] and row["kind"] == parent["kind"]]
        if len(methods) > 1:
            _error("ambiguous overriding method with the same argument labels")
        if any(parent["identity"] not in _call_targets(
                row["body"], row["raw"], base, "super", language, direct_only=True) for row in methods):
            _error("consumer overrides the shared selector without a proven exact super dispatch")
    elif proof["kind"] == "invokes":
        if proof["source"]["path"] != consumer["source"]["path"]:
            _error("unsupported invocation proof outside the owning implementation")
        text = "\n".join(own_code.splitlines()[proof["source"]["lines"][0] - 1:proof["source"]["lines"][1]])
        raw = "\n".join(own_raw.splitlines()[proof["source"]["lines"][0] - 1:proof["source"]["lines"][1]])
        if parent["kind"] not in {"+", "static", "class"}:
            _error("explicit class invocation cannot prove an instance method")
        if parent["identity"] not in _call_targets(text, raw, base, proof["subject_symbol"], language, direct_only=False):
            _error("shared selector has no actual explicit consumer call")
    else:
        _error("unsupported consumer proof relationship")


def load_registry(root, inventory):
    """Return fully verified provenance or None. Never infer a non-UI scope."""
    root = Path(root).resolve(strict=True)
    registry_path = root / REGISTRY
    if not registry_path.exists() and not registry_path.is_symlink():
        return None
    registry_ref = {"path": REGISTRY, "sha256": sha256(_path(root, REGISTRY).read_bytes()).hexdigest()}
    data = _json(registry_path)
    _fields(data, {"schema_version", "target_input_sha256", "source_inventory", "build_scope_sha256",
                   "review_ref", "decision_ref", "subjects"}, "registry")
    version = data["schema_version"]
    if type(version) is not int or version not in {1, 2}:
        _error("registry schema must be 1 or 2")
    inventory_path = _ref(root, data["source_inventory"])
    if inventory_path != (root / EVIDENCE).resolve() or _json(inventory_path) != inventory:
        _error("registry must bind the exact current native inventory")
    selection = inventory.get("resources", {}).get("source_build_membership")
    if (not isinstance(selection, dict) or selection.get("schema_version") != 2
            or any(not _text(selection.get(k)) for k in ("project", "target", "architecture", "configuration_destination"))
            or not isinstance(selection.get("swift_source_files"), list)
            or not isinstance(selection.get("swift_branch_projection"), dict)
            or set(selection["swift_source_files"]) != set(selection["swift_branch_projection"])):
        _error("a complete selected build membership is required")
    input_hash = inventory.get("target_input_sha256")
    if (not isinstance(input_hash, str) or not SHA.fullmatch(input_hash)
            or data["target_input_sha256"] != input_hash
            or selection.get("target_input_sha256", input_hash) != input_hash):
        _error("target input/source scope mismatch")
    build_hash = sha256(encoded(selection)).hexdigest()
    if data["build_scope_sha256"] != build_hash:
        _error("build scope fingerprint differs from the complete compiler selection")
    review_path, decision_path = (_ref(root, data[k]) for k in ("review_ref", "decision_ref"))
    if review_path == decision_path or review_path == registry_path.resolve() or decision_path == registry_path.resolve():
        _error("review and explicit decision must be separate evidence artifacts")
    review, decision = _json(review_path), _json(decision_path)
    _fields(review, {"schema_version", "reviewer", "target_input_sha256", "build_scope_sha256", "subjects"}, "source review")
    _fields(decision, {"schema_version", "decider", "target_input_sha256", "build_scope_sha256", "review_ref", "decisions"}, "scope decision")
    if (type(review["schema_version"]) is not int or review["schema_version"] != version
            or type(decision["schema_version"]) is not int or decision["schema_version"] != version
            or not _text(review["reviewer"]) or not _text(decision["decider"])
            or review["reviewer"] == decision["decider"] or decision["review_ref"] != data["review_ref"]):
        _error("independent source review and a distinct explicit scope decision are required")
    for document in (review, decision):
        if document["target_input_sha256"] != input_hash or document["build_scope_sha256"] != build_hash:
            _error("review/decision source or build scope is stale")
    facts = {}
    source = Path(inventory["project_root"]).resolve(strict=True)
    for index, row in enumerate(inventory["pages"], 1):
        page_id = row.get("page_id") or f"page_{index:04d}_{row['view_name']}"
        if not PAGE.fullmatch(page_id) or page_id in facts:
            _error("invalid or duplicate native source identity")
        facts[page_id] = row
    subjects = _unique(data["subjects"], "page_id", "registry subjects")
    reviews = _unique(review["subjects"], "page_id", "review subjects")
    decisions = _unique(decision["decisions"], "page_id", "scope decisions")
    if set(subjects) != set(facts) or set(reviews) != set(facts) or set(decisions) != set(facts):
        _error("registry/review/decision must each cover exactly every native source identity")
    features, feature_acceptance, actions = [], {}, None
    if version == 2:
        from spec_authoring import _features, _actions, reference
        features = _features(root)
        feature_acceptance = {f["id"]: {ac["id"] for ac in f["acceptance"]} for f in features}
        pages = [{"id": pid, "spec": reference(root, root / "spec/baseline/ui" / (pid + ".md"))}
                 for pid in facts]
        actions = _actions(root, {"pages": pages, "features": features}, source)
    relation_subjects = {pid: {**subjects[pid], "view_name": fact["view_name"],
        "supporting_paths": [ref["path"] for ref in fact.get("ui_obligations", {}).get("uikit_source", {}).get("supporting_sources", [])]}
        for pid, fact in facts.items()}
    result = []
    for page_id, fact in facts.items():
        row, reviewed, decided = subjects[page_id], reviews[page_id], decisions[page_id]
        _fields(row, {"page_id", "source", "mode"}, page_id)
        _fields(reviewed, {"page_id", "source", "classification", "reason", "scope_evidence", "duties", "excluded_source_duties", "unresolved_evidence"}, page_id + " review",
                optional={"conditional_source_duties", "hosting", "obligation_acceptance"} if version == 2 else ())
        _fields(decided, {"page_id", "source", "operation", "reason", "duty_ids", "consumer_page_ids", "excluded_source_duties"}, page_id + " decision",
                optional={"conditional_source_duties", "hosting", "feature_consumer_ids"} if version == 2 else ())
        primary = _primary(source, fact)
        if any(obj["source"] != primary for obj in (row, reviewed, decided)):
            _error(page_id + " must bind its exact current declaration and SHA")
        mode, classification = row["mode"], reviewed["classification"]
        if mode not in MODES or classification not in CLASSES:
            _error(page_id + " has unsupported mode/classification")
        if mode == "hosted_surface" and version == 1:
            _capability_error("TOOL.SOURCE_SURFACE.HOSTED_UNSUPPORTED",
                page_id + ": hosted schema1 cannot prove carrier/mount relationships; use independently reviewed schema2 hosting", [page_id])
        if mode == "pending" or classification == "ambiguous_pending":
            raise SourceSurfaceError(page_id + " has pending source applicability",
                code="SCOPE.SOURCE_SURFACE.PENDING", category="scope_decision", subjects=[page_id],
                repairs=[{"action": "根据实际入口/当前产品范围确认该源职责；保留未决，不自动排除",
                          "owner": "agent_or_product_owner", "validation": "独立源审阅与精确范围决定相符"}])
        _strings(reviewed["unresolved_evidence"], page_id + " unresolved evidence")
        if reviewed["unresolved_evidence"]:
            _error(page_id + " source/dynamic/IB evidence is unresolved")
        if classification == "active_standalone" and mode != "self_surface":
            _error(page_id + " active UI cannot be exempted")
        if classification == "embedded_host" and mode not in (UI_MODES if version == 2 else {"self_surface"}):
            _error(page_id + " embedded UI cannot be exempted")
        if mode == "hosted_surface" and classification != "embedded_host":
            _error(page_id + " hosting requires a reviewed actual embedded source")
        if not _text(reviewed["reason"]) or not _text(decided["reason"]) or not isinstance(reviewed["scope_evidence"], list) or not reviewed["scope_evidence"]:
            _error(page_id + " requires concrete source scope evidence and an explicit reason")
        for ref in reviewed["scope_evidence"]:
            _source(source, ref)
        operations = {"self_surface": "retain_ui", "shared_source": "merge_shared_into_consumers",
                      "no_product_surface": "no_product_surface_in_selected_scope",
                      "hosted_surface": "retain_hosted_ui"}
        if decided["operation"] != operations[mode]:
            _error(page_id + " decision operation differs from source mode")
        duties = _unique(reviewed["duties"], "id", page_id + " source duties")
        exclusions = _unique(reviewed["excluded_source_duties"], "id", page_id + " excluded source duties")
        conditional = reviewed.get("conditional_source_duties", []) if version == 2 else []
        _unique(conditional, "id", page_id + " conditional source duties")
        if set(duties) & {d["id"] for d in conditional}:
            _error(page_id + " duplicates an active and conditional duty")
        if ((mode == "shared_source" and (not (duties or conditional) or exclusions))
                or (mode == "no_product_surface" and (duties or conditional or not exclusions))
                or (mode in UI_MODES and (exclusions or (version == 1 and duties)))):
            _error(page_id + " duties/exclusions do not match the explicit operation")
        for excluded in exclusions.values():
            _fields(excluded, {"id", "source", "reason", "acceptance", "actions"}, page_id + " excluded duty",
                    optional={"related_sources"})
            _source(source, excluded["source"])
            if not _inside(excluded["source"], primary) or not _text(excluded["reason"]):
                _error(page_id + " excluded duty must remain within the reviewed source")
            for key in ("acceptance", "actions"):
                _strings(excluded[key], page_id + " retained " + key)
            for ref in excluded.get("related_sources", []):
                _source(source, ref)
        consumers, feature_consumers = set(), set()
        for duty in duties.values():
            if version == 2 and "feature_id" in duty and "consumer_page_id" not in duty:
                from source_surface_relations import validate_feature_consumer
                if duty.get('callee', {}).get('subject_id') != page_id:
                    _error(page_id + ' Feature duty must belong to this reviewed source subject')
                validate_feature_consumer(source, relation_subjects, duty, feature_acceptance=feature_acceptance, actions=actions, build_scope=selection)
                feature_consumers.add(duty["feature_id"])
                continue
            _fields(duty, {"id", "kind", "source", "detail", "consumer_page_id", "consumer_nodes", "consumer_states",
                           "consumer_interactions", "acceptance", "actions", "consumer_proof"}, page_id + " duty",
                    optional={"related_sources"})
            _source(source, duty["source"])
            if not _inside(duty["source"], primary) or duty["kind"] not in REVIEW_KINDS or not _text(duty["detail"]):
                _error(page_id + " duty is outside its real source responsibility")
            for ref in duty.get("related_sources", []):
                _source(source, ref)
            for key in ("consumer_nodes", "consumer_states", "consumer_interactions", "acceptance", "actions"):
                _strings(duty[key], page_id + "/" + key, nonempty=key == "acceptance")
            if not (duty["consumer_nodes"] or duty["consumer_states"] or duty["consumer_interactions"]):
                _error(page_id + " requires a concrete consumer contract mapping")
            consumer = duty["consumer_page_id"]
            if consumer == page_id or consumer not in subjects or subjects[consumer]["mode"] not in UI_MODES:
                _error(page_id + " requires a distinct real UI consumer, not a shared/excluded/pending subject")
            consumers.add(consumer)
        if version == 2:
            from source_surface_relations import validate_conditional_duties
            validate_conditional_duties(source, {**row, "view_name": fact["view_name"]}, conditional,
                subjects=relation_subjects, feature_acceptance=feature_acceptance, actions=actions, build_scope=selection)
            if decided.get("conditional_source_duties", []) != conditional:
                _error(page_id + " decision must preserve every complete conditional source duty")
            _strings(decided.get("feature_consumer_ids", []), page_id + " feature consumers")
            if set(decided.get("feature_consumer_ids", [])) != feature_consumers:
                _error(page_id + " decision differs from actual Feature consumers")
            if "obligation_acceptance" in reviewed:
                expected = reviewed["obligation_acceptance"]
                _strings(expected, page_id + " obligation acceptance baseline")
                retained = {ac for d in [*duties.values(), *exclusions.values(), *conditional] for ac in d["acceptance"]}
                if set(expected) != retained:
                    _error(page_id + " lost or changed a reviewed obligation acceptance baseline")
            if mode != "hosted_surface" and ("hosting" in reviewed or "hosting" in decided):
                _error(page_id + " non-hosted source may not acquire a carrier alias")
        _strings(decided["duty_ids"], page_id + " decision duties")
        _strings(decided["consumer_page_ids"], page_id + " decision consumers")
        if (set(decided["duty_ids"]) != set(duties) or set(decided["consumer_page_ids"]) != consumers
                or decided["excluded_source_duties"] != reviewed["excluded_source_duties"]):
            _error(page_id + " explicit decision must match every reviewed duty, consumer and exclusion")
        supporting = fact.get("ui_obligations", {}).get("uikit_source", {}).get("supporting_sources", [])
        result.append({**row, "view_name": fact["view_name"], "review": reviewed, "decision": decided,
                       "supporting_paths": [ref["path"] for ref in supporting]})
    indexed = {row["page_id"]: row for row in result}
    for row in result:
        for duty in row["review"]["duties"]:
            if "feature_id" in duty and "consumer_page_id" not in duty:
                continue
            proof = duty["consumer_proof"]
            if proof.get("kind") == "inherits_chain":
                if version != 2:
                    _capability_error('TOOL.SOURCE_SURFACE.SCHEMA1_RELATION_UNSUPPORTED',
                        'schema1 inheritance-chain proof is unsupported; use an independently reviewed schema2 contract', [row['page_id']])
                from source_surface_relations import validate_transitive_proof
                relation = validate_transitive_proof(source, indexed, proof, build_scope=selection)
                if relation['subject_page_id'] != row['page_id'] or relation['consumer_page_id'] != duty['consumer_page_id']:
                    _error('transitive proof endpoints differ from the actual reviewed duty')
            else:
                _consumer_proof(source, row, indexed[duty["consumer_page_id"]], duty)
    for row in result:
        if row["mode"] != "hosted_surface":
            continue
        hosting = row["review"].get("hosting")
        if not isinstance(hosting, dict) or hosting.get("carrier_page_id") not in indexed:
            _error(row["page_id"] + " needs an exact reviewed carrier hosting contract")
        carrier = indexed[hosting["carrier_page_id"]]
        if carrier["mode"] != "self_surface" or carrier["page_id"] == row["page_id"]:
            _error(row["page_id"] + " carrier must be a distinct one-hop self_surface")
        from ios_hosted_surface import validate_hosting
        parent = _carrier_contract(root, source, facts[carrier["page_id"]], carrier, features)
        row["hosted_evidence"] = validate_hosting(root, source, row, carrier, hosting,
            row["decision"].get("hosting"), reviewer=review["reviewer"], decider=decision["decider"],
            carrier_contract=parent)
    return {"schema_version": version, "registry": registry_ref, "target_input_sha256": input_hash,
            "source_inventory": data["source_inventory"], "build_scope_sha256": build_hash,
            "review_ref": data["review_ref"], "decision_ref": data["decision_ref"], "subjects": result,
            **({"feature_specs": {f["id"]: f["spec"] for f in features}} if version == 2 else {})}


def _carrier_contract(root, source, fact, carrier, features):
    from spec_authoring import _blocks, _observations
    from ios_page_contract import BLOCK, source_inputs, validate, safe_area_states
    path = _path(root, "spec/baseline/ui/" + carrier["page_id"] + ".md")
    blocks = list(_blocks(path.read_text(encoding="utf-8"), {BLOCK}))
    if len(blocks) != 1:
        _error("hosting carrier requires exactly one current UI contract")
    data = blocks[0][3]
    inputs = source_inputs(source, fact)
    acceptance = {ac["id"] for f in features for ac in f["acceptance"]}
    if validate(data, carrier["page_id"], inputs, acceptance):
        _error("hosting carrier has unresolved native facts")
    page = {"id": carrier["page_id"], "page_contract_input": inputs,
            "observations": _observations(root, carrier["page_id"])}
    areas = safe_area_states(data, page, required=True)
    return {"contract": data, "safe_area_states": areas}


def bind_authoring(payload, registry):
    if registry is None:
        return
    if payload["schema_version"] != 2:
        _error("source surface applicability requires schema-2 authoring")
    indexed = {row["page_id"]: row for row in registry["subjects"]}
    for page in payload["pages"]:
        row = indexed[page["id"]]
        page["source_surface"] = row
        if row["mode"] == "hosted_surface":
            page["hosted_observations"] = deepcopy(row["hosted_evidence"]["hosted_observations"])
        if row["mode"] in NON_UI or row["mode"] == "hosted_surface":
            page["page_contract_input"]["source_surface"] = {
                "mode": row["mode"], "registry_sha256": registry["registry"]["sha256"]}
    payload["source_surface"] = registry


def non_ui_contract(data, inputs):
    marker = inputs.get("source_surface")
    if marker is None:
        if "source_surface" in data:
            _error("a source-only contract has no verified registry")
        return False
    if marker.get("mode") == "hosted_surface":
        if data.get("source_surface") != marker:
            _error("hosted UI contract differs from the current reviewed registry")
        return False
    if marker.get("mode") not in NON_UI or data.get("source_surface") != marker:
        _error("source-only contract differs from the current reviewed registry")
    if any(data.get(key) != [] for key in ("components", "layout", "states", "interactions")) or "safe_area" in data or "form_layout" in data:
        _error("non-UI source contract must not fabricate UI nodes/states or viewport evidence")
    return True


def validate_consumers(registry, contracts, acceptance, actions):
    """Resolve every duty against current contracts and the original action parser."""
    if registry is None:
        return
    indexed = {row["page_id"]: row for row in registry["subjects"]}
    if set(contracts) != set(indexed):
        _error("current contracts do not close every source subject")
    for row in registry["subjects"]:
        for excluded in row["review"]["excluded_source_duties"]:
            if set(excluded["acceptance"]) - acceptance:
                _error(row["page_id"] + " lost retained Feature acceptance/AC")
            for ident in excluded["actions"]:
                definition = actions["definitions"].get(ident)
                if definition is None:
                    _error(row["page_id"] + " lost a retained action definition")
                anchor = definition["source"]
                ref = {"path": anchor["path"], "lines": [anchor["line"], anchor["end_line"]], "sha256": anchor["sha256"]}
                if not any(_inside(ref, scope) for scope in [excluded["source"], *excluded.get("related_sources", [])]):
                    _error(row["page_id"] + " retained action source is outside the reviewed source scope")
        for duty in row["review"]["duties"]:
            if "feature_id" in duty and "consumer_page_id" not in duty:
                if set(duty["acceptance"]) - acceptance:
                    _error(row["page_id"] + " lost retained Feature API acceptance")
                continue  # source + Feature/action ownership already checked by load_registry
            consumer_id = duty["consumer_page_id"]
            consumer = contracts[consumer_id]["contract"]
            for ids, key in (("consumer_nodes", "components"), ("consumer_states", "states"), ("consumer_interactions", "interactions")):
                if set(duty[ids]) - {node["id"] for node in consumer[key]}:
                    _error(row["page_id"] + " names a missing actual consumer contract " + key)
            if set(duty["acceptance"]) - acceptance:
                _error(row["page_id"] + " names missing Feature acceptance")
            mapped = set(duty["consumer_interactions"])
            consumed = {ac for interaction in consumer["interactions"] if interaction["id"] in mapped
                        for ac in interaction["acceptance"]}
            uses = [use for use in actions["uses"] if use["document"] == consumer_id]
            consumed.update(ac for use in uses for ac in use["acceptance"])
            if set(duty["acceptance"]) - consumed:
                _error(row["page_id"] + " Feature AC is not consumed by its real UI contract")
            for ident in duty["actions"]:
                definition = actions["definitions"].get(ident)
                if definition is None or not any(use["action_id"] == ident and set(use["acceptance"]) & set(duty["acceptance"]) for use in uses):
                    _error(row["page_id"] + " action has no real owning definition/consumer action-use")
                action = definition["source"]
                ref = {"path": action["path"], "lines": [action["line"], action["end_line"]], "sha256": action["sha256"]}
                if not any(_inside(ref, scope) for scope in [duty["source"], *duty.get("related_sources", [])]):
                    _error(row["page_id"] + " action source is outside the reviewed duty scope")


def ui_contracts(report):
    contracts = report["page_contracts"]
    registry = report.get("source_surface")
    if registry is None:
        return contracts
    ids = {row["page_id"] for row in registry["subjects"] if row["mode"] in UI_MODES}
    return {page: contract for page, contract in contracts.items() if page in ids}


def _all_source_refs(value):
    if isinstance(value, dict):
        if {"path", "lines", "sha256"} <= set(value):
            yield value
        else:
            for item in value.values():
                yield from _all_source_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _all_source_refs(item)


def _contributions(registry, units):
    owners = {row["page_id"]: row for row in units}
    expected_ids = {row["page_id"] for row in registry["subjects"] if row["mode"] in UI_MODES}
    if len(owners) != len(units) or set(owners) != expected_ids:
        _error("delivery units must cover exactly the real UI subjects")
    if any(row.get("required") is False or row.get("presentation_role") == "headless" for row in units):
        _error("source applicability cannot use required:false or headless delivery units")
    for subject in registry['subjects']:
        if subject['mode'] == 'hosted_surface':
            unit = owners[subject['page_id']]
            if unit.get('presentation_role') != 'embedded' or unit.get('integration') != _host_integration(subject, owners):
                _error('hosted UI must retain the exact carrier output/slot and child symbol')
    contributions = {page: {"subjects": [], "migration_review": {}, "refs": []} for page in owners}
    resolved = []
    for row in registry["subjects"]:
        consumers = sorted({duty["consumer_page_id"] for duty in row["review"]["duties"] if "consumer_page_id" in duty})
        implementations = [owners[page]["unit_id"] for page in consumers] if row["mode"] == "shared_source" else (
            [owners[row["page_id"]]["unit_id"]] if row["mode"] in UI_MODES else [])
        retained = [*row["review"]["duties"], *row["review"]["excluded_source_duties"], *row["review"].get("conditional_source_duties", [])]
        resolved.append({**row, "implementation_units": implementations,
                         "retained_acceptance": sorted({ac for duty in retained for ac in duty["acceptance"]}),
                         "retained_actions": sorted({ident for duty in retained for ident in duty["actions"]}),
                         "verification_status": "source_scope_only_not_runtime_or_implementation_pass"})
        for consumer in consumers:
            group = contributions[consumer]
            duties = [duty for duty in row["review"]["duties"] if duty.get("consumer_page_id") == consumer]
            group["subjects"].append({"page_id": row["page_id"], "source": row["source"], "duties": duties,
                                      "registry": registry["registry"], "review_ref": registry["review_ref"],
                                      "decision_ref": registry["decision_ref"]})
            for duty in duties:
                migration = {"page_id": row["page_id"], "source_surface_duty": duty["id"],
                             "registry_sha256": registry["registry"]["sha256"], **duty}
                group["migration_review"].setdefault(duty["kind"], []).append(migration)
                proof = duty["consumer_proof"]
                refs = [row["source"], duty["source"], *duty.get("related_sources", [])]
                if proof.get("kind") == "inherits_chain":
                    refs.extend(_all_source_refs(proof))
                else:
                    refs.append(proof["source"])
                for ref in refs:
                    target = {"file": ref["path"], "line": ref["lines"][0], "sha256": ref["sha256"]}
                    if target not in group["refs"]:
                        group["refs"].append(target)
    return contributions, {**registry, "subjects": resolved}


def _host_integration(subject, owners):
    hosting = subject['review']['hosting']
    carrier = owners.get(hosting['carrier_page_id'], {})
    child = owners[subject['page_id']]
    output, target = carrier.get('output', {}), child.get('output', {})
    if not output.get('file') or not output.get('symbol') or not target.get('symbol'):
        _error('hosted UI needs concrete carrier and child outputs')
    return {'host_file': output['file'], 'host_builder': output.get('builder', 'build'),
        'child_symbol': target['symbol'], 'carrier_page_id': hosting['carrier_page_id'],
        'host_node_id': hosting['host_node_id'], 'slot_node_id': hosting['slot_node_id'],
        'child_index': hosting['child_index'], 'hosting_sha256': sha256(encoded(hosting)).hexdigest()}


def bind_hosted_units(report, units):
    owners = {unit['page_id']: unit for unit in units}
    for subject in report.get('source_surface', {}).get('subjects', []):
        if subject['mode'] != 'hosted_surface':
            continue
        unit = owners[subject['page_id']]
        unit['presentation_role'] = 'embedded'
        unit['presentation'] = {'source': 'reviewed_uikit_pager', 'harmony_mapping': 'embedded_builder'}
        unit['integration'] = _host_integration(subject, owners)


def bind_plan(report, units):
    registry = report.get("source_surface")
    if registry is None:
        return None
    contributions, resolution = _contributions(registry, units)
    for unit in units:
        group = contributions[unit["page_id"]]
        if not group["subjects"]:
            continue
        obligations = unit.setdefault("source_obligations", {})
        if "source_subjects" in obligations:
            _error("source_subjects is owned by the applicability projection")
        obligations["source_subjects"] = deepcopy(group["subjects"])
        review = obligations.setdefault("migration_review", {})
        for kind, rows in group["migration_review"].items():
            review.setdefault(kind, []).extend(deepcopy(rows))
        for ref in group["refs"]:
            if ref not in unit["source_refs"]:
                unit["source_refs"].append(ref)
    return resolution


def validate_plan(report, inventory, shared_actions):
    registry = report.get("source_surface")
    if registry is None:
        if "source_resolution" in inventory:
            _error("delivery source resolution has no current verified registry")
        return
    contributions, resolution = _contributions(registry, inventory["units"])
    if inventory.get("source_resolution") != resolution:
        _error("delivery source resolution differs from the exact reviewed source closure")
    for unit in inventory["units"]:
        group = contributions[unit["page_id"]]
        obligations = unit.get("source_obligations", {})
        if obligations.get("source_subjects", []) != group["subjects"]:
            _error("delivery consumer lost or changed a shared source duty")
        for kind, expected in group["migration_review"].items():
            actual = obligations.get("migration_review", {}).get(kind, [])
            actual = [row for row in actual if isinstance(row, dict) and "source_surface_duty" in row]
            if actual != expected:
                _error("delivery consumer lost the existing Execute migration_review handoff")
        if any(ref not in unit.get("source_refs", []) for ref in group["refs"]):
            _error("delivery consumer lost a required shared source/dispatch reference")
        if obligations.get("shared_actions", []) != shared_actions.get(unit["page_id"], []):
            _error("delivery shared actions differ from the current original action parser")


def validate_execute_source_resolution(root, inventory, *, return_report=False):
    """Recheck the opt-in contract at normal Execute's common inventory reader.

    This does not approve a scope or repair evidence. The existing native,
    authoring, action and Plan projections must still agree before consumption.
    """
    root = Path(root).resolve(strict=True)
    registry_path = root / REGISTRY
    has_registry = registry_path.exists() or registry_path.is_symlink()
    has_resolution = "source_resolution" in inventory
    if not has_registry and not has_resolution:
        return
    if not has_registry or not has_resolution:
        _error("Execute requires both the current registry and approved source_resolution")
    native = _json(_path(root, EVIDENCE))
    current = load_registry(root, native)
    if current is None:
        _error("Execute source applicability registry is missing")
    from spec_authoring import MANIFEST, page_actions
    from source_authoritative_handoff import conversion_check
    report = conversion_check(root, _path(root, MANIFEST))
    if report.get("source_surface") != current:
        _error("Execute source review differs from the current authoring contract")
    validate_plan(report, inventory, page_actions(root, report))
    if return_report:
        return report
