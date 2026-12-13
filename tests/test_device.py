import pytest

from ghosthand.device import Device, DeviceError
from ghosthand.simctl import Simulator
from ghosthand.tree import Element, scroll_area


def frame(x, y, w, h):
    return {"x": x, "y": y, "width": w, "height": h}


# A page that scrolls, with a sheet over its lower half holding its own list.
PAGE = {"type": "Application", "frame": frame(0, 0, 400, 800), "children": [
    {"type": "ScrollView", "frame": frame(0, -200, 400, 2000), "children": [
        {"type": "Button", "label": "Behind", "frame": frame(0, 100, 400, 40)}]},
    {"type": "Other", "label": "Sheet", "frame": frame(0, 400, 400, 400), "children": [
        {"type": "Table", "frame": frame(0, 450, 400, 350), "children": [
            {"type": "Cell", "label": "Row", "frame": frame(0, 460, 400, 44)}]}]},
]}


class FakeClient:
    def __init__(self, shown=(), on_screen=()):
        self.swipes, self.reads = [], 0
        self.shown, self.on_screen = list(shown), list(on_screen)  # one entry per read: labels, OCR text

    def screen(self):
        return {"width": 400, "height": 800}

    def tree(self, bundle_id=None):
        if not self.shown:
            return PAGE
        labels = self.shown[min(self.reads, len(self.shown) - 1)]
        self.reads += 1
        return {"type": "Application", "frame": frame(0, 0, 400, 800), "children": [
            {"type": "StaticText", "label": label, "frame": frame(0, 100 + 50 * i, 400, 40)}
            for i, label in enumerate(labels)]}

    def text(self, accurate=True):
        return [{"text": t, "confidence": 1, "frame": frame(0, 0, 10, 10)} for t in self.on_screen]

    def swipe(self, *points, **kwargs):
        self.swipes.append(tuple(round(p) for p in points))


def device(client):
    return Device(Simulator("U", "iPhone", "Booted", "iOS 27.1"), client)


def test_the_smallest_scrolling_view_around_a_point_is_found_and_kept_on_screen():
    assert scroll_area(PAGE, 200, 480, 400, 800) == frame(0, 450, 400, 350)  # the sheet's list
    assert scroll_area(PAGE, 200, 120, 400, 800) == frame(0, 0, 400, 800)  # the page, cut to the screen
    assert scroll_area({"type": "Button", "frame": frame(0, 0, 9, 9)}, 1, 1, 400, 800) is None


def test_a_swipe_within_an_element_scrolls_its_list_not_the_page():
    client = FakeClient()
    row = Element(0, "Cell", 0, 460, 400, 44, label="Row")
    device(client).swipe_direction("up", within=row)
    (x1, y1, x2, y2), = client.swipes
    assert 450 <= min(y1, y2) and max(y1, y2) <= 800  # inside the sheet's list
    assert y2 < y1  # the finger goes up
    device(client).swipe_direction("up")
    assert client.swipes[1] == (200, 520, 200, 280)  # the screen center, as before


def test_a_swipe_within_something_that_does_not_scroll_is_refused():
    client = FakeClient(shown=[["Alone"]])
    alone = Element(0, "StaticText", 0, 100, 400, 40, label="Alone")
    with pytest.raises(DeviceError, match="not inside a list"):
        device(client).swipe_direction("up", within=alone)
    assert client.swipes == []


def test_waiting_for_a_text_returns_once_it_shows():
    client = FakeClient(shown=[["Loading"], ["Loading"], ["Téléchargé"]])
    assert device(client).wait_for_text("telecharge", timeout=5, interval=0.01) >= 0  # any case, no accents
    assert client.reads == 3


def test_waiting_for_a_text_to_leave():
    client = FakeClient(shown=[["Loading…"], ["Done"]])
    device(client).wait_for_text("loading", gone=True, timeout=5, interval=0.01)
    assert client.reads == 2


def test_text_drawn_outside_the_tree_counts():
    client = FakeClient(shown=[["Nothing"]], on_screen=["Welcome back"])
    device(client).wait_for_text("welcome", timeout=1, interval=0.01)


def test_a_text_that_never_shows_times_out():
    client = FakeClient(shown=[["Loading"]])
    with pytest.raises(DeviceError, match='"Done" did not show after 0.5 s'):
        device(client).wait_for_text("Done", timeout=0.5, interval=0.05)


def test_settle_returns_once_two_reads_agree():
    client = FakeClient(shown=[["Loading"], ["Page"], ["Page"], ["Other"]])
    waited = device(client).settle(max_seconds=5)
    assert client.reads == 3 and waited < 1  # moving, then still twice


def test_settle_gives_up_on_a_screen_that_never_stops():
    client = FakeClient()
    count = iter(range(10**9))
    client.tree = lambda bundle_id=None: {"type": "Application", "frame": frame(0, 0, 400, 800), "children": [
        {"type": "StaticText", "label": f"frame {next(count)}", "frame": frame(0, 100, 400, 40)}]}  # a video
    assert 0.2 <= device(client).settle(max_seconds=0.2) < 1
