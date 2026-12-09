"""Index source-backed UIKit classes and Interface Builder objects in Objective-C projects."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import plistlib
import re
from xml.etree.ElementTree import TreeBuilder
from xml.parsers import expat


SOURCE_SUFFIXES = {".h", ".m", ".mm"}
IB_SUFFIXES = {".storyboard", ".xib"}
IGNORED = {".git", ".i2h", ".migbot", "spec", "build", "DerivedData", "Tests", "Pods", "Carthage"}
UIKIT_ROOTS = {
    "UIViewController", "UITableViewController", "UICollectionViewController", "UIPageViewController",
    "UISplitViewController", "UINavigationController", "UITabBarController", "UIHostingController",
}
UIKIT_VIEWS = {"UIView", "UIControl", "UIStackView", "UIScrollView", "UITableViewCell", "UICollectionViewCell"}
CONTROLS = {
    "UIPageControl", "UISplitViewController", "UIPageViewController", "UITableView", "UICollectionView",
    "UIScrollView", "UIStackView", "UITabBar", "UINavigationBar", "UIButton", "UILabel", "UITextField",
    "UITextView", "UIImageView", "UISwitch", "UISlider", "UIStepper", "UIDatePicker", "UIPickerView",
    "UISegmentedControl", "UISearchBar", "UISearchController", "UIActivityIndicatorView", "UIProgressView",
    "UIActivityViewController", "UIEditMenuInteraction", "UIContextMenuInteraction", "UIAlertController",
}
IB_CONTROLS = {name[2:3].lower() + name[3:]: name for name in CONTROLS if name.startswith("UI")}
BLOCK = re.compile(
    r"@(interface|implementation|protocol)\s+([A-Za-z_]\w*)"
    r"(?:\s*\(([^)\n]*)\))?(?:\s*:\s*([A-Za-z_]\w*))?"
)
BLOCK_END = re.compile(r"@end\b")
TRIVIA = re.compile(
    r"(?P<comment>/\*[\s\S]*?(?:\*/|\Z)|//(?:\\\r?\n|[^\r\n])*)|"
    r'(?P<literal>(?:u8|[uUL])?R"(?P<tag>[^\s()\\]{0,16})\([\s\S]*?\)(?P=tag)"|'
    r'''"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*')'''
)
CONDITION = re.compile(r"^[ \t]*#\s*(if|ifdef|ifndef|elif|else|endif)\b([^\n]*)", re.M)
IMPORT_DIRECTIVE = re.compile(r"^[ \t]*#\s*(?:import|include)\b", re.M)
LOCAL_IMPORT = re.compile(r'^[ \t]*#\s*(?:import|include)\s*"([^"\n]+)"', re.M)
UIKIT_IMPORT = re.compile(r"^[ \t]*(?:#\s*(?:import|include)\s*<UIKit/[^>]+>|@import\s+UIKit(?:\.\w+)*\s*;)", re.M)
PROPERTY = re.compile(r"@property\s*(?:\(([^)]*)\)\s*)?([^;]+?)\b([A-Za-z_]\w*)\s*;")
METHOD = re.compile(r"^[ \t]*[-+]\s*\([^\n)]+\)\s*(\w+)\s*([^;{}]*)\{", re.M)
STYLE_RECIPES = {
    "UIPageControl": ("uikit_page_control", ["Swiper", "Button"]),
    "UISplitViewController": ("uikit_split_navigation", ["Navigation", "NavDestination"]),
    "UITabBar": ("tab_view", ["Tabs"]),
    "UITableView": ("native_list", ["List"]),
    "UICollectionView": ("native_list", ["Grid"]),
    "UIScrollView": ("native_scroll", ["Scroll"]),
    "UINavigationBar": ("native_navigation", ["Navigation"]),
    "UITextField": ("native_text_entry", ["TextInput"]),
    "UITextView": ("native_text_entry", ["TextArea", "RichEditor"]),
    "UISegmentedControl": ("segmented_control", ["Button"]),
    "UISwitch": ("toggle", ["Toggle"]),
    "UISlider": ("slider", ["Slider"]),
    "UIStepper": ("uikit_stepper", ["Counter", "Button"]),
    "UIDatePicker": ("native_date_picker", ["DatePicker", "TimePicker"]),
    "UISearchController": ("search_presentation", ["Search"]),
    "UISearchBar": ("search_presentation", ["Search"]),
    "UIActivityIndicatorView": ("native_progress", ["LoadingProgress"]),
    "UIProgressView": ("native_progress", ["Progress"]),
    "UIActivityViewController": ("uikit_activity_view", ["systemShare.ShareController"]),
    "UIEditMenuInteraction": ("uikit_edit_menu", ["editMenuOptions"]),
    "UIContextMenuInteraction": ("context_menu", ["bindContextMenu"]),
    "UIAlertController": ("native_alert", ["AlertDialog", "bindPopup"]),
}


def input_paths(root: Path) -> list[Path]:
    paths = [
        path for suffix in (*SOURCE_SUFFIXES, *IB_SUFFIXES)
        for path in root.rglob(f"*{suffix}")
        if not IGNORED.intersection(path.relative_to(root).parts)
        and not path.stem.endswith("Tests") and path.is_file()
        and path.resolve().is_relative_to(root)
    ]
    if any(path.suffix == ".storyboard" for path in paths):
        paths.extend(path for path in root.rglob("Info.plist")
                     if path.is_file() and path.resolve().is_relative_to(root)
                     and not IGNORED.intersection(path.relative_to(root).parts))
    return sorted(paths)


def _blank(text: str) -> str:
    return re.sub(r"[^\r\n]", " ", text)


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _preprocess(text: str) -> tuple[str, str, list[int]]:
    """Keep active known branches. Leave compiler-dependent branches pending."""
    comments_stripped = TRIVIA.sub(lambda m: _blank(m[0]) if m["comment"] else m[0], text)
    code = TRIVIA.sub(lambda m: _blank(m[0]), text)
    branches = []
    active = True
    cursor = 0
    char_spans = []
    unknown = []
    for token in CONDITION.finditer(code):
        if not active:
            char_spans.append((cursor, token.start()))
        cursor = token.end()
        char_spans.append(token.span())
        kind, expression = token[1], token[2].strip()
        checked = {"0": False, "1": True, "__OBJC__": True}.get(expression) if kind in {"if", "elif"} else None
        if kind in {"ifdef", "ifndef"} and expression == "__OBJC__":
            checked = kind == "ifdef"
        if kind == "ifndef" and re.fullmatch(r"\w+", expression):
            if re.match(rf"\s*#\s*define\s+{re.escape(expression)}\b", code[token.end():]):
                checked = True
        if kind in {"if", "ifdef", "ifndef"}:
            branches.append((active, checked))
            if active and checked is None:
                unknown.append(_line(code, token.start()))
            active = active and checked is True
        elif branches:
            parent, taken = branches[-1]
            if kind == "endif":
                branches.pop()
                active = parent
            elif kind == "else":
                active = parent and taken is False
                branches[-1] = (parent, True)
            else:
                if parent and taken is False and checked is None:
                    unknown.append(_line(code, token.start()))
                active = parent and taken is False and checked is True
                branches[-1] = (parent, taken if taken is not False else checked)
    if not active:
        char_spans.append((cursor, len(code)))
    def mask(value):
        parts, end = [], 0
        for a, b in char_spans:
            parts.extend((value[end:a], _blank(value[a:b])))
            end = b
        return "".join((*parts, value[end:]))
    return mask(code), mask(comments_stripped), unknown


def _anchor(root: Path, path: Path, digest: str, first: int, last: int) -> dict:
    return {"path": path.relative_to(root).as_posix(), "sha256": digest, "lines": [first, last]}


def _read_source(root: Path, path: Path) -> dict | None:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    code, imports, unknown = _preprocess(text)
    checksum = sha256(raw).hexdigest()
    blocks = []
    # Protocol forward declarations such as @protocol Delegate; have no body.
    openers = [item for item in BLOCK.finditer(code) if not re.match(r"\s*[,;]", code[item.end():])]
    for i, declaration in enumerate(openers):
        end = BLOCK_END.search(code, declaration.end(), openers[i+1].start() if i+1 < len(openers) else len(code))
        if end is None:
            continue
        offset = declaration.end()
        anchor = _anchor(root, path, checksum, _line(code, declaration.start()), _line(code, end.end()))
        blocks.append({"kind": declaration[1], "name": declaration[2], "category": declaration[3],
                       "base": declaration[4], "anchor": anchor, "body": code[offset:end.start()],
                       "body_line": _line(code, offset)})
    headers = [match[1] for directive in IMPORT_DIRECTIVE.finditer(code)
               if (match := LOCAL_IMPORT.match(imports, directive.start())) is not None]
    return {"blocks": blocks, "imports": headers, "uikit": bool(UIKIT_IMPORT.search(code)),
            "sha256": checksum, "normalized_sha256": sha256(raw.decode("utf-8").replace("\r\n", "\n").replace(
                "\r", "\n").encode()).hexdigest(), "conditions": unknown}


def _import_scope(path: Path, files: dict[Path, dict], root: Path, by_name: dict) -> set[Path]:
    visited, pending = set(), [path]
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        for name in files[current]["imports"]:
            direct = (current.parent / name).resolve(), (root / name).resolve()
            selected = next((candidate for candidate in direct if candidate in files), None)
            if selected is None:
                candidates = [p for p in by_name[Path(name).name] if p.as_posix().endswith("/" + name)]
                selected = candidates[0] if len(candidates) == 1 else None
            if selected is not None:
                pending.append(selected)
    return visited


def _lineage(name: str, interfaces: dict[str, list[dict]], uikit: bool) -> tuple[list[dict], str | None]:
    chain, seen = [], set()
    while name and name not in seen:
        seen.add(name)
        rows = interfaces.get(name, [])
        if len(rows) == 1:
            chain.append(rows[0])
            name = rows[0]["base"]
        elif uikit and not rows and name in UIKIT_ROOTS | UIKIT_VIEWS:
            return chain, name
        else:
            break
    return chain, None


def _read_interface_builder(root: Path, path: Path) -> list[dict]:
    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    parser = expat.ParserCreate()
    tree = TreeBuilder()
    starts, ends = {}, {}
    def start(tag, attrs):
        starts[tree.start(tag, attrs)] = parser.CurrentLineNumber
    def end(tag):
        ends[tree.end(tag)] = parser.CurrentLineNumber
    def refuse_doctype(*_):
        raise ValueError("DTD is outside Interface Builder evidence")
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = tree.data
    parser.StartDoctypeDeclHandler = refuse_doctype
    try:
        parser.Parse(raw, True)
        document = tree.close()
    except (expat.ExpatError, ValueError):
        return []
    if document.tag != "document":
        return []
    rows = []
    initial = document.get("initialViewController")
    identifiers = [element.get("id") for element in document.iter() if element.get("id")]
    unique_ids = len(identifiers) == len(set(identifiers))
    for scene in document.findall("./scenes/scene"):
        controllers = [obj for obj in scene.findall("./objects/*")
                       if obj.tag.endswith("Controller") or obj.tag == "viewController"]
        for owner in controllers:
            plain_entry = (unique_ids and len(controllers) == 1 and owner.tag == "viewController"
                           and initial is not None and owner.get("id") == initial
                           and owner.find("./view") is not None)
            rows.append((owner, owner, scene.get("sceneID"), plain_entry))
    if path.suffix == ".xib":
        objects = document.findall("./objects/*")
        by_id = {obj.get("id"): obj for obj in objects if obj.get("id")}
        for owner in objects:
            if owner.get("placeholderIdentifier") != "IBFilesOwner":
                continue
            outlet = owner.find("./connections/outlet[@property='view']")
            if outlet is not None and (view := by_id.get(outlet.get("destination"))) is not None:
                if not view.get("customClass") or view.get("customClass") == owner.get("customClass"):
                    rows.append((owner, view, None, False))
    if path.suffix == ".xib" and not rows:
        # Unbound visual roots are visible for source review without inferring a controller.
        rows.extend((view, view, None, False) for view in document.findall("./objects/*")
                    if view.tag != "placeholder" and view.get("id"))
    result = []
    for owner, view, scene_id, plain_entry in rows:
        formats, connections, constraints, owned_ids = [], [], [], set()
        todo = [view]
        owned_nodes = [owner] if owner is not view else []
        while todo:
            node = todo.pop()
            if node is not view and node.tag.endswith("Controller"):
                continue
            owned_nodes.append(node)
            if identifier := node.get("id"):
                owned_ids.add(identifier)
                if native := IB_CONTROLS.get(node.tag):
                    formats.append({"type": native, "id": identifier, "line": starts[node]})
            if node.tag == "constraint":
                constraints.append({"attributes": dict(node.attrib), "line": starts[node]})
            todo.extend(reversed(list(node)))
        if owner.get("id"):
            owned_ids.add(owner.get("id"))
        for element in owned_nodes:
            for conn in element.findall("./connections/*"):
                if conn.tag in {"outlet", "action", "segue"}:
                    connections.append({**conn.attrib, **({"segue_style": conn.get("kind")} if conn.tag == "segue" else {}),
                                        "kind": conn.tag, "line": starts[conn],
                                        "destination_in_owner": conn.get("destination") in owned_ids})
        result.append({
            "class": owner.get("customClass") if path.suffix == ".storyboard" or owner is not view else None,
            "kind": path.suffix[1:], "scene_id": scene_id, "plain_initial_entry": plain_entry,
            "scene_object_id": owner.get("id"),
            "anchors": [_anchor(root, path, digest, starts[obj], ends[obj])
                        for obj in ((view,) if owner is view else (owner, view))],
            "controls": formats, "connections": connections, "layout_constraints": constraints,
        })
    return result


def _main_storyboard(root: Path, paths: list[Path]) -> tuple[Path, dict] | None:
    """Resolve an explicit single-app plist entry with no conflicting scene entry."""
    declared = []
    for info in (path for path in paths if path.name == "Info.plist"):
        raw = info.read_bytes()
        try:
            meta = plistlib.loads(raw)
        except (ValueError, plistlib.InvalidFileException, expat.ExpatError):
            continue
        if not isinstance(meta, dict) or not isinstance(name := meta.get("UIMainStoryboardFile"), str):
            continue
        declared.append((info, raw, name, meta))
    if len(declared) != 1:
        return None
    info, raw, name, meta = declared[0]
    if (not re.fullmatch(r"[\w -]+", name) or "UIApplicationSceneManifest" in meta
            or any(key.startswith("UIMainStoryboardFile~") for key in meta)):
        return None
    candidates = [path for path in paths if path.name == f"{name}.storyboard" and path.is_relative_to(info.parent)]
    if len(candidates) == 1:
        return candidates[0], _anchor(root, info, sha256(raw).hexdigest(), 1, 1)
    return None


def _owner_facts(block: dict, own_interfaces: list[dict], ib: list[dict], base: str, checkout: dict, shadowed: set) -> dict:
    code, start, anchor = block["body"], block["body_line"], block["anchor"]
    methods = [{"selector": match[1] + (":" if match[2].lstrip().startswith(":") else "") +
                 "".join(re.findall(r"\b(\w+\s*:)", match[2])).replace(" ", ""),
                "line": start + _line(code, match.start()) - 1}
               for match in METHOD.finditer(code)]
    declarations = []
    controls = []
    pattern = r"\b(" + "|".join(sorted(CONTROLS)) + r")\s*(?=\*|(?:alloc|new)\b)"
    for item in (block, *own_interfaces):
        source, first, ref = item["body"], item["body_line"], item["anchor"]
        declarations.extend({"name": match[3], "type": match[2].strip(), "attributes": match[1],
                             "outlet": bool(re.search(r"\bIBOutlet(?:Collection)?\b", match[2])),
                             "file": ref["path"], "line": first + _line(source, match.start()) - 1}
                            for match in PROPERTY.finditer(source))
        controls.extend({"type": match[1], "file": ref["path"], "line": first + _line(source, match.start()) - 1,
                         "basis": "code_reference"} for match in re.finditer(pattern, source) if match[1] not in shadowed)
    for element in ib:
        controls.extend({**node, "file": element["anchors"][0]["path"], "basis": "interface_builder"}
                        for node in element["controls"])
    if base in CONTROLS:
        controls.append({"type": base, "file": anchor["path"], "line": anchor["lines"][0], "basis": "superclass"})
    layout = [{"attribute": match[0], "line": start + _line(code, match.start()) - 1}
              for match in re.finditer(r"\b(?:NSLayoutConstraint|[a-zA-Z]+Anchor|translatesAutoresizingMaskIntoConstraints|"
                                       r"safeAreaLayoutGuide|layoutMarginsGuide|CGRectMake)\b", code)]
    events = [{"selector": match[1].replace(" ", ""), "line": start + _line(code, match.start()) - 1}
              for match in re.finditer(r"@selector\s*\(\s*([\w\s:]+)\)\s*\)?\s*forControlEvents\s*:", code)]
    menu = []
    for match in METHOD.finditer(code):
        if match[1] == "textView" and re.search(r":\s*\(\s*UITextView\s*\*\s*\)", match[2]):
            if choice := re.search(r"\b(editMenuForTextInRanges?)\s*:", match[2]):
                if re.search(r"\bsuggestedActions\s*:", match[2]):
                    menu.append({"line": start + _line(code, match.start()) - 1, "source_range":
                                 "multiple" if choice[1].endswith("Ranges") else "single"})
    types = defaultdict(list)
    for item in controls:
        if recipe := STYLE_RECIPES.get(item["type"]):
            types[recipe[0]].append(item)
    if menu:
        types["uikit_multiline_edit_menu"] = [{"file": anchor["path"], "line": item["line"],
                                                "type": "UITextViewDelegate"} for item in menu]
    triggers = []
    for name, items in sorted(types.items()):
        native = STYLE_RECIPES[items[0]["type"]][1] if name != "uikit_multiline_edit_menu" else [
            "TextArea.editMenuOptions", "RichEditor.editMenuOptions"]
        row = {"trigger_id": name, "reference": "ios-" + name.replace("_", "-"),
               "owner": {"symbol": block["name"], "declaration_line": anchor["lines"][0]},
               "source_anchor": {"path": anchor["path"], "sha256": anchor["sha256"],
                                 "lines": [(item["line"], item["type"]) for item in items
                                           if item["file"] == anchor["path"]]},
               "observed_anchors": items, "native_api_candidates": native,
               "fallback": "preserve_source_role_and_approved_behavior",
               "compatibility": {"mode": "probe_current_sdk_before_native_use", "native_api_is_optional": True},
               "conditional_compilation_unresolved": bool(checkout["conditions"])}
        if name == "uikit_split_navigation":
            row["column_evidence"] = [
                {"line": start + _line(code, match.start()) - 1, "columns": 2 if match[1] == "Double" else 3,
                 "basis": "explicit_constructor"}
                for match in re.finditer(r"\binitWithStyle\s*:\s*UISplitViewControllerStyle(Double|Triple)Column\b", code)
            ]
        if name == "uikit_multiline_edit_menu":
            row["selection_contract"] = menu
        triggers.append(row)
    return {"methods": methods, "properties": declarations, "controls": controls, "layout": layout,
            "target_actions": events, "interface_builder": ib, "style_candidates": triggers}


def scan(root: Path, paths: list[Path]) -> tuple[list[dict], list[dict]]:
    files, ib, all_scenes = {}, defaultdict(list), []
    main = _main_storyboard(root, paths)
    for path in paths:
        if path.suffix in SOURCE_SUFFIXES:
            if entry := _read_source(root, path):
                files[path] = entry
        elif path.suffix in IB_SUFFIXES:
            for scene in _read_interface_builder(root, path):
                all_scenes.append((path, scene))
                if scene["class"]:
                    ib[scene["class"]].append(scene)
    entries, views, implementations = [], [], defaultdict(list)
    by_name = defaultdict(list)
    for path, facts in sorted(files.items()):
        by_name[path.name].append(path)
        entries.append({"path": path.relative_to(root).as_posix(), "sha256": facts["sha256"],
                        "declarations": [{key: row[key] for key in ("kind", "name", "base", "anchor")}
                                         for row in facts["blocks"]], "conditional_lines": facts["conditions"]})
        for row in facts["blocks"]:
            if row["kind"] == "implementation" and row["category"] is None:
                implementations[row["name"]].append((path, row))
    for name, declarations in sorted(implementations.items()):
        if len(declarations) != 1:
            continue
        path, owner = declarations[0]
        scope = _import_scope(path, files, root, by_name)
        interfaces = defaultdict(list)
        for candidate in sorted(scope):
            for row in files[candidate]["blocks"]:
                if row["kind"] == "interface" and row["base"] and row["category"] is None:
                    interfaces[row["name"]].append(row)
        chain, base = _lineage(name, interfaces, any(files[item]["uikit"] for item in scope))
        if base is None or not chain:
            continue
        private = [row for row in files[path]["blocks"] if row["kind"] == "interface" and row["name"] == name
                   and row["category"] == ""]
        if name in UIKIT_ROOTS | UIKIT_VIEWS:
            continue
        kind = "UIKit ViewController" if base in UIKIT_ROOTS else "UIKit View"
        associated = ib.get(name, []) if kind == "UIKit ViewController" else []
        facts = _owner_facts(owner, [chain[0], *private], associated, base, files[path],
                            set(interfaces).intersection(CONTROLS))
        more = [row["anchor"] for row in (*chain, *private)]
        more.extend(ref for entry in associated for ref in entry["anchors"])
        first, last = owner["anchor"]["lines"]
        diagnostics = [{"code": "conditional-compilation-unresolved",
                        "file": item.relative_to(root).as_posix(), "line": line}
                       for item in sorted(scope) for line in files[item]["conditions"]]
        views.append({
            "view_name": name, "qualified_name": name, "type": kind, "bases": [row["base"] for row in chain],
            "file_path": owner["anchor"]["path"], "declaration_line": first, "declaration_end_line": last,
            "body_line": next((method["line"] for method in facts["methods"]
                               if method["selector"] in {"loadView", "viewDidLoad"}), None),
            "line_count": last - first + 1, "source_sha256": files[path]["normalized_sha256"],
            "surface": "screen" if kind == "UIKit ViewController" else "shared_component",
            "confidence": "high", "scoped_diagnostics": diagnostics,
            "properties": facts["properties"], "has_state": bool(facts["properties"]),
            "state_count": len(facts["properties"]), "interactions": facts["target_actions"],
            "ui_structure": {"key_components": sorted({item["type"] for item in facts["controls"]}),
                             "container": base, "depth_estimate": None},
            "ui_obligations": {"style_candidates": facts.pop("style_candidates"),
                               "uikit_source": {**facts, "supporting_sources": more}},
        })
    attached = {id(scene) for view in views for scene in view["ui_obligations"]["uikit_source"]["interface_builder"]}
    for path, scene in all_scenes:
        if id(scene) in attached:
            continue
        anchor = scene["anchors"][0]
        if main and main[0] == path and scene["plain_initial_entry"] and scene["class"] is None:
            key = "\0".join((anchor["path"], scene["scene_object_id"]))
            label = re.sub(r"[^A-Za-z0-9_]+", "_", path.stem)
            name = f"Storyboard_{label}_{sha256(key.encode()).hexdigest()[:12]}"
            owner = {"name": name, "body": "", "body_line": anchor["lines"][0], "anchor": anchor}
            facts = _owner_facts(owner, [], [scene], "UIViewController", {"conditions": []}, set())
            facts["entry_binding"] = {"kind": "main_storyboard_initial_controller", "plist": main[1],
                                      "scene_object_id": scene["scene_object_id"]}
            first, last = anchor["lines"]
            views.append({
                "view_name": name, "qualified_name": name, "type": "UIKit ViewController", "bases": ["UIViewController"],
                "file_path": anchor["path"], "declaration_line": first, "declaration_end_line": last,
                "body_line": first, "line_count": last - first + 1,
                "source_sha256": sha256(path.read_text(encoding="utf-8").encode()).hexdigest(),
                "surface": "screen", "confidence": "high", "scoped_diagnostics": [],
                "properties": [], "has_state": False, "state_count": 0, "interactions": [],
                "ui_structure": {"key_components": sorted({item["type"] for item in facts["controls"]}),
                                 "container": "UIViewController", "depth_estimate": None},
                "ui_obligations": {"style_candidates": facts.pop("style_candidates"),
                                   "uikit_source": {**facts, "supporting_sources": [main[1]]}},
            })
        else:
            entries.append({"path": anchor["path"], "sha256": anchor["sha256"], "interface_builder": {
                **scene, "status": "UNRESOLVED",
                "reason": "class_owner_unresolved" if scene["class"] else "entry_not_bound_to_a_unique_owner",
            }})
    return entries, views
