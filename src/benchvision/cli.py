"""Command line tools. Run `benchvision --help` for the list."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2

from .builds import BUILDS, expected_parts
from .evaluate import run_synthetic
from .layout import make_workspace
from .mat import write_mat_pdf
from .rectify import MarkersNotFound
from .session import calibration_report, load_image, photo_hfov, run_session, session_images
from .settle import SettleGate
from .gridfind import DEFAULT_HFOV_DEG
from .synth import SyntheticBench, overhead_camera
from .vision import BenchVision


def make_vision(args, photo: Path | None = None) -> BenchVision:
    """No mat unless asked. The lens comes from --hfov, then the photo itself, then a typical value."""
    if args.mat:
        return BenchVision(make_workspace(args.board or "half"))
    hfov = args.hfov or (photo_hfov(photo) if photo else None) or DEFAULT_HFOV_DEG
    if not args.hfov and photo:
        print(f"Lens angle: {hfov:.0f} degrees ({'from the photo' if photo_hfov(photo) else 'a typical value, not recorded in the photo'})")
    return BenchVision(board=args.board, hfov_deg=hfov)


def cmd_mat(args) -> int:
    ws = make_workspace(args.board or "half")
    write_mat_pdf(ws, Path(args.out))
    print(f"Wrote {args.out}. Print it at 100% / Actual size, on US Letter, landscape.")
    return 0


def cmd_check(args) -> int:
    """Calibrate on one photo of the empty board and draw the grid over it."""
    vision = make_vision(args, Path(args.photo))
    try:
        calibration = vision.calibrate(load_image(Path(args.photo)))
    except MarkersNotFound as error:
        print(f"Calibration failed: {error}")
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), vision.overlay())
    print(json.dumps(calibration_report(vision, calibration), indent=2))
    print(f"Wrote {out}. Green circles should sit on the breadboard holes, orange ones on the Uno pins.")
    return 0


def cmd_steps(args) -> int:
    """Print a build as a checklist, for taking a labelled photo session."""
    print(f"Build '{args.build}'. Take 00.jpg of the empty board, then one photo after each step:\n")
    for number, part in enumerate(expected_parts(args.build), start=1):
        color = f"{part['color']} " if "color" in part else ""
        where = ", ".join(part["between"])
        print(f"  {number:02d}.jpg  {color}{part['type']}: {where}")
    print(
        "\nHoles are column letter plus row number, such as b10."
        "\nT and B are the top and bottom pairs of power rails, and the number counts holes"
        "\nfrom the left. The rail nearer the middle of the board is + on both sides, here."
        "\nuno:GND1 and uno:GND2 are the two GND pins by 5V; uno:GND3 is the one by D13."
    )
    return 0


def cmd_session(args) -> int:
    images = session_images(Path(args.folder))
    vision = make_vision(args, images[0] if images else None)
    out = Path(args.out) if args.out else Path("out") / Path(args.folder).name
    try:
        report = run_session(Path(args.folder), vision, args.build, out)
    except MarkersNotFound as error:
        print(f"Calibration on the first photo failed: {error}")
        return 1
    print(json.dumps(report["calibration"], indent=2))
    for number, step in enumerate(report["steps"], start=1):
        added = [f"{p['type']} {[lead['at'] for lead in p['leads']]}" for p in step["added"]]
        verdict = f" -> {step['verify']['status']}: {step['verify']['reason']}" if "verify" in step else ""
        note = f" ({step['message']})" if step["message"] else ""
        print(f"{number:2d} {step['photo']}: {added or 'nothing new'}{note}{verdict}")
    if "score" in report:
        print(json.dumps(report["score"], indent=2))
    print(f"Overlays and report.json are in {out}")
    return 0


def cmd_demo(args) -> int:
    """Write a synthetic photo session, to try the tools without any hardware."""
    ws = make_workspace(args.board or "half")
    bench = SyntheticBench(ws, seed=args.seed, show_mat=args.mat)
    camera = overhead_camera(ws, hfov_deg=args.fov)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    parts = BUILDS[args.build]
    for step in range(len(parts) + 1):
        cv2.imwrite(str(out / f"{step:02d}.jpg"), bench.render(parts[:step], camera))
    print(f"Wrote {len(parts) + 1} photos to {out}")
    return 0


def cmd_selftest(args) -> int:
    """Measure the pipeline on synthetic builds. A logic check, not a real-world accuracy figure."""
    for name, summary, misses in run_synthetic(args.board or "half", use_mat=args.mat):
        print(f"\n{name}")
        print(json.dumps(summary, indent=2), flush=True)
        for miss in misses:
            print("  miss:", miss, flush=True)
    return 0


def cmd_live(args) -> int:
    """Watch a camera or video file. Press c to calibrate on the empty board, q to quit."""
    source = int(args.source) if str(args.source).isdigit() else args.source
    capture = cv2.VideoCapture(source)
    if not capture.isOpened():
        print(f"Couldn't open video source {args.source}")
        return 1
    capture.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    capture.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
    is_file = not isinstance(source, int)

    vision = make_vision(args)
    gate = SettleGate()
    save_dir = Path(args.save) if args.save else None
    if save_dir:
        save_dir.mkdir(parents=True, exist_ok=True)
    saved = 0
    calibrated = False
    want_calibration = args.headless
    index = 0
    started = time.monotonic()
    while True:
        ok, frame = capture.read()
        if not ok:
            break
        index += 1
        timestamp = index / fps if is_file else time.monotonic() - started
        settled = gate.update(frame, timestamp)

        if settled and save_dir:
            cv2.imwrite(str(save_dir / f"{saved:03d}.jpg"), frame)
            saved += 1
        if want_calibration and settled:
            try:
                calibration = vision.calibrate(frame)
                calibrated = True
                want_calibration = False
                print(json.dumps(calibration_report(vision, calibration)))
            except MarkersNotFound as error:
                print(error)
        elif settled and calibrated:
            observation = vision.observe(frame)
            for part in observation.added:
                print("added:", json.dumps(part.to_json()))
            for part in observation.removed:
                print("removed:", part.id)
            if observation.blocked:
                print(observation.message)

        if not args.headless:
            shown = vision.overlay() if calibrated else frame
            cv2.imshow("Workbench Vision (c: calibrate on empty board, q: quit)", shown)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if key == ord("c"):
                try:
                    calibration = vision.calibrate(frame)
                    calibrated = True
                    print(json.dumps(calibration_report(vision, calibration)))
                except MarkersNotFound as error:
                    print(error)
    capture.release()
    if not args.headless:
        cv2.destroyAllWindows()
    print(json.dumps(vision.scan(), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="benchvision", description=__doc__)
    parser.add_argument("--board", choices=["half", "full"], help="breadboard size, if detection gets it wrong")
    parser.add_argument("--hfov", type=float, help="camera's angle of view along its long edge, in degrees")
    parser.add_argument("--mat", action="store_true", help="use the printed marker mat")
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("mat", help="write the printable marker mat, an optional fallback")
    p.add_argument("--out", default="out/mat.pdf")
    p.set_defaults(run=cmd_mat)

    p = commands.add_parser("check", help="calibrate on a photo of the empty board and draw the grid")
    p.add_argument("photo")
    p.add_argument("--out", default="out/check.jpg")
    p.set_defaults(run=cmd_check)

    p = commands.add_parser("steps", help="print a reference build as a checklist")
    p.add_argument("build", choices=sorted(BUILDS))
    p.set_defaults(run=cmd_steps)

    p = commands.add_parser("session", help="read a folder of step-by-step photos")
    p.add_argument("folder")
    p.add_argument("--build", choices=sorted(BUILDS), help="score against this build")
    p.add_argument("--out")
    p.set_defaults(run=cmd_session)

    p = commands.add_parser("demo", help="write a synthetic photo session")
    p.add_argument("--build", choices=sorted(BUILDS), default="blink")
    p.add_argument("--out", default="out/demo")
    p.add_argument("--fov", type=float, default=65.0)
    p.add_argument("--seed", type=int, default=1)
    p.set_defaults(run=cmd_demo)

    p = commands.add_parser("selftest", help="measure accuracy on synthetic builds")
    p.set_defaults(run=cmd_selftest)

    p = commands.add_parser("live", help="watch a camera or video file")
    p.add_argument("--source", default="0", help="camera index or video file")
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--save", help="also save each settled frame to this folder")
    p.add_argument("--headless", action="store_true", help="no window; calibrate on the first settled frame")
    p.set_defaults(run=cmd_live)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
