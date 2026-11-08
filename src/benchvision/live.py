"""Live view: watch a webcam, read the board whenever the picture settles, and show what's on it.

The camera and the window run on the main thread. Reading the board takes a second or
two, so that runs on a worker thread, which is the only one that touches BenchVision.
After each job the worker publishes a View, a snapshot that the window draws from.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .builds import expected_parts
from .rectify import MarkersNotFound
from .session import IMAGE_SUFFIXES, calibration_report
from .settle import SettleGate
from .state import MIN_CONFIDENT, Part
from .vision import BenchVision

WINDOW = "Workbench Vision"
VIDEO_HEIGHT = 720
PANEL_WIDTH = 440
MIN_PANEL_HEIGHT = 640
HIGHLIGHT_SECONDS = 4.0
OUTLINE_MARGIN_MM = 3.0
EVENTS_KEPT = 6
CAMERA_GIVE_UP_FRAMES = 60

# BGR
TEXT = (235, 235, 235)
MUTED = (150, 150, 150)
GOOD = (100, 200, 90)
WARN = (40, 170, 250)
BAD = (90, 90, 235)
ACCENT = (230, 180, 70)
PANEL_BG = (36, 33, 30)
TONES = {"info": TEXT, "good": GOOD, "warn": WARN, "bad": BAD}
PART_COLORS = {
    "red": (60, 60, 230),
    "orange": (40, 140, 255),
    "yellow": (40, 220, 240),
    "green": (70, 200, 70),
    "blue": (230, 140, 40),
    "purple": (200, 80, 170),
    "tan": (120, 180, 210),
    "black": (70, 70, 70),
    "white": (235, 235, 235),
    "gray": (160, 160, 160),
}
FONT = cv2.FONT_HERSHEY_SIMPLEX

WAITING = "Clear the board and aim the camera straight down at it. It calibrates once the picture is still."


@dataclass(frozen=True)
class DrawnPart:
    id: str
    label: str
    color: str
    points: np.ndarray  # camera px, one per lead that can be seen
    sure: tuple[bool, ...]
    added_at: float


@dataclass(frozen=True)
class Step:
    text: str
    status: str  # "done", "unsure" (probably done), "check" (maybe wrong), "fail" or "todo"
    reason: str = ""


@dataclass(frozen=True)
class View:
    """Everything the window shows, as of the last job the worker finished."""

    calibrated: bool = False
    status: str = WAITING
    tone: str = "info"
    busy: str = ""  # "calibrate" or "read" while the worker is on it
    summary: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    outline: np.ndarray | None = None  # board corners, camera px
    holes: np.ndarray | None = None  # breadboard holes, camera px
    pins: np.ndarray | None = None  # Uno pins, camera px
    pitch_px: float = 10.0
    labels: tuple[tuple[str, np.ndarray], ...] = ()
    parts: tuple[DrawnPart, ...] = ()
    build: str = ""
    steps: tuple[Step, ...] = ()
    events: tuple[str, ...] = ()

    @property
    def current_step(self) -> int | None:
        """The first step still to do. A step read uncertainly has probably been done."""
        return next((i for i, step in enumerate(self.steps) if step.status not in ("done", "unsure")), None)


def short_name(terminal: str) -> str:
    return terminal.removeprefix("uno:")


def describe(part: Part) -> str:
    leads = ", ".join(short_name(lead.at) + ("?" if lead.conf < MIN_CONFIDENT else "") for lead in part.leads)
    color = f"{part.color} " if part.type in ("wire", "led") and part.color not in ("unknown", "gray") else ""
    return f"{color}{_type_name(part.type)} {leads}"


def describe_step(expected: dict) -> str:
    color = f"{expected['color']} " if expected.get("color") else ""
    places = [short_name(t) for t in expected["between"]]
    if expected["type"] in ("wire", "resistor") and len(places) == 2:
        where = f"from {places[0]} to {places[1]}"
    else:
        where = "in " + ", ".join(places)
    return f"{color}{_type_name(expected['type'])} {where}"


def _type_name(type_: str) -> str:
    return "LED" if type_ == "led" else type_


class LiveSession:
    """Feeds frames to BenchVision on a worker thread and keeps a View of the results.

    feed() each frame; the board is read whenever the picture has been still for a moment.
    With a build name, each step of that build is checked as the board changes.
    """

    def __init__(
        self,
        vision: BenchVision,
        build: str | None = None,
        save_dir: Path | str | None = None,
        out_dir: Path | str | None = None,
        log: Callable[[str], None] = print,
    ) -> None:
        self.vision = vision
        self.build = build or ""
        self.expected = expected_parts(build) if build else []
        self.save_root = Path(save_dir) if save_dir else None
        self.save_dir: Path | None = None
        self.out_dir = Path(out_dir) if out_dir else None
        self.log = log
        self.gate = SettleGate()
        self.calibrated = False
        self.view = View(build=self.build, steps=tuple(Step(describe_step(e), "todo") for e in self.expected))
        self._accepted: set[int] = set()
        self._added_at: dict[str, float] = {}
        self._events: deque[str] = deque(maxlen=EVENTS_KEPT)
        self._report: dict | None = None
        self._saved = 0
        self._lock = threading.Condition()
        self._jobs: deque[tuple[str, object]] = deque()
        self._busy = ""
        self._closed = False
        self._thread = threading.Thread(target=self._work, name="benchvision-worker", daemon=True)
        self._thread.start()

    # Called from the main thread.

    def feed(self, frame: np.ndarray, timestamp: float) -> bool:
        """Pass on one camera frame. Returns True if it was the moment the picture settled."""
        settled = self.gate.update(frame, timestamp)
        if settled:
            self.submit("read" if self.calibrated else "calibrate", frame)
        return settled

    def submit(self, kind: str, frame: np.ndarray | None = None, forced: bool = False) -> None:
        """Queue a job: "calibrate", "read", "undo" or "accept" (mark the current step done)."""
        with self._lock:
            # Only the newest frame is worth reading. One already waiting is out of date.
            if kind == "read" and self._jobs and self._jobs[-1][0] == "read":
                self._jobs.pop()
            self._jobs.append((kind, (None if frame is None else frame.copy(), forced)))
            self._lock.notify_all()

    def idle(self) -> bool:
        with self._lock:
            return not self._jobs and not self._busy

    def wait_idle(self, timeout: float | None = None) -> bool:
        with self._lock:
            return self._lock.wait_for(lambda: not self._jobs and not self._busy, timeout)

    def note(self, text: str, tone: str = "info") -> None:
        """Show a message from the main thread, such as a key that did nothing."""
        with self._lock:
            self._events.appendleft(text)
            self.view = replace(self.view, status=text, tone=tone, events=tuple(self._events))

    def close(self, timeout: float = 30.0) -> None:
        with self._lock:
            self._closed = True
            self._lock.notify_all()
        self._thread.join(timeout)

    def scan(self) -> dict:
        self.wait_idle()
        return self.vision.scan() if self.calibrated else {}

    # The worker thread.

    def _work(self) -> None:
        while True:
            with self._lock:
                self._lock.wait_for(lambda: self._jobs or self._closed)
                if not self._jobs:
                    return
                kind, (frame, forced) = self._jobs.popleft()
                if kind == "calibrate" and self.calibrated and not forced:
                    kind = "read"  # the picture settled again while calibration was waiting
                self._busy = kind
                self.view = replace(self.view, busy=kind)
            # Whatever goes wrong, keep the window open, say what happened, and stay ready for more.
            try:
                status: tuple[str, str] | None = None
                try:
                    if kind == "calibrate":
                        status = self._calibrate(frame, forced)
                    elif kind == "read" and self.calibrated:
                        status = self._read(frame)
                    elif kind == "undo" and self.calibrated:
                        status = self._undo()
                    elif kind == "accept" and self.calibrated:
                        status = self._accept()
                except Exception as error:
                    self.log(traceback.format_exc())
                    doing = "calibrating" if kind == "calibrate" else "reading the board"
                    status = (f"Something went wrong while {doing}: {error}", "bad")
                self.view = self._build_view(status)
                self._write_state()
            except Exception as error:
                self.log(traceback.format_exc())
                self.view = replace(self.view, busy="", status=f"Something went wrong: {error}", tone="bad")
            finally:
                with self._lock:
                    self._busy = ""
                    self._lock.notify_all()

    def _event(self, text: str) -> None:
        with self._lock:
            self._events.appendleft(text)

    def _calibrate(self, frame: np.ndarray, forced: bool) -> tuple[str, str]:
        try:
            calibration = self.vision.calibrate(frame)
        except MarkersNotFound as error:
            if self.calibrated:
                return f"Board not found, so the earlier calibration is still in use. {error}", "bad"
            return f"Board not found. {error}", "bad" if forced else "warn"
        self.calibrated = True
        self._report = calibration_report(self.vision, calibration)
        self._accepted.clear()
        self._added_at.clear()
        self.log(json.dumps(self._report))
        self._start_saving(frame)
        self._event(f"Calibrated on a {self._report['board']} board")
        return "Calibrated. If anything was already plugged in, clear the board and press C.", "good"

    def _read(self, frame: np.ndarray) -> tuple[str, str]:
        observation = self.vision.observe(frame)
        self._save(frame)
        if observation.blocked:
            self.log(observation.message)
            self._event("Blocked: " + observation.message)
            return observation.message, "warn"
        now = time.monotonic()
        changes = []
        for part in observation.removed:
            self.log(f"removed: {part.id}")
            changes.append("removed " + describe(part))
            self._added_at.pop(part.id, None)
        for part in observation.added:
            self.log("added: " + json.dumps(part.to_json()))
            changes.append("added " + describe(part))
            self._added_at[part.id] = now
        for change in changes:
            self._event(change[0].upper() + change[1:])
        if not changes:
            return "No change seen.", "info"
        unsure = any(part.conf < MIN_CONFIDENT for part in observation.added)
        text = "; ".join(changes)
        text = text[0].upper() + text[1:] + "."
        if unsure:
            text += " Holes marked ? are uncertain."
        return text, "warn" if unsure else "good"

    def _undo(self) -> tuple[str, str]:
        before = set(self.vision.state.parts)
        if not self.vision.undo():
            return "Nothing to undo.", "info"
        gone = before - set(self.vision.state.parts)
        self._event("Undid the last reading")
        if gone:
            return "Undid the last reading. Adjust the part if needed, then press Space to read it again.", "info"
        return "Undid the last reading.", "info"

    def _accept(self) -> tuple[str, str]:
        # An uncertain step is the likeliest to need confirming, so it goes first.
        current = self._progress_steps()
        index = next((i for i, step in enumerate(current) if step.status == "unsure"), None)
        if index is None:
            index = next((i for i, step in enumerate(current) if step.status != "done"), None)
        if index is None:
            return "Every step is already done.", "info"
        self._accepted.add(index)
        self._event(f"Marked step {index + 1} done by hand")
        return f"Step {index + 1} marked done.", "good"

    def _progress_steps(self) -> tuple[Step, ...]:
        """Each build step's state.

        A wrong placement only counts against the first step still to do, since a later
        step's closest match is usually a part placed for some other step.
        """
        steps: list[Step] = []
        claimed: set[str] = set()
        current_found = False
        for index, expected in enumerate(self.expected):
            text = describe_step(expected)
            if index in self._accepted:
                steps.append(Step(text, "done", "Marked done by hand."))
                continue
            if not self.calibrated:
                steps.append(Step(text, "todo"))
                continue
            result = self.vision.verify(expected)
            part_id = result["part"]["id"] if result["part"] else None
            # A part that already satisfies an earlier step isn't an attempt at this one.
            fresh = part_id is not None and part_id not in claimed
            if fresh and result["status"] == "pass":
                claimed.add(part_id)
                steps.append(Step(text, "done"))
            elif fresh and result["status"] == "unsure" and not result["reason"].startswith("Closest match"):
                claimed.add(part_id)
                steps.append(Step(text, "unsure", result["reason"] + " Press N if it's right."))
            elif fresh and not current_found:
                current_found = True
                steps.append(Step(text, "check" if result["status"] == "unsure" else result["status"], result["reason"].replace("uno:", "")))
            else:
                current_found = True
                steps.append(Step(text, "todo"))
        return tuple(steps)

    def _build_view(self, status: tuple[str, str] | None) -> View:
        with self._lock:
            events = tuple(self._events)
            text, tone = status if status else (self.view.status, self.view.tone)
        if not self.calibrated:
            return replace(self.view, status=text, tone=tone, busy="", events=events, steps=self._progress_steps())
        vision = self.vision
        positions = vision.rectifier.terminal_positions()
        names = list(positions)
        to_image = np.linalg.inv(vision.last.homography)
        image_points = cv2.perspectiveTransform(
            np.array([positions[n] for n in names], np.float64).reshape(-1, 1, 2), to_image
        ).reshape(-1, 2)
        in_image = dict(zip(names, image_points))
        board_names = [n for n in names if not n.startswith("uno:")]
        board_view = np.array([positions[n] for n in board_names])
        margin = OUTLINE_MARGIN_MM * vision.px_per_mm
        low, high = board_view.min(axis=0) - margin, board_view.max(axis=0) + margin
        corners = np.array([[low[0], low[1]], [high[0], low[1]], [high[0], high[1]], [low[0], high[1]]], np.float64)
        outline = cv2.perspectiveTransform(corners.reshape(-1, 1, 2), to_image).reshape(-1, 2)
        pitch = float(np.hypot(*(in_image["a1"] - in_image["a2"]))) if "a1" in in_image and "a2" in in_image else 10.0

        rows = vision.ws.board.rows
        labels = tuple(
            (short_name(n), in_image[n]) for n in ("a1", "j1", f"a{rows}", f"j{rows}", "uno:D13", "uno:A0", "uno:5V") if n in in_image
        )
        parts = []
        for part in vision.state.parts.values():
            seen = [lead for lead in part.leads if lead.at in in_image]
            parts.append(
                DrawnPart(
                    id=part.id,
                    label=describe(part),
                    color=part.color,
                    points=np.array([in_image[lead.at] for lead in seen]).reshape(-1, 2),
                    sure=tuple(lead.conf >= MIN_CONFIDENT for lead in seen),
                    added_at=self._added_at.get(part.id, 0.0),
                )
            )
        report = self._report or {}
        summary = [
            f"{report.get('board', '?').capitalize()} board, {report.get('holes_matched', 0):.0%} of holes found",
            f"Uno found ({report.get('uno_score', 0):.0%} of pins)" if vision.rectifier.uno_found else "Uno not found",
            f"Camera about {report.get('camera_height_mm', 0) / 10:.0f} cm above the board",
        ]
        return View(
            calibrated=True,
            status=text,
            tone=tone,
            summary=tuple(summary),
            warnings=tuple(report.get("warnings", [])),
            outline=outline,
            holes=np.array([in_image[n] for n in board_names]),
            pins=np.array([in_image[n] for n in names if n.startswith("uno:")]).reshape(-1, 2),
            pitch_px=pitch,
            labels=labels,
            parts=tuple(parts),
            build=self.build,
            steps=self._progress_steps(),
            events=events,
        )

    # Files.

    def _start_saving(self, frame: np.ndarray) -> None:
        """Each calibration starts a new folder, so any folder replays with `benchvision session`."""
        if self.save_root is None:
            return
        folder, number = self.save_root, 1
        while folder.exists() and any(p.suffix.lower() in IMAGE_SUFFIXES for p in folder.iterdir()):
            number += 1
            folder = self.save_root.with_name(f"{self.save_root.name}_{number}")
        folder.mkdir(parents=True, exist_ok=True)
        self.save_dir = folder
        self._saved = 0
        self._save(frame)
        self.log(f"Saving frames to {folder}")

    def _save(self, frame: np.ndarray) -> None:
        if self.save_dir is None:
            return
        cv2.imwrite(str(self.save_dir / f"{self._saved:03d}.jpg"), frame)
        self._saved += 1

    def state_json(self) -> dict:
        view = self.view
        return {
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "calibrated": self.calibrated,
            "calibration": self._report,
            "status": view.status,
            "board": self.vision.scan() if self.calibrated else None,
            "build": {
                "name": self.build,
                "current_step": view.current_step,
                "steps": [{"step": s.text, "status": s.status, "reason": s.reason} for s in view.steps],
            }
            if self.build
            else None,
            "events": list(view.events),
        }

    def _write_state(self) -> None:
        """Keep out_dir/state.json current, for other programs such as the guidance agent."""
        if self.out_dir is None:
            return
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            path = self.out_dir / "state.json"
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.state_json(), indent=2))
            os.replace(temporary, path)
        except OSError as error:  # another program may have it open for a moment
            self.log(f"Couldn't write state.json: {error}")


# Drawing.


def _text(image, text, origin, scale=0.5, color=TEXT, thickness=1, outline=True) -> None:
    x, y = int(origin[0]), int(origin[1])
    if outline:
        cv2.putText(image, text, (x, y), FONT, scale, (0, 0, 0), thickness + 3, cv2.LINE_AA)
    cv2.putText(image, text, (x, y), FONT, scale, color, thickness, cv2.LINE_AA)


def _wrap(text: str, width: int, scale: float, thickness: int = 1) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and cv2.getTextSize(trial, FONT, scale, thickness)[0][0] > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return lines


def _draw_board(video: np.ndarray, view: View, scale: float, show_grid: bool, now: float) -> None:
    if not view.calibrated or view.outline is None:
        return
    cv2.polylines(video, [np.round(view.outline * scale).astype(np.int32)], True, GOOD, 2, cv2.LINE_AA)
    pitch = view.pitch_px * scale
    dot = max(1, round(pitch * 0.12))
    if show_grid and view.holes is not None:
        for x, y in np.round(view.holes * scale).astype(int):
            cv2.circle(video, (int(x), int(y)), dot, GOOD, -1, cv2.LINE_AA)
    if view.pins is not None:
        for x, y in np.round(view.pins * scale).astype(int):
            cv2.circle(video, (int(x), int(y)), max(dot, 2), (0, 170, 255), -1, cv2.LINE_AA)
    for name, point in view.labels:
        x, y = point * scale
        _text(video, name, (x + 6, y - 6), 0.42, TEXT)

    ring = max(4, round(pitch * 0.55))
    for part in view.parts:
        points = np.round(part.points * scale).astype(np.int32)
        if len(points) == 0:
            continue
        color = PART_COLORS.get(part.color, TEXT)
        fresh = now - part.added_at < HIGHLIGHT_SECONDS
        if len(points) > 1:
            cv2.polylines(video, [points], False, (0, 0, 0), 6 if fresh else 5, cv2.LINE_AA)
            cv2.polylines(video, [points], False, ACCENT if fresh else color, 3 if fresh else 2, cv2.LINE_AA)
        for (x, y), sure in zip(points, part.sure):
            cv2.circle(video, (int(x), int(y)), ring + 1, (0, 0, 0), 3, cv2.LINE_AA)
            cv2.circle(video, (int(x), int(y)), ring, TEXT if sure else WARN, 2, cv2.LINE_AA)
        if fresh or show_grid:
            top = points[points[:, 1].argmin()]
            _text(video, part.label, (top[0] + ring + 4, top[1] - ring - 2), 0.45, ACCENT if fresh else TEXT)


def _draw_banner(video: np.ndarray, view: View, still: bool) -> None:
    width = video.shape[1]
    lines = _wrap(view.status, width - 190, 0.6)[:2]
    next_step = None
    if view.calibrated and view.steps:
        index = view.current_step
        next_step = "Build complete." if index is None else f"Step {index + 1} of {len(view.steps)}: {view.steps[index].text}"
    height = 18 + 26 * len(lines) + (28 if next_step else 0)
    shade = video[:height].astype(np.float32) * 0.35
    video[:height] = shade.astype(np.uint8)
    y = 30
    for line in lines:
        _text(video, line, (14, y), 0.6, TONES.get(view.tone, TEXT), 1, outline=False)
        y += 26
    if next_step:
        _text(video, next_step, (14, y + 2), 0.6, ACCENT, 1, outline=False)
    if view.busy == "calibrate":
        chip, color = "FINDING BOARD", ACCENT
    elif view.busy:
        chip, color = "READING", ACCENT
    elif still:
        chip, color = "STILL", GOOD
    else:
        chip, color = "MOVING", WARN
    size = cv2.getTextSize(chip, FONT, 0.55, 2)[0]
    x = width - size[0] - 24
    cv2.rectangle(video, (x - 10, 12), (width - 14, 20 + size[1] + 10), color, 2, cv2.LINE_AA)
    _text(video, chip, (x, 20 + size[1]), 0.55, color, 2, outline=False)


_STEP_MARKS = {"done": GOOD, "fail": BAD, "check": WARN, "unsure": WARN, "todo": MUTED}


def _draw_panel(panel: np.ndarray, view: View, focus: str) -> None:
    width = panel.shape[1] - 40
    footer_top = panel.shape[0] - 74
    y = 36

    def line(text, color=TEXT, scale=0.5, thickness=1, indent=0, gap=22) -> bool:
        nonlocal y
        for part in _wrap(text, width - indent, scale, thickness):
            if y > footer_top - 10:
                return False
            _text(panel, part, (20 + indent, y), scale, color, thickness, outline=False)
            y += gap
        return True

    def heading(text) -> None:
        nonlocal y
        y += 12
        line(text, ACCENT, 0.5, 1, gap=24)

    line("WORKBENCH VISION", ACCENT, 0.7, 2, gap=30)
    if not view.calibrated:
        line("Not calibrated yet.", MUTED)
    for text in view.summary:
        line(text, MUTED)
    for warning in view.warnings:
        line(warning, WARN, 0.45, gap=19)

    if view.steps:
        done = sum(step.status == "done" for step in view.steps)
        heading(f"BUILD: {view.build.upper()}  ({done}/{len(view.steps)} done)")
        current = view.current_step
        for index, step in enumerate(view.steps):
            if y > footer_top - 10:
                break
            color = _STEP_MARKS.get(step.status, MUTED)
            centre = (28, y - 5)
            if step.status == "done":
                cv2.circle(panel, centre, 6, color, -1, cv2.LINE_AA)
            elif step.status == "unsure" or index == current:
                cv2.circle(panel, centre, 6, ACCENT if step.status == "todo" else color, 2, cv2.LINE_AA)
            else:
                cv2.circle(panel, centre, 6, MUTED, 1, cv2.LINE_AA)
            text_color = TEXT if index == current or step.status == "unsure" else (MUTED if step.status != "done" else (200, 200, 200))
            line(f"{index + 1}. {step.text}", text_color, 0.48, indent=22, gap=21)
            if step.reason and step.status in ("fail", "check", "unsure"):
                line(step.reason, color, 0.44, indent=22, gap=19)

    if view.calibrated:
        heading(f"ON THE BOARD ({len(view.parts)})")
        if not view.parts:
            line("Nothing yet.", MUTED)
        for shown, part in enumerate(view.parts):
            if y > footer_top - 40 and shown < len(view.parts) - 1:
                line(f"... and {len(view.parts) - shown} more", MUTED)
                break
            cv2.rectangle(panel, (22, y - 11), (32, y - 1), PART_COLORS.get(part.color, TEXT), -1)
            line(part.label, TEXT if all(part.sure) else WARN, 0.48, indent=20, gap=21)

    if view.events:
        heading("LOG")
        for event in view.events:
            if not line(event, MUTED, 0.44, gap=19):
                break

    cv2.line(panel, (20, footer_top), (panel.shape[1] - 20, footer_top), (70, 70, 70), 1)
    keys = [
        "C calibrate   Space read now   U undo",
        f"{'N accept step   ' if view.steps else ''}G grid   F focus: {focus}",
        "S screenshot   Q quit",
    ]
    for number, text in enumerate(keys):
        _text(panel, text, (20, footer_top + 22 + number * 19), 0.45, MUTED, outline=False)


def render(
    frame: np.ndarray,
    view: View,
    *,
    show_grid: bool = False,
    still: bool = False,
    focus: str = "auto",
    now: float | None = None,
    video_height: int = VIDEO_HEIGHT,
) -> np.ndarray:
    """The window's picture: the camera with the board drawn over it, and a side panel."""
    now = time.monotonic() if now is None else now
    scale = video_height / frame.shape[0]
    video = cv2.resize(frame, (round(frame.shape[1] * scale), video_height), interpolation=cv2.INTER_AREA)
    _draw_board(video, view, scale, show_grid, now)
    _draw_banner(video, view, still)
    height = max(video_height, MIN_PANEL_HEIGHT)
    panel = np.full((height, PANEL_WIDTH, 3), PANEL_BG, np.uint8)
    _draw_panel(panel, view, focus)
    canvas = np.zeros((height, video.shape[1] + PANEL_WIDTH, 3), np.uint8)
    canvas[: video.shape[0], : video.shape[1]] = video
    canvas[:, video.shape[1] :] = panel
    return canvas


# The camera.


def open_source(source: str, width: int = 1920, height: int = 1080) -> cv2.VideoCapture:
    """A camera by number, or a video file or stream URL."""
    if not str(source).isdigit():
        return cv2.VideoCapture(str(source))
    index = int(source)
    # On Windows, DirectShow opens quickly and honours the settings below. Media Foundation is
    # the fallback.
    backends = (cv2.CAP_DSHOW, cv2.CAP_MSMF) if sys.platform == "win32" else (cv2.CAP_ANY,)
    capture = cv2.VideoCapture()
    for backend in backends:
        capture = cv2.VideoCapture(index, backend)
        if capture.isOpened():
            break
    # Most webcams only send full resolution as MJPG. This must be asked for before the size.
    capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    return capture


def list_cameras(count: int = 5, snapshots: Path | None = None) -> list[tuple[int, int, int]]:
    """(index, width, height) of each camera that sends a picture, saving one from each if asked."""
    found = []
    for index in range(count):
        capture = open_source(str(index))
        if capture.isOpened():
            # The first few pictures from a webcam are often dark while its exposure settles.
            frame = None
            for _ in range(10):
                ok, picture = capture.read()
                if ok and picture is not None:
                    frame = picture
            if frame is not None:
                found.append((index, frame.shape[1], frame.shape[0]))
                if snapshots is not None:
                    snapshots.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(snapshots / f"camera_{index}.jpg"), frame)
        capture.release()
    return found


def run(
    source: str,
    vision: BenchVision,
    *,
    build: str | None = None,
    save: str | None = None,
    out: str | None = None,
    headless: bool = False,
    width: int = 1920,
    height: int = 1080,
    log: Callable[[str], None] = print,
) -> dict | None:
    """Watch a camera or video file until it ends or the window is closed. Returns the final scan."""
    capture = open_source(source, width, height)
    if not capture.isOpened():
        log(f"Couldn't open video source {source}. Try `benchvision cameras` to list the cameras.")
        return None
    is_file = not str(source).isdigit() and Path(source).exists()
    fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
    if not is_file:
        log(
            f"Camera {source}: {round(capture.get(cv2.CAP_PROP_FRAME_WIDTH))}x"
            f"{round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))}. Press Q in the window to quit."
        )
    session = LiveSession(vision, build=build, save_dir=save, out_dir=out, log=log)
    show_grid = False
    focus = "auto"
    canvas = None
    failures = 0
    index = 0
    started = time.monotonic()
    if not headless:
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)

    def show(frame: np.ndarray) -> int:
        nonlocal canvas
        canvas = render(frame, session.view, show_grid=show_grid, still=session.gate.still, focus=focus)
        cv2.imshow(WINDOW, canvas)
        return cv2.waitKey(1) & 0xFF

    try:
        while True:
            try:
                ok, frame = capture.read()
            except KeyboardInterrupt:
                break
            if not ok or frame is None:
                if is_file:
                    break
                failures += 1
                if failures > CAMERA_GIVE_UP_FRAMES:
                    log("The camera stopped sending pictures.")
                    break
                time.sleep(0.05)
                continue
            failures = 0
            index += 1
            timestamp = index / fps if is_file else time.monotonic() - started
            settled = session.feed(frame, timestamp)
            if headless:
                if is_file and settled:
                    session.wait_idle()
                continue
            key = show(frame)
            # A video file waits for each reading, so every step is seen. The window stays live.
            while is_file and not session.idle() and key == 255:
                key = show(frame)
                time.sleep(0.03)
            if key in (ord("q"), 27) or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key == ord("c"):
                session.submit("calibrate", frame, forced=True)
            elif key == ord(" "):
                session.submit("read" if session.calibrated else "calibrate", frame, forced=True)
            elif key == ord("u"):
                session.submit("undo")
            elif key == ord("n") and session.expected:
                session.submit("accept")
            elif key == ord("g"):
                show_grid = not show_grid
            elif key == ord("f") and not is_file:
                wanted = "locked" if focus == "auto" else "auto"
                if capture.set(cv2.CAP_PROP_AUTOFOCUS, 0 if wanted == "locked" else 1):
                    focus = wanted
                    session.note(f"Focus {'locked' if wanted == 'locked' else 'back on automatic'}.")
                else:
                    session.note("This camera doesn't let its focus be locked from here.", "warn")
            elif key == ord("s") and canvas is not None:
                folder = Path(out or "out/live")
                folder.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                cv2.imwrite(str(folder / f"screenshot-{stamp}.png"), canvas)
                cv2.imwrite(str(folder / f"frame-{stamp}.jpg"), frame)
                session.note(f"Saved screenshot-{stamp}.png in {folder}.")
    finally:
        capture.release()
        session.wait_idle(timeout=60)
        result = session.scan() if session.calibrated else None
        session.close()
        if not headless:
            cv2.destroyAllWindows()
    return result
