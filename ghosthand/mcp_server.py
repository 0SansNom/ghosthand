import logging
import time
from typing import Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from . import apps, observe, recording, runner, settings, simctl
from .errors import GhosthandError
from .device import LOCKED_MESSAGE, Device
from .targets import list_apps, list_targets, resolve_target
from .targeting import adjust_value, covered_error, element_at, moved, point_changed, relocate, sequence_steps
from .tasks import Task, TaskManager
from .tree import Element, render

INSTRUCTIONS = """\
Drive an iOS Simulator or a real iPhone like a person would.

Loop: call ios_observe, decide, act (ios_tap, ios_swipe, ios_type, ios_press, ios_launch), repeat.
- Tap elements by their [index] from the latest ios_observe; indexes change whenever the screen does.
- Coordinates are in points from the top-left; the screenshot is already scaled to points, so a pixel
  position in it is a valid tap position. Use coordinates only for things missing from the element list.
- Actions return the refreshed element list. Call ios_observe again when you need to see the screen
  (images, layout, unlabeled controls) or after animations and loading.
- To type, tap the text field first so it has keyboard focus.
- iOS has no back button: use the "Back"/"Retour" button at the top left, or swipe right from the left edge.
- Open apps with ios_launch (bundle IDs from ios_apps), e.g. com.apple.Preferences for Settings.
- Never confirm purchases, deletions, payments or messages to real people unless the user asked for it.
"""

server = MCPServer("ghosthand", instructions=INSTRUCTIONS)

# Elements from each device's latest observation: [index] in a tap refers to what the model last saw.
_last_elements: dict[str, list[Element]] = {}

READ_ONLY = ToolAnnotations(readOnlyHint=True)
REMOVES_DATA = ToolAnnotations(destructiveHint=True)


def _device(selector: str | None) -> Device:
    try:
        return Device.connect(selector, start_runner=True)
    except GhosthandError as error:
        raise ToolError(str(error)) from error


def _call(action):
    try:
        return action()
    except GhosthandError as error:
        raise ToolError(str(error)) from error


def _snapshot(dev: Device, screen_text: bool = True) -> tuple[str, list[Element]]:
    seen = _call(lambda: dev.observe(screen_text=screen_text))
    tree, screen, elements = seen.tree, seen.screen, seen.elements
    _last_elements[dev.target.udid] = elements
    orientation = screen["orientation"]
    if orientation == "unknown":  # XCUIDevice often doesn't report it
        orientation = "portrait" if screen["height"] >= screen["width"] else "landscape"
    header = (f"App: {tree.get('bundleId', '?')} | screen {screen['width']:.0f}x{screen['height']:.0f} pt, "
              f"{orientation} | device: {dev.target.name}")
    if tree.get("locked"):
        header += f"\nWARNING: {LOCKED_MESSAGE} Ask the user to unlock it."
    return f"{header}\n{render(elements)}", elements


def _after_action(dev: Device, done: str) -> str:
    _call(dev.settle)
    listing, _ = _snapshot(dev)
    return f"{done}\n\nScreen now:\n{listing}"


@server.tool(annotations=READ_ONLY, structured_output=False)
def ios_devices() -> str:
    """List simulators and real iPhones, and which ones are ready (booted / reachable)."""
    targets = _call(list_targets)
    lines = [f"{'READY' if t.booted else 'off  '}  {t.kind:<9} {t.name} ({t.runtime}) {t.udid}"
             for t in sorted(targets, key=lambda t: (not t.booted, t.kind, t.name))]
    return "\n".join(lines) or "No simulators. Install one with `xcodebuild -downloadPlatform iOS`."


@server.tool(structured_output=False)
def ios_boot(device: str) -> str:
    """Get a target ready: boot a simulator (name like "iPhone 17", or UDID) or pick an iPhone, then start
    the automation runner on it.

    The first start compiles the runner (a minute or two). On an iPhone it must be unlocked, and the very
    first time the user must trust the developer certificate in Settings > General > VPN & Device Management.
    """
    target = _call(lambda: resolve_target(device))
    if target.kind == "simulator":
        _call(lambda: simctl.boot(target.udid))
    state = _call(lambda: runner.start(target))
    return f"{target.name} ready, runner at {state.base_url}."


@server.tool(annotations=READ_ONLY, structured_output=False)
def ios_observe(screenshot: bool = True, annotate: bool = True, read_text: bool = True,
                device: str | None = None) -> list:
    """See the screen: numbered list of visible elements, plus a screenshot.

    Args:
        screenshot: Include a screenshot (scaled to points, so pixel = tap coordinate).
        annotate: Draw element indexes on the screenshot.
        read_text: Also list text read off the screen that the accessibility tree misses (web content,
            custom-drawn views), marked "read from screen". About 0.3 s more.
        device: Simulator name or UDID; defaults to the only booted one.
    """
    dev = _device(device)
    listing, elements = _snapshot(dev, screen_text=read_text)
    if not screenshot:
        return [listing]
    screen = _call(dev.client.screen)
    png = _call(lambda: dev.client.screenshot(fast=True))
    jpeg = observe.prepare(png, screen["width"], screen["height"], elements if annotate else None)
    return [listing, Image(data=jpeg, format="jpeg")]


def _element_now(dev, index: int, nothing: str):
    """Element [index] of the latest observation, and where it is now: refuses one that is gone or covered."""
    elements = _last_elements.get(dev.target.udid) or _snapshot(dev)[1]
    if not 0 <= index < len(elements):
        raise ToolError(f"No element [{index}] in the latest observation ({len(elements)} elements). "
                        "Call ios_observe.")
    element = elements[index]
    current = relocate(element, _call(dev.elements))
    if current is None:
        raise ToolError(f"{element.describe()} is no longer on screen; {nothing}. Call ios_observe.")
    if error := covered_error(current):
        raise ToolError(f"{error}.")
    return element, current


@server.tool(structured_output=False)
def ios_tap(index: int | None = None, x: float | None = None, y: float | None = None,
            hold_seconds: float = 0.0, double: bool = False, device: str | None = None) -> str:
    """Tap an element by [index] from the latest observation, or a point (x, y) in points.

    Args:
        index: Element index from the latest ios_observe or action result.
        x: Horizontal position in points (with y, instead of index).
        y: Vertical position in points.
        hold_seconds: Press duration for a long press (e.g. 1.0); 0 for a normal tap.
        double: Double tap (zoom a photo or a map, select a word).
        device: Simulator name or UDID.
    """
    dev = _device(device)
    if double and hold_seconds:
        raise ToolError("A tap is either held (hold_seconds) or double, not both.")
    taps = 2 if double else 1
    hold = hold_seconds or None
    verb = "Double-tapped" if double else "Tapped"
    if index is not None:
        element, current = _element_now(dev, index, "nothing was tapped")
        _call(lambda: dev.client.tap(*current.center, hold, taps=taps))
        note = " (it had moved; tapped its new position)" if moved(element, current) else ""
        return _after_action(dev, f"{verb} {element.describe()}{note}")
    elements = _last_elements.get(dev.target.udid) or _snapshot(dev)[1]
    if x is None or y is None:
        raise ToolError("Give either index, or both x and y.")
    before, after = element_at(elements, x, y), element_at(_call(dev.elements), x, y)
    if point_changed(before, after):
        now = after.describe() if after else "nothing listed"
        raise ToolError(f"The screen changed at ({x:.0f}, {y:.0f}): it was {before.describe()}, now {now}; "
                        "nothing was tapped. Call ios_observe.")
    _call(lambda: dev.client.tap(x, y, hold, taps=taps))
    return _after_action(dev, f"{verb} ({x:.0f}, {y:.0f})")


@server.tool(structured_output=False)
def ios_adjust(index: int, value: str, device: str | None = None) -> str:
    """Set a picker wheel (time, date, list) to one of its rows, or a slider to a position. Exact, where
    swiping a wheel or slider lands on a value only by luck.

    Args:
        index: Element index of a PickerWheel or Slider from the latest observation.
        value: For a wheel, its row, or a number or the start of it ("7" for "7 minutes", "dec" for
            "December"), in any language; an error lists the rows.
            For a slider, a number from 0 (left) to 1 (right).
        device: Simulator name or UDID.
    """
    dev = _device(device)
    element, current = _element_now(dev, index, "nothing was changed")
    try:
        target = adjust_value(current, value)
    except ValueError as error:
        raise ToolError(f"{error}.") from error
    new = _call(lambda: dev.client.adjust(*current.center, target))
    return _after_action(dev, f'Set {element.describe()} to "{new}"')


@server.tool(structured_output=False)
def ios_diagnose(since_minutes: float = 10, bundle_id: str | None = None, device: str | None = None) -> str:
    """What went wrong inside apps: crash reports (exception and top of the crashed thread), and with
    bundle_id that app's error and fault logs. Call it when an app closes by itself or misbehaves.

    Args:
        since_minutes: How far back to look.
        bundle_id: Only this app's crashes, plus its error logs. On an iPhone the log is live only: its
            errors come from an ios_logs capture started before the problem.
        device: Simulator name or UDID.
    """
    from datetime import datetime, timedelta, timezone

    from . import diagnostics
    target = _call(lambda: resolve_target(device))  # no runner needed: reports and logs live outside the app
    start = datetime.now(timezone.utc) - timedelta(minutes=since_minutes)
    return _call(lambda: diagnostics.report(target, start, bundle_id))


@server.tool(structured_output=False)
def ios_logs(action: Literal["start", "read", "stop"], bundle_id: str | None = None, process: str | None = None,
             errors_only: bool = False, limit: int = 60, device: str | None = None) -> str:
    """The device's live log (an iPhone's too, without root). Logs are live only: start a capture, make the
    behavior happen (tap, launch…), then read it. Each message is shown once with its count, newest last.

    Args:
        action: start (keeps reading in the background), read (what came since the start), stop (read, then end).
        bundle_id: Only this app's lines (its executable's).
        process: Only this process's lines, by name (e.g. "SpringBoard"), when bundle_id does not fit.
        errors_only: Only errors and faults.
        limit: At most this many distinct messages, the most recent.
        device: Simulator name or UDID.
    """
    from . import device_logs
    target = _call(lambda: resolve_target(device))
    if action == "start":
        capture = _call(lambda: device_logs.start_capture(target))
        return f"Reading {target.name}'s log since {capture.started:%H:%M:%S}. Act now, then read it."
    capture = device_logs.running_capture(target.udid)
    if capture is None:
        raise ToolError(f"no log capture on {target.name}: start one with action=start, then make it happen")
    name = process
    if bundle_id:
        name = _call(lambda: list_apps(target)).get(bundle_id, {}).get("CFBundleExecutable")
        if not name:
            raise ToolError(f"{bundle_id} is not installed on {target.name}")
    lines = capture.lines(matches=device_logs.matcher(name, errors_only))
    if action == "stop":
        device_logs.stop_capture(target.udid)
    shown = device_logs.describe(lines, max(1, min(limit, 500)))
    what = f"{len(lines)} lines" + (f" of {name}" if name else "") + (" (errors and faults)" if errors_only else "")
    head = f"{what} since {capture.started:%H:%M:%S}" + (f"; the capture stopped: {capture.error}" if capture.error else "")
    return "\n".join([head + (f", {len(shown)} distinct shown:" if shown else "")] + shown)


class SequenceStep(BaseModel):
    """An element of the latest observation (`index`), or one that appears after the previous step (`label`)."""
    index: int | None = None
    label: str | None = None


@server.tool(structured_output=False)
def ios_tap_sequence(steps: list[SequenceStep], device: str | None = None) -> str:
    """Tap several elements in a row in one call (at most 6), for controls that disappear within
    seconds (video player controls, menus): there is no round trip between taps.

    Args:
        steps: Each step is {"index": n} for an element of the latest observation, or {"label": "..."}
            for an element that appears after the previous step; the device waits up to 3 s for it.
        device: Simulator name or UDID.
    """
    dev = _device(device)
    elements = _last_elements.get(dev.target.udid) or _snapshot(dev)[1]
    try:
        runner_steps = sequence_steps([step.model_dump() for step in steps], elements,
                                      lambda: _call(dev.elements))
    except ValueError as error:
        raise ToolError(f"{error}; nothing was tapped.") from error
    _call(lambda: dev.client.sequence(runner_steps))
    return _after_action(dev, f"Tapped {len(runner_steps)} times")


@server.tool(structured_output=False)
def ios_swipe(direction: Literal["up", "down", "left", "right"] | None = None,
              from_x: float | None = None, from_y: float | None = None,
              to_x: float | None = None, to_y: float | None = None,
              duration: float = 0.3, within_index: int | None = None, device: str | None = None) -> str:
    """Swipe: either a direction from the screen center, or explicit points.

    The direction is the finger's: "up" scrolls content down (reveals what is below).
    To go back in most apps, swipe from x=2 to x=250 at mid-height.

    Args:
        direction: up, down, left or right.
        from_x: Start x in points (with from_y, to_x, to_y instead of direction).
        from_y: Start y in points.
        to_x: End x in points.
        to_y: End y in points.
        duration: Gesture duration in seconds; shorter is a faster fling.
        within_index: With a direction, an element inside the list, sheet or carousel to scroll, so that one
            scrolls rather than what is behind it.
        device: Simulator name or UDID.
    """
    dev = _device(device)
    if direction and within_index is not None:
        element, current = _element_now(dev, within_index, "nothing was scrolled")
        _call(lambda: dev.swipe_direction(direction, within=current))
        return _after_action(dev, f"Swiped {direction} in the view around {element.describe()}")
    if direction:
        _call(lambda: dev.swipe_direction(direction))
        return _after_action(dev, f"Swiped {direction}")
    if None in (from_x, from_y, to_x, to_y):
        raise ToolError("Give a direction, or all of from_x, from_y, to_x, to_y.")
    _call(lambda: dev.client.swipe(from_x, from_y, to_x, to_y, duration))
    return _after_action(dev, f"Swiped ({from_x:.0f},{from_y:.0f}) -> ({to_x:.0f},{to_y:.0f})")


@server.tool(structured_output=False)
def ios_wait_for_text(text: str, gone: bool = False, timeout_seconds: float = 10, device: str | None = None) -> str:
    """Wait until a text shows on screen (a page loaded, "Downloaded"), or with gone until it leaves ("Loading").
    Returns as soon as it happens; it matches any case, accents aside, and text drawn outside the element tree.

    Args:
        text: The text, or part of it.
        gone: Wait for it to leave instead.
        timeout_seconds: Longest wait, up to 30.
        device: Simulator name or UDID.
    """
    dev = _device(device)
    took = _call(lambda: dev.wait_for_text(text, gone=gone, timeout=timeout_seconds))
    return _after_action(dev, f'"{text}" {"left" if gone else "showed"} after {took:.1f} s')


@server.tool(structured_output=False)
def ios_drag(from_index: int | None = None, to_index: int | None = None,
             from_x: float | None = None, from_y: float | None = None,
             to_x: float | None = None, to_y: float | None = None,
             hold_seconds: float = 1.0, device: str | None = None) -> str:
    """Press and hold, move, and drop: reorder a list, move an icon or a calendar event. A swipe only scrolls.

    Args:
        from_index: Element to pick up, from the latest observation (or from_x, from_y).
        to_index: Element whose place it goes to (or to_x, to_y).
        from_x: Start x in points.
        from_y: Start y in points.
        to_x: End x in points.
        to_y: End y in points.
        hold_seconds: How long to hold before moving, so the app picks it up (0.5 to 3).
        device: Simulator name or UDID.
    """
    dev = _device(device)

    def end(index, x, y, which):
        if index is not None:
            element, current = _element_now(dev, index, "nothing was moved")
            return current.center, element.describe()
        if x is None or y is None:
            raise ToolError(f"Give {which}_index, or both {which}_x and {which}_y.")
        return (x, y), f"({x:.0f}, {y:.0f})"

    start, what = end(from_index, from_x, from_y, "from")
    goal, where = end(to_index, to_x, to_y, "to")
    _call(lambda: dev.client.drag(*start, *goal, hold=min(max(hold_seconds, 0.5), 3.0)))
    return _after_action(dev, f"Dragged {what} to {where}")


@server.tool(structured_output=False)
def ios_pinch(scale: float, index: int | None = None, x: float | None = None, y: float | None = None,
              device: str | None = None) -> str:
    """Pinch to zoom a map, a photo or a web page. It zooms the view under the element or point, at the
    view's center; with neither, the middle of the screen.

    Args:
        scale: Above 1 zooms in (2 doubles), below 1 zooms out (0.5 halves); 0.1 to 10.
        index: Element index from the latest observation, inside the view to zoom.
        x: Or a point in points, with y.
        y: Vertical position in points.
        device: Simulator name or UDID.
    """
    if not 0.1 <= scale <= 10:
        raise ToolError("scale must be between 0.1 and 10.")
    dev = _device(device)
    if index is not None:
        point = _element_now(dev, index, "nothing was zoomed")[1].center
    elif x is not None and y is not None:
        point = (x, y)
    else:
        screen = _call(dev.client.screen)
        point = (screen["width"] / 2, screen["height"] / 2)
    _call(lambda: dev.client.pinch(*point, scale))
    return _after_action(dev, f"Zoomed {'in' if scale >= 1 else 'out'} ×{scale:g}")


@server.tool(structured_output=False)
def ios_type(text: str, clear_first: bool = False, index: int | None = None, device: str | None = None) -> str:
    """Type text into a field: the one at `index`, tapped first, or else the one that has keyboard focus.
    Use "\\n" for Return.

    Args:
        text: What to type; "" with clear_first just empties the field.
        clear_first: Erase what the field already holds first (an old search, a wrong value).
        index: The field to tap first, from ios_screen; saves a separate ios_tap.
        device: Simulator name or UDID.
    """
    dev = _device(device)
    if index is not None:
        _element, current = _element_now(dev, index, "nothing was typed")
        _call(lambda: dev.type_into(current, text, clear=clear_first))
    else:
        _call(lambda: dev.client.type_text(text, clear=clear_first))
    done = "Cleared the field" + (f" and typed {text!r}" if text else "") if clear_first else f"Typed {text!r}"
    return _after_action(dev, done)


@server.tool(structured_output=False)
def ios_press(button: Literal["home"], device: str | None = None) -> str:
    """Press a hardware button. "home" goes to the home screen."""
    dev = _device(device)
    _call(lambda: dev.client.press(button))
    return _after_action(dev, f"Pressed {button}")


@server.tool(structured_output=False)
def ios_launch(bundle_id: str, relaunch: bool = False, device: str | None = None) -> str:
    """Open an app by bundle ID (see ios_apps). relaunch=True restarts it from scratch."""
    dev = _device(device)
    result = _call(lambda: dev.client.launch(bundle_id, relaunch))
    return _after_action(dev, f"Launched {bundle_id} ({result['state']})")


@server.tool(structured_output=False)
def ios_terminate(bundle_id: str, device: str | None = None) -> str:
    """Quit an app."""
    dev = _device(device)
    _call(lambda: dev.client.terminate(bundle_id))
    return _after_action(dev, f"Terminated {bundle_id}")


@server.tool(structured_output=False)
def ios_install(path: str, device: str | None = None) -> str:
    """Install or update an app from a .app folder, an .ipa or a .zip on this Mac. A simulator needs a
    simulator build; an iPhone needs a signed device build. Returns the app's bundle ID for ios_launch."""
    target = _call(lambda: resolve_target(device))
    bundle = _call(lambda: apps.install(target, path))
    runner.refresh_known_apps(target)
    return f"Installed {bundle.name} ({bundle.bundle_id}) on {target.name}"


@server.tool(annotations=REMOVES_DATA, structured_output=False)
def ios_uninstall(bundle_id: str, device: str | None = None) -> str:
    """Remove an app and all its data. Refused for system apps and for Ghosthand's runner."""
    target = _call(lambda: resolve_target(device))
    name = _call(lambda: apps.uninstall(target, bundle_id))
    runner.refresh_known_apps(target)
    return f"Removed {name} from {target.name}"


@server.tool(annotations=REMOVES_DATA, structured_output=False)
def ios_reset_app(bundle_id: str, device: str | None = None) -> str:
    """Simulators only: make an app's next launch a first launch (same build, data erased, permission
    prompts asked again). On an iPhone, use ios_uninstall then ios_install."""
    target = _call(lambda: resolve_target(device))
    name = _call(lambda: apps.reset(target, bundle_id))
    return f"Reset {name}: its next launch is a first launch"


@server.tool(structured_output=False)
def ios_rotate(orientation: Literal["portrait", "landscape", "landscape-left", "landscape-right", "upside-down"],
               device: str | None = None) -> str:
    """Turn the device. Apps that only support portrait (the Home Screen on most iPhones) stay upright."""
    name = _call(lambda: settings.orientation(orientation))
    dev = _device(device)
    _call(lambda: dev.client.set_orientation(name))
    return _after_action(dev, f"Turned to {orientation}.{settings.rotation_note(name, _call(dev.client.screen))}")


@server.tool(structured_output=False)
def ios_set_location(latitude: float | None = None, longitude: float | None = None, clear: bool = False,
                     device: str | None = None) -> str:
    """Make apps see the device at a place (decimal degrees), e.g. to test a map or a store finder.
    clear=True returns to the device's own position. Apps still need their location permission."""
    dev = _device(device)
    if clear:
        _call(dev.client.clear_location)
        return "No simulated location: apps see the device's own position again"
    if latitude is None or longitude is None:
        raise ToolError("give latitude and longitude, or clear=True")
    lat, lon = _call(lambda: settings.coordinates(f"{latitude},{longitude}"))
    _call(lambda: dev.client.set_location(lat, lon))
    return f"Apps now see the device at {lat}, {lon}"


@server.tool(structured_output=False)
def ios_clipboard(text: str | None = None, device: str | None = None) -> str:
    """Simulators: read the clipboard, or put text on it (to paste it later, or to test an app's paste).
    Not available on iPhones, where iOS keeps the clipboard to the app in front: use ios_type there."""
    target = _call(lambda: resolve_target(device))
    _call(lambda: settings.require_clipboard(target.kind))
    dev = _device(device)
    if text is None:
        content = _call(dev.client.clipboard)
        return content if content is not None else "(the clipboard holds no text)"
    _call(lambda: dev.client.set_clipboard(text))
    return "Copied to the device's clipboard"


@server.tool(structured_output=False)
def ios_record_screen(action: Literal["start", "stop"], path: str | None = None, device: str | None = None) -> str:
    """Record a simulator's screen to a video file: start, do things, stop. Not available on iPhones."""
    target = _call(lambda: resolve_target(device))
    if action == "start":
        started = _call(lambda: recording.start(target, path))
        return f"Recording {target.name} to {started.path}"
    saved, seconds = _call(lambda: recording.stop(target))
    return f"Saved {seconds:.0f} s of video to {saved}"


@server.tool(annotations=READ_ONLY, structured_output=False)
def ios_apps(device: str | None = None) -> str:
    """List installed apps: bundle ID and display name."""
    target = _call(lambda: resolve_target(device))
    installed = _call(lambda: list_apps(target))
    return "\n".join(
        f"{bundle_id}  {info.get('CFBundleDisplayName') or info.get('CFBundleName') or ''}".rstrip()
        for bundle_id, info in sorted(installed.items())
    )


@server.tool(structured_output=False)
def ios_open_url(url: str, device: str | None = None) -> str:
    """Open a URL or deep link (https://…, maps://…, app schemes)."""
    dev = _device(device)
    before = _call(dev.client.health)["currentApp"]
    _call(lambda: dev.client.open_url(url))
    # The app switch animates for a second or more; wait for it rather than guess.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and _call(dev.client.health)["currentApp"] == before:
        time.sleep(0.3)
    return _after_action(dev, f"Opened {url}")


_tasks = TaskManager()


def _task_report(task: Task, last_steps: int = 5) -> str:
    lines = [f"Task {task.run_id} on {task.device}: {task.status}", f"Goal: {task.task}"]
    if task.result:
        lines.append(f"Result: {task.result.summary}")
        lines.append(f"{len(task.result.steps)} steps in {task.result.seconds}s, trace: {task.result.trace_dir}")
    elif task.error:
        lines.append(f"Error: {task.error}")
    if task.steps:
        lines.append(f"Last steps ({len(task.steps)} so far):")
        for step in task.steps[-last_steps:]:
            lines.append(f"  {step.number}. {step.action} -> {step.outcome} | {step.reason}")
    return "\n".join(lines)


@server.tool(structured_output=False)
def ios_run_task(task: str, max_steps: int = 30, wait_seconds: float = 0,
                 mode: Literal["fast", "reliable"] = "fast", device: str | None = None) -> str:
    """Hand a whole task to the built-in agent (Claude via the Anthropic API) instead of driving step by step.

    It runs in the background; poll with ios_task_status. Needs ANTHROPIC_API_KEY (or `ant auth login`)
    in the server's environment.

    Args:
        task: What to do, in plain language, e.g. "Turn on dark mode in Settings".
        max_steps: Step budget before giving up, 1 to 100.
        wait_seconds: Block up to this long for the result (0 returns immediately).
        mode: "fast" acts directly; "reliable" plans checkpoints and has each one verified (slower, surer).
        device: Simulator name or UDID.
    """
    dev = _device(device)
    try:
        entry = _tasks.start(task, dev, max_steps=max_steps, mode=mode)
    except (RuntimeError, ValueError, GhosthandError) as error:
        raise ToolError(str(error)) from error
    if wait_seconds > 0 and entry.thread:
        entry.thread.join(timeout=min(wait_seconds, 600))
    return _task_report(entry)


@server.tool(annotations=READ_ONLY, structured_output=False)
def ios_task_status(task_id: str | None = None) -> str:
    """Status and latest steps of an agent task; without task_id, a list of all tasks."""
    if task_id is None:
        tasks = _tasks.all()
        return "\n".join(f"{t.run_id}  {t.status:<10} {t.task}" for t in tasks) or "No tasks yet."
    entry = _tasks.get(task_id)
    if entry is None:
        raise ToolError(f"Unknown task {task_id!r}.")
    return _task_report(entry, last_steps=10)


@server.tool(structured_output=False)
def ios_task_cancel(task_id: str) -> str:
    """Stop an agent task after its current step."""
    entry = _tasks.get(task_id)
    if entry is None:
        raise ToolError(f"Unknown task {task_id!r}.")
    entry.cancel.set()
    return f"Cancelling {task_id}; it stops after the current step."


def serve() -> None:
    # One INFO line per runner request would drown the server's own logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    server.run("stdio")
