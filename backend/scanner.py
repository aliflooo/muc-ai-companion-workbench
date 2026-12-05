"""Bridge to the breadboard scanner in vision/.

The scanner is classical computer vision (OpenCV), not a model. It reads one overhead
photo of the bench and reports each part and the breadboard holes or Arduino pins its
ends are in. Its result is the detector JSON that SYSTEM_PROMPT in main.py describes,
ready to pass as `vision` to /api/assist. vision/mock/README.md documents the format.
"""
import sys
import threading
from pathlib import Path
from typing import Any

VISION_DIR = Path(__file__).resolve().parents[1] / "vision"
PICTURE_WIDTH = 1600  # the annotated picture is shrunk to this width for the browser

_lock = threading.Lock()  # one scan at a time: a scan keeps a core busy for about ten seconds
_last_picture: bytes | None = None


class ScannerUnavailable(RuntimeError):
    """The scanner cannot be loaded: its own dependencies (OpenCV, scikit-image) are missing."""


class NoPhoto(RuntimeError):
    """There is no photo to scan: the upload is not an image, or the bench camera did not answer."""


def _modules():
    """The scanner's modules. They are plain scripts in vision/ that import each other by name."""
    if str(VISION_DIR) not in sys.path:
        sys.path.insert(0, str(VISION_DIR))
    try:
        import capture
        import cv2
        import detect
        import numpy
    except ImportError as exc:
        raise ScannerUnavailable(f"The breadboard scanner could not be loaded: {exc}") from exc
    return capture, cv2, detect, numpy


def _scan(frame, zoom: float, led_legs_mm: float | None) -> dict[str, Any]:
    global _last_picture
    _, cv2, detect, _ = _modules()
    result, debug = detect.analyze(frame, zoom=zoom, led_leg_mm=led_legs_mm)
    picture = debug["scene"]
    if picture.shape[1] > PICTURE_WIDTH:
        shrink = PICTURE_WIDTH / picture.shape[1]
        picture = cv2.resize(picture, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 88])
    _last_picture = encoded.tobytes() if ok else None
    return result


def scan_upload(data: bytes, zoom: float = 1.0, led_legs_mm: float | None = None) -> dict[str, Any]:
    """Scan an uploaded photo.

    `zoom` is the zoom the photo was taken at. The scanner works out the camera's height
    from it, and a wrong value shifts the Arduino's pins by a socket or two.
    """
    _, cv2, _, numpy = _modules()
    frame = cv2.imdecode(numpy.frombuffer(data, numpy.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise NoPhoto("The upload is not a readable image.")
    with _lock:
        return _scan(frame, zoom, led_legs_mm)


def scan_camera(led_legs_mm: float | None = None) -> dict[str, Any]:
    """Take a photo with the bench camera named in vision/config.json and scan it."""
    capture, _, _, _ = _modules()
    if not capture.CONFIG.exists():
        raise NoPhoto("No bench camera is set up. Copy vision/config.example.json to vision/config.json "
                      "and put in the phone's IP Webcam address.")
    with _lock:
        try:
            frame, info = capture.take()
        except (OSError, RuntimeError, ValueError) as exc:
            raise NoPhoto(f"The bench camera did not return a photo: {exc}") from exc
        return _scan(frame, float(info.get("zoom", 1.0)), led_legs_mm)


def last_picture() -> bytes | None:
    """The latest scan's annotated picture as JPEG bytes, or None before the first scan."""
    return _last_picture
