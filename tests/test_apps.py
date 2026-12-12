import plistlib
import zipfile

import pytest

from ghosthand import apps
from ghosthand.apps import AppError, check_platform, read_bundle
from ghosthand.simctl import Simulator
from ghosthand.physical import PhysicalDevice


def _info(bundle_id="com.example.Notes", platforms=("iPhoneSimulator",), **extra):
    return {"CFBundleIdentifier": bundle_id, "CFBundleName": "Notes",
            "CFBundleSupportedPlatforms": list(platforms), **extra}


def _app(tmp_path, info, name="Notes.app"):
    app = tmp_path / name
    app.mkdir()
    (app / "Info.plist").write_bytes(plistlib.dumps(info, fmt=plistlib.FMT_BINARY))
    return app


def test_reads_an_app_folder(tmp_path):
    bundle = read_bundle(_app(tmp_path, _info(CFBundleDisplayName="My Notes")))
    assert (bundle.bundle_id, bundle.name, bundle.platforms) == ("com.example.Notes", "My Notes", ("iPhoneSimulator",))


def test_reads_an_ipa_and_skips_nested_plugins(tmp_path):
    ipa = tmp_path / "Notes.ipa"
    with zipfile.ZipFile(ipa, "w") as archive:
        archive.writestr("Payload/Notes.app/PlugIns/Share.appex/Info.plist", plistlib.dumps(_info("com.example.Share")))
        archive.writestr("Payload/Notes.app/Info.plist", plistlib.dumps(_info(platforms=("iPhoneOS",))))
    bundle = read_bundle(ipa)
    assert bundle.bundle_id == "com.example.Notes" and bundle.platforms == ("iPhoneOS",)


def test_refuses_what_is_not_an_app(tmp_path):
    (tmp_path / "notes.txt").write_text("hi")
    with pytest.raises(AppError, match="not an app"):
        read_bundle(tmp_path / "notes.txt")
    with pytest.raises(AppError, match="no app at"):
        read_bundle(tmp_path / "missing.app")
    empty = tmp_path / "empty.zip"
    zipfile.ZipFile(empty, "w").close()
    with pytest.raises(AppError, match="holds no .app"):
        read_bundle(empty)


def test_refuses_a_build_for_the_other_kind_of_device(tmp_path):
    sim_build = read_bundle(_app(tmp_path, _info()))
    check_platform(sim_build, "simulator")
    with pytest.raises(AppError, match="built for a simulator, not for an iPhone.*generic/platform=iOS'"):
        check_platform(sim_build, "device")


SIM = Simulator("SIM-1", "iPhone 17", "Booted", "iOS 27.2")
PHONE = PhysicalDevice("PHONE-1", "Test iPhone", "iOS 27.3", "connected", "wired", "enabled")


@pytest.mark.parametrize("bundle_id, message", [
    ("com.apple.mobilesafari", "part of iOS"),
    ("dev.ghosthand.abc.host", "Ghosthand's own runner"),
    ("com.example.Missing", "not installed"),
])
def test_never_removes_system_apps_the_runner_or_unknown_apps(monkeypatch, bundle_id, message):
    monkeypatch.setattr(apps, "list_apps", lambda target: {"com.example.Notes": {}})
    monkeypatch.setattr(apps.subprocess, "run", lambda *a, **k: pytest.fail("ran a command"))
    with pytest.raises(AppError, match=message):
        apps.uninstall(SIM, bundle_id)


def test_reset_is_refused_on_an_iphone_with_the_way_to_do_it(monkeypatch):
    monkeypatch.setattr(apps, "list_apps", lambda target: {"com.example.Notes": {"CFBundleDisplayName": "Notes"}})
    with pytest.raises(AppError, match="ghosthand uninstall com.example.Notes.*ghosthand install"):
        apps.reset(PHONE, "com.example.Notes")


def test_reset_keeps_the_build_when_the_reinstall_fails(tmp_path, monkeypatch):
    bundle = _app(tmp_path, _info())
    monkeypatch.setattr(apps, "list_apps", lambda target: {"com.example.Notes": {"CFBundleDisplayName": "Notes"}})
    monkeypatch.setattr(apps, "RESET_KEPT_DIR", tmp_path / "kept")

    class Done:
        def __init__(self, code=0, out=""):
            self.returncode, self.stdout, self.stderr = code, out, "install failed: no space"

    def run(command, **kwargs):
        if "get_app_container" in command:
            return Done(out=str(bundle) + "\n")
        return Done(1 if command[2] == "install" else 0)
    monkeypatch.setattr(apps.subprocess, "run", run)
    with pytest.raises(AppError, match="its build is kept at .*ghosthand install"):
        apps.reset(SIM, "com.example.Notes")
    kept = list((tmp_path / "kept").glob("com.example.Notes-*/Notes.app"))
    assert len(kept) == 1 and (kept[0] / "Info.plist").is_file()
