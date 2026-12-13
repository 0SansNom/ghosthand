<h1 align="center">ghosthand</h1>

<p align="center">
  <strong>Tell an iPhone what to do, in plain words. An agent does it the way a person would.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB.svg">
  <img alt="iOS Simulator and iPhone" src="https://img.shields.io/badge/iOS-simulator%20%7C%20iPhone-black.svg">
  <a href="docs/mcp.md"><img alt="MCP server" src="https://img.shields.io/badge/MCP-server-8A2BE2.svg"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#works-with">Works with</a> ·
  <a href="#benchmark">Benchmark</a> ·
  <a href="#documentation">Documentation</a>
</p>

<p align="center">
  <img src="docs/demo.gif" alt="Ghosthand's console: one sentence asks for a contact and an event; the agent plans checkpoints, works through Contacts and Calendar on an iPhone simulator, each checkpoint confirmed on screen, then a step-by-step replay" width="100%">
  <br>
  <em>Two apps, one sentence: a contact, then an event, each checkpoint confirmed on screen (3× speed). <a href="docs/demo.mp4">Full-quality video</a>.</em>
</p>

## Why Ghosthand

- **A real iPhone, not only the simulator.** Plugged in or over Wi-Fi, with a free Apple account. No jailbreak.
- **It checks before it taps.** The screen is read again right before each tap: a target that moved is followed,
  one that is gone, under the keyboard or behind a video is not tapped.
- **A success you can trust.** In reliable mode, an independent reviewer, which never acted, confirms each
  checkpoint on screen before the task counts as done.
- **It sees what breaks.** Crash reports and the live log of the app, an iPhone's included, without root.
- **Everything is replayable.** Each run keeps the screen the agent saw, its reason and the outcome of every step.

## Quick start

You need a Mac with Xcode (opened once) and [uv](https://docs.astral.sh/uv/) (`brew install uv`).

```bash
uv tool install git+https://github.com/0SansNom/ghosthand
ghosthand start
```

`start` picks your iPhone or a simulator, gets Ghosthand running on it and opens the console. Whatever it cannot do
itself, it explains. If the shell says `command not found`, run `uv tool update-shell` and open a new terminal.

Then, any of:

```bash
ghosthand mcp install                          # let your AI tool drive the device (no API key needed)
ghosthand run "Turn on dark mode in Settings"  # the built-in agent (needs an Anthropic API key)
ghosthand ui                                   # the console: live screen, tasks, replays
ghosthand tree && ghosthand tap -i 4           # by hand: what is on screen, then tap element 4
```

## Works with

`ghosthand mcp install` sets up the tools it finds on your Mac:

| Claude Code | Codex | Grok Build | Antigravity | VS Code | Windsurf | Claude Desktop |
|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| ✓ | ✓ | ✓ | ✓ | ✓ <sup>1</sup> | ✓ <sup>1</sup> | ✓ <sup>2</sup> |

<sup>1</sup> Settings file and server start checked, not yet a session in the app.
<sup>2</sup> Only while "Allow local MCP servers" is on; an organization can turn it off.

Then ask, for example: *"On my iPhone, open Settings and turn on dark mode."* The [list of actions](docs/mcp.md)
covers taps, double taps, swipes, drags, pinches, typing, wheels and sliders, apps, rotation, location, screen recording, crashes and logs.

## Benchmark

Six everyday tasks on a simulator, each scored by reading the device's real state (settings, Contacts, Calendar,
Safari), never by a model. Model `claude-opus-5-5`, effort `low`, one run per task:

| Task | Result | Steps | Time |
|---|:-:|:-:|:-:|
| Turn on dark mode | ✓ | 4 | 17 s |
| Set the largest text size | ✓ | 7 | 31 s |
| Increase contrast | ✓ | 5 | 22 s |
| Create a contact with a phone number | ✓ | 13 | 68 s |
| Add an event tomorrow at 10:00 | ✓ | 10 | 44 s |
| Open a page in Safari | ✓ | 3 | 13 s |

One run per task shows it works, not how often: `ghosthand bench run --repeat 3` measures that.
[How the benchmark works](docs/benchmark.md).

## Documentation

- [On a real iPhone](docs/iphone.md): the one-time setup (Developer Mode, trust, Face ID)
- [AI tools (MCP)](docs/mcp.md): supported tools and every action they get
- [Built-in agent](docs/agent.md): how a step works, reliable mode, target check, traces
- [Command line](docs/cli.md): every command, your own apps, device state
- [Crashes and logs](docs/diagnostics.md): crash reports and live logs, on simulators and iPhones
- [Benchmark](docs/benchmark.md): the tasks and how they are scored
- [Web console and Python SDK](docs/console.md): the console, and driving it from pytest or CI
- [Development](docs/development.md): layout, tests, runner API, Xcode project

## License

[MIT](LICENSE)
