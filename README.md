# ghosthand

Natural-language automation for iOS: an agent (Claude) drives an iOS Simulator or a real iPhone the way a person would.

![Ghosthand's console: a task typed in plain words, the agent's steps as it works on an iPhone simulator, then a step-by-step replay](docs/demo.gif)

*The console turning on dark mode on a simulator (2× speed). [Full-quality video](docs/demo.mp4).*

## Requirements

- A Mac with **Xcode**, opened once so it finishes installing.
- **uv** (`brew install uv`).
- **A device**: an iPhone with a cable, or an iOS Simulator (Xcode > Settings > Components > iOS).
- **For the built-in agent only**: an Anthropic API key. Not needed from Claude Code or another AI tool.

## Install and start

```bash
uv tool install git+https://github.com/0SansNom/ghosthand
```

```bash
ghosthand start
```

`start` picks your iPhone or a simulator, gets Ghosthand running on it and opens the console. Anything it cannot do
itself, it explains. If the shell says `command not found`, run `uv tool update-shell` and open a new terminal.

## Use it

**From your AI tool** (Claude Code, Codex, Grok Build, VS Code…):

```bash
ghosthand mcp install
```

Then ask it, for example: *"On the simulator, open Settings and turn on dark mode."*

**With the built-in agent:**

```bash
ghosthand run "Turn on dark mode in Settings"
```

**From the console** (`ghosthand ui`): watch the screen, tap it, run tasks and replay them step by step.

**By hand:**

```bash
ghosthand tree            # what is on screen, numbered
ghosthand tap -i 4        # tap element 4
ghosthand launch com.apple.Preferences
ghosthand logs --app com.example.app --errors
```

## Documentation

- [On a real iPhone](docs/iphone.md): the one-time setup
- [AI tools (MCP)](docs/mcp.md): supported tools and the list of actions
- [Built-in agent](docs/agent.md): how it works, reliable mode, traces
- [Command line](docs/cli.md): every command, your own apps, device state
- [Crashes and logs](docs/diagnostics.md)
- [Benchmark](docs/benchmark.md)
- [Web console and Python SDK](docs/console.md)
- [Development](docs/development.md): tests, runner API, Xcode project

## License

MIT, see [LICENSE](LICENSE).
