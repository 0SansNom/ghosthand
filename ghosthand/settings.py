"""Device state that tests set up: orientation, simulated location, clipboard."""

from .errors import GhosthandError


class SettingsError(GhosthandError):
    pass


# Friendly names, plus UIDeviceOrientation's own. "landscape" is the device turned left (its top edge on the left).
ORIENTATIONS = {
    "portrait": "portrait",
    "landscape": "landscapeLeft",
    "landscape-left": "landscapeLeft",
    "landscape-right": "landscapeRight",
    "upside-down": "portraitUpsideDown",
    "landscapeLeft": "landscapeLeft",
    "landscapeRight": "landscapeRight",
    "portraitUpsideDown": "portraitUpsideDown",
}


def orientation(name: str) -> str:
    try:
        return ORIENTATIONS[name.strip()]
    except KeyError:
        raise SettingsError(f"unknown orientation {name!r}; use portrait, landscape, landscape-left, "
                            f"landscape-right or upside-down") from None


def coordinates(text: str) -> tuple[float, float]:
    """'48.8584,2.2945' (decimal degrees, latitude first), as in Maps and simctl."""
    try:
        latitude, longitude = (float(part) for part in text.replace(" ", "").split(","))
    except ValueError:
        raise SettingsError(f"{text!r}: give latitude,longitude in decimal degrees, e.g. 48.8584,2.2945") from None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise SettingsError(f"{text!r}: latitude must be within ±90 and longitude within ±180")
    return latitude, longitude


def require_clipboard(kind: str) -> None:
    """Checked on an iPhone 27.3: the runner neither reads nor writes the clipboard there. iOS lets only the app
    in front use it, and the runner runs behind. Simulators do not enforce this."""
    if kind == "device":
        raise SettingsError("an iPhone's clipboard is out of reach: iOS lets only the app in front use it, and "
                            "Ghosthand's runner runs behind it. To enter text, type it (`ghosthand type`, ios_type)")


def rotation_note(requested: str, screen: dict) -> str:
    """The device turns, but an app that only supports portrait (the Home Screen on most iPhones) stays upright."""
    wide = screen["width"] > screen["height"]
    if wide == requested.startswith("landscape"):
        return ""
    return " The app in front did not turn: it does not support this orientation."
