"""A benchmark of iOS tasks, scored by what actually happened on the simulator.

Each task puts the simulator in a known state, hands a prompt to the agent, then reads the device's real
state (simctl and the apps' databases) to decide whether the goal was reached. The agent's own verdict
is recorded but never trusted: a run where the agent reports success and the device disagrees is a
*false success*, the failure that matters most.
"""

import json
import secrets
from contextlib import closing
import sqlite3
import statistics
import subprocess
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import simctl
from .agent import RunResult
from .errors import GhosthandError
from .paths import STATE_DIR

BENCH_DIR = STATE_DIR / "bench"


class BenchError(GhosthandError):
    pass


class Sim:
    """Reads and sets a simulator's state directly, bypassing its screen."""

    def __init__(self, udid: str):
        self.udid = udid

    def simctl(self, *args: str) -> str:
        return simctl._run(*args).stdout.decode().strip()

    def ui(self, option: str, value: str | None = None) -> str:
        """`appearance` (light, dark), `content_size` (large, extra-large…) or `increase_contrast`
        (enabled, disabled)."""
        return self.simctl("ui", self.udid, option, *([value] if value else []))

    def terminate(self, bundle_id: str) -> None:
        subprocess.run(["xcrun", "simctl", "terminate", self.udid, bundle_id], capture_output=True)

    def data_dir(self, bundle_id: str | None = None) -> Path:
        """The simulator's data folder, or an app's data container in it."""
        if bundle_id:
            return Path(self.simctl("get_app_container", self.udid, bundle_id, "data"))
        return Path.home() / "Library/Developer/CoreSimulator/Devices" / self.udid / "data"

    def query(self, database: Path, sql: str, *params) -> list[tuple]:
        """Rows from an app's SQLite database, read-only: the app may be writing to it.

        A missing database is an error, not an empty answer: a check that cannot see the state must never
        report "not reached" as if it had looked."""
        if not database.exists():
            raise BenchError(f"no database at {database}; has iOS moved it?")
        # `with` on a connection only ends a transaction: `closing` closes it.
        with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as connection:
            return connection.execute(sql, params).fetchall()


@dataclass(frozen=True)
class BenchTask:
    id: str
    prompt: str  # may hold {token}, a value unique to the run, so old results never count
    prepare: Callable[[Sim, str], None]
    check: Callable[[Sim, str], str | None]  # None when the goal is reached, else what is wrong
    apps: tuple[str, ...] = ()  # quit before the task, so each starts from a fresh launch
    max_steps: int = 20


def _expect(actual: object, wanted: object, what: str) -> str | None:
    return None if actual == wanted else f"{what} is {actual!r}, expected {wanted!r}"


# --- tasks -----------------------------------------------------------------------------------------------

PHONE = 3  # ABMultiValue.property of phone numbers


def _contacts_db(sim: Sim) -> Path:
    return sim.data_dir() / "Library/AddressBook/AddressBook.sqlitedb"


def _contact_check(sim: Sim, token: str) -> str | None:
    rows = sim.query(_contacts_db(sim), "SELECT ROWID FROM ABPerson WHERE First = 'Ada' AND Last = ?",
                     f"Lovelace{token}")
    if not rows:
        return f"no contact named Ada Lovelace{token}"
    phones = sim.query(_contacts_db(sim), "SELECT value FROM ABMultiValue WHERE record_id = ? AND property = ?",
                       rows[0][0], PHONE)
    digits = ["".join(ch for ch in number if ch.isdigit()) for (number,) in phones]
    return None if "0601020304" in digits else f"the contact's phone numbers are {digits or 'none'}"


def _calendar_db(sim: Sim) -> Path:
    return sim.data_dir() / "Library/Calendar/Calendar.sqlitedb"


APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)  # Calendar stores seconds since this date


def _apple_time(seconds: float) -> datetime:
    return (APPLE_EPOCH + timedelta(seconds=seconds)).astimezone()


def _day_after_at_ten(moment: datetime) -> datetime:
    """10:00 local time on the day after `moment`, whatever the clocks do overnight."""
    day = (moment.astimezone() + timedelta(days=1)).date()
    return datetime(day.year, day.month, day.day, 10).astimezone()


def _event_check(sim: Sim, token: str) -> str | None:
    # "Tomorrow" is the day after the event was created, so a run that crosses midnight still counts.
    rows = sim.query(_calendar_db(sim), "SELECT start_date, creation_date FROM CalendarItem WHERE summary = ?",
                     f"Bench {token}")
    if not rows:
        return f'no calendar event titled "Bench {token}"'
    if any(abs((_apple_time(start) - _day_after_at_ten(_apple_time(created))).total_seconds()) < 60
           for start, created in rows):
        return None
    return ("the event starts at "
            + ", ".join(f"{_apple_time(start):%d/%m %H:%M} (created {_apple_time(created):%d/%m})"
                        for start, created in rows))


def _safari_history(sim: Sim) -> Path:
    return sim.data_dir() / "Library/Safari/History.db"  # the simulator's, not Safari's app container


def _visit_check(sim: Sim, token: str) -> str | None:
    if not _safari_history(sim).exists():
        return "Safari has no history yet"  # created on the first visit
    rows = sim.query(_safari_history(sim), "SELECT url FROM history_items WHERE url LIKE ?",
                     f"%example.com/?bench={token}%")
    return None if rows else "Safari's history has no visit to the page"


TASKS = [
    BenchTask(
        "dark-mode", "Turn on dark mode.",
        prepare=lambda sim, _: sim.ui("appearance", "light"),
        check=lambda sim, _: _expect(sim.ui("appearance"), "dark", "the appearance"),
        apps=("com.apple.Preferences",), max_steps=10,
    ),
    BenchTask(
        "text-size", "Make the text size as large as possible without turning on Larger Accessibility Sizes.",
        prepare=lambda sim, _: sim.ui("content_size", "large"),
        check=lambda sim, _: _expect(sim.ui("content_size"), "extra-extra-extra-large", "the text size"),
        apps=("com.apple.Preferences",), max_steps=15,
    ),
    BenchTask(
        "increase-contrast", "Turn on Increase Contrast.",
        prepare=lambda sim, _: sim.ui("increase_contrast", "disabled"),
        check=lambda sim, _: _expect(sim.ui("increase_contrast"), "enabled", "Increase Contrast"),
        apps=("com.apple.Preferences",), max_steps=15,
    ),
    BenchTask(
        "new-contact", "Create a contact named Ada Lovelace{token} with the mobile number 06 01 02 03 04.",
        prepare=lambda sim, token: None,
        check=_contact_check, apps=("com.apple.MobileAddressBook",),
    ),
    BenchTask(
        "calendar-event", 'Add an event titled "Bench {token}" to the calendar, tomorrow at 10:00.',
        prepare=lambda sim, token: None,
        check=_event_check, apps=("com.apple.mobilecal",),
    ),
    BenchTask(
        "safari-visit", "In Safari, open https://example.com/?bench={token}",
        prepare=lambda sim, token: None,
        check=_visit_check, apps=("com.apple.mobilesafari",), max_steps=10,
    ),
]


# --- running ---------------------------------------------------------------------------------------------

@dataclass
class TaskResult:
    task: str
    attempt: int
    reached: bool  # the device's verdict
    detail: str  # what the check found when the goal was not reached
    agent_status: str  # the agent's own verdict: success, failed, max_steps, error, cancelled
    agent_summary: str
    steps: int
    seconds: float
    input_tokens: int
    output_tokens: int
    trace_dir: str
    crashes: list[str] = field(default_factory=list)

    @property
    def false_success(self) -> bool:
        return self.agent_status == "success" and not self.reached


@dataclass
class Report:
    started: str
    device: str
    model: str
    mode: str
    results: list[TaskResult] = field(default_factory=list)

    def summary(self) -> dict:
        runs = self.results
        if not runs:
            return {"runs": 0}
        return {
            "runs": len(runs),
            "reached": sum(r.reached for r in runs),
            "false_successes": sum(r.false_success for r in runs),
            "runs_with_crashes": sum(bool(r.crashes) for r in runs),
            "median_steps": statistics.median(r.steps for r in runs),
            "median_seconds": round(statistics.median(r.seconds for r in runs), 1),
            "input_tokens": sum(r.input_tokens for r in runs),
            "output_tokens": sum(r.output_tokens for r in runs),
        }

    def save(self, directory: Path = BENCH_DIR) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.started.replace(':', '-')}.json"
        data = {**asdict(self), "summary": self.summary()}
        for result, raw in zip(self.results, data["results"]):
            raw["false_success"] = result.false_success
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        return path


def run_task(task: BenchTask, sim: Sim, run_agent: Callable[[str, int], RunResult], go_home: Callable[[], None],
             attempt: int = 1, token: str | None = None) -> TaskResult:
    """Prepare the device, let the agent work, then ask the device whether the goal was reached."""
    token = token or secrets.token_hex(2)
    for bundle_id in task.apps:
        sim.terminate(bundle_id)
    task.prepare(sim, token)
    go_home()
    if (problem := task.check(sim, token)) is None:
        raise BenchError(f"{task.id}: the goal is already reached before the agent starts; fix its prepare step")
    result = run_agent(task.prompt.format(token=token), task.max_steps)
    time.sleep(1)  # let the app write its changes to disk
    problem = task.check(sim, token)
    return TaskResult(
        task=task.id, attempt=attempt, reached=problem is None, detail=problem or "",
        agent_status=result.status, agent_summary=result.summary, steps=len(result.steps),
        seconds=result.seconds, input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens, trace_dir=result.trace_dir, crashes=result.crashes,
    )


def failed_run(task: BenchTask, attempt: int, error: BaseException) -> TaskResult:
    """The result of a run that could not finish: preparing, the agent or the check broke."""
    return TaskResult(task=task.id, attempt=attempt, reached=False, detail=f"error: {error}", agent_status="error",
                      agent_summary="", steps=0, seconds=0.0, input_tokens=0, output_tokens=0, trace_dir="")


def run_suite(report: Report, tasks: list[BenchTask], repeat: int, run_one: Callable[[BenchTask, int], TaskResult],
              on_result: Callable[[TaskResult], None] = lambda result: None,
              directory: Path = BENCH_DIR) -> Path:
    """Runs every task `repeat` times. The report is saved after each run, and a run that breaks is recorded
    as an error: runs already done (and paid for) are never lost to a later one."""
    path = report.save(directory)
    for task in tasks:
        for attempt in range(1, repeat + 1):
            try:
                result = run_one(task, attempt)
            except Exception as error:  # noqa: BLE001 — any failure of one run, recorded rather than fatal
                result = failed_run(task, attempt, error)
            report.results.append(result)
            path = report.save(directory)
            on_result(result)
    return path


def started_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def select(ids: list[str] | None) -> list[BenchTask]:
    if not ids:
        return list(TASKS)
    known = {task.id: task for task in TASKS}
    unknown = [task_id for task_id in ids if task_id not in known]
    if unknown:
        raise KeyError(f"unknown task {', '.join(unknown)}; known: {', '.join(known)}")
    return [known[task_id] for task_id in ids]
