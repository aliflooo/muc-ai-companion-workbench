"""Command line tools. Run `benchvision --help` for the list."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2

from .builds import BUILDS, expected_parts
from .evaluate import run_synthetic
from .layout import make_workspace
from .mat import write_mat_pdf
from .rectify import MarkersNotFound
from .session import calibration_report, load_image, photo_hfov, run_session, session_images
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
    """Watch a webcam or video file and show what's on the board. See docs/TESTING.md."""
    from . import live

    if not args.hfov and not args.mat:
        print(f"Lens angle: {DEFAULT_HFOV_DEG:.0f} degrees, a typical value. Pass --hfov for your camera's.")
    scan = live.run(
        args.source,
        make_vision(args),
        build=args.build,
        save=args.save,
        out=args.out,
        headless=args.headless,
        width=args.width,
        height=args.height,
    )
    if scan is None:
        return 1
    print(json.dumps(scan, indent=2))
    return 0


def cmd_cameras(args) -> int:
    """List the cameras that send a picture, to pick a --source for `live`."""
    from .live import list_cameras

    snapshots = Path(args.out)
    found = list_cameras(args.count, snapshots)
    if not found:
        print("No cameras found.")
        return 1
    for index, width, height in found:
        print(f"  --source {index}: {width}x{height}, picture saved as {snapshots / f'camera_{index}.jpg'}")
    print("Virtual cameras, such as NVIDIA Broadcast or OBS, are listed too. Pick the real one.")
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

    p = commands.add_parser("live", help="watch a webcam or video file and show what's on the board")
    p.add_argument("--source", default="0", help="camera number (see `benchvision cameras`), video file or stream URL")
    p.add_argument("--build", choices=sorted(BUILDS), help="check each step of this build as you go")
    p.add_argument("--width", type=int, default=1920, help="camera resolution to ask for")
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--save", help="save the frames it reads to this folder, to replay with `session`")
    p.add_argument("--out", default="out/live", help="where state.json and screenshots go")
    p.add_argument("--headless", action="store_true", help="no window; just print what changes")
    p.set_defaults(run=cmd_live)

    p = commands.add_parser("cameras", help="list the cameras that send a picture")
    p.add_argument("--count", type=int, default=5, help="how many camera numbers to try")
    p.add_argument("--out", default="out/cameras", help="where to save a picture from each camera")
    p.set_defaults(run=cmd_cameras)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
