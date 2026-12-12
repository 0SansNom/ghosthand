# Diagnostics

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
