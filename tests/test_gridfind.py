"""Finding the board with no mat. Synthetic, so these guard the logic, not real-world accuracy."""

from dataclasses import replace

import cv2
import numpy as np
import pytest
from PIL import Image

from benchvision.builds import BUILDS, expected_parts
from benchvision.gridfind import BoardNotFound, GridRectifier, estimate_camera, find_board
from benchvision.layout import BOARD_TOP, BOARDS, PITCH, UNO_PINS, PlacedPart, make_workspace
from benchvision.session import photo_hfov
from benchvision.synth import UNO_TOP, SyntheticBench, overhead_camera, true_terminal_image_points
from benchvision.vision import BenchVision


def errors_by_group(rectifier, ws, camera, homography):
    """Distance from each terminal's true image position to where the system has it, in pitches."""
    truth = true_terminal_image_points(ws, camera)
    out = {"board": [], "rail": [], "uno": []}
    for tid, point in rectifier.terminal_positions().items():
        mapped = homography @ np.array([*truth[tid], 1.0])
        error = np.linalg.norm(mapped[:2] / mapped[2] - point) / (PITCH * rectifier.px_per_mm)
        out[ws.terminals[tid].group].append(error)
    return out


SETUPS = {
    "straight down": {},
    "rotated 25": dict(camera=dict(tilt_deg=(0, 0, 25))),
    "rotated -40, Uno partly out of frame": dict(camera=dict(tilt_deg=(0, 0, -40))),
    "upright": dict(camera=dict(tilt_deg=(0, 0, 90), margin=1.8)),
    "board backwards": dict(camera=dict(tilt_deg=(0, 0, 180))),
    "tilted, Uno partly out of frame": dict(camera=dict(tilt_deg=(8, -5, 3), offset=(12, -8))),
    "strongly tilted": dict(camera=dict(tilt_deg=(15, 5, 10), offset=(0, -30), margin=1.25)),
    "small in frame": dict(camera=dict(margin=3.2)),
    "narrow lens": dict(camera=dict(hfov_deg=35)),
    "4K": dict(camera=dict(width=3840, height=2160)),
    "cluttered desk": dict(bench=dict(clutter=150)),
    "white desk": dict(bench=dict(desk=(235, 238, 240))),
    "dark desk": dict(bench=dict(desk=(30, 30, 32))),
    "full-size board": dict(board="full"),
    "full-size, cluttered, tilted": dict(board="full", bench=dict(clutter=150), camera=dict(tilt_deg=(6, 3, -12), margin=1.2)),
}


@pytest.mark.parametrize("setup", SETUPS.values(), ids=SETUPS.keys())
def test_every_hole_and_pin_is_found_with_no_mat(setup):
    board = setup.get("board", "half")
    ws = make_workspace(board)
    bench = SyntheticBench(ws, seed=1, show_mat=False, **setup.get("bench", {}))
    camera = overhead_camera(ws, **{"hfov_deg": 65, **setup.get("camera", {})})
    rectifier = GridRectifier()
    calibration = rectifier.calibrate(bench.render([], camera))

    assert rectifier.ws.board.name == board
    assert calibration.orientation_confident
    errors = errors_by_group(rectifier, ws, camera, rectifier._homography)
    assert max(errors["board"]) < 0.1
    assert max(errors["rail"]) < 0.1
    assert errors["uno"], "the Uno should be found"
    assert max(errors["uno"]) < 0.3


def test_a_uno_partly_out_of_frame_only_offers_the_pins_it_can_see():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=1, show_mat=False)
    camera = overhead_camera(ws, hfov_deg=65, tilt_deg=(8, -5, 3), offset=(12, -8))
    rectifier = GridRectifier()
    calibration = rectifier.calibrate(bench.render([], camera))
    pins = [t for t in rectifier.terminal_positions() if t.startswith("uno:")]
    assert 0 < len(pins) < len(UNO_PINS)
    assert any("out of frame" in warning for warning in calibration.warnings)


@pytest.mark.parametrize("angle", [90, 180, -90, 30])
def test_a_turned_uno_is_found_anywhere(angle):
    nominal = make_workspace("half")
    # Stand the Uno clear of the board, turned about its own corner.
    corner = {90: (75.0, 0.0), 180: (70.0, 80.0), -90: (10.0, 72.0), 30: (20.0, 10.0)}[angle]
    ws = replace(nominal, uno_xy=corner)
    bench = SyntheticBench(ws, seed=1, show_mat=False, uno_angle_deg=angle)
    camera = overhead_camera(ws, hfov_deg=65, margin=1.5)
    rectifier = GridRectifier()
    rectifier.calibrate(bench.render([], camera))
    assert rectifier.uno_found

    c, n = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    positions = rectifier.terminal_positions()
    worst = 0.0
    for name, (x, y, _) in UNO_PINS.items():
        tid = f"uno:{name}"
        if tid not in positions:
            continue
        real = np.array([corner[0] + c * x - n * y, corner[1] + n * x + c * y, UNO_TOP])
        mapped = rectifier._homography @ np.array([*camera.project(real)[0], 1.0])
        worst = max(worst, np.linalg.norm(mapped[:2] / mapped[2] - positions[tid]))
    assert worst / (PITCH * rectifier.px_per_mm) < 0.3


def test_a_black_uno_on_a_black_desk_is_found():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=1, show_mat=False, desk=(32, 34, 38), uno_pcb=(30, 30, 33))
    camera = overhead_camera(ws, hfov_deg=65)
    rectifier = GridRectifier()
    rectifier.calibrate(bench.render([], camera))
    errors = errors_by_group(rectifier, ws, camera, rectifier._homography)
    assert rectifier.uno_found
    assert max(errors["uno"]) < 0.3


def test_rail_polarity_is_read_from_the_stripes():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=1, show_mat=False)
    # Swap the bottom pair's stripe colours: + on the outer row, as on some boards.
    s = 12.0
    holes = ws.board.holes()
    for name, color in (("B+:1", (190, 90, 40)), ("B-:1", (50, 50, 190))):
        y = holes[name][1]
        offset = -1.8 if name.startswith("B+") else 1.8
        row = round((y + offset) * s)
        bench.board[row - 2 : row + 3, round(2 * s) : round((ws.board.width - 2) * s)] = (226, 232, 234)
    for y_mm, color in ((holes["B+:1"][1] - 1.8, (190, 90, 40)), (holes["B-:1"][1] + 1.8, (50, 50, 190))):
        row = round(y_mm * s)
        cv2.line(bench.board, (round(2 * s), row), (round((ws.board.width - 2) * s), row), color, 2, cv2.LINE_AA)
    camera = overhead_camera(ws, hfov_deg=50)
    rectifier = GridRectifier()
    calibration = rectifier.calibrate(bench.render([], camera))
    assert rectifier.ws.board.top_rail == ("-", "+")
    assert rectifier.ws.board.bottom_rail == ("-", "+")
    assert not any("stripes" in warning for warning in calibration.warnings)


def test_a_uno_nudged_between_steps_is_followed_without_inventing_parts():
    ws = make_workspace("half")
    camera = overhead_camera(ws, hfov_deg=65)
    vision = BenchVision(hfov_deg=65)
    vision.calibrate(SyntheticBench(ws, seed=3, show_mat=False).render([], camera))
    # Plugging in a wire pushed the Uno 3 mm sideways and 2 mm down.
    nudged = replace(ws, uno_xy=(ws.uno_xy[0] - 3.0, ws.uno_xy[1] + 2.0))
    wire = PlacedPart("wire", ("uno:D13", "b10"), "green")
    observation = vision.observe(SyntheticBench(nudged, seed=3, show_mat=False).render([wire], camera))
    assert len(observation.added) == 1
    assert vision.verify({"type": "wire", "between": ["uno:D13", "b10"]})["status"] != "fail"


def test_no_uno_is_reported_and_its_pins_are_left_out():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=1, show_mat=False)
    bench.uno[:] = bench.desk
    camera = overhead_camera(ws, hfov_deg=65)
    rectifier = GridRectifier()
    calibration = rectifier.calibrate(bench.render([], camera))
    assert not rectifier.uno_found
    assert any("Uno" in warning for warning in calibration.warnings)
    assert not any(t.startswith("uno:") for t in rectifier.terminal_positions())


def test_a_picture_with_no_board_says_so():
    with pytest.raises(BoardNotFound):
        find_board(np.full((720, 1280), 180, np.uint8))
    noise = np.random.default_rng(0).integers(0, 255, (720, 1280), np.uint8)
    with pytest.raises(BoardNotFound):
        find_board(noise)


def test_a_board_mostly_out_of_frame_is_not_guessed_at():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=1, show_mat=False)
    camera = overhead_camera(ws, hfov_deg=65, margin=0.6, offset=(70, 0))
    with pytest.raises(BoardNotFound):
        find_board(cv2.cvtColor(bench.render([], camera), cv2.COLOR_BGR2GRAY))


@pytest.mark.parametrize("gap,first_row", [(3.0, 2), (2.0, 3), (2.5, 2.5), (4.0, 1)])
def test_rail_positions_are_measured_rather_than_assumed(gap, first_row):
    spec = replace(BOARDS["half"], rail_gap=gap, rail_first_row=first_row)
    ws = replace(make_workspace("half"), board=spec)
    bench = SyntheticBench(ws, seed=1, show_mat=False)
    camera = overhead_camera(ws, hfov_deg=50)
    fit = find_board(cv2.cvtColor(bench.render([], camera), cv2.COLOR_BGR2GRAY))
    assert fit.rails_measured
    assert fit.spec.rail_gap == pytest.approx(gap)
    assert fit.spec.rail_first_row == pytest.approx(first_row)


def test_a_board_with_no_printed_numbers_warns_about_row_one():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=1, show_mat=False)
    s = 12.0
    for column, low, high in (("j", -3.8, -1.0), ("a", 1.0, 3.8)):
        y = ws.board.hole_xy(column, 1)[1]
        bench.board[int((y + low) * s) : int((y + high) * s), :] = (226, 232, 234)
    camera = overhead_camera(ws, hfov_deg=50)
    calibration = GridRectifier().calibrate(bench.render([], camera))
    assert not calibration.orientation_confident
    assert any("row 1" in warning for warning in calibration.warnings)


@pytest.mark.parametrize(
    "setup",
    [
        dict(hfov_deg=65),
        dict(hfov_deg=35),
        dict(hfov_deg=65, tilt_deg=(6, -4, 10), offset=(15, -10)),
    ],
)
def test_camera_position_is_recovered_when_the_lens_is_known(setup):
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=1, show_mat=False)
    camera = overhead_camera(ws, **setup)
    gray = cv2.cvtColor(bench.render([], camera), cv2.COLOR_BGR2GRAY)
    fit = find_board(gray)
    height, below = estimate_camera(fit.homography, (camera.width, camera.height), setup["hfov_deg"])
    assert height == pytest.approx(camera.position[2] - BOARD_TOP, rel=0.03)
    true_below = camera.position[:2] - np.array(ws.board_xy)
    assert np.linalg.norm(below - true_below) < 3.0


@pytest.mark.parametrize(
    "move",
    [
        dict(offset=(1.5, -1), margin=1.06),
        dict(offset=(-8, 6), margin=1.1, tilt_deg=(1, -1, 1)),
        dict(offset=(25, -15), margin=1.3, tilt_deg=(4, -3, 12)),
        dict(offset=(-10, 10), margin=1.5, tilt_deg=(-5, 5, -30)),
    ],
)
def test_tracking_follows_a_moved_camera_with_parts_on_the_board(move):
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=4, show_mat=False)
    camera = overhead_camera(ws, hfov_deg=65)
    rectifier = GridRectifier()
    rectifier.calibrate(bench.render([], camera))
    parts = BUILDS["blink"][:3]
    moved = overhead_camera(ws, hfov_deg=65, **move)
    aligned = rectifier.align(bench.render(parts, moved))
    assert aligned.tracking_ok
    errors = errors_by_group(rectifier, ws, moved, aligned.homography)
    assert max(errors["board"]) < 0.15


def test_full_build_with_no_mat_never_rejects_a_correct_step():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=3, show_mat=False)
    camera = overhead_camera(ws, hfov_deg=65)
    vision = BenchVision(hfov_deg=65)
    vision.calibrate(bench.render([], camera))
    parts = BUILDS["blink"]
    statuses = []
    for step, expected in enumerate(expected_parts("blink")):
        vision.observe(bench.render(parts[: step + 1], camera))
        statuses.append(vision.verify(expected)["status"])
    assert "fail" not in statuses
    assert statuses.count("pass") >= 2


def test_one_row_off_does_not_pass_with_no_mat():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=3, show_mat=False)
    camera = overhead_camera(ws, hfov_deg=65)
    vision = BenchVision(hfov_deg=65)
    vision.calibrate(bench.render([], camera))
    vision.observe(bench.render([PlacedPart("wire", ("a5", "a26"), "blue")], camera))
    assert vision.verify({"type": "wire", "between": ["a5", "a25"]})["status"] != "pass"


def test_lens_angle_is_read_from_a_phone_photo(tmp_path):
    path = tmp_path / "phone.jpg"
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0xA405] = 26  # a typical phone main camera
    Image.new("RGB", (64, 48)).save(path, exif=exif)
    assert photo_hfov(path) == pytest.approx(69.4, abs=0.2)

    plain = tmp_path / "plain.jpg"
    Image.new("RGB", (64, 48)).save(plain)
    assert photo_hfov(plain) is None
