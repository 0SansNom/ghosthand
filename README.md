# ghosthand

Natural-language automation for iOS: an agent (Claude) drives an iOS Simulator or a real iPhone the way a person would.

![Ghosthand's console: a task typed in plain words, the agent's steps as it works on an iPhone simulator, then a step-by-step replay](docs/demo.gif)

*The console turning on dark mode on a simulator (2× speed). [Full-quality video](docs/demo.mp4).*

- **`Runner/`** (Swift): an XCUITest app that runs on the device and serves a small HTTP API: accessibility tree, screenshots, taps, swipes, typing, buttons, app launching.
- **`ghosthand/`** (Python): drives simulators (`simctl`) and iPhones (`devicectl`), starts and talks to the runner, exposes everything as an **MCP server**, and includes an **autonomous agent** (Claude via the Anthropic API) and a **web console**.
- **`packages/ghosthand-client/`**: zero-dependency Python SDK to drive the console from pytest or CI.

## Requirements

- A Mac with **Xcode** (tested with Xcode 27.2), opened once so it finishes installing.
- **uv** (`brew install uv`, or see [docs.astral.sh/uv](https://docs.astral.sh/uv/)).
- **A device**: an iPhone with a cable, or an iOS Simulator (Xcode > Settings > Components > iOS, or
  `xcodebuild -downloadPlatform iOS`; several GB).
- **For the agent only**: an Anthropic API key (console.anthropic.com > API keys). Not needed with Claude Code (MCP).

## Quick start

Install once:

```bash
uv tool install git+https://github.com/0SansNom/ghosthand
```

Then, from any folder:

```bash
ghosthand start
```

If the shell says `ghosthand: command not found`, run `uv tool update-shell` and open a new terminal. To update:
`uv tool upgrade ghosthand`.

From a clone, `uv tool install .` does the same, and `uv run ghosthand start` works without installing. The installed
command carries the runner's sources and builds it on first use (a few minutes), and rebuilds it once after an
update. `ghosthand mcp install` adds the installed command to Claude Code, Grok Build (formerly Cursor), VS Code and other AI tools.

One command checks Xcode, picks the device (your iPhone, or a booted simulator, else it boots one), starts
Ghosthand on it, asks for an Anthropic API key if there is none, and opens the console. Whatever it cannot do
itself, it says in plain words: turn on Developer Mode, sign in to your Apple account in Xcode, unlock the iPhone and
accept Face ID when it asks to allow automation.

The console shows the same steps in a **Getting started** panel, ticked off as they get done, with buttons for what
Ghosthand does itself (boot the simulator, start the runner) and a field for the API key.

**The API key** is kept in the **macOS Keychain**, checked with the API before it is saved, and never written to a
file: `ghosthand key set` (hidden prompt), `ghosthand key status`, `ghosthand key remove`, or the console. A key in
`ANTHROPIC_API_KEY` still takes precedence, for scripts and CI.

## Getting started, step by step

The examples below run from a clone (`uv run ghosthand …`). With the installed command, write `ghosthand …` instead,
and skip `uv sync`.

```bash
uv sync
uv run ghosthand boot "iPhone 17"     # boot a simulator
uv run ghosthand runner start         # build (first time) and start the runner
uv run ghosthand tree                 # visible elements, numbered (--text: plus text read off the screen)
uv run ghosthand tap -i 4             # tap element [4]
uv run ghosthand launch com.apple.Preferences
uv run ghosthand swipe up
uv run ghosthand type "hello"
uv run ghosthand screenshot screen.png
uv run ghosthand doctor
```

Default target: the only booted simulator, else the only reachable iPhone. Otherwise pick one with `--device "iPhone 17"` or `GHOSTHAND_DEVICE`.
The runner is rebuilt automatically when its Swift sources change. Its logs are in `~/.ghosthand/runners/`.

## On a real iPhone

One-time setup:

1. **Xcode > Settings > Accounts**: add your Apple ID. A free account works ("Personal Team").
2. **iPhone**: connect it over USB and accept "Trust This Computer". Afterwards, Wi-Fi works too.
3. **Developer Mode**: Settings > Privacy & Security > Developer Mode (requires a restart).
4. **Auto-Lock**: Settings > Display & Brightness > Auto-Lock > **Never** while automating.
   A locked iPhone cannot be driven; the agent stops with a clear message.
5. **Face ID**: each time the runner starts, iOS asks for Face ID (or your code) to allow automation. Keep the iPhone
   unlocked and in hand, and accept.

`ghosthand start` checks steps 1 and 3 and says what is missing. By hand:

```bash
uv run ghosthand devices                          # the iPhone must be "reachable"
uv run ghosthand runner start -d "My iPhone"      # builds, signs, installs and starts the runner
```

On the very first launch, iOS refuses apps from an unknown developer: on the iPhone, go to **Settings > General >
VPN & Device Management > Apple Development: <your email> > Trust**, then start again.
The CLI prints these instructions when it detects the problem.

How it works:
- the runner is signed with your team (set `GHOSTHAND_TEAM` to force one) and bundle IDs unique to your account;
- with a free account, signing expires after **7 days**: the runner is rebuilt automatically after 6 days;
- the Mac reaches the runner through the CoreDevice tunnel that Xcode opens to the iPhone (USB or Wi-Fi). Its IPv6
  address is resolved once at startup, because each mDNS lookup of `<udid>.coredevice.local` takes several seconds;
- screenshots are downscaled to point size and JPEG-encoded on the iPhone: about 30 KB instead of 1.7 MB.

## With Claude Code, Grok Build, VS Code… (MCP)

```bash
ghosthand mcp install                   # asks, for each AI tool found on this Mac
ghosthand mcp install grok-build vscode     # or name them; --all: every one found
ghosthand mcp status                    # where it is set up
ghosthand mcp uninstall grok-build      # take it out again
```

Supported: Claude Code, Claude Desktop, Grok Build (formerly Cursor; `cursor` still works), VS Code, Windsurf, Antigravity (app and `agy`) and Codex. Claude Code and
Antigravity are set up with their own commands (`claude mcp add`, with `--scope user`, `project` or `local`;
`agy mcp add`). For the others, only the `ghosthand` entry of the
settings file changes, and the previous file is kept as `<name>.bak`. A file Ghosthand cannot read safely, such as
JSON with comments, is left alone: the command prints what to add by hand. Claude Desktop starts the servers of
its settings file only while "Allow local MCP servers" is on; an organization can turn it off for its members. From a clone, the server runs with
`uv --directory <clone> run ghosthand mcp serve`; once installed, with the `ghosthand` command.

Restart the tool, then ask for example: *"On the simulator, open Settings and turn on dark mode."*
The runner starts on the first call. No API key is needed: Claude Code does the thinking.

| Tool | Purpose |
|---|---|
| `ios_observe` | numbered element list + annotated screenshot (scaled to points) |
| `ios_tap` | tap by `index` or `x`/`y`, long press with `hold_seconds` |
| `ios_tap_sequence` | several taps in one call, each waiting for its target: for controls that vanish within seconds |
| `ios_adjust` | set a picker wheel (time, date, list) to a row, or a slider to a position from 0 to 1 |
| `ios_diagnose` | crash reports of the last minutes, and an app's error logs |
| `ios_logs` | the device's live log, an iPhone's too: start, act, then read (one app, one process, or errors only) |
| `ios_swipe` | a direction, or start and end points |
| `ios_type` | type into the focused field |
| `ios_press` | Home button |
| `ios_launch` / `ios_terminate` | open / quit an app |
| `ios_open_url` | URL or deep link |
| `ios_apps` | installed apps |
| `ios_rotate` / `ios_set_location` / `ios_clipboard` | turn the device, simulate a location, read or set the clipboard (simulator) |
| `ios_record_screen` | record a simulator's screen to a video (start / stop) |
| `ios_install` / `ios_uninstall` / `ios_reset_app` | install your build, remove an app, give it a first launch again (see [Your own apps](#your-own-apps)) |
| `ios_devices` / `ios_boot` | list targets / get one ready (and start its runner) |
| `ios_run_task` / `ios_task_status` / `ios_task_cancel` | hand a whole task to the built-in agent |

Each action returns the refreshed element list, saving a round trip.

The list also holds text that the accessibility tree misses (web content, text drawn in images or custom views),
read off the screen by the device with Apple's Vision framework (about 0.3 s) and marked `(read from screen)`.
Text the tree already shows is left out, even when the reading differs slightly ("5 h" for "5 heures", an icon
read as a letter). Such text is tapped where it was read.
An `index` always refers to the **latest** observation returned to the model.

## Autonomous agent

```bash
uv run ghosthand key set                 # once: kept in the Keychain (or ANTHROPIC_API_KEY, or `ant auth login`)
uv run ghosthand run "Turn on dark mode in Settings"
uv run ghosthand traces                  # recent runs
```

Each step is **one independent request** to the model: the task, a text journal of previous steps and the current
screen (numbered elements + annotated screenshot). The model answers with **exactly one action**
(`tap_element`, `tap_point`, `tap_sequence`, `adjust`, `long_press_element`, `swipe`, `swipe_points`, `type_text`, `press_home`,
`launch_app`, `open_url`, `wait` or `finish`) and a one-sentence reason.

- Old screenshots are never resent: only the text journal grows, so the cost per step stays flat.
- An action with no visible effect is reported to the model ("the screen did not change"), and so are errors.
- Stops on `finish`, the step budget (`--max-steps`, default 30), a model refusal, or 3 answers without an action.
- Model: `claude-opus-5-5` at `low` effort by default (`--model`, `--effort`, or `GHOSTHAND_MODEL` /
  `GHOSTHAND_EFFORT`). Server-side refusal fallbacks (`fallbacks: "default"`) are enabled.

### Reliable mode

```bash
uv run ghosthand run "Turn on dark mode in Settings" --mode reliable
```

- **Plan**: before acting, one request produces 2 to 6 checkpoints, each with the evidence expected on screen.
- **Verification**: the agent claims a checkpoint with `checkpoint_done`; an independent reviewer, which took no
  action and sees only the screen and the journal, confirms or rejects it. `finish(success=true)` is reviewed the same
  way: after two rejections the task fails instead of reporting a false success.
- **Replanning**: `replan` when the situation no longer matches the plan.
- Slower and more expensive than `fast` (one extra request per checkpoint), but a reported success is a seen success.

There is no risk guard: the prompts tell the model not to complete purchases, deletions or
messages unless the task asks for them, and nothing else enforces it. Supervise runs on a real iPhone.

### Target check (before every tap)

The model decides from a screen captured seconds earlier; animations, loading or scrolling can move or replace
its target in the meantime. Right before tapping, the screen is read again:
- an element tapped by index is found again by type, label and identifier: tapped where it is now if it moved,
  not tapped at all (and reported to the model) if it is gone;
- a point tap aimed at a labeled element is cancelled if a different element is now under that point.

- an element under the keyboard or a Picture in Picture video is listed as `(covered by …)` and never tapped: the
  tap would type a key or hit the video. The video's real position comes from SpringBoard; the app playing it
  reports a wrong one.

The same check applies to `ios_tap` in the MCP server.

### Tap sequences

Video player controls and some menus disappear before the next turn. `tap_sequence` sends several taps in one
request; the runner performs them on the device, and a step given by label waits (up to 3 s) for that element to
appear after the previous tap, then for it to stop moving. When several elements carry the label, the one in front
(a sheet over its page) is tapped. A failing step stops the sequence and reports which steps were done. A step
given by index is found again on the screen just before the sequence starts, as a single tap is, in case it moved.
A sequence has at most 6 steps.

### Landscape

Apps that turn with the device work in landscape: the element list, screenshots and text read off the screen all
follow the app's orientation. The home screen stays in portrait on an iPhone.

### Apps that never stop animating

Some apps never tell XCUITest that their animations are over (Safari on an iPhone, with its welcome card, or in
landscape), and XCUITest waits for that before and after each action, up to minutes. The runner does not wait for
animations when it opens an app: it waits for the app to be in front and ready. When an action still takes over
10 s more than it asked for, the runner stops waiting for that app's animations until it restarts
(`/health` lists these apps).

### Wheels and sliders

A swipe sets a picker wheel or a slider only by luck. `adjust` sets them exactly with XCUITest: a wheel to one of
its rows, a slider to a position from 0 to 1. Rows are written in the device's language ("7 minutes", "7 min",
"07"), so a wheel also takes what is enough to find one, in any language: the row ignoring case and accents, its
number (`7`), or the start of it (`dec` for "décembre"). When that fits no row or several, the error names them.
On the command line: `ghosthand adjust -i 7 0.5`.

**Traces**: `~/.ghosthand/traces/<id>/` holds `run.json` (task, mode, plan, status, summary, duration, tokens),
`steps.jsonl` (one line per step, with checks) and `step-NNN.jpg` (the screen the model saw).

From an MCP client: `ios_run_task` starts the agent in the background, `ios_task_status` follows it and
`ios_task_cancel` stops it. The server uses the key in the Keychain (`ghosthand key set`), or one in its environment
(`claude mcp add … -e ANTHROPIC_API_KEY=…`).

## Your own apps

To test an app you are building, install it, run it, and start it from scratch between two runs:

```bash
uv run ghosthand install build/MyApp.app       # a .app folder, an .ipa, or a .zip of a .app
uv run ghosthand launch com.example.MyApp
uv run ghosthand quit com.example.MyApp        # quit it; it keeps its data
uv run ghosthand reset com.example.MyApp       # simulator: same build, data erased, permissions asked again
uv run ghosthand uninstall com.example.MyApp   # remove it and its data
```

- A simulator takes a simulator build (`xcodebuild … -destination 'generic/platform=iOS Simulator'`); an iPhone takes
  a signed device build (`-destination 'generic/platform=iOS'`). The build is read first: one made for the other kind
  of device is refused with this hint, before anything is sent.
- `reset` reinstalls the build already on the simulator. This also clears its App Group folders and its answers to
  permission prompts, which deleting files would leave. An iPhone cannot give an app back, so there it is
  `uninstall` then `install`.
- System apps and Ghosthand's own runner are never removed or reset.

## Device state

```bash
uv run ghosthand rotate landscape              # portrait, landscape(-left/-right), upside-down
uv run ghosthand location 48.8584,2.2945       # apps see the device there; --clear to stop
uv run ghosthand clipboard "text to paste"     # simulator; no argument: print what is on the clipboard
uv run ghosthand record start demo.mp4         # simulator only; stop with `ghosthand record stop`
```

- Turning works on simulators and iPhones. An app that only supports portrait (the Home Screen on most iPhones,
  upside-down on iPhones without a Home button) stays upright, and the command says so.
- The location is simulated by the runner, on simulators and iPhones: it lasts while the runner runs. Apps still
  need their own location permission.
- The clipboard works on simulators only. On an iPhone, iOS lets only the app in front read or write it, and the
  runner runs behind; use `ghosthand type` to enter text.
- Recording uses `simctl io recordVideo`. Apple offers no command-line way to record an iPhone's screen.

## Diagnostics

```bash
uv run ghosthand diagnose                         # crashes of the last 10 minutes
uv run ghosthand diagnose --app com.example.app --since 30
uv run ghosthand logs --app com.example.app --errors   # follow an app's live log (Ctrl-C to stop)
```

When an app closes by itself or misbehaves, `diagnose` (MCP: `ios_diagnose`) reports:

- **crashes**, read from the same reports Xcode uses: the exception and the top of the crashed thread, with the
  path of the full report. On a simulator they come from `~/Library/Logs/DiagnosticReports`; on an iPhone, from the
  device through `devicectl` (copies kept in `~/.ghosthand/crashes/`). A report is written 2 to 3 s after a crash.
- **error logs** of the app (`--app`): its errors and faults in the unified log, each message once with its count,
  the app's own subsystem first. A simulator keeps its log; an iPhone's is live only, so there they come from a
  capture started before the problem (`ios_logs` with `action=start`).

`ghosthand logs` (MCP: `ios_logs`) reads the live log, filtered by app (`--app`), process (`--process`) or level
(`--errors`). On an iPhone it needs no root and installs nothing: like Xcode's console, it asks `usbmuxd` for this
Mac's pairing with the iPhone and opens the iPhone's log relay with it, over TLS. The iPhone must be connected and
trusted; the pairing is used for that connection only, never stored or shown. During a run the agent reads the live
log too, and a crash note quotes the app's last errors.

Crashes of installed apps are detailed; system services, which crash on their own (a simulator's
`intelligencetasksd` several times an hour), are summed up in one line. With several simulators booted, each sees
only its own crashes.

The agent notices a crash as it happens: when the app gives way to the home screen without Home being pressed, it
waits for the report (up to 4 s) and its journal reads `com.example.app CRASHED: EXC_BAD_ACCESS (SIGSEGV) in
<first frame in the app's code>`, so it does not relaunch blindly. Every run also lists the app crashes reported
while it ran (`crashes` in `run.json`), and the benchmark counts runs with crashes.

## Benchmark

```bash
uv run ghosthand bench list                      # the tasks
uv run ghosthand bench run --repeat 3            # every task, 3 attempts each (needs an API key)
uv run ghosthand bench run dark-mode new-contact --mode reliable
```

Each task puts a **simulator** in a known state, hands its prompt to the agent, then reads the device's real state
to score it: `simctl ui` (appearance, text size, contrast) and the apps' own databases (Contacts, Calendar,
Safari history). No model judges the result. Prompts carry a value unique to each run, so earlier runs never count.

The agent's own verdict is recorded next to the device's. A **false success**, where the agent reports success and
the device disagrees, is counted separately: it is the failure that matters most. Reports, with steps, time and
tokens per run, are written to `~/.ghosthand/bench/` after each run. A run that breaks (the agent, a check) is
recorded as an error and the benchmark goes on, so the runs already done are never lost.

On a fresh simulator, an app's first launch shows screens that later launches do not (Calendar's welcome page,
permission prompts). To compare runs, open each app once first, or compare runs made on the same simulator.

The benchmark refuses real iPhones, since it changes settings and data. To check a task by hand, without a model:
`bench prepare <task>`, do it yourself, then `bench check <task>`.

## Web console

```bash
uv run ghosthand ui            # http://localhost:8000, opens the browser
```

- **Live screen** of the simulator or iPhone: click to tap, hold for a long press, drag to swipe; Home, typing,
  opening an app or a URL; starting and stopping the runner.
- **Agent**: run a task (fast or reliable mode, step budget) and follow the plan and steps live.
- **Traces**: replay any run step by step (screen the agent saw, reason, outcome, checks, plan);
  ← → keys to navigate.
- **Elements**: the numbered list exactly as the model sees it.

The console listens on `127.0.0.1` only and refuses requests from other hosts or other sites (DNS rebinding, CSRF),
since it controls your phone.

API (used by the page and the SDK): `GET /api/devices`, `POST /api/devices/{udid}/runner`,
`GET /api/devices/{udid}/screen.jpg`, `GET /api/devices/{udid}/elements`, `POST /api/devices/{udid}/action`,
`GET|POST /api/tasks`, `GET /api/tasks/{id}`, `POST /api/tasks/{id}/cancel`,
`GET /api/traces`, `GET /api/traces/{id}`, `GET /api/traces/{id}/step-NNN.jpg`.

## Client SDK (tests, CI)

```python
from ghosthand_client import GhosthandClient

def test_dark_mode():
    result = GhosthandClient().run("Turn on dark mode in Settings", mode="reliable")
    assert result.succeeded, result.summary
```

See `packages/ghosthand-client/README.md`.

## Tests

```bash
uv run pytest        # no device or API key needed: fake model and fake runner
```

## Runner API

Every request must send `Authorization: Bearer <token>`. `runner start` creates the token and stores it in `~/.ghosthand/runners/`. On the simulator the listener also accepts only connections from this Mac; an iPhone is reached through the CoreDevice tunnel, with the same token.

| Route | Purpose |
|---|---|
| `GET /health` | status, current app, whether the iPhone is locked |
| `GET /screen` | size in points, scale, orientation |
| `GET /screenshot?format=jpeg` | full-resolution PNG, or a point-sized JPEG |
| `GET /text?level=fast` | text read off the screen (Vision, accurate unless `fast`), in points; status bar excluded |
| `GET /tree?bundleId=&maxDepth=` | raw accessibility tree of the foreground app (+ system alerts) |
| `POST /tap` `{x, y, duration?}` | tap or long press, in points |
| `POST /sequence` `{steps: [{x, y} \| {label?, identifier?}], timeout?}` | taps in a row; a labeled step waits for its element |
| `POST /adjust` `{x, y, value}` | set the picker wheel (`value`: a row) or slider (`value`: 0 to 1) at a point |
| `POST /swipe` `{fromX, fromY, toX, toY, duration?}` | swipe |
| `POST /type` `{text}` | type into the focused field |
| `POST /press` `{button}` | `home` (`volumeUp`/`volumeDown` on an iPhone) |
| `POST /launch` `{bundleId, relaunch?}` | open an app |
| `POST /terminate` `{bundleId}` | quit an app |
| `POST /app-state` `{bundleIds}` | state of each app |
| `POST /known-apps` `{bundleIds}` | installed apps, used to find the foreground one (sent at startup) |
| `POST /open-url` `{url}` | open a URL or deep link |
| `POST /shutdown` | stop the runner |

## Editing the Xcode project

`Runner/GhosthandRunner.xcodeproj` is generated from `Runner/project.yml` with [XcodeGen](https://github.com/yonaskolb/XcodeGen): `cd Runner && xcodegen generate`.

## License

MIT, see [LICENSE](LICENSE).
