import pytest

from benchvision.layout import PITCH, UNO_PINS, make_workspace
from benchvision.state import BoardState, Lead


@pytest.fixture(params=["half", "full"])
def ws(request):
    return make_workspace(request.param)


def test_board_has_the_advertised_tie_points(ws):
    holes = ws.board.holes()
    expected = {"half": 400, "full": 830}[ws.board.name]
    assert len(holes) == expected


def test_holes_are_spaced_one_pitch_and_stay_on_the_board(ws):
    t = ws.terminals
    assert t["a2"].x - t["a1"].x == pytest.approx(PITCH)
    assert t["a1"].y - t["b1"].y == pytest.approx(PITCH)
    # A 0.3 inch DIP chip must straddle the centre channel.
    assert t["e1"].y - t["f1"].y == pytest.approx(3 * PITCH)
    bx, by = ws.board_xy
    for hole in ws.board.holes():
        assert bx < t[hole].x < bx + ws.board.width
        assert by < t[hole].y < by + ws.board.height


def test_strip_connectivity(ws):
    assert ws.net("a5") == ws.net("e5")
    assert ws.net("f5") == ws.net("j5")
    assert ws.net("e5") != ws.net("f5")
    assert ws.net("a5") != ws.net("a6")
    assert ws.net("T+:1") == ws.net("T+:20")
    assert ws.net("T+:1") != ws.net("T-:1")
    assert ws.net("uno:GND1") == ws.net("uno:GND3")


def test_uno_has_all_header_pins():
    assert len(UNO_PINS) == 32
    # The well known off-grid gap between D7 and D8.
    assert UNO_PINS["D7"][0] - UNO_PINS["D8"][0] == pytest.approx(0.160 * 25.4)


def test_markers_sit_outside_board_and_uno(ws):
    bx, by = ws.board_xy
    for _, _, y in ws.markers:
        assert y + ws.marker_size <= by or y >= by + ws.board.height


def wire(state, a, b, color="red", conf=0.9):
    return state.add("wire", color, [Lead(a, conf), Lead(b, conf)])


def test_nets_follow_wires_and_strips():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:5V", "B+:1")
    wire(state, "B+:7", "a10")
    state.add("resistor", "tan", [Lead("b10", 0.9), Lead("b15", 0.9)])
    nets = state.nets()
    assert ["B+:1", "B+:7", "a10", "b10", "uno:5V"] in nets
    assert ["b15"] in nets


def test_short_circuit_is_detected_through_a_chain():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:5V", "B+:1")
    assert state.short_circuits() == []
    wire(state, "uno:GND1", "B-:1")
    assert state.short_circuits() == []
    wire(state, "B+:3", "B-:3")
    assert state.short_circuits() == ["uno:5V is wired directly to ground"]


def test_a_resistor_between_power_and_ground_is_not_a_short():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:5V", "B+:1")
    wire(state, "uno:GND1", "B-:1")
    state.add("resistor", "tan", [Lead("B+:3", 0.9), Lead("B-:3", 0.9)])
    assert state.short_circuits() == []


def test_verify_accepts_any_hole_in_the_right_strip():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:D13", "c10", color="green")
    result = state.verify({"type": "wire", "between": ["a10", "uno:D13"], "color": "green"})
    assert result["status"] == "pass"


def test_verify_notes_a_different_wire_color_but_still_passes():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:D13", "a10", color="blue")
    result = state.verify({"type": "wire", "between": ["a10", "uno:D13"], "color": "green"})
    assert result["status"] == "pass"
    assert "blue" in result["reason"]


def test_verify_fails_one_row_off_and_says_where_it_is():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:D13", "a11")
    result = state.verify({"type": "wire", "between": ["a10", "uno:D13"]})
    assert result["status"] == "fail"
    assert "a11" in result["reason"]


def test_verify_fails_across_the_channel():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:D13", "f10")
    assert state.verify({"type": "wire", "between": ["e10", "uno:D13"]})["status"] == "fail"


def test_verify_reports_missing_part():
    state = BoardState(make_workspace("half"))
    result = state.verify({"type": "resistor", "between": ["a10", "a15"]})
    assert result["status"] == "fail"
    assert result["part"] is None


def test_verify_is_unsure_when_confidence_is_low():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:D13", "a10", conf=0.2)
    assert state.verify({"type": "wire", "between": ["a10", "uno:D13"]})["status"] == "unsure"
    wire(state, "uno:D12", "a20", conf=0.2)
    assert state.verify({"type": "wire", "between": ["a21", "uno:D12"]})["status"] == "unsure"


def test_verify_prefers_an_uncertain_reading_over_an_unrelated_confident_part():
    state = BoardState(make_workspace("half"))
    wire(state, "uno:D13", "b10", color="green", conf=0.9)
    # The wire just placed was read uncertainly, and one row off.
    wire(state, "b17", "uno:5V", color="black", conf=0.4)
    result = state.verify({"type": "wire", "between": ["b16", "uno:GND1"]})
    assert result["status"] == "unsure"
    assert "b17" in result["reason"]


def test_verify_is_unsure_when_the_part_type_differs():
    state = BoardState(make_workspace("half"))
    state.add("resistor", "tan", [Lead("a10", 0.9), Lead("a15", 0.9)])
    assert state.verify({"type": "wire", "between": ["a10", "a15"]})["status"] == "unsure"


def test_scan_output_is_plain_json():
    import json

    state = BoardState(make_workspace("half"))
    wire(state, "uno:5V", "B+:1")
    decoded = json.loads(json.dumps(state.to_json()))
    assert decoded["components"][0]["leads"][0]["at"] == "uno:5V"
