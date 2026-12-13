# Command line

## Install

- A Mac with **Xcode** (tested with Xcode 27.2), opened once so it finishes installing.
- **uv** (`brew install uv`, or see [docs.astral.sh/uv](https://docs.astral.sh/uv/)).
- **A device**: an iPhone with a cable, or an iOS Simulator (Xcode > Settings > Components > iOS, or
  `xcodebuild -downloadPlatform iOS`; several GB).
- **For the agent only**: an Anthropic API key (console.anthropic.com > API keys). Not needed with Claude Code (MCP).

If the shell says `ghosthand: command not found`, run `uv tool update-shell` and open a new terminal. To update:
`uv tool upgrade ghosthand`.

From a clone, `uv tool install .` does the same, and `uv run ghosthand start` works without installing. The installed
command carries the runner's sources and builds it on first use (a few minutes), and rebuilds it once after an
update. `ghosthand mcp install` adds the installed command to Claude Code, Grok Build (formerly Cursor), VS Code and other AI tools.

`ghosthand start` checks Xcode, picks the device (your iPhone, or a booted simulator, else it boots one), starts
Ghosthand on it, asks for an Anthropic API key if there is none, and opens the console. Whatever it cannot do
itself, it says in plain words: turn on Developer Mode, sign in to your Apple account in Xcode, unlock the iPhone and
accept Face ID when it asks to allow automation.

The console shows the same steps in a **Getting started** panel, ticked off as they get done, with buttons for what
Ghosthand does itself (boot the simulator, start the runner) and a field for the API key.

**The API key** is kept in the **macOS Keychain**, checked with the API before it is saved, and never written to a
file: `ghosthand key set` (hidden prompt), `ghosthand key status`, `ghosthand key remove`, or the console. A key in
`ANTHROPIC_API_KEY` still takes precedence, for scripts and CI.

## Basics

The examples below run from a clone (`uv run ghosthand …`). With the installed command, write `ghosthand …` instead,
and skip `uv sync`.

```bash
uv sync
uv run ghosthand boot "iPhone 17"     # boot a simulator
uv run ghosthand runner start         # build (first time) and start the runner
uv run ghosthand tree                 # visible elements, numbered (--text: plus text read off the screen)
uv run ghosthand tap -i 4             # tap element [4] (--hold 1 for a long press, --double for a double tap)
uv run ghosthand launch com.apple.Preferences
uv run ghosthand swipe up             # --within N scrolls the list or panel around element [N] instead
uv run ghosthand wait-for "Downloaded" # until a text shows (--gone: until it leaves), up to --timeout seconds
uv run ghosthand drag --from 3 --to 7  # press, hold, move and drop: reorder a list (or X1 Y1 X2 Y2)
uv run ghosthand pinch 2              # zoom a map, photo or page in (0.5 zooms out; -i N for the view under [N])
uv run ghosthand type "hello"         # --clear erases what the field holds first; type --clear "" empties it
uv run ghosthand type -i 4 "hello"    # taps field [4] first, then types once it has keyboard focus
uv run ghosthand screenshot screen.png
uv run ghosthand doctor
```

A drag reorders list rows (Reminders, table views) and moves things inside apps. Icons on the home screen do not
follow it: iOS enters its edit mode, but its drag does not answer XCUITest's synthesized touches. A pinch zooms
the view under the point at the view's center (XCUITest pinches elements, not points). Clearing a field deletes
the characters before the cursor; a cursor in the middle of the text leaves the rest, and Ghosthand says so.

Default target: the only booted simulator, else the only reachable iPhone. Otherwise pick one with `--device "iPhone 17"` or `GHOSTHAND_DEVICE`.
The runner is rebuilt automatically when its Swift sources change. Its logs are in `~/.ghosthand/runners/`.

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
