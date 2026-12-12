"""What went wrong inside an app: its crash reports, and on a simulator its error logs.

Crash reports come from the same place Xcode reads them: the Mac's DiagnosticReports folder for a simulator,
the device's crash log store (through devicectl) for an iPhone. Error logs come from the unified log, which iOS
only lets a non-root user read on a simulator.
"""

import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import physical, simctl
from .errors import GhosthandError
from .paths import STATE_DIR
from .targets import Target, list_apps

MAC_REPORTS = Path.home() / "Library/Logs/DiagnosticReports"
DEVICE_REPORTS = STATE_DIR / "crashes"  # copies of the iPhone's reports, kept for the full stack
CRASH = "309"  # the bug_type of an app crash report
SIMULATOR_PLATFORM = 7  # the `platform` of a process run by an iOS simulator
TOP_FRAMES = 5
SYMBOL_CHARS = 120  # C++ templates make symbols of a thousand characters
MAX_LOG_LINES = 40
# Ghosthand's own runner and its host app: iOS sometimes relaunches them outside a test, where the loader stops
# them at once for want of XCTest. Those launches are noise; a runner crash during a test is not.
OWN_APPS = "dev.ghosthand."
# XCTest logs into the app it inspects: these are the runner's own queries, not the app's errors.
OWN_NOISE = "com.apple.dt.xctest"
MESSAGE_CHARS = 300
ADDRESS = re.compile(r"0x[0-9a-fA-F]+")


class DiagnosticsError(GhosthandError):
    pass


@dataclass
class Crash:
    bundle_id: str
    process: str
    time: datetime
    reason: str  # e.g. "EXC_BAD_ACCESS (SIGSEGV), KERN_INVALID_ADDRESS at 0x0"
    frames: list[str]  # the top of the crashed thread, "image  symbol"
    report: str  # the full report, on this Mac
    at_launch: bool = False  # stopped by the loader (dyld) before running: a missing library
    coalition: str = ""  # on a simulator, "com.apple.CoreSimulator.SimDevice.<udid>"

    @property
    def culprit(self) -> str:
        """The first frame in the app's own code, else the top frame: where to start looking."""
        own = [frame for frame in self.frames if frame.split("  ", 1)[0] == self.process]
        return (own or self.frames or [""])[0]

    def describe(self) -> str:
        lines = [f"{self.time:%H:%M:%S} {self.process} ({self.bundle_id}) crashed: {self.reason}"]
        lines += [f"    {frame}" for frame in self.frames]
        lines.append(f"    report: {self.report}")
        return "\n".join(lines)


@dataclass
class LogLine:
    time: datetime
    level: str  # Error or Fault
    source: str  # subsystem:category
    message: str
    repeats: int = 1

    def describe(self) -> str:
        repeats = f" (×{self.repeats})" if self.repeats > 1 else ""
        source = f" [{self.source}]" if self.source else ""
        message = " ".join(self.message.split())
        if len(message) > MESSAGE_CHARS:
            message = message[:MESSAGE_CHARS] + "…"
        return f"{self.time:%H:%M:%S} {self.level}{source} {message}{repeats}"


def parse_crash(text: str, report: str) -> Crash | None:
    """A crash from an .ips report (a JSON header line, then a JSON body), or None for other reports."""
    header_line, _, body_text = text.partition("\n")
    try:
        header = json.loads(header_line)
        if not isinstance(header, dict) or header.get("bug_type") != CRASH:
            return None
        body = json.loads(body_text)
    except json.JSONDecodeError:
        return None  # not a crash report, or one still being written
    if not isinstance(body, dict):
        return None
    exception = body.get("exception", {})
    reason = exception.get("type", "unknown exception")
    if signal := exception.get("signal"):
        reason += f" ({signal})"
    if subtype := exception.get("subtype"):
        reason += f", {subtype}"
    termination = body.get("termination", {})
    if indicator := termination.get("indicator"):
        reason += f"; {indicator}"
    threads, images = body.get("threads", []), body.get("usedImages", [])
    crashed = body.get("faultingThread", 0)
    frames = []
    if 0 <= crashed < len(threads):
        for frame in threads[crashed].get("frames", [])[:TOP_FRAMES]:
            index = frame.get("imageIndex", -1)
            image = images[index].get("name", "?") if 0 <= index < len(images) else "?"
            symbol = frame.get("symbol", hex(frame.get("imageOffset", 0)))
            frames.append(f"{image}  {symbol if len(symbol) <= SYMBOL_CHARS else symbol[:SYMBOL_CHARS] + '…'}")
    return Crash(
        bundle_id=header.get("bundleID", ""),
        process=header.get("app_name") or header.get("name", ""),
        time=_timestamp(header.get("timestamp", "")),
        reason=reason,
        frames=frames,
        report=report,
        at_launch=termination.get("namespace") == "DYLD",
        coalition=body.get("coalitionName", ""),
    )


def _timestamp(text: str) -> datetime:
    # "2026-12-10 23:22:11.00 +0100"
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f %z")
    except ValueError:
        return datetime.fromtimestamp(0, timezone.utc)


def crashes(target: Target, since: datetime, bundle_id: str | None = None, apps_only: bool = False) -> list[Crash]:
    """Crashes reported since `since`, oldest first. With `apps_only`, only those of installed apps: system
    services crash on their own, often (a simulator's intelligencetasksd several times an hour)."""
    if target.kind == "simulator":
        found = _simulator_crashes(target.udid, since)
    else:
        found = _device_crashes(target.udid, since)
    found = [c for c in found if c.time >= since and not (c.at_launch and c.bundle_id.startswith(OWN_APPS))
             and (bundle_id is None or c.bundle_id == bundle_id)]
    if apps_only and found:
        installed = list_apps(target)
        found = [c for c in found if c.bundle_id in installed]
    return sorted(found, key=lambda c: c.time)


def _simulator_crashes(udid: str, since: datetime) -> list[Crash]:
    # All simulators write to the same folder; a report names its simulator in its coalition.
    found = []
    for path in MAC_REPORTS.glob("*.ips"):
        # iOS writes a report over a moment and macOS deletes old ones: what cannot be read now is
        # skipped, and a report being written is read on the next look.
        try:
            if datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) < since:
                continue
            text = path.read_text(errors="replace")
            header = json.loads(text.partition("\n")[0] or "{}")
        except (OSError, ValueError):
            continue
        if not isinstance(header, dict) or header.get("platform") != SIMULATOR_PLATFORM:
            continue
        crash = parse_crash(text, str(path))
        if crash and crash.coalition.endswith(udid):
            found.append(crash)
    return found


def _device_crashes(udid: str, since: datetime) -> list[Crash]:
    listing = physical._devicectl_json("device", "info", "files", "--device", udid,
                                       "--domain-type", "systemCrashLogs")
    folder = DEVICE_REPORTS / udid
    found = []
    for entry in listing.get("files", []):
        name, modified = entry.get("relativePath", ""), entry.get("metadata", {}).get("lastModDate", "")
        # Retired/ holds reports already sent to Apple; app crashes sit at the top.
        if "/" in name or not name.endswith(".ips") or not modified:
            continue
        try:
            if datetime.fromisoformat(modified.replace("Z", "+00:00")) < since:
                continue
        except ValueError:
            continue
        local = folder / name
        if not local.exists():
            folder.mkdir(parents=True, exist_ok=True)
            result = subprocess.run(["xcrun", "devicectl", "device", "copy", "from", "--device", udid,
                                     "--domain-type", "systemCrashLogs", "--source", name,
                                     "--destination", str(local)], capture_output=True, text=True)
            if result.returncode != 0:
                raise DiagnosticsError(f"could not copy {name} from the iPhone: {result.stderr.strip()}")
        if crash := parse_crash(local.read_text(errors="replace"), str(local)):
            found.append(crash)
        else:
            local.unlink()  # not a crash (Siri, memory, disk-write reports…): keep nothing of it
    return found


def error_logs(target: Target, since: datetime, bundle_id: str) -> list[LogLine]:
    """The app's errors and faults in the unified log since `since`: each message once, with its count. At
    most 40: the app's own (its subsystem starts with its bundle id) first, then the most recent others."""
    if target.kind != "simulator":
        return _iphone_error_logs(target, since, bundle_id)
    executable = simctl.list_apps(target.udid).get(bundle_id, {}).get("CFBundleExecutable")
    if not executable:
        raise DiagnosticsError(f"{bundle_id} is not installed on {target.name}")
    start = since.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    predicate = (f'process == "{executable}" AND (messageType == error OR messageType == fault) '
                 f'AND subsystem != "{OWN_NOISE}"')
    result = subprocess.run(["xcrun", "simctl", "spawn", target.udid, "log", "show", "--style", "ndjson",
                             "--start", start, "--predicate", predicate], capture_output=True, text=True)
    if result.returncode != 0:
        raise DiagnosticsError(f"log show failed: {result.stderr.strip()}")
    return fold_logs(result.stdout.splitlines(), bundle_id)


def _iphone_error_logs(target: Target, since: datetime, bundle_id: str) -> list[LogLine]:
    """An iPhone keeps no log history a user can read: its errors come from a live capture running in this
    process (ios_logs start), from the moment it started."""
    from . import device_logs
    capture = device_logs.running_capture(target.udid)
    if capture is None:
        raise DiagnosticsError("an iPhone's log can only be read live: start a capture (ios_logs action=start, or "
                               "`ghosthand logs --app ID` in a terminal), make the problem happen, then look again")
    executable = list_apps(target).get(bundle_id, {}).get("CFBundleExecutable")
    if not executable:
        raise DiagnosticsError(f"{bundle_id} is not installed on {target.name}")
    local_since = since.astimezone().replace(tzinfo=None)
    lines = capture.lines(since=local_since, matches=device_logs.matcher(executable, errors_only=True))
    return [LogLine(line.time.astimezone(), line.level, line.source, line.message, count)
            for line, count in device_logs.fold(lines, MAX_LOG_LINES)]


def fold_logs(lines: list[str], bundle_id: str = "") -> list[LogLine]:
    """One LogLine per distinct message (memory addresses aside), at its latest time, ordered by time."""
    folded: dict[tuple[str, str], LogLine] = {}
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "eventMessage" not in entry:
            continue  # the closing {"count": …, "finished": 1}
        source = ":".join(part for part in (entry.get("subsystem"), entry.get("category")) if part)
        message = entry["eventMessage"].strip()
        time, key = _log_time(entry.get("timestamp", "")), (source, ADDRESS.sub("0x…", message))
        if seen := folded.pop(key, None):
            seen.time, seen.message, seen.repeats = time, message, seen.repeats + 1
            folded[key] = seen  # re-inserted: the dict stays in order of latest time
        else:
            folded[key] = LogLine(time, entry.get("messageType") or "?", source, message)
    own = [line for line in folded.values() if bundle_id and line.source.startswith(bundle_id)]
    others = [line for line in folded.values() if line not in own]
    kept = own[-MAX_LOG_LINES:]
    room = MAX_LOG_LINES - len(kept)
    kept += others[-room:] if room else []
    return sorted(kept, key=lambda line: line.time)


def _log_time(text: str) -> datetime:
    # "2026-12-10 23:19:38.348781+0100"
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f%z")
    except ValueError:
        return datetime.fromtimestamp(0, timezone.utc)


def report(target: Target, since: datetime, bundle_id: str | None = None, logs: bool = True) -> str:
    """Crashes, and the app's error logs when they can be read, as text for a person or a model."""
    found = crashes(target, since, bundle_id)
    installed = list_apps(target) if found and bundle_id is None else {}
    apps = [c for c in found if bundle_id or c.bundle_id in installed]
    services = [c for c in found if c not in apps]
    parts = [f"Since {since.astimezone():%H:%M:%S}:"]
    parts += [crash.describe() for crash in apps] or ["no app crash" + (f" of {bundle_id}" if bundle_id else "")]
    if services:
        counts: dict[str, int] = {}
        for crash in services:
            counts[crash.process] = counts.get(crash.process, 0) + 1
        parts.append(f"also {len(services)} crashes of system services, usually unrelated: "
                     + ", ".join(f"{name} ×{count}" if count > 1 else name for name, count in counts.items()))
    if logs and bundle_id:
        try:
            lines = error_logs(target, since, bundle_id)
            parts.append(f"{len(lines)} error log lines of {bundle_id}" + (":" if lines else ""))
            parts += [line.describe() for line in lines]
        except DiagnosticsError as error:
            parts.append(f"no error logs: {error}")
    return "\n".join(parts)
