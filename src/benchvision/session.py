"""Run the pipeline over a folder of photos taken one step at a time."""

from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .builds import BUILDS, expected_parts
from .evaluate import Score, score_step
from .vision import BenchVision

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".heic", ".heif", ".webp"}
MAX_LONG_EDGE = 4096

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:
    pass


def load_image(path: Path) -> np.ndarray:
    """Read a photo as BGR, honouring phone rotation tags and HEIC files."""
    with Image.open(path) as image:
        rgb = ImageOps.exif_transpose(image).convert("RGB")
    bgr = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
    longest = max(bgr.shape[:2])
    if longest > MAX_LONG_EDGE:
        scale = MAX_LONG_EDGE / longest
        bgr = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return bgr


def photo_hfov(path: Path) -> float | None:
    """The lens angle along a photo's long edge, if the camera recorded it."""
    with Image.open(path) as image:
        focal_35mm = image.getexif().get_ifd(0x8769).get(0xA405)
    if not focal_35mm:
        return None
    # A 35 mm-equivalent focal length is defined against a frame 36 mm wide.
    return math.degrees(2 * math.atan(18.0 / float(focal_35mm)))


def session_images(folder: Path) -> list[Path]:
    """The folder's photos in name order. The first must show the empty board."""
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)


def calibration_report(vision: BenchVision, calibration) -> dict:
    return {
        "markers_seen": calibration.markers_seen,
        "holes_matched": round(calibration.holes_matched, 3),
        "grid_error_px": round(calibration.residual_px, 2),
        "board": vision.ws.board.name,
        "rails": f"top {''.join(vision.ws.board.top_rail)} (outer, inner), bottom {''.join(vision.ws.board.bottom_rail)} (inner, outer)",
        "row_1_confident": calibration.orientation_confident,
        "camera_height_mm": round(vision.camera_height_mm),
        "uno_score": round(calibration.uno_score, 3),
        "warnings": calibration.warnings,
    }


def run_session(folder: Path, vision: BenchVision, build: str | None, out: Path) -> dict:
    """Calibrate on the first photo, then read each later photo as one step.

    With a build name, each photo is scored against that build's matching step.
    Overlays and a report.json are written to `out`.
    """
    images = session_images(folder)
    if not images:
        raise FileNotFoundError(f"No photos in {folder}")
    out.mkdir(parents=True, exist_ok=True)
    calibration = vision.calibrate(load_image(images[0]))
    ws = vision.ws
    cv2.imwrite(str(out / "00_calibration.jpg"), vision.overlay())

    parts = BUILDS[build] if build else None
    expected = expected_parts(build) if build else None
    if parts is not None and len(images) - 1 != len(parts):
        raise ValueError(f"Build '{build}' has {len(parts)} steps, so expected {len(parts) + 1} photos, found {len(images)}.")

    total = Score()
    steps = []
    for number, path in enumerate(images[1:], start=1):
        observation = vision.observe(load_image(path))
        entry: dict = {
            "photo": path.name,
            "added": [part.to_json() for part in observation.added],
            "removed": [part.id for part in observation.removed],
            "blocked": observation.blocked,
            "message": observation.message,
        }
        if parts is not None and expected is not None:
            result = vision.verify(expected[number - 1])
            entry["expected"] = expected[number - 1]
            entry["verify"] = {"status": result["status"], "reason": result["reason"]}
            total.add(score_step(ws, parts[number - 1], observation.added, result))
        steps.append(entry)
        cv2.imwrite(str(out / f"{number:02d}_{path.stem}.jpg"), vision.overlay())

    report: dict = {
        "calibration": calibration_report(vision, calibration),
        "steps": steps,
        "scan": vision.scan(),
    }
    if parts is not None:
        report["score"] = total.summary()
        report["misses"] = total.misses
    (out / "report.json").write_text(json.dumps(report, indent=2))
    return report
