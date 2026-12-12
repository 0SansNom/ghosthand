from datetime import datetime, timezone

import pytest

from ghosthand import device_logs, diagnostics
from ghosthand.device_logs import Capture, LiveLine, LogsError, parse_relay, parse_stream
from ghosthand.physical import PhysicalDevice

PHONE = PhysicalDevice("PHONE-1", "Test iPhone", "iOS 27.3", "connected", "wired", "enabled")
NOW = datetime(2026, 12, 12, 12, 0, 0)


def test_relay_lines_are_parsed_with_their_continuations():
    lines = parse_relay([
        "Dec 12 11:40:02 iPhone backboardd(CoreBrightness)[63] <Notice>: brightness 0.5",
        "Dec 12 11:40:03 iPhone MyApp[812] <Error>: request failed",
        "    status: 500",
        "",
        "Dec 12 11:40:04 iPhone kernel[0] <Notice>: wake",
    ], now=NOW)
    assert [(l.process, l.pid, l.level, l.source) for l in lines] == [
        ("backboardd", 63, "Notice", "CoreBrightness"), ("MyApp", 812, "Error", ""), ("kernel", 0, "Notice", "")]
    assert lines[1].message == "request failed\n    status: 500" and lines[1].is_error
    assert lines[0].time == datetime(2026, 12, 12, 11, 40, 2)


def test_a_continuation_at_the_start_of_a_batch_joins_the_line_before():
    previous = LiveLine(NOW, "MyApp", 1, "Error", "", "first part")
    assert parse_relay(["second part"], now=NOW, previous=previous) == []
    assert previous.message == "first part\nsecond part"


def test_a_december_line_read_in_january_is_last_year():
    (line,) = parse_relay(["Dec 31 23:59:59 iPhone kernel[0] <Notice>: late"], now=datetime(2027, 1, 1, 0, 0, 5))
    assert line.time.year == 2026


def test_simulator_stream_entries_are_parsed():
    (line,) = parse_stream([
        '{"timestamp":"2026-12-12 11:40:02.123456+0100","messageType":"Default","eventMessage":"hello",'
        '"processImagePath":"/Applications/MyApp.app/MyApp","processID":812,"subsystem":"com.example","category":"net"}',
        '{"count": 1, "finished": 1}', "not json"])
    assert (line.process, line.pid, line.level, line.source, line.message) == (
        "MyApp", 812, "Notice", "com.example:net", "hello")


def test_matcher_and_fold():
    lines = [LiveLine(NOW, "MyApp", 1, "Error", "", f"timeout after {n} ms at 0x{n:x}") for n in (10, 20, 30)]
    lines.append(LiveLine(NOW, "Other", 2, "Notice", "", "ok"))
    keep = device_logs.matcher("myapp", errors_only=True)
    assert [l.process for l in lines if keep(l)] == ["MyApp"] * 3
    (only, count), = device_logs.fold([l for l in lines if keep(l)], 10)
    assert count == 3 and "30 ms" in only.message  # numbers aside, the same message, at its latest
    assert device_logs.describe(lines[:3])[0].endswith("(×3)")


def test_new_lines_keep_coming_once_the_buffer_is_full(monkeypatch):
    monkeypatch.setattr(device_logs, "KEPT", 3)
    capture = Capture(PHONE)
    seen = 0
    for n in range(5):
        capture._lines.append(LiveLine(NOW, "p", n, "Notice", "", str(n)))
        capture._total += 1
        new, seen = capture.new_lines(seen)
        assert [l.message for l in new] == [str(n)]


def test_an_untrusted_mac_is_told_what_to_do(monkeypatch):
    def mux(message, keep=False):
        if message["MessageType"] == "ListDevices":
            return None, {"DeviceList": [{"DeviceID": 3, "Properties": {"SerialNumber": "PHONE1"}}]}
        return None, {"Number": 2}
    monkeypatch.setattr(device_logs, "_mux", mux)
    with pytest.raises(LogsError, match="tap Trust"):
        device_logs.open_relay("PHONE-1")


def test_an_iphone_not_connected_is_told_what_to_do(monkeypatch):
    monkeypatch.setattr(device_logs, "_mux", lambda message, keep=False: (None, {"DeviceList": []}))
    with pytest.raises(LogsError, match="connect it with a cable"):
        device_logs.open_relay("PHONE-1")


def test_iphone_error_logs_come_from_a_running_capture(monkeypatch):
    monkeypatch.setattr(diagnostics, "list_apps", lambda target: {"com.example.app": {"CFBundleExecutable": "MyApp"}})
    since = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    with pytest.raises(diagnostics.DiagnosticsError, match="only be read live"):
        diagnostics.error_logs(PHONE, since, "com.example.app")

    class Running:
        def lines(self, since=None, matches=None):
            found = [LiveLine(datetime(2026, 12, 12, 11, 59), "MyApp", 1, "Error", "Net", "offline"),
                     LiveLine(datetime(2026, 12, 12, 11, 59), "MyApp", 1, "Notice", "", "fine"),
                     LiveLine(datetime(2026, 12, 12, 11, 59), "Other", 2, "Error", "", "not ours")]
            return [line for line in found if matches(line)]
    monkeypatch.setattr(device_logs, "running_capture", lambda udid: Running())
    (line,) = diagnostics.error_logs(PHONE, since, "com.example.app")
    assert (line.level, line.source, line.message) == ("Error", "Net", "offline")
