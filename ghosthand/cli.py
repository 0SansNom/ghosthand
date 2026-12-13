import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Optional

import typer

from . import apps as apps_module
from . import recording, settings
from . import physical, runner, simctl
from .device import Device
from .errors import GhosthandError
from .paths import IN_CHECKOUT, PROJECT_ROOT, RUNNER_PROJECT
from .targets import list_apps, list_targets, resolve_target
from .tree import render

app = typer.Typer(help="Drive an iOS Simulator or an iPhone through the Ghosthand runner.", no_args_is_help=True)
runner_app = typer.Typer(help="Manage the XCUITest runner on the device.", no_args_is_help=True)
app.add_typer(runner_app, name="runner")
mcp_app = typer.Typer(help="MCP server for Claude Code and other clients.", no_args_is_help=True)
app.add_typer(mcp_app, name="mcp")
bench_app = typer.Typer(help="Benchmark the agent on a simulator, scored by the device's real state.",
                        no_args_is_help=True)
app.add_typer(bench_app, name="bench")
key_app = typer.Typer(help="The Anthropic API key the agent uses, kept in the macOS Keychain.", no_args_is_help=True)
app.add_typer(key_app, name="key")
record_app = typer.Typer(help="Record a simulator's screen to a video file.", no_args_is_help=True)
app.add_typer(record_app, name="record")

DeviceOption = Annotated[
    Optional[str],
    typer.Option("--device", "-d", help="Simulator or iPhone name or UDID "
                                        "(default: the only booted simulator, else the only reachable iPhone)."),
]


def _fail(message: str) -> None:
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


def _hint(message: str) -> None:
    typer.secho(f"→ {message}", fg=typer.colors.YELLOW)


def _device(selector: str | None) -> Device:
    try:
        return Device.connect(selector, start_runner=True, on_wait=_hint)
    except GhosthandError as error:
        _fail(str(error))


def _guard(action):
    try:
        return action()
    except GhosthandError as error:
        _fail(str(error))


@app.command()
def devices() -> None:
    """List simulators and iPhones."""
    for target in sorted(_guard(list_targets), key=lambda t: (t.kind, not t.booted, t.runtime, t.name)):
        if target.kind == "simulator":
            marker = typer.style("● booted   ", fg=typer.colors.GREEN) if target.booted else "  shutdown "
        else:
            marker = typer.style("● reachable", fg=typer.colors.GREEN) if target.booted else "  offline  "
        kind = "iPhone" if target.kind == "device" else "sim"
        typer.echo(f"{marker} {kind:<6} {target.name:<24} {target.runtime:<10} {target.udid}")


@app.command()
def boot(device: Annotated[str, typer.Argument(help="Simulator name or UDID.")]) -> None:
    """Boot a simulator and open the Simulator app."""
    target = _guard(lambda: resolve_target(device))
    if target.kind != "simulator":
        _fail(f"{target.name} is a real iPhone: nothing to boot, run `ghosthand runner start -d \"{target.name}\"`.")
    _guard(lambda: simctl.boot(target.udid))
    typer.echo(f"{target.name} booted ({target.udid})")


@runner_app.command("build")
def runner_build(device: DeviceOption = None) -> None:
    """Build (and sign, for an iPhone) the runner."""
    target = _guard(lambda: resolve_target(device))
    typer.echo(f"Building the runner for {target.name}… (1-2 minutes the first time)")
    path = _guard(lambda: runner.build(target))
    typer.echo(f"OK: {path}")


@runner_app.command("start")
def runner_start(device: DeviceOption = None) -> None:
    """Start the runner on the device, building it if needed."""
    target = _guard(lambda: resolve_target(device))
    typer.echo(f"Starting the runner on {target.name}…")
    state = _guard(lambda: runner.start(target, on_wait=_hint))
    typer.echo(f"Runner ready at {state.base_url} (log: {state.log})")


@runner_app.command("stop")
def runner_stop(device: DeviceOption = None) -> None:
    """Stop the runner."""
    target = _guard(lambda: resolve_target(device))
    typer.echo("Runner stopped." if runner.stop(target.udid) else "No runner running.")


@runner_app.command("status")
def runner_status(device: DeviceOption = None) -> None:
    """Check that the runner answers."""
    target = _guard(lambda: resolve_target(device))
    state = runner.load_state(target.udid)
    if state is None:
        _fail("No runner started.")
    health = _guard(runner.client_for(target.udid, timeout=5.0).health)
    typer.echo(f"Runner OK at {state.base_url}, current app: {health['currentApp']}")


@app.command()
def tree(
    device: DeviceOption = None,
    raw: Annotated[bool, typer.Option(help="Print the raw tree as JSON.")] = False,
    bundle_id: Annotated[Optional[str], typer.Option(help="App to inspect (default: foreground app).")] = None,
    text: Annotated[bool, typer.Option(help="Add text read off the screen that the tree misses.")] = False,
) -> None:
    """Print the visible elements, numbered."""
    dev = _device(device)
    if _guard(dev.client.health).get("locked"):
        _hint("The iPhone is locked: unlock it, and set Display & Brightness > Auto-Lock to Never.")
    if raw:
        typer.echo(json.dumps(_guard(lambda: dev.client.tree(bundle_id)), indent=2, ensure_ascii=False))
    else:
        typer.echo(render(_guard(lambda: dev.observe(screen_text=text, bundle_id=bundle_id).elements)))


@app.command()
def screenshot(
    output: Annotated[Path, typer.Argument(help="Output PNG file (full resolution).")] = Path("screenshot.png"),
    device: DeviceOption = None,
) -> None:
    """Save a screenshot."""
    dev = _device(device)
    output.write_bytes(_guard(dev.client.screenshot))
    typer.echo(f"Saved {output}")


@app.command()
def tap(
    x: Annotated[Optional[float], typer.Argument()] = None,
    y: Annotated[Optional[float], typer.Argument()] = None,
    index: Annotated[Optional[int], typer.Option("--index", "-i", help="Element number (see `tree`).")] = None,
    hold: Annotated[float, typer.Option(help="Press duration in seconds (long press).")] = 0.0,
    double: Annotated[bool, typer.Option("--double", help="Double tap (zoom a photo or a map, select a word).")] = False,
    device: DeviceOption = None,
) -> None:
    """Tap an element (--index) or a point in points."""
    if double and hold:
        _fail("A tap is either held (--hold) or double (--double), not both.")
    taps = 2 if double else 1
    verb = "Double-tapped" if double else "Tapped"
    dev = _device(device)
    if index is not None:
        element = _guard(lambda: dev.tap_element(index, hold or None, taps=taps))
        typer.echo(f"{verb} {element.describe()}")
    elif x is not None and y is not None:
        _guard(lambda: dev.client.tap(x, y, hold or None, taps=taps))
        typer.echo(f"{verb} ({x:.0f}, {y:.0f})")
    else:
        _fail("Give either --index N or X Y.")


@app.command()
def logs(
    app_id: Annotated[Optional[str], typer.Option("--app", help="Only this app's lines (bundle id).")] = None,
    process: Annotated[Optional[str], typer.Option(help="Only this process's lines, by name.")] = None,
    errors: Annotated[bool, typer.Option("--errors", help="Only errors and faults.")] = False,
    seconds: Annotated[Optional[float], typer.Option(help="Stop after this long. Default: until Ctrl-C.")] = None,
    device: DeviceOption = None,
) -> None:
    """Follow the device's live log, an iPhone's too (no root, nothing installed on it)."""
    import time

    from . import device_logs
    target = _guard(lambda: resolve_target(device))
    name = process
    if app_id:
        name = _guard(lambda: list_apps(target)).get(app_id, {}).get("CFBundleExecutable")
        if not name:
            _fail(f"{app_id} is not installed on {target.name}")
    keep = device_logs.matcher(name, errors)
    capture = _guard(lambda: device_logs.Capture(target).start())
    typer.echo(f"Following {target.name}'s log" + (f" for {name}" if name else "") + " (Ctrl-C to stop)…", err=True)
    shown = 0
    end = time.monotonic() + seconds if seconds else None
    try:
        while capture.running and (end is None or time.monotonic() < end):
            time.sleep(0.3)
            lines, shown = capture.new_lines(shown)
            for line in lines:
                if keep(line):
                    typer.echo(line.describe(chars=2000))
    except KeyboardInterrupt:
        pass
    finally:
        capture.stop()
    if capture.error:
        _fail(capture.error)


@app.command()
def diagnose(
    since: Annotated[float, typer.Option(help="Minutes to look back.")] = 10,
    app_id: Annotated[Optional[str], typer.Option("--app", help="Only this bundle id; also shows its error logs "
                                                               "(on an iPhone: see `ghosthand logs`).")] = None,
    device: DeviceOption = None,
) -> None:
    """Crash reports, and an app's error logs, from the last minutes."""
    from datetime import datetime, timedelta, timezone

    from . import diagnostics
    target = _guard(lambda: resolve_target(device))
    start = datetime.now(timezone.utc) - timedelta(minutes=since)
    typer.echo(_guard(lambda: diagnostics.report(target, start, app_id)))


@app.command()
def adjust(
    index: Annotated[int, typer.Option("--index", "-i", help="Number of a PickerWheel or Slider (see `tree`).")],
    value: Annotated[str, typer.Argument(help="A wheel's row, or its number (7 for \"7 minutes\"), or a slider position from 0 to 1.")],
    device: DeviceOption = None,
) -> None:
    """Set a picker wheel or a slider exactly."""
    dev = _device(device)
    element, new = _guard(lambda: dev.adjust_element(index, value))
    typer.echo(f'Set {element.describe()} to "{new}"')


@app.command()
def swipe(
    direction: Annotated[str, typer.Argument(help="up, down, left or right (finger direction).")],
    within: Annotated[Optional[int], typer.Option("--within", help="Scroll the list or panel around element N.")] = None,
    device: DeviceOption = None,
) -> None:
    """Swipe from the screen center, or inside the list or panel around an element (--within)."""
    dev = _device(device)
    if within is None:
        _guard(lambda: dev.swipe_direction(direction))
        typer.echo(f"Swiped {direction}")
        return
    element = _guard(lambda: dev.element(within))
    _guard(lambda: dev.swipe_direction(direction, within=element))
    typer.echo(f"Swiped {direction} in the view around {element.describe()}")


@app.command("wait-for")
def wait_for(
    text: Annotated[str, typer.Argument(help="The text, or part of it (any case, accents aside).")],
    gone: Annotated[bool, typer.Option("--gone", help="Wait for it to leave the screen instead.")] = False,
    timeout: Annotated[float, typer.Option(help="Longest wait in seconds, up to 30.")] = 10.0,
    device: DeviceOption = None,
) -> None:
    """Wait until a text shows on screen, or leaves it (--gone)."""
    dev = _device(device)
    took = _guard(lambda: dev.wait_for_text(text, gone=gone, timeout=timeout))
    typer.echo(f'"{text}" {"left" if gone else "showed"} after {took:.1f} s')


@app.command()
def drag(
    from_x: Annotated[Optional[float], typer.Argument()] = None,
    from_y: Annotated[Optional[float], typer.Argument()] = None,
    to_x: Annotated[Optional[float], typer.Argument()] = None,
    to_y: Annotated[Optional[float], typer.Argument()] = None,
    from_index: Annotated[Optional[int], typer.Option("--from", help="Element to pick up (see `tree`).")] = None,
    to_index: Annotated[Optional[int], typer.Option("--to", help="Element whose place it goes to.")] = None,
    hold: Annotated[float, typer.Option(help="Seconds to hold before moving, so the app picks it up.")] = 1.0,
    device: DeviceOption = None,
) -> None:
    """Press and hold, move and drop: reorder a list, move an icon. `drag --from 3 --to 7` or `drag X1 Y1 X2 Y2`."""
    dev = _device(device)
    points = [from_x, from_y, to_x, to_y]
    if from_index is not None and to_index is not None:
        start, goal = _guard(lambda: (dev.element(from_index), dev.element(to_index)))
        _guard(lambda: dev.client.drag(*start.center, *goal.center, hold=hold))
        typer.echo(f"Dragged {start.describe()} to {goal.describe()}")
    elif None not in points:
        _guard(lambda: dev.client.drag(*points, hold=hold))
        typer.echo(f"Dragged ({from_x:.0f}, {from_y:.0f}) to ({to_x:.0f}, {to_y:.0f})")
    else:
        _fail("Give --from N --to M, or X1 Y1 X2 Y2.")


@app.command()
def pinch(
    scale: Annotated[float, typer.Argument(help="Above 1 zooms in (2 doubles), below 1 zooms out (0.5).")],
    index: Annotated[Optional[int], typer.Option("--index", "-i", help="An element inside the view to zoom.")] = None,
    device: DeviceOption = None,
) -> None:
    """Pinch to zoom a map, a photo or a web page (the middle of the screen without --index)."""
    if not 0.1 <= scale <= 10:
        _fail("The scale must be between 0.1 and 10.")
    dev = _device(device)
    if index is not None:
        point = _guard(lambda: dev.element(index)).center
    else:
        screen = _guard(dev.client.screen)
        point = (screen["width"] / 2, screen["height"] / 2)
    _guard(lambda: dev.client.pinch(*point, scale))
    typer.echo(f"Zoomed {'in' if scale >= 1 else 'out'} ×{scale:g}")


@app.command("type")
def type_text(
    text: Annotated[str, typer.Argument(help='What to type; "" with --clear just empties the field.')],
    clear: Annotated[bool, typer.Option("--clear", help="Erase what the field holds first.")] = False,
    index: Annotated[Optional[int], typer.Option("--index", "-i", help="Tap field N first, then type.")] = None,
    device: DeviceOption = None,
) -> None:
    """Type into the focused text field, or into field N (-i N), tapped first."""
    dev = _device(device)
    if index is not None:
        element = _guard(lambda: dev.element(index))
        _guard(lambda: dev.type_into(element, text, clear=clear))
    else:
        _guard(lambda: dev.client.type_text(text, clear=clear))
    typer.echo("Cleared and typed." if clear and text else "Cleared." if clear else "Typed.")


@app.command()
def press(button: Annotated[str, typer.Argument(help="home (volumeUp/volumeDown on a real iPhone).")],
          device: DeviceOption = None) -> None:
    """Press a hardware button."""
    dev = _device(device)
    _guard(lambda: dev.client.press(button))
    typer.echo(f"Pressed {button}.")


@app.command()
def launch(
    bundle_id: str,
    relaunch: Annotated[bool, typer.Option(help="Restart the app if it is already running.")] = False,
    device: DeviceOption = None,
) -> None:
    """Open an app by bundle ID (e.g. com.apple.Preferences)."""
    dev = _device(device)
    result = _guard(lambda: dev.client.launch(bundle_id, relaunch))
    typer.echo(f"{bundle_id}: {result['state']}")


@app.command()
def apps(device: DeviceOption = None) -> None:
    """List installed apps."""
    target = _guard(lambda: resolve_target(device))
    installed = _guard(lambda: list_apps(target))
    for bundle_id, info in sorted(installed.items()):
        name = info.get("CFBundleDisplayName") or info.get("CFBundleName") or ""
        typer.echo(f"{bundle_id:<45} {name}")


@app.command()
def install(
    path: Annotated[Path, typer.Argument(help="A .app folder, an .ipa, or a .zip of a .app.")],
    device: DeviceOption = None,
) -> None:
    """Install or update an app (a simulator build on a simulator, a signed build on an iPhone)."""
    target = _guard(lambda: resolve_target(device))
    bundle = _guard(lambda: apps_module.install(target, path))
    runner.refresh_known_apps(target)
    typer.echo(f"Installed {bundle.name} ({bundle.bundle_id}) on {target.name}.")


@app.command()
def uninstall(bundle_id: str, device: DeviceOption = None) -> None:
    """Remove an app and its data. System apps and Ghosthand's runner are refused."""
    target = _guard(lambda: resolve_target(device))
    name = _guard(lambda: apps_module.uninstall(target, bundle_id))
    runner.refresh_known_apps(target)
    typer.echo(f"Removed {name} from {target.name}.")


@app.command()
def reset(bundle_id: str, device: DeviceOption = None) -> None:
    """Start an app from scratch on a simulator: same build, no data, permissions asked again."""
    target = _guard(lambda: resolve_target(device))
    name = _guard(lambda: apps_module.reset(target, bundle_id))
    typer.echo(f"Reset {name} on {target.name}: its next launch is a first launch.")


@app.command()
def rotate(
    orientation: Annotated[str, typer.Argument(help="portrait, landscape, landscape-left, landscape-right or upside-down.")],
    device: DeviceOption = None,
) -> None:
    """Turn the device."""
    name = _guard(lambda: settings.orientation(orientation))
    dev = _device(device)
    _guard(lambda: dev.client.set_orientation(name))
    typer.echo(f"Turned to {orientation}.{settings.rotation_note(name, _guard(dev.client.screen))}")


# ignore_unknown_options: a negative latitude such as -33.8688,151.2093 is a value, not an option
@app.command(context_settings={"ignore_unknown_options": True})
def location(
    coordinates: Annotated[Optional[str], typer.Argument(help="latitude,longitude, e.g. 48.8584,2.2945.")] = None,
    clear: Annotated[bool, typer.Option("--clear", help="Stop simulating: back to the real position.")] = False,
    device: DeviceOption = None,
) -> None:
    """Simulate where the device is, while the runner runs. No argument: show the simulated location."""
    point = _guard(lambda: settings.coordinates(coordinates)) if coordinates else None
    dev = _device(device)
    if clear:
        _guard(dev.client.clear_location)
        typer.echo("No simulated location: apps see the device's own position again.")
    elif point:
        _guard(lambda: dev.client.set_location(*point))
        typer.echo(f"Apps now see the device at {point[0]}, {point[1]}.")
    else:
        now = _guard(dev.client.location)
        typer.echo(f"Simulated: {now['latitude']}, {now['longitude']}" if now["simulated"] else "No simulated location.")


@app.command()
def clipboard(
    text: Annotated[Optional[str], typer.Argument(help="Text to put on the clipboard. None: print what is on it.")] = None,
    device: DeviceOption = None,
) -> None:
    """Read or set a simulator's clipboard."""
    target = _guard(lambda: resolve_target(device))
    _guard(lambda: settings.require_clipboard(target.kind))
    dev = _device(device)
    if text is None:
        content = _guard(dev.client.clipboard)
        typer.echo(content if content is not None else "(the clipboard holds no text)")
    else:
        _guard(lambda: dev.client.set_clipboard(text))
        typer.echo("Copied to the device's clipboard.")


@record_app.command("start")
def record_start(
    path: Annotated[Optional[Path], typer.Argument(help="A .mp4 or .mov file. Default: in ~/.ghosthand/recordings.")] = None,
    device: DeviceOption = None,
) -> None:
    """Start recording a simulator's screen; it goes on until `record stop`."""
    target = _guard(lambda: resolve_target(device))
    started = _guard(lambda: recording.start(target, path))
    typer.echo(f"Recording {target.name} to {started.path}. Stop with `ghosthand record stop`.")


@record_app.command("stop")
def record_stop(device: DeviceOption = None) -> None:
    """Stop the recording and finish the video file."""
    target = _guard(lambda: resolve_target(device))
    path, seconds = _guard(lambda: recording.stop(target))
    typer.echo(f"Saved {seconds:.0f} s of video to {path}")


@app.command("quit")
def quit_app(bundle_id: str, device: DeviceOption = None) -> None:
    """Quit an app (it stays installed with its data)."""
    dev = _device(device)
    _guard(lambda: dev.client.terminate(bundle_id))
    typer.echo(f"Quit {bundle_id}.")


@app.command()
def doctor() -> None:
    """Check prerequisites."""
    checks = []
    xcode = subprocess.run(["xcodebuild", "-version"], capture_output=True, text=True)
    checks.append(("Xcode", xcode.returncode == 0, xcode.stdout.splitlines()[0] if xcode.stdout else xcode.stderr.strip()))
    try:
        sims = simctl.list_simulators()
        booted = [s.name for s in sims if s.booted]
        checks.append(("Simulators", bool(sims), f"{len(sims)} available, booted: {', '.join(booted) or 'none'}"))
    except GhosthandError as error:
        checks.append(("Simulators", False, str(error)))
    iphones = physical.list_devices()
    for phone in iphones:
        ok = phone.booted and phone.developer_mode == "enabled"
        detail = f"{phone.runtime}, {phone.transport or 'not connected'}, developer mode: {phone.developer_mode or '?'}"
        checks.append((f"iPhone {phone.name}", ok, detail))
    team = physical.signing_team()
    checks.append(("Signing team", team is not None or not iphones,
                   team or "add your Apple ID in Xcode > Settings > Accounts (needed for an iPhone)"))
    checks.append(("Runner project", RUNNER_PROJECT.exists(), str(RUNNER_PROJECT)))
    for kind in ("simulator", "device"):
        built = runner.find_xctestrun(runner.products_dir(kind))
        label = "Simulator runner" if kind == "simulator" else "iPhone runner"
        checks.append((label, built is not None, str(built) if built else "built on first `runner start`"))
    checks.append(("XcodeGen (optional)", shutil.which("xcodegen") is not None, "to edit Runner/project.yml"))

    for name, ok, detail in checks:
        mark = typer.style("✓", fg=typer.colors.GREEN) if ok else typer.style("✗", fg=typer.colors.RED)
        typer.echo(f"{mark} {name:<22} {detail}")


@app.command()
def run(
    task: Annotated[str, typer.Argument(help="What to do, in plain language.")],
    max_steps: Annotated[int, typer.Option(help="Step budget.")] = 30,
    model: Annotated[Optional[str], typer.Option(help="Claude model (default: claude-opus-5-5).")] = None,
    effort: Annotated[Optional[str], typer.Option(help="low, medium, high… (default: low).")] = None,
    mode: Annotated[str, typer.Option(help="fast (direct) or reliable (plan + verified checkpoints).")] = "fast",
    device: DeviceOption = None,
) -> None:
    """Hand a whole task to the agent (needs ANTHROPIC_API_KEY)."""
    from .agent import Agent
    from .llm import DEFAULT_EFFORT, DEFAULT_MODEL, Claude, LLMError

    dev = _device(device)
    try:
        llm = Claude(model or DEFAULT_MODEL, effort or DEFAULT_EFFORT)
    except LLMError as error:
        _fail(str(error))

    def show(step) -> None:
        color = typer.colors.GREEN if step.ok else typer.colors.RED
        typer.secho(f"{step.number:>2}. {step.action} {_args(step.input)}", fg=color, nl=False)
        typer.echo(f"  ({step.seconds}s)")
        if step.reason:
            typer.secho(f"    {step.reason}", dim=True)
        if step.check:
            mark = "✓" if step.check["verified"] else "✗"
            typer.secho(f"    check {mark} {step.check['reason']}",
                        fg=typer.colors.GREEN if step.check["verified"] else typer.colors.YELLOW)
        elif not step.ok:
            typer.secho(f"    {step.outcome}", fg=typer.colors.RED)

    def show_plan(plan, notes: str) -> None:
        typer.secho("Plan:", bold=True)
        for index, checkpoint in enumerate(plan):
            typer.echo(f"  {index}. {checkpoint.goal}  [{checkpoint.evidence}]")
        if notes:
            typer.secho(f"  note: {notes}", dim=True)
        typer.echo()

    if mode not in ("fast", "reliable"):
        _fail("--mode must be fast or reliable.")
    typer.echo(f"Task: {task}\nDevice: {dev.target.name} | model: {llm.model} ({llm.effort}) | mode: {mode}"
               "\n")
    agent = Agent(dev, llm, max_steps=max_steps, on_step=show, on_plan=show_plan, mode=mode)
    result = agent.run(task)
    color = {"success": typer.colors.GREEN, "failed": typer.colors.YELLOW}.get(result.status, typer.colors.RED)
    typer.secho(f"\n{result.status.upper()}: {result.summary}", fg=color, bold=True)
    usage = result.usage
    typer.echo(f"{len(result.steps)} steps, {result.seconds}s, tokens: {usage.input_tokens} in "
               f"(+{usage.cache_read_tokens} cached) / {usage.output_tokens} out")
    for crash in result.crashes:
        typer.secho(crash, fg=typer.colors.RED)
    typer.echo(f"Trace: {result.trace_dir}")
    if result.status != "success":
        raise typer.Exit(1)


def _args(arguments: dict) -> str:
    return ", ".join(f"{k}={v!r}" for k, v in arguments.items() if k != "reason")


@app.command()
def traces(limit: Annotated[int, typer.Option(help="Number of traces to list.")] = 15) -> None:
    """List recent agent runs."""
    from .paths import TRACES_DIR

    runs = sorted(TRACES_DIR.glob("*/run.json"), reverse=True)[:limit]
    if not runs:
        typer.echo("No traces.")
    for path in runs:
        data = json.loads(path.read_text())
        typer.echo(f"{data['run_id']}  {data.get('status', '?'):<9} {data.get('steps', '?'):>3} steps  {data['task']}")


@app.command()
def start(
    device: DeviceOption = None,
    port: Annotated[int, typer.Option(help="Console port.")] = 8000,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open the console in the browser.")] = True,
) -> None:
    """Get everything ready, then open the console: the one command to begin."""
    from . import credentials, readiness

    target, why = readiness.choose_target(device)
    if target is not None and target.kind == "simulator" and not target.booted:
        typer.echo(f"Starting the {target.name} simulator ({why})…")
        _guard(lambda: simctl.boot(target.udid))
        target, why = readiness.choose_target(target.udid)
    checks = readiness.check(target, why)
    _show_checks(checks)
    blocking = [c for c in checks if c.required and not c.ok and c.action != readiness.START_RUNNER]
    if blocking:
        typer.echo("\nDo the steps above, then run `ghosthand start` again.")
        raise typer.Exit(1)
    if not runner.is_running(target.udid):
        typer.echo(f"\nStarting Ghosthand on {target.name}… (a few minutes the first time: it builds the runner)")
        _guard(lambda: runner.start(target, on_wait=lambda hint: typer.secho(f"  {hint}", fg=typer.colors.YELLOW)))
        typer.secho(f"✓ Ghosthand is running on {target.name}", fg=typer.colors.GREEN)
    if credentials.key_source() is None and sys.stdin.isatty():
        typer.echo("\nThe agent needs an Anthropic API key (console.anthropic.com > API keys). "
                   "Paste it to keep it in the Keychain, or press Enter to skip.")
        _ask_key(optional=True)
    typer.echo("")
    ui(port=port, host="127.0.0.1", open_browser=open_browser)


def _show_checks(checks) -> None:
    for check in checks:
        if check.ok:
            mark = typer.style("✓", fg=typer.colors.GREEN)
        elif not check.required or check.action:
            mark = typer.style("○", fg=typer.colors.YELLOW)
        else:
            mark = typer.style("✗", fg=typer.colors.RED)
        typer.echo(f"{mark} {check.title}: {check.detail}")
        if not check.ok and check.fix:
            typer.echo(f"    → {check.fix}")


def _ask_key(optional: bool) -> None:
    from . import credentials

    while True:
        optional_default = {"default": ""} if optional else {}
        key = typer.prompt("API key", hide_input=True, show_default=False, **optional_default).strip()
        if not key:
            typer.echo("Skipped: add it later with `ghosthand key set` or in the console.")
            return
        try:
            credentials.store_key(key)
        except GhosthandError as error:
            typer.secho(str(error), fg=typer.colors.RED)
            continue
        typer.secho("✓ Key checked and kept in the Keychain.", fg=typer.colors.GREEN)
        return


@key_app.command("set")
def key_set() -> None:
    """Paste the key (hidden); it is checked with the API, then kept in the Keychain."""
    _ask_key(optional=False)


@key_app.command("status")
def key_status() -> None:
    """Say where the agent's key comes from."""
    from . import credentials

    source = credentials.key_source()
    typer.echo({"keychain": "In the Keychain.", "environment": "From the environment (ANTHROPIC_API_KEY)."}.get(
        source, "No key: add one with `ghosthand key set`."))


@key_app.command("remove")
def key_remove() -> None:
    """Remove the key from the Keychain."""
    from . import credentials

    typer.echo("Removed from the Keychain." if credentials.forget_key() else "There was no key in the Keychain.")


@app.command()
def ui(
    port: Annotated[int, typer.Option(help="HTTP port.")] = 8000,
    host: Annotated[str, typer.Option(help="Listen address (keep 127.0.0.1: the console controls your phone).")]
    = "127.0.0.1",
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open the browser.")] = True,
) -> None:
    """Web console: live screen, tasks, trace replay."""
    import logging
    import threading
    import webbrowser

    import uvicorn

    from .web import create_app

    logging.getLogger("httpx").setLevel(logging.WARNING)
    url = f"http://{'localhost' if host in ('127.0.0.1', '::1') else host}:{port}"
    typer.echo(f"Console at {url} (Ctrl-C to stop)")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=[url]).start()
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")


@mcp_app.command("serve")
def mcp_serve() -> None:
    """Run the MCP server on stdio (started by the MCP client)."""
    from .mcp_server import serve

    serve()


ClientsArgument = Annotated[Optional[list[str]], typer.Argument(
    help="Clients: claude-code, claude-desktop, grok-build (or cursor), vscode, windsurf, antigravity, codex.", show_default=False)]
ScopeOption = Annotated[str, typer.Option(help="Claude Code only: user (all projects), project (.mcp.json) or local.")]


def _pick_clients(names: list[str] | None, every: bool, verb: str) -> list:
    from . import mcp_clients
    if names:
        return [_guard(lambda n=n: mcp_clients.client(n)) for n in names]
    found = mcp_clients.detected()
    if not found:
        _fail("no MCP client found on this Mac (" + ", ".join(c.name for c in mcp_clients.CLIENTS) + ")")
    if every:
        return found
    if not sys.stdin.isatty():
        _fail(f"name the clients to {verb} (found here: {', '.join(c.key for c in found)}), or pass --all")
    return [c for c in found if typer.confirm(f"{verb.capitalize()} Ghosthand in {c.name}?", default=True)]


@mcp_app.command("install")
def mcp_install(
    clients: ClientsArgument = None,
    every: Annotated[bool, typer.Option("--all", help="Every client found on this Mac, without asking.")] = False,
    scope: ScopeOption = "user",
) -> None:
    """Add the MCP server to AI tools on this Mac. No client named: ask for each one found."""
    from . import mcp_clients
    command = _serve_command()
    failed = False
    for c in _pick_clients(clients, every, "set up"):
        try:
            done = mcp_clients.add(c, command, scope)
        except GhosthandError as error:
            failed = True
            typer.echo(f"✗ {c.name}: {error}", err=True)
            continue
        typer.echo(f"✓ {c.name}: {done}." + ("" if done == "already set up" else f" {c.restart}"))
    if failed:
        raise typer.Exit(1)


@mcp_app.command("status")
def mcp_status(scope: ScopeOption = "user") -> None:
    """Where the MCP server is set up, for every client Ghosthand knows."""
    from . import mcp_clients
    command = _serve_command()
    for c in mcp_clients.CLIENTS:
        state = mcp_clients.status(c, command, scope) if c.detect() else "not on this Mac"
        typer.echo(f"{c.name:<15} {state}")
    typer.echo(f"\nServer command: {' '.join(command)}")


@mcp_app.command("uninstall")
def mcp_uninstall(
    clients: ClientsArgument = None,
    every: Annotated[bool, typer.Option("--all", help="Every client found on this Mac, without asking.")] = False,
    scope: ScopeOption = "user",
) -> None:
    """Take the MCP server out of AI tools. Other servers in their settings are left as they are."""
    from . import mcp_clients
    for c in _pick_clients(clients, every, "remove"):
        removed = _guard(lambda c=c: mcp_clients.remove(c, scope))
        typer.echo(f"{c.name}: {'removed' if removed else 'was not set up'}.")


def _serve_command() -> list[str]:
    """How an MCP client starts the server: from this checkout with uv, else the installed `ghosthand`."""
    if IN_CHECKOUT:
        uv = shutil.which("uv") or "uv"
        return [uv, "--directory", str(PROJECT_ROOT), "run", "ghosthand", "mcp", "serve"]
    # The script installed next to this Python (uv tool install puts both in the tool's environment).
    installed = Path(sys.executable).parent / "ghosthand"
    return [str(installed) if installed.exists() else shutil.which("ghosthand") or "ghosthand", "mcp", "serve"]


# --- benchmark -------------------------------------------------------------------------------------------

TaskOption = Annotated[str, typer.Argument(help="Task id (see `ghosthand bench list`).")]
TokenOption = Annotated[str, typer.Option(help="The run's unique value, for tasks whose prompt holds {token}.")]


def _bench_device(selector: str | None):
    """A simulator only: tasks reset settings and write data, which must never happen on a real iPhone."""
    dev = _device(selector)
    if dev.target.kind != "simulator":
        _fail(f"{dev.target.name} is an iPhone; the benchmark changes the device's settings and data, "
              "so it only runs on a simulator (pass --device).")
    return dev


def _bench_task(task_id: str):
    from . import bench
    try:
        return bench.select([task_id])[0]
    except KeyError as error:
        _fail(str(error.args[0]))


@bench_app.command("list")
def bench_list() -> None:
    """List the tasks."""
    from .bench import TASKS
    for task in TASKS:
        typer.echo(f"{task.id:<16} {task.prompt}")


@bench_app.command("prepare")
def bench_prepare(task_id: TaskOption, token: TokenOption = "0000", device: DeviceOption = None) -> None:
    """Put the simulator in the task's starting state (to check a task by hand)."""
    from .bench import Sim
    dev, task = _bench_device(device), _bench_task(task_id)
    sim = Sim(dev.target.udid)
    for bundle_id in task.apps:
        sim.terminate(bundle_id)
    _guard(lambda: task.prepare(sim, token))
    typer.echo(f"Prepared. Prompt: {task.prompt.format(token=token)}")


@bench_app.command("check")
def bench_check(task_id: TaskOption, token: TokenOption = "0000", device: DeviceOption = None) -> None:
    """Say whether the simulator is in the task's goal state."""
    from .bench import Sim
    dev, task = _bench_device(device), _bench_task(task_id)
    problem = _guard(lambda: task.check(Sim(dev.target.udid), token))
    if problem:
        typer.secho(f"Not reached: {problem}", fg=typer.colors.YELLOW)
        raise typer.Exit(1)
    typer.secho("Reached.", fg=typer.colors.GREEN)


@bench_app.command("run")
def bench_run(
    tasks: Annotated[Optional[list[str]], typer.Argument(help="Task ids (default: all).")] = None,
    repeat: Annotated[int, typer.Option(help="Runs per task: models vary between attempts.")] = 1,
    model: Annotated[Optional[str], typer.Option(help="Claude model (default: claude-opus-5-5).")] = None,
    effort: Annotated[Optional[str], typer.Option(help="low, medium, high… (default: low).")] = None,
    mode: Annotated[str, typer.Option(help="fast or reliable.")] = "fast",
    device: DeviceOption = None,
) -> None:
    """Run tasks with the agent (needs ANTHROPIC_API_KEY) and score them by the device's state."""
    from . import bench
    from .agent import Agent
    from .llm import DEFAULT_EFFORT, DEFAULT_MODEL, Claude, LLMError

    try:
        selected = bench.select(tasks)
    except KeyError as error:
        _fail(str(error.args[0]))
    dev = _bench_device(device)
    try:
        llm = Claude(model or DEFAULT_MODEL, effort or DEFAULT_EFFORT)
    except LLMError as error:
        _fail(str(error))
    sim = bench.Sim(dev.target.udid)
    report = bench.Report(bench.started_now(), dev.target.name, f"{llm.model} ({llm.effort})", mode)

    def run_agent(prompt: str, max_steps: int):
        return Agent(dev, llm, max_steps=max_steps, mode=mode).run(prompt)

    def run_one(task, attempt):
        typer.echo(f"{task.id} #{attempt}… ", nl=False)
        return bench.run_task(task, sim, run_agent, lambda: dev.client.press("home"), attempt)

    def show(result):
        for crash in result.crashes:
            typer.secho(f"  {crash.splitlines()[0]}", fg=typer.colors.RED)
        if result.false_success:
            typer.secho(f"FALSE SUCCESS ({result.detail})", fg=typer.colors.RED, bold=True)
        elif result.reached:
            typer.secho(f"reached in {result.steps} steps, {result.seconds}s", fg=typer.colors.GREEN)
        else:
            typer.secho(f"not reached: {result.detail} (agent: {result.agent_status})", fg=typer.colors.YELLOW)

    path = bench.run_suite(report, selected, repeat, run_one, show)
    summary = report.summary()
    typer.echo(f"\nReached {summary['reached']}/{summary['runs']}, false successes: {summary['false_successes']}, "
               f"runs with crashes: {summary['runs_with_crashes']}, "
               f"median {summary['median_steps']} steps / {summary['median_seconds']}s, "
               f"tokens {summary['input_tokens']} in / {summary['output_tokens']} out")
    typer.echo(f"Report: {path}")
    if summary["reached"] < summary["runs"]:
        raise typer.Exit(1)
