"""Install, remove and reset apps: what a developer does between two test runs.

Simulators go through `simctl`, iPhones through `devicectl`. Both take a `.app` folder, so
archives (`.ipa`, `.zip`) are unpacked first; the bundle is read before anything is sent, so a
simulator build meant for an iPhone (or the reverse) fails with a clear message instead of a
cryptic one from the install service.
"""

import plistlib
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .errors import GhosthandError
from .paths import STATE_DIR
from .targets import Target, list_apps


class AppError(GhosthandError):
    pass


@dataclass(frozen=True)
class AppBundle:
    bundle_id: str
    name: str
    platforms: tuple[str, ...]  # CFBundleSupportedPlatforms: "iPhoneSimulator", "iPhoneOS"


RESET_KEPT_DIR = STATE_DIR / "reset-kept"
PLATFORM = {"simulator": "iPhoneSimulator", "device": "iPhoneOS"}
PLACE = {"simulator": "a simulator", "device": "an iPhone"}


def _bundle_from_info(info: dict) -> AppBundle:
    bundle_id = info.get("CFBundleIdentifier")
    if not bundle_id:
        raise AppError("the app's Info.plist has no CFBundleIdentifier")
    name = info.get("CFBundleDisplayName") or info.get("CFBundleName") or bundle_id
    return AppBundle(bundle_id, name, tuple(info.get("CFBundleSupportedPlatforms", ())))


def _app_info_name(names: list[str]) -> str | None:
    """The top-level app's Info.plist in an archive: `Payload/X.app/Info.plist` in an .ipa,
    `X.app/Info.plist` in a zip. Plug-ins and frameworks sit deeper and are skipped."""
    candidates = [n for n in names if n.endswith(".app/Info.plist") and n.count(".app/") == 1]
    return min(candidates, key=len) if candidates else None


def read_bundle(path: str | Path) -> AppBundle:
    path = Path(path).expanduser()
    if not path.exists():
        raise AppError(f"no app at {path}")
    if path.is_dir():
        if path.suffix != ".app" or not (path / "Info.plist").is_file():
            raise AppError(f"{path} is not an app: give a .app folder, an .ipa or a .zip of a .app")
        with open(path / "Info.plist", "rb") as handle:
            return _bundle_from_info(plistlib.load(handle))
    if path.suffix.lower() not in (".ipa", ".zip"):
        raise AppError(f"{path.name} is not an app: give a .app folder, an .ipa or a .zip of a .app")
    try:
        with zipfile.ZipFile(path) as archive:
            info_name = _app_info_name(archive.namelist())
            if info_name is None:
                raise AppError(f"{path.name} holds no .app")
            return _bundle_from_info(plistlib.loads(archive.read(info_name)))
    except zipfile.BadZipFile as error:
        raise AppError(f"{path.name} is not a readable archive") from error


def check_platform(bundle: AppBundle, kind: str) -> None:
    """Refuse a build made for the other kind of device. Simulator builds run on the Mac's
    processor and are unsigned; iPhone builds are signed for real devices."""
    wanted = PLATFORM[kind]
    if not bundle.platforms or wanted in bundle.platforms:
        return
    built_for = "simulator" if "iPhoneSimulator" in bundle.platforms else "device"
    destination = "generic/platform=iOS Simulator" if kind == "simulator" else "generic/platform=iOS"
    raise AppError(f"{bundle.name} was built for {PLACE[built_for]}, not for {PLACE[kind]}; "
                   f"build it with -destination '{destination}'")


@contextmanager
def _unpacked(path: Path) -> Iterator[Path]:
    """The .app folder itself, or one unpacked from an archive into a temporary folder."""
    if path.is_dir():
        yield path
        return
    with tempfile.TemporaryDirectory(prefix="ghosthand-app-") as tmp:
        with zipfile.ZipFile(path) as archive:
            info_name = _app_info_name(archive.namelist())
            archive.extractall(tmp)  # zipfile drops ".." and absolute paths from member names
        yield Path(tmp) / Path(info_name).parent


def _run(command: list[str], what: str) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise AppError(f"{what} failed: {detail[-1] if detail else f'exit status {result.returncode}'}")


def _is_runner(bundle_id: str) -> bool:
    return bundle_id.startswith("dev.ghosthand.")


def install(target: Target, path: str | Path) -> AppBundle:
    """Install (or update) an app. Returns what was installed."""
    path = Path(path).expanduser()
    bundle = read_bundle(path)
    check_platform(bundle, target.kind)
    with _unpacked(path) as app:
        if target.kind == "simulator":
            _run(["xcrun", "simctl", "install", target.udid, str(app)], f"installing {bundle.name}")
        else:
            _run(["xcrun", "devicectl", "device", "install", "app", "--device", target.udid, str(app)],
                 f"installing {bundle.name}")
    return bundle


def _removable(target: Target, bundle_id: str) -> str:
    """The app's display name, after checking that it is one we may remove or reset."""
    if bundle_id.startswith("com.apple."):
        raise AppError(f"{bundle_id} is part of iOS; Ghosthand does not remove or reset system apps")
    if _is_runner(bundle_id):
        raise AppError(f"{bundle_id} is Ghosthand's own runner; use `ghosthand runner stop` instead")
    installed = list_apps(target)
    if bundle_id not in installed:
        raise AppError(f"{bundle_id} is not installed on {target.name}; see `ghosthand apps`")
    info = installed[bundle_id]
    return info.get("CFBundleDisplayName") or info.get("CFBundleName") or bundle_id


def uninstall(target: Target, bundle_id: str) -> str:
    """Remove an app and its data. Returns its name."""
    name = _removable(target, bundle_id)
    if target.kind == "simulator":
        _run(["xcrun", "simctl", "uninstall", target.udid, bundle_id], f"removing {name}")
    else:
        _run(["xcrun", "devicectl", "device", "uninstall", "app", "--device", target.udid, bundle_id],
             f"removing {name}")
    return name


def reset(target: Target, bundle_id: str) -> str:
    """Start an app from scratch: same build, no data, permissions asked again.

    Done by reinstalling the bundle already on the simulator, which also clears its app group
    containers and privacy answers; deleting files inside the data container would leave those.
    An iPhone cannot hand its app bundles back, so there it takes `uninstall` then `install`."""
    name = _removable(target, bundle_id)
    if target.kind != "simulator":
        raise AppError(f"an iPhone cannot reset an app in place; remove {name} with `ghosthand uninstall "
                       f"{bundle_id}`, then install your build again with `ghosthand install <path>`")
    container = subprocess.run(["xcrun", "simctl", "get_app_container", target.udid, bundle_id, "app"],
                               capture_output=True, text=True)
    if container.returncode != 0:
        raise AppError(f"could not find {name}'s bundle on {target.name}")
    with tempfile.TemporaryDirectory(prefix="ghosthand-reset-") as tmp:
        copy = Path(tmp) / Path(container.stdout.strip()).name
        shutil.copytree(container.stdout.strip(), copy, symlinks=True)
        subprocess.run(["xcrun", "simctl", "terminate", target.udid, bundle_id], capture_output=True)
        _run(["xcrun", "simctl", "uninstall", target.udid, bundle_id], f"removing {name}")
        try:
            _run(["xcrun", "simctl", "install", target.udid, str(copy)], f"reinstalling {name}")
        except AppError as error:
            # The app is gone from the simulator: keep its only copy where the person can install it again.
            kept = RESET_KEPT_DIR / f"{bundle_id}-{time.strftime('%Y%m%d-%H%M%S')}" / copy.name
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(copy), kept)
            raise AppError(f"{error}. {name} was removed; its build is kept at {kept}: "
                           f"`ghosthand install {kept}` puts it back") from error
    return name
