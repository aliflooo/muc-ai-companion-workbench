"""End-to-end behaviour on synthetic scenes. These guard the logic; they don't measure real accuracy."""

import json

import cv2
import numpy as np
import pytest
from PIL import Image

from benchvision.builds import BUILDS, expected_parts
from benchvision.cli import main
from benchvision.layout import PlacedPart, make_workspace
from benchvision.session import load_image, run_session
from benchvision.settle import SettleGate
from benchvision.synth import SyntheticBench, overhead_camera
from benchvision.vision import BenchVision


@pytest.fixture(scope="module")
def bench_setup():
    ws = make_workspace("half")
    bench = SyntheticBench(ws, seed=3)
    camera = overhead_camera(ws, hfov_deg=50)
    empty = bench.render([], camera)
    return ws, bench, camera, empty


def fresh_vision(bench_setup):
    ws, _, _, empty = bench_setup
    vision = BenchVision(ws)
    vision.calibrate(empty)
    return vision


def test_no_change_adds_nothing(bench_setup):
    _, bench, camera, _ = bench_setup
    vision = fresh_vision(bench_setup)
    observation = vision.observe(bench.render([], camera))
    assert observation.added == []
    assert vision.scan()["components"] == []


def test_blink_build_never_rejects_a_correct_step(bench_setup):
    ws, bench, camera, _ = bench_setup
    vision = fresh_vision(bench_setup)
    parts = BUILDS["blink"]
    statuses = []
    for step, expected in enumerate(expected_parts("blink")):
        vision.observe(bench.render(parts[: step + 1], camera))
        statuses.append(vision.verify(expected)["status"])
    # Wires ending on the black Uno header may come back unsure, which asks the user.
    assert "fail" not in statuses
    assert statuses.count("pass") >= 2
    assert len(vision.scan()["components"]) == 4


def test_one_row_off_does_not_pass(bench_setup):
    _, bench, camera, _ = bench_setup
    vision = fresh_vision(bench_setup)
    wrong = PlacedPart("wire", ("uno:D13", "b11"), "green")
    vision.observe(bench.render([wrong], camera))
    result = vision.verify({"type": "wire", "between": ["uno:D13", "b10"]})
    assert result["status"] != "pass"


def test_removing_a_part_clears_it(bench_setup):
    _, bench, camera, _ = bench_setup
    vision = fresh_vision(bench_setup)
    wire = PlacedPart("wire", ("a5", "a25"), "blue")
    vision.observe(bench.render([wire], camera))
    assert len(vision.scan()["components"]) == 1
    observation = vision.observe(bench.render([], camera))
    assert len(observation.removed) == 1
    assert vision.scan()["components"] == []


def test_a_large_obstruction_blocks_the_update(bench_setup):
    ws, bench, camera, _ = bench_setup
    vision = fresh_vision(bench_setup)
    frame = bench.render([], camera)
    # Something big and skin-coloured across the middle, with the markers still visible.
    cv2.rectangle(frame, (500, 330), (1500, 750), (140, 170, 220), -1)
    observation = vision.observe(frame)
    assert observation.blocked
    assert vision.scan()["components"] == []


def test_markers_hidden_with_camera_unmoved_still_works(bench_setup):
    ws, bench, camera, _ = bench_setup
    vision = fresh_vision(bench_setup)
    frame = bench.render([PlacedPart("wire", ("a5", "a25"), "blue")], camera)
    size = ws.marker_size
    for _, x, y in ws.markers:
        corners = np.array([[x - 1, y - 1, 0], [x + size + 1, y + size + 1, 0]])
        (x0, y0), (x1, y1) = camera.project(corners).astype(int)
        frame[y0:y1, x0:x1] = (150, 170, 200)
    observation = vision.observe(frame)
    assert not observation.blocked
    assert vision.last.markers_seen == 0
    assert vision.verify({"type": "wire", "between": ["a5", "a25"]})["status"] == "pass"


def test_covering_markers_does_not_invent_parts(bench_setup):
    ws, bench, camera, _ = bench_setup
    vision = fresh_vision(bench_setup)
    frame = bench.render([], camera)
    _, x, y = ws.markers[0]
    corners = np.array([[x, y, 0], [x + ws.marker_size, y + ws.marker_size, 0]])
    (x0, y0), (x1, y1) = camera.project(corners).astype(int)
    frame[y0:y1, x0:x1] = (150, 170, 200)
    assert vision.observe(frame).added == []


def test_settle_gate_fires_once_per_pause():
    gate = SettleGate(still_seconds=0.5)
    still = np.full((240, 320, 3), 120, np.uint8)
    moved = still.copy()
    cv2.circle(moved, (160, 120), 60, (0, 0, 0), -1)
    fired = []
    t = 0.0
    for frame in [still] * 10 + [moved, still] * 3 + [still] * 10:
        fired.append(gate.update(frame, t))
        t += 0.1
    assert sum(fired) == 2


def test_settle_gate_waits_for_hands_to_leave():
    hands = {"visible": True}
    gate = SettleGate(still_seconds=0.2, hand_detector=lambda _: hands["visible"])
    still = np.full((240, 320, 3), 120, np.uint8)
    assert not any(gate.update(still, i * 0.1) for i in range(10))
    hands["visible"] = False
    assert any(gate.update(still, 1.0 + i * 0.1) for i in range(10))


def test_load_image_applies_phone_rotation(tmp_path):
    image = Image.new("RGB", (40, 20), (255, 0, 0))
    exif = Image.Exif()
    exif[0x0112] = 6  # rotated 90 degrees
    path = tmp_path / "phone.jpg"
    image.save(path, exif=exif)
    assert load_image(path).shape[:2] == (40, 20)


def test_session_command_scores_a_demo(tmp_path, capsys):
    demo = tmp_path / "demo"
    out = tmp_path / "report"
    assert main(["demo", "--build", "blink", "--out", str(demo), "--fov", "50"]) == 0
    assert main(["--hfov", "50", "session", str(demo), "--build", "blink", "--out", str(out)]) == 0
    report = json.loads((out / "report.json").read_text())
    assert report["score"]["parts"] == 4
    assert report["score"]["right_nodes"] >= 0.75
    assert (out / "00_calibration.jpg").exists()


def test_session_rejects_the_wrong_number_of_photos(tmp_path):
    demo = tmp_path / "demo"
    main(["demo", "--build", "blink", "--out", str(demo), "--fov", "50"])
    (demo / "04.jpg").unlink()
    with pytest.raises(ValueError):
        run_session(demo, BenchVision(hfov_deg=50), "blink", tmp_path / "out")


def test_mat_and_steps_commands(tmp_path, capsys):
    pdf = tmp_path / "mat.pdf"
    assert main(["mat", "--out", str(pdf)]) == 0
    assert pdf.stat().st_size > 1000
    assert main(["steps", "blink"]) == 0
    output = capsys.readouterr().out
    assert "01.jpg" in output and "uno:D13" in output


def test_check_reports_no_board(tmp_path, capsys):
    photo = tmp_path / "blank.jpg"
    cv2.imwrite(str(photo), np.full((720, 1280, 3), 200, np.uint8))
    assert main(["check", str(photo), "--out", str(tmp_path / "o.jpg")]) == 1
    assert "hole-like" in capsys.readouterr().out


def test_check_with_mat_reports_missing_markers(tmp_path, capsys):
    photo = tmp_path / "blank.jpg"
    cv2.imwrite(str(photo), np.full((720, 1280, 3), 200, np.uint8))
    assert main(["--mat", "check", str(photo), "--out", str(tmp_path / "o.jpg")]) == 1
    assert "markers" in capsys.readouterr().out


def test_live_runs_on_a_video_file(tmp_path, capsys, bench_setup):
    ws, bench, camera, empty = bench_setup
    path = tmp_path / "bench.avi"
    h, w = empty.shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (w, h))
    assert writer.isOpened()
    wire = bench.render([PlacedPart("wire", ("a5", "a25"), "blue")], camera, lighting_seed=1)
    empty_steady = bench.render([], camera, lighting_seed=1)
    for _ in range(15):
        writer.write(empty_steady)
    hand = empty_steady.copy()
    cv2.rectangle(hand, (700, 300), (1500, 800), (140, 170, 220), -1)
    for _ in range(4):
        writer.write(hand)
    for _ in range(15):
        writer.write(wire)
    writer.release()
    saved = tmp_path / "frames"
    assert main(["live", "--source", str(path), "--headless", "--save", str(saved), "--out", str(tmp_path / "live")]) == 0
    output = capsys.readouterr().out
    assert "added:" in output
    assert len(list(saved.glob("*.jpg"))) == 2
