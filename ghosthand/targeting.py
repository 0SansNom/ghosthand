import math
import re
import unicodedata
from typing import Callable

from .tree import KEYBOARD, Element

MOVE_TOLERANCE = 4.0
# Each step can wait up to its timeout for its element, then for the app to settle: a long sequence
# would outlast any sensible request.
MAX_SEQUENCE_STEPS = 6


def element_at(elements: list[Element], x: float, y: float) -> Element | None:
    """The listed element a finger at this point would touch: the smallest one containing it,
    in a floating window if there is one there, since floating windows are on top."""
    hits = [e for e in elements if e.x <= x <= e.x + e.width and e.y <= y <= e.y + e.height]
    hits = [e for e in hits if e.floating] or hits
    return min(hits, key=lambda e: e.width * e.height, default=None)


def sequence_steps(steps: list[dict], elements: list[Element],
                   read_screen: Callable[[], list[Element]] | None = None) -> list[dict]:
    """Runner steps for a tap sequence. Each step is `{"index": n}`, an element of `elements`, or
    `{"label": text}`, an element that appears after the previous step; the runner waits for it.

    `elements` is the screen the model saw. With `read_screen`, the screen is read again once and
    each indexed element is found there, as a single tap does: it may have moved or gone since.
    Raises ValueError with a message for the model."""
    if not steps:
        raise ValueError("the sequence is empty")
    if len(steps) > MAX_SEQUENCE_STEPS:
        raise ValueError(f"a sequence has at most {MAX_SEQUENCE_STEPS} steps, not {len(steps)}")
    fresh: list[Element] | None = None
    runner_steps = []
    for number, step in enumerate(steps, 1):
        index, label = step.get("index"), (step.get("label") or "").strip()
        if index is not None and index >= 0:
            if not 0 <= index < len(elements):
                raise ValueError(f"step {number}: no element [{index}] on this screen")
            element = elements[index]
            if read_screen is not None:
                if fresh is None:
                    fresh = read_screen()
                element = relocate(elements[index], fresh)
                if element is None:
                    raise ValueError(f"step {number}: {elements[index].describe()} is no longer on screen")
            if error := covered_error(element):
                raise ValueError(f"step {number}: {error}")
            x, y = element.center
            runner_steps.append({"x": x, "y": y})
        elif label:
            runner_steps.append({"label": label})
        else:
            raise ValueError(f"step {number}: give an index or a label")
    return runner_steps


def covered_error(element: Element) -> str | None:
    """Why `element` cannot be tapped by its center, or None if it can."""
    if not element.covered_by:
        return None
    if element.covered_by == KEYBOARD:
        return (f"{element.describe()} is under the keyboard; nothing was tapped, since a key would have been "
                "typed. Scroll the element above the keyboard, or close the keyboard first")
    return (f"{element.describe()} is under a floating window ({element.covered_by}, a Picture in Picture "
            "video); nothing was tapped. Move or close the video, or scroll the element out from under it")


def adjust_value(element: Element, value: str) -> str | float:
    """The value to send to the runner for `element`: a picker wheel's row as is, a slider's position
    as a number from 0 to 1. Raises ValueError for anything else."""
    if element.type == "PickerWheel":
        return value
    if element.type == "Slider":
        try:
            position = float(value)
        except ValueError:
            position = -1.0
        if not 0 <= position <= 1:
            raise ValueError(f"a slider takes a position from 0 (left) to 1 (right), not {value!r}")
        return position
    raise ValueError(f"{element.describe()} is not a picker wheel or a slider; tap it instead")


def pick_row(value: str, rows: list[str]) -> str:
    """The row of a picker wheel that `value` means, in whatever language the wheel speaks: the row
    itself ignoring case and accents, else the row whose number it is ("7" for "7 minutes", "07" or
    "7 h"), else the one row that begins with it ("dec" for "décembre"). Raises ValueError when no
    row or several rows fit, naming them."""
    wanted = _fold(value)
    number = int(wanted) if wanted.isdecimal() else None
    tests = [lambda row: _fold(row) == wanted,
             lambda row: number is not None and _first_number(row) == number,
             lambda row: bool(wanted) and _fold(row).startswith(wanted)]
    for test in tests:
        found = [row for row in rows if test(row)]
        if len(found) == 1:
            return found[0]
        if found:
            raise ValueError(f'"{value}" fits several rows: {_some(found)}; give the row as the wheel shows it')
    raise ValueError(f'the wheel has no row "{value}"; its rows: {_some(rows)}')


def row_candidates(row: str, rows: list[str]) -> list[str]:
    """What `row` may really be. The runner learns a wheel's rows from XCUITest's message, which joins them with
    ", ", so a row holding a comma ("Sat, Dec 13") arrives cut in pieces. The piece comes first, then the piece
    joined with its neighbours, shortest first."""
    if row not in rows:
        return [row]
    i = rows.index(row)
    found = [row]
    for size in (2, 3):
        for start in range(i - size + 1, i + 1):
            if 0 <= start and start + size <= len(rows):
                joined = ", ".join(rows[start:start + size])
                if joined not in found:
                    found.append(joined)
    return found


def _fold(text: str) -> str:
    """Case, accents and spacing aside: "Décembre " and "decembre" are the same."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def _first_number(text: str) -> int | None:
    match = re.search(r"\d+", text)
    return int(match.group()) if match else None


def _some(rows: list[str], shown: int = 8) -> str:
    if len(rows) <= shown:
        return ", ".join(rows)
    return f"{', '.join(rows[:shown - 2])}, …, {', '.join(rows[-2:])} ({len(rows)} rows)"


def same_identity(a: Element, b: Element) -> bool:
    return a.type == b.type and a.label == b.label and a.identifier == b.identifier


def distance(a: Element, b: Element) -> float:
    (ax, ay), (bx, by) = a.center, b.center
    return math.hypot(ax - bx, ay - by)


def relocate(target: Element, fresh: list[Element]) -> Element | None:
    """Where `target` is on the current screen, or None if it is gone.

    The model decides from a screen captured seconds earlier; animations, loading and scrolling
    can move or replace what it picked in the meantime.
    """
    if target.from_screen:
        # Text read off the screenshot is not in the tree; reading it again would cost a second
        # recognition for the same answer.
        return target
    candidates = [e for e in fresh if same_identity(e, target)]
    if not target.label and not target.identifier:
        # Nothing but the position identifies an unlabeled element, so it must not have moved far.
        candidates = [e for e in candidates if distance(e, target) <= max(target.height, MOVE_TOLERANCE)]
    return min(candidates, key=lambda e: distance(e, target), default=None)


def moved(before: Element, after: Element) -> bool:
    return distance(before, after) > MOVE_TOLERANCE


def point_changed(before: Element | None, after: Element | None) -> bool:
    """A point tap aimed at a labeled element that is no longer the one under the point."""
    if before is None or not (before.label or before.identifier):
        return False
    return after is None or not same_identity(before, after)
