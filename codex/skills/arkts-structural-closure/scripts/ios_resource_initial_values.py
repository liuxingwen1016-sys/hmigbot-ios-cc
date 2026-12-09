"""Replay owner-approved business initial values against the original FV audit."""

from hashlib import sha256
import json
from pathlib import Path
import re


APPROVAL = "spec/baseline/plans/resource-initial-values.json"
_RESOURCE = re.compile(r"(.+/src/main)/resources/([A-Za-z0-9_-]+)/element/string\.json")
_ENTRY = re.compile(r"\{\s*\"(?:name|value)\"\s*:\s*\"(?:[^\\\"]|\\.)*\"\s*,\s*"
                    r"\"(?:name|value)\"\s*:\s*\"(?:[^\\\"]|\\.)*\"\s*\}")
_VALUE = re.compile(r'(?<!\w)"value"\s*:\s*"XXX"')


def _bound_file(root, ref, extension=None):
    if not isinstance(ref, str):
        raise ValueError("resource proof file must be relative")
    path = root / ref
    if (path == root or Path(ref).is_absolute() or Path(ref).as_posix() != ref
            or path.resolve() != path or not path.is_relative_to(root)
            or (extension is not None and path.suffix != extension)):
        raise ValueError(f"invalid resource proof path: {ref}")
    return path


def _lines(root, ref, extension):
    path = _bound_file(root, ref["file"], extension)
    data = path.read_bytes()
    if sha256(data).hexdigest() != ref["sha256"] or type(ref["line"]) is not int or ref["line"] < 1:
        raise ValueError(f"stale resource proof: {ref['file']}")
    return data.decode("utf-8-sig"), ref["line"]


def _approved_values(root, source, binding, report):
    from source_index import SwiftSource
    from sweep_resources import resource_reference_offsets

    contents = _bound_file(root, APPROVAL).read_bytes()
    if sha256(contents).hexdigest() != binding["sha256"]:
        raise ValueError("business initial value approval changed")
    approval = json.loads(contents)
    if (approval.get("schema_version") != 1 or approval.get("confirmation_ref") != binding["confirmation_ref"]
            or approval.get("status") != "approved" or not isinstance(approval.get("values"), list)):
        raise ValueError("business initial values must be approved under the current Plan")
    findings = report["findings"]
    proofs = []
    seen = set()
    for row in approval["values"]:
        target, key, value = (row[name] for name in ("target_file", "key", "value"))
        file = _bound_file(root, target)
        parts = _RESOURCE.fullmatch(target)
        if (not parts or row.get("locale") != parts[2] or not re.fullmatch(r"[A-Za-z0-9_]+", key)
                or value != "XXX" or (target, key) in seen):
            raise ValueError(f"unrecognized or duplicate business initial value: {target}:{key}")
        seen.add((target, key))
        if not all(isinstance(row.get(field), str) and row[field].strip()
                   for field in ("approved_by", "approved_at", "reason")):
            raise ValueError(f"missing approval identity, time or reason: {key}")
        origin, line = _lines(source, row["source_ref"], ".swift")
        origin_lines = SwiftSource(origin).lex.uncommented.splitlines()
        symbol = row.get("source_symbol", "")
        if (not re.fullmatch(r"[A-Za-z_]\w*", symbol) or len(origin_lines) < line
                or not re.fullmatch(rf'\s*(?:(?:private|internal|public|static)\s+)*(?:let|var)\s+{symbol}\s*'
                                    r'(?::\s*String\s*)?=\s*"XXX"\s*;?\s*', origin_lines[line - 1])):
            raise ValueError(f"source does not declare the claimed business initial value: {key}")
        consumer, consumer_line = _lines(root, row["consumer_ref"], ".ets")
        if (not row["consumer_ref"]["file"].startswith(parts[1] + "/ets/")
                or not any(kind == "string" and name == key and consumer.count("\n", 0, offset) + 1 == consumer_line
                           for offset, kind, name in resource_reference_offsets(consumer))):
            raise ValueError(f"business initial value has no bound consumer: {key}")

        locales = (root / parts[1] / "resources").glob("*/element/string.json")
        for table in locales:
            if table.resolve() != table:
                raise ValueError(f"resource locale is redirected: {table.name}")
            entries = [entry.get("value") for entry in json.loads(table.read_bytes())["string"]
                       if entry.get("name") == key]
            if entries != [value]:
                raise ValueError(f"business initial value is inconsistent in {table.parent.parent.name}: {key}")
        text = file.read_text(encoding="utf-8-sig")
        offsets = [match.start() + marker.start() for match in _ENTRY.finditer(text)
                   if json.loads(match[0]) == {"name": key, "value": value}
                   if (marker := _VALUE.search(match[0]))]
        if len(offsets) != 1:
            raise ValueError(f"target resource row is absent or ambiguous: {key}")
        target_line = text.count("\n", 0, offsets[0]) + 1
        if text.splitlines()[target_line - 1].count('"XXX"') != 1:
            raise ValueError(f"target native finding is ambiguous on line {target_line}: {key}")
        native_excerpt = text.splitlines()[target_line - 1].strip()
        matches = [finding for finding in findings if finding.get("file") == target and finding.get("line") == target_line
                   and finding.get("level") == "L5" and finding.get("subtype") == "resource-pending-unregistered"
                   and finding.get("severity_at_scope") == "FAIL"
                   and finding.get("match") in {native_excerpt, _VALUE.search(native_excerpt)[0]}]
        if len(matches) == 1:
            proofs.append({"file": target, "line": target_line, "key": key, "locale": parts[2],
                           "approval_sha256": binding["sha256"], "target_sha256": sha256(file.read_bytes()).hexdigest()})
    return proofs


def resource_dispositions(root, source, binding, report):
    if not binding:
        return []
    return _approved_values(root, source, binding, report)
