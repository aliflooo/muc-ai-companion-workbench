"""Score the scanner against the layouts whose true holes are known (truth.json).

Run this after any change to the detector: it shows at once whether a fix for one
layout broke another.
"""
import argparse
import json
from pathlib import Path

import cv2

import capture
import detect

ROOT = Path(__file__).resolve().parent


def pin_label(pin):
    if pin["target"] == "breadboard":
        return pin["hole"]
    if pin["target"] == "arduino":
        return f"uno:{pin['pin']}"
    return f"<{pin['target']}>"


def score_photo(result, truth_parts):
    """Match each true part to the scanned part of the same type that shares most pins.

    Returns (rows, extras): one row per true part, and the scanned parts left over.
    """
    scanned = [{"type": p["type"], "pins": [pin_label(x) for x in p["pins"]], "used": False}
               for p in result.get("parts", [])]
    rows = []
    for want in truth_parts:
        best, best_hits = None, 0
        for got in scanned:
            if got["used"] or got["type"] != want["type"]:
                continue
            hits = len(set(got["pins"]) & set(want["pins"]))
            if hits > best_hits:
                best, best_hits = got, hits
        if best is not None:
            best["used"] = True
        rows.append((want, best, best_hits))
    extras = [got for got in scanned if not got["used"]]
    return rows, extras


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Score the scanner on the layouts with known answers")
    parser.add_argument("--layout", help="Only this layout from truth.json")
    parser.add_argument("--photo", help="Only photos whose path contains this text")
    args = parser.parse_args()

    truth = json.loads((ROOT / "truth.json").read_text())
    total_hits = total_pins = 0
    for name, layout in truth.items():
        if args.layout and name != args.layout:
            continue
        for photo in layout["photos"]:
            if args.photo and args.photo not in photo:
                continue
            zoom = capture.photo_info(ROOT / photo)["zoom"]
            result, _ = detect.analyze(cv2.imread(str(ROOT / photo)), zoom=zoom, led_leg_mm=layout.get("led_leg_mm"))
            rows, extras = score_photo(result, layout["parts"])
            hits = sum(h for _, _, h in rows)
            pins = sum(len(want["pins"]) for want, _, _ in rows)
            total_hits += hits
            total_pins += pins
            print(f"{photo}: {hits}/{pins} pins")
            for want, got, h in rows:
                if h == len(want["pins"]):
                    continue
                found = " -> ".join(got["pins"]) if got else "not found"
                print(f"    {want['type']:9} want {' -> '.join(want['pins']):22} got {found}")
            for got in extras:
                print(f"    extra {got['type']:9} {' -> '.join(got['pins'])}")
    print(f"TOTAL {total_hits}/{total_pins} pins")
