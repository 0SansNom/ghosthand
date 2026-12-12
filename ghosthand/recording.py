"""Screen recordings of a simulator, with `simctl io recordVideo`.

A recording outlives the command that started it (the CLI returns, the MCP call ends), so its
process and file are kept in a small state file until `stop`. iPhones are not supported: Apple
offers no command-line way to record a device's screen.
"""

import json
import os
import signal
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .errors import GhosthandError
from .paths import STATE_DIR
from .targets import Target

RECORDINGS_DIR = STATE_DIR / "recordings"
_children: dict[int, subprocess.Popen] = {}  # recordings this process started: reaped on stop


class RecordingError(GhosthandError):
    pass


@dataclass
class Recording:
    pid: int
    path: str
    started: float


def _state_file(udid: str) -> Path:
    return RECORDINGS_DIR / f"{udid}.json"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while _alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def current(udid: str) -> Recording | None:
    try:
        recording = Recording(**json.loads(_state_file(udid).read_text()))
    except (FileNotFoundError, ValueError, TypeError):
        return None
    if not _alive(recording.pid):
        _state_file(udid).unlink(missing_ok=True)
        return None
    return recording


def default_path(target: Target) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return RECORDINGS_DIR / f"{target.name.replace(' ', '-')}-{stamp}.mp4"


def start(target: Target, path: str | Path | None = None) -> Recording:
    if target.kind != "simulator":
        raise RecordingError("screen recording works on simulators only: Apple offers no command-line way "
                             "to record an iPhone's screen (QuickTime Player can, by hand)")
    if existing := current(target.udid):
        raise RecordingError(f"{target.name} is already being recorded to {existing.path}; "
                             f"stop it first with `ghosthand record stop`")
    out = Path(path).expanduser().resolve() if path else default_path(target)
    if out.suffix.lower() not in (".mp4", ".mov"):
        raise RecordingError(f"{out.name}: give a .mp4 or .mov file name")
    out.parent.mkdir(parents=True, exist_ok=True)
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    log = RECORDINGS_DIR / f"{target.udid}.log"
    with open(log, "w") as handle:
        process = subprocess.Popen(
            ["xcrun", "simctl", "io", target.udid, "recordVideo", "--codec=h264", "--force", str(out)],
            stdout=handle, stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:  # simctl says when the first frame is captured
        if process.poll() is not None:
            raise RecordingError(f"the recording did not start: {log.read_text().strip()[-300:]}")
        if "Recording started" in log.read_text():
            break
        time.sleep(0.1)
    else:
        process.send_signal(signal.SIGINT)
        raise RecordingError(f"the recording did not start within 10 s, see {log}")
    _children[process.pid] = process
    recording = Recording(process.pid, str(out), time.time())
    _state_file(target.udid).write_text(json.dumps(asdict(recording)))
    return recording


def stop(target: Target) -> tuple[Path, float]:
    """Finish the file (simctl writes the movie index on SIGINT) and return it with its length."""
    recording = current(target.udid)
    if recording is None:
        raise RecordingError(f"{target.name} is not being recorded")
    os.kill(recording.pid, signal.SIGINT)
    if child := _children.pop(recording.pid, None):  # our own child: wait() also reaps it
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
    if not _wait_gone(recording.pid, 15):
        os.kill(recording.pid, signal.SIGTERM)  # simctl did not finish: stop it, the file may be unusable
        if not _wait_gone(recording.pid, 5):
            # Still recording: keep following it, so a later `stop` can try again and `start` refuses a second one.
            raise RecordingError(f"the recording of {target.name} (process {recording.pid}) does not stop; "
                                 f"try `ghosthand record stop` again, or end that process")
    _state_file(target.udid).unlink(missing_ok=True)
    path = Path(recording.path)
    if not path.exists() or path.stat().st_size == 0:
        raise RecordingError(f"the recording did not finish cleanly; see {RECORDINGS_DIR / (target.udid + '.log')}")
    return path, time.time() - recording.started
