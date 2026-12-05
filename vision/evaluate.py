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
        label = pin["hole"]
    elif pin["target"] == "arduino":
        label = f"uno:{pin['pin']}"
    else:
        label = f"<{pin['target']}>"
    # A motor's leads are not alike: the answer key gives each as "d30 positive" or
    # "b27 negative", so a lead in the right hole with the wrong sign does not count
    if pin.get("role") in ("positive", "negative"):
        label += " " + pin["role"]
    return label


def score_photo(result, truth_parts):
    """Match each true part to the scanned part of the same type that shares most pins.

    Returns (rows, extras): one row per true part, and the scanned parts left over.
    """
    # A fan on a plugged-in motor is listed with the parts but has no pins: see score_things
    scanned = [{"type": p["type"], "pins": [pin_label(x) for x in p["pins"]], "used": False}
               for p in result.get("parts", []) if p["pins"]]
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


def thing_names(result):
    """The things a scan told by their look that have no pins to check.

    Those are the parts lying loose that are not wires, and a fan on a motor. Named as the
    answer key names them: "led", "potentiometer", "fan", "fan on motor".
    """
    names = []
    for group in ("parts", "loose"):
        for p in result.get(group, []):
            if p["type"] in ("wire", "cable") or (group == "parts" and p["pins"]):
                continue
            names.append(p["type"] + (f" on {p['attached_to']}" if p.get("attached_to") else ""))
    return names


def score_things(result, want):
    """Check the things on the desk against a layout's "things" list.

    Returns (found, missing, extra): how many of the wanted things were named, which were
    not, and what was named that is not there. Kept apart from the pin score.
    """
    left = thing_names(result)
    missing = []
    for name in want:
        if name in left:
            left.remove(name)
        else:
            missing.append(name)
    return len(want) - len(missing), missing, left


def things_line(result, want):
    """One line of a report for score_things, or None when the layout lists no things."""
    if want is None:
        return None, 0, 0
    found, missing, extra = score_things(result, want)
    line = f"    things {found}/{len(want)}"
    if missing:
        line += "  missing: " + ", ".join(missing)
    if extra:
        line += "  not there: " + ", ".join(extra)
    return line, found, len(want)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Score the scanner on the layouts with known answers")
    parser.add_argument("--layout", help="Only this layout from truth.json")
    parser.add_argument("--photo", help="Only photos whose path contains this text")
    args = parser.parse_args()

    truth = json.loads((ROOT / "truth.json").read_text())
    total_hits = total_pins = things_found = things_wanted = 0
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
            line, found, wanted = things_line(result, layout.get("things"))
            if line:
                print(line)
            things_found += found
            things_wanted += wanted
    print(f"TOTAL {total_hits}/{total_pins} pins, {things_found}/{things_wanted} things on the desk")
