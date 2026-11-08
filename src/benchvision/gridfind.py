"""Find the breadboard from its holes alone, with no printed markers.

A breadboard is a few hundred identical dark squares on an exact 2.54 mm grid, which makes
it its own calibration target. The grid also pins down the plane that matters: the top of
the board, rather than a sheet of paper 10 mm below it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import cv2
import numpy as np

from .layout import BOARDS, COLUMN_OFFSETS, PITCH, UNO_HEIGHT, UNO_PINS, UNO_WIDTH, BoardSpec, Workspace
from .rectify import (
    AlignedFrame,
    Calibration,
    MarkersNotFound,
    Rectifier,
    _apply,
    _refine_grid,
    hole_response,
)

DEFAULT_HFOV_DEG = 65.0  # typical webcam or phone main camera, along the image's long edge
MIN_BLOBS = 60
MIN_HOLE_CONTRAST = 40.0  # grey levels between a hole and the plastic around it
SMALL_HOLE_PX = 40  # below this many pixels, a hole is judged by its darkest pixel
MIN_MATCHED_HOLES = 0.85
MIN_MATCHED_HOLES_TRACKING = 0.4  # parts cover holes, and the reference settles which row is which
MIN_END_ROW_HOLES = 3
HOLE_EVIDENCE_CONTRAST = 20.0  # grey levels, for checking a spot the grid predicts
HOLE_EVIDENCE_SHARE = 0.6  # of a typical hole's contrast on the same board
WARN_MATCHED_HOLES = 0.9
ORIENTATION_MIN_MARGIN = 0.25
ORIENTATION_MIN_INK = 1.5  # below this, the board has no printed numbers to go on
TRACK_MIN_MATCHED = 0.25
SEARCH_MARGIN_MM = 130.0
VIEW_MARGIN_MM = 30.0
MAX_TRACK_CORRECTION_PITCHES = 1.0
RAIL_MIN_MATCHED = 0.5
UNO_OFF_FRAME_MM = 45.0
UNO_MIN_VISIBLE = 0.5
UNO_MIN_MATCHED = 0.6  # share of the visible pins that must land on a detected hole
UNO_MIN_PINS = 10
UNO_TRACK_MIN_PINS = 8  # wires plugged into the headers hide some of the holes
UNO_TRACK_MIN_MATCHED = 0.3  # a known Uno needs less evidence, and plugged wires hide many holes
UNO_MOVE_MIN_MM = 0.3
PIN_HOLE_MM2 = (0.5, 5.0)
PIN_HOLE_CONTRAST = 25.0
PIN_MIN_PAIRS = 5
PIN_SNAP_MM = 0.7
UNO_VOTE_CELL_MM = 1.0
UNO_VOTE_FINALISTS = 12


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
    """Centres of the most common size of small, square-ish spot that is much darker than its surroundings."""
    h, w = gray.shape
    smooth = cv2.GaussianBlur(gray, (0, 0), 1.0)
    block = (min(h, w) // 20) | 1
    binary = cv2.adaptiveThreshold(smooth, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, block, 15)
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(binary)
    widths = stats[1:count, cv2.CC_STAT_WIDTH].astype(float)
    heights = stats[1:count, cv2.CC_STAT_HEIGHT].astype(float)
    areas = stats[1:count, cv2.CC_STAT_AREA].astype(float)
    centres = centroids[1:count]
    # A hole is a dark pit in light plastic. Grain on a dark desk is dark on dark, so it
    # passes the local threshold but not this.
    inside = np.bincount(labels.ravel(), weights=smooth.ravel().astype(np.float64), minlength=count)[1:count]
    inside /= np.maximum(areas, 1)
    around = cv2.blur(smooth, (block, block)).astype(np.float64)
    xs = np.clip(np.round(centres[:, 0]).astype(int), 0, w - 1)
    ys = np.clip(np.round(centres[:, 1]).astype(int), 0, h - 1)
    # A hole only a few pixels across is mostly blurred edge, which lightens its average a
    # lot. Its darkest pixel still shows how deep it is.
    darkest = cv2.erode(smooth, np.ones((3, 3), np.uint8)).astype(np.float64)[ys, xs]
    inside = np.where(areas < SMALL_HOLE_PX, np.minimum(inside, darkest), inside)
    contrast = around[ys, xs] - inside
    squareish = (
        (areas >= 3)
        & (areas <= (min(h, w) / 12) ** 2)
        & (np.maximum(widths, heights) <= 1.8 * np.minimum(widths, heights))
        & (areas >= 0.5 * widths * heights)
        & (contrast >= MIN_HOLE_CONTRAST)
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
    # Only spots beyond the main grid can be rail holes.
    _, top_row = spec.hole_xy("j", 1)
    _, bottom_row = spec.hole_xy("a", 1)
    blobs_mm = blobs_mm[(blobs_mm[:, 1] < top_row - 1.0) | (blobs_mm[:, 1] > bottom_row + 1.0)]
    if len(blobs_mm) == 0:
        return spec, False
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


def _hole_contrast(gray: np.ndarray, image_points: np.ndarray, pitch_px: float) -> np.ndarray:
    """How much darker each spot is in the middle than just around it."""
    inner = max(3, round(0.35 * pitch_px)) | 1
    outer = max(5, round(0.9 * pitch_px)) | 1
    middle = cv2.blur(gray, (inner, inner)).astype(np.float32)
    around = cv2.dilate(gray, np.ones((outer, outer), np.uint8)).astype(np.float32)
    xs = np.round(image_points[:, 0]).astype(int)
    ys = np.round(image_points[:, 1]).astype(int)
    inside = (xs >= 0) & (xs < gray.shape[1]) & (ys >= 0) & (ys < gray.shape[0])
    contrast = np.zeros(len(image_points), np.float32)
    contrast[inside] = around[ys[inside], xs[inside]] - middle[ys[inside], xs[inside]]
    return contrast


def _settle_end_rows(gray, x, y, points, spec: BoardSpec, pitch_px: float) -> int:
    """How many rows to shift the matched grid by, if an end row went undetected.

    Blind detection can miss a faint end row, which leaves the grid fitting equally well one
    row along in either direction. Checking the two candidate rows directly settles it.
    """
    on_board = np.isin(y, list(COLUMN_OFFSETS.values()))
    first, last = ((x == 0) & on_board).sum(), ((x == spec.rows - 1) & on_board).sum()
    if min(first, last) >= MIN_END_ROW_HOLES:
        return 0
    if max(first, last) < MIN_END_ROW_HOLES:
        raise BoardNotFound("Both ends of the board seem to be missing. Is the whole board in frame?")
    to_image, _ = cv2.findHomography(np.column_stack([x, y]).astype(np.float32), points.astype(np.float32), cv2.RANSAC, 0.2 * pitch_px)
    if to_image is None:
        raise BoardNotFound("Couldn't fit the grid of holes.")
    offsets = np.array(sorted(COLUMN_OFFSETS.values()), float)
    # Printed letters sit just beyond the end rows, so a candidate must be about as dark as
    # the real holes, not merely darker than its surroundings.
    known = _hole_contrast(gray, points[on_board & (x >= 0) & (x < spec.rows)].astype(np.float64), pitch_px)
    needed = max(HOLE_EVIDENCE_CONTRAST, HOLE_EVIDENCE_SHARE * float(np.median(known)))

    def holes_at(row: int) -> int:
        grid = np.column_stack([np.full(len(offsets), row, float), offsets])
        return int((_hole_contrast(gray, _project(to_image, grid), pitch_px) > needed).sum())

    # The last row is missing if the first was seen, and the other way round. Either the
    # grid is right and the missing row is just faint, or it's off by one row.
    missing_row, shifted_row, shift = (spec.rows - 1, -1, 1) if last < first else (0, spec.rows, -1)
    stays, moves = holes_at(missing_row), holes_at(shifted_row)
    if max(stays, moves) < MIN_END_ROW_HOLES:
        raise BoardNotFound("One end of the board seems to be missing. Is the whole board in frame?")
    return 0 if stays >= moves else shift


def find_board(
    gray: np.ndarray, board: str | None = None, min_matched: float = MIN_MATCHED_HOLES, read_markings: bool = True
) -> GridFit:
    """Locate a breadboard in a grayscale image. Raises BoardNotFound if there isn't one.

    Holes are identical, so a grid with an end cut off fits equally well several rows along.
    A board must therefore be whole in the picture unless the caller can settle that itself.
    read_markings=False skips working out which end is row 1 and where the rails are, for
    callers that settle those another way.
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
        x = x + _settle_end_rows(gray, x, y, points, spec, pitch)
        on_board = (x >= 0) & (x < spec.rows) & np.isin(y, list(offset_to_column))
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

    confident, rails_measured = False, False
    if read_markings:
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


def _pin_hole_candidates(gray: np.ndarray, valid: np.ndarray, exclude: tuple[slice, slice], px_per_mm: float) -> np.ndarray:
    """Centres of small dark squares ringed by lighter plastic, as header pin holes are.

    This works on black circuit boards too, where the headers themselves don't stand out.
    """
    smooth = cv2.GaussianBlur(gray, (0, 0), 1.0)
    block = round(4 * px_per_mm) | 1
    binary = cv2.adaptiveThreshold(smooth, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, block, 10)
    binary[~valid] = 0
    binary[exclude] = 0
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(binary)
    # Next to a bright desk the whole edge of the Uno counts as dark, and swallows the holes.
    # Within anything too big to be a hole, keep only what is much darker than its average.
    largest = PIN_HOLE_MM2[1] * px_per_mm**2
    for index in np.nonzero(stats[1:count, cv2.CC_STAT_AREA] > largest)[0] + 1:
        x, y, w, h = stats[index, :4]
        region = labels[y : y + h, x : x + w] == index
        patch = smooth[y : y + h, x : x + w]
        binary[y : y + h, x : x + w][region & (patch >= patch[region].mean() - 15)] = 0
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(binary)
    areas = stats[1:count, cv2.CC_STAT_AREA].astype(float)
    widths = stats[1:count, cv2.CC_STAT_WIDTH].astype(float)
    heights = stats[1:count, cv2.CC_STAT_HEIGHT].astype(float)
    centres = centroids[1:count]
    inside = np.bincount(labels.ravel(), weights=smooth.ravel().astype(np.float64), minlength=count)[1:count]
    inside /= np.maximum(areas, 1)
    # Wide enough to reach past the edge of even a large hole.
    ring = round(2.6 * px_per_mm) | 1
    around = cv2.dilate(smooth, np.ones((ring, ring), np.uint8)).astype(np.float64)
    xs = np.clip(np.round(centres[:, 0]).astype(int), 0, gray.shape[1] - 1)
    ys = np.clip(np.round(centres[:, 1]).astype(int), 0, gray.shape[0] - 1)
    area_mm2 = areas / px_per_mm**2
    keep = (
        (area_mm2 > PIN_HOLE_MM2[0])
        & (area_mm2 < PIN_HOLE_MM2[1])
        & (np.maximum(widths, heights) <= 1.8 * np.minimum(widths, heights))
        & (around[ys, xs] - inside > PIN_HOLE_CONTRAST)
    )
    return centres[keep]


def _pitch_directions(points: np.ndarray, px_per_mm: float) -> list[float]:
    """Directions, in degrees, along which many holes sit exactly one pitch apart."""
    if len(points) < 2:
        return []
    deltas = points[:, None, :] - points[None, :, :]
    distances = np.hypot(deltas[..., 0], deltas[..., 1]) / px_per_mm
    pairs = np.argwhere((distances > 0.85 * PITCH) & (distances < 1.15 * PITCH))
    if len(pairs) == 0:
        return []
    picked = deltas[pairs[:, 0], pairs[:, 1]]
    angles = np.degrees(np.arctan2(picked[:, 1], picked[:, 0])) % 180
    counts, _ = np.histogram(angles, bins=180, range=(0, 180))
    # Pairs are counted both ways round, and a direction can straddle two bins.
    smoothed = counts + np.roll(counts, 1) + np.roll(counts, -1)
    directions: list[float] = []
    for index in np.argsort(smoothed)[::-1]:
        if smoothed[index] < 2 * PIN_MIN_PAIRS or len(directions) == 3:
            break
        if all(abs(((index - other) + 90) % 180 - 90) > 5 for other in directions):
            directions.append(float(index) + 0.5)
    return directions


def _uno_hole_candidates(gray: np.ndarray, valid: np.ndarray, ws: Workspace, px_per_mm: float) -> np.ndarray:
    """Possible pin holes anywhere except on the breadboard."""
    s = px_per_mm
    bx, by = ws.board_xy
    margin_mm = 8.0
    board_area = (
        slice(max(0, round((by - margin_mm) * s)), max(0, round((by + ws.board.height + margin_mm) * s))),
        slice(max(0, round((bx - margin_mm) * s)), max(0, round((bx + ws.board.width + margin_mm) * s))),
    )
    return _pin_hole_candidates(gray, valid, board_area, s)


def _locate_uno_anywhere(
    gray: np.ndarray,
    valid: np.ndarray,
    ws: Workspace,
    px_per_mm: float,
    holes: np.ndarray | None = None,
    scale: float | None = None,
) -> tuple[np.ndarray | None, int, int]:
    """Find the Uno at any position and rotation around the board.

    Returns the Uno mm -> view px transform (or None), how many pins landed on a detected
    hole, and how many pins the camera can see at that position. Passing the Uno's known
    scale narrows the search, which makes it several times faster.
    """
    s = px_per_mm
    if holes is None:
        holes = _uno_hole_candidates(gray, valid, ws, s)
    directions = _pitch_directions(holes, s)
    if len(holes) < 8 or not directions:
        return None, 0, 0

    pins = np.array([pin[:2] for pin in UNO_PINS.values()])
    scales = np.arange(0.95, 1.091, 0.02) if scale is None else np.array([scale - 0.01, scale, scale + 0.01])
    # For a given turn and size, each hole and pin pair suggests where the Uno would be. The
    # right position is the one most pairs agree on. Two offset grids of bins catch a cluster
    # that falls on a bin's edge.
    cell = UNO_VOTE_CELL_MM * s
    hypotheses: list[tuple[int, np.ndarray]] = []
    for direction in directions:
        # Headers could point either way. Only the right way round puts every pin on a hole.
        for base in (direction, direction + 180.0):
            for angle in np.arange(base - 1.5, base + 1.51, 0.5):
                theta = np.deg2rad(angle)
                rotation = s * np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
                for zoom in scales:
                    placed = pins @ (zoom * rotation).T
                    offsets = (holes[:, None, :] - placed[None, :, :]).reshape(-1, 2)
                    for shift in (0.0, 0.5):
                        bins = np.floor(offsets / cell + shift).astype(np.int64)
                        keys, counts = np.unique(bins[:, 0] * 1_000_003 + bins[:, 1], return_counts=True)
                        top = int(counts.argmax())
                        if counts[top] < 4:
                            continue
                        chosen = offsets[(bins[:, 0] * 1_000_003 + bins[:, 1]) == keys[top]].mean(axis=0)
                        affine = np.column_stack([zoom * rotation, chosen])
                        hypotheses.append((int(counts[top]), affine))
    if not hypotheses:
        return None, 0, 0
    hypotheses.sort(key=lambda item: -item[0])
    best: tuple[int, int, np.ndarray | None, int] = (0, 0, None, 0)
    for votes, affine in hypotheses[:UNO_VOTE_FINALISTS]:
        affine, matched, visible = _snap_pins(affine, pins, holes, valid, s)
        if (matched, votes) > best[:2]:
            best = (matched, votes, affine, visible)
    matched, _, affine, visible = best
    return affine, matched, visible


def _snap_pins(affine: np.ndarray, pins: np.ndarray, holes: np.ndarray, valid: np.ndarray, px_per_mm: float):
    """Fit the pins exactly onto the holes they landed near. Returns (affine, matched, visible)."""
    h, w = valid.shape
    for _ in range(2):
        placed = _apply(affine, pins)
        distances = np.hypot(*(placed[:, None, :] - holes[None, :, :]).transpose(2, 0, 1))
        nearest = distances.argmin(axis=1)
        close = distances[np.arange(len(pins)), nearest] < PIN_SNAP_MM * px_per_mm
        if close.sum() < 4:
            break
        fitted, _ = cv2.estimateAffinePartial2D(pins[close].astype(np.float32), holes[nearest[close]].astype(np.float32))
        if fitted is None:
            break
        affine = fitted
    placed = _apply(affine, pins)
    xs, ys = np.round(placed[:, 0]).astype(int), np.round(placed[:, 1]).astype(int)
    inside = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
    seen = np.zeros(len(pins), bool)
    seen[inside] = valid[ys[inside], xs[inside]]
    distances = np.hypot(*(placed[:, None, :] - holes[None, :, :]).transpose(2, 0, 1)).min(axis=1)
    matched = int((seen & (distances < PIN_SNAP_MM * px_per_mm)).sum())
    return affine, matched, int(seen.sum())


def _rail_polarity(image: np.ndarray, homography: np.ndarray, spec: BoardSpec) -> tuple[BoardSpec, bool]:
    """Read which rail is + and which is - from the red and blue stripes printed beside them."""
    s = 10.0
    holes = spec.holes()
    ys = [xy[1] for xy in holes.values()]
    top, bottom = min(ys) - 6.0, max(ys) + 6.0
    to_view = np.array([[s, 0, 0], [0, s, -top * s], [0, 0, 1.0]]) @ homography
    view = cv2.warpPerspective(image, to_view, (round(spec.width * s), round((bottom - top) * s)))
    lab = cv2.cvtColor(view, cv2.COLOR_BGR2LAB).astype(np.float32)
    a, b = lab[..., 1] - 128, lab[..., 2] - 128
    red = (a > 15) & (a > np.abs(b))
    blue = (b < -15) & (-b > np.abs(a))
    first_x = min(xy[0] for xy in holes.values() if xy[3] == "rail")
    last_x = max(xy[0] for xy in holes.values() if xy[3] == "rail")
    columns = slice(round(first_x * s), round(last_x * s))

    def stripe(name: str, away: int) -> str | None:
        y = holes[name][1] - top
        rows = sorted((round((y + away * 0.9) * s), round((y + away * 2.6) * s)))
        r, bl = red[rows[0] : rows[1], columns].sum(), blue[rows[0] : rows[1], columns].sum()
        needed = 0.05 * (rows[1] - rows[0]) * (columns.stop - columns.start)
        if max(r, bl) < needed or min(r, bl) > 0.3 * max(r, bl):
            return None
        return "+" if r > bl else "-"

    top_rail, bottom_rail = spec.top_rail, spec.bottom_rail
    # Each rail's stripe runs on the side away from its partner rail.
    top_outer_name = f"T{top_rail[0]}:1"
    top_inner_name = f"T{top_rail[1]}:1"
    bottom_inner_name = f"B{bottom_rail[0]}:1"
    bottom_outer_name = f"B{bottom_rail[1]}:1"
    top_read = (stripe(top_outer_name, -1), stripe(top_inner_name, +1))
    bottom_read = (stripe(bottom_inner_name, -1), stripe(bottom_outer_name, +1))
    measured = True
    for read in (top_read, bottom_read):
        if None in read or read[0] == read[1]:
            measured = False
    if not measured:
        return spec, False
    return replace(spec, top_rail=top_read, bottom_rail=bottom_read), True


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
        spec, polarity_read = _rail_polarity(frame, fit.homography, fit.spec)
        fit.spec = spec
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
        uno_transform, matched, visible_count = _locate_uno_anywhere(wide, valid, self.ws, s)
        pin_names = list(UNO_PINS)
        self.uno_found = (
            uno_transform is not None
            and visible_count >= UNO_MIN_VISIBLE * len(pin_names)
            and matched >= max(UNO_MIN_PINS, UNO_MIN_MATCHED * visible_count)
        )
        uno_score = matched / max(visible_count, 1)
        if uno_transform is None:
            uno_transform = np.array([[s, 0.0, 0.0], [0.0, s, 0.0]])
        pin_points = _apply(uno_transform, np.array([UNO_PINS[name][:2] for name in pin_names]))
        in_image = _project(np.linalg.inv(self._board_to_view @ fit.homography), pin_points)
        visible = (in_image[:, 0] >= 0) & (in_image[:, 0] < w) & (in_image[:, 1] >= 0) & (in_image[:, 1] < h)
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
        elif not polarity_read:
            warnings.append("Couldn't read the rails' red and blue stripes, so which rail is + is a guess.")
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

    def uno_footprint(self, margin_mm: float = 3.0) -> np.ndarray:
        """True over the Uno's circuit board in the view, where it is now."""
        mask = np.zeros((self.view_size[1], self.view_size[0]), np.uint8)
        if self.uno_found:
            corners = np.array(
                [[-margin_mm, -margin_mm], [UNO_WIDTH + margin_mm, -margin_mm],
                 [UNO_WIDTH + margin_mm, UNO_HEIGHT + margin_mm], [-margin_mm, UNO_HEIGHT + margin_mm]]
            )
            cv2.fillConvexPoly(mask, np.round(_apply(self.calibration.uno_transform, corners)).astype(np.int32), 1)
        return mask.astype(bool)

    def _follow_uno(self, frame: np.ndarray, homography: np.ndarray, gray: np.ndarray) -> np.ndarray | None:
        """Wires tug the Uno about, so find it again. Returns how it moved in view px, if it did."""
        h, w = frame.shape[:2]
        seen = cv2.warpPerspective(np.full((h, w), 255, np.uint8), homography, self.view_size, flags=cv2.INTER_NEAREST)
        valid = cv2.erode(seen, np.ones((5, 5), np.uint8)) > 0
        s = self.px_per_mm
        holes = _uno_hole_candidates(gray, valid, self.ws, s)
        if len(holes) < UNO_TRACK_MIN_PINS:
            return None
        pins = np.array([pin[:2] for pin in UNO_PINS.values()])
        old = self.calibration.uno_transform

        def good(matched: int, visible: int) -> bool:
            return matched >= max(UNO_TRACK_MIN_PINS, UNO_TRACK_MIN_MATCHED * visible)

        # A small nudge only needs the pins pulled onto the nearest holes.
        nudged, matched, visible = _snap_pins(old, pins, holes, valid, s)
        if good(matched, visible):
            found = nudged
        else:
            scale = float(np.linalg.norm(old[:, 0])) / s
            found, new_matched, new_visible = _locate_uno_anywhere(gray, valid, self.ws, s, holes, scale)
            if found is None or not good(new_matched, new_visible) or new_matched <= matched:
                return None
        moved = np.hypot(*(_apply(found, pins) - _apply(old, pins)).T).max()
        if moved < UNO_MOVE_MIN_MM * s:
            return None
        self.calibration.uno_transform = found
        return np.vstack([found, [0, 0, 1.0]]) @ np.linalg.inv(np.vstack([old, [0, 0, 1.0]]))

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
            fit = find_board(gray, self.ws.board.name, MIN_MATCHED_HOLES_TRACKING, read_markings=False)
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
        uno_motion = None
        if self.uno_found:
            uno_motion = self._follow_uno(frame, homography, cv2.cvtColor(view, cv2.COLOR_BGR2GRAY))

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
            uno_motion=uno_motion,
        )
