import pytest

from ghosthand import recording, settings
from ghosthand.physical import PhysicalDevice
from ghosthand.recording import RecordingError
from ghosthand.settings import SettingsError
from ghosthand.simctl import Simulator


def test_orientation_names():
    assert settings.orientation("landscape") == "landscapeLeft"
    assert settings.orientation("upside-down") == "portraitUpsideDown"
    assert settings.orientation("landscapeRight") == "landscapeRight"
    with pytest.raises(SettingsError, match="use portrait, landscape"):
        settings.orientation("sideways")


def test_coordinates_take_negative_values_and_refuse_impossible_ones():
    assert settings.coordinates("-33.8568, 151.2153") == (-33.8568, 151.2153)
    with pytest.raises(SettingsError, match="within ±90"):
        settings.coordinates("100,2")
    with pytest.raises(SettingsError, match="latitude,longitude"):
        settings.coordinates("Paris")


def test_clipboard_is_refused_on_an_iphone_with_the_alternative():
    settings.require_clipboard("simulator")
    with pytest.raises(SettingsError, match="app in front.*ghosthand type"):
        settings.require_clipboard("device")


def test_rotation_note_only_when_the_app_stayed_upright():
    wide, tall = {"width": 874, "height": 402}, {"width": 402, "height": 874}
    assert settings.rotation_note("landscapeLeft", wide) == ""
    assert settings.rotation_note("portrait", tall) == ""
    assert "did not turn" in settings.rotation_note("landscapeLeft", tall)


def test_recording_is_refused_on_an_iphone_and_needs_a_video_name(tmp_path, monkeypatch):
    monkeypatch.setattr(recording, "RECORDINGS_DIR", tmp_path)
    phone = PhysicalDevice("PHONE-1", "Test iPhone", "iOS 27.3", "connected", "wired", "enabled")
    with pytest.raises(RecordingError, match="simulators only"):
        recording.start(phone)
    sim = Simulator("SIM-1", "iPhone 17", "Booted", "iOS 27.2")
    with pytest.raises(RecordingError, match=".mp4 or .mov"):
        recording.start(sim, tmp_path / "out.gif")
    with pytest.raises(RecordingError, match="not being recorded"):
        recording.stop(sim)
