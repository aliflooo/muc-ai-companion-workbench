"""Grab a still frame of the workbench.

The source is either an IP Webcam server on the phone (full-resolution photos over
Wi-Fi) or a local camera index. The default comes from config.json.
"""
import argparse
import json
import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"


def _config():
    return json.loads(CONFIG.read_text()) if CONFIG.exists() else {}


def default_source():
    return _config().get("source", 0)


def default_zoom():
    return float(_config().get("zoom", 1.0))


def grab_frame(source=None):
    """Return one BGR frame from `source` (a URL such as http://10.0.0.115:8080, or a camera index)."""
    return take(source)[0]


def take(source=None, zoom=None, autofocus=True):
    """Take one photo. Returns (BGR frame, info), where info["zoom"] is the zoom actually used.

    The scanner needs the zoom to work out how high the camera is, so keep `info` with
    the photo (see `save` and `photo_info`).

    With `autofocus` the phone focuses afresh for the photo. That is right for one photo of
    a bench just set up. Photo after photo it is not: in dim light the lens goes on
    hunting for up to seven seconds after each, and the video with it. Without it the
    photo uses the focus the video already holds.
    """
    if source is None:
        source = default_source()
    if zoom is None:
        zoom = default_zoom()
    if isinstance(source, str) and source.isdigit():
        source = int(source)
    if isinstance(source, int):
        cap = open_camera(source)
        try:
            return crop_letterbox(grab(cap)), {"zoom": 1.0}
        finally:
            cap.release()
    used = 1.0
    try:
        used = set_zoom(source, zoom)
    except (OSError, ValueError, KeyError):
        pass  # an app version without the setting stays at 1x
    return grab_photo(source, autofocus), {"zoom": used}


def set_zoom(base_url, zoom, timeout=10):
    """Set the IP Webcam app's zoom to the nearest step it offers. Returns the zoom now in use.

    Zooming in the phone gives real detail, not a blown-up picture: at 2x the board gets
    twice the pixels per millimetre from the same height.
    """
    base_url = base_url.rstrip("/")
    with urllib.request.urlopen(base_url + "/status.json?show_avail=1", timeout=timeout) as response:
        status = json.loads(response.read())
    steps = [int(v) for v in status.get("avail", {}).get("zoom", [])]
    current = int(status["curvals"]["zoom"])
    if not steps:
        return current / 100
    wanted = min(steps, key=lambda v: abs(v - 100 * zoom))
    if wanted != current:
        urllib.request.urlopen(f"{base_url}/settings/zoom?set={wanted}", timeout=timeout).read()
        time.sleep(1.5)  # the preview takes a moment to settle at the new zoom
    return wanted / 100


def save(frame, info, path):
    """Write a photo and, beside it, a small .json file with how it was taken."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
    path.with_suffix(".json").write_text(json.dumps(info, indent=2))


def photo_info(path):
    """How a saved photo was taken. Photos saved before zoom was recorded were all at 1x."""
    sidecar = Path(path).with_suffix(".json")
    info = {"zoom": 1.0}
    if sidecar.exists():
        info.update(json.loads(sidecar.read_text()))
    return info


_size_left_at = {}  # per phone: the photo size it stayed at when last asked for its largest


def use_largest_photo_size(base_url, timeout=10):
    """Set the IP Webcam app to its largest photo size.

    The app goes back to 1920x1080 whenever it restarts, which is too coarse to tell
    neighbouring holes apart from a camera high enough to see the whole bench.

    The phone does not always take the size asked for: with 16:9 video it stays at
    3840x2160 however often 4080x3060 is asked. Asking costs a second, so a size the
    phone has already stayed at once is left alone.
    """
    base_url = base_url.rstrip("/")
    with urllib.request.urlopen(base_url + "/status.json?show_avail=1", timeout=timeout) as response:
        status = json.loads(response.read())
    sizes = status.get("avail", {}).get("photo_size", [])
    if not sizes:
        return None

    def area(size):
        w, h = size.split("x")
        return int(w) * int(h)

    largest = max(sizes, key=area)
    current = status.get("curvals", {}).get("photo_size")
    if current != largest and current != _size_left_at.get(base_url):
        urllib.request.urlopen(f"{base_url}/settings/photo_size?set={largest}", timeout=timeout).read()
        time.sleep(1.0)  # the camera restarts its photo pipeline
        _size_left_at[base_url] = current
    return largest


def grab_photo(base_url, autofocus=True, timeout=30):
    """Take a full-resolution photo through the IP Webcam app."""
    try:
        use_largest_photo_size(base_url)
    except (OSError, ValueError):
        pass  # an older app version without the settings pages still serves photos
    url = base_url.rstrip("/") + ("/photoaf.jpg" if autofocus else "/photo.jpg")
    with urllib.request.urlopen(url, timeout=timeout) as response:
        data = np.frombuffer(response.read(), dtype=np.uint8)
    frame = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if frame is None:
        raise RuntimeError(f"{url} did not return an image")
    return frame


def set_video_size(base_url, size, timeout=10):
    """Set the size of the IP Webcam app's video stream, e.g. "2560x1440". Returns the size now in use.

    This is the live video only. Photos keep their own, larger size.
    """
    base_url = base_url.rstrip("/")
    with urllib.request.urlopen(base_url + "/status.json?show_avail=1", timeout=timeout) as response:
        status = json.loads(response.read())
    current = status.get("curvals", {}).get("video_size")
    if size == current or size not in status.get("avail", {}).get("video_size", []):
        return current
    urllib.request.urlopen(f"{base_url}/settings/video_size?set={size}", timeout=timeout).read()
    time.sleep(2.0)  # the camera restarts its preview
    return size


def video_frames(base_url, timeout=5):
    """Yield the IP Webcam app's live video, one JPEG (as bytes) per frame, until the stream ends.

    The app sends one long reply holding a JPEG after each short header that gives its length.
    About one frame in twenty arrives cut short, without the end of the picture or a
    JPEG's closing mark. Those are left out.
    """
    with urllib.request.urlopen(base_url.rstrip("/") + "/video", timeout=timeout) as response:
        while True:
            line = response.readline()
            if not line:
                return
            if not line.lower().startswith(b"content-length:"):
                continue
            length = int(line.split(b":")[1])
            while response.readline() not in (b"\r\n", b"\n", b""):
                pass  # the rest of the frame's header
            data = response.read(length)
            if len(data) < length:
                return
            if data.endswith(b"\xff\xd9"):
                yield data


def open_camera(index=0, width=3840, height=2160):
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        raise RuntimeError(f"Camera {index} is not accessible")
    # Ask for the highest resolution; the driver falls back to what it supports
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    return cap


def grab(cap, settle=2.0, timeout=12.0):
    """Return a frame once the phone link is actually streaming.

    The Windows phone camera shows a spinner on black for a few seconds after opening,
    so wait until the picture is no longer almost entirely black.
    """
    start = time.time()
    frame = None
    while time.time() - start < timeout:
        ok, f = cap.read()
        if not ok:
            continue
        frame = f
        streaming = (f.max(axis=2) < 12).mean() < 0.9
        if streaming and time.time() - start > settle:
            return frame
    if frame is None:
        raise RuntimeError("Camera frame read failed")
    raise RuntimeError("Camera opened but only shows a blank picture; is the phone link connected?")


def crop_letterbox(frame):
    """Remove black bars (the phone link pads portrait video to 16:9)."""
    lit = frame.max(axis=2) > 12
    cols = np.where(lit.mean(axis=0) > 0.2)[0]
    rows = np.where(lit.mean(axis=1) > 0.2)[0]
    if len(cols) == 0 or len(rows) == 0:
        return frame
    return frame[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Save one frame of the workbench")
    parser.add_argument("--source", default=None, help="IP Webcam URL or camera index; defaults to config.json")
    parser.add_argument("--out", default=None, help="Output path; defaults to captures/<timestamp>.jpg")
    parser.add_argument("--zoom", type=float, default=None, help="Phone zoom, e.g. 2; defaults to config.json")
    args = parser.parse_args()

    frame, info = take(args.source, args.zoom)

    out = Path(args.out) if args.out else ROOT / "captures" / f"{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    save(frame, info, out)
    print(f"{out}  {frame.shape[1]}x{frame.shape[0]}  zoom {info['zoom']}")
