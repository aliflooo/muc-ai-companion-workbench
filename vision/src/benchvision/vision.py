"""The module's main interface: feed it settled frames, ask it what's on the board."""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from . import changes
from .changes import Blob, Geometry, HoleReader
from .gridfind import DEFAULT_HFOV_DEG, GridRectifier
from .layout import BOARD_TOP, PITCH, UNO_HEADERS, Workspace
from .rectify import AlignedFrame, Calibration, MarkersNotFound, Rectifier
from .state import BoardState, Lead, Part

BLOCKED_AREA_FRACTION = 0.2
REMOVAL_THRESHOLD = 0.6
REMOVAL_OVERLAP = 0.3
MIN_UNKNOWN_MM2 = 8.0
WATCH_BOARD_MARGIN_MM = 4.0
WATCH_HEADER_MARGIN_MM = 5.0
UNDO_LIMIT = 20


@dataclass
class Observation:
    """What one settled frame added to or removed from the board."""

    added: list[Part] = field(default_factory=list)
    removed: list[Part] = field(default_factory=list)
    blocked: bool = False  # something large is in the way, so nothing was updated
    message: str = ""


class BenchVision:
    """Reads the board from a camera feed.

    With no arguments it needs no mat: the board and Uno are found wherever they are. Pass
    a Workspace to use the printed mat instead, or `board` ("half" or "full") to skip
    detecting the board's size.
    """

    def __init__(
        self,
        ws: Workspace | None = None,
        px_per_mm: float = 10.0,
        board: str | None = None,
        hfov_deg: float = DEFAULT_HFOV_DEG,
    ) -> None:
        self.ws = ws
        self.px_per_mm = px_per_mm
        self.rectifier = Rectifier(ws, px_per_mm) if ws is not None else GridRectifier(px_per_mm, board, hfov_deg)
        self.state = BoardState(ws) if ws is not None else None
        self.reader: HoleReader | None = None
        self.baseline: np.ndarray | None = None
        self.previous: np.ndarray | None = None
        self.last: AlignedFrame | None = None
        self.camera_height_mm = 300.0
        self.marker_mask: np.ndarray | None = None
        self.watch: np.ndarray | None = None
        self._history: list[tuple[np.ndarray, BoardState]] = []
        self._black: np.ndarray | None = None  # dark pixels in the view being read, worked out once

    def calibrate(self, empty_board_frame: np.ndarray) -> Calibration:
        calibration = self.rectifier.calibrate(empty_board_frame)
        self.ws = self.rectifier.ws
        self.reader = HoleReader(self.rectifier.terminal_positions(), self.px_per_mm)
        self.marker_mask = self.rectifier.marker_mask()
        aligned = self.rectifier.align(empty_board_frame)
        self.watch = self._watch_area(aligned.view.shape[:2])
        self.baseline = aligned.view
        self.previous = aligned.view
        self.last = aligned
        self.state = BoardState(self.ws)
        self._history = []
        if calibration.camera_height_mm is not None:
            self.camera_height_mm = calibration.camera_height_mm
        # How much larger the board looks than the mat reveals how close the camera is.
        elif calibration.board_scale > 1.005:
            self.camera_height_mm = float(
                np.clip(BOARD_TOP * calibration.board_scale / (calibration.board_scale - 1) - BOARD_TOP, 80, 3000)
            )
        return calibration

    def observe(self, settled_frame: np.ndarray) -> Observation:
        """Compare a settled frame against the last one and update the board state."""
        if self.previous is None or self.reader is None:
            raise RuntimeError("Calibrate on an empty board first.")
        try:
            aligned = self.rectifier.align(settled_frame)
        except MarkersNotFound as error:
            return Observation(blocked=True, message=str(error))
        self.last = aligned
        if aligned.uno_motion is not None:
            self._follow_uno(aligned.uno_motion)

        mask = changes.change_mask(self.previous, aligned.view, self.px_per_mm) & ~self.marker_mask & self.watch
        if mask[self.watch].mean() > BLOCKED_AREA_FRACTION:
            return Observation(blocked=True, message="Too much of the view changed. A hand may be in the way.")

        blobs = changes.find_blobs(mask, aligned.view, self.px_per_mm)
        changes.mark_cut_off(blobs, self.watch, self.px_per_mm)
        blobs = changes.merge_pieces(blobs, aligned.view, self.px_per_mm)
        before = (self.previous, self.state.copy())
        observation = Observation()
        geometry = Geometry(aligned.nadir, aligned.camera_height_mm or self.camera_height_mm)
        covered, still_open = self.reader.compare(self.previous, aligned.view)
        still_different = changes.change_mask(self.baseline, aligned.view, self.px_per_mm) if blobs else None
        self._black = None
        for blob in blobs:
            fraction = changes.removal_fraction(blob, still_different)
            if fraction > REMOVAL_THRESHOLD:
                removed = self._remove_matching(blob)
                if removed:
                    observation.removed.append(removed)
                continue
            part = self._add_part(blob, aligned.view, covered, still_open, geometry)
            if part:
                observation.added.append(part)
        self._history = [*self._history, before][-UNDO_LIMIT:]
        self.previous = aligned.view
        return observation

    def undo(self) -> bool:
        """Forget the last reading, so the next frame is compared with the one before it.

        Use it when a reading was wrong: fix the part if need be, then observe again.
        Returns False if there's nothing to undo.
        """
        if not self._history:
            return False
        self.previous, self.state = self._history.pop()
        return True

    def _watch_area(self, shape: tuple[int, int]) -> np.ndarray:
        """Where changes count: the breadboard and the Uno's headers.

        The desk, the Uno's circuit board and the USB cable can't hold parts, and they look
        different whenever the camera shifts, since they don't lie on the breadboard's surface.
        """
        s = self.px_per_mm
        positions = self.rectifier.terminal_positions()
        board = np.array([p for tid, p in positions.items() if not tid.startswith("uno:")])
        area = np.zeros(shape, np.uint8)
        low = np.floor(board.min(axis=0) - WATCH_BOARD_MARGIN_MM * s).astype(int)
        high = np.ceil(board.max(axis=0) + WATCH_BOARD_MARGIN_MM * s).astype(int)
        cv2.rectangle(area, tuple(low), tuple(high), 1, -1)
        thickness = round(2 * WATCH_HEADER_MARGIN_MM * s)
        for first, last in UNO_HEADERS:
            a, b = positions.get(f"uno:{first}"), positions.get(f"uno:{last}")
            if a is not None and b is not None:
                cv2.line(area, tuple(np.round(a).astype(int)), tuple(np.round(b).astype(int)), 1, thickness)
        return area.astype(bool)

    def _follow_uno(self, motion: np.ndarray) -> None:
        """The Uno moved: move its pins, and move it in the earlier views too, so it doesn't look like a change."""
        self.reader.move(self.rectifier.terminal_positions())
        self.watch = self._watch_area(self.watch.shape)
        footprint = self.rectifier.uno_footprint()
        size = (footprint.shape[1], footprint.shape[0])
        for name in ("previous", "baseline"):
            before = getattr(self, name)
            shifted = cv2.warpAffine(before, motion[:2], size, flags=cv2.INTER_LINEAR)
            setattr(self, name, np.where(footprint[..., None], shifted, before))

    def _remove_matching(self, blob: Blob) -> Part | None:
        best, best_overlap = None, 0.0
        for part in self.state.parts.values():
            if part.mask is None:
                continue
            overlap = float((part.mask & blob.mask).sum()) / max(float(part.mask.sum()), 1.0)
            if overlap > best_overlap:
                best, best_overlap = part, overlap
        if best is None or best_overlap < REMOVAL_OVERLAP:
            return None
        self.state.remove(best.id)
        return best

    def _free_terminals(self) -> np.ndarray:
        free = np.ones(len(self.reader.ids), bool)
        for at in self.state.occupied:
            free[self.reader.index[at]] = False
        return free

    def _add_part(self, blob, view, covered, still_open, geometry) -> Part | None:
        type_, type_conf = changes.classify(blob)
        free = self._free_terminals()
        reader = self.reader
        if type_ == "unknown" and blob.area_mm2 < MIN_UNKNOWN_MM2:
            return None
        if type_ in ("resistor", "unknown"):
            indices, conf = changes.place_two_ended(blob, reader, covered, free)
            confidences = [conf] * len(indices)
        elif type_ == "led":
            indices, conf = changes.place_led(blob, reader, free, geometry)
            confidences = [conf] * len(indices)
        elif type_ == "button":
            indices, conf = changes.place_button(blob, reader, free, geometry)
            confidences = [conf] * len(indices)
        else:
            indices, confidences = self._place_wire(blob, view, free, still_open, geometry)
        if not indices:
            return None
        leads = [Lead(reader.ids[i], c) for i, c in zip(indices, confidences)]
        return self.state.add(type_, blob.color, leads, type_conf, blob.mask)

    def _place_wire(self, blob, view, free, still_open, geometry) -> tuple[list[int], list[float]]:
        is_uno = np.array([tid.startswith("uno:") for tid in self.reader.ids])
        if self._black is None:
            self._black = changes.black_mask(view)
        context = changes.WireContext(self._black, self.reader, free, still_open, is_uno, geometry)
        indices, confidences = [], []
        for end in blob.ends:
            index, confidence = changes.locate_wire_end(end, blob, context, indices[0] if indices else None)
            if index is None:
                return [], []
            indices.append(index)
            confidences.append(confidence)
        # A jumper from one Uno pin to another is rare. A "wire" with both ends on the Uno is far
        # likelier to be a header's edge looking shifted because the camera moved.
        if all(self.reader.ids[i].startswith("uno:") for i in indices):
            return [], []
        return indices, confidences

    def scan(self) -> dict:
        """Everything currently believed to be on the board, as plain JSON."""
        return self.state.to_json()

    def verify(self, expected: dict) -> dict:
        """Check one expected part. See BoardState.verify."""
        return self.state.verify(expected)

    def overlay(self) -> np.ndarray:
        """The latest flattened view with the hole grid and detected parts drawn on it."""
        if self.last is None:
            raise RuntimeError("Calibrate on an empty board first.")
        canvas = self.last.view.copy()
        positions = self.rectifier.terminal_positions()
        pitch_px = PITCH * self.px_per_mm
        for tid, point in positions.items():
            color = (0, 170, 255) if tid.startswith("uno:") else (0, 200, 0)
            cv2.circle(canvas, tuple(np.round(point).astype(int)), max(2, round(pitch_px * 0.14)), color, 1, cv2.LINE_AA)
        rows = self.ws.board.rows
        rails = [tid for tid in positions if tid.endswith(":1") and tid[0] in "TB" and tid[1] in "+-"]
        for tid in ("a1", "j1", f"a{rows}", f"j{rows}", "uno:D13", "uno:A0", "uno:5V", *rails):
            if tid in positions:
                x, y = np.round(positions[tid]).astype(int)
                for color, thickness in (((255, 255, 255), 4), ((0, 0, 0), 1)):
                    cv2.putText(canvas, tid, (int(x) + 8, int(y) - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, thickness, cv2.LINE_AA)
        for part in self.state.parts.values():
            points = [positions[lead.at] for lead in part.leads]
            for a, b in zip(points, points[1:]):
                cv2.line(canvas, tuple(np.round(a).astype(int)), tuple(np.round(b).astype(int)), (255, 0, 255), 2, cv2.LINE_AA)
            for lead, point in zip(part.leads, points):
                center = tuple(np.round(point).astype(int))
                good = lead.conf >= 0.5
                cv2.circle(canvas, center, round(pitch_px * 0.45), (255, 0, 255) if good else (0, 0, 255), 2, cv2.LINE_AA)
                cv2.putText(canvas, lead.at, (center[0] + 8, center[1] - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 255), 1, cv2.LINE_AA)
        return canvas
