"""Find the breadboard from its holes alone, with no printed markers.

A breadboard is a few hundred identical dark squares on an exact 2.54 mm grid, which makes
it its own calibration target. The grid also pins down the plane that matters: the top of
the board, rather than a sheet of paper 10 mm below it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import cv2
import numpy as np

from .layout import BOARDS, COLUMN_OFFSETS, PITCH, BoardSpec, UNO_HEADERS, UNO_PINS, Workspace
from .rectify import (
    AlignedFrame,
    Calibration,
    MarkersNotFound,
    Rectifier,
    UNO_MIN_SCORE,
    _apply,
    _best_match,
    _refine_grid,
    hole_response,
)

DEFAULT_HFOV_DEG = 65.0  # typical webcam or phone main camera, along the image's long edge
MIN_BLOBS = 60
MIN_MATCHED_HOLES = 0.85
MIN_MATCHED_HOLES_TRACKING = 0.4  # parts cover holes, and the reference settles which row is which
MIN_END_ROW_HOLES = 3
WARN_MATCHED_HOLES = 0.9
ORIENTATION_MIN_MARGIN = 0.25
ORIENTATION_MIN_INK = 1.5  # below this, the board has no printed numbers to go on
TRACK_MIN_MATCHED = 0.25
SEARCH_MARGIN_MM = 130.0
VIEW_MARGIN_MM = 30.0
MAX_TRACK_CORRECTION_PITCHES = 1.0
RAIL_MIN_MATCHED = 0.5
UNO_BLACK_LEVEL = 0.3  # headers count as black below this share of the breadboard's brightness
UNO_OFF_FRAME_MM = 45.0
UNO_MIN_ON_HEADER = 0.8
UNO_MIN_VISIBLE = 0.5


class BoardNotFound(MarkersNotFound):
    """No breadboard-shaped grid of holes could be found in the image."""


@dataclass
class GridFit:
    homography: np.ndarray  # image px -> board mm
    spec: BoardSpec
    holes_matched: float
    residual_px: float
    pitch_px: float
    orientation_confident: bool
    rails_measured: bool


def find_hole_blobs(gray: np.ndarray) -> np.ndarray:
    """Centres of the most common size of small, square-ish dark spot."""
    h, w = gray.shape
    smooth = cv2.GaussianBlur(gray, (0, 0), 1.0)
    block = (min(h, w) // 20) | 1
    binary = cv2.adaptiveThreshold(smooth, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, block, 15)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(binary)
    widths = stats[1:count, cv2.CC_STAT_WIDTH].astype(float)
    heights = stats[1:count, cv2.CC_STAT_HEIGHT].astype(float)
    areas = stats[1:count, cv2.CC_STAT_AREA].astype(float)
    centres = centroids[1:count]
    squareish = (
        (areas >= 5)
        & (areas <= (min(h, w) / 12) ** 2)
        & (np.maximum(widths, heights) <= 1.8 * np.minimum(widths, heights))
        & (areas >= 0.5 * widths * heights)
    )
    areas, centres = areas[squareish], centres[squareish]
    if len(areas) < MIN_BLOBS:
        return centres
    # Holes are near-identical, so they form the largest group of similar sizes.
    ordered = np.sort(areas)
    in_band = np.searchsorted(ordered, ordered * 2.5) - np.arange(len(ordered))
    low = ordered[int(in_band.argmax())]
    keep = (areas >= low) & (areas <= low * 2.5)
    return centres[keep]


class _SpatialIndex:
    def __init__(self, points: np.ndarray, cell: float) -> None:
        self.points = points
        self.cell = cell
        self.cells: dict[tuple[int, int], list[int]] = {}
        for index, (x, y) in enumerate(points):
            self.cells.setdefault((int(x // cell), int(y // cell)), []).append(index)

    def nearest(self, query: np.ndarray, radius: float) -> int | None:
        cx, cy = int(query[0] // self.cell), int(query[1] // self.cell)
        best, best_distance = None, radius
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for index in self.cells.get((cx + dx, cy + dy), ()):
                    distance = float(np.hypot(*(self.points[index] - query)))
                    if distance < best_distance:
                        best, best_distance = index, distance
        return best


def _lattice_basis(points: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """The grid's two step vectors, from how neighbouring blobs are arranged."""
    deltas = points[:, None, :] - points[None, :, :]
    distances = np.hypot(deltas[..., 0], deltas[..., 1])
    np.fill_diagonal(distances, np.inf)
    pitch = float(np.median(distances.min(axis=1)))
    near = (distances > 0.7 * pitch) & (distances < 1.3 * pitch)
    angles = np.arctan2(deltas[..., 1][near], deltas[..., 0][near])
    angle = float(np.angle(np.exp(4j * angles).sum()) / 4)
    u = pitch * np.array([np.cos(angle), np.sin(angle)])
    v = pitch * np.array([-np.sin(angle), np.cos(angle)])
    return u, v, pitch


def _label_lattice(points: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """Give blobs integer grid coordinates. Returns (labels, their points, pitch in px)."""
    u, v, pitch = _lattice_basis(points)
    index = _SpatialIndex(points, pitch)
    steps = ((1, 0), (-1, 0), (0, 1), (0, -1))

    def neighbours(i: int) -> list[tuple[tuple[int, int], int]]:
        found = []
        for di, dj in steps:
            other = index.nearest(points[i] + di * u + dj * v, 0.3 * pitch)
            if other is not None:
                found.append(((di, dj), other))
        return found

    connected = [i for i in range(len(points)) if len(neighbours(i)) == 4]
    if not connected:
        raise BoardNotFound("Found dark spots, but none in a regular grid.")
    middle = np.median(points[connected], axis=0)
    seed = connected[int(np.hypot(*(points[connected] - middle).T).argmin())]

    labels: dict[int, tuple[int, int]] = {seed: (0, 0)}
    queue = [seed]
    while queue:
        current = queue.pop()
        for (di, dj), other in neighbours(current):
            if other not in labels:
                labels[other] = (labels[current][0] + di, labels[current][1] + dj)
                queue.append(other)

    # Walking from hole to hole can't cross the centre channel or the rail gaps, so now
    # extend across them with a fitted model of the whole grid, a little further each round.
    for _ in range(12):
        members = np.array(list(labels))
        if len(members) < 8:
            break
        grid = np.array([labels[int(m)] for m in members], np.float32)
        model, _ = cv2.findHomography(grid, points[members].astype(np.float32), cv2.RANSAC, 0.2 * pitch)
        if model is None:
            break
        lattice = _project(np.linalg.inv(model), points)
        rounded = np.round(lattice)
        errors = np.hypot(*(_project(model, rounded) - points).T)
        low, high = grid.min(axis=0) - 6, grid.max(axis=0) + 6
        usable = (errors < 0.22 * pitch) & np.all((rounded >= low) & (rounded <= high), axis=1)
        best_for_cell: dict[tuple[int, int], int] = {}
        for i in np.nonzero(usable)[0]:
            cell = (int(rounded[i, 0]), int(rounded[i, 1]))
            if cell not in best_for_cell or errors[i] < errors[best_for_cell[cell]]:
                best_for_cell[cell] = int(i)
        updated = {i: cell for cell, i in best_for_cell.items()}
        if len(updated) <= len(labels) and set(updated) == set(labels):
            break
        labels = updated
    members = np.array(list(labels))
    return np.array([labels[int(m)] for m in members]), points[members], pitch


def _project(homography: np.ndarray, points: np.ndarray) -> np.ndarray:
    return cv2.perspectiveTransform(points.reshape(-1, 1, 2).astype(np.float64), homography).reshape(-1, 2)


def _main_template(rows: int) -> np.ndarray:
    template = np.zeros((max(COLUMN_OFFSETS.values()) + 1, rows), np.float32)
    template[sorted(COLUMN_OFFSETS.values()), :] = 1
    return template


def _match_board(labels: np.ndarray, specs: list[BoardSpec]):
    """Which board and rotation best explain the grid. Returns (spec, x, y) per label, or None."""
    best_score, best = 0.0, None
    # (i, j) and (j, -i) cover both right-handed ways of laying the grid over the board.
    # A half turn maps the main grid onto itself and is settled later from the printing.
    for x, y in ((labels[:, 0], labels[:, 1]), (labels[:, 1], -labels[:, 0])):
        occupancy = np.zeros((y.max() - y.min() + 1, x.max() - x.min() + 1), np.float32)
        occupancy[y - y.min(), x - x.min()] = 1
        for spec in specs:
            template = _main_template(spec.rows)
            pad_y, pad_x = template.shape
            padded = cv2.copyMakeBorder(occupancy, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_CONSTANT, value=0)
            overlap = cv2.matchTemplate(padded, template, cv2.TM_CCORR)
            _, value, _, location = cv2.minMaxLoc(overlap)
            left, top = location[0] - pad_x, location[1] - pad_y
            inside = occupancy[max(top, 0) : top + pad_y, max(left, 0) : left + pad_x].sum()
            agreement = 2 * value / max(template.sum() + inside, 1.0)
            if value * agreement > best_score:
                best_score = value * agreement
                best = (spec, x - x.min() - left, y - y.min() - top, value / template.sum())
    return best


def _orientation_scores(gray: np.ndarray, homography: np.ndarray, spec: BoardSpec) -> tuple[float, float]:
    """Ink next to the rows that should have printed numbers, for this way up and for a half turn.

    Boards number every fifth row. Turned around, those labels would sit next to different
    rows (5 lands on 26 of 30), so their position gives away which end is row 1.
    """
    s = 10.0
    scale = np.array([[s, 0, 0], [0, s, 0], [0, 0, 1.0]])
    size = (round(spec.width * s), round(spec.height * s))
    flat = cv2.warpPerspective(gray, scale @ homography, size, flags=cv2.INTER_LINEAR)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15))
    ink = cv2.morphologyEx(flat, cv2.MORPH_BLACKHAT, kernel).astype(np.float32)
    _, top_y = spec.hole_xy("j", 1)
    _, bottom_y = spec.hole_xy("a", 1)
    strips = [(top_y - 3.8, top_y - 1.0), (bottom_y + 1.0, bottom_y + 3.8)]
    profile = np.zeros(size[0], np.float32)
    for low, high in strips:
        band = ink[int(low * s) : int(high * s), :]
        if band.size:
            profile += band.mean(axis=0) - np.median(band.mean(axis=0))
    profile = np.clip(profile, 0, None)

    def at_row(row: int) -> float:
        x, _ = spec.hole_xy("a", row)
        return float(profile[int((x - 1.0) * s) : int((x + 1.0) * s)].mean())

    labelled = [row for row in range(5, spec.rows, 5)]
    return float(np.mean([at_row(r) for r in labelled])), float(np.mean([at_row(spec.rows + 1 - r) for r in labelled]))


def _half_turn(spec: BoardSpec) -> np.ndarray:
    return np.array([[-1.0, 0.0, spec.width], [0.0, -1.0, spec.height], [0.0, 0.0, 1.0]])


def _measure_rails(blobs_mm: np.ndarray, spec: BoardSpec) -> tuple[BoardSpec, bool]:
    """Rail placement varies between makers, so read it from the holes that are actually there."""
    best_score, best = 0.0, None
    best_hits = 0
    for gap in np.arange(2.0, 4.51, 0.25):
        for first_row in np.arange(0.5, 5.01, 0.25):
            trial = replace(spec, rail_gap=float(gap), rail_first_row=float(first_row))
            expected = np.array([xy[:2] for xy in trial.holes().values() if xy[3] == "rail"])
            distances = np.hypot(*(expected[:, None, :] - blobs_mm[None, :, :]).transpose(2, 0, 1)).min(axis=1)
            near = distances < 0.3 * PITCH
            hits = int(near.sum())
            # Holes count for more the closer they land, so the best-centred fit wins ties.
            score = float((1 - distances[near] / (0.3 * PITCH)).sum()) if hits else 0.0
            if score > best_score:
                best_score, best, best_hits = score, trial, hits
    total = 4 * spec.rail_holes
    if best is None or best_hits < RAIL_MIN_MATCHED * total:
        return spec, False
    return best, True


def find_board(gray: np.ndarray, board: str | None = None, min_matched: float = MIN_MATCHED_HOLES) -> GridFit:
    """Locate a breadboard in a grayscale image. Raises BoardNotFound if there isn't one.

    Holes are identical, so a grid with an end cut off fits equally well several rows along.
    A board must therefore be whole in the picture unless the caller can settle that itself.
    """
    blobs = find_hole_blobs(gray)
    if len(blobs) < MIN_BLOBS:
        raise BoardNotFound(f"Found only {len(blobs)} hole-like spots. Is the whole board in frame and in focus?")
    labels, points, pitch = _label_lattice(blobs)
    specs = [BOARDS[board]] if board else list(BOARDS.values())
    match = _match_board(labels, specs)
    if match is None:
        raise BoardNotFound("The dark spots don't look like a breadboard.")
    spec, x, y, recall = match
    if recall < min_matched:
        raise BoardNotFound(f"Only {recall:.0%} of the expected holes were found. Is the whole board in frame?")

    offset_to_column = {offset: column for column, offset in COLUMN_OFFSETS.items()}
    on_board = (x >= 0) & (x < spec.rows) & np.isin(y, list(offset_to_column))
    if min_matched >= MIN_MATCHED_HOLES:
        first_row, last_row = (x[on_board] == 0).sum(), (x[on_board] == spec.rows - 1).sum()
        if min(first_row, last_row) < MIN_END_ROW_HOLES:
            raise BoardNotFound("One end of the board seems to be missing. Is the whole board in frame?")
    image_points = points[on_board].astype(np.float32)
    board_points = np.array(
        [spec.hole_xy(offset_to_column[int(b)], int(a) + 1) for a, b in zip(x[on_board], y[on_board])], np.float32
    )
    homography, inliers = cv2.findHomography(image_points, board_points, cv2.RANSAC, 0.2 * pitch)
    if homography is None:
        raise BoardNotFound("Couldn't fit the grid of holes.")
    keep = inliers.ravel().astype(bool)

    # With no other clue, assume row 1 is at the left of the picture (or the top, if upright).
    to_image = np.linalg.inv(homography)
    dx, dy = (_project(to_image, np.array([[20.0, 0.0]])) - _project(to_image, np.array([[0.0, 0.0]])))[0]
    if dx < 0 if abs(dx) >= abs(dy) else dy < 0:
        homography = _half_turn(spec) @ homography

    forward, backward = _orientation_scores(gray, homography, spec)
    margin = (forward - backward) / max(forward + backward, 1e-6)
    confident = abs(margin) >= ORIENTATION_MIN_MARGIN and max(forward, backward) >= ORIENTATION_MIN_INK
    if confident and margin < 0:
        homography = _half_turn(spec) @ homography

    spec, rails_measured = _measure_rails(_project(homography, blobs), spec)

    # How far the holes used land from the grid, in image pixels.
    mapped = _project(homography, image_points[keep])
    corner = np.array(spec.hole_xy("j", 1))
    nearest = np.round((mapped - corner) / PITCH) * PITCH + corner
    residual = float(np.sqrt(((mapped - nearest) ** 2).sum(axis=1).mean())) * pitch / PITCH
    return GridFit(homography, spec, float(keep.sum()) / (spec.rows * 10), residual, pitch, confident, rails_measured)


def estimate_camera(homography: np.ndarray, image_size: tuple[int, int], hfov_deg: float) -> tuple[float, np.ndarray]:
    """Camera height above the board and the board point directly below it, both in mm.

    A single view can't separate distance from zoom, so this relies on a lens angle.
    hfov_deg is measured along the image's long edge.
    """
    width, height = image_size
    focal = (max(width, height) / 2) / np.tan(np.radians(hfov_deg) / 2)
    intrinsics = np.array([[focal, 0, width / 2], [0, focal, height / 2], [0, 0, 1.0]])
    extrinsics = np.linalg.inv(intrinsics) @ np.linalg.inv(homography)
    extrinsics /= (np.linalg.norm(extrinsics[:, 0]) + np.linalg.norm(extrinsics[:, 1])) / 2
    if extrinsics[2, 2] < 0:
        extrinsics = -extrinsics
    r1, r2, t = extrinsics[:, 0], extrinsics[:, 1], extrinsics[:, 2]
    rotation = np.column_stack([r1, r2, np.cross(r1, r2)])
    centre = -rotation.T @ t
    return float(abs(centre[2])), centre[:2]


def _header_angles(dark: np.ndarray, px_per_mm: float) -> list[float]:
    """Directions of black strips about the size of a header, in degrees (either way round)."""
    mask = (dark > 0).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    angles: list[float] = []
    for index in range(1, count):
        if stats[index, cv2.CC_STAT_AREA] < 10 * px_per_mm**2:
            continue
        x, y, w, h = stats[index, :4]
        contours, _ = cv2.findContours((labels[y : y + h, x : x + w] == index).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        (_, _), (a, b), angle = cv2.minAreaRect(max(contours, key=cv2.contourArea))
        length, width = max(a, b) / px_per_mm, min(a, b) / px_per_mm
        if 12 <= length <= 30 and 1.5 <= width <= 5:
            direction = angle if a >= b else angle + 90
            if not any(abs(((direction - other) + 90) % 180 - 90) < 3 for other in angles):
                angles.append(float(direction))
    return angles


def _locate_uno_anywhere(
    gray: np.ndarray, valid: np.ndarray, ws: Workspace, px_per_mm: float
) -> tuple[np.ndarray, float, float]:
    """Find the Uno's header strips at any position and rotation around the board.

    valid marks the part of the canvas the camera can actually see. Everything else is
    blank black, which would otherwise look like a very convincing header. Returns the
    Uno mm -> view px transform, its match score and the brightness counted as black.
    """
    strips = []
    for first, last in UNO_HEADERS:
        start = np.array(UNO_PINS[first][:2])
        end = np.array(UNO_PINS[last][:2])
        steps = max(2, round(np.linalg.norm(end - start) / (PITCH / 2)))
        strips.extend(start + (end - start) * t for t in np.linspace(0, 1, steps + 1))
    points = np.array(strips)

    s = px_per_mm
    bx, by = ws.board_xy
    board_area = (
        slice(max(0, round(by * s)), round((by + ws.board.height) * s)),
        slice(max(0, round(bx * s)), round((bx + ws.board.width) * s)),
    )
    black_level = UNO_BLACK_LEVEL * float(np.median(gray[board_area]))
    # Only really black counts. Plain "darker than the desk" would match the whole circuit board.
    dark = np.clip(black_level - gray.astype(np.float32), 0, None)
    dark[~valid] = 0
    # The board's own rows of holes shouldn't compete with the headers.
    dark[board_area] = 0

    seen = _header_angles(dark, s)
    # The Uno may be partly out of frame, so let the template hang over the edge of the picture.
    margin = round(UNO_OFF_FRAME_MM * s)
    padded = cv2.copyMakeBorder(dark, margin, margin, margin, margin, cv2.BORDER_CONSTANT, value=0)
    # Normalised matching reports a perfect score on perfectly flat areas, so avoid having any.
    padded += np.random.default_rng(0).normal(0, 0.5, padded.shape).astype(np.float32)
    # A header could point either way. Correlation alone can barely tell those apart, but only
    # the right way round puts every pin on a header, so that's what decides between them.
    candidates = [a + turn for a in seen for turn in (0.0, 180.0)] or list(np.arange(0.0, 360.0, 5.0))
    pins = np.array([pin[:2] for pin in UNO_PINS.values()])
    coarse_scales = np.arange(0.94, 1.101, 0.04)
    best_rank, best, best_score = -1.0, None, 0.0
    for angle in candidates:
        _, scale, turned, _ = _best_match(padded, points, s, 0.25, coarse_scales, np.arange(angle - 2.0, angle + 2.01, 2.0), 1.3)
        score, _, _, affine = _best_match(
            padded, points, s, 0.5, np.arange(scale - 0.02, scale + 0.021, 0.01), np.arange(turned - 1.0, turned + 1.01, 0.5), 1.3
        )
        if affine is None:
            continue
        affine = affine.copy()
        affine[:, 2] -= margin
        rank = _share_on_header(affine, pins, dark, valid) + 0.25 * score
        if rank > best_rank:
            best_rank, best, best_score = rank, affine, score
    if best is None:
        return np.array([[s, 0.0, 0.0], [0.0, s, 0.0]]), 0.0, black_level
    return best, float(best_score), black_level


def _share_on_header(affine: np.ndarray, pins: np.ndarray, dark: np.ndarray, valid: np.ndarray) -> float:
    """Of the pins the camera can see, how many land on something black."""
    placed = np.round(_apply(affine, pins)).astype(int)
    h, w = dark.shape
    inside = (placed[:, 0] >= 0) & (placed[:, 0] < w) & (placed[:, 1] >= 0) & (placed[:, 1] < h)
    placed = placed[inside]
    if len(placed) == 0:
        return 0.0
    seen = valid[placed[:, 1], placed[:, 0]]
    if not seen.any():
        return 0.0
    return float((dark[placed[:, 1], placed[:, 0]][seen] > 0).mean()) * float(seen.sum()) / len(pins)


class GridRectifier(Rectifier):
    """Flatten frames using the breadboard's own holes. Needs no mat, and no fixed layout."""

    def __init__(self, px_per_mm: float = 10.0, board: str | None = None, hfov_deg: float = DEFAULT_HFOV_DEG) -> None:
        self.px_per_mm = px_per_mm
        self.board_hint = board
        self.hfov_deg = hfov_deg
        self.ws: Workspace | None = None
        self.view_size: tuple[int, int] | None = None
        self.calibration: Calibration | None = None
        self.reference: np.ndarray | None = None
        self._homography: np.ndarray | None = None
        self._board_to_view: np.ndarray | None = None
        self._grid_points: np.ndarray | None = None
        self.uno_found = False
        self._visible_pins: set[str] = set()

    def _workspace(self, spec: BoardSpec, left: float, top: float, right: float, bottom: float) -> Workspace:
        """A canvas in board mm, sized to what is actually there."""
        return Workspace(spec, right - left, bottom - top, (-left, -top), (0.0, 0.0), 0.0, ())

    def _set_canvas(self, ws: Workspace) -> None:
        s = self.px_per_mm
        self.ws = ws
        self.view_size = (round(ws.width * s), round(ws.height * s))
        bx, by = ws.board_xy
        self._board_to_view = np.array([[s, 0, s * bx], [0, s, s * by], [0, 0, 1.0]])

    def calibrate(self, frame: np.ndarray) -> Calibration:
        """Locate the board and the Uno. The board should be empty, with no hands in view."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        fit = find_board(gray, self.board_hint)
        spec = fit.spec
        s = self.px_per_mm

        # First a wide canvas, as far as the picture reaches, to look for the Uno.
        h, w = gray.shape
        corners = _project(fit.homography, np.array([[0, 0], [w, 0], [w, h], [0, h]], float))
        left = max(float(corners[:, 0].min()), -SEARCH_MARGIN_MM)
        top = max(float(corners[:, 1].min()), -SEARCH_MARGIN_MM)
        right = min(float(corners[:, 0].max()), spec.width + SEARCH_MARGIN_MM)
        bottom = min(float(corners[:, 1].max()), spec.height + SEARCH_MARGIN_MM)
        self._set_canvas(self._workspace(spec, left, top, right, bottom))
        to_wide = self._board_to_view @ fit.homography
        wide = cv2.warpPerspective(gray, to_wide, self.view_size, flags=cv2.INTER_LINEAR)
        seen_by_camera = cv2.warpPerspective(np.full(gray.shape, 255, np.uint8), to_wide, self.view_size, flags=cv2.INTER_NEAREST)
        valid = cv2.erode(seen_by_camera, np.ones((5, 5), np.uint8)) > 0
        uno_transform, uno_score, black_level = _locate_uno_anywhere(wide, valid, self.ws, s)
        pin_names = list(UNO_PINS)
        pin_points = _apply(uno_transform, np.array([UNO_PINS[name][:2] for name in pin_names]))
        in_image = _project(np.linalg.inv(self._board_to_view @ fit.homography), pin_points)
        visible = (in_image[:, 0] >= 0) & (in_image[:, 0] < w) & (in_image[:, 1] >= 0) & (in_image[:, 1] < h)
        xs = np.clip(np.round(pin_points[:, 0]).astype(int), 0, wide.shape[1] - 1)
        ys = np.clip(np.round(pin_points[:, 1]).astype(int), 0, wide.shape[0] - 1)
        on_header = wide[ys, xs] < black_level
        # The pins must really land on black headers, so a look-alike can't pass as an Uno.
        on_header_share = float(on_header[visible].mean()) if visible.any() else 0.0
        self.uno_found = (
            uno_score >= UNO_MIN_SCORE and visible.mean() >= UNO_MIN_VISIBLE and on_header_share >= UNO_MIN_ON_HEADER
        )
        self._visible_pins = {f"uno:{name}" for name, seen in zip(pin_names, visible) if seen}

        # Then keep only what's needed, which makes everything after this faster.
        keep_left, keep_top, keep_right, keep_bottom = 0.0, 0.0, spec.width, spec.height
        if self.uno_found:
            pins = pin_points / s - np.array(self.ws.board_xy)
            keep_left = min(keep_left, float(pins[:, 0].min()))
            keep_top = min(keep_top, float(pins[:, 1].min()))
            keep_right = max(keep_right, float(pins[:, 0].max()))
            keep_bottom = max(keep_bottom, float(pins[:, 1].max()))
        old_origin = np.array(self.ws.board_xy)
        self._set_canvas(
            self._workspace(
                spec,
                max(left, keep_left - VIEW_MARGIN_MM),
                max(top, keep_top - VIEW_MARGIN_MM),
                min(right, keep_right + VIEW_MARGIN_MM),
                min(bottom, keep_bottom + VIEW_MARGIN_MM),
            )
        )
        uno_transform = uno_transform.copy()
        uno_transform[:, 2] += (np.array(self.ws.board_xy) - old_origin) * s

        self._grid_points = np.array(
            [(t.x - self.ws.board_xy[0], t.y - self.ws.board_xy[1]) for t in self.ws.main_grid()], np.float64
        )
        self._homography = self._board_to_view @ fit.homography
        view = cv2.warpPerspective(frame, self._homography, self.view_size, flags=cv2.INTER_LINEAR)

        warnings = []
        if fit.holes_matched < WARN_MATCHED_HOLES:
            warnings.append(f"Only {fit.holes_matched:.0%} of the holes were found. Check that the board is empty and in focus.")
        if not fit.orientation_confident:
            warnings.append(
                "Couldn't tell which end is row 1 from the printed numbers, so row 1 is assumed to be "
                "at the left of the picture. Check the overlay."
            )
        if not fit.rails_measured:
            warnings.append("Couldn't measure the power rails, so their positions are a guess. Check the overlay.")
        if not self.uno_found:
            warnings.append("Couldn't find an Uno, so its pins won't be read.")
        elif len(self._visible_pins) < len(pin_names):
            warnings.append(
                f"Part of the Uno is out of frame, so {len(pin_names) - len(self._visible_pins)} of its pins can't be read."
            )

        height, _ = estimate_camera(fit.homography, (w, h), self.hfov_deg)
        self.calibration = Calibration(
            correction=np.eye(3),
            uno_transform=uno_transform,
            markers_seen=0,
            holes_matched=fit.holes_matched,
            residual_px=fit.residual_px,
            board_scale=1.0,
            uno_score=uno_score,
            warnings=warnings,
            camera_height_mm=height,
            orientation_confident=fit.orientation_confident,
        )
        self.reference = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
        return self.calibration

    def terminal_positions(self) -> dict[str, np.ndarray]:
        positions = super().terminal_positions()
        return {
            tid: point
            for tid, point in positions.items()
            if not tid.startswith("uno:") or (self.uno_found and tid in self._visible_pins)
        }

    def marker_mask(self, margin_mm: float = 2.0) -> np.ndarray:
        return np.zeros((self.view_size[1], self.view_size[0]), bool)

    def _nominal_grid(self) -> np.ndarray:
        s = self.px_per_mm
        bx, by = self.ws.board_xy
        return np.array([[s, 0.0, s * bx], [0.0, s, s * by]])

    def _fine_correction(self, gray: np.ndarray) -> tuple[np.ndarray | None, float]:
        """Small adjustment that lands the view's open holes on the grid, and how many matched."""
        s = self.px_per_mm
        nominal = self._nominal_grid()
        fitted, matched, _ = _refine_grid(hole_response(gray, s), self._grid_points, nominal, s)
        if matched < TRACK_MIN_MATCHED:
            return None, matched
        correction = np.vstack([nominal, [0, 0, 1.0]]) @ np.linalg.inv(np.vstack([fitted, [0, 0, 1.0]]))
        moved = _project(correction, _apply(nominal, self._grid_points)) - _apply(nominal, self._grid_points)
        if np.hypot(*moved.T).max() > MAX_TRACK_CORRECTION_PITCHES * PITCH * s:
            return None, matched
        return correction, matched

    def _reacquire(self, frame: np.ndarray) -> np.ndarray | None:
        """The camera or board moved a lot. Find the grid again and match it to the reference."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        try:
            fit = find_board(gray, self.ws.board.name, MIN_MATCHED_HOLES_TRACKING)
        except BoardNotFound:
            return None
        left, top, right, bottom = self.board_roi()
        reference = self.reference[top:bottom, left:right]
        best_score, best = -2.0, None
        turn = _half_turn(self.ws.board)
        for base in (fit.homography, turn @ fit.homography):
            for rows in range(-3, 4):
                shift = np.array([[1, 0, rows * PITCH], [0, 1, 0], [0, 0, 1.0]])
                candidate = self._board_to_view @ shift @ base
                view = cv2.warpPerspective(gray, candidate, self.view_size, flags=cv2.INTER_LINEAR)
                score = float(cv2.matchTemplate(view[top:bottom, left:right], reference, cv2.TM_CCOEFF_NORMED)[0, 0])
                if score > best_score:
                    best_score, best = score, candidate
        return best

    def align(self, frame: np.ndarray) -> AlignedFrame:
        """Flatten a frame, following the board if it or the camera has moved."""
        if self.calibration is None or self.reference is None:
            raise RuntimeError("Calibrate on an empty board first.")
        homography = self._homography
        view = cv2.warpPerspective(frame, homography, self.view_size, flags=cv2.INTER_LINEAR)
        gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
        shift, ok = self._registration_shift(gray)
        moved_px = float(np.linalg.norm(shift))
        if ok and moved_px > 0.05:
            homography = np.array([[1, 0, shift[0]], [0, 1, shift[1]], [0, 0, 1.0]]) @ homography
            view = cv2.warpPerspective(frame, homography, self.view_size, flags=cv2.INTER_LINEAR)
            gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
        correction, matched = self._fine_correction(gray) if ok else (None, 0.0)
        if correction is not None:
            homography = correction @ homography
        else:
            found = self._reacquire(frame)
            ok = found is not None
            if found is not None:
                homography = found
                view = cv2.warpPerspective(frame, homography, self.view_size, flags=cv2.INTER_LINEAR)
                correction, _ = self._fine_correction(cv2.cvtColor(view, cv2.COLOR_BGR2GRAY))
                if correction is not None:
                    homography = correction @ homography
        view = cv2.warpPerspective(frame, homography, self.view_size, flags=cv2.INTER_LINEAR)
        self._homography = homography

        h, w = frame.shape[:2]
        board_h = np.linalg.inv(self._board_to_view) @ homography
        height, below = estimate_camera(board_h, (w, h), self.hfov_deg)
        return AlignedFrame(
            view=view,
            homography=homography,
            nadir=(below + np.array(self.ws.board_xy)) * self.px_per_mm,
            markers_seen=0,
            shift_px=moved_px,
            tracking_ok=ok,
            camera_height_mm=height,
        )
