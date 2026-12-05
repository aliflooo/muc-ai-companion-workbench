"""The live view's session logic and drawing, fed synthetic frames instead of a camera."""

import json

import cv2
import numpy as np
import pytest

from benchvision.builds import BUILDS
from benchvision.layout import make_workspace
from benchvision.live import LiveSession, View, render
from benchvision.synth import SyntheticBench, overhead_camera
from benchvision.vision import BenchVision

FPS = 10.0


def build_frames(parts):
    """An empty board, then each step: a hand moving over it, and the board left still."""
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=3, show_mat=False)
    camera = overhead_camera(ws, hfov_deg=65)
    steps = []
    for step in range(len(parts) + 1):
        still = bench.render(parts[:step], camera, lighting_seed=1)
        moving = []
        if step:
            for k in range(4):
                hand = still.copy()
                cv2.ellipse(hand, (900 + 60 * k, 500), (260, 140), 20, 0, 360, (120, 150, 205), -1)
                moving.append(hand)
        steps.append(moving + [still] * 12)
    return steps


def play(session, frames, start=0):
    for index, frame in enumerate(frames, start=start):
        if session.feed(frame, index / FPS):
            session.wait_idle()
    return start + len(frames)


@pytest.fixture(scope="module")
def blink(tmp_path_factory):
    out = tmp_path_factory.mktemp("live")
    session = LiveSession(BenchVision(hfov_deg=65), build="blink", save_dir=out / "frames", out_dir=out, log=lambda _: None)
    steps = build_frames(BUILDS["blink"])
    position = 0
    for frames in steps:
        position = play(session, frames, position)
    yield session, steps, out
    session.close()


def test_it_calibrates_by_itself_and_reads_each_step(blink):
    session, _, _ = blink
    view = session.view
    assert session.calibrated
    assert len(view.parts) == len(BUILDS["blink"])
    statuses = [step.status for step in view.steps]
    assert statuses[1:3] == ["done", "done"]  # the resistor and the LED
    assert "fail" not in statuses


def test_frames_and_state_are_saved(blink):
    session, steps, out = blink
    # The empty board, then one frame per step.
    assert len(list((out / "frames").glob("*.jpg"))) == len(steps)
    state = json.loads((out / "state.json").read_text())
    assert state["calibrated"]
    assert len(state["board"]["components"]) == len(BUILDS["blink"])
    assert [s["status"] for s in state["build"]["steps"]] == [s.status for s in session.view.steps]


def test_undo_forgets_the_last_reading_and_reading_again_restores_it(blink):
    session, steps, _ = blink
    before = [part.label for part in session.view.parts]
    session.submit("undo")
    session.wait_idle()
    assert len(session.view.parts) == len(before) - 1
    session.submit("read", steps[-1][-1], forced=True)
    session.wait_idle()
    assert len(session.view.parts) == len(before)


def test_accepting_marks_the_uncertain_step_done(blink):
    session, _, _ = blink
    open_steps = [i for i, step in enumerate(session.view.steps) if step.status != "done"]
    session.submit("accept")
    session.wait_idle()
    assert session.view.steps[open_steps[0]].status == "done"
    assert session.view.steps[open_steps[0]].reason == "Marked done by hand."


def test_a_picture_with_no_board_is_reported_not_calibrated():
    session = LiveSession(BenchVision(hfov_deg=65), log=lambda _: None)
    blank = np.full((720, 1280, 3), 128, np.uint8)
    play(session, [blank] * 12)
    assert not session.calibrated
    assert session.view.status.startswith("Board not found.")
    session.close()


@pytest.mark.parametrize("grid", [False, True])
def test_the_window_draws_every_state(blink, grid):
    session, steps, _ = blink
    frame = steps[-1][-1]
    for view in (View(), session.view):
        canvas = render(frame, view, show_grid=grid, still=True)
        assert canvas.shape == (720, round(frame.shape[1] * 720 / frame.shape[0]) + 440, 3)
    # The board outline and parts are drawn over the camera picture.
    plain = cv2.resize(frame, (canvas.shape[1] - 440, 720), interpolation=cv2.INTER_AREA)
    assert np.abs(canvas[:, : plain.shape[1]].astype(int) - plain).mean() > 1.0
