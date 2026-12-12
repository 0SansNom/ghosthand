from dataclasses import dataclass
from difflib import SequenceMatcher

INTERACTIVE = {
    "Button", "Link", "Cell", "TextField", "SecureTextField", "TextView", "SearchField",
    "Switch", "Toggle", "Slider", "Stepper", "SegmentedControl", "Picker", "PickerWheel",
    "DatePicker", "Icon", "Key", "MenuItem", "PageIndicator",
}
# Where keyboard focus means something. WebKit marks every web element as focused.
TEXT_INPUTS = {"TextField", "SecureTextField", "TextView", "SearchField"}
# Containers whose label never deserves its own line. "Other" and "Group" are
# not here: custom views (SwiftUI, Flutter…) often surface as labeled "Other".
STRUCTURAL = {
    "Application", "Window", "ScrollView", "Table", "CollectionView",
    "Toolbar", "NavigationBar", "TabBar", "StatusBar", "Keyboard",
}


# Views that scroll their own content: a swipe "within" an element scrolls the smallest one around it.
SCROLLABLE = {"ScrollView", "Table", "CollectionView", "WebView"}

# The `covered_by` of an element under the keyboard.
KEYBOARD = "the keyboard"


@dataclass
class Element:
    index: int
    type: str
    x: float
    y: float
    width: float
    height: float
    label: str = ""
    identifier: str = ""
    value: str = ""
    placeholder: str = ""
    enabled: bool = True
    selected: bool = False
    focused: bool = False
    # Part of a layer over the app: the keyboard, or a Picture in Picture window.
    floating: bool = False
    # The layer over this element's center, if any (KEYBOARD or the window's name): a tap there would hit it.
    covered_by: str = ""
    # Read off the screenshot: not in the accessibility tree (web content, custom-drawn views).
    from_screen: bool = False

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.width / 2, self.y + self.height / 2

    def describe(self) -> str:
        parts = [f"[{self.index}] {self.type}"]
        if self.label:
            parts.append(f'"{self.label}"')
        if self.value and self.value != self.label:
            parts.append(f'value="{self.value}"')
        if self.placeholder:
            parts.append(f'placeholder="{self.placeholder}"')
        if self.identifier and self.identifier != self.label:
            parts.append(f"id={self.identifier}")
        flags = [name for name, on in
                 (("disabled", not self.enabled), ("selected", self.selected),
                  ("focused", self.focused and self.type in TEXT_INPUTS),
                  (f"covered by {self.covered_by}", bool(self.covered_by)),
                  ("read from screen", self.from_screen)) if on]
        if flags:
            parts.append(f"({', '.join(flags)})")
        cx, cy = self.center
        parts.append(f"@({cx:.0f},{cy:.0f})")
        return " ".join(parts)


def _visible(frame: dict, screen_w: float, screen_h: float) -> bool:
    x, y, w, h = frame["x"], frame["y"], frame["width"], frame["height"]
    return w > 1 and h > 1 and x < screen_w and y < screen_h and x + w > 0 and y + h > 0


def _contains(frame: dict, x: float, y: float) -> bool:
    return frame["x"] <= x <= frame["x"] + frame["width"] and frame["y"] <= y <= frame["y"] + frame["height"]


def scroll_area(tree: dict, x: float, y: float, screen_w: float, screen_h: float) -> dict | None:
    """The on-screen part of the smallest scrollable view (a list, a sheet's content, a web page) that holds the
    point, as a frame; None when nothing scrolls there."""
    best: dict | None = None

    def walk(node: dict) -> None:
        nonlocal best
        frame = node.get("frame")
        if frame and node.get("type") in SCROLLABLE and _contains(frame, x, y):
            left, top = max(frame["x"], 0), max(frame["y"], 0)
            right, bottom = min(frame["x"] + frame["width"], screen_w), min(frame["y"] + frame["height"], screen_h)
            shown = {"x": left, "y": top, "width": right - left, "height": bottom - top}
            if shown["width"] > 1 and shown["height"] > 1 and (
                    best is None or shown["width"] * shown["height"] < best["width"] * best["height"]):
                best = shown
        for child in node.get("children", []):
            walk(child)

    walk(tree)
    return best


def flatten(tree: dict, screen_w: float, screen_h: float) -> list[Element]:
    """The visible elements, numbered.

    Two layers lie over the app: the keyboard, and the Picture in Picture windows that the runner
    adds to the tree, marked `floating`. Elements under either are marked `covered_by`, since a
    tap there would hit the layer instead.
    """
    elements: list[Element] = []
    seen: set[tuple] = set()
    floating_windows: list[tuple[dict, str]] = []

    def walk(node: dict, parent_label: str, window: dict | None) -> None:
        node_type = node.get("type", "Other")
        frame = node.get("frame") or {"x": 0, "y": 0, "width": 0, "height": 0}
        if node.get("floating") or (node_type == "Keyboard" and _visible(frame, screen_w, screen_h)):
            window = frame
            name = KEYBOARD if node_type == "Keyboard" else _clean(node.get("label") or "") or "a floating window"
            floating_windows.append((frame, name))
        label = _clean(node.get("label") or node.get("title") or "")
        value = _clean(node.get("value", ""))
        has_text = bool(label or value or node.get("placeholder"))

        keep = _visible(frame, screen_w, screen_h) and (
            node_type in INTERACTIVE or (has_text and node_type not in STRUCTURAL)
        )
        # A layer may hold full-screen views of its own: only what lies inside it shows.
        if keep and window is not None:
            keep = _contains(window, frame["x"] + frame["width"] / 2, frame["y"] + frame["height"] / 2)
        # A button or cell label usually repeats its children's text; skip the echo.
        if keep and node_type not in INTERACTIVE and label and label in parent_label:
            keep = False
        signature = (node_type, label, value, frame["x"], frame["y"], frame["width"], frame["height"])
        if keep and signature in seen:
            keep = False
        seen.add(signature)

        if keep:
            elements.append(Element(
                index=len(elements),
                type=node_type,
                x=frame["x"], y=frame["y"], width=frame["width"], height=frame["height"],
                label=label,
                identifier=node.get("identifier", ""),
                value=value,
                placeholder=_clean(node.get("placeholder", "")),
                enabled=node.get("enabled", True),
                selected=node.get("selected", False),
                focused=node.get("focused", False),
                floating=window is not None,
            ))
        for child in node.get("children", []):
            walk(child, label if keep else parent_label, window)

    walk(tree, "", None)
    elements = _merge_switch_rows(elements)
    elements = [e for e in elements if not _hollow_wrapper(e, elements)]
    for element in elements:
        if not element.floating:
            element.covered_by = next((name for frame, name in floating_windows
                                       if _contains(frame, *element.center)), "")
    for index, element in enumerate(elements):
        element.index = index
    return elements


# How alike two texts must be to count as the same despite reading errors.
SAME_TEXT = 0.8


def add_screen_text(elements: list[Element], texts: list[dict], min_confidence: float = 0.3) -> list[Element]:
    """The elements, plus the text read off the screen that the tree does not already show.

    A text is left out when an element at its position already says it, give or take what the
    reading gets wrong (a chevron, an icon read as a letter, O for 0) or abbreviates ("5 h" for
    "5 heures"), or when it lies in a floating window: that is video content.
    """
    added: list[Element] = []
    for item in sorted(texts, key=lambda t: (round(t["frame"]["y"]), t["frame"]["x"])):
        label, frame = _clean(item.get("text", "")), item["frame"]
        key = _text_key(label)
        if len(key) < 2 or item.get("confidence", 1.0) < min_confidence:
            continue
        cx, cy = frame["x"] + frame["width"] / 2, frame["y"] + frame["height"] / 2
        under = [e for e in elements
                 if e.x <= cx <= e.x + e.width and e.y <= cy <= e.y + e.height]
        if any(e.floating for e in under):
            continue
        if any(_says(e, key) for e in under):
            continue
        added.append(Element(0, "Text", frame["x"], frame["y"], frame["width"], frame["height"],
                             label=label, from_screen=True))
    result = elements + added
    for index, element in enumerate(result):
        element.index = index
    return result


def _says(element: Element, key: str) -> bool:
    said = _text_key(f"{element.label} {element.value}")
    return bool(said) and (_mostly_in(key, said) or (len(said) >= 3 and _mostly_in(said, key)))


def _mostly_in(part: str, whole: str) -> bool:
    """Most of `part` appears in `whole`, in order, in runs of 3 characters or more: letters
    scattered through a long text do not count."""
    blocks = SequenceMatcher(None, part, whole, autojunk=False).get_matching_blocks()
    found = sum(block.size for block in blocks if block.size >= 3 or block.size == len(part))
    return found >= SAME_TEXT * len(part)



def _text_key(text: str) -> str:
    """Letters and digits only, case-folded: "Wi-Fi ›" and "Wi-Fi" match."""
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _clean(text: str) -> str:
    return " ".join(text.split())


def _merge_switch_rows(elements: list[Element]) -> list[Element]:
    """Settings rows list a labeled Switch as wide as the row, whose center does nothing when tapped,
    around the unlabeled Switch that really toggles. Keep the real one, under the row's label."""
    wrappers = []
    for row in elements:
        if row.type != "Switch" or not row.label:
            continue
        inner = next((e for e in elements if e is not row and e.type == "Switch" and not e.label
                      and _contains({"x": row.x, "y": row.y, "width": row.width, "height": row.height}, *e.center)),
                     None)
        if inner is not None:
            inner.label, inner.identifier = row.label, inner.identifier or row.identifier
            wrappers.append(row)
    return [e for e in elements if not any(e is w for w in wrappers)]


def _hollow_wrapper(element: Element, elements: list[Element]) -> bool:
    """A textless element (often a Cell) whose labeled content is already listed."""
    if element.label or element.value or element.identifier:
        return False
    return any(
        other is not element and other.type in INTERACTIVE and other.label
        and element.x <= other.center[0] <= element.x + element.width
        and element.y <= other.center[1] <= element.y + element.height
        for other in elements
    )


def render(elements: list[Element]) -> str:
    return "\n".join(element.describe() for element in elements) or "(no visible elements)"
