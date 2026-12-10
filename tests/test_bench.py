import json

import pytest

from ghosthand import bench
from ghosthand.agent import RunResult
from ghosthand.bench import BenchTask, Report, run_task


class FakeSim:
    """A device with one setting, standing in for simctl."""

    def __init__(self):
        self.appearance = "dark"
        self.terminated = []

    def terminate(self, bundle_id):
        self.terminated.append(bundle_id)


DARK = BenchTask(
    "dark", "Turn on dark mode ({token}).",
    prepare=lambda sim, _: setattr(sim, "appearance", "light"),
    check=lambda sim, _: None if sim.appearance == "dark" else f"appearance is {sim.appearance}",
    apps=("com.apple.Preferences",),
)


def agent(sim, status, turns_dark):
    """An agent that reports `status`, and switches to dark mode only if `turns_dark`."""
    def run(prompt, max_steps):
        run.prompt = prompt
        if turns_dark:
            sim.appearance = "dark"
        return RunResult(run_id="r", task=prompt, status=status, summary="done")
    return run


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(bench.time, "sleep", lambda seconds: None)


@pytest.fixture
def fake_sim():
    return FakeSim()


def test_the_device_decides_not_the_agent(fake_sim):
    homes = []
    run = agent(fake_sim, "success", turns_dark=False)
    result = run_task(DARK, fake_sim, run, lambda: homes.append(1), token="ab12")
    assert run.prompt == "Turn on dark mode (ab12)."
    assert fake_sim.terminated == ["com.apple.Preferences"] and homes == [1]
    assert not result.reached and result.false_success
    assert result.detail == "appearance is light"


def test_a_goal_reached_on_the_device_counts_even_if_the_agent_doubts(fake_sim):
    result = run_task(DARK, fake_sim, agent(fake_sim, "max_steps", turns_dark=True), lambda: None)
    assert result.reached and not result.false_success


def test_a_task_whose_goal_is_reached_before_the_start_is_refused(fake_sim):
    broken = BenchTask("broken", "x", prepare=lambda sim, _: None, check=lambda sim, _: None)
    with pytest.raises(RuntimeError, match="already reached before the agent starts"):
        run_task(broken, fake_sim, agent(fake_sim, "success", turns_dark=True), lambda: None)


def test_report_summary_and_file(fake_sim, tmp_path):
    report = Report("2026-12-10T23:00:00", "iPhone 17", "claude", "fast")
    report.results = [run_task(DARK, fake_sim, agent(fake_sim, "success", turns_dark=False), lambda: None),
                      run_task(DARK, fake_sim, agent(fake_sim, "success", turns_dark=True), lambda: None)]
    assert report.summary() == {"runs": 2, "reached": 1, "false_successes": 1, "runs_with_crashes": 0,
                                "median_steps": 0,
                                "median_seconds": 0.0, "input_tokens": 0, "output_tokens": 0}
    saved = json.loads(report.save(tmp_path).read_text())
    assert [r["false_success"] for r in saved["results"]] == [True, False]
    assert saved["summary"]["false_successes"] == 1


def test_task_ids_are_unique_and_selectable():
    ids = [task.id for task in bench.TASKS]
    assert len(ids) == len(set(ids))
    assert [t.id for t in bench.select(["dark-mode"])] == ["dark-mode"]
    with pytest.raises(KeyError, match="unknown task nope"):
        bench.select(["nope"])
