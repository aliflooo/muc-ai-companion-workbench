"""Flatten camera frames so every hole and pin lands at a known pixel.

The markers give a first homography, but they lie on the mat while the holes are about
10 mm higher, so with a close camera the holes appear shifted. Calibration therefore
finds the hole grid itself on an empty board and corrects for that shift. Later frames
are registered against that empty-board view.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .layout import PITCH, UNO_HEADERS, UNO_PINS, Workspace
from .mat import ARUCO_DICT

MIN_MARKERS = 2
UNO_MIN_SCORE = 0.3
BOARD_MIN_MATCH = 0.9
EDGE_ROW_MIN_MATCH = 0.5
SEARCH_PADDING_MM = 25.0
MAX_BELIEVABLE_BOARD_SCALE = 1.1
MAX_TRACK_SHIFT_PITCHES = 2.0


class MarkersNotFound(RuntimeError):
    """Too few mat markers are visible to locate the workspace."""


@dataclass
class Calibration:
    correction: np.ndarray
    uno_transform: np.ndarray  # 2x3, Uno mm -> view px
    markers_seen: int
    holes_matched: float  # fraction of main-grid holes found
    residual_px: float  # RMS distance between found holes and the fitted grid
    board_scale: float  # board size relative to the mat, 1.0 means no parallax
    uno_score: float
    warnings: list[str] = field(default_factory=list)
    camera_height_mm: float | None = None  # known directly when there's no mat
    orientation_confident: bool = True


@dataclass
class AlignedFrame:
    view: np.ndarray
    homography: np.ndarray  # camera image -> view px
    nadir: np.ndarray  # view px directly below the camera, assuming it points straight down
    markers_seen: int
    shift_px: float  # correction applied by registering against the reference
    tracking_ok: bool
    camera_height_mm: float | None = None
    uno_motion: np.ndarray | None = None  # 3x3, how the Uno moved in view px since the last frame


def hole_response(gray: np.ndarray, px_per_mm: float) -> np.ndarray:
    """High where there is a small dark spot, such as an open breadboard hole."""
    size = max(3, round(2.2 * px_per_mm)) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (size, size))
    return cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel).astype(np.float32)


def _apply(affine: np.ndarray, points: np.ndarray) -> np.ndarray:
    return points @ affine[:, :2].T + affine[:, 2]


def _to_3x3(affine: np.ndarray) -> np.ndarray:
    return np.vstack([affine, [0.0, 0.0, 1.0]])


def _sample(image: np.ndarray, points: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    xs = np.round(points[:, 0]).astype(int)
    ys = np.round(points[:, 1]).astype(int)
    inside = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
    values = np.zeros(len(points), np.float32)
    values[inside] = image[ys[inside], xs[inside]]
    return values


def _render_points(points: np.ndarray, zoom: float, angle_deg: float, radius: float):
    """Draw dots at the given mm positions. Returns the image and a mm -> image affine."""
    angle = np.deg2rad(angle_deg)
    rot = zoom * np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    moved = points @ rot.T
    pad = 2.5 * PITCH * zoom
    low = moved.min(axis=0) - pad
    size = np.ceil(moved.max(axis=0) - low + pad).astype(int)
    template = np.zeros((size[1], size[0]), np.float32)
    for x, y in moved - low:
        center = (round(float(x) * 8), round(float(y) * 8))
        cv2.circle(template, center, round(radius * 8), 1.0, -1, cv2.LINE_AA, shift=3)
    template = cv2.GaussianBlur(template, (0, 0), 0.8)
    return template, np.column_stack([rot, -low])


def _best_match(image, points, px_per_mm, factor, scales, angles, radius_mm, window=None):
    """Slide dot templates over the image. Returns (score, scale, angle, mm -> view px affine).

    window limits the search to (left, top, right, bottom) of the image, in view px,
    around where the template's mm origin is expected, given as (x, y, margin).
    """
    small = cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
    best = (-2.0, 1.0, 0.0, None)
    for scale in scales:
        zoom = scale * px_per_mm * factor
        for angle in angles:
            template, affine = _render_points(points, zoom, angle, radius_mm * px_per_mm * factor)
            left, top, region = 0, 0, small
            if window is not None:
                x, y, margin = (v * factor for v in window)
                left = int(max(0, x + affine[0, 2] - margin))
                top = int(max(0, y + affine[1, 2] - margin))
                right = int(min(small.shape[1], x + affine[0, 2] + template.shape[1] + margin))
                bottom = int(min(small.shape[0], y + affine[1, 2] + template.shape[0] + margin))
                region = small[top:bottom, left:right]
            if template.shape[0] > region.shape[0] or template.shape[1] > region.shape[1]:
                continue
            scores = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
            _, value, _, location = cv2.minMaxLoc(scores)
            if value > best[0]:
                found = affine.copy()
                found[:, 2] += (location[0] + left, location[1] + top)
                best = (value, scale, angle, found / factor)
    return best


def _search_coarse_to_fine(image, points, px_per_mm, scale_range, angle_range, radius_mm, window=None):
    """Quick wide search at low resolution, then a closer look around the best result."""
    scales = np.arange(scale_range[0], scale_range[1] + 1e-6, 0.04)
    angles = np.arange(-angle_range, angle_range + 1e-6, 2.0)
    _, scale, angle, _ = _best_match(image, points, px_per_mm, 0.25, scales, angles, radius_mm, window)
    scales = np.arange(scale - 0.03, scale + 0.03 + 1e-6, 0.01)
    angles = np.arange(angle - 1.5, angle + 1.5 + 1e-6, 0.5)
    score, _, _, affine = _best_match(image, points, px_per_mm, 0.5, scales, angles, radius_mm, window)
    return score, affine


def _search_grid(response: np.ndarray, points: np.ndarray, px_per_mm: float) -> np.ndarray:
    """Try a range of rotations and scales. Returns the best board mm -> view px affine."""
    _, affine = _search_coarse_to_fine(response, points, px_per_mm, (0.88, 1.2), 6.0, radius_mm=0.55)
    if affine is None:
        raise RuntimeError("The breadboard is too large to fit in the mat view.")
    return affine


def _snap_to_grid_ends(response: np.ndarray, points: np.ndarray, affine: np.ndarray) -> np.ndarray:
    """Fix off-by-one errors by testing whole-pitch shifts. Holes end at the grid's edges."""
    tolerant = cv2.dilate(response, np.ones((5, 5), np.uint8))
    best_score, best = -1.0, affine
    for rows in range(-2, 3):
        for columns in range(-1, 2):
            shifted = points + np.array([rows * PITCH, columns * PITCH])
            score = float(_sample(tolerant, _apply(affine, shifted)).mean())
            if score > best_score:
                best_score = score
                best = affine.copy()
                best[:, 2] = _apply(affine, np.array([[rows * PITCH, columns * PITCH]]))[0]
    return best


def _hole_centres(response: np.ndarray, points: np.ndarray, affine: np.ndarray, px_per_mm: float) -> np.ndarray:
    """Centres of dark spots of about the right size."""
    samples = _sample(cv2.dilate(response, np.ones((5, 5), np.uint8)), _apply(affine, points))
    threshold = max(8.0, 0.4 * float(np.percentile(samples, 75)))
    mask = (response > threshold).astype(np.uint8)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask)
    area = stats[1:count, cv2.CC_STAT_AREA] / px_per_mm**2
    keep = (area > 0.15) & (area < 5.0)
    return centroids[1:count][keep]


def _end_rows_found(response, points, affine, px_per_mm) -> float:
    """Worst match fraction of the first and last rows. A low value means off by a row."""
    centres = _hole_centres(response, points, affine, px_per_mm)
    if len(centres) == 0:
        return 0.0
    predicted = _apply(affine, points)
    distances = np.linalg.norm(predicted[:, None, :] - centres[None, :, :], axis=2).min(axis=1)
    near = distances < 0.3 * PITCH * np.linalg.norm(affine[:, 0])
    first = points[:, 0] <= points[:, 0].min() + 1e-6
    last = points[:, 0] >= points[:, 0].max() - 1e-6
    return float(min(near[first].mean(), near[last].mean()))


def _refine_grid(response: np.ndarray, points: np.ndarray, affine: np.ndarray, px_per_mm: float):
    """Tighten the fit against individual holes. Returns affine, match fraction, residual."""
    centres = _hole_centres(response, points, affine, px_per_mm)
    pitch_px = PITCH * np.linalg.norm(affine[:, 0])
    matched_fraction, residual = 0.0, float("inf")
    if len(centres) < 6:
        return affine, matched_fraction, residual
    for radius in (0.45, 0.4, 0.3, 0.25, 0.25):
        predicted = _apply(affine, points)
        distances = np.linalg.norm(predicted[:, None, :] - centres[None, :, :], axis=2)
        nearest = distances.argmin(axis=1)
        close = distances[np.arange(len(points)), nearest] < radius * pitch_px
        if close.sum() < 6:
            break
        fitted, _ = cv2.estimateAffine2D(
            points[close].astype(np.float32),
            centres[nearest[close]].astype(np.float32),
            method=cv2.RANSAC,
            ransacReprojThreshold=2.0,
        )
        if fitted is None:
            break
        affine = fitted
        errors = np.linalg.norm(_apply(affine, points[close]) - centres[nearest[close]], axis=1)
        matched_fraction = float(close.mean())
        residual = float(np.sqrt((errors**2).mean()))
    return affine, matched_fraction, residual


def _locate_uno(gray: np.ndarray, ws: Workspace, px_per_mm: float) -> tuple[np.ndarray, float]:
    """Find the Uno by its black header strips. Returns Uno mm -> view px and a match score."""
    strips = []
    for first, last in UNO_HEADERS:
        start = np.array(UNO_PINS[first][:2])
        end = np.array(UNO_PINS[last][:2])
        steps = max(2, round(np.linalg.norm(end - start) / (PITCH / 2)))
        strips.extend(start + (end - start) * t for t in np.linspace(0, 1, steps + 1))
    points = np.array(strips)

    dark = np.clip(120.0 - gray.astype(np.float32), 0, None)
    window = (ws.uno_xy[0] * px_per_mm, ws.uno_xy[1] * px_per_mm, 25 * px_per_mm)
    score, affine = _search_coarse_to_fine(dark, points, px_per_mm, (0.94, 1.1), 8.0, radius_mm=1.3, window=window)
    if affine is None:
        return _nominal_uno(ws, px_per_mm), 0.0
    return affine, float(score)


def _nominal_uno(ws: Workspace, px_per_mm: float) -> np.ndarray:
    return np.array(
        [[px_per_mm, 0.0, ws.uno_xy[0] * px_per_mm], [0.0, px_per_mm, ws.uno_xy[1] * px_per_mm]]
    )


class Rectifier:
    def __init__(self, ws: Workspace, px_per_mm: float = 10.0) -> None:
        self.ws = ws
        self.px_per_mm = px_per_mm
        self.view_size = (round(ws.width * px_per_mm), round(ws.height * px_per_mm))
        dictionary = cv2.aruco.getPredefinedDictionary(ARUCO_DICT)
        parameters = cv2.aruco.DetectorParameters()
        parameters.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        self._detector = cv2.aruco.ArucoDetector(dictionary, parameters)
        self._marker_corners = {
            marker_id: np.array(
                [[x, y], [x + ws.marker_size, y], [x + ws.marker_size, y + ws.marker_size], [x, y + ws.marker_size]],
                np.float32,
            )
            for marker_id, x, y in ws.markers
        }
        self._grid_points = np.array(
            [(t.x - ws.board_xy[0], t.y - ws.board_xy[1]) for t in ws.main_grid()], np.float64
        )
        self.calibration: Calibration | None = None
        self.reference: np.ndarray | None = None
        self._last_marker_h: np.ndarray | None = None

    def marker_homography(self, frame: np.ndarray) -> tuple[np.ndarray, int]:
        """Camera image -> mat view px, from whichever markers are visible."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        corners, ids, _ = self._detector.detectMarkers(gray)
        image_points, mat_points = [], []
        seen = 0
        if ids is not None:
            for found, marker_id in zip(corners, ids.flatten()):
                if int(marker_id) in self._marker_corners:
                    image_points.append(found.reshape(4, 2))
                    mat_points.append(self._marker_corners[int(marker_id)] * self.px_per_mm)
                    seen += 1
        if seen < MIN_MARKERS:
            raise MarkersNotFound(f"Found {seen} mat markers, need at least {MIN_MARKERS}.")
        homography, _ = cv2.findHomography(
            np.concatenate(image_points), np.concatenate(mat_points), cv2.RANSAC, 4.0
        )
        if homography is None:
            raise MarkersNotFound("The visible markers don't fit the mat layout.")
        return homography, seen

    def calibrate(self, frame: np.ndarray) -> Calibration:
        """Locate the hole grid and the Uno. The board should be empty, with no hands in view."""
        marker_h, seen = self.marker_homography(frame)
        s = self.px_per_mm
        # Search a wider canvas, so a board that looks larger than expected stays in view.
        pad = SEARCH_PADDING_MM * s
        padded = np.array([[1.0, 0.0, pad], [0.0, 1.0, pad], [0.0, 0.0, 1.0]])
        canvas = (round(self.view_size[0] + 2 * pad), round(self.view_size[1] + 2 * pad))
        flat = cv2.warpPerspective(frame, padded @ marker_h, canvas, flags=cv2.INTER_LINEAR)
        response = hole_response(cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY), s)

        affine = _search_grid(response, self._grid_points, s)
        affine = _snap_to_grid_ends(response, self._grid_points, affine)
        affine, matched, residual = _refine_grid(response, self._grid_points, affine, s)
        affine = _snap_to_grid_ends(response, self._grid_points, affine)
        affine, matched, residual = _refine_grid(response, self._grid_points, affine, s)

        bx, by = self.ws.board_xy
        target = np.array([[s, 0.0, s * bx], [0.0, s, s * by], [0.0, 0.0, 1.0]])
        correction = target @ np.linalg.inv(_to_3x3(affine)) @ padded
        end_rows = _end_rows_found(response, self._grid_points, affine, s)
        board_scale = float(np.linalg.norm(affine[:, 0]) / s)

        homography = correction @ marker_h
        view = cv2.warpPerspective(frame, homography, self.view_size, flags=cv2.INTER_LINEAR)
        gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
        uno_transform, uno_score = _locate_uno(gray, self.ws, s)

        warnings = []
        if matched < BOARD_MIN_MATCH:
            warnings.append(
                f"Only {matched:.0%} of the holes matched. Check that the board is empty, "
                "in focus and lying on its outline, with row 1 on the left."
            )
        if end_rows < EDGE_ROW_MIN_MATCH:
            warnings.append(
                "The first or last row of holes wasn't found, so row numbers may be off by one. "
                "Check the overlay before trusting any readings."
            )
        if board_scale > MAX_BELIEVABLE_BOARD_SCALE:
            warnings.append(
                f"The board looks {board_scale:.2f} times its expected size. Either the camera is very "
                "close or the mat was printed too small: check that its bar measures 50 mm."
            )
        if uno_score < UNO_MIN_SCORE:
            uno_transform = _nominal_uno(self.ws, s)
            warnings.append("Couldn't find the Uno's headers, so its pins use the outline position.")

        self.calibration = Calibration(
            correction=correction,
            uno_transform=uno_transform,
            markers_seen=seen,
            holes_matched=matched,
            residual_px=residual,
            board_scale=board_scale,
            uno_score=uno_score,
            warnings=warnings,
        )
        self.reference = gray
        self._last_marker_h = marker_h
        return self.calibration

    def terminal_positions(self) -> dict[str, np.ndarray]:
        """View pixel of every hole and pin, after calibration."""
        if self.calibration is None:
            raise RuntimeError("Calibrate on an empty board first.")
        s = self.px_per_mm
        positions: dict[str, np.ndarray] = {}
        for tid, terminal in self.ws.terminals.items():
            if terminal.group == "uno":
                name = tid.split(":", 1)[1]
                local = np.array([UNO_PINS[name][:2]])
                positions[tid] = _apply(self.calibration.uno_transform, local)[0]
            else:
                positions[tid] = np.array([terminal.x * s, terminal.y * s])
        return positions

    def marker_mask(self, margin_mm: float = 2.0) -> np.ndarray:
        """True over the printed markers. They only help alignment and can be covered freely."""
        if self.calibration is None:
            raise RuntimeError("Calibrate on an empty board first.")
        mask = np.zeros((self.view_size[1], self.view_size[0]), np.uint8)
        for corners in self._marker_corners.values():
            centre = corners.mean(axis=0)
            grown = centre + (corners - centre) * (1 + 2 * margin_mm / self.ws.marker_size)
            flat = (grown * self.px_per_mm).reshape(-1, 1, 2).astype(np.float32)
            moved = cv2.perspectiveTransform(flat, self.calibration.correction)
            cv2.fillConvexPoly(mask, moved.astype(np.int32), 1)
        return mask.astype(bool)

    def board_roi(self) -> tuple[int, int, int, int]:
        """(left, top, right, bottom) of the board in view pixels."""
        s = self.px_per_mm
        bx, by = self.ws.board_xy
        return (
            round(bx * s),
            round(by * s),
            round((bx + self.ws.board.width) * s),
            round((by + self.ws.board.height) * s),
        )

    def _registration_shift(self, gray: np.ndarray) -> tuple[np.ndarray, bool]:
        """Translation that lines this view up with the empty-board reference."""
        left, top, right, bottom = self.board_roi()
        reference = self.reference[top:bottom, left:right].astype(np.float32)
        current = gray[top:bottom, left:right].astype(np.float32)
        window = cv2.createHanningWindow((reference.shape[1], reference.shape[0]), cv2.CV_32F)
        (dx, dy), _ = cv2.phaseCorrelate(reference, current, window)
        limit = MAX_TRACK_SHIFT_PITCHES * PITCH * self.px_per_mm
        if max(abs(dx), abs(dy)) > limit:
            return np.zeros(2), False
        return np.array([-dx, -dy]), True

    def align(self, frame: np.ndarray) -> AlignedFrame:
        """Flatten a frame using the calibration. Raises MarkersNotFound if it can't."""
        if self.calibration is None or self.reference is None:
            raise RuntimeError("Calibrate on an empty board first.")
        seen = 0
        try:
            marker_h, seen = self.marker_homography(frame)
            self._last_marker_h = marker_h
        except MarkersNotFound:
            # A hand can hide the markers. Only safe if the camera hasn't moved.
            marker_h = self._last_marker_h
            if marker_h is None:
                raise

        homography = self.calibration.correction @ marker_h
        view = cv2.warpPerspective(frame, homography, self.view_size, flags=cv2.INTER_LINEAR)
        gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
        shift, ok = self._registration_shift(gray)
        if ok and np.linalg.norm(shift) > 0.05:
            homography = np.array([[1, 0, shift[0]], [0, 1, shift[1]], [0, 0, 1.0]]) @ homography
            view = cv2.warpPerspective(frame, homography, self.view_size, flags=cv2.INTER_LINEAR)

        h, w = frame.shape[:2]
        centre = homography @ np.array([w / 2, h / 2, 1.0])
        return AlignedFrame(
            view=view,
            homography=homography,
            nadir=centre[:2] / centre[2],
            markers_seen=seen,
            shift_px=float(np.linalg.norm(shift)),
            tracking_ok=ok,
        )
