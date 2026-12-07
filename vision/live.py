"""Live view: the phone's video with the scanner's reading drawn over it.

The video is for showing only. Each reading comes from a full-resolution photo, exactly
as in scan.py, and is drawn over the video until the next one replaces it. While anything
on the bench is moving the photos follow one another without a pause: nothing waits for a
still picture, and a reading once begun is always finished. On a bench where nothing moves
a photo is still taken every quarter of a minute, to be sure. The line at the top says how
old the photo behind the drawing is.

Keys: space reads again at once, v switches between the camera's view and a flattened
close-up of the circuit, g shows or hides the holes, n the parts' names, s saves what is
on screen, f is full screen, q or Esc quits.
"""
import argparse
import ctypes
import json
import multiprocessing
import queue
import sys
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

import capture
import detect

ROOT = Path(__file__).resolve().parent
WINDOW = "Workbench scanner"

PICTURE = (1920, 1080)      # size the video is shown at
BAR = 44                    # height of the status line above it
FONT = cv2.FONT_HERSHEY_SIMPLEX
CLOSE_UP_MARGIN_MM = 8.0    # desk shown around the circuit in the close-up

CHECK_EVERY = 15.0          # seconds between photos while nothing on the bench moves
FORGET_AFTER = 30.0         # seconds a reading stays on screen when the photos after it show no board
QUIET_AFTER_PHOTO = 1.5     # seconds after a photo in which the camera settling is not taken for movement
MOTION_SIZE = (320, 180)    # size of the copies of the video compared for movement
MOTION_SPAN = 0.25          # seconds between the two copies compared
MOTION_LEVEL = 20           # change in a pixel, of 255, that counts
MOTION_PIXELS = 30          # pixels changed that count as movement
RETRY_AFTER = 2.0           # seconds before trying again when a reading failed or showed no board
SETTLED = 0.5               # seconds after the last movement before a photo counts as showing the bench as it is

GREEN, AMBER, RED = (80, 200, 80), (0, 190, 255), (60, 60, 230)


# ---------------------------------------------------------------------------
# The phone's video
# ---------------------------------------------------------------------------

class Video(threading.Thread):
    """Keeps the newest picture of the phone's video, reconnecting when the stream drops."""

    def __init__(self, base_url):
        super().__init__(daemon=True)
        self.base_url = base_url
        self.frame = None
        self.count = 0
        self.arrived = 0.0
        self.error = None
        self._jpeg = None
        self._waiting = threading.Event()
        self._stopped = threading.Event()

    def run(self):
        threading.Thread(target=self._decode, daemon=True).start()
        while not self._stopped.is_set():
            try:
                for jpeg in capture.video_frames(self.base_url):
                    if self._stopped.is_set():
                        break
                    self._jpeg = jpeg
                    self._waiting.set()
                else:
                    self.error = "the stream ended"
            except Exception as e:  # anything the network can throw: the answer is always to reconnect
                self.error = str(e)
            self._stopped.wait(1.0)

    def stop(self):
        """Let go of the phone's stream. A stopped video is not started again: make a new one."""
        self._stopped.set()
        self._waiting.set()

    def _decode(self):
        """Turn the newest frame into a picture. This runs apart from the receiving, so that
        a busy moment skips frames instead of falling behind the camera."""
        while True:
            self._waiting.wait()
            self._waiting.clear()
            if self._stopped.is_set():
                return
            frame = cv2.imdecode(np.frombuffer(self._jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
            if frame is not None:
                self.frame, self.arrived, self.error = frame, time.time(), None
                self.count += 1


class Movement:
    """Tells whether the picture is changing, from small copies of the video a moment apart."""

    def __init__(self):
        self.past = deque()

    def forget(self):
        self.past.clear()

    def seen(self, frame, now):
        small = cv2.GaussianBlur(cv2.resize(frame, MOTION_SIZE, interpolation=cv2.INTER_AREA), (5, 5), 0)
        self.past.append((now, small))
        while len(self.past) > 2 and self.past[1][0] <= now - MOTION_SPAN:
            self.past.popleft()
        then, old = self.past[0]
        if now - then < 0.6 * MOTION_SPAN:
            return False  # nothing old enough to compare with yet
        changed = cv2.absdiff(small, old).max(axis=2) > MOTION_LEVEL
        return int(changed.sum()) >= MOTION_PIXELS


# ---------------------------------------------------------------------------
# Readings
# ---------------------------------------------------------------------------

@dataclass
class Shapes:
    """What to draw for one reading, in scene coordinates."""
    holes: np.ndarray
    rails: np.ndarray
    sockets: np.ndarray
    objects: list
    parts: list                 # (kind, name, [centre lines], [(xy, label, plugged in)], box corners) for each part in the circuit
    loose: list                 # (kind, [centre lines], name or None) for each part lying loose; only things told by their look are named
    centre: np.ndarray          # middle of the board
    close_up: tuple             # x0, y0, x1, y1 of the board, the Arduino's sockets and a little desk


def shapes(scan):
    grid = scan.grid
    xs, ys = np.meshgrid(grid.row_x, grid.col_y)
    rx, ry = np.meshgrid(grid.rail_x, grid.rail_y)
    contours, _ = cv2.findContours(scan.objects, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    parts, loose = [], []
    in_circuit = len(scan.result["parts"])  # scan.parts lists these first, then the loose ones
    for i, p in enumerate(scan.parts):
        lines = [np.asarray(path, dtype=np.float32) for path in [p.path] + getattr(p, "extra_paths", [])
                 if path is not None and len(path) > 1]
        lines = [cv2.approxPolyDP(line.reshape(-1, 1, 2), 1.0, False).reshape(-1, 2) for line in lines]
        # A motor, a fan, or an LED, resistor or potentiometer lying loose: drawn as its outline
        outline = getattr(p, "outline", None)
        if outline is not None:
            ring = cv2.approxPolyDP(np.asarray(outline, dtype=np.float32).reshape(-1, 1, 2), 2.0, True).reshape(-1, 2)
            lines.append(np.concatenate([ring, ring[:1]]))
        if i >= in_circuit:
            loose.append((p.kind, lines, detect.part_name(p) if outline is not None else None))
            continue
        pins = []
        for pin in p.pins:
            if pin.xy is None:
                continue
            mark = detect._POLARITY_MARKS.get(pin.role, "")  # a motor's positive and negative leads
            if pin.socket is not None:
                pins.append((pin.xy, f"uno {pin.socket}{mark}", True))
            elif pin.hole is not None:
                pins.append((pin.xy, pin.hole.label + mark, True))
            else:
                pins.append((pin.xy, pin.target + mark, False))
        x, y, w, h = p.box
        parts.append((p.kind, detect.part_name(p), lines, pins, np.float32([[x, y], [x + w, y + h]])))
    x0, y0, x1, y1 = detect.face(grid, scan.scene_img.shape)
    centre = np.array([(x0 + x1) / 2, (y0 + y1) / 2])
    sockets = scan.uno.sockets if scan.uno is not None else np.zeros((0, 2), np.float32)
    if len(sockets):
        x0, y0 = min(x0, sockets[:, 0].min()), min(y0, sockets[:, 1].min())
        x1, y1 = max(x1, sockets[:, 0].max()), max(y1, sockets[:, 1].max())
    pad = CLOSE_UP_MARGIN_MM * detect.MM
    return Shapes(
        holes=np.stack([xs.ravel(), ys.ravel()], axis=1),
        rails=np.stack([rx.ravel(), ry.ravel()], axis=1),
        sockets=sockets,
        objects=[cv2.approxPolyDP(c, 2.0, True).reshape(-1, 2).astype(np.float32) for c in contours],
        parts=parts,
        loose=loose,
        centre=centre,
        close_up=(x0 - pad, y0 - pad, x1 + pad, y1 + pad),
    )


@dataclass
class Reading:
    """One photo and what the scanner made of it."""
    photo: np.ndarray = None
    info: dict = None
    result: dict = None           # what scan.py would report for the photo
    H_scene: np.ndarray = None    # photo pixels to scene pixels
    shapes: Shapes = None         # None when no breadboard was found
    taken: float = 0.0            # when the photo was taken
    seconds: float = 0.0          # from asking for the photo to having its reading
    error: str = None

    @property
    def found(self):
        return self.shapes is not None

    def scene_to(self, size):
        """The matrix taking scene pixels to a picture of `size` that shows the camera's whole view.

        The video shows the photo's full width. Beside 2560x1440 video the phone takes
        3840x2160 photos, and the two show the same view. Beside 1920x1080 video it takes
        4080x3060 photos, and the video is their middle band (measured 2026-12-05: right to
        half a pixel). Otherwise they differ by a pixel or two, and by up to a third of a
        percent in scale as the lens refocuses, which is not worth chasing: at its worst
        it moves a ring a fifth of a hole.
        """
        h, w = self.photo.shape[:2]
        k = size[0] / w
        return np.array([[k, 0, 0], [0, k, (size[1] - k * h) / 2], [0, 0, 1.0]]) @ np.linalg.inv(self.H_scene)


def _read_photos(base_url, zoom, led_leg_mm, orders, done, taking_photo):
    """What the scanner's process does: take a photo and read it, each time one is ordered."""
    if sys.platform == "win32":
        # Ahead of the PC's other programs. A scan is seconds of solid work, and it is
        # the one thing here that anyone waits for.
        kernel = ctypes.windll.kernel32
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x8000)  # above normal
    while True:
        orders.get()
        started = time.time()
        reading = Reading()
        try:
            taking_photo.set()
            try:  # the zoom is set again with every photo, in case the phone's app was restarted
                # No fresh autofocus: it sets the lens hunting, and the video already holds focus
                reading.photo, reading.info = capture.take(base_url, zoom, autofocus=False)
            finally:
                taking_photo.clear()
            reading.taken = time.time()
            scan = detect.scan(reading.photo, zoom=reading.info["zoom"], led_leg_mm=led_leg_mm)
            reading.result, reading.H_scene = scan.result, scan.H_scene
            if scan.located is not None:
                reading.shapes = shapes(scan)
        except Exception as e:  # one bad photo must not end the show
            traceback.print_exc()
            reading.error = f"{type(e).__name__}: {e}"
        reading.seconds = time.time() - started
        done.put(reading)


class Scanner:
    """Has photos taken and read in a process of its own.

    A scan is mostly Python, so as a thread it would take turns with the video and the
    window, and each would slow the other.
    """

    def __init__(self, base_url, zoom, led_leg_mm=None):
        self.settings = (base_url, zoom, led_leg_mm)
        self.busy = False
        self.started = 0.0
        self.usual = None           # how long a reading took last time
        self.start()

    def start(self):
        self.orders, self.done = multiprocessing.Queue(), multiprocessing.Queue()
        self._taking_photo = multiprocessing.Event()
        self.process = multiprocessing.Process(
            target=_read_photos, args=(*self.settings, self.orders, self.done, self._taking_photo), daemon=True)
        self.process.start()

    @property
    def taking_photo(self):
        return self._taking_photo.is_set()

    def ask(self):
        """Order a photo and its reading."""
        self.busy, self.started = True, time.time()
        self.orders.put(True)

    def result(self):
        """The reading that has just come back, or None when there is none yet."""
        try:
            reading = self.done.get_nowait()
        except queue.Empty:
            if not self.busy or self.process.is_alive():
                return None
            self.start()  # it died in the middle of a reading: start afresh
            reading = Reading(taken=time.time(), seconds=time.time() - self.started, error="the scanner stopped")
        self.busy = False
        if reading.found:
            self.usual = reading.seconds
        return reading

    def stop(self):
        """End the process, in the middle of a reading if need be."""
        self.process.terminate()
        self.process.join(2.0)
        for line in (self.orders, self.done):
            line.close()
            line.cancel_join_thread()


class Watch:
    """The phone's video, and the scanner reading photo after photo of what it shows.

    The window below shows this, and so does the team's app (backend/live_view.py there).
    Call `look` many times a second. After it `frame` is the newest picture of the video,
    and `reading` is what to draw over it.
    """

    def __init__(self, base_url, zoom, led_leg_mm=None):
        self.base_url = base_url
        self.video = Video(base_url)
        self.scanner = Scanner(base_url, zoom, led_leg_mm)
        self.video.start()
        self.movement = Movement()
        self.frame = None
        self.reading = None           # the last reading that showed the board: what is drawn
        self.failed = None            # why the last photo gave nothing to draw, if it did not
        self.at_once = True           # a photo is wanted whatever else is true: at the start, and when one is asked for
        self.began = time.time()
        self.readings = 0             # photos read so far
        self.pictures = 0             # which picture of the video `frame` is
        self._last_motion = 0.0       # when the video last showed something moving
        self._last_photo = 0.0        # when the last photo that has been read was taken
        self._quiet_until = self._retry_at = 0.0

    def shows_now(self, since=None):
        """Whether the reading drawn shows the bench as it is now: its photo was taken after the
        last movement the video showed, or after the moment `since`, and no photo after it
        has failed to show the board."""
        reading = self.reading
        if reading is None or self.failed:
            return False
        return reading.taken > self._last_motion + SETTLED or (since is not None and reading.taken >= since)

    def want_photo(self):
        """Have a photo taken as soon as the scanner is free, whether or not one is due."""
        self.at_once = True

    def live(self, now):
        """Whether the video is arriving."""
        return self.frame is not None and now - self.video.arrived < 2.0

    def look(self, now):
        """Take in what has arrived since the last call, and order the next photo when one is due.
        Returns whether the video has a new picture."""
        scanner = self.scanner
        new_picture = self.video.count != self.pictures
        if new_picture:
            self.pictures, self.frame = self.video.count, self.video.frame
            if scanner.taking_photo:
                self._quiet_until = now + QUIET_AFTER_PHOTO
            if now < self._quiet_until:
                self.movement.forget()
            elif self.movement.seen(self.frame, now):
                if now - self._last_motion > 2.0:
                    print(f"{time.strftime('%H:%M:%S')}  movement", flush=True)
                self._last_motion = now

        result = scanner.result()
        if result is not None:
            took = f"{result.seconds:.1f} s"
            self._last_photo = result.taken or now
            self.readings += 1
            if result.error is not None:
                self.failed, self._retry_at = f"The reading failed ({result.error})", now + RETRY_AFTER
                print(f"{time.strftime('%H:%M:%S')}  failed after {took}: {result.error}", flush=True)
            elif not result.found:
                self.failed, self._retry_at = "No breadboard found in the last photo", now + RETRY_AFTER
                print(f"{time.strftime('%H:%M:%S')}  no breadboard found ({took})", flush=True)
            else:
                self.reading, self.failed = result, None
                r = result.result
                print(f"{time.strftime('%H:%M:%S')}  {len(r['parts'])} parts, {len(r['loose'])} loose, Arduino "
                      f"{'found' if r['arduino']['found'] else 'not found'}, {took}", flush=True)
        if self.reading is not None and self.failed and now - self.reading.taken > FORGET_AFTER:
            self.reading = None  # the board has been out of sight too long to go on showing where it was

        # The next photo: at once while things are moving, now and then while they are not
        if self.failed:
            due = now > self._retry_at
        else:
            due = self._last_motion > self._last_photo or now - self._last_photo > CHECK_EVERY
        if self.live(now) and not scanner.busy and (due or self.at_once):
            scanner.ask()
            self.at_once = False
        return new_picture

    def status(self, now):
        """One line on what is being shown, and the colour that goes with it."""
        reading, scanner = self.reading, self.scanner
        age = f"{now - reading.taken:.0f} s ago" if reading is not None else ""
        about = f" of about {scanner.usual:.0f}" if scanner.usual else ""
        if not self.live(now):
            if self.video.error is None and now - self.began < 5:
                return f"Connecting to the phone at {self.base_url}", AMBER
            return f"No video from the phone at {self.base_url}: trying again", RED
        if self.failed:
            return self.failed + (f". Showing the reading from {age}" if reading is not None else ""), RED
        if reading is None:
            return f"Reading the board: {now - scanner.started:.0f} s{about}", AMBER
        n = len(reading.result["parts"])
        status = f"{n} part{'' if n == 1 else 's'}, from the photo taken {age}"
        if scanner.busy:
            status += f". Reading the next: {now - scanner.started:.0f} s{about}"
        return status, GREEN

    def close(self):
        self.video.stop()
        self.scanner.stop()


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _project(T, points):
    points = np.asarray(points, dtype=np.float32).reshape(-1, 1, 2)
    if len(points) == 0:
        return np.zeros((0, 2), np.float32)
    return cv2.perspectiveTransform(points, T.astype(np.float32)).reshape(-1, 2)


def _text(canvas, text, corner, scale, colour, thickness=1):
    """Text with a dark edge, so it reads on any background. `corner` is its top left."""
    (w, h), _ = cv2.getTextSize(text, FONT, scale, thickness)
    at = (int(corner[0]), int(corner[1] + h))
    cv2.putText(canvas, text, at, FONT, scale, (0, 0, 0), thickness + 3, cv2.LINE_AA)
    cv2.putText(canvas, text, at, FONT, scale, colour, thickness, cv2.LINE_AA)


def _free_spot(taken, spots, size, within):
    """The first of `spots` (top-left corners) where a label of `size` covers nothing in
    `taken` and stays inside a picture of size `within`. Returns its index and corner."""
    w, h = size
    for i, (x, y) in enumerate(spots):
        if x < 2 or y < 2 or x + w > within[0] - 2 or y + h > within[1] - 2:
            continue
        if not any(x < b[2] and b[0] < x + w and y < b[3] and b[1] < y + h for b in taken):
            return i, (x, y)
    return 0, spots[0]


_AROUND = [(1, 1), (1, -1), (-1, 1), (-1, -1), (1, 0), (-1, 0), (0, 1), (0, -1)]


def _spots_around(x, y, size, reach):
    """Corners for a label of `size` on each side of the point (x, y), `reach` pixels away."""
    w, h = size
    return [(x + dx * reach if dx > 0 else x - reach - w if dx < 0 else x - w / 2,
             y + dy * reach if dy > 0 else y - reach - h if dy < 0 else y - h / 2) for dx, dy in _AROUND]


def draw_reading(canvas, s, T, show_holes=True, show_names=True):
    """Draw a reading's shapes on `canvas`. `T` takes scene pixels to canvas pixels."""
    within = (canvas.shape[1], canvas.shape[0])
    # How many canvas pixels one hole spacing covers, to size rings and lettering
    unit = float(np.linalg.norm(np.diff(_project(T, [s.centre, s.centre + (detect.P, 0)]), axis=0)))
    if show_holes:
        r = int(round(0.18 * unit))
        for points, colour in ((s.holes, (0, 200, 0)), (s.rails, (255, 120, 0)), (s.sockets, (0, 200, 0))):
            for x, y in _project(T, points).round().astype(int):
                if r >= 4:
                    cv2.circle(canvas, (int(x), int(y)), r, colour, 1, cv2.LINE_AA)
                else:  # too small for a ring: a dot in the middle of the hole
                    cv2.circle(canvas, (int(x), int(y)), 1, colour, -1, cv2.LINE_AA)
    outlines = [_project(T, c).round().astype(np.int32) for c in s.objects]
    cv2.polylines(canvas, outlines, True, (200, 200, 0), 2, cv2.LINE_AA)
    for kind, lines, name in s.loose:
        cv2.polylines(canvas, [_project(T, line).round().astype(np.int32) for line in lines], False,
                      detect._KIND_COLORS[kind], 2 if name else 1, cv2.LINE_AA)

    ring = max(4, int(round(0.42 * unit)))
    scale = float(np.clip(0.3 + unit / 80, 0.42, 0.65))
    drawn = []  # (kind, name, lines, pins, box) with everything in canvas pixels
    taken = []  # boxes already holding a ring or a label
    for kind, name, lines, pins, box in s.parts:
        at = _project(T, [xy for xy, _, _ in pins])
        drawn.append((kind, name, [_project(T, line) for line in lines],
                      [(int(x), int(y), label, plugged) for (x, y), (_, label, plugged) in zip(at, pins)],
                      _project(T, box)))
        taken += [(x - 0.7 * ring, y - 0.7 * ring, x + 0.7 * ring, y + 0.7 * ring) for x, y in at]

    for kind, name, lines, pins, box in drawn:
        colour = detect._KIND_COLORS[kind]
        cv2.polylines(canvas, [line.round().astype(np.int32) for line in lines], False, colour, 2, cv2.LINE_AA)
        for x, y, label, plugged in pins:
            if plugged:
                cv2.circle(canvas, (x, y), ring, (0, 255, 255), 2, cv2.LINE_AA)
            else:
                cv2.drawMarker(canvas, (x, y), (0, 255, 255), cv2.MARKER_TILTED_CROSS, ring + 4, 2, cv2.LINE_AA)

    # Each pin's label goes beside its ring where there is room, and otherwise further
    # out on the end of a thin line
    labels = []
    for kind, name, lines, pins, box in drawn:
        for x, y, label, plugged in pins:
            (w, h), base = cv2.getTextSize(label, FONT, scale, 1)
            h += base
            spots = [spot for reach in (0.75, 2.2, 3.6, 5.0) for spot in _spots_around(x, y, (w, h), reach * ring)]
            i, (cx, cy) = _free_spot(taken, spots, (w, h), within)
            taken.append((cx, cy, cx + w, cy + h))
            if i >= len(_AROUND):
                near = (int(np.clip(x, cx, cx + w)), int(np.clip(y, cy, cy + h)))
                cv2.line(canvas, (x, y), near, (0, 0, 0), 3, cv2.LINE_AA)
                cv2.line(canvas, (x, y), near, (0, 255, 255), 1, cv2.LINE_AA)
            labels.append((label, (cx, cy), scale, (0, 255, 255)))
    for kind, name, lines, pins, box in drawn:
        if not show_names:
            continue
        points = np.concatenate(lines) if lines else box  # an LED or a potentiometer has no centre line
        (x0, y0), (x1, y1) = points.min(axis=0), points.max(axis=0)
        (w, h), base = cv2.getTextSize(name, FONT, scale, 2)
        h += base
        spots = [(x0, y0 - h - 6), (x0, y1 + 6), (x1 - w, y0 - h - 6), (x1 - w, y1 + 6),
                 (x1 + 6, (y0 + y1 - h) / 2), (x0 - w - 6, (y0 + y1 - h) / 2)]
        _, (cx, cy) = _free_spot(taken, spots, (w, h), within)
        taken.append((cx, cy, cx + w, cy + h))
        labels.append((name, (cx, cy), scale, detect._KIND_COLORS[kind], 2))
    for kind, lines, name in s.loose:
        if not (name and show_names and lines):
            continue
        points = np.concatenate([_project(T, line) for line in lines])
        (x0, y0), (x1, y1) = points.min(axis=0), points.max(axis=0)
        (w, h), base = cv2.getTextSize(name, FONT, scale, 2)
        h += base
        spots = [(x0, y0 - h - 6), (x0, y1 + 6), (x1 - w, y0 - h - 6), (x1 - w, y1 + 6), ((x0 + x1 - w) / 2, (y0 + y1 - h) / 2)]
        _, (cx, cy) = _free_spot(taken, spots, (w, h), within)
        taken.append((cx, cy, cx + w, cy + h))
        labels.append((name, (cx, cy), scale, detect._KIND_COLORS[kind], 2))
    for label in labels:
        _text(canvas, *label)


def camera_view(frame, reading, size=PICTURE):
    """The video as the camera sees it. Returns (picture, matrix from scene pixels to the picture)."""
    picture = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
    if reading is None or not reading.found:
        return picture, None
    return picture, reading.scene_to(size)


def close_up_view(frame, reading, size=PICTURE):
    """The video flattened and turned so the board lies level, as large as the circuit allows."""
    x0, y0, x1, y1 = reading.shapes.close_up
    k = min(size[0] / (x1 - x0), size[1] / (y1 - y0))
    T = np.array([[k, 0, size[0] / 2 - k * (x0 + x1) / 2], [0, k, size[1] / 2 - k * (y0 + y1) / 2], [0, 0, 1.0]])
    from_video = np.linalg.inv(reading.scene_to((frame.shape[1], frame.shape[0])))
    picture = cv2.warpPerspective(frame, T @ from_video, size, flags=cv2.INTER_LINEAR, borderValue=(30, 30, 30))
    return picture, T


def picture_of(frame, reading, view="camera", show_holes=True, show_names=True, size=PICTURE):
    """The video in the view asked for, `size` pixels large, with the reading drawn on it."""
    if frame is None:
        picture, T = np.full((size[1], size[0], 3), 30, np.uint8), None
    elif view == "close-up" and reading is not None and reading.found:
        picture, T = close_up_view(frame, reading, size)
    else:
        picture, T = camera_view(frame, reading, size)
    if T is not None:
        draw_reading(picture, reading.shapes, T, show_holes, show_names)
    return picture


def compose(frame, reading, view, show_holes, show_names, status, colour, hint):
    """The whole window: the status line, and under it the video with the reading drawn on."""
    picture = picture_of(frame, reading, view, show_holes, show_names)

    bar = np.full((BAR, PICTURE[0], 3), 30, np.uint8)
    cv2.circle(bar, (24, BAR // 2), 9, colour, -1, cv2.LINE_AA)
    cv2.putText(bar, status, (46, BAR // 2 + 8), FONT, 0.7, (255, 255, 255), 1, cv2.LINE_AA)
    (w, _), _ = cv2.getTextSize(hint, FONT, 0.5, 1)
    cv2.putText(bar, hint, (PICTURE[0] - w - 16, BAR // 2 + 6), FONT, 0.5, (160, 160, 160), 1, cv2.LINE_AA)
    return np.vstack([bar, picture])


# ---------------------------------------------------------------------------
# The show
# ---------------------------------------------------------------------------

def save(folder, canvas, reading):
    """Keep what is on screen, with the photo and the reading behind it."""
    stem = folder / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(stem) + "_view.jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if reading is not None and reading.photo is not None:
        capture.save(reading.photo, reading.info, str(stem) + "_photo.jpg")
        if reading.result is not None:
            Path(str(stem) + "_scan.json").write_text(json.dumps(reading.result, indent=2))
    return stem


def run(args):
    base_url = args.source if args.source is not None else capture.default_source()
    if not isinstance(base_url, str) or not base_url.startswith("http"):
        raise SystemExit("The live view needs the phone's IP Webcam address, e.g. --source http://10.0.0.115:8080")
    zoom = args.zoom if args.zoom is not None else capture.default_zoom()
    try:
        capture.set_zoom(base_url, zoom)
        capture.set_video_size(base_url, args.video_size)
    except OSError as e:
        raise SystemExit(f"Can't reach the phone at {base_url} ({e}). Is IP Webcam running, and its server started?")

    watch = Watch(base_url, zoom, args.led_legs)

    if not args.no_window:
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO | cv2.WINDOW_GUI_NORMAL)
        cv2.resizeWindow(WINDOW, 1600, int(1600 * (PICTURE[1] + BAR) / PICTURE[0]))
    recorder, record_next = None, 0.0
    if args.record:
        Path(args.record).parent.mkdir(parents=True, exist_ok=True)
        recorder = cv2.VideoWriter(args.record, cv2.VideoWriter_fourcc(*"mp4v"), 15, (PICTURE[0], PICTURE[1] + BAR))

    canvas, drawn_at = None, 0.0
    began = time.time()
    note, note_until = "", 0.0
    view, show_holes, show_names, full_screen = args.view, True, True, False
    shown = 0
    hint = "space: read now   v: view   g: holes   n: names   s: save   f: full screen   q: quit"

    while True:
        now = time.time()
        new_picture = watch.look(now)
        status, colour = watch.status(now)
        if now < note_until and watch.live(now):
            status, colour = note, GREEN

        if new_picture or canvas is None or now - drawn_at > 0.25:
            canvas = compose(watch.frame, watch.reading, view, show_holes, show_names, status, colour, hint)
            drawn_at = now
            shown += 1
            if not args.no_window:
                cv2.imshow(WINDOW, canvas)
        while recorder is not None and record_next <= now:  # 15 pictures a second, whatever the window manages
            recorder.write(canvas)
            record_next = max(record_next, now - 1.0) + 1 / 15

        key = -1
        if args.no_window:
            time.sleep(0.005)
        else:
            key = cv2.waitKey(5) & 0xFF
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break
        if key in (ord("q"), 27):
            break
        if key == ord(" "):
            watch.at_once = True
        elif key == ord("v"):
            view = "close-up" if view == "camera" else "camera"
        elif key == ord("g"):
            show_holes = not show_holes
        elif key == ord("n"):
            show_names = not show_names
        elif key == ord("f"):
            full_screen = not full_screen
            cv2.setWindowProperty(WINDOW, cv2.WND_PROP_FULLSCREEN,
                                  cv2.WINDOW_FULLSCREEN if full_screen else cv2.WINDOW_NORMAL)
        elif key == ord("s"):
            stem = save(Path(args.out), canvas, watch.reading)
            note, note_until = f"Saved as {stem.name}_view.jpg in {stem.parent}", now + 3.0
        if args.seconds and now - began > args.seconds:
            break

    if recorder is not None:
        recorder.release()
    cv2.destroyAllWindows()
    watch.close()
    ran = max(1e-6, time.time() - began)
    print(f"{shown / ran:.1f} pictures a second shown, {watch.readings} photos read"
          + (f", one every {ran / watch.readings:.1f} s" if watch.readings else ""), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Show the phone's video with the scanner's reading drawn over it")
    parser.add_argument("--source", default=None, help="IP Webcam address; defaults to config.json")
    parser.add_argument("--zoom", type=float, default=None, help="Phone zoom, e.g. 2; defaults to config.json")
    parser.add_argument("--video-size", default="2560x1440",
                        help="Size of the live video. Larger is sharper and slower: about 34 pictures a second "
                             "at 1920x1080, 23 at 2560x1440 (default), 12 at 3840x2160")
    parser.add_argument("--view", choices=["camera", "close-up"], default="camera",
                        help="Start with the camera's own view, or with the flattened close-up of the circuit")
    parser.add_argument("--led-legs", type=float, default=None,
                        help="How far LEDs stand off the board in mm: about 1 with trimmed legs (default)")
    parser.add_argument("--out", default=str(ROOT / "output" / "live"), help="Folder for what the s key saves")
    parser.add_argument("--record", help="Also record what the window shows to this .mp4 file")
    parser.add_argument("--seconds", type=float, default=0, help="Stop by itself after this long")
    parser.add_argument("--no-window", action="store_true", help="Open no window (for recording or testing)")
    run(parser.parse_args())
