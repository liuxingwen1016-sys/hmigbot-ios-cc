"""Scope geometry to native layout flows and measure independent visible text edges."""
from collections import Counter
from functools import lru_cache

from .ios_rendered_text import checked_image
from .ios_visible_row_gap import CONTRASTS, _tight


FLOW_AND_INK_V1 = 'native-gap-flow-and-ink-v1'
CONTRACT = 'native-gap-flow-and-ink-v2'
IOS_SCROLL = {'ScrollView', 'CollectionView', 'Table'}
HARMONY_SCROLL = {'Scroll', 'List', 'Grid'}


class SpacingObservations:
    def __init__(self, source, target, views, images, geometry, bundle, *, section_text=False):
        self.geometry = geometry
        self.target = target
        self.views = views
        first = views[0]
        self.width, self.height = first[2] - first[0], first[3] - first[1]
        self.raw_images = images
        self.section_text = section_text and all(images)
        self.dock = lru_cache(maxsize=None)(self.dock)
        self.scroll = lru_cache(maxsize=None)(self.scroll)
        self.picture = lru_cache(maxsize=2)(self.picture)
        self._candidates = []
        self._measurements = []
        self._section_measurements = []
        active = geometry._window_contract().active_layout_attributes(target, bundle)
        self.target_ids = Counter(attrs.get('id') for attrs in active if attrs.get('clickable') in (True, 'true'))
        description = source.get('debug_description')
        lines, _, ends, windows, stop = geometry._ios_navigation_records(
            description if isinstance(description, str) else '')
        self.source = {}
        self.source_ids = Counter()
        if len(windows) != 1:
            return
        stack = []
        for index in range(windows[0], ends.get(windows[0], stop)):
            entry = geometry.XCUI_NODE.match(lines[index])
            if entry is None:
                continue
            depth = len(entry['indent'])
            while stack and stack[-1][0] >= depth:
                stack.pop()
            stack.append((depth, index, entry))
            self.source[index] = tuple((position, match) for _, position, match in stack)
            identifier = geometry.XCUI_IDENTIFIER.search(entry['rest'])
            if entry['role'] == 'Button' and identifier:
                self.source_ids[identifier[1]] += 1
        if self.section_text:
            source_view, nodes = geometry.collect_ios(source)
            original_nodes = geometry.project_nodes(nodes, source_view, self.width, self.height)
            self.prefixes = geometry._leading_source_images(lines, original_nodes)
            self.section_ink = lru_cache(maxsize=None)(self.section_ink)

    def ancestry(self, pair):
        left, right = pair
        source = self.source.get(left.tree_path[0], ()) if left.tree_path else ()
        target = tuple(self.geometry._attributes_at_path(self.target, right.tree_path[:i])
                       for i in range(1, len(right.tree_path) + 1))
        return source, target

    def source_frame(self, node):
        box = self.geometry.rect(tuple(float(node[i]) for i in range(3, 7)))
        return self.geometry.project_box(box, self.views[0], self.width, self.height) if box else None

    def target_frame(self, attrs):
        box = self.geometry.hdc_rect(attrs.get('bounds'))
        return self.geometry.project_box(box, self.views[1], self.width, self.height) if box else None

    def dock(self, pair):
        source, target = self.ancestry(pair)
        if not source or len(target) < 3 or pair[0].role != pair[1].role or pair[0].role != 'button':
            return None
        source_docks = [(i, row) for i, (_, row) in enumerate(source) if row['role'] == 'TabBar']
        if (len(source_docks) != 1 or source[-1][1]['role'] != 'Button'
                or target[-2].get('type') != 'TabBar' or target[-3].get('type') != 'Tabs'):
            return None
        index, bar = source_docks[0]
        if any(row['role'] in IOS_SCROLL for _, row in source[:index]):
            return None
        identifier = self.geometry.XCUI_IDENTIFIER.search(source[-1][1]['rest'])
        attrs = target[-1]
        if (not identifier or attrs.get('id') != identifier[1] or pair[0].label != pair[1].label
                or self.source_ids[identifier[1]] != 1 or self.target_ids[identifier[1]] != 1
                or attrs.get('clickable') not in (True, 'true') or attrs.get('bounds') != attrs.get('origBounds')):
            return None
        source_bar = self.source_frame(bar)
        target_bar = self.target_frame(target[-2])
        if not source_bar or not target_bar or not (
            source_bar[1] > .7*self.height and target_bar[1] > .7*self.height
            and target_bar[2]-target_bar[0] < self.width
            and self.geometry.contains_box(source_bar, pair[0].box)
            and self.geometry.contains_box(target_bar, pair[1].box)
        ):
            return None
        return source_bar, target_bar

    def scroll(self, pair):
        source, target = self.ancestry(pair)
        if (any(row['role'] == 'TabBar' for _, row in source)
                or any(attrs.get('type') == 'TabBar' for attrs in target)):
            return None
        left = next((row for _, row in reversed(source) if row['role'] in IOS_SCROLL), None)
        right = next((attrs for attrs in reversed(target) if attrs.get('type') in HARMONY_SCROLL), None)
        if left is not None and right is not None:
            return self.source_frame(left), self.target_frame(right)
        return None

    def separate(self, first, second):
        dock, scroll = self.dock(first), self.scroll(second)
        if dock is None or scroll is None:
            dock, scroll = self.dock(second), self.scroll(first)
        if dock is None or scroll is None:
            return False
        return all(content and self.geometry.overlap(bar, content, 0) > 0
                   and self.geometry.overlap(bar, content, 1) > 0 for bar, content in zip(dock, scroll))

    @staticmethod
    def paths(first, second):
        return [[pair[0].tree_path, pair[1].tree_path] for pair in (first, second)]

    def omit(self, first, second, axis, raw_delta):
        self._candidates.append({'axis': axis, 'labels': [first[0].label, second[0].label],
                                 'native_box_delta_pt': round(raw_delta, 3),
                                 'tree_paths': self.paths(first, second),
                                 'reason': 'independent_tab_bar_and_scroll'})

    def mixed_role(self, text, control):
        source, target = self.ancestry(text)
        peer, target_peer = self.ancestry(control)
        label = text[0].label
        if (len(source) < 2 or len(peer) < 2 or len(target) < 2 or len(target_peer) < 2
                or text[0].shares_source_cell_frame or text[1].label != label or source[-1][1]['role'] != 'StaticText'
                or target[-1].get('type') != 'Text' or target[-1].get('text') != label
                or text[1].tree_path[:-1] != control[1].tree_path[:-1]
                or target[-1].get('bounds') != target[-1].get('origBounds')
                or self.source_frame(source[-1][1]) != text[0].box
                or self.target_frame(target[-1]) != text[1].box):
            return None
        target_row = self.geometry._node_at_path(self.target, text[1].tree_path[:-1])
        duplicate_text = sum(child.get('attributes', {}).get('type') == 'Text'
                             and child['attributes'].get('text') == label for child in target_row.get('children', []))
        if duplicate_text != 1:
            return None
        title = next(((index, row) for index, row in source if row['role'] == 'NavigationBar'), None)
        if (control[0].role == control[1].role == 'button' and target_peer[-1].get('type') == 'Button'
                and any(row['role'] == 'Button' for _, row in peer) and title
                and any(item[0] == title[0] for item in peer)):
            identifier = self.geometry.XCUI_IDENTIFIER.search(title[1]['rest'])
            surface = target[-2].get('type') == 'TitleBar' or (
                target[-2].get('type') == 'Row' and any(attrs.get('type') == 'SheetPage' for attrs in target))
            if identifier and identifier[1] == label and surface:
                return 'navigation_title'
        if (control[0].role == control[1].role == 'toggle' and target_peer[-1].get('type') == 'Toggle'
                and target[-2].get('type') == 'Row' and control[0].label == label
                and source[-2][0] == peer[-1][0] and source[-2][1]['role'] == 'Switch'):
            return 'toggle_label'
        return None

    def picture(self, side):
        return checked_image(self.raw_images[side], self.views[side])

    def measure(self, first, second, raw_delta, tolerance):
        if not all(self.raw_images):
            return raw_delta
        roles = first[0].role, second[0].role
        if roles.count('text') != 1 or not (set(roles) & {'toggle', 'button'}):
            return raw_delta
        text_is_left = roles[0] == 'text'
        text, control = (first, second) if text_is_left else (second, first)
        widths = [node.box[2] - node.box[0] for node in text]
        kind = self.mixed_role(text, control)
        if not kind or widths[1]-widths[0] <= tolerance or text[1].role != 'text':
            return raw_delta
        viewport = (0, 0, self.width, self.height)
        contrast = {}
        samples = []
        try:
            for threshold in CONTRASTS:
                gaps = []
                ink = []
                for side, (word, button) in enumerate(zip(text, control)):
                    image = self.picture(side)
                    crop, pixels = _tight(image, word.box, viewport, threshold, self.geometry)
                    box = self.geometry.project_box(pixels, (0, 0, image.width, image.height),
                                                     self.width, self.height)
                    if self.geometry.overlap(box, button.box, 1) <= tolerance:
                        return raw_delta
                    gap = button.box[0]-box[2] if text_is_left else box[0]-button.box[2]
                    if gap < 0:
                        return raw_delta
                    gaps.append(gap)
                    ink.append({'ink_px': pixels, 'crop_px': crop, 'ink_pt': box, 'control_bounds_pt': button.box})
                contrast[threshold] = round(gaps[1]-gaps[0], 6)
                if threshold == 55:
                    samples = ink
        except (OSError, ValueError):
            return raw_delta
        if len({abs(delta) > tolerance for delta in contrast.values()}) != 1:
            return raw_delta
        delta = contrast[55]
        self._measurements.append({'kind': kind, 'labels': [first[0].label, second[0].label],
                                   'native_box_delta_pt': round(raw_delta, 3), 'delta_pt': delta,
                                   'tree_paths': self.paths(first, second), 'contrast_sweep_pt': contrast,
                                   'samples': samples})
        return delta

    def section(self, pair):
        source, target = self.ancestry(pair)
        if (not source or not target or not pair[0].shares_source_cell_frame
                or any(row['role'] in {'Switch', 'Button'} for _, row in source[:-1])
                or not any(attrs.get('type') in {'ListItem', 'ListItemGroup'} for attrs in target[:-1])):
            return None
        cell = next((line for line, row in reversed(source[:-1]) if row['role'] == 'Cell'), None)
        if cell is None:
            return None
        children = [(line, ancestors[-1][1]) for line, ancestors in self.source.items()
                    if line > cell and any(parent == cell for parent, _ in ancestors[:-1])]
        texts = [line for line, row in children if row['role'] == 'StaticText']
        images = [line for line, row in children if row['role'] == 'Image']
        icon = self.prefixes.get(pair[0])
        if texts != [pair[0].tree_path[0]] or images != ([icon.tree_path[0]] if icon else []):
            return None
        return icon.box[2] + 2 if icon else pair[0].box[0]

    def section_ink(self, pair, source_left):
        source, target = self.ancestry(pair)
        if (not source or not target or pair[0].role != 'text' or pair[1].role != 'text'
                or pair[0].label != pair[1].label or source[-1][1]['role'] != 'StaticText'
                or target[-1].get('type') != 'Text' or target[-1].get('text') != pair[0].label
                or target[-1].get('bounds') != target[-1].get('origBounds')
                or self.source_frame(source[-1][1]) != pair[0].box
                or self.target_frame(target[-1]) != pair[1].box):
            raise ValueError('section comparison requires independent original text crops')
        view = (0, 0, self.width, self.height)
        measures = {}
        for cut in CONTRASTS:
            sides = []
            for side, node in enumerate(pair):
                image = self.picture(side)
                box = node.box if side or source_left is None else (source_left, *node.box[1:])
                crop, pixels = _tight(image, box, view, cut, self.geometry)
                points = self.geometry.project_box(pixels, (0, 0, image.width, image.height),
                                                    self.width, self.height)
                sides.append({'crop_px': crop, 'ink_px': pixels, 'ink_pt': points})
            measures[cut] = sides
        return measures

    def measure_vertical(self, first, second, raw_delta, tolerance):
        if not self.section_text:
            return raw_delta
        pairs = [first, second] if second else [first]
        offsets = [self.section(pair) for pair in pairs]
        if all(offset is None for offset in offsets) or any(
            pair[0].shares_source_cell_frame and offset is None for pair, offset in zip(pairs, offsets)
        ):
            return raw_delta
        if second:
            source, target = self.ancestry(first)
            peer_source, _ = self.ancestry(second)
            scrolls = {line for line, row in source if row['role'] in IOS_SCROLL}
            same_source = any(line in scrolls for line, _ in peer_source)
            same_target = any(attrs.get('type') in HARMONY_SCROLL and
                              first[1].tree_path[:depth] == second[1].tree_path[:depth]
                              for depth, attrs in enumerate(target, 1))
            if not (same_source and same_target):
                return raw_delta
        try:
            measures = [self.section_ink(pair, offset) for pair, offset in zip(pairs, offsets)]
        except (OSError, ValueError):
            return raw_delta
        values = {}
        for cut in CONTRASTS:
            top = [proof['ink_pt'] for proof in measures[0][cut]]
            if second:
                bottom = [proof['ink_pt'] for proof in measures[1][cut]]
                if any(self.geometry.overlap(a, b, 0) <= tolerance or b[1] < a[3] for a, b in zip(top, bottom)):
                    return raw_delta
                delta = (bottom[1][1]-top[1][3]) - (bottom[0][1]-top[0][3])
            else:
                delta = abs(self.geometry.center(top[1])[1]-self.geometry.center(top[0])[1])
            values[cut] = round(delta, 6)
        if len({abs(delta) > tolerance for delta in values.values()}) != 1:
            return raw_delta
        self._section_measurements.append({
            'kind': 'section_label_gap' if second else 'section_label_position',
            'labels': [pair[0].label for pair in pairs],
            'tree_paths': [[pair[0].tree_path, pair[1].tree_path] for pair in pairs],
            'native_box_delta_pt': round(raw_delta, 3), 'delta_pt': values[55],
            'contrast_sweep_pt': values, 'samples': [proof[55] for proof in measures],
        })
        return values[55]

    def report(self):
        if self._candidates or self._measurements or self._section_measurements:
            return {'excluded_neighbors': self._candidates, 'measured_horizontal_gaps': self._measurements,
                    **({'measured_section_geometry': self._section_measurements} if self._section_measurements else {})}
        return None
