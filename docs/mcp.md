# With Claude Code, Grok Build, VS Code… (MCP)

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
| `ios_tap` | tap by `index` or `x`/`y`, long press with `hold_seconds`, double tap with `double` |
| `ios_tap_sequence` | several taps in one call, each waiting for its target: for controls that vanish within seconds |
| `ios_adjust` | set a picker wheel (time, date, list) to a row, or a slider to a position from 0 to 1 |
| `ios_diagnose` | crash reports of the last minutes, and an app's error logs |
| `ios_logs` | the device's live log, an iPhone's too: start, act, then read (one app, one process, or errors only) |
| `ios_swipe` | a direction, or start and end points; `within_index` scrolls the list or panel around an element |
| `ios_wait_for_text` | wait until a text shows, or leaves with `gone`: returns as soon as it happens |
| `ios_drag` | press, hold, move and drop, between elements or points: reorder a list |
| `ios_pinch` | zoom a map, photo or page in (scale above 1) or out |
| `ios_type` | type into the focused field, or into the field at `index`, tapped first; `clear_first` erases what it holds |
| `ios_press` | Home button |
| `ios_launch` / `ios_terminate` | open / quit an app |
| `ios_open_url` | URL or deep link |
| `ios_apps` | installed apps |
| `ios_rotate` / `ios_set_location` / `ios_clipboard` | turn the device, simulate a location, read or set the clipboard (simulator) |
| `ios_record_screen` | record a simulator's screen to a video (start / stop) |
| `ios_install` / `ios_uninstall` / `ios_reset_app` | install your build, remove an app, give it a first launch again (see [Your own apps](cli.md#your-own-apps)) |
| `ios_devices` / `ios_boot` | list targets / get one ready (and start its runner) |
| `ios_run_task` / `ios_task_status` / `ios_task_cancel` | hand a whole task to the built-in agent |

Each action returns the refreshed element list, saving a round trip.

The list also holds text that the accessibility tree misses (web content, text drawn in images or custom views),
read off the screen by the device with Apple's Vision framework (about 0.3 s) and marked `(read from screen)`.
Text the tree already shows is left out, even when the reading differs slightly ("5 h" for "5 heures", an icon
read as a letter). Such text is tapped where it was read.
An `index` always refers to the **latest** observation returned to the model.
