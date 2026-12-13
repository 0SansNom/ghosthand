import json

import pytest

from ghosthand import runner
from ghosthand.device import Device
from ghosthand.runner import RunnerState
from ghosthand.simctl import Simulator


def target():
    return Simulator("U", "iPhone", "Booted", "iOS 27.1")


def test_client_sends_the_bearer_token():
    client = runner.RunnerClient("http://127.0.0.1:9", token="secret")
    assert client._http.headers["authorization"] == "Bearer secret"


def test_load_state_tolerates_a_file_written_before_tokens(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RUNNERS_DIR", tmp_path)
    (tmp_path / "U.json").write_text(json.dumps({"udid": "U", "port": 1, "pid": 2, "log": "l"}))
    state = runner.load_state("U")
    assert state is not None and state.token == ""


def test_reusable_needs_a_token_and_an_answer(monkeypatch):
    state = RunnerState("U", 1, 2, "log", url="http://127.0.0.1:1", token="t")
    monkeypatch.setattr(runner, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(runner.RunnerClient, "is_up", lambda self: True)
    assert runner._reusable(state) is state

    assert runner._reusable(RunnerState("U", 1, 2, "log", url="http://127.0.0.1:1")) is None
    monkeypatch.setattr(runner.RunnerClient, "is_up", lambda self: False)
    assert runner._reusable(state) is None


def test_start_stops_a_mute_runner_before_launching(monkeypatch):
    state = RunnerState("U", 8100, 99, "log", url="http://127.0.0.1:8100", token="t")
    monkeypatch.setattr(runner, "load_state", lambda udid: state)
    stopped = []
    monkeypatch.setattr(runner, "stop", lambda udid: stopped.append(udid) or True)
    monkeypatch.setattr(runner, "_reusable", lambda current: None)
    monkeypatch.setattr(runner, "find_xctestrun", lambda products: (_ for _ in ()).throw(RuntimeError("past stop")))

    with pytest.raises(RuntimeError, match="past stop"):
        runner.start(target())
    assert stopped == ["U"]


def test_start_keeps_a_runner_that_answers(monkeypatch):
    state = RunnerState("U", 8100, 99, "log", url="http://127.0.0.1:8100", token="t")
    monkeypatch.setattr(runner, "load_state", lambda udid: state)
    monkeypatch.setattr(runner, "_reusable", lambda current: current)
    monkeypatch.setattr(runner, "stop", lambda udid: (_ for _ in ()).throw(AssertionError("stopped")))
    assert runner.start(target()) is state


class _Screen:
    def __init__(self):
        self.calls = []

    def screen(self):
        return {"width": 100, "height": 100}

    def tree(self, bundle_id=None):
        return {"type": "Button", "label": "OK", "frame": {"x": 0, "y": 0, "width": 20, "height": 10}}

    def tap(self, x, y, duration=None):
        self.calls.append((x, y, duration))


def test_tap_element_forwards_the_hold():
    client = _Screen()
    device = Device(target(), client)
    assert device.tap_element(0, 1.5).label == "OK"
    assert client.calls == [(10.0, 5.0, 1.5)]


def test_a_request_outlasts_xcuitests_own_wait():
    # XCUITest waits up to about a minute for an app that keeps animating before it acts:
    # the client must still be waiting when the runner answers.
    assert runner.RunnerClient("http://127.0.0.1:9")._http.timeout.read >= 90
    state = RunnerState("U", 8100, 99, "log", url="http://127.0.0.1:8100", token="t")
    assert runner.client_from(state)._http.timeout.read >= 90


def test_start_runs_only_the_server_test(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RUNNERS_DIR", tmp_path)
    monkeypatch.setattr(runner, "load_state", lambda udid: None)
    monkeypatch.setattr(runner, "find_xctestrun", lambda products: tmp_path / "Runner.xctestrun")
    monkeypatch.setattr(runner, "_needs_build", lambda target, xctestrun: False)
    launched = []

    def popen(args, **kwargs):
        launched.append(args)
        raise RuntimeError("launched")

    monkeypatch.setattr(runner.subprocess, "Popen", popen)
    with pytest.raises(RuntimeError, match="launched"):
        runner.start(target())
    assert f"-only-testing:{runner.SERVER_TEST}" in launched[0]


class _Recorder(runner.RunnerClient):
    """A client that records what it would send; `/erase` answers with `left` characters left."""

    def __init__(self, left=0):
        super().__init__("http://127.0.0.1:9")
        self.sent, self.left = [], left

    def _post(self, path, **body):
        self.sent.append((path, body))
        return {"ok": True, "left": self.left}


def test_a_double_tap_and_a_long_press_are_told_apart():
    client = _Recorder()
    client.tap(1, 2, taps=2)
    client.tap(1, 2, 1.5, taps=2)  # a hold wins: a press cannot also be a double tap
    client.tap(1, 2)
    assert [body for _, body in client.sent] == [
        {"x": 1.0, "y": 2.0, "taps": 2}, {"x": 1.0, "y": 2.0, "duration": 1.5}, {"x": 1.0, "y": 2.0}]


def test_a_drag_holds_before_and_after_moving():
    client = _Recorder()
    client.drag(10, 20, 30, 40)
    path, body = client.sent[0]
    assert path == "/swipe"
    assert body["hold"] == 1.0 and body["holdAtEnd"] > 0
    client.swipe(10, 20, 30, 40)
    assert "hold" not in client.sent[1][1]  # a swipe still flicks at once


def test_typing_with_clear_erases_first():
    client = _Recorder()
    client.type_text("Lyon", clear=True)
    assert [path for path, _ in client.sent] == ["/erase", "/type"]
    client.sent.clear()
    client.type_text("", clear=True)  # just empty the field
    assert [path for path, _ in client.sent] == ["/erase"]


def test_text_left_after_the_cursor_is_reported():
    client = _Recorder(left=3)
    with pytest.raises(runner.RunnerError, match="3 characters stayed after the cursor"):
        client.type_text("Lyon", clear=True)
    assert [path for path, _ in client.sent] == ["/erase"]  # nothing typed onto the old text
