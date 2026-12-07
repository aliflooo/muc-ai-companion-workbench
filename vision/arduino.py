"""Locate the Arduino Uno in the scene and name the header socket a wire is plugged into.

The Uno is found by fitting its known pin layout to the header sockets that show in the
photo. That gives every socket's position as it appears in the scene, at the height of
the header tops. The pin layout, and the first pass of the socket finder, come from
benchvision (src/benchvision/gridfind.py); the fitting is done here (see _locate).
"""
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

import breadboard as bb

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from benchvision import gridfind  # noqa: E402
from benchvision.layout import MIL, UNO_HEIGHT, UNO_PINS, UNO_WIDTH  # noqa: E402

P = bb.PITCH
MM = bb.RECT_SCALE

HOUSING_LENGTH_MM = 14.0
# How far past the end of its sheath a bare-ended wire goes into its socket, in pitches
BARE_PIN_PAST_SHEATH = 0.25
# ... and how near a socket that point must be, in pitches
BARE_SOCKET_WITHIN = 0.9
# Heights above the breadboard's top surface, for the lean that tall things show in the photo
HEADER_TOP_MM = 3.0
PCB_TOP_MM = HEADER_TOP_MM - 8.5
MIN_MATCHED_PINS = 10
# Further darkness levels at which sockets are looked for, in grey levels below the local
# average (benchvision's own finder uses 10), and how close two finds are the same socket
SOCKET_LEVELS = (20, 30, 40, 50)
SOCKET_SAME_MM = 1.0
# Sizes tried for the Arduino relative to the breadboard, and how many of the best places
# are followed up for each turn and size tried
UNO_SCALES = np.arange(0.95, 1.091, 0.02)
UNO_STARTS = 3
# A mounting hole showing where a fit expects one counts for this many matched sockets
MOUNT_HOLE_WORTH = 2

# A black cradle round the Arduino: how far from the outline its rim must begin, how wide a
# rim at least makes a cradle (the board's own edge shows black for under 1 mm), and how
# far out a rim is looked for
HOLDER_STARTS_MM = 2.5
HOLDER_LEAST_MM = 1.5
HOLDER_MOST_MM = 8.0

# A coloured circuit board: the Lab chroma from which a spot of it is tinted, the width of a
# band of hue in degrees either side of its middle, and the share of the board that one
# band must hold (0.39 to 0.44 on a blue UNO R4; 0.09 at most on the black one, from wires)
BOARD_TINTED = 15.0
BOARD_HUE_BAND = 25.0
BOARD_TINT_SHARE = 0.2

# Mounting holes in the Uno's frame (USB on the left, digital header on top, y down)
MOUNT_HOLES = np.array([(600, 100), (550, 2000), (2600, 700), (2600, 1800)]) * MIL


@dataclass
class Uno:
    names: list            # pin names, e.g. "D13", "A1", "GND1"
    sockets: np.ndarray    # (N, 2) scene positions of the socket openings
    affine: np.ndarray     # Uno millimetres -> scene pixels, at header-top height
    matched: int           # how many sockets lined up with a hole seen in the photo
    visible: int

    def place(self, points_mm):
        return np.asarray(points_mm) @ self.affine[:, :2].T + self.affine[:, 2]

    def outline(self, shape, margin_mm=0.0):
        """Mask of the board's outline as it appears at header-top height.

        The headers, the board below them and everything shorter all fall inside it; only
        taller things, such as the housing of a plugged-in wire, can show beyond it.
        """
        m = margin_mm
        corners = np.array([[-m, -m], [UNO_WIDTH + m, -m], [UNO_WIDTH + m, UNO_HEIGHT + m], [-m, UNO_HEIGHT + m]])
        mask = np.zeros(shape[:2], np.uint8)
        cv2.fillConvexPoly(mask, np.round(self.place(corners)).astype(np.int32), 255)
        return mask


    def usb_side(self, shape, reach_mm):
        """Mask of the strip beside the board's USB edge, out to `reach_mm` from it.

        The USB socket and the power socket overhang that edge, and stand taller than
        the headers, so they show well outside the outline.
        """
        corners = np.array([[-reach_mm, 0.0], [1.0, 0.0], [1.0, UNO_HEIGHT], [-reach_mm, UNO_HEIGHT]])
        mask = np.zeros(shape[:2], np.uint8)
        cv2.fillConvexPoly(mask, np.round(self.place(corners)).astype(np.int32), 255)
        return mask


def _mount_hole_score(gray, desk_level, affine, camera):
    """How many of the Uno's four mounting holes show the desk through them, for a candidate fit.

    The matcher lines pins up with sockets, and sockets repeat every 2.54 mm, so a fit
    that is one socket off along the headers looks almost as good. The mounting holes
    settle it: only the right fit puts all of them over bright desk.
    """
    h, w = gray.shape
    at_header_height = MOUNT_HOLES @ affine[:, :2].T + affine[:, 2]
    # The holes are in the circuit board, which sits lower than the header tops
    scale = (camera.height_mm - HEADER_TOP_MM) / (camera.height_mm - PCB_TOP_MM)
    spots = camera.nadir + (at_header_height - camera.nadir) * scale
    r = int(round(3.0 * MM))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    radius = np.hypot(xx, yy) / MM
    centre, ring = radius < 0.8, (radius > 2.1) & (radius < 2.7)
    count = 0
    for x, y in spots:
        x, y = int(round(x)), int(round(y))
        if not (r <= x < w - r and r <= y < h - r):
            continue
        patch = gray[y - r:y + r + 1, x - r:x + r + 1]
        inside, around = float(np.median(patch[centre])), float(np.median(patch[ring]))
        # A hole: desk showing through, ringed by dark circuit board
        if inside - around > 20 and around < 0.45 * desk_level:
            count += 1
    return count


def _socket_dots(gray, seen, board_area):
    """Centres of small dark squares ringed by lighter plastic, as header sockets are.

    benchvision's finder takes everything a little darker than its surroundings and keeps
    the blobs of a socket's size. That loses a socket whenever it runs together with its
    neighbours, or with the shadow the header strip throws on the circuit board. Looking
    again at darker levels separates them: the walls between sockets drop out before the
    sockets do.
    """
    dots = gridfind._pin_hole_candidates(gray, seen, board_area, MM)
    smooth = cv2.GaussianBlur(gray, (0, 0), 1.0)
    block = round(4 * MM) | 1
    ring = round(2.6 * MM) | 1
    around = cv2.dilate(smooth, np.ones((ring, ring), np.uint8)).astype(np.float64)
    for level in SOCKET_LEVELS:
        binary = cv2.adaptiveThreshold(smooth, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, block, level)
        binary[~seen] = 0
        binary[board_area] = 0
        count, labels, stats, centroids = cv2.connectedComponentsWithStats(binary)
        areas = stats[1:count, cv2.CC_STAT_AREA].astype(float)
        widths = stats[1:count, cv2.CC_STAT_WIDTH].astype(float)
        heights = stats[1:count, cv2.CC_STAT_HEIGHT].astype(float)
        centres = centroids[1:count]
        inside = np.bincount(labels.ravel(), weights=smooth.ravel().astype(np.float64), minlength=count)[1:count]
        inside /= np.maximum(areas, 1)
        xs = np.clip(np.round(centres[:, 0]).astype(int), 0, gray.shape[1] - 1)
        ys = np.clip(np.round(centres[:, 1]).astype(int), 0, gray.shape[0] - 1)
        area_mm2 = areas / MM ** 2
        keep = ((area_mm2 > gridfind.PIN_HOLE_MM2[0]) & (area_mm2 < gridfind.PIN_HOLE_MM2[1])
                & (np.maximum(widths, heights) <= 1.8 * np.minimum(widths, heights))
                & (around[ys, xs] - inside > gridfind.PIN_HOLE_CONTRAST))
        more = centres[keep]
        if len(more) and len(dots):
            apart = np.linalg.norm(more[:, None, :] - dots[None, :, :], axis=2).min(axis=1)
            more = more[apart > SOCKET_SAME_MM * MM]
        dots = np.vstack([dots, more]) if len(more) else dots
    return dots


def _fit_similarity(src, dst):
    """The turn, size and shift that best take `src` points onto `dst`, as a 2x3 matrix."""
    src_mid, dst_mid = src.mean(axis=0), dst.mean(axis=0)
    s, d = src - src_mid, dst - dst_mid
    spread = float((s ** 2).sum())
    if spread < 1e-9:
        return None
    a = float((s * d).sum()) / spread
    b = float((s[:, 0] * d[:, 1] - s[:, 1] * d[:, 0]).sum()) / spread
    m = np.array([[a, -b], [b, a]])
    return np.column_stack([m, dst_mid - m @ src_mid])


def _snap(affine, pins, dots, seen):
    """Settle a rough fit onto the dots its pins land near. Returns (affine, matched, visible)."""
    reach = gridfind.PIN_SNAP_MM * MM
    h, w = seen.shape
    for _ in range(3):
        placed = pins @ affine[:, :2].T + affine[:, 2]
        apart = np.linalg.norm(placed[:, None, :] - dots[None, :, :], axis=2)
        nearest = apart.argmin(axis=1)
        close = apart[np.arange(len(pins)), nearest] < reach
        if close.sum() < 4:
            break
        fitted = _fit_similarity(pins[close], dots[nearest[close]])
        if fitted is None:
            break
        affine = fitted
    placed = pins @ affine[:, :2].T + affine[:, 2]
    xs, ys = np.round(placed[:, 0]).astype(int), np.round(placed[:, 1]).astype(int)
    inside = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
    visible = np.zeros(len(pins), bool)
    visible[inside] = seen[ys[inside], xs[inside]]
    apart = np.linalg.norm(placed[:, None, :] - dots[None, :, :], axis=2).min(axis=1)
    return affine, int((visible & (apart < reach)).sum()), int(visible.sum())


def _locate(dots, seen, gray, desk_level, camera):
    """Fit the Uno's pin layout to the socket dots, at any place and turn.

    Returns (affine, matched, visible), with affine None when nothing fits.

    For each turn and size tried, every pairing of a dot with a pin says where the board
    would then be, and the places most pairings agree on are followed up: settled onto the
    dots and scored. The score is the number of sockets that land on a dot, plus the
    mounting holes that show desk through them.

    The mounting holes matter because sockets repeat. A fit that is one socket along, or
    half a turn round, still lands most of one header on dots, and on a poor photo it can
    land more than the right fit does. It puts the four mounting holes over circuit board,
    though, where the right fit shows desk through three or four of them.
    """
    directions = gridfind._pitch_directions(dots, MM)
    if len(dots) < 8 or not directions:
        return None, 0, 0
    pins = np.array([pin[:2] for pin in UNO_PINS.values()])
    cell = gridfind.UNO_VOTE_CELL_MM * MM
    starts = []
    for direction in directions:
        # Headers could point either way. Only the right way round puts every pin on a dot.
        for base in (direction, direction + 180.0):
            for angle in np.arange(base - 1.5, base + 1.51, 0.5):
                theta = np.deg2rad(angle)
                turn = MM * np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
                for zoom in UNO_SCALES:
                    placed = pins @ (zoom * turn).T
                    offsets = (dots[:, None, :] - placed[None, :, :]).reshape(-1, 2)
                    # Two offset grids of bins catch a cluster that falls on a bin's edge
                    for shift in (0.0, 0.5):
                        bins = np.floor(offsets / cell + shift).astype(np.int64)
                        key = bins[:, 0] * 1_000_003 + bins[:, 1]
                        keys, counts = np.unique(key, return_counts=True)
                        for top in np.argsort(counts)[::-1][:UNO_STARTS]:
                            if counts[top] < 4:
                                break
                            starts.append(np.column_stack([zoom * turn, offsets[key == keys[top]].mean(axis=0)]))
    best, best_rank, tried = (None, 0, 0), (0, 0), set()
    for start in starts:
        # The two grids of bins mostly find the same clusters
        rough = tuple(np.round(start.ravel() * 2).astype(int))
        if rough in tried:
            continue
        tried.add(rough)
        affine, matched, visible = _snap(start, pins, dots, seen)
        if matched < 4:
            continue
        settled = tuple(np.round(affine.ravel() * 4).astype(int))
        if settled in tried:
            continue
        tried.add(settled)
        zoom = float(np.hypot(affine[0, 0], affine[1, 0])) / MM
        if not UNO_SCALES[0] - 0.01 <= zoom <= UNO_SCALES[-1] + 0.01:
            continue
        if matched + len(MOUNT_HOLES) * MOUNT_HOLE_WORTH < best_rank[0]:
            continue  # could not win even with every mounting hole showing
        rank =(matched + MOUNT_HOLE_WORTH * _mount_hole_score(gray, desk_level, affine, camera), matched)
        if rank > best_rank:
            best, best_rank = (affine, matched, visible), rank
    return best


def find_uno(scene_img, valid, face_rect, camera):
    """Find the Uno anywhere in the scene outside the breadboard. Returns an Uno or None."""
    fx0, fy0, fx1, fy1 = face_rect
    gray = cv2.cvtColor(scene_img, cv2.COLOR_BGR2GRAY)
    # Leave out the breadboard itself, whose holes look just like sockets. Only a thin
    # margin, because the Arduino may sit right against the board.
    m = int(1.5 * MM)
    board_area = (slice(max(0, fy0 - m), fy1 + m), slice(max(0, fx0 - m), fx1 + m))
    seen = valid > 0
    desk_level = float(np.median(gray[seen][::101]))
    dots = _socket_dots(gray, seen, board_area)
    affine, matched, visible = _locate(dots, seen, gray, desk_level, camera)
    if affine is None or matched < MIN_MATCHED_PINS:
        return None

    # Try the fit moved a socket or two either way along the headers
    along = affine[:, 0] * bb.PITCH_MM
    best, best_score = affine, _mount_hole_score(gray, desk_level, affine, camera)
    for k in (-2, -1, 1, 2):
        shifted = affine.copy()
        shifted[:, 2] += k * along
        score = _mount_hole_score(gray, desk_level, shifted, camera)
        if score > best_score:
            best, best_score = shifted, score

    names = list(UNO_PINS)
    pins = np.array([UNO_PINS[name][:2] for name in names])
    uno = Uno(names=names, sockets=None, affine=best, matched=matched, visible=visible)
    uno.sockets = uno.place(pins).astype(np.float32)
    return uno


def board_hue(uno, lab):
    """The hue of a coloured circuit board, in degrees round the Lab a and b axes, or None.

    The first Arduino here was black, with nothing on it in any colour but the wires
    crossing it. A blue UNO R4 is tinted over two fifths of its area, all in one hue, and
    its brightest patches are as vivid as a wire. The board counts as coloured when one
    band of hue holds a fifth of it; wires across a black board hold a tenth at most.
    """
    spots = lab[uno.outline(lab.shape, margin_mm=-1.0) > 0][::7].astype(np.float32)
    if not len(spots):
        return None
    tinted = np.hypot(spots[:, 1] - 128, spots[:, 2] - 128) > BOARD_TINTED
    hue = np.degrees(np.arctan2(spots[:, 2] - 128, spots[:, 1] - 128))
    share, centre = max((float((tinted & (np.abs((hue - c + 180) % 360 - 180) < BOARD_HUE_BAND)).mean()), c)
                        for c in range(-180, 180, 10))
    return float(centre) if share >= BOARD_TINT_SHARE else None


def holder(uno, dark):
    """Mask of the black cradle an Arduino is mounted in, or None when it lies bare.

    A cradle shows as a black rim outside the board's outline, the same width all along a
    side. A connector that leans out over the rim is black too, but only where it stands,
    so the typical width along a side is the rim's own. The board's own edge shows black
    outside the outline as well, but for under a millimetre.
    """
    h, w = dark.shape
    out = np.arange(0.0, HOLDER_MOST_MM + 0.01, 0.25)
    widths = []
    # Each side as (a corner, the way along it, the way out from it), in the Uno's own millimetres
    sides = [((0, 0), (0, 1), (-1, 0), UNO_HEIGHT), ((UNO_WIDTH, 0), (0, 1), (1, 0), UNO_HEIGHT),
             ((0, 0), (1, 0), (0, -1), UNO_WIDTH), ((0, UNO_HEIGHT), (1, 0), (0, 1), UNO_WIDTH)]
    for corner, along, outward, length in sides:
        runs = []
        for s in np.arange(5.0, length - 4.99, 1.0):
            spots = uno.place(np.asarray(corner) + s * np.asarray(along) + out[:, None] * np.asarray(outward))
            xs, ys = np.round(spots[:, 0]).astype(int), np.round(spots[:, 1]).astype(int)
            inside = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
            black = np.zeros(len(out), bool)
            black[inside] = dark[ys[inside], xs[inside]] > 0
            starts = np.flatnonzero(black[out <= HOLDER_STARTS_MM])
            if not len(starts):
                runs.append(0.0)
                continue
            stops = np.flatnonzero(~black[starts[0]:])
            runs.append(float(out[starts[0] + stops[0]]) if len(stops) else HOLDER_MOST_MM)
        widths.append(float(np.median(runs)))
    if max(widths) < HOLDER_LEAST_MM:
        return None
    left, right, top, bottom = [width + 0.5 if width >= HOLDER_LEAST_MM else 0.0 for width in widths]
    corners = np.array([[-left, -top], [UNO_WIDTH + right, -top], [UNO_WIDTH + right, UNO_HEIGHT + bottom], [-left, UNO_HEIGHT + bottom]])
    mask = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(mask, np.round(uno.place(corners)).astype(np.int32), 255)
    return mask


def _housing_foot(uno, end, dark, reach_mm=9.0, around=None):
    """Where a housing that leans out past the Arduino's outline meets that outline.

    A housing is the only thing here taller than the headers, so the part of it beyond
    the outline is easy to isolate. The stretch right at the outline is its lowest visible
    part, just above the socket it is plugged into. Returns a scene point or None.

    `around` is the mask of a black cradle the Arduino sits in (see holder). A housing is
    as black as the cradle, so only what shows beyond the cradle's rim can be picked out.
    """
    h, w = dark.shape
    r = int(reach_mm * MM)
    cx, cy = int(round(end[0])), int(round(end[1]))
    x0, y0, x1, y1 = max(0, cx - r), max(0, cy - r), min(w, cx + r), min(h, cy + r)
    # Shrunk to the outer face of the header strips, which sit 1.27 mm inside the board edge
    outline = uno.outline(dark.shape, margin_mm=-1.0)[y0:y1, x0:x1]
    if around is not None:
        outline = outline | around[y0:y1, x0:x1]
    beyond = dark[y0:y1, x0:x1] & ~outline
    # A disc wider than a wire drops the wire itself and keeps the housing
    k = int(round(2.0 * MM)) | 1
    beyond = cv2.morphologyEx(beyond, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(beyond, connectivity=8)
    best, best_d = None, 4.0 * MM
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] < 1.5 * MM ** 2:
            continue
        ys, xs = np.nonzero(labels == i)
        d = np.hypot(xs + x0 - end[0], ys + y0 - end[1]).min()
        if d < best_d:
            best, best_d = i, d
    if best is None:
        return None
    to_outline = cv2.distanceTransform((outline == 0).astype(np.uint8), cv2.DIST_L2, 3)
    ys, xs = np.nonzero(labels == best)
    near = to_outline[ys, xs] < 2.0 * MM
    if near.sum() < 10:
        return None
    return np.array([xs[near].mean() + x0, ys[near].mean() + y0], dtype=np.float32)


def _bare_tip(end, heading):
    return np.asarray(end, dtype=np.float32) + np.asarray(heading, dtype=np.float32) * BARE_PIN_PAST_SHEATH * P


def reaches_socket(uno, end, heading):
    """Whether a wire with no connector, whose sheath stops at `end`, is at a socket there."""
    return float((np.linalg.norm(uno.sockets - _bare_tip(end, heading), axis=1) / P).min()) <= BARE_SOCKET_WITHIN


def socket_for_wire(uno, end, dark, camera, taken=(), bare_heading=None, around=None):
    """Which socket a wire is plugged into, given where its insulation stops (`end`).

    Returns (pin name, socket position, confidence 0..1, runner-up name or None).
    Sockets named in `taken` already hold another wire and are passed over.
    `around` is the mask of a cradle the Arduino sits in, if it has one (see holder).

    A wire with no connector (`bare_heading` gives the way it was heading) stops right at
    its socket, with a little bare metal beyond the sheath.

    A wire with a connector stops at the top of its housing, which leans by an amount that
    depends on how the wire tugs it, so the top alone is a poor guide. When the housing
    shows beyond the Arduino's outline, that visible part is followed back to the row of
    sockets. Otherwise the housing is assumed to stand straight up, which is only a rough
    guess.
    """
    end = np.asarray(end, dtype=np.float32)
    base = None
    if bare_heading is not None and reaches_socket(uno, end, bare_heading):
        base = _bare_tip(end, bare_heading)
    seen = _housing_foot(uno, end, dark, around=around) if base is None else None
    if seen is not None:
        # What shows past the outline is the housing's upper part, which the camera sees
        # pushed away from the point below it. Its socket is back along that line, where
        # the line crosses the row of sockets the housing stands in.
        toward_camera = camera.nadir - seen
        toward_camera = toward_camera / (np.linalg.norm(toward_camera) + 1e-6)
        row = uno.affine[:, 0] / np.linalg.norm(uno.affine[:, 0])
        start = uno.sockets[np.linalg.norm(uno.sockets - seen, axis=1).argmin()]
        system = np.array([toward_camera, -row]).T
        if abs(np.linalg.det(system)) > 0.5:  # not when the housing leans along its own row
            _, along_row = np.linalg.solve(system, start - seen)
            base = start + along_row * row
    if base is not None:
        d = np.linalg.norm(uno.sockets - base, axis=1) / P
        certainty_scale = 1.0
    else:
        lift = (camera.height_mm - HEADER_TOP_MM) / (camera.height_mm - HEADER_TOP_MM - HOUSING_LENGTH_MM)
        upright_tops = camera.nadir + (uno.sockets - camera.nadir) * lift
        d = np.linalg.norm(upright_tops - end, axis=1) / P
        certainty_scale = 0.4
    d = d.copy()
    d[[name in taken for name in uno.names]] = np.inf
    first, second = np.argsort(d)[:2]
    if d[first] > 3.5:
        return None
    margin = float(d[second] - d[first])
    certainty = float(np.clip(margin, 0.1, 0.9)) * certainty_scale
    runner_up = uno.names[second] if margin < 0.35 else None
    return uno.names[first], uno.sockets[first], certainty, runner_up
