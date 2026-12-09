"""Explicit developer selection of replacement components, before leaving Spec.

This is a project-local contract, not a service client or a polling worker.
Only request/select record human-wait boundaries. Reads never grant approval.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from uuid import uuid4

STATE = "spec/.i2h/component-choices.json"
EVIDENCE = "spec/.i2h/resources-inventory.json"
CATALOG = Path(__file__).resolve().parents[1] / "references/replacement-catalog.json"
SHA = re.compile(r"[a-f0-9]{64}")
ID = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,95}")


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return sha256(encoded(value)).hexdigest()


def read(path):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate component-choice key: " + key)
            value[key] = item
        return value
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError("invalid JSON number")))


def local(root, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("component-choice evidence needs a relative path")
    path = root / relative
    if path.resolve() != path or not path.is_relative_to(root):
        raise ValueError("component-choice path escapes or aliases its project")
    return path


def reference(root):
    path = local(root, STATE)
    return {"path": STATE, "sha256": sha256(path.read_bytes()).hexdigest()}


def source_file(root, relative):
    """Source-only aliases inside the source root are common in CocoaPods."""
    if not isinstance(relative, str) or Path(relative).is_absolute() or '..' in Path(relative).parts:
        raise ValueError("replacement source needs a relative path")
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("replacement source escapes its source project")
    return path


@contextmanager
def locked(root):
    # Reuse the existing portable project's small POSIX file-lock contract.
    import fcntl
    folder = local(root, "spec/.i2h")
    folder.mkdir(parents=True, exist_ok=True)
    path = local(root, "spec/.i2h/component-choices.lock")
    with path.open("a+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def save(root, value):
    from runtime_view import atomic_json
    atomic_json(local(root, STATE), value)


def discover(source, files, *, swift_sources=None, members=None):
    """Recognize real WeatherKit imports; use selected compiler branches if supplied."""
    from ios_declaration_scope import lex_swift
    refs = []
    for row in files:
        name = row["path"]
        kind = Path(name).suffix
        if members is not None and name not in members:
            continue
        if kind not in {".swift", ".m", ".mm", ".h"}:
            continue
        # External vendor header aliases are not owned source anchors. Preserve
        # the existing inventory rather than blocking an unrelated component.
        if not (source / name).resolve().is_relative_to(source):
            continue
        path = source_file(source, name)
        raw = path.read_bytes()
        if b"WeatherKit" not in raw:
            continue
        text = swift_sources.get(name, "") if swift_sources is not None and kind == ".swift" else raw.decode("utf-8-sig", errors="replace")
        if "WeatherKit" not in text:
            continue
        if sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("replacement scan source changed: " + name)
        code = lex_swift(text).code
        patterns = [r"(?m)^\s*(?:@\w+\s+)*import\s+WeatherKit\b"] if kind == ".swift" else [
            r"(?m)@import\s+WeatherKit\b", r"(?m)^\s*#\s*import\s*<WeatherKit/"]
        # Objective-C angle-bracket headers remain in the code mask.
        for pattern in patterns:
            for match in re.finditer(pattern, code):
                anchor = match.start() + match.group().rfind("WeatherKit")
                refs.append({"path": name, "sha256": row["sha256"],
                             "line": text.count("\n", 0, anchor) + 1})
    return [{"id": "weather-service", "source_refs": refs}] if refs else []


def context(root):
    path = local(root, EVIDENCE)
    if not path.is_file():
        return None, {}, []
    try:
        inventory = read(path)
    except json.JSONDecodeError:
        if local(root, STATE).exists() or local(root, STATE).is_symlink():
            raise
        return None, {}, []
    if not isinstance(inventory, dict):
        if local(root, STATE).exists() or local(root, STATE).is_symlink():
            raise ValueError("replacement choices require an inventory object")
        return None, {}, []
    target = inventory.get("target_input_sha256")
    resources = inventory.get("resources", {})
    if not isinstance(resources, dict):
        if local(root, STATE).exists() or local(root, STATE).is_symlink():
            raise ValueError("replacement choices require structured source resources")
        return None, {}, []
    facts = resources.get("replacement_components", [])
    if not isinstance(facts, list):
        raise ValueError("replacement_components must be a list")
    # Old inventories are discovered once by the explicit scan command; do not
    # rescan an entire source tree on every status/preflight read.
    scope = resources.get("source_build_membership")
    # A new build-log path/timestamp is evidence refresh, not a provider change.
    # Keep actual target/flags/members/branch projection, plus future semantic keys.
    semantic_scope = {key: value for key, value in scope.items()
                      if key not in {"file_list", "build_log", "source_snapshot_mapping"}} if isinstance(scope, dict) else scope
    return ({"target_input_sha256": target, "build_scope_sha256": digest(semantic_scope),
             "source_project_root": inventory.get("project_root")}, inventory, facts)


def _source_refs(ctx, inventory, refs):
    if not isinstance(refs, list) or not refs:
        raise ValueError("replacement decision must have source references")
    source = Path(ctx["source_project_root"]).resolve(strict=True)
    available = {row["path"]: row["sha256"] for row in inventory.get("resources", {}).get("source_files", [])}
    selection = inventory.get("resources", {}).get("source_build_membership")
    members = set(selection.get("swift_source_files", []) + selection.get("clang_source_files", [])) if selection else None
    seen = set()
    for row in refs:
        if (not isinstance(row, dict) or set(row) != {"path", "sha256", "line"}
                or type(row["line"]) is not int or row["line"] < 1
                or available.get(row["path"]) != row["sha256"]):
            raise ValueError("invalid current replacement source reference")
        raw = source_file(source, row["path"]).read_bytes()
        if (sha256(raw).hexdigest() != row["sha256"] or row["line"] > len(raw.splitlines())
                or (members is not None and row["path"] not in members)):
            raise ValueError("replacement source changed or is not selected by the compiler")
        key = (row["path"], row["line"])
        if key in seen:
            raise ValueError("duplicate replacement source anchor")
        seen.add(key)


def proposal(ctx, inventory, item):
    fields = {"id", "component", "reason", "source_refs", "options", "recommended_option_id", "recommendation_reason"}
    if not isinstance(item, dict) or set(item) != fields or not ID.fullmatch(item.get("id", "")):
        raise ValueError("invalid replacement proposal fields or stable ID")
    for key in ("component", "reason", "recommendation_reason"):
        if not isinstance(item[key], str) or not item[key].strip():
            raise ValueError("replacement proposal is missing " + key)
    options = item["options"]
    if not isinstance(options, list) or len(options) not in (2, 3):
        raise ValueError("provide 2–3 evidenced alternatives; do not invent an option to fill the count")
    ids = set()
    keys = {"id", "name", "approach", "applicability", "conditions", "tradeoffs", "cost_and_license", "references"}
    for option in options:
        if not isinstance(option, dict) or set(option) != keys or not ID.fullmatch(option.get("id", "")) or option["id"] in ids:
            raise ValueError("replacement options need unique stable IDs and complete fields")
        if option["applicability"] not in {"supported", "conditional"}:
            raise ValueError("unavailable options cannot be offered as executable alternatives")
        if any(not isinstance(option[k], str) or not option[k].strip() for k in keys - {"references"}):
            raise ValueError("describe approach, conditions, tradeoffs and cost/license for every option")
        if (not isinstance(option["references"], list) or not option["references"]
                or any(not isinstance(url, str) or not re.match(r"https://[^/\s]+(?:/|$)", url) for url in option["references"])):
            raise ValueError("replacement alternatives require official/equivalence references")
        ids.add(option["id"])
    if item["recommended_option_id"] not in ids:
        raise ValueError("recommendation must identify one offered option; it is not approval")
    _source_refs(ctx, inventory, item["source_refs"])
    return {**deepcopy(item), "candidate_sha256": digest({"context": ctx, "proposal": item})}


def load(root):
    path = local(root, STATE)
    if not path.exists():
        return None
    data = read(path)
    if (not isinstance(data, dict) or set(data) != {"schema_version", "project_root", "context", "decisions", "waits", "history"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or data["project_root"] != str(root) or not isinstance(data["decisions"], list)
            or not isinstance(data["waits"], list) or not isinstance(data["history"], list)):
        raise ValueError("invalid component-choice state")
    seen = set()
    for row in data["decisions"]:
        if not isinstance(row, dict) or set(row) - {"proposal", "confirmation", "requested", "request_id"} or "proposal" not in row:
            raise ValueError("invalid component decision state")
        p = row["proposal"]
        if not isinstance(p, dict) or p.get("id") in seen:
            raise ValueError("duplicate component decision")
        seen.add(p.get("id"))
    waits = _wait_intervals(data)
    records = [*data["decisions"], *data["history"]]
    for wait in waits:
        rows = [row for row in records if row.get("proposal", {}).get("id") == wait["decision_id"]
                and row["proposal"].get("candidate_sha256") == wait["candidate_sha256"]
                and row.get("request_id") == wait["request_id"]]
        if len(rows) != 1 or rows[0].get("requested") is not True:
            raise ValueError("wait has no exact developer-choice request")
        if (wait["ended_at_ns"] is None and "confirmation" in rows[0]) or (
                "confirmation" in rows[0] and wait["ended_at_ns"] != rows[0]["confirmation"].get("confirmed_at_ns")):
            raise ValueError("wait does not match its actual confirmation")
    for row in data["decisions"]:
        matching = [w for w in waits if (w["decision_id"], w["candidate_sha256"], w["request_id"]) ==
                    (row["proposal"]["id"], row["proposal"].get("candidate_sha256"), row.get("request_id"))]
        if (row.get("requested") is True and len(matching) != 1) or (row.get("requested") is not True and matching):
            raise ValueError("choice request must have exactly one waiting interval")
    return data


def check(root, *, require_complete=False):
    root = Path(root).resolve(strict=True)
    ctx, inventory, facts = context(root)
    data = load(root)
    required = {row["id"] for row in facts}
    if data is None:
        result = {"complete": not required, "status": "draft_required" if required else "not_required",
                  "pending": sorted(required), "selections": []}
    else:
        if ctx != data["context"]:
            raise ValueError("replacement source/build context changed; explicitly refresh and reconfirm choices")
        if not isinstance(ctx.get("target_input_sha256"), str) or not SHA.fullmatch(ctx["target_input_sha256"]):
            raise ValueError("replacement choices need an exact source input identity")
        present, pending, selected, waiting = set(), [], [], False
        for row in data["decisions"]:
            p = row["proposal"]
            raw = {k: v for k, v in p.items() if k != "candidate_sha256"}
            if encoded(proposal(ctx, inventory, raw)) != encoded(p):
                raise ValueError("replacement proposal or candidate digest changed")
            present.add(p["id"])
            confirmation = row.get("confirmation")
            if confirmation is None:
                pending.append(p["id"])
                waiting |= row.get("requested") is True
            else:
                keys = {"candidate_sha256", "option_id", "approval_source", "conditions_accepted", "confirmed_at_ns", "request_id"}
                if (not isinstance(confirmation, dict) or set(confirmation) != keys
                        or confirmation["candidate_sha256"] != p["candidate_sha256"]
                        or confirmation["request_id"] != row.get("request_id")
                        or not isinstance(confirmation["approval_source"], str)
                        or not confirmation["approval_source"].startswith("explicit-user:")
                        or not confirmation["approval_source"].removeprefix("explicit-user:").strip()
                        or confirmation["conditions_accepted"] is not True
                        or type(confirmation["confirmed_at_ns"]) is not int):
                    raise ValueError("replacement component needs an exact explicit developer confirmation")
                matches = [option for option in p["options"] if option["id"] == confirmation["option_id"]]
                if len(matches) != 1 or row.get("requested") is not True:
                    raise ValueError("confirmation is not for an offered, requested option")
                selected.append({"decision_id": p["id"], "component": p["component"],
                                 "source_refs": p["source_refs"], "candidate_sha256": p["candidate_sha256"],
                                 "selected_option": matches[0], "confirmation": confirmation})
        for fact in facts:
            rows = [row["proposal"] for row in data["decisions"] if row["proposal"]["id"] == fact["id"]]
            if rows and encoded(rows[0]["source_refs"]) != encoded(fact["source_refs"]):
                raise ValueError("replacement decision does not cover every discovered source anchor")
        pending = sorted(set(pending) | (required - present))
        result = {"complete": not pending, "status": "awaiting_developer" if waiting else "draft_required" if pending else "selected",
                  "pending": pending, "selections": selected, "reference": reference(root)}
        if pending:
            result["pending_options"] = [row["proposal"] for row in data["decisions"] if row["proposal"]["id"] in pending]
    if require_complete and not result["complete"]:
        raise ValueError("replacement_component_selection_required: " + ", ".join(result["pending"]))
    return result


def scan(root, supplied=None):
    root = Path(root).resolve(strict=True)
    with locked(root):
        ctx, inventory, facts = context(root)
        if ctx is None or not isinstance(ctx["target_input_sha256"], str) or not SHA.fullmatch(ctx["target_input_sha256"]):
            raise ValueError("scan current iOS evidence before proposing replacements")
        data = load(root) or {"schema_version": 1, "project_root": str(root), "context": ctx,
                              "decisions": [], "waits": [], "history": []}
        if data["context"] != ctx:
            raise ValueError("source/build changed; use a new explicit proposal after reviewing existing decisions")
        catalogue = read(CATALOG)
        additions = []
        for fact in facts:
            if not any(row["proposal"]["id"] == fact["id"] for row in data["decisions"]):
                if fact["id"] not in catalogue:
                    raise ValueError("no verified alternatives: supply a researched 2–3-option proposal")
                additions.append({"id": fact["id"], **catalogue[fact["id"]], "source_refs": fact["source_refs"]})
        if supplied is not None:
            additions.append(supplied)
        for item in additions:
            current = proposal(ctx, inventory, item)
            old = next((row for row in data["decisions"] if row["proposal"]["id"] == current["id"]), None)
            if old:
                if encoded(old["proposal"]) != encoded(current):
                    raise ValueError("existing proposal changed; retain it and explicitly invalidate its approval first")
            else:
                data["decisions"].append({"proposal": current})
        if data["decisions"]:
            save(root, data)
        return {**check(root), "decisions": data["decisions"]}


def revise(root, supplied, previous_sha256):
    """Invalidate explicitly, preserve the old bytes, then request a new choice."""
    root = Path(root).resolve(strict=True)
    with locked(root):
        data = load(root)
        if data is None or reference(root)["sha256"] != previous_sha256:
            raise ValueError("revision must name the exact existing choice-state digest")
        ctx, inventory, facts = context(root)
        items = supplied if isinstance(supplied, list) else [supplied]
        replacement = [proposal(ctx, inventory, item) for item in items]
        ids = [item["id"] for item in replacement]
        required = {row["proposal"]["id"] for row in data["decisions"]} | {row["id"] for row in facts}
        if len(ids) != len(set(ids)) or set(ids) != required:
            raise ValueError("revision must retain every identified replacement decision")
        for fact in facts:
            item = next(p for p in replacement if p["id"] == fact["id"])
            if encoded(item["source_refs"]) != encoded(fact["source_refs"]):
                raise ValueError("revision must cover every discovered source anchor")
        old_raw = local(root, STATE).read_bytes()
        archive = local(root, "spec/.i2h/component-choice-history/" + previous_sha256 + ".json")
        archive.parent.mkdir(parents=True, exist_ok=True)
        if archive.exists() and archive.read_bytes() != old_raw:
            raise ValueError("prior choice-state archive changed")
        archive.write_bytes(old_raw)
        # Only changed/context-invalidated proposals need a new confirmation.
        new_rows = []
        changed_requests = set()
        for p in replacement:
            old = next((row for row in data["decisions"] if row["proposal"]["id"] == p["id"]), None)
            if old and encoded(old["proposal"]) == encoded(p):
                new_rows.append(old)
            else:
                if old:
                    data["history"].append(old)
                    changed_requests.add(old.get("request_id"))
                new_rows.append({"proposal": p})
        now = time.time_ns()
        for wait in data["waits"]:
            if wait["ended_at_ns"] is None and wait["request_id"] in changed_requests:
                if now < wait["started_at_ns"]:
                    raise ValueError("developer-wait clock moved backwards")
                wait["ended_at_ns"] = now
        data.update(context=ctx, decisions=new_rows)
        save(root, data)
        return {**check(root), "decisions": new_rows}


def request(root):
    root = Path(root).resolve(strict=True)
    with locked(root):
        checked = check(root)
        data = load(root)
        if data is None or not data["decisions"]:
            raise ValueError("prepare and show 2–3 alternatives before requesting a choice")
        now = time.time_ns()
        changed = False
        for row in data["decisions"]:
            if "confirmation" not in row and row.get("requested") is not True:
                row["requested"] = True
                row["request_id"] = uuid4().hex
                data["waits"].append({"decision_id": row["proposal"]["id"],
                                      "candidate_sha256": row["proposal"]["candidate_sha256"],
                                      "request_id": row["request_id"],
                                      "started_at_ns": now, "ended_at_ns": None})
                changed = True
        if changed:
            save(root, data)
        return {**check(root), "decisions": data["decisions"]}


def select(root, decision, option, candidate_sha256, approval_source, *, conditions_accepted=False,
           existing_authorization=False):
    root = Path(root).resolve(strict=True)
    with locked(root):
        check(root)
        data = load(root)
        rows = [row for row in (data or {}).get("decisions", []) if row["proposal"]["id"] == decision]
        if len(rows) != 1:
            raise ValueError("unknown replacement decision")
        row = rows[0]
        p = row["proposal"]
        if (p["candidate_sha256"] != candidate_sha256
                or (row.get("requested") is not True and existing_authorization is not True)
                or option not in {item["id"] for item in p["options"]}
                or not isinstance(approval_source, str) or not approval_source.startswith("explicit-user:")
                or not approval_source.removeprefix("explicit-user:").strip() or conditions_accepted is not True):
            raise ValueError("selection requires the exact offered candidate, explicit developer confirmation and accepted conditions")
        old = row.get("confirmation")
        if old:
            if (old["candidate_sha256"], old["option_id"], old["approval_source"]) != (candidate_sha256, option, approval_source):
                raise ValueError("a confirmed choice cannot be silently changed; review a revised proposal")
            return check(root)
        now = time.time_ns()
        if row.get("requested") is not True:
            # The developer already selected this scoped option. There is no
            # new human waiting period and no reason to stop the Spec worker.
            row.update(requested=True, request_id=uuid4().hex)
            data["waits"].append({"decision_id": decision, "candidate_sha256": candidate_sha256,
                                  "request_id": row["request_id"], "started_at_ns": now, "ended_at_ns": None})
        waits = [w for w in data["waits"] if w["request_id"] == row.get("request_id") and w["ended_at_ns"] is None]
        if len(waits) != 1 or now < waits[0]["started_at_ns"]:
            raise ValueError("invalid or discontinuous developer wait clock")
        waits[0]["ended_at_ns"] = now
        row["confirmation"] = {"candidate_sha256": candidate_sha256, "option_id": option,
                               "approval_source": approval_source, "conditions_accepted": True,
                               "confirmed_at_ns": now, "request_id": row["request_id"]}
        save(root, data)
        return check(root)


def bind(root, inventory):
    checked = check(root, require_complete=True)
    if checked["selections"]:
        inventory["component_choices"] = checked["reference"]
    return inventory


def validate_binding(root, inventory):
    checked = check(root, require_complete=True)
    expected = checked.get("reference") if checked["selections"] else None
    if inventory.get("component_choices") != expected:
        raise ValueError("Plan/Execute lost or changed the developer's component selection")
    return checked


def _wait_intervals(data):
    intervals = []
    for wait in data["waits"]:
        if (not isinstance(wait, dict) or set(wait) != {"decision_id", "candidate_sha256", "request_id", "started_at_ns", "ended_at_ns"}
                or not isinstance(wait["request_id"], str) or not re.fullmatch(r"[a-f0-9]{32}", wait["request_id"])
                or not isinstance(wait["candidate_sha256"], str) or not SHA.fullmatch(wait["candidate_sha256"])
                or type(wait["started_at_ns"]) is not int or wait["started_at_ns"] <= 0
                or (wait["ended_at_ns"] is not None and (type(wait["ended_at_ns"]) is not int or wait["ended_at_ns"] < wait["started_at_ns"]))):
            raise ValueError("invalid developer waiting interval")
        intervals.append(wait)
    return intervals


def wait_summary(root, start_ns, end_ns):
    """Clip to this run's UTC span and union overlaps; never mutate a receipt."""
    if type(start_ns) is not int or type(end_ns) is not int or end_ns < start_ns:
        raise ValueError("invalid conversion accounting window")
    root = Path(root).resolve(strict=True)
    data = load(root)
    spans = []
    for row in _wait_intervals(data) if data else []:
        left = max(start_ns, row["started_at_ns"])
        right = min(end_ns, row["ended_at_ns"] if row["ended_at_ns"] is not None else end_ns)
        if right > left:
            spans.append((left, right))
    merged = []
    for left, right in sorted(spans):
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    waiting = sum(right - left for left, right in merged)
    return {"developer_wait_seconds": round(waiting / 1e9, 3),
            "conversion_seconds": round((end_ns - start_ns - waiting) / 1e9, 3),
            "raw_wall_seconds": round((end_ns - start_ns) / 1e9, 3),
            "wait_evidence": reference(root) if data else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("scan", "propose", "revise", "request", "select", "status"))
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--proposal", type=Path)
    parser.add_argument("--decision")
    parser.add_argument("--option")
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--previous-sha256")
    parser.add_argument("--approval-source")
    parser.add_argument("--accept-conditions", action="store_true")
    parser.add_argument("--existing-authorization", action="store_true",
                        help="bind an existing explicit developer choice without a new wait or question")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            value = check(args.project_root)
            data = load(args.project_root.resolve())
            value["decisions"] = data["decisions"] if data else []
        elif args.command == "scan":
            value = scan(args.project_root)
        elif args.command == "propose":
            if args.proposal is None:
                raise ValueError("--proposal is required")
            value = scan(args.project_root, read(args.proposal))
        elif args.command == "revise":
            if args.proposal is None:
                raise ValueError("--proposal is required")
            value = revise(args.project_root, read(args.proposal), args.previous_sha256)
        elif args.command == "request":
            value = request(args.project_root)
        else:
            value = select(args.project_root, args.decision, args.option, args.candidate_sha256,
                           args.approval_source, conditions_accepted=args.accept_conditions,
                           existing_authorization=args.existing_authorization)
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["complete"] else 1
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, "Component selection BLOCKED: " + str(error) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
