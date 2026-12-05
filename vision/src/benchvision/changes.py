"""Find what changed between two flattened views, and work out which holes it plugs into.

Comparing against the previous view means a new part only has to be understood on its
own, however crowded the board already is. Thresholds here were set on synthetic images
and will need tuning against real photos.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np

from .layout import PITCH
from .rectify import hole_response

L_THRESHOLD = 16.0
CHROMA_THRESHOLD = 9.0
SHADOW_RATIO = 0.55
MIN_BLOB_MM2 = 2.0
MERGE_GAP_MM = 30.0
CUT_OFF_GAP_MM = 90.0  # a wire leaving the board and reaching the Uno crosses the unwatched desk
RESISTOR_MAX_MM = 30.0
WIRE_END_REACH_PITCHES = 2.0
RESISTOR_MAX_BLACK = 0.08
HOUSING_HEIGHT_MM = 14.0
HOUSING_RADIUS_MM = 1.0
BLACK_L = 75.0
BLACK_CHROMA = 12.0
BLACK_WIRE_MAX_CONF = 0.45  # below the verify threshold, so black wire ends are confirmed with the user
CONNECTOR_MAX_MM2 = 40.0
CONNECTOR_GAP_MM = 12.0
COVERED_RATIO = 0.75
PATCH_MM = 1.6
LIGHTING_SCALE_MM = 3.0
UNTOUCHED_DIFFERENCE = 10.0  # grey levels, averaged around a terminal
CHANGED_DIFFERENCE = 25.0
MIN_HOLE_SIGNAL = 6.0


@dataclass
class Blob:
    mask: np.ndarray  # bool, same size as the view
    area_mm2: float
    color: str
    ends: list[np.ndarray]
    length_mm: float
    centroid: np.ndarray
    cut_off: bool = False  # runs off the edge of the watched area, like a wire passing over the desk
    zone: int = 0  # 0 on the breadboard, otherwise which Uno header it's at
    black_share: float = 0.0  # share of the blob that is black, as connectors are


@dataclass
class Geometry:
    """What the camera's position does to tall objects in the flattened view."""

    nadir: np.ndarray  # view px directly below the camera
    height_mm: float  # camera height above the board's surface

    def lean(self, point: np.ndarray, height_mm: float) -> np.ndarray:
        """How far something this tall appears displaced from its base, in view px."""
        return (point - self.nadir) * height_mm / max(self.height_mm - height_mm, 1.0)


def _lab(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)


def change_mask(before: np.ndarray, after: np.ndarray, px_per_mm: float) -> np.ndarray:
    """Pixels that really changed, ignoring exposure drift, soft shadows and small misalignment."""
    lab_before, lab_after = _lab(before), _lab(after)
    sample = (lab_before[..., 0] > 40) & (lab_after[..., 0] > 40)
    if sample.any():
        lab_after[..., 0] *= float(np.median(lab_before[..., 0][sample] / lab_after[..., 0][sample]))

    # A pixel only counts as changed if it differs from its whole neighbourhood before,
    # which absorbs alignment errors of a pixel or two along edges.
    kernel = np.ones((5, 5), np.uint8)
    above = lab_after - cv2.dilate(lab_before, kernel)
    below = cv2.erode(lab_before, kernel) - lab_after
    difference = np.maximum(np.maximum(above, below), 0)
    d_light = difference[..., 0]
    d_chroma = np.hypot(difference[..., 1], difference[..., 2])

    ratio = (lab_after[..., 0] + 5) / (lab_before[..., 0] + 5)
    shadow_like = (d_chroma < CHROMA_THRESHOLD) & (ratio > SHADOW_RATIO) & (ratio < 1.0)
    changed = (d_chroma > CHROMA_THRESHOLD) | ((d_light > L_THRESHOLD) & ~shadow_like)

    mask = changed.astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    closing = max(3, round(0.8 * px_per_mm)) | 1
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (closing, closing)))
    return mask.astype(bool)


def color_name(lab_pixels: np.ndarray) -> str:
    """Name the dominant colour of some Lab pixels."""
    if len(lab_pixels) == 0:
        return "unknown"
    a = lab_pixels[:, 1] - 128
    b = lab_pixels[:, 2] - 128
    chroma = np.hypot(a, b)
    colorful = chroma > 22
    if colorful.mean() > 0.12:
        hue = float(np.degrees(np.arctan2(np.median(b[colorful]), np.median(a[colorful]))) % 360)
        strength = float(np.median(chroma[colorful]))
        light = float(np.median(lab_pixels[colorful, 0]))
        if 50 < hue < 95 and strength < 45 and light > 140:
            return "tan"
        for limit, name in ((48, "red"), (75, "orange"), (112, "yellow"), (200, "green"), (305, "blue"), (350, "purple"), (360, "red")):
            if hue < limit:
                return name
    light = float(np.median(lab_pixels[:, 0]))
    if light < 90:
        return "black"
    return "white" if light > 190 else "gray"


def _geodesic_ends(mask: np.ndarray, step: int = 3) -> tuple[list[np.ndarray], float]:
    """The two points furthest apart when walking inside the mask, and that distance."""
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return [], 0.0
    left, top = int(xs.min()), int(ys.min())
    crop = mask[top : int(ys.max()) + 1, left : int(xs.max()) + 1].astype(np.uint8)
    # Any set pixel keeps its cell set, so thin leads don't break up at low resolution.
    size = (max(1, crop.shape[1] // step), max(1, crop.shape[0] // step))
    small = cv2.resize(crop * 255, size, interpolation=cv2.INTER_AREA) > 0
    points = np.argwhere(small)
    if len(points) == 0:
        return [], 0.0

    def farthest(start: tuple[int, int]) -> tuple[tuple[int, int], int]:
        seen = {start}
        queue = deque([(start, 0)])
        last, last_distance = start, 0
        while queue:
            (y, x), distance = queue.popleft()
            last, last_distance = (y, x), distance
            for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                ny, nx = y + dy, x + dx
                if 0 <= ny < small.shape[0] and 0 <= nx < small.shape[1] and small[ny, nx] and (ny, nx) not in seen:
                    seen.add((ny, nx))
                    queue.append(((ny, nx), distance + 1))
        return last, last_distance

    first, _ = farthest(tuple(points[len(points) // 2]))
    second, distance = farthest(first)
    scale_x = crop.shape[1] / size[0]
    scale_y = crop.shape[0] / size[1]
    origin = np.array([left, top], float)
    ends = [
        origin + (np.array([first[1], first[0]]) + 0.5) * (scale_x, scale_y),
        origin + (np.array([second[1], second[0]]) + 0.5) * (scale_x, scale_y),
    ]
    return ends, distance * step


def _blob_color(lab: np.ndarray, mask: np.ndarray) -> str:
    """Colour of a blob's core. Its edge pixels blend with whatever lies underneath."""
    core = cv2.erode(mask.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    return color_name(lab[core if core.sum() >= 20 else mask])


def _black_share(lab: np.ndarray, mask: np.ndarray) -> float:
    pixels = lab[mask]
    if len(pixels) == 0:
        return 0.0
    chroma = np.hypot(pixels[:, 1] - 128, pixels[:, 2] - 128)
    return float(((pixels[:, 0] < BLACK_L) & (chroma < BLACK_CHROMA)).mean())


def find_blobs(mask: np.ndarray, view: np.ndarray, px_per_mm: float) -> list[Blob]:
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    blobs = []
    for index in range(1, count):
        area = stats[index, cv2.CC_STAT_AREA] / px_per_mm**2
        if area < MIN_BLOB_MM2:
            continue
        # Work within the blob's bounding box, which is much quicker than the whole view. The
        # border keeps erosion at the blob's edge the same as on the whole view.
        x, y, w, h = stats[index, :4]
        x, y = max(0, x - 3), max(0, y - 3)
        box = (slice(y, stats[index, 1] + h + 3), slice(x, stats[index, 0] + w + 3))
        inside = labels[box] == index
        lab = _lab(view[box])
        blob_mask = np.zeros(mask.shape, bool)
        blob_mask[box] = inside
        ends, length_px = _geodesic_ends(inside)
        ends = [end + (x, y) for end in ends]
        blobs.append(
            Blob(blob_mask, area, _blob_color(lab, inside), ends, length_px / px_per_mm, centroids[index].copy(),
                 black_share=_black_share(lab, inside))
        )
    return blobs


def mark_cut_off(blobs: list[Blob], watch: np.ndarray, px_per_mm: float) -> None:
    """Flag blobs that reach the edge of the watched area, so they can join up across the gap."""
    size = round(1.5 * px_per_mm) | 1
    edge = watch & ~cv2.erode(watch.astype(np.uint8), np.ones((size, size), np.uint8)).astype(bool)
    count, zones, stats, _ = cv2.connectedComponentsWithStats(watch.astype(np.uint8))
    # The breadboard is the largest watched area; each Uno header is a separate, smaller one.
    board_zone = int(stats[1:count, cv2.CC_STAT_AREA].argmax()) + 1 if count > 1 else 0
    for blob in blobs:
        blob.cut_off = bool((blob.mask & edge).any())
        zone = int(np.bincount(zones[blob.mask]).argmax()) if blob.mask.any() else 0
        blob.zone = 0 if zone == board_zone else zone


def merge_pieces(blobs: list[Blob], view: np.ndarray, px_per_mm: float) -> list[Blob]:
    """Rejoin a part that an earlier part splits into pieces, such as a wire passing under another."""
    lab = _lab(view)
    groups: list[list[Blob]] = []
    for blob in sorted(blobs, key=lambda b: -b.area_mm2):
        for group in groups:
            # Only a wire from the breadboard to the Uno crosses the unwatched gap.
            both_cut = blob.cut_off and any(
                member.cut_off and member.zone != blob.zone and 0 in (member.zone, blob.zone) for member in group
            )
            limit = CUT_OFF_GAP_MM if both_cut else MERGE_GAP_MM
            if group[0].color == blob.color and _gap_mm(group, blob, px_per_mm) < limit:
                group.append(blob)
                break
        else:
            groups.append([blob])

    merged = []
    for group in groups:
        if len(group) == 1:
            merged.append(group[0])
            continue
        mask = np.logical_or.reduce([b.mask for b in group])
        best_pair, best_distance = _farthest_pair([e for b in group for e in b.ends])
        ys, xs = np.nonzero(mask)
        merged.append(
            Blob(mask, sum(b.area_mm2 for b in group), _blob_color(lab, mask), best_pair,
                 best_distance / px_per_mm, np.array([xs.mean(), ys.mean()]), any(b.cut_off for b in group),
                 _black_share(lab, mask))
        )
    return _attach_connectors(merged, px_per_mm)


def _attach_connectors(blobs: list[Blob], px_per_mm: float) -> list[Blob]:
    """A wire's black connector can get cut off from it where it crosses the black header."""
    blobs = sorted(blobs, key=lambda b: -b.area_mm2)
    kept: list[Blob] = []
    for blob in blobs:
        host = None
        if blob.color in ("black", "gray") and blob.area_mm2 < CONNECTOR_MAX_MM2:
            for other in kept:
                if other.color != blob.color and _gap_mm([other], blob, px_per_mm) < CONNECTOR_GAP_MM:
                    host = other
                    break
        if host is None:
            kept.append(blob)
            continue
        pair, longest = _farthest_pair(host.ends + blob.ends)
        host.mask = host.mask | blob.mask
        host.black_share = (host.black_share * host.area_mm2 + blob.black_share * blob.area_mm2) / (host.area_mm2 + blob.area_mm2)
        host.area_mm2 += blob.area_mm2
        host.ends = pair
        host.length_mm = max(host.length_mm, longest / px_per_mm)
    return kept


def _farthest_pair(points: list[np.ndarray]) -> tuple[list[np.ndarray], float]:
    pair, longest = points[:2], -1.0
    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            distance = float(np.linalg.norm(points[i] - points[j]))
            if distance > longest:
                pair, longest = [points[i], points[j]], distance
    return pair, longest


def _gap_mm(group: list[Blob], blob: Blob, px_per_mm: float) -> float:
    distances = [np.linalg.norm(a - b) for member in group for a in member.ends for b in blob.ends]
    return float(min(distances, default=1e9)) / px_per_mm


def classify(blob: Blob) -> tuple[str, float]:
    """A rough guess from shape and colour. A trained model should replace this."""
    width = blob.area_mm2 / max(blob.length_mm, 1.0)
    if blob.color == "tan" and blob.length_mm < 40:
        return "resistor", 0.7
    # Metal-film resistors are blue. Jumper wires end in black connectors; resistors don't.
    if blob.color == "blue" and blob.length_mm < RESISTOR_MAX_MM and blob.black_share < RESISTOR_MAX_BLACK:
        return "resistor", 0.6
    if blob.length_mm < 13 and width > 3.3:
        return ("button", 0.6) if blob.color in ("black", "gray") else ("led", 0.6)
    if blob.length_mm >= 8:
        return "wire", 0.7
    return "unknown", 0.2


class HoleReader:
    """Per-terminal view of what changed, used to place leads."""

    def __init__(self, positions: dict[str, np.ndarray], px_per_mm: float) -> None:
        self.ids = list(positions)
        self.points = np.array([positions[i] for i in self.ids])
        self.index = {tid: i for i, tid in enumerate(self.ids)}
        self.px_per_mm = px_per_mm
        self.pitch_px = PITCH * px_per_mm

    def move(self, positions: dict[str, np.ndarray]) -> None:
        """Update terminals that have moved, such as the Uno's pins."""
        for tid, point in positions.items():
            if tid in self.index:
                self.points[self.index[tid]] = point

    def openness(self, view: np.ndarray) -> np.ndarray:
        """How much each terminal still looks like a small dark hole."""
        gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
        response = hole_response(gray, self.px_per_mm)
        size = max(3, round(1.0 * self.px_per_mm)) | 1
        smooth = cv2.blur(response, (size, size))
        xs = np.clip(np.round(self.points[:, 0]).astype(int), 0, gray.shape[1] - 1)
        ys = np.clip(np.round(self.points[:, 1]).astype(int), 0, gray.shape[0] - 1)
        return smooth[ys, xs]

    def compare(self, before: np.ndarray, after: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Returns (covered, untouched) per terminal, between two views.

        Covered means something now sits in or over the hole. Untouched means the hole and
        its surroundings look just as they did, so nothing can have been plugged into it. A
        black connector over a hole still looks like a dark hole, so darkness alone can't
        tell, but it changes the hole's surroundings.
        """
        was = self.openness(before)
        now = self.openness(after)
        signal = was > MIN_HOLE_SIGNAL
        gain = float(np.median(now[signal] / was[signal])) if signal.any() else 1.0
        now = now / max(gain, 1e-3)
        difference = self.surroundings_changed(before, after)
        covered = (signal & (now < COVERED_RATIO * was)) | (difference > CHANGED_DIFFERENCE)
        return covered, difference < UNTOUCHED_DIFFERENCE

    def surroundings_changed(self, before: np.ndarray, after: np.ndarray) -> np.ndarray:
        """Average brightness change in a small patch around each terminal, allowing for exposure."""
        a = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY).astype(np.float32)
        b = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY).astype(np.float32)
        xs = np.clip(np.round(self.points[:, 0]).astype(int), 0, a.shape[1] - 1)
        ys = np.clip(np.round(self.points[:, 1]).astype(int), 0, a.shape[0] - 1)
        bright = (a[ys, xs] > 20) & (b[ys, xs] > 20)
        gain = float(np.median(a[ys, xs][bright] / b[ys, xs][bright])) if bright.any() else 1.0
        # Subtract each image's local average, so gradual changes in lighting cancel out.
        sigma = LIGHTING_SCALE_MM * self.px_per_mm
        a -= cv2.GaussianBlur(a, (0, 0), sigma)
        b = b * gain
        b -= cv2.GaussianBlur(b, (0, 0), sigma)
        size = max(3, round(PATCH_MM * self.px_per_mm)) | 1
        difference = cv2.blur(np.abs(a - b), (size, size))
        return difference[ys, xs]

    def near(self, point: np.ndarray, radius_px: float, free: np.ndarray) -> np.ndarray:
        distances = np.linalg.norm(self.points - point, axis=1)
        return np.nonzero((distances < radius_px) & free)[0]


def black_mask(view: np.ndarray) -> np.ndarray:
    lab = _lab(view)
    chroma = np.hypot(lab[..., 1] - 128, lab[..., 2] - 128)
    return (lab[..., 0] < BLACK_L) & (chroma < BLACK_CHROMA)


def _bar_coverage(mask: np.ndarray, start: np.ndarray, end: np.ndarray, radius_px: float) -> float:
    """Fraction of a thick line that lies on the mask."""
    x0 = int(min(start[0], end[0]) - radius_px - 2)
    y0 = int(min(start[1], end[1]) - radius_px - 2)
    x1 = int(max(start[0], end[0]) + radius_px + 3)
    y1 = int(max(start[1], end[1]) + radius_px + 3)
    h, w = mask.shape
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    canvas = np.zeros((y1 - y0, x1 - x0), np.uint8)
    a = (round(float(start[0]) - x0), round(float(start[1]) - y0))
    b = (round(float(end[0]) - x0), round(float(end[1]) - y0))
    cv2.line(canvas, a, b, 1, max(1, round(radius_px * 2)))
    drawn = canvas > 0
    if not drawn.any():
        return 0.0
    return float(mask[y0:y1, x0:x1][drawn].mean())


@dataclass
class WireContext:
    black: np.ndarray  # black pixels anywhere in the view
    reader: HoleReader
    free: np.ndarray  # terminal has nothing recorded in it
    still_open: np.ndarray  # terminal visibly still an open hole
    is_uno: np.ndarray
    geometry: Geometry


def locate_wire_end(end: np.ndarray, blob: Blob, ctx: WireContext, taken: int | None = None) -> tuple[int | None, float]:
    """Find the terminal a wire end plugs into. Returns (terminal index, confidence).

    A Dupont connector stands upright, so with a close camera it appears as a black bar
    leaning away from the point below the camera, with its foot at the hole. Each nearby
    terminal that could be occupied is scored on whether such a bar starts there.
    """
    reader, geometry = ctx.reader, ctx.geometry
    radius = HOUSING_RADIUS_MM * reader.px_per_mm
    search = np.linalg.norm(geometry.lean(end, HOUSING_HEIGHT_MM)) + WIRE_END_REACH_PITCHES * reader.pitch_px
    candidates = reader.near(end, search, ctx.free & ~ctx.still_open)
    if taken is not None:
        candidates = candidates[candidates != taken]
    if len(candidates) == 0:
        return None, 0.0

    grown = cv2.dilate(blob.mask.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    new_black = ctx.black & grown
    past_weight = 0.0 if blob.color == "black" else 0.3
    scored = []
    for index in candidates:
        foot = reader.points[index]
        lean = geometry.lean(foot, HOUSING_HEIGHT_MM)
        top = foot + lean
        direction = lean / max(np.linalg.norm(lean), 1e-6)
        # On the Uno the connector sits on a black header, so old black pixels count too.
        bar_mask = ctx.black if ctx.is_uno[index] else new_black
        inside = _bar_coverage(bar_mask, foot, top, radius)
        before = _bar_coverage(new_black, foot - direction * 2.2 * radius, foot - direction * 1.4 * radius, radius * 0.6)
        past = _bar_coverage(new_black, top + direction * 1.8 * radius, top + direction * 2.6 * radius, radius * 0.6)
        scored.append((inside - 0.6 * before - past_weight * past, index))
    scored.sort(key=lambda item: -item[0])
    best_score, best_index = scored[0]
    if best_score > 0.45:
        runner_up = scored[1][0] if len(scored) > 1 else 0.0
        # Neighbouring terminals score alike along the bar, so the margin matters most.
        confidence = float(np.clip(0.05 + 2.5 * (best_score - runner_up), 0.2, 0.97))
        return int(best_index), _black_wire_cap(blob, confidence)

    # No connector visible: a flat jumper, so the end of the blob is the hole.
    distances = np.linalg.norm(reader.points[candidates] - end, axis=1)
    order = np.argsort(distances)
    nearest = candidates[order[0]]
    margin = (distances[order[1]] - distances[order[0]]) / reader.pitch_px if len(order) > 1 else 1.0
    confidence = float(np.clip(0.3 + margin, 0.2, 0.8))
    if distances[order[0]] > 1.0 * reader.pitch_px:
        confidence = min(confidence, 0.3)
    return int(nearest), _black_wire_cap(blob, confidence)


def _black_wire_cap(blob: Blob, confidence: float) -> float:
    """A black wire and its black connector look alike, so where its foot is stays a guess."""
    return min(confidence, BLACK_WIRE_MAX_CONF) if blob.color == "black" else confidence


def place_two_ended(blob, reader, changed, free) -> tuple[list[int], float]:
    """Leads of a part lying between two holes: the outermost changed holes along its length."""
    ends = blob.ends
    if len(ends) < 2:
        return [], 0.0
    axis = ends[1] - ends[0]
    length = float(np.linalg.norm(axis))
    if length < 1:
        return [], 0.0
    axis = axis / length
    normal = np.array([-axis[1], axis[0]])
    offsets = reader.points - blob.centroid
    along = offsets @ axis
    across = np.abs(offsets @ normal)
    reach = length / 2 + 1.6 * reader.pitch_px
    usable = changed & free & (across < 1.6 * reader.pitch_px) & (np.abs(along) < reach)
    indices = np.nonzero(usable)[0]
    if len(indices) < 2:
        return [], 0.0
    first = indices[along[indices].argmin()]
    last = indices[along[indices].argmax()]
    if first == last:
        return [], 0.0
    return [int(first), int(last)], 0.75


def place_led(blob, reader, free, geometry) -> tuple[list[int], float]:
    """An LED hides its legs, so use where its base must be: two neighbouring rows under the dome."""
    base = blob.centroid - geometry.lean(blob.centroid, 7.0)
    best, best_distance = [], float("inf")
    for tid, index in reader.index.items():
        if not free[index] or tid.startswith(("uno:", "T", "B")):
            continue
        column, row = tid[0], int(tid[1:])
        neighbour = reader.index.get(f"{column}{row + 1}")
        if neighbour is None or not free[neighbour]:
            continue
        middle = (reader.points[index] + reader.points[neighbour]) / 2
        distance = float(np.linalg.norm(middle - base))
        if distance < best_distance:
            best, best_distance = [index, neighbour], distance
    if not best or best_distance > 1.5 * reader.pitch_px:
        return best, 0.2
    return best, float(np.clip(0.8 - 0.5 * best_distance / reader.pitch_px, 0.3, 0.8))


def place_button(blob, reader, free, geometry) -> tuple[list[int], float]:
    """A tact switch straddles the centre channel with pins two rows apart."""
    base = blob.centroid - geometry.lean(blob.centroid, 4.0)
    best, best_distance = [], float("inf")
    row = 1
    while f"e{row + 2}" in reader.index:
        pins = [reader.index[f"{column}{r}"] for column in "ef" for r in (row, row + 2)]
        if all(free[p] for p in pins):
            middle = reader.points[pins].mean(axis=0)
            distance = float(np.linalg.norm(middle - base))
            if distance < best_distance:
                best, best_distance = pins, distance
        row += 1
    if not best or best_distance > 2.0 * reader.pitch_px:
        return best, 0.2
    return best, float(np.clip(0.8 - 0.4 * best_distance / reader.pitch_px, 0.3, 0.8))


def removal_fraction(blob: Blob, still_different: np.ndarray) -> float:
    """How much of a changed area now looks like the empty board again.

    still_different is change_mask(baseline, current): where the view differs from the empty board.
    """
    return 1.0 - float(still_different[blob.mask].mean())
