from dataclasses import dataclass
from typing import Callable

from . import runner
from .targeting import adjust_value, covered_error
from .targets import Target, TargetError, resolve_target
from .tree import Element, add_screen_text, flatten

DeviceError = TargetError

SWIPE_FRACTION = 0.3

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

    def swipe_direction(self, direction: str) -> None:
        # The direction is the finger's: "up" scrolls content down.
        screen = self.client.screen()
        w, h = screen["width"], screen["height"]
        cx, cy = w / 2, h / 2
        dx = {"left": -1, "right": 1}.get(direction, 0) * w * SWIPE_FRACTION
        dy = {"up": -1, "down": 1}.get(direction, 0) * h * SWIPE_FRACTION
        if not dx and not dy:
            raise DeviceError(f"unknown direction {direction!r}; expected up, down, left or right")
        self.client.swipe(cx - dx / 2, cy - dy / 2, cx + dx / 2, cy + dy / 2)
