import pytest

from ghosthand.targeting import adjust_value, covered_error, element_at, moved, point_changed, relocate, sequence_steps
from ghosthand.tree import KEYBOARD, Element


def el(index, label, y, type_="Button", identifier="", height=40):
    return Element(index, type_, 0, y, 400, height, label=label, identifier=identifier)


def test_relocate_finds_the_same_element_even_after_it_moved():
    target = el(3, "General", y=400)
    fresh = [el(0, "Back", y=50), el(1, "General", y=250)]
    found = relocate(target, fresh)
    assert found is fresh[1] and moved(target, found)


def test_relocate_stays_put_and_prefers_the_closest_twin():
    target = el(2, "Edit", y=300)
    fresh = [el(0, "Edit", y=100), el(1, "Edit", y=302)]
    found = relocate(target, fresh)
    assert found is fresh[1] and not moved(target, found)


def test_relocate_reports_a_vanished_element():
    assert relocate(el(0, "Done", y=100), [el(0, "Cancel", y=100)]) is None


def test_unlabeled_elements_only_match_nearby():
    target = el(0, "", y=100, type_="Cell")
    assert relocate(target, [el(0, "", y=110, type_="Cell")]) is not None
    assert relocate(target, [el(0, "", y=600, type_="Cell")]) is None


def test_point_changed():
    general = el(0, "General", y=100)
    assert not point_changed(general, el(5, "General", y=100))
    assert point_changed(general, el(5, "Delete", y=100))
    assert point_changed(general, None)
    assert not point_changed(None, None)
    assert not point_changed(el(0, "", y=100, type_="Other"), None)


def test_element_at_picks_the_smallest_element_under_the_point():
    cell = Element(0, "Cell", 0, 100, 400, 60, label="Wi-Fi")
    switch = Element(1, "Switch", 330, 110, 50, 30, label="Wi-Fi")
    assert element_at([cell, switch], 350, 120) is switch
    assert element_at([cell, switch], 100, 120) is cell
    assert element_at([cell, switch], 100, 500) is None


def test_element_at_prefers_what_floats_on_top():
    back = Element(0, "Button", 20, 70, 44, 30, label="Back", covered_by="Picture in Picture")
    video = Element(1, "Other", 0, 40, 418, 235, label="Video", floating=True)
    assert element_at([back, video], 40, 80) is video


def test_covered_error():
    assert covered_error(el(0, "General", y=100)) is None
    back = Element(0, "Button", 20, 70, 44, 30, label="Back", covered_by="Picture in Picture")
    assert "is under a floating window (Picture in Picture" in covered_error(back)


def test_sequence_steps_turn_indexes_into_points_and_keep_labels():
    elements = [el(0, "Video", y=100, height=200)]
    assert sequence_steps([{"index": 0, "label": ""}, {"index": -1, "label": " Full screen "}], elements) == [
        {"x": 200, "y": 200}, {"label": "Full screen"}]


@pytest.mark.parametrize("steps, message", [
    ([], "the sequence is empty"),
    ([{"index": 3, "label": ""}], "step 1: no element [3]"),
    ([{"index": -1, "label": "Play"}, {"index": -1, "label": ""}], "step 2: give an index or a label"),
    ([{"index": 1, "label": ""}], "step 1: [1] Button \"Back\""),
])
def test_sequence_steps_reject_bad_steps(steps, message):
    elements = [el(0, "Video", y=300), Element(1, "Button", 20, 70, 44, 30, label="Back", covered_by="PiP")]
    with pytest.raises(ValueError, match=message.replace("[", "\\[").replace("]", "\\]")):
        sequence_steps(steps, elements)


def test_text_read_from_screen_is_tapped_where_it_was_read():
    target = Element(5, "Text", 300, 600, 100, 20, label="Plein écran", from_screen=True)
    assert relocate(target, []) is target


def test_covered_error_names_the_keyboard():
    under = Element(0, "Button", 16, 590, 370, 50, label="ajouter un numéro", covered_by=KEYBOARD)
    assert covered_error(under).startswith('[0] Button "ajouter un numéro" (covered by the keyboard) @(201,615) '
                                           "is under the keyboard; nothing was tapped")


def test_adjust_value_by_element_type():
    wheel = Element(0, "PickerWheel", 150, 380, 60, 120, value="23 heures")
    slider = Element(1, "Slider", 36, 680, 330, 30, value="50 %")
    assert adjust_value(wheel, "10") == "10"
    assert adjust_value(slider, "1") == 1.0 and adjust_value(slider, "0.25") == 0.25
    for bad in ("1.5", "max", "-0.1"):
        with pytest.raises(ValueError, match="from 0 \\(left\\) to 1 \\(right\\)"):
            adjust_value(slider, bad)
    with pytest.raises(ValueError, match="not a picker wheel or a slider"):
        adjust_value(Element(2, "Button", 0, 0, 10, 10, label="OK"), "1")


def test_a_sequence_finds_indexed_elements_again_on_the_current_screen():
    seen = [el(0, "Play", 100), el(1, "Menu", 200)]
    now = [el(0, "Banner", 100), el(1, "Play", 160), el(2, "Menu", 260)]  # a banner pushed both down
    reads = []

    def read_screen():
        reads.append(1)
        return now
    steps = sequence_steps([{"index": 0}, {"label": "Full screen"}, {"index": 1}], seen, read_screen)
    assert steps == [{"x": 200, "y": 180}, {"label": "Full screen"}, {"x": 200, "y": 280}]
    assert reads == [1]  # the screen is read once for the whole sequence


def test_a_sequence_refuses_an_element_that_is_gone_or_too_many_steps():
    with pytest.raises(ValueError, match='step 1: \\[0\\] Button "Play" .* is no longer on screen'):
        sequence_steps([{"index": 0}], [el(0, "Play", 100)], lambda: [el(0, "Other", 100)])
    with pytest.raises(ValueError, match="at most 6 steps, not 7"):
        sequence_steps([{"label": "x"}] * 7, [])


MINUTES = [f"{n} minute" if n < 2 else f"{n} minutes" for n in range(60)]


def test_a_wheel_row_is_found_in_any_language():
    from ghosthand.targeting import pick_row
    assert pick_row("7", MINUTES) == "7 minutes"
    assert pick_row("07", MINUTES) == "7 minutes"
    assert pick_row("1", MINUTES) == "1 minute"
    assert pick_row("7 MINUTES", MINUTES) == "7 minutes"  # the row itself, case aside
    assert pick_row("10", ["9 h", "10 h", "11 h"]) == "10 h"
    assert pick_row("dec", ["novembre", "décembre"]) == "décembre"
    assert pick_row("pm", ["AM", "PM"]) == "PM"
    assert pick_row("٧", MINUTES) == "7 minutes"  # digits of another script


def test_a_wheel_row_that_fits_nothing_or_several_is_refused_with_the_rows():
    from ghosthand.targeting import pick_row
    with pytest.raises(ValueError, match=r'no row "61"; its rows: 0 minute, 1 minute, .*59 minutes \(60 rows\)'):
        pick_row("61", MINUTES)
    with pytest.raises(ValueError, match='"ju" fits several rows: juin, juillet'):
        pick_row("ju", ["mai", "juin", "juillet"])


def test_the_client_retries_a_wheel_with_the_row_meant():
    from ghosthand.runner import RunnerClient, RunnerError
    client = RunnerClient("http://runner")
    sent = []

    def post(path, **body):
        sent.append(body["value"])
        if body["value"] in MINUTES:
            return {"ok": True, "value": body["value"]}
        return {"ok": False, "rows": MINUTES, "value": "32 minutes"}
    client._post = post
    assert client.adjust(10, 20, "7") == "7 minutes"
    assert sent == ["7", "7 minutes"]
    with pytest.raises(RunnerError, match='no row "75"'):
        client.adjust(10, 20, "75")


def test_a_wheel_row_with_a_comma_is_found_though_it_arrives_in_pieces():
    from ghosthand.runner import RunnerClient
    from ghosthand.targeting import row_candidates
    real = ["Today", "Sat, Dec 13", "Sun, Dec 14"]
    pieces = ", ".join(real).split(", ")  # what XCUITest's message gives the runner
    assert row_candidates("Dec 13", pieces)[:2] == ["Dec 13", "Sat, Dec 13"]
    client = RunnerClient("http://runner")
    sent = []

    def post(path, **body):
        sent.append(body["value"])
        if body["value"] in real:
            return {"ok": True, "value": body["value"]}
        return {"ok": False, "rows": pieces, "value": "Today"}
    client._post = post
    assert client.adjust(10, 20, "13") == "Sat, Dec 13"
    assert sent == ["13", "Dec 13", "Sat, Dec 13"]
