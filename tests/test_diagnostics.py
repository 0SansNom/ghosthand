import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ghosthand import diagnostics
from ghosthand.diagnostics import DiagnosticsError, fold_logs, parse_crash
from ghosthand.physical import PhysicalDevice
from ghosthand.simctl import Simulator

REAL_CRASHES = diagnostics.crashes  # taken before conftest stands in for it in every test


def ips(bug_type="309", **body) -> str:
    header = {"app_name": "Notes", "bundleID": "com.example.notes", "bug_type": bug_type, "platform": 7,
              "timestamp": "2026-12-10 23:22:11.00 +0100"}
    return json.dumps(header) + "\n" + json.dumps(body)


CRASH_BODY = {
    "coalitionName": "com.apple.CoreSimulator.SimDevice.UDID",
    "exception": {"type": "EXC_BAD_ACCESS", "signal": "SIGSEGV", "subtype": "KERN_INVALID_ADDRESS at 0x0"},
    "termination": {"indicator": "Segmentation fault: 11"},
    "faultingThread": 1,
    "usedImages": [{"name": "Notes"}, {"name": "UIKitCore"}],
    "threads": [{"frames": [{"imageIndex": 1, "symbol": "idle"}]},
                {"frames": [{"imageIndex": 0, "symbol": "NoteView.save()"},
                            {"imageIndex": 1, "imageOffset": 4096}]}],
}


def test_a_crash_report_is_summed_up_by_its_crashed_thread():
    crash = parse_crash(ips(**CRASH_BODY), "/reports/Notes.ips")
    assert crash.describe() == (
        "23:22:11 Notes (com.example.notes) crashed: EXC_BAD_ACCESS (SIGSEGV), KERN_INVALID_ADDRESS at 0x0; "
        "Segmentation fault: 11\n"
        "    Notes  NoteView.save()\n"
        "    UIKitCore  0x1000\n"
        "    report: /reports/Notes.ips")


def test_other_reports_are_not_crashes():
    assert parse_crash(ips(bug_type="298"), "jetsam.ips") is None  # a memory-pressure event
    assert parse_crash("not json", "broken.ips") is None


def log(time, message, subsystem="com.apple.UIKit", level="Error"):
    return json.dumps({"timestamp": f"2026-12-10 23:{time}.000000+0100", "messageType": level,
                       "subsystem": subsystem, "category": "general", "eventMessage": message})


def test_logs_fold_repeats_even_when_only_an_address_differs():
    lines = [log("01:00", "view <0x1> is not in a window"), log("01:01", "network down"),
             log("01:02", "view <0x2> is not in a window"), '{"count":3,"finished":1}']
    folded = fold_logs(lines)
    assert [(line.message, line.repeats) for line in folded] == [
        ("network down", 1), ("view <0x2> is not in a window", 2)]
    assert folded[1].describe() == "23:01:02 Error [com.apple.UIKit:general] view <0x2> is not in a window (×2)"


def test_the_apps_own_logs_are_kept_first(monkeypatch):
    monkeypatch.setattr(diagnostics, "MAX_LOG_LINES", 2)
    lines = [log("01:00", "own error", subsystem="com.example.notes"),
             log("01:01", "framework 1"), log("01:02", "framework 2"), log("01:03", "framework 3")]
    assert [line.message for line in fold_logs(lines, "com.example.notes")] == ["own error", "framework 3"]


def test_an_iphones_logs_without_a_capture_say_how_to_get_them():
    phone = PhysicalDevice("UDID", "iPhone", "iOS 27.3", "paired", "wired", "enabled")
    with pytest.raises(DiagnosticsError, match="only be read live: start a capture"):
        diagnostics.error_logs(phone, datetime.now(timezone.utc), "com.example.notes")


def test_simulator_crashes_since_a_time_and_from_this_simulator(monkeypatch, tmp_path):
    monkeypatch.setattr(diagnostics, "MAC_REPORTS", tmp_path)
    (tmp_path / "Notes.ips").write_text(ips(**CRASH_BODY))
    (tmp_path / "MacApp.ips").write_text(ips(**CRASH_BODY).replace('"platform": 7', '"platform": 1'))
    (tmp_path / "Other.ips").write_text(ips(**{**CRASH_BODY, "coalitionName": "com.apple.CoreSimulator.SimDevice.OTHER"}))
    found = diagnostics._simulator_crashes("UDID", datetime.now(timezone.utc) - timedelta(minutes=1))
    assert [crash.report for crash in found] == [str(tmp_path / "Notes.ips")]  # not the Mac's, not another sim's
    assert diagnostics._simulator_crashes("UDID", datetime.now(timezone.utc) + timedelta(minutes=1)) == []


def test_a_report_being_written_or_unreadable_is_skipped_not_fatal(monkeypatch, tmp_path):
    monkeypatch.setattr(diagnostics, "MAC_REPORTS", tmp_path)
    (tmp_path / "Notes.ips").write_text(ips(**CRASH_BODY))
    (tmp_path / "Half.ips").write_text('{"bug_type":"309","app_na')  # iOS is still writing it
    (tmp_path / "List.ips").write_text('["not", "a", "header"]\n{}')
    (tmp_path / "Body.ips").write_text(ips().replace("{}", "[]"))
    found = diagnostics._simulator_crashes("UDID", datetime.now(timezone.utc) - timedelta(minutes=1))
    assert [crash.process for crash in found] == ["Notes"]


def test_the_runners_failed_launches_are_left_out_but_not_its_crashes(monkeypatch, tmp_path):
    monkeypatch.setattr(diagnostics, "MAC_REPORTS", tmp_path)
    runner = ips(**CRASH_BODY).replace("com.example.notes", "dev.ghosthand.runner.uitests")
    (tmp_path / "Crash.ips").write_text(runner)
    (tmp_path / "Launch.ips").write_text(runner.replace('"indicator"', '"namespace": "DYLD", "indicator"'))
    simulator = Simulator("UDID", "iPhone 17", "Booted", "iOS 27.2")
    since = datetime(2026, 12, 10, 22, tzinfo=timezone.utc)
    assert [Path(crash.report).name for crash in REAL_CRASHES(simulator, since)] == ["Crash.ips"]


def test_report_details_app_crashes_and_sums_up_system_services(monkeypatch):
    app = parse_crash(ips(**CRASH_BODY), "/reports/Notes.ips")
    service = parse_crash(ips(**CRASH_BODY).replace('"Notes"', '"intelligencetasksd"', 1)
                          .replace("com.example.notes", ""), "/reports/daemon.ips")
    monkeypatch.setattr(diagnostics, "crashes", lambda *args, **kwargs: [app, service, service])
    monkeypatch.setattr(diagnostics, "list_apps", lambda target: {"com.example.notes": {}})
    simulator = Simulator("UDID", "iPhone 17", "Booted", "iOS 27.2")
    text = diagnostics.report(simulator, datetime(2026, 12, 10, 22, tzinfo=timezone.utc))
    assert "Notes (com.example.notes) crashed" in text
    assert text.endswith("also 2 crashes of system services, usually unrelated: intelligencetasksd ×2")


def test_the_culprit_is_the_first_frame_in_the_apps_code():
    crash = parse_crash(ips(**CRASH_BODY), "/reports/Notes.ips")
    assert crash.culprit == "Notes  NoteView.save()"
    crash.frames = ["UIKitCore  layout", "Notes  NoteView.draw()"]
    assert crash.culprit == "Notes  NoteView.draw()"
    crash.frames = ["UIKitCore  layout"]
    assert crash.culprit == "UIKitCore  layout"
