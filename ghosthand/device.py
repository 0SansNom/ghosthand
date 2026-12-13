import time
from dataclasses import dataclass
from typing import Callable

from . import runner
from .targeting import adjust_value, covered_error, fold
from .targets import Target, TargetError, resolve_target
from .tree import Element, add_screen_text, flatten, scroll_area

DeviceError = TargetError

SWIPE_FRACTION = 0.3
AREA_SWIPE_FRACTION = 0.5  # of a list or panel: smaller than the screen, so a larger share of it
MAX_WAIT = 30.0
SETTLE_SECONDS = 0.6  # the longest an action waits for the screen to stop moving
FOCUS_SECONDS = 2.0  # the longest a tapped field takes to get keyboard focus
NO_FOCUS = "no text field has keyboard focus"  # the runner's answer to typing with no field focused

LOCKED_MESSAGE = ("The iPhone is locked. Unlock it by hand (Face ID or passcode); to keep it unlocked, set "
                  "Settings > Display & Brightness > Auto-Lock to Never while automating.")


@dataclass
class Observation:
    tree: dict
    screen: dict
    elements: list[Element]


@dataclass
class Device:
    target: Target
    client: runner.RunnerClient

    @classmethod
    def connect(cls, selector: str | None = None, start_runner: bool = False,
                on_wait: Callable[[str], None] | None = None) -> "Device":
        target = resolve_target(selector)
        if not target.booted:
            if target.kind == "simulator":
                raise DeviceError(f"{target.name} is not booted; run `ghosthand boot {target.udid}`")
            raise DeviceError(f"{target.name} is not reachable: connect it by USB or put it on the same Wi-Fi")
        if start_runner:
            state = runner.start(target, on_wait=on_wait)  # no-op when already up
            return cls(target, runner.client_from(state))
        return cls(target, runner.client_for(target.udid))

    def observe(self, screen_text: bool = True, bundle_id: str | None = None) -> Observation:
        """The screen as the model sees it: the tree's elements, plus text read off the screen
        that the tree misses (web content, custom-drawn views)."""
        tree = self.client.tree(bundle_id)
        screen = self.client.screen()
        elements = flatten(tree, screen["width"], screen["height"])
        if screen_text:
            elements = add_screen_text(elements, self.client.text())
        return Observation(tree, screen, elements)

    def elements(self, bundle_id: str | None = None) -> list[Element]:
        screen = self.client.screen()
        return flatten(self.client.tree(bundle_id), screen["width"], screen["height"])

    def element(self, index: int) -> Element:
        """The element [index] on screen now; refuses one that a floating window covers."""
        elements = self.elements()
        if not 0 <= index < len(elements):
            raise DeviceError(f"no element [{index}] on screen ({len(elements)} elements)")
        element = elements[index]
        if error := covered_error(element):
            raise DeviceError(error)
        return element

    def tap_element(self, index: int, hold: float | None = None, taps: int = 1) -> Element:
        element = self.element(index)
        if taps == 2:
            self.client.tap(*element.center, taps=2)
        else:
            self.client.tap(*element.center, hold)
        return element

    def adjust_element(self, index: int, value: str) -> tuple[Element, str]:
        """Set a picker wheel or slider; returns the element and its new value."""
        element = self.element(index)
        try:
            target = adjust_value(element, value)
        except ValueError as error:
            raise DeviceError(str(error)) from error
        return element, self.client.adjust(*element.center, target)

    def swipe_direction(self, direction: str, within: Element | None = None) -> None:
        """Swipe from the middle of the screen, or of the list or panel around `within`: a list in a sheet, a
        carousel, a page under a panel. The direction is the finger's: "up" scrolls content down."""
        sign_x = {"left": -1, "right": 1}.get(direction, 0)
        sign_y = {"up": -1, "down": 1}.get(direction, 0)
        if not sign_x and not sign_y:
            raise DeviceError(f"unknown direction {direction!r}; expected up, down, left or right")
        screen = self.client.screen()
        area, fraction = {"x": 0, "y": 0, "width": screen["width"], "height": screen["height"]}, SWIPE_FRACTION
        if within is not None:
            found = scroll_area(self.client.tree(), *within.center, screen["width"], screen["height"])
            if found is None:
                raise DeviceError(f"{within.describe()} is not inside a list or a scrolling view; nothing was scrolled")
            if min(found["width"], found["height"]) < 40:
                raise DeviceError(f"the view around {within.describe()} is too small to swipe in")
            area, fraction = found, AREA_SWIPE_FRACTION
        cx, cy = area["x"] + area["width"] / 2, area["y"] + area["height"] / 2
        dx, dy = sign_x * area["width"] * fraction, sign_y * area["height"] * fraction
        self.client.swipe(cx - dx / 2, cy - dy / 2, cx + dx / 2, cy + dy / 2)

    def settle(self, max_seconds: float | None = None) -> float:
        """Wait until the screen stops changing (two reads in a row alike), for at most `max_seconds`; returns the
        seconds waited. XCUITest has often waited out the animations already, so this is usually two quick reads
        where a fixed pause would wait its whole length."""
        max_seconds = SETTLE_SECONDS if max_seconds is None else max_seconds
        start = time.monotonic()
        screen = self.client.screen()
        previous = None
        while True:
            now = [(e.type, e.label, e.value, round(e.x), round(e.y), round(e.width), round(e.height))
                   for e in flatten(self.client.tree(), screen["width"], screen["height"])]
            if now == previous or time.monotonic() - start >= max_seconds:
                return time.monotonic() - start
            previous = now

    def type_into(self, element: Element, text: str, clear: bool = False) -> None:
        """Tap a field, then type once it has keyboard focus: what a tap and a type do, in one go.

        The runner refuses to type while no field has keyboard focus, which is the test that counts: the tree's
        focus flag misses it when the on-screen keyboard is hidden (a hardware keyboard)."""
        self.client.tap(*element.center)
        deadline = time.monotonic() + FOCUS_SECONDS
        while True:
            try:
                self.client.type_text(text, clear=clear)
                return
            except runner.RunnerError as error:
                if NO_FOCUS not in str(error):
                    raise
                if time.monotonic() >= deadline:
                    raise DeviceError(f"{element.describe()} did not take keyboard focus; nothing was typed") from None
                time.sleep(0.1)

    def shows(self, text: str) -> bool:
        """Whether the screen shows `text` (any case, accents aside): in an element, or drawn without one
        (a web page, a custom view), as the device reads it."""
        wanted = fold(text)
        if any(wanted in fold(f"{e.label} {e.value} {e.placeholder}") for e in self.elements()):
            return True
        return any(wanted in fold(item.get("text", "")) for item in self.client.text(accurate=False))

    def wait_for_text(self, text: str, gone: bool = False, timeout: float = 10.0, interval: float = 0.5) -> float:
        """Wait until `text` shows on screen, or with `gone` until it leaves; returns the seconds it took."""
        if not fold(text):
            raise DeviceError("give a text to wait for")
        timeout = min(max(timeout, 0.5), MAX_WAIT)
        start = time.monotonic()
        while True:
            if self.shows(text) != gone:
                return time.monotonic() - start
            if time.monotonic() - start >= timeout:
                state = "is still on screen" if gone else "did not show"
                raise DeviceError(f'"{text}" {state} after {timeout:g} s')
            time.sleep(interval)
