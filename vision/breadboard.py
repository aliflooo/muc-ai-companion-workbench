"""Breadboard localization: find the board, rectify it to a top-down view, and fit its hole grid.

Everything downstream works in the rectified image, where the board's long side is
horizontal and one millimetre is RECT_SCALE pixels.
"""
from dataclasses import dataclass

import cv2
import numpy as np
from scipy.spatial import cKDTree

PITCH_MM = 2.54
RECT_SCALE = 12.0  # px per mm in the rectified image
PITCH = PITCH_MM * RECT_SCALE

COLS = "abcdefghij"
BOARD_WIDTH_MM = 54.6     # across both rails, the same on every size of board
HOLE_LATTICE_LEAST = 120  # holes with neighbours a pitch away on three sides that a board must show


@dataclass(frozen=True)
class Board:
    """One size of breadboard. Every size has the same ten columns and four rail rows across
    its width; they differ in length."""
    name: str
    length_mm: float      # end to end, along the rows
    rows: int             # terminal rows
    rail_groups: int      # each power rail's holes come in groups of 5, one empty slot between groups
    aspect: tuple         # least and most length over width its outline may show in a photo
    min_holes: int        # hole-sized dots an outline must hold to be taken for this board
    end_margin: float     # pitches from the first and last holes to just inside the board's ends

    @property
    def rail_holes(self):
        return 5 * self.rail_groups

    @property
    def rail_pattern(self):
        """Which pitch slots along a rail hold a hole."""
        return [g * 6 + i for g in range(self.rail_groups) for i in range(5)]


# The 830-point board: 63 rows, 50 holes to a rail
FULL = Board("full", 165.1, 63, 10, (2.4, 3.7), 300, 1.4)
# The 400-point board: 30 rows, 25 holes to a rail. Its ends are a little deeper than the
# full-size board's: 1.8 pitches from the last row to the edge (measured on layout 13).
HALF = Board("half", 82.6, 30, 5, (1.25, 1.9), 145, 1.5)
BOARDS = (FULL, HALF)


def _order_quad(pts):
    """Order 4 corners as TL, TR, BR, BL with the long side running TL -> TR."""
    pts = np.asarray(pts, dtype=np.float32)
    center = pts.mean(axis=0)
    angles = np.arctan2(pts[:, 1] - center[1], pts[:, 0] - center[0])
    pts = pts[np.argsort(angles)]  # clockwise in image coordinates
    side01 = np.linalg.norm(pts[1] - pts[0])
    side12 = np.linalg.norm(pts[2] - pts[1])
    if side12 > side01:
        pts = np.roll(pts, -1, axis=0)
    # Start from the corner that is top-left of the long edge pair
    if pts[0][0] + pts[0][1] > pts[2][0] + pts[2][1]:
        pts = np.roll(pts, -2, axis=0)
    return pts


def _refine_quad(contour, box):
    """Fit a line to the contour points along each side of the rough box and intersect them."""
    pts = contour.reshape(-1, 2).astype(np.float32)
    lines = []
    for i in range(4):
        a, b = box[i], box[(i + 1) % 4]
        d = (b - a) / (np.linalg.norm(b - a) + 1e-6)
        n = np.array([-d[1], d[0]])
        along = (pts - a) @ d
        across = np.abs((pts - a) @ n)
        length = np.linalg.norm(b - a)
        # Ignore the ends, where the neighbouring sides and rounded corners pull the fit
        near = pts[(across < 0.04 * length + 3) & (along > 0.1 * length) & (along < 0.9 * length)]
        if len(near) < 10:
            lines.append((a, d))
            continue
        vx, vy, x0, y0 = cv2.fitLine(near, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((np.array([x0, y0]), np.array([vx, vy])))

    corners = []
    for i in range(4):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        A = np.array([d1, -d2]).T
        if abs(np.linalg.det(A)) < 1e-6:
            return box
        t = np.linalg.solve(A, p2 - p1)
        corners.append(p1 + t[0] * d1)
    return np.array(corners, dtype=np.float32)


def find_board_quad(bgr):
    """Return (the breadboard's 4 corners in the source image, which Board it is), or None.

    The board is the largest light rectangle that isn't the desk's colour and has the
    proportions of a known board: roughly 3:1 for the full-size one, 3:2 for the half-size.
    Only a rough outline is needed here, so this works on a reduced copy of the photo.
    """
    full = bgr
    shrink = min(1.0, 1200 / max(bgr.shape[:2]))
    if shrink < 1.0:
        bgr = cv2.resize(bgr, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA)

    # The desk is the most common colour. "Unlike the desk" holds up when the phone's
    # automatic colour balance tints the white board, where "colourless" does not.
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    desk = np.median(lab.reshape(-1, 3)[::7], axis=0)
    d_ab = np.hypot(lab[..., 1] - desk[1], lab[..., 2] - desk[2])
    white = ((d_ab > 14) & (lab[..., 0] > 0.85 * desk[0])).astype(np.uint8) * 255

    short_side = min(bgr.shape[:2])
    k = max(3, int(round(short_side / 150)) | 1)
    white = cv2.morphologyEx(white, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)), iterations=2)

    def corners(contour):
        hull = cv2.convexHull(contour)
        box = _order_quad(cv2.boxPoints(cv2.minAreaRect(hull)))
        return _order_quad(_refine_quad(hull, box)) / shrink

    # Cables and other pale objects touching the board merge into its blob, so open with
    # growing kernels until a clean rectangle falls out. Other pale rectangles of the same
    # proportions turn up on a desk too (the lid of a parts box, a sheet of paper), so the
    # rectangle must also be covered in holes. Only if nothing is does the largest plain one stand in.
    plain, plain_area = None, 0
    hole_pitch = _photo_pitch(full)
    for frac in (0.01, 0.02, 0.035, 0.05, 0.08):
        k = max(3, int(round(short_side * frac)) | 1)
        opened = cv2.morphologyEx(white, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
        contours, _ = cv2.findContours(opened, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        best, best_area = None, 0
        for c in contours:
            area = cv2.contourArea(c)
            if area < 0.005 * bgr.shape[0] * bgr.shape[1]:
                continue
            (_, _), (w, h), _ = cv2.minAreaRect(c)
            if min(w, h) < 1:
                continue
            aspect = max(w, h) / min(w, h)
            fill = area / (w * h)
            board = next((b for b in BOARDS if b.aspect[0] < aspect < b.aspect[1]), None)
            if board is None or fill <= 0.85:
                continue
            quad = corners(c)
            if area > plain_area:
                plain, plain_area = (quad, board), area
            # A pale rectangle full of dots is not a board if its dots are not a pitch apart.
            # The LED matrix of an Arduino UNO R4 is one: at a board's proportions its "holes"
            # would be 9 pixels apart in a photo whose real holes are 29 apart.
            if hole_pitch is not None and abs(source_px_per_mm(quad, board) * PITCH_MM / hole_pitch - 1) > 0.3:
                continue
            if area > best_area and _count_holes(full, quad, board) >= board.min_holes:
                best, best_area = (quad, board), area
        if best is not None:
            return best
    # No pale rectangle is covered in holes. On a white stand the board has no outline of
    # its own, and the pale rectangle found is the stand: look for the holes themselves.
    return _board_by_holes(full) or plain


def _hole_dots(gray):
    """Centres of small dark round dots, at whatever size holes have in this photo."""
    k = int(round(max(gray.shape) / 180)) | 1
    smooth = cv2.GaussianBlur(gray, (0, 0), 1.2)
    resp = cv2.morphologyEx(smooth, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    _, _, stats, centroids = cv2.connectedComponentsWithStats((resp > 35).astype(np.uint8), connectivity=8)
    area = stats[1:, cv2.CC_STAT_AREA].astype(float)
    w = stats[1:, cv2.CC_STAT_WIDTH].astype(float)
    h = stats[1:, cv2.CC_STAT_HEIGHT].astype(float)
    keep = (area > 0.03 * k * k) & (area < 0.7 * k * k) & (np.maximum(w, h) <= 1.7 * np.minimum(w, h)) & (area > 0.45 * w * h)
    return centroids[1:][keep].astype(np.float32)


def _dot_pitch(dots, shape):
    """The distance between neighbouring holes in a photo, from its hole-sized dots: (pitch in
    pixels or None, each dot's distance to its nearest neighbour). The pitch is the commonest
    such distance, and None when too few dots agree on one."""
    nearest = cKDTree(dots).query(dots, k=2)[0][:, 1]
    lo, hi = max(shape[:2]) / 400, max(shape[:2]) / 80
    hist, edges = np.histogram(nearest[(nearest > lo) & (nearest < hi)], bins=np.arange(lo, hi, 0.5))
    pitch = float(edges[int(np.convolve(hist, np.ones(5), mode="same").argmax())] + 0.25)
    alike = np.abs(nearest - pitch) < 0.12 * pitch
    if alike.sum() < 100:
        return None, nearest
    return float(np.median(nearest[alike])), nearest


def _photo_pitch(bgr):
    """The hole pitch in a photo in pixels, or None when it shows no lattice of holes."""
    dots = _hole_dots(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
    return _dot_pitch(dots, bgr.shape)[0] if len(dots) >= 150 else None


def _crowds(points, reach):
    """Label points so that any two within `reach` of each other share a label."""
    parent = np.arange(len(points))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in cKDTree(points).query_pairs(reach):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    return np.array([find(i) for i in range(len(points))])


def _lines(values, pitch, least):
    """Where dots line up: the places along one axis that hold at least `least` of them."""
    if not len(values):
        return np.array([])
    bins = np.arange(values.min() - pitch, values.max() + pitch, pitch / 6)
    counts = np.convolve(np.histogram(values, bins=bins)[0].astype(np.float32), np.ones(3), mode="same")
    least = least(counts) if callable(least) else least
    found = []
    for i in range(1, len(counts) - 1):
        if counts[i] >= counts[i - 1] and counts[i] > counts[i + 1] and counts[i] >= least:
            at = float(bins[i] + pitch / 12)
            if not found or at - found[-1] > 0.6 * pitch:
                found.append(at)
    return np.array(found)


def _board_by_holes(bgr):
    """Find the breadboard from its lattice of holes alone. Returns (quad, Board) or None.

    For a board with no outline to see, such as a white board on a white stand. Holes are
    dark dots one pitch apart, which also gives the photo's scale. The two terminal strips
    are the two runs of five lines of dots with the centre gap between them, and the rails
    sit in the middle of the board's length. The outline is then laid round the middle of
    the holes at the board's known size.
    """
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    dots = _hole_dots(gray)
    if len(dots) < 150:
        return None
    tree = cKDTree(dots)
    # The pitch is the commonest distance from a dot to its nearest neighbour
    pitch, _ = _dot_pitch(dots, gray.shape)
    if pitch is None:
        return None

    # Lattice dots have neighbours one pitch away on at least three sides. The board is the
    # biggest crowd of them: its strips and rails are within a few pitches of each other.
    pairs = tree.query_pairs(1.15 * pitch, output_type="ndarray")
    step = dots[pairs[:, 1]] - dots[pairs[:, 0]]
    apart = np.linalg.norm(step, axis=1) > 0.85 * pitch
    pairs, step = pairs[apart], step[apart]
    degree = np.bincount(pairs.ravel(), minlength=len(dots))
    index = np.flatnonzero(degree >= 3)
    if len(index) < HOLE_LATTICE_LEAST:
        return None
    crowd = _crowds(dots[index], 4.2 * pitch)
    labels, sizes = np.unique(crowd, return_counts=True)
    mine = index[crowd == labels[sizes.argmax()]]
    if len(mine) < HOLE_LATTICE_LEAST:
        return None

    # Which way the lattice runs: the steps between neighbours, folded onto a quarter turn.
    # Then every dot in the lattice's own frame, u along the board and v across it.
    in_crowd = np.zeros(len(dots), bool)
    in_crowd[mine] = True
    own = in_crowd[pairs[:, 0]] & in_crowd[pairs[:, 1]]
    alpha = float(np.angle(np.exp(4j * np.arctan2(step[own, 1], step[own, 0])).mean())) / 4
    axes = np.array([[np.cos(alpha), np.sin(alpha)], [-np.sin(alpha), np.cos(alpha)]])
    origin = dots[mine].mean(axis=0)
    uv = (dots - origin) @ axes.T
    if np.ptp(uv[mine, 1]) > np.ptp(uv[mine, 0]):
        axes, uv = axes[::-1], uv[:, ::-1]
    u, v = uv[:, 0], uv[:, 1]

    # The lines of holes along the board. The two terminal strips are runs of lines a
    # pitch apart with the centre gap, three pitches, between them. A board with a number
    # printed beside every row shows a sixth line of dots outside each strip.
    lines = _lines(v[mine], pitch, lambda counts: 0.4 * counts.max())
    runs, run = [], [0]
    for i in range(1, len(lines)):
        if abs(lines[i] - lines[i - 1] - pitch) < 0.3 * pitch:
            run.append(i)
        else:
            runs.append(run)
            run = [i]
    runs.append(run)
    strips = None
    for a, b in zip(runs, runs[1:]):
        gap = (lines[b[0]] - lines[a[-1]]) / pitch
        if len(a) >= 4 and len(b) >= 4 and 2.5 < gap < 3.6 and (strips is None or len(a) + len(b) > strips[0]):
            strips = (len(a) + len(b), lines[a[-1]], lines[b[0]])
    if strips is None:
        return None
    v_mid = (strips[1] + strips[2]) / 2

    # The rows, as a chain of lines across the board a whole number of pitches apart. The
    # column letters printed past each end are dots too, about a pitch out, so the chain
    # can be a row longer at each end than the board is.
    nearby = (u > u[mine].min() - 3 * pitch) & (u < u[mine].max() + 3 * pitch) & (degree >= 2)
    rows_at = _lines(u[nearby & (np.abs(v - v_mid) < 5.9 * pitch)], pitch, 3)
    if len(rows_at) < 2:
        return None
    chains, chain = [], [rows_at[0]]
    for at in rows_at[1:]:
        steps = (at - chain[-1]) / pitch
        if round(steps) in (1, 2, 3) and abs(steps - round(steps)) < 0.25:
            chain.append(at)
        else:
            chains.append(chain)
            chain = [at]
    chains.append(chain)
    chain = max(chains, key=lambda c: c[-1] - c[0])
    rows = (chain[-1] - chain[0]) / pitch + 1
    board = FULL if rows > 45 else HALF
    if not board.rows - 2.6 < rows < board.rows + 3.4:
        return None
    u_mid = (chain[0] + chain[-1]) / 2
    # The rails have nothing printed past their ends and sit in the middle of the board's
    # length. Where one shows whole, it says where that middle is.
    rails = np.array([lines[i] for r in runs if len(r) <= 2 for i in r if abs(lines[i] - v_mid) > 6.4 * pitch])
    if len(rails):
        on_rail = nearby & (np.abs(v[:, None] - rails[None]) < 0.3 * pitch).any(axis=1)
        if on_rail.sum() >= 10:
            slots = np.ptp(u[on_rail]) / pitch + 1
            if abs(slots - (6 * board.rail_groups - 1)) < 0.7:
                u_mid = (u[on_rail].max() + u[on_rail].min()) / 2

    half_long = board.length_mm * pitch / PITCH_MM / 2
    half_short = BOARD_WIDTH_MM * pitch / PITCH_MM / 2
    corners = np.array([[u_mid - half_long, v_mid - half_short], [u_mid + half_long, v_mid - half_short],
                        [u_mid + half_long, v_mid + half_short], [u_mid - half_long, v_mid + half_short]])
    return _order_quad((corners @ axes + origin).astype(np.float32)), board


def _count_holes(bgr, quad, board):
    """How many hole-sized dark dots a candidate board outline holds.

    A full-size board has 830 holes and a half-size one 400; other pale rectangles on a
    desk show a few dozen specks.
    """
    rect, _ = rectify(bgr, quad, board)
    resp = hole_response(rect)
    level = 0.1 * float(np.median(cv2.cvtColor(rect, cv2.COLOR_BGR2GRAY)))
    _, _, stats, _ = cv2.connectedComponentsWithStats((resp > level).astype(np.uint8), connectivity=8)
    areas = stats[1:, cv2.CC_STAT_AREA] / RECT_SCALE ** 2
    return int(((areas > 0.25) & (areas < 3.0)).sum())


def rectify(bgr, quad, board=FULL):
    """Warp the board to a top-down view. Returns (image, H) where H maps source px to rectified px."""
    long_px = (np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3])) / 2
    short_px = (np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1])) / 2
    width = int(round(board.length_mm * RECT_SCALE))
    height = int(round(width * short_px / long_px))
    dst = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32)
    H = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
    rect = cv2.warpPerspective(bgr, H, (width, height), flags=cv2.INTER_CUBIC)
    return rect, H


def source_px_per_mm(quad, board=FULL):
    return float(np.linalg.norm(quad[1] - quad[0]) / board.length_mm)


def hole_response(rect):
    """Bright where there is a small dark blob (a hole) on a light background."""
    gray = cv2.cvtColor(rect, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (0, 0), 0.12 * PITCH)
    k = int(round(0.75 * PITCH)) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    return cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel).astype(np.float32)


@dataclass
class Grid:
    row_x: np.ndarray   # x of terminal rows, left to right (rectified px)
    col_y: np.ndarray   # y of the 10 terminal columns, top to bottom
    rail_y: np.ndarray  # y of the 4 rail columns: top outer, top inner, bottom inner, bottom outer
    rail_x: np.ndarray  # x of each rail's holes, left to right
    score: float        # 0..1, how well the holes line up with the fitted grid
    board: Board = FULL # which size of board this is


def _sample(profile, positions):
    positions = np.asarray(positions, dtype=np.float64)
    idx = np.clip(np.round(positions).astype(int), 0, len(profile) - 1)
    inside = (positions >= 0) & (positions <= len(profile) - 1)
    return np.where(inside, profile[idx], 0.0)


def _column_offsets(gap_rail, gap_center):
    """Offsets (in pitches) of the 14 hole columns from the first rail column."""
    top_rail = [0, 1]
    ae = [1 + gap_rail + i for i in range(5)]
    fj = [ae[-1] + gap_center + i for i in range(5)]
    bottom_rail = [fj[-1] + gap_rail, fj[-1] + gap_rail + 1]
    return np.array(top_rail + ae + fj + bottom_rail)


def _fit_columns(profile):
    """Find the 14 hole columns across the board's width by matching the known column pattern."""
    n = len(profile)
    smooth = cv2.GaussianBlur(profile.reshape(-1, 1), (1, 0), 0.08 * PITCH).ravel()
    # Every spacing and pair of gaps to try, in order: one row of column offsets for each
    offsets, halves, counts = [], [], []
    for pitch in np.linspace(0.93, 1.07, 15) * PITCH:
        for gap_rail in np.arange(1.6, 3.61, 0.05):
            for gap_center in np.arange(2.7, 3.31, 0.1):
                row = _column_offsets(gap_rail, gap_center) * pitch
                if row[-1] >= n:
                    continue
                offsets.append(row)
                halves.append(pitch / 2)
                counts.append(len(np.arange(0, n - row[-1], 1.0)))
    if not offsets:
        return None
    offsets, halves, counts = np.array(offsets), np.array(halves)[:, None], np.array(counts)
    # All of them are scored at once, each at every place it could start. (Scored one at
    # a time, this was most of the time a scan took.)
    starts = np.arange(0, counts.max(), 1.0)[None, :]

    def sample(positions):
        idx = np.clip(np.round(positions).astype(int), 0, n - 1)
        inside = (positions >= 0) & (positions <= n - 1)
        return np.where(inside, smooth[idx], 0.0)

    on = off = 0
    for k in range(offsets.shape[1]):
        on = on + sample(starts + offsets[:, k:k + 1])
    # Penalize the positions half a pitch off the columns, which should be plain plastic
    for k in (0, 2, 3, 4, 5, 7, 8, 9, 10, 12):
        off = off + sample(starts + offsets[:, k:k + 1] + halves)
    score = np.where(starts < counts[:, None], on - off, -np.inf)
    at = score.argmax(axis=1)
    best = int(score[np.arange(len(at)), at].argmax())  # the first of equals, as when they were tried in turn
    return starts[0, at[best]] + offsets[best]


def _fit_comb(profile, count, pitch_guess, pattern=None):
    """Find evenly spaced holes along the board's length. `pattern` lists which pitch slots hold a hole."""
    slots = np.arange(count) if pattern is None else np.asarray(pattern)
    smooth = cv2.GaussianBlur(profile.reshape(-1, 1), (1, 0), 0.08 * PITCH).ravel()
    n = len(profile)
    best = (-1e9, None)
    for pitch in np.linspace(0.95, 1.05, 41) * pitch_guess:
        span = slots[-1] * pitch
        if span >= n:
            continue
        starts = np.arange(0, n - span, 0.5)
        score = sum(_sample(smooth, starts + s * pitch) for s in slots)
        score = score - sum(_sample(smooth, starts + (s + 0.5) * pitch) for s in slots[:-1:2]) * 2
        i = int(np.argmax(score))
        if score[i] > best[0]:
            best = (score[i], starts[i] + slots * pitch)
    return best[1]


def fit_grid(rect, ignore_mask=None, board=FULL):
    """Fit the hole grid to a rectified board image."""
    resp = hole_response(rect)
    if ignore_mask is not None:
        resp[ignore_mask > 0] = 0
    h, w = resp.shape

    # Columns: a line of holes alternates hole / plastic along the length, while the printed
    # red and blue stripes are continuous. High-minus-low percentile keeps only the holes.
    band = resp[:, int(0.08 * w):int(0.92 * w)]
    profile_y = (np.percentile(band, 85, axis=1) - np.percentile(band, 25, axis=1)).astype(np.float32)
    ys = _fit_columns(profile_y)
    rail_y = np.array([ys[0], ys[1], ys[12], ys[13]])
    col_y = ys[2:12]

    def band(y_values):
        rows = np.zeros(w, dtype=np.float32)
        for y in y_values:
            y0, y1 = int(max(0, y - 0.3 * PITCH)), int(min(h, y + 0.3 * PITCH + 1))
            rows += resp[y0:y1].mean(axis=0)
        return rows / len(y_values)

    row_x = _fit_comb(band(col_y), board.rows, PITCH)
    rail_x = _fit_comb(band(rail_y), None, (row_x[-1] - row_x[0]) / (board.rows - 1), pattern=board.rail_pattern)

    return Grid(row_x=row_x, col_y=col_y, rail_y=rail_y, rail_x=rail_x, score=_grid_score(resp, row_x, col_y),
                board=board)


def _grid_score(resp, row_x, col_y):
    """How well the holes sit on the grid, 0..1: hole response at the fitted positions
    against the response between them."""
    h, w = resp.shape
    xs, ys_grid = np.meshgrid(row_x, col_y)
    on = resp[np.clip(ys_grid.round().astype(int), 0, h - 1), np.clip(xs.round().astype(int), 0, w - 1)]
    half = (row_x[1] - row_x[0]) / 2
    off = resp[np.clip(ys_grid.round().astype(int), 0, h - 1), np.clip((xs + half).round().astype(int), 0, w - 1)]
    return float(np.clip((np.median(on) - np.median(off)) / (np.median(on) + 1e-6), 0, 1))


def _hole_peaks(resp):
    """Centres of hole-like blobs: local maxima of the hole response."""
    smooth = cv2.GaussianBlur(resp, (0, 0), 0.1 * PITCH)
    k = int(round(0.7 * PITCH)) | 1
    local_max = cv2.dilate(smooth, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    strong = smooth > 0.35 * np.percentile(smooth, 99)
    ys, xs = np.nonzero((smooth >= local_max) & strong)
    return np.stack([xs, ys], axis=1).astype(np.float32)


def _grid_points(grid):
    xs, ys = np.meshgrid(grid.row_x, grid.col_y)
    rx, ry = np.meshgrid(grid.rail_x, grid.rail_y)
    return np.concatenate([np.stack([xs.ravel(), ys.ravel()], 1), np.stack([rx.ravel(), ry.ravel()], 1)]).astype(np.float32)


def _best_rotation(resp):
    """Small rotation that makes the hole rows exactly horizontal (sharpest row profile)."""
    h, w = resp.shape
    small = cv2.resize(resp, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    center = (small.shape[1] / 2, small.shape[0] / 2)
    best = (-1.0, 0.0)
    for angle in np.arange(-3.0, 3.01, 0.1):
        M = cv2.getRotationMatrix2D(center, angle, 1.0)
        profile = cv2.warpAffine(small, M, (small.shape[1], small.shape[0])).mean(axis=1)
        sharpness = float(profile.var())
        if sharpness > best[0]:
            best = (sharpness, angle)
    M = cv2.getRotationMatrix2D((w / 2, h / 2), best[1], 1.0)
    return np.vstack([M, [0, 0, 1]])


def locate(bgr):
    """Find the board and return (rectified image, H, grid, quad), or None.

    The board outline only gives a rough pose: shadows and the board's side walls shift it
    from frame to frame. The final pose comes from the holes themselves, by pulling every
    detected hole onto its place in the fitted grid.
    """
    # The hole matching below samples at random. Start from the same state every time,
    # so that the same photo always gives the same answer.
    cv2.setRNGSeed(0)
    found = find_board_quad(bgr)
    if found is None:
        return None
    quad, board = found
    rect, H = rectify(bgr, quad, board)
    size = (rect.shape[1], rect.shape[0])

    R = _best_rotation(hole_response(rect))
    H = R @ H
    rect = cv2.warpPerspective(bgr, H, size, flags=cv2.INTER_CUBIC)
    grid = fit_grid(rect, board=board)

    for _ in range(2):
        peaks = _hole_peaks(hole_response(rect))
        targets = _grid_points(grid)
        if len(peaks) < 100:
            break
        # Match each detected hole to the nearest grid position
        d = np.linalg.norm(peaks[:, None, :] - targets[None, :, :], axis=2)
        nearest = d.argmin(axis=1)
        close = d[np.arange(len(peaks)), nearest] < 0.35 * PITCH
        if close.sum() < 100:
            break
        correction, _ = cv2.findHomography(peaks[close], targets[nearest[close]], cv2.RANSAC, 0.15 * PITCH)
        if correction is None:
            break
        H = correction @ H
        rect = cv2.warpPerspective(bgr, H, size, flags=cv2.INTER_CUBIC)
        grid = fit_grid(rect, board=board)
    grid = _settle_rows(hole_response(rect), grid)
    return rect, H, grid, quad


def _settle_rows(resp, grid):
    """Make sure the fitted rows start at the board's first row of holes.

    Holes repeat every pitch, so a fit that starts one row late or early scores almost
    as well as the right one, and every hole name would then be off by one. Count which
    rows actually have holes and slide the fit onto them.
    """
    ROWS = grid.board.rows
    pitch = (grid.row_x[-1] - grid.row_x[0]) / (ROWS - 1)
    h, w = resp.shape
    r = max(1, int(0.2 * PITCH))
    indices = np.arange(-3, ROWS + 3)

    def support(x):
        """Typical hole response in the row at x; wires may hide some of its ten holes."""
        values = []
        for y in grid.col_y:
            xi, yi = int(round(x)), int(round(y))
            if r <= xi < w - r and r <= yi < h - r:
                values.append(float(resp[yi - r:yi + r + 1, xi - r:xi + r + 1].max()))
        return float(np.mean(sorted(values)[-5:])) if len(values) >= 5 else 0.0

    strengths = np.array([support(grid.row_x[0] + i * pitch) for i in indices])
    # Compare each end with the rows just inside it, because lighting varies along the
    # board. The column letters printed past each end line up with the holes and are dark
    # too, but score well below real holes on this scale.
    scaled = np.ones_like(strengths)
    left, right = indices <= 8, indices >= ROWS - 9
    scaled[left] = strengths[left] / (np.median(strengths[(indices >= 4) & (indices <= 8)]) + 1e-6)
    scaled[right] = strengths[right] / (np.median(strengths[(indices >= ROWS - 9) & (indices <= ROWS - 5)]) + 1e-6)

    def window(k):
        return float(scaled[(indices >= k) & (indices <= k + ROWS - 1)].sum())

    shift = max((-2, -1, 0, 1, 2), key=lambda k: (window(k), -abs(k)))
    if shift == 0:
        return grid
    return Grid(row_x=grid.row_x + shift * pitch, col_y=grid.col_y, rail_y=grid.rail_y,
                rail_x=grid.rail_x, score=grid.score, board=grid.board)


def scene(bgr, H, board_size, max_margin_mm=100.0):
    """Top-down view of the board plus the desk around it, at the same scale as the rectified board.

    Returns (image, valid mask, H_scene, offset). `offset` is where the rectified board's
    origin lands in the scene. The margin on each side is capped by what the photo covers.
    """
    h_src, w_src = bgr.shape[:2]
    corners = np.array([[[0, 0]], [[w_src, 0]], [[w_src, h_src]], [[0, h_src]]], dtype=np.float32)
    mapped = cv2.perspectiveTransform(corners, H).reshape(-1, 2)
    bw, bh = board_size
    cap = max_margin_mm * RECT_SCALE
    left = int(np.clip(-mapped[:, 0].min(), 0, cap))
    top = int(np.clip(-mapped[:, 1].min(), 0, cap))
    right = int(np.clip(mapped[:, 0].max() - bw, 0, cap))
    bottom = int(np.clip(mapped[:, 1].max() - bh, 0, cap))

    T = np.array([[1, 0, left], [0, 1, top], [0, 0, 1]], dtype=np.float64)
    H_scene = T @ H
    size = (bw + left + right, bh + top + bottom)
    image = cv2.warpPerspective(bgr, H_scene, size, flags=cv2.INTER_LINEAR)
    valid = cv2.warpPerspective(np.full((h_src, w_src), 255, np.uint8), H_scene, size, flags=cv2.INTER_NEAREST)
    return image, valid, H_scene, (left, top)


def shift_grid(grid, offset):
    ox, oy = offset
    return Grid(row_x=grid.row_x + ox, col_y=grid.col_y + oy, rail_y=grid.rail_y + oy,
                rail_x=grid.rail_x + ox, score=grid.score, board=grid.board)


def draw_grid(rect, grid):
    out = rect.copy()
    r = max(2, int(0.18 * PITCH))
    for x in grid.row_x:
        for y in grid.col_y:
            cv2.circle(out, (int(round(x)), int(round(y))), r, (0, 200, 0), 1, cv2.LINE_AA)
    for x in grid.rail_x:
        for y in grid.rail_y:
            cv2.circle(out, (int(round(x)), int(round(y))), r, (255, 120, 0), 1, cv2.LINE_AA)
    return out
