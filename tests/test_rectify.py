import numpy as np
import pytest

from benchvision.layout import PITCH, make_workspace
from benchvision.rectify import MarkersNotFound, Rectifier
from benchvision.synth import SyntheticBench, overhead_camera, true_terminal_image_points


def grid_errors_in_pitches(rectifier, camera, homography):
    """How far each hole and pin lands from where the system thinks it is."""
    truth = true_terminal_image_points(rectifier.ws, camera)
    positions = rectifier.terminal_positions()
    errors = {}
    for tid, point in truth.items():
        mapped = homography @ np.array([point[0], point[1], 1.0])
        mapped = mapped[:2] / mapped[2]
        errors[tid] = np.linalg.norm(mapped - positions[tid]) / (PITCH * rectifier.px_per_mm)
    return errors


CAMERAS = {
    "webcam straight down": dict(hfov_deg=65),
    "narrow lens": dict(hfov_deg=40),
    "offset and tilted": dict(hfov_deg=65, tilt_deg=(3, -2, 1), offset=(12, -8)),
    "4K phone": dict(hfov_deg=70, width=3840, height=2160),
}


@pytest.mark.parametrize("board", ["half", "full"])
@pytest.mark.parametrize("setup", CAMERAS.values(), ids=CAMERAS.keys())
def test_calibration_puts_every_hole_within_a_small_fraction_of_a_pitch(board, setup):
    ws = make_workspace(board)
    bench = SyntheticBench(ws, seed=1)
    camera = overhead_camera(ws, **setup)
    rectifier = Rectifier(ws)
    calibration = rectifier.calibrate(bench.render([], camera))
    assert not calibration.warnings
    homography = calibration.correction @ rectifier.marker_homography(bench.render([], camera))[0]
    errors = grid_errors_in_pitches(rectifier, camera, homography)
    holes = [e for tid, e in errors.items() if not tid.startswith("uno:")]
    assert max(holes) < 0.2
    pins = [e for tid, e in errors.items() if tid.startswith("uno:")]
    assert max(pins) < 0.45


@pytest.mark.parametrize("seed", range(5))
def test_a_slightly_misplaced_board_is_still_found(seed):
    from dataclasses import replace

    rng = np.random.default_rng(seed)
    nominal = make_workspace("half")
    # The board really sits a few mm away from its printed outline.
    actual = replace(
        nominal,
        board_xy=(nominal.board_xy[0] + rng.uniform(-4, 4), nominal.board_xy[1] + rng.uniform(-3, 3)),
    )
    bench = SyntheticBench(actual, seed=seed)
    camera = overhead_camera(nominal, hfov_deg=65)
    rectifier = Rectifier(nominal)
    calibration = rectifier.calibrate(bench.render([], camera))
    assert not calibration.warnings

    truth = true_terminal_image_points(actual, camera)
    positions = rectifier.terminal_positions()
    homography = calibration.correction @ rectifier.marker_homography(bench.render([], camera))[0]
    worst = 0.0
    for tid in ("a1", "j1", "a30", "j30", "e15", "f15"):
        mapped = homography @ np.array([*truth[tid], 1.0])
        worst = max(worst, np.linalg.norm(mapped[:2] / mapped[2] - positions[tid]))
    assert worst / (PITCH * rectifier.px_per_mm) < 0.2


@pytest.mark.parametrize("print_scale", [1.0, 0.97, 0.94, 0.9])
def test_a_mat_printed_at_the_wrong_scale_keeps_row_numbers_right(print_scale):
    from dataclasses import replace

    nominal = make_workspace("half")
    printed = replace(
        nominal,
        markers=tuple((i, x * print_scale, y * print_scale) for i, x, y in nominal.markers),
        marker_size=nominal.marker_size * print_scale,
    )
    bench = SyntheticBench(printed, seed=2)
    camera = overhead_camera(nominal, hfov_deg=50)
    rectifier = Rectifier(nominal)
    calibration = rectifier.calibrate(bench.render([], camera))
    homography = calibration.correction @ rectifier.marker_homography(bench.render([], camera))[0]
    errors = grid_errors_in_pitches(rectifier, camera, homography)
    assert max(e for tid, e in errors.items() if not tid.startswith("uno:")) < 0.2


def test_a_badly_scaled_print_triggers_a_warning():
    from dataclasses import replace

    nominal = make_workspace("half")
    printed = replace(
        nominal,
        markers=tuple((i, x * 0.9, y * 0.9) for i, x, y in nominal.markers),
        marker_size=nominal.marker_size * 0.9,
    )
    bench = SyntheticBench(printed, seed=2)
    camera = overhead_camera(nominal, hfov_deg=50)
    calibration = Rectifier(nominal).calibrate(bench.render([], camera))
    assert any("50 mm" in warning for warning in calibration.warnings)


@pytest.mark.parametrize("seed", range(6))
def test_tracking_survives_a_moved_camera(seed):
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=seed)
    rng = np.random.default_rng(seed)
    camera = overhead_camera(ws, hfov_deg=65)
    rectifier = Rectifier(ws)
    rectifier.calibrate(bench.render([], camera))

    moved = overhead_camera(
        ws,
        hfov_deg=65,
        margin=rng.uniform(1.06, 1.15),
        offset=rng.uniform(-8, 8, 2),
        tilt_deg=rng.uniform(-2, 2, 3),
    )
    aligned = rectifier.align(bench.render([], moved))
    assert aligned.tracking_ok
    errors = grid_errors_in_pitches(rectifier, moved, aligned.homography)
    holes = [e for tid, e in errors.items() if not tid.startswith("uno:")]
    assert max(holes) < 0.3


def test_missing_markers_are_reported():
    ws = make_workspace("half")
    rectifier = Rectifier(ws)
    with pytest.raises(MarkersNotFound):
        rectifier.marker_homography(np.full((720, 1280, 3), 200, np.uint8))
