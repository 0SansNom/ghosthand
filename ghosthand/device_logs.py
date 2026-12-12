"""Live logs of a device: what its apps write while something happens.

An iPhone keeps no log history that a user can read (`log collect --device` needs root), but it streams its
log live to a trusted Mac: usbmuxd hands this Mac's pairing record to any local user, lockdownd opens the
iPhone's log relay with it, over TLS. That is what Xcode's console does; nothing is installed on the iPhone.
A simulator's log is read with `log stream` inside it.

Logs are live only: a capture starts, then the app is used, then the capture is read. The pairing record is
used to open the connection and is never stored or shown.
"""

import json
import os
import plistlib
import re
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from .errors import GhosthandError
from .targets import Target

USBMUXD = "/var/run/usbmuxd"
LOCKDOWN_PORT = 62078
RELAY = "com.apple.syslog_relay"
ERROR_LEVELS = ("Error", "Fault")
KEPT = 20000  # lines a capture keeps; older ones go


class LogsError(GhosthandError):
    pass


@dataclass
class LiveLine:
    time: datetime
    process: str
    pid: int
    level: str  # Notice, Info, Debug, Error, Fault ("Default" on a simulator reads as Notice)
    source: str  # the library on an iPhone, subsystem:category on a simulator
    message: str

    @property
    def is_error(self) -> bool:
        return self.level in ERROR_LEVELS

    def describe(self, chars: int = 300) -> str:
        message = " ".join(self.message.split())
        if len(message) > chars:
            message = message[:chars] + "…"
        source = f" ({self.source})" if self.source else ""
        return f"{self.time:%H:%M:%S} {self.process}[{self.pid}]{source} {self.level}: {message}"


# --- an iPhone's log relay ---------------------------------------------------------------------------------

def _mux(message: dict, keep: bool = False) -> tuple[socket.socket | None, dict]:
    """One usbmuxd request (plist protocol). With `keep` (Connect), the socket is returned: it then carries the
    connection to the iPhone; else it is closed."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(USBMUXD)
        body = plistlib.dumps({"ClientVersionString": "ghosthand", "ProgName": "ghosthand", **message})
        sock.sendall(struct.pack("<IIII", 16 + len(body), 1, 8, 1) + body)
        (length,) = struct.unpack("<I", _exact(sock, 4))
        reply = plistlib.loads(_exact(sock, length - 4)[12:])
    except (OSError, EOFError, plistlib.InvalidFileException) as error:
        sock.close()
        raise LogsError(f"usbmuxd did not answer: {error}") from error
    if not keep:
        sock.close()
        return None, reply
    return sock, reply


def _exact(sock: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise EOFError("the connection closed")
        data += chunk
    return data


def _send(sock: socket.socket, message: dict) -> None:
    body = plistlib.dumps(message)
    sock.sendall(struct.pack(">I", len(body)) + body)


def _receive(sock: socket.socket) -> dict:
    (length,) = struct.unpack(">I", _exact(sock, 4))
    return plistlib.loads(_exact(sock, length))


def _device_id(udid: str) -> int:
    _, reply = _mux({"MessageType": "ListDevices"})
    wanted = udid.replace("-", "").lower()
    for device in reply.get("DeviceList", []):
        if device.get("Properties", {}).get("SerialNumber", "").replace("-", "").lower() == wanted:
            return device["DeviceID"]
    raise LogsError("the iPhone is not reachable from this Mac: connect it with a cable (or keep it on the same "
                    "Wi-Fi with “Connect via network” on in Xcode), unlocked")


def _tls(pair: dict) -> ssl.SSLContext:
    """A client context with this Mac's pairing certificate. ssl reads certificates from files only: they are
    written to a private temporary folder and deleted as soon as they are loaded."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # the iPhone's certificate is self-signed by the pairing
    with tempfile.TemporaryDirectory(prefix="ghosthand-pair-") as folder:
        os.chmod(folder, 0o700)
        certificate, key = os.path.join(folder, "host.pem"), os.path.join(folder, "key.pem")
        with open(key, "wb", opener=lambda path, flags: os.open(path, flags, 0o600)) as handle:
            handle.write(pair["HostPrivateKey"])
        with open(certificate, "wb") as handle:
            handle.write(pair["HostCertificate"])
        context.load_cert_chain(certificate, key)
    return context


def _connect(device_id: int, port: int) -> socket.socket:
    sock, reply = _mux({"MessageType": "Connect", "DeviceID": device_id, "PortNumber": socket.htons(port)}, keep=True)
    if reply.get("Number") != 0:
        sock.close()
        raise LogsError(f"the iPhone refused a connection to port {port} (usbmuxd answer {reply.get('Number')})")
    return sock


def open_relay(udid: str) -> socket.socket:
    """A socket on the iPhone's log relay, streaming its log from now on."""
    device_id = _device_id(udid)
    _, reply = _mux({"MessageType": "ReadPairRecord", "PairRecordID": udid})
    if "PairRecordData" not in reply:
        raise LogsError("this Mac is not trusted by the iPhone yet: unlock it, connect it, and tap Trust")
    pair = plistlib.loads(reply["PairRecordData"])
    context = _tls(pair)
    lockdown = _connect(device_id, LOCKDOWN_PORT)
    try:
        _send(lockdown, {"Label": "ghosthand", "Request": "StartSession",
                         "HostID": pair["HostID"], "SystemBUID": pair["SystemBUID"]})
        session = _receive(lockdown)
        if "Error" in session:
            raise LogsError(f"the iPhone refused the session ({session['Error']}): unlock it and try again")
        if session.get("EnableSessionSSL"):
            lockdown = context.wrap_socket(lockdown)
        _send(lockdown, {"Label": "ghosthand", "Request": "StartService", "Service": RELAY})
        service = _receive(lockdown)
    except (OSError, EOFError, ssl.SSLError) as error:
        raise LogsError(f"the iPhone's lockdown service did not answer: {error}") from error
    finally:
        lockdown.close()
    if "Port" not in service:
        raise LogsError(f"the iPhone did not open its log relay ({service.get('Error', 'no port')})")
    relay = _connect(device_id, service["Port"])
    return context.wrap_socket(relay) if service.get("EnableServiceSSL") else relay


# "Dec 12 11:40:02 iPhone backboardd(CoreBrightness)[63] <Notice>: message"
_HEADER = re.compile(r"^(\w{3} +\d+ \d\d:\d\d:\d\d) \S+ ([^\[(]+?)(?:\(([^)]*)\))?\[(\d+)\] <(\w+)>: ?(.*)$")


def _relay_time(text: str, now: datetime) -> datetime:
    """The relay gives no year: the current one, or last year's for a December line read in January."""
    try:
        moment = datetime.strptime(f"{now.year} {' '.join(text.split())}", "%Y %b %d %H:%M:%S")
    except ValueError:
        return now
    return moment.replace(year=now.year - 1) if moment - now > timedelta(days=1) else moment


def parse_relay(lines: list[str], now: datetime | None = None, previous: LiveLine | None = None) -> list[LiveLine]:
    """Relay lines as LiveLines. A line without a header continues the message before it, which may be
    `previous`, the last line of the batch before."""
    now = now or datetime.now()
    parsed: list[LiveLine] = []
    for line in lines:
        if not line.strip():
            continue
        if match := _HEADER.match(line):
            when, process, source, pid, level, message = match.groups()
            parsed.append(LiveLine(_relay_time(when, now), process.strip(), int(pid), level, source or "", message))
        elif parsed or previous:
            (parsed[-1] if parsed else previous).message += "\n" + line
    return parsed


def _relay_lines(udid: str, stop: threading.Event) -> Iterator[list[str]]:
    sock = open_relay(udid)
    sock.settimeout(0.5)
    pending = b""
    try:
        while not stop.is_set():
            try:
                chunk = sock.recv(65536)
            except (socket.timeout, TimeoutError):
                continue
            if not chunk:
                raise LogsError("the iPhone closed its log relay (locked, or disconnected)")
            *complete, pending = (pending + chunk).replace(b"\x00", b"\n").split(b"\n")
            if complete:
                yield [line.decode("utf-8", "replace") for line in complete]
    finally:
        sock.close()


# --- a simulator's log -------------------------------------------------------------------------------------

def parse_stream(lines: list[str]) -> list[LiveLine]:
    """`log stream --style ndjson` entries as LiveLines."""
    parsed = []
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "eventMessage" not in entry:
            continue
        try:
            time = datetime.strptime(entry.get("timestamp", ""), "%Y-%m-%d %H:%M:%S.%f%z").astimezone().replace(tzinfo=None)
        except ValueError:
            time = datetime.now()
        level = entry.get("messageType") or "Notice"
        source = ":".join(part for part in (entry.get("subsystem"), entry.get("category")) if part)
        process = os.path.basename(entry.get("processImagePath") or "") or "?"
        parsed.append(LiveLine(time, process, int(entry.get("processID") or 0),
                               "Notice" if level == "Default" else level, source, entry["eventMessage"]))
    return parsed


def _stream_lines(udid: str, stop: threading.Event) -> Iterator[list[str]]:
    process = subprocess.Popen(["xcrun", "simctl", "spawn", udid, "log", "stream", "--style", "ndjson",
                                "--level", "info"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        assert process.stdout is not None
        for line in process.stdout:
            if stop.is_set():
                break
            yield [line]
        if not stop.is_set():
            raise LogsError("the simulator's log stream ended (is it still running?)")
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


# --- captures --------------------------------------------------------------------------------------------

class Capture:
    """A device's live log, read in the background into a bounded buffer, until stopped."""

    def __init__(self, target: Target):
        self.target = target
        self.started = datetime.now()
        self.error: str | None = None
        self._lines: deque[LiveLine] = deque(maxlen=KEPT)
        self._total = 0  # lines received, the ones the buffer dropped included
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._read, name=f"logs-{target.udid}", daemon=True)

    def start(self, timeout: float = 15) -> "Capture":
        self._thread.start()
        self._ready.wait(timeout)
        if self.error:
            raise LogsError(self.error)
        return self

    def _read(self) -> None:
        simulator = self.target.kind == "simulator"
        source = (_stream_lines if simulator else _relay_lines)(self.target.udid, self._stop)
        try:
            for batch in source:
                self._ready.set()
                with self._lock:
                    previous = self._lines[-1] if self._lines else None
                    lines = parse_stream(batch) if simulator else parse_relay(batch, previous=previous)
                    self._lines.extend(lines)
                    self._total += len(lines)
        except GhosthandError as error:
            self.error = str(error)
        except Exception as error:  # a thread must say why it stopped, not die silently
            self.error = f"the log capture stopped: {error}"
        finally:
            self._ready.set()

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def new_lines(self, after: int) -> tuple[list[LiveLine], int]:
        """The lines received after the first `after` ones (those still in the buffer), and the new count."""
        with self._lock:
            count = min(self._total - after, len(self._lines))
            return (list(self._lines)[-count:] if count > 0 else []), self._total

    def lines(self, since: datetime | None = None, matches: Callable[[LiveLine], bool] | None = None) -> list[LiveLine]:
        with self._lock:
            kept = list(self._lines)
        return [line for line in kept if (since is None or line.time >= since) and (matches is None or matches(line))]


@contextmanager
def capturing(target: Target) -> Iterator[Capture]:
    capture = Capture(target).start()
    try:
        yield capture
    finally:
        capture.stop()


def matcher(process: str | None = None, errors_only: bool = False) -> Callable[[LiveLine], bool]:
    """Lines of one process (its executable name, any case), and/or errors and faults only."""
    wanted = process.lower() if process else None
    return lambda line: (wanted is None or line.process.lower() == wanted) and (not errors_only or line.is_error)


def fold(lines: list[LiveLine], limit: int) -> list[tuple[LiveLine, int]]:
    """Each message once (memory addresses and numbers in it aside), with how many times it came, at its latest
    time; the most recent `limit`."""
    folded: dict[tuple[str, str], tuple[LiveLine, int]] = {}
    for line in lines:
        key = (line.process, re.sub(r"0x[0-9a-fA-F]+|\d+", "#", line.message))
        _, count = folded.pop(key, (line, 0))
        folded[key] = (line, count + 1)
    return list(folded.values())[-limit:]


def describe(lines: list[LiveLine], limit: int = 60) -> list[str]:
    return [line.describe() + (f" (×{count})" if count > 1 else "") for line, count in fold(lines, limit)]


# --- captures kept by a long-lived process (the MCP server), one per device --------------------------------

_captures: dict[str, Capture] = {}
_captures_lock = threading.Lock()


def start_capture(target: Target) -> Capture:
    """Start reading the device's log in the background, or return the capture already running."""
    with _captures_lock:
        capture = _captures.get(target.udid)
        if capture and capture.running:
            return capture
        capture = Capture(target).start()
        _captures[target.udid] = capture
        return capture


def running_capture(udid: str) -> Capture | None:
    capture = _captures.get(udid)
    return capture if capture and capture.running else None


def stop_capture(udid: str) -> Capture | None:
    with _captures_lock:
        capture = _captures.pop(udid, None)
    if capture:
        capture.stop()
    return capture
