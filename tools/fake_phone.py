"""Stand in for the phone, so live.py can be tried without it.

Serves a saved photo the way the IP Webcam app does: the photo itself, a video made of
the same picture, and the few settings pages live.py calls. A script of events can be
played over it, to see how the live view takes a hand passing through, a part being
added, or the phone dropping off the network:

    python tools/fake_phone.py captures/layout12_d.jpg --events "10 hand 3, 20 wire, 40 gone 4"

then, in another terminal:

    python live.py --source http://127.0.0.1:8081

Each event is "<seconds after the first video frame> <what> [<how long>]":
hand N  a hand-sized blob crosses the picture for N seconds
wire    a red wire appears on the board, in the photo and the video, and stays
nudge   the whole picture shifts by a third of a millimetre, as if the board were bumped
far     the whole picture shifts by three millimetres
blank   the board is gone (plain desk) from now on
gone N  the phone stops answering for N seconds
"""
import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np

BOUNDARY = b"Ba4oTvQMY8ew04N8dcnM"
VIDEO_SIZE = (2560, 1440)
FPS = 20


class Phone:
    def __init__(self, photo, events, px_per_mm):
        self.photo = photo
        self.events = sorted(events)
        self.px_per_mm = px_per_mm
        self.started = None       # when the first video frame went out
        self.applied = 0
        self.zoom = 198
        self.lock = threading.Lock()
        self._encode()

    def _encode(self):
        self.photo_jpeg = cv2.imencode(".jpg", self.photo, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
        self.frame = cv2.resize(self.photo, VIDEO_SIZE, interpolation=cv2.INTER_AREA)
        self.frame_jpeg = cv2.imencode(".jpg", self.frame, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()

    def clock(self):
        return 0.0 if self.started is None else time.time() - self.started

    def step(self):
        """Apply the events that are due. Returns (down, hand): whether the phone is off the
        network just now, and how far across the picture a hand is (0..1) or None."""
        now, down, hand = self.clock(), False, None
        with self.lock:
            for i, (at, what, length) in enumerate(self.events):
                if at > now:
                    break
                if what == "gone" and now < at + length:
                    down = True
                if what == "hand" and now < at + length:
                    hand = (now - at) / length
                if i >= self.applied and what in ("wire", "nudge", "far", "blank"):
                    self.applied = i + 1
                    h, w = self.photo.shape[:2]
                    if what == "wire":
                        a, b = (int(0.42 * w), int(0.60 * h)), (int(0.50 * w), int(0.66 * h))
                        cv2.line(self.photo, a, b, (40, 40, 210), int(round(1.4 * self.px_per_mm)), cv2.LINE_AA)
                    elif what in ("nudge", "far"):
                        shift = (0.33 if what == "nudge" else 3.0) * self.px_per_mm
                        M = np.float32([[1, 0, shift], [0, 1, 0.5 * shift]])
                        self.photo = cv2.warpAffine(self.photo, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
                    else:
                        self.photo[:] = np.median(self.photo.reshape(-1, 3)[::97], axis=0).astype(np.uint8)
                    self._encode()
                    print(f"{now:5.1f} s  {what}", flush=True)
        return down, hand

    def video_jpeg(self, hand):
        if hand is None:
            return self.frame_jpeg
        frame = self.frame.copy()
        w, h = VIDEO_SIZE
        centre = (int((-0.1 + 1.2 * hand) * w), int(0.45 * h))
        cv2.ellipse(frame, centre, (int(0.12 * w), int(0.08 * w)), 20, 0, 360, (150, 170, 215), -1, cv2.LINE_AA)
        return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


class Handler(BaseHTTPRequestHandler):
    phone = None

    def log_message(self, *args):
        pass

    def _send(self, body, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        phone = self.phone
        down, _ = phone.step()
        if down:
            self.connection.close()
            return
        path = self.path.split("?")[0]
        if path == "/status.json":
            self._send(json.dumps({
                "curvals": {"zoom": str(phone.zoom), "video_size": "%dx%d" % VIDEO_SIZE,
                            "photo_size": "%dx%d" % phone.photo.shape[1::-1]},
                "avail": {"zoom": [str(z) for z in range(100, 801, 7)], "video_size": ["%dx%d" % VIDEO_SIZE],
                          "photo_size": ["%dx%d" % phone.photo.shape[1::-1]]},
            }).encode(), "application/json")
        elif path.startswith("/settings/"):
            if path == "/settings/zoom":
                phone.zoom = int(self.path.split("set=")[1])
            self._send(b"ok", "text/plain")
        elif path in ("/photoaf.jpg", "/photo.jpg"):
            time.sleep(0.9)  # the real phone focuses first
            self._send(phone.photo_jpeg, "image/jpeg")
        elif path == "/video":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace;boundary=" + BOUNDARY.decode())
            self.end_headers()
            if phone.started is None:
                phone.started = time.time()
            try:
                while True:
                    down, hand = phone.step()
                    if down:
                        self.connection.close()
                        return
                    jpeg = phone.video_jpeg(hand)
                    self.wfile.write(b"\r\n--" + BOUNDARY + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg)
                    time.sleep(1 / FPS)
            except OSError:
                pass  # the viewer went away
        else:
            self.send_error(404)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve a saved photo the way the phone's IP Webcam app would")
    parser.add_argument("photo", help="A photo from captures/")
    parser.add_argument("--events", default="", help='What happens and when, e.g. "10 hand 3, 20 wire, 40 gone 4"')
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--px-per-mm", type=float, default=11.0, help="Scale of the photo on the bench")
    args = parser.parse_args()

    events = []
    for item in filter(None, (e.strip() for e in args.events.split(","))):
        words = item.split()
        events.append((float(words[0]), words[1], float(words[2]) if len(words) > 2 else 0.0))
    photo = cv2.imread(args.photo)
    if photo is None:
        raise SystemExit(f"Can't read {args.photo}")
    Handler.phone = Phone(photo, events, args.px_per_mm)
    print(f"Serving {args.photo} at http://127.0.0.1:{args.port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
