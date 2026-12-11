"""What stands between a person and a first task, checked in order and said in plain words.

`ghosthand start`, `ghosthand doctor` and the console's setup panel all read these checks. Each failing check
says what the person does (`fix`), or names what Ghosthand can do itself (`action`), so nothing is left to guess.
"""

import re
import subprocess
from dataclasses import asdict, dataclass

from . import credentials, physical, runner, simctl
from .errors import GhosthandError
from .targets import Target, TargetError, resolve_target

# What Ghosthand can do by itself, as the console's buttons and `ghosthand start` see it.
BOOT, START_RUNNER, SET_KEY = "boot", "start_runner", "set_key"


@dataclass
class Check:
    id: str
    title: str
    ok: bool
    detail: str = ""
    fix: str = ""  # what the person does, when Ghosthand cannot
    action: str = ""  # what Ghosthand can do: BOOT, START_RUNNER or SET_KEY
    required: bool = True  # the API key is only needed for the agent

    def to_dict(self) -> dict:
        return asdict(self)


def choose_target(selector: str | None = None) -> tuple[Target | None, str]:
    """The device to get ready, and why: the one named, else the booted simulator or the reachable iPhone,
    else a simulator to boot (an iPhone model, of the newest iOS)."""
    try:
        return resolve_target(selector), ""
    except TargetError as error:
        if selector:
            return None, str(error)
        if "several" in str(error):
            return None, f"{error} (ghosthand start --device NAME)"
    try:
        simulators = [s for s in simctl.list_simulators() if s.name.startswith("iPhone")]
    except GhosthandError as error:
        return None, str(error)
    if not simulators:
        return None, "no iPhone simulator is installed"
    newest = max(_version(s.runtime) for s in simulators)
    # The plain model reads best on a laptop screen: "iPhone 17" before "iPhone 17 Pro Max".
    pick = min((s for s in simulators if _version(s.runtime) == newest), key=lambda s: (len(s.name), s.name))
    return pick, "no simulator is running and no iPhone is connected"


def _version(runtime: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", runtime))


def check(target: Target | None, why: str = "") -> list[Check]:
    """The checks for `target`, in the order a person would deal with them. Later checks are left out while an
    earlier one blocks them (no device checks without Xcode)."""
    checks = [_xcode()]
    if not checks[-1].ok:
        return checks + [_key()]
    checks.append(_device(target, why))
    if target is not None and target.kind == "device":
        checks += _iphone(target)
    if all(c.ok for c in checks):
        checks.append(_runner(target))
    return checks + [_key()]


def ready(checks: list[Check]) -> bool:
    return all(c.ok for c in checks if c.required)


def _xcode() -> Check:
    version = subprocess.run(["xcodebuild", "-version"], capture_output=True, text=True)
    if version.returncode != 0:
        return Check("xcode", "Xcode", False, version.stderr.strip()[:200],
                     fix="Install Xcode from the App Store (it is large: allow an hour), then open it once.")
    name = version.stdout.splitlines()[0] if version.stdout else "Xcode"
    first_launch = subprocess.run(["xcodebuild", "-checkFirstLaunchStatus"], capture_output=True, text=True)
    if first_launch.returncode != 0:
        return Check("xcode", "Xcode", False, f"{name}, not finished installing",
                     fix="Open Xcode once and let it install its components, then come back.")
    return Check("xcode", "Xcode", True, name)


def _device(target: Target | None, why: str) -> Check:
    if target is None:
        return Check("device", "A device", False, why,
                     fix="Connect your iPhone with a cable, or install a simulator: "
                         "Xcode > Settings > Components > iOS.")
    kind = "iPhone" if target.kind == "device" else "Simulator"
    if target.booted:
        return Check("device", kind, True, f"{target.name}, {target.runtime}")
    if target.kind == "simulator":
        return Check("device", kind, False, f"{target.name} ({target.runtime}) is not running"
                     + (f": {why}" if why else ""), action=BOOT)
    return Check("device", kind, False, f"{target.name} is not connected",
                 fix="Connect the iPhone with a cable and unlock it. If it asks, tap Trust and enter your code.")


def _iphone(phone: physical.PhysicalDevice) -> list[Check]:
    checks = []
    if phone.developer_mode == "enabled":
        checks.append(Check("developer_mode", "Developer Mode", True, "on"))
    else:
        checks.append(Check("developer_mode", "Developer Mode", False, phone.developer_mode or "off",
                            fix="On the iPhone: Settings > Privacy & Security > Developer Mode, turn it on; the "
                                "iPhone restarts, then confirm Turn On. (The option appears once the iPhone has "
                                "been connected to this Mac with Xcode open.)"))
    team = physical.signing_team()
    checks.append(Check("signing", "Apple account in Xcode", team is not None, team or "none",
                        fix="" if team else "In Xcode: Settings > Accounts > + > Apple Account, and sign in. "
                                            "A free account works; its runner lasts 7 days, then is rebuilt."))
    return checks


def _runner(target: Target) -> Check:
    if runner.is_running(target.udid):
        return Check("runner", "Ghosthand on the device", True, "running")
    detail = "not started yet"
    if target.kind == "device":
        detail += ("; keep the iPhone unlocked: the first time, it installs an app and asks for Face ID "
                   "to allow automation")
    return Check("runner", "Ghosthand on the device", False, detail, action=START_RUNNER)


def _key() -> Check:
    source = credentials.key_source()
    if source:
        where = "in the Keychain" if source == "keychain" else "from the environment"
        return Check("key", "Anthropic API key", True, where, required=False)
    return Check("key", "Anthropic API key", False, "needed only for the agent (tasks in plain words)",
                 fix="Create a key at console.anthropic.com > API keys.", action=SET_KEY, required=False)


def device_dict(target: Target | None) -> dict | None:
    if target is None:
        return None
    return {"udid": target.udid, "name": target.name, "kind": target.kind, "runtime": target.runtime,
            "booted": target.booted}

