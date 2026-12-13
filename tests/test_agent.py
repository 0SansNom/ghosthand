import io
import json
import threading

from PIL import Image

from ghosthand.agent import TOOLS, Agent
from ghosthand.device import Device
from ghosthand.llm import Decision, Judgment, Usage
from ghosthand.runner import RunnerError
from ghosthand.simctl import Simulator


def png(width=40, height=80) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, format="PNG")
    return out.getvalue()


class FakeClient:
    """Two screens: a list with a "Général" button, and the page it opens."""

    def __init__(self):
        self.page = "home"
        self.taps = []
        self.sequences = []

    def screen(self):
        return {"width": 400, "height": 800, "scale": 3, "orientation": "portrait"}

    def screenshot(self, fast=False):
        return png()

    def text(self, accurate=True):
        return []

    def tree(self, bundle_id=None):
        label = "Général" if self.page == "home" else "Informations"
        return {"type": "Application", "bundleId": "com.apple.Preferences", "frame": self._frame(0, 0, 400, 800),
                "children": [{"type": "Button", "label": label, "frame": self._frame(0, 100, 400, 50)}]}

    def tap(self, x, y, duration=None, taps=1):
        self.taps.append((x, y) if taps == 1 else (x, y, "double"))
        self.page = "general"

    def drag(self, from_x, from_y, to_x, to_y, hold=1.0):
        self.dragged = (from_x, from_y, to_x, to_y)

    def pinch(self, x, y, scale):
        self.pinched = (x, y, scale)
        return {"ok": True}

    def type_text(self, text, clear=False):
        self.typed = (text, clear)

    def sequence(self, steps, timeout=3.0):
        self.sequences.append(steps)
        self.page = "general"

    def adjust(self, x, y, value):
        self.adjusted = (x, y, value)
        return "10"

    @staticmethod
    def _frame(x, y, w, h):
        return {"x": x, "y": y, "width": w, "height": h}


class Scripted:
    model = "scripted"

    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.prompts = []

    def decide(self, system, text, image, tools):
        self.prompts.append(text)
        return self.decisions.pop(0)


def make_agent(tmp_path, decisions, **kwargs):
    client = FakeClient()
    device = Device(Simulator("UDID", "iPhone Test", "Booted", "iOS 27.1"), client)
    llm = Scripted(decisions)
    agent = Agent(device, llm, traces_dir=tmp_path, **kwargs)
    agent._apps_block = lambda: "Installed apps: com.apple.Preferences  Réglages"
    return agent, client, llm


def test_successful_run_writes_trace(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    agent, client, llm = make_agent(tmp_path, [
        Decision("tap_element", {"index": 0, "reason": "open it"}, usage=Usage(100, 20, 50, 0)),
        Decision("finish", {"success": True, "summary": "done"}, usage=Usage(10, 5)),
    ])
    result = agent.run("Open General", run_id="run1")

    assert (result.status, result.summary) == ("success", "done")
    assert client.taps == [(200, 125)]
    assert result.usage.input_tokens == 110 and result.usage.cache_read_tokens == 50
    assert '[0] Button "Informations"' in llm.prompts[1]
    assert "Step 1: tap_element(index=0) -> ok" in llm.prompts[1]

    trace = tmp_path / "run1"
    run = json.loads((trace / "run.json").read_text())
    assert run["status"] == "success" and run["steps"] == 2
    steps = [json.loads(line) for line in (trace / "steps.jsonl").read_text().splitlines()]
    assert [s["action"] for s in steps] == ["tap_element", "finish"]
    assert (trace / "step-001.jpg").read_bytes()[:2] == b"\xff\xd8"


def test_bad_index_is_reported_to_the_model(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    agent, client, llm = make_agent(tmp_path, [
        Decision("tap_element", {"index": 7, "reason": "oops"}),
        Decision("finish", {"success": False, "summary": "gave up"}),
    ])
    result = agent.run("Open General")
    assert result.status == "failed"
    assert client.taps == []
    assert "error: no element [7] on this screen (the screen did not change)" in llm.prompts[1]


def test_stops_after_max_steps_and_when_model_stays_silent(tmp_path):
    agent, _, _ = make_agent(tmp_path, [Decision("wait", {"seconds": 0.5, "reason": "loading"})] * 2, max_steps=2)
    assert agent.run("Wait forever").status == "max_steps"

    agent, _, _ = make_agent(tmp_path, [Decision(None, text="hmm")] * 3)
    result = agent.run("Say nothing")
    assert (result.status, result.summary) == ("error", "The model stopped calling tools.")


def test_cancel_and_refusal(tmp_path):
    cancel = threading.Event()
    cancel.set()
    agent, _, _ = make_agent(tmp_path, [], cancel=cancel)
    assert agent.run("Anything").status == "cancelled"

    agent, _, _ = make_agent(tmp_path, [Decision(None, text="Request declined (cyber).", stop_reason="refusal")])
    result = agent.run("Anything")
    assert (result.status, result.summary) == ("error", "Request declined (cyber).")


def test_tool_schemas_are_strict():
    for tool in TOOLS:
        schema = tool["input_schema"]
        assert tool["strict"] and schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


class Reviewer(Scripted):
    """Scripted operator plus scripted structured answers (plan, checks)."""

    def __init__(self, decisions, judgments):
        super().__init__(decisions)
        self.judgments = list(judgments)
        self.judged = []

    def judge(self, system, text, image, schema, effort=None):
        self.judged.append(text)
        return Judgment(self.judgments.pop(0), Usage(1, 1))


PLAN = {"checkpoints": [{"goal": "General open", "evidence": "Informations row"}], "notes": ""}


def test_reliable_mode_plans_and_verifies(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    client = FakeClient()
    device = Device(Simulator("UDID", "iPhone Test", "Booted", "iOS 27.1"), client)
    llm = Reviewer(
        [
            Decision("checkpoint_done", {"index": 0, "evidence": "too early"}),
            Decision("tap_element", {"index": 0, "reason": "open General"}),
            Decision("checkpoint_done", {"index": 0, "evidence": "Informations visible"}),
            Decision("finish", {"success": True, "summary": "General is open"}),
        ],
        [
            PLAN,
            {"verified": False, "reason": "still on the list"},
            {"verified": True, "reason": "Informations is shown"},
            {"verified": True, "reason": "General page visible"},
        ],
    )
    agent = Agent(device, llm, traces_dir=tmp_path, mode="reliable")
    agent._apps_block = lambda: "apps"
    result = agent.run("Open General", run_id="r1")

    assert result.status == "success"
    assert result.plan == [{"goal": "General open", "evidence": "Informations row", "done": True}]
    assert "[>] 0. General open" in llm.prompts[0]
    assert "checkpoint 0 NOT verified: still on the list" in llm.prompts[1]
    assert "[x] 0. General open" in llm.prompts[3]
    assert [s.check["verified"] for s in result.steps if s.check] == [False, True, True]


def test_reliable_mode_fails_after_repeated_unverified_finish(tmp_path):
    agent, _, llm = make_agent(tmp_path, [Decision("finish", {"success": True, "summary": "done"})] * 2,
                               mode="reliable")
    llm.judge = Reviewer([], [PLAN, {"verified": False, "reason": "nothing changed"},
                              {"verified": False, "reason": "nothing changed"}]).judge
    result = agent.run("Open General")
    assert result.status == "failed" and "not verified: nothing changed" in result.summary



class MovingClient(FakeClient):
    """The screen changes between the agent's observation and its tap."""

    def __init__(self, later_children):
        super().__init__()
        self.reads = 0
        self.later_children = later_children

    def tree(self, bundle_id=None):
        self.reads += 1
        if self.reads == 1:
            return super().tree(bundle_id)
        return {"type": "Application", "bundleId": "com.apple.Preferences", "frame": self._frame(0, 0, 400, 800),
                "children": self.later_children}


def run_with(tmp_path, monkeypatch, client):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    device = Device(Simulator("UDID", "iPhone Test", "Booted", "iOS 27.1"), client)
    llm = Scripted([Decision("tap_element", {"index": 0, "reason": "open"}),
                    Decision("finish", {"success": False, "summary": "stop"})])
    agent = Agent(device, llm, traces_dir=tmp_path)
    agent._apps_block = lambda: "apps"
    agent.run("Open General")
    return llm


def test_tap_follows_an_element_that_moved(tmp_path, monkeypatch):
    client = MovingClient([{"type": "Button", "label": "Général", "frame": FakeClient._frame(0, 300, 400, 50)}])
    llm = run_with(tmp_path, monkeypatch, client)
    assert client.taps == [(200, 325)]
    assert "tapped its new position" in llm.prompts[1]


def test_tap_is_skipped_when_the_element_vanished(tmp_path, monkeypatch):
    client = MovingClient([{"type": "Button", "label": "Annuler", "frame": FakeClient._frame(0, 100, 400, 50)}])
    llm = run_with(tmp_path, monkeypatch, client)
    assert client.taps == []
    assert "is no longer on screen; nothing was tapped" in llm.prompts[1]


def test_tap_is_refused_when_a_floating_window_covers_the_element(tmp_path, monkeypatch):
    video = {"type": "Window", "label": "Picture in Picture", "floating": True,
             "frame": FakeClient._frame(0, 80, 300, 200),
             "children": [{"type": "Other", "label": "Video", "frame": FakeClient._frame(0, 80, 300, 200)}]}
    client = MovingClient([{"type": "Button", "label": "Général", "frame": FakeClient._frame(0, 100, 400, 50)},
                           video])
    llm = run_with(tmp_path, monkeypatch, client)
    assert client.taps == []
    assert "is under a floating window (Picture in Picture" in llm.prompts[1]


def test_tap_sequence_runs_on_the_device_in_one_request(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    agent, client, llm = make_agent(tmp_path, [
        Decision("tap_sequence", {"steps": [{"index": 0, "label": ""}, {"index": -1, "label": "Informations"}],
                                  "reason": "open General then About"}),
        Decision("finish", {"success": True, "summary": "done"}),
    ])
    agent.run("Open About")
    assert client.sequences == [[{"x": 200, "y": 125}, {"label": "Informations"}]]
    assert "ok (2 taps)" in llm.prompts[1]


def test_bad_tap_sequence_is_reported_and_nothing_is_tapped(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    agent, client, llm = make_agent(tmp_path, [
        Decision("tap_sequence", {"steps": [{"index": 7, "label": ""}], "reason": "x"}),
        Decision("finish", {"success": False, "summary": "stop"}),
    ])
    agent.run("Open About")
    assert client.sequences == []
    assert "step 1: no element [7] on this screen; nothing was tapped" in llm.prompts[1]


def test_adjust_sets_a_wheel_and_refuses_a_button(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    agent, client, llm = make_agent(tmp_path, [
        Decision("adjust", {"index": 0, "value": "10", "reason": "a button is no wheel"}),
        Decision("finish", {"success": False, "summary": "stop"}),
    ])
    agent.run("Set the hour")
    assert not hasattr(client, "adjusted")
    assert 'is not a picker wheel or a slider; tap it instead' in llm.prompts[1]

    agent, client, llm = make_agent(tmp_path, [
        Decision("adjust", {"index": 0, "value": "10", "reason": "hour"}),
        Decision("finish", {"success": True, "summary": "set"}),
    ])
    client.tree = lambda bundle_id=None: {"type": "Application", "frame": client._frame(0, 0, 400, 800), "children": [
        {"type": "PickerWheel", "value": "23 heures", "frame": client._frame(150, 380, 60, 120)}]}
    agent.run("Set the hour")
    assert client.adjusted == (180, 440, "10")
    assert "is now \"10\"" in llm.prompts[1]


def test_crashes_during_the_run_are_recorded(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from ghosthand.diagnostics import Crash
    crash = Crash("com.apple.Preferences", "Preferences", datetime.now(timezone.utc), "EXC_BAD_ACCESS (SIGSEGV)",
                  ["UIKitCore  layout"], "/reports/Preferences.ips")
    seen = []
    monkeypatch.setattr("ghosthand.diagnostics.crashes",
                        lambda target, since, bundle_id=None, apps_only=False: seen.append(apps_only) or [crash])
    agent, _, _ = make_agent(tmp_path, [Decision("finish", {"success": False, "summary": "it closed"})])
    result = agent.run("Open General", run_id="crashy")
    assert result.crashes == [crash.describe()]
    assert json.loads((tmp_path / "crashy" / "run.json").read_text())["crashes"] == [crash.describe()]
    assert seen == [True]  # only apps: system services crash on their own


def home_after_tap(client):
    """The app gives way to the home screen once something is tapped (or Home is pressed)."""
    tree = client.tree

    def after(bundle_id=None):
        page = tree(bundle_id)
        if client.page == "general":
            page["bundleId"] = "com.apple.springboard"
        return page
    client.tree = after
    client.press = lambda button: setattr(client, "page", "general")


def test_an_app_that_crashes_is_reported_in_the_journal(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from ghosthand.diagnostics import Crash
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    crash = Crash("com.apple.Preferences", "Preferences", datetime.now(timezone.utc), "EXC_BAD_ACCESS (SIGSEGV)",
                  ["Preferences  GeneralController.load()"], "/reports/Preferences.ips")
    monkeypatch.setattr("ghosthand.diagnostics.crashes", lambda target, since, bundle_id=None, apps_only=False:
                        [crash] if bundle_id in (None, "com.apple.Preferences") else [])
    agent, client, llm = make_agent(tmp_path, [
        Decision("tap_element", {"index": 0, "reason": "open it"}),
        Decision("finish", {"success": False, "summary": "it crashed"}),
    ])
    home_after_tap(client)
    agent.run("Open General")
    assert ("Step 1: tap_element(index=0) -> ok ([0] Button \"Général\" @(200,125)) — then com.apple.Preferences "
            "CRASHED: EXC_BAD_ACCESS (SIGSEGV) in Preferences  GeneralController.load()") in llm.prompts[1]


def test_an_app_closing_without_a_report_and_home_pressed_on_purpose(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    monkeypatch.setattr("ghosthand.agent.CRASH_REPORT_WAIT", 0)
    agent, client, llm = make_agent(tmp_path, [
        Decision("tap_element", {"index": 0, "reason": "open it"}),
        Decision("finish", {"success": False, "summary": "gone"}),
    ])
    home_after_tap(client)
    agent.run("Open General")
    assert "— then com.apple.Preferences closed by itself (no crash report)" in llm.prompts[1]

    agent, client, llm = make_agent(tmp_path, [
        Decision("press_home", {"reason": "go home"}),
        Decision("finish", {"success": True, "summary": "home"}),
    ])
    home_after_tap(client)
    agent.run("Go home")
    assert "— then" not in llm.prompts[1]


def test_dismissing_spotlight_to_the_home_screen_is_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    looked = []
    monkeypatch.setattr("ghosthand.diagnostics.crashes",
                        lambda target, since, bundle_id=None, apps_only=False: looked.append(bundle_id) or [])
    agent, client, llm = make_agent(tmp_path, [
        Decision("tap_element", {"index": 0, "reason": "close the search"}),
        Decision("finish", {"success": True, "summary": "closed"}),
    ])
    tree = client.tree

    def spotlight_then_home(bundle_id=None):
        page = tree(bundle_id)
        page["bundleId"] = "com.apple.springboard" if client.taps else "com.apple.Spotlight"
        return page
    client.tree = spotlight_then_home
    agent.run("Close the search")
    assert "— then" not in llm.prompts[1]
    assert looked == [None]  # only the end-of-run check, no wait for a crash report


def test_a_tap_sequence_uses_where_elements_are_now(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    agent, client, _ = make_agent(tmp_path, [
        Decision("tap_sequence", {"steps": [{"index": 0, "label": ""}, {"index": -1, "label": "Wi-Fi"}],
                                  "reason": "open it"}),
        Decision("finish", {"success": True, "summary": "done"}),
    ])
    reads = []
    tree = client.tree

    def counted(bundle_id=None):
        reads.append(1)
        return tree(bundle_id)
    client.tree = counted
    agent.run("Open Wi-Fi")
    assert client.sequences[0][1] == {"label": "Wi-Fi"}
    assert len(reads) == 4  # observe, the sequence's fresh read, the check that the screen is still, observe


def test_a_crash_note_quotes_the_apps_last_errors_from_the_live_log(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from ghosthand.device_logs import LiveLine
    agent, _, _ = make_agent(tmp_path, [])
    monkeypatch.setattr("ghosthand.agent.CRASH_REPORT_WAIT", 0)
    monkeypatch.setattr("ghosthand.agent.list_apps", lambda target: {"com.example.app": {"CFBundleExecutable": "MyApp"}})

    class Log:
        def lines(self, since=None, matches=None):
            found = [LiveLine(datetime(2026, 12, 12, 12, 0), "MyApp", 7, "Fault", "", "database is locked"),
                     LiveLine(datetime(2026, 12, 12, 12, 0), "MyApp", 7, "Notice", "", "launched")]
            return [line for line in found if matches(line)]
    agent._logs = Log()
    note = agent._closed_note("com.example.app", datetime.now(timezone.utc))
    assert "closed by itself" in note and "Its last errors:" in note and "database is locked" in note
    assert "launched" not in note


def decision(tool, **args):
    return Decision(tool=tool, input={"reason": "test", **args}, text="", usage=Usage(), stop_reason="tool_use")


def test_double_tap_drag_pinch_and_replace_reach_the_device(tmp_path):
    finish = decision("finish", success=True, summary="done")
    steps = [
        decision("tap_element", index=0, double=True),
        decision("drag", from_index=0, to_index=-1, to_x=200, to_y=600),
        decision("pinch", index=-1, scale=2),
        decision("type_text", text="Lyon", press_enter=False, replace=True),
        finish,
    ]
    agent, client, llm = make_agent(tmp_path, steps)
    result = agent.run("Do it all")
    assert result.status == "success", result.summary
    assert client.taps == [(200, 125, "double")]
    assert client.dragged == (200, 125, 200, 600)
    assert client.pinched == (200, 400, 2.0)
    assert client.typed == ("Lyon", True)


def test_a_pinch_out_of_range_is_refused(tmp_path):
    steps = [decision("pinch", index=-1, scale=50), decision("finish", success=False, summary="stop")]
    agent, client, llm = make_agent(tmp_path, steps)
    agent.run("Zoom a lot")
    assert not hasattr(client, "pinched")
    assert "scale must be between 0.1 and 10" in llm.prompts[-1]


def test_wait_for_text_and_a_swipe_within_reach_the_device(tmp_path):
    steps = [
        decision("wait_for_text", text="general", gone=False, seconds=2),
        decision("swipe", direction="up", within=0),
        decision("finish", success=True, summary="done"),
    ]
    agent, client, llm = make_agent(tmp_path, steps)
    agent.run("Wait, then scroll")
    journal = llm.prompts[-1]
    assert '"general" showed after' in journal  # "Général" on screen, any case, accents aside
    assert "is not inside a list or a scrolling view" in journal  # a lone button: refused, nothing scrolled


def test_type_text_with_an_index_taps_the_field_then_types(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    monkeypatch.setattr("ghosthand.device.FOCUS_SECONDS", 0.3)
    agent, client, llm = make_agent(tmp_path, [
        Decision("type_text", {"text": "Bonjour", "index": 0, "reason": "fill it"}),
        Decision("finish", {"success": True, "summary": "done"}),
    ])
    typed, refusals = [], [1, 1]  # the runner refuses twice while the keyboard comes up

    def type_text(text, clear=False):
        if refusals:
            refusals.pop()
            raise RunnerError("no text field has keyboard focus; tap one first")
        typed.append(text)
    client.type_text = type_text
    agent.run("Fill the field")
    assert len(client.taps) == 1 and typed == ["Bonjour"]
    assert "ok (typed into [0]" in llm.prompts[1]


def test_a_field_that_does_not_take_focus_gets_nothing_typed(tmp_path, monkeypatch):
    monkeypatch.setattr("ghosthand.device.SETTLE_SECONDS", 0)
    monkeypatch.setattr("ghosthand.device.FOCUS_SECONDS", 0.2)
    agent, client, llm = make_agent(tmp_path, [
        Decision("type_text", {"text": "Bonjour", "index": 0, "reason": "fill it"}),
        Decision("finish", {"success": True, "summary": "done"}),
    ])
    typed = []

    def type_text(text, clear=False):
        raise RunnerError("no text field has keyboard focus; tap one first")
    client.type_text = type_text
    agent.run("Fill the field")
    assert typed == []
    assert "did not take keyboard focus; nothing was typed" in llm.prompts[1]
