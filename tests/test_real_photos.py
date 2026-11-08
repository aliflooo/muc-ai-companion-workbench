"""Checks against real photos in data/real. Photos aren't in git, so these skip where they're missing.

Lens: Samsung Galaxy S25 main camera at 1x, about 72 degrees along the long edge. The
photos' EXIF data was stripped on the way, so it's given here.
"""

from pathlib import Path

import numpy as np
import pytest

from benchvision.session import load_image
from benchvision.vision import BenchVision

PHOTOS = Path(__file__).resolve().parent.parent / "data" / "real"
S25_MAIN_HFOV = 72.0

needs_photos = pytest.mark.skipif(
    not (PHOTOS / "empty.jpg").exists() or not (PHOTOS / "complex.jpg").exists(),
    reason="real photos aren't on this machine",
)


@pytest.fixture(scope="module")
def calibrated():
    vision = BenchVision(hfov_deg=S25_MAIN_HFOV)
    calibration = vision.calibrate(load_image(PHOTOS / "empty.jpg"))
    return vision, calibration


@needs_photos
def test_elegoo_setup_is_found_with_no_warnings(calibrated):
    vision, calibration = calibrated
    assert calibration.warnings == []
    assert vision.ws.board.name == "full"
    assert calibration.holes_matched == pytest.approx(1.0)
    assert calibration.orientation_confident
    # This board's bottom rail has + on the outer row, unlike the default.
    assert vision.ws.board.top_rail == ("-", "+")
    assert vision.ws.board.bottom_rail == ("-", "+")
    # The black Uno's pins were matched to its header holes.
    assert vision.rectifier.uno_found
    assert calibration.uno_score > 0.7
    # About 16 cm above the board, judging by the photo.
    assert 130 < vision.camera_height_mm < 200


@needs_photos
def test_moved_camera_and_moved_uno_are_followed(calibrated):
    vision, _ = calibrated
    before = vision.rectifier.terminal_positions()
    aligned = vision.rectifier.align(load_image(PHOTOS / "complex.jpg"))
    assert aligned.tracking_ok
    # The Uno was moved between the two photos, by more than a pin's spacing.
    assert aligned.uno_motion is not None
    after = vision.rectifier.terminal_positions()
    moved = np.linalg.norm(after["uno:D13"] - before["uno:D13"]) / vision.px_per_mm
    assert moved > 2.54
