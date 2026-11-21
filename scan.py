"""Scan the workbench: take a photo (or load one) and report the parts and the holes they use."""
import argparse
import json
from pathlib import Path

import cv2

import capture
import detect

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Detect breadboard parts and the holes they use")
    parser.add_argument("--image", help="Use this image instead of the camera")
    parser.add_argument("--source", default=None, help="IP Webcam URL or camera index; defaults to config.json")
    parser.add_argument("--orientation", choices=["auto", "normal", "flipped"], default="auto",
                        help="Which way the board's labels run; auto reads the red and blue rail stripes")
    parser.add_argument("--out", default=str(ROOT / "output"), help="Folder for scan.json and debug images")
    parser.add_argument("--zoom", type=float, default=None,
                        help="Phone zoom to take the photo at, or the zoom a saved image was taken at "
                             "when it has no .json beside it; defaults to config.json")
    parser.add_argument("--led-legs", type=float, default=None,
                        help="How far LEDs stand off the board in mm: about 1 with trimmed legs (default), "
                             "about 8 with full-length legs")
    args = parser.parse_args()

    if args.image:
        frame, info = cv2.imread(args.image), capture.photo_info(args.image)
        if args.zoom is not None:
            info["zoom"] = args.zoom
    else:
        frame, info = capture.take(args.source, args.zoom)

    result, debug = detect.analyze(frame, orientation=args.orientation, zoom=info["zoom"], led_leg_mm=args.led_legs)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    capture.save(frame, info, out / "frame.jpg")
    cv2.imwrite(str(out / "debug_scene.jpg"), debug["scene"])
    cv2.imwrite(str(out / "debug_board.jpg"), debug["board"])
    (out / "scan.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
