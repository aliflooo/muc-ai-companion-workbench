"""A simple 3D-ish renderer of the bench, so the pipeline can be tested with known answers.

This checks geometry and logic. It says little about real-world accuracy: real parts,
lighting and cameras are messier than these drawings.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from .layout import BOARD_TOP, UNO_HEADERS, UNO_HEIGHT, UNO_PINS, UNO_WIDTH, PlacedPart, Workspace
from .mat import render_mat

UNO_TOP = 13.0  # top of the Uno's header strips
HOUSING = 14.0  # height of a Dupont connector
TEXTURE_PX_PER_MM = 12.0

COLORS = {  # BGR
    "red": (40, 40, 200),
    "green": (70, 150, 40),
    "blue": (190, 90, 30),
    "yellow": (50, 200, 225),
    "orange": (30, 120, 235),
    "purple": (150, 50, 120),
    "black": (32, 32, 32),
}
_LEAD = (175, 175, 175)
_RESISTOR_BODY = (135, 180, 215)
_BANDS = ((60, 60, 150), (40, 40, 40), (50, 90, 170), (60, 170, 200))


class Camera:
    def __init__(self, width: int, height: int, hfov_deg: float, position, tilt_deg=(0.0, 0.0, 0.0)):
        self.width, self.height = width, height
        self.f = (width / 2) / math.tan(math.radians(hfov_deg) / 2)
        self.K = np.array([[self.f, 0, width / 2], [0, self.f, height / 2], [0, 0, 1.0]])
        self.R, _ = cv2.Rodrigues(np.deg2rad(np.array(tilt_deg, float)))
        self.position = np.array(position, float)

    def project(self, points) -> np.ndarray:
        """Mat coordinates (x, y, height above mat) in mm -> image pixels."""
        delta = np.atleast_2d(points).astype(float) - self.position
        camera = np.column_stack([delta[:, 0], delta[:, 1], -delta[:, 2]]) @ self.R.T
        pixels = camera @ self.K.T
        return pixels[:, :2] / pixels[:, 2:3]

    def scale_at(self, height: float) -> float:
        """Image pixels per mm for something at this height."""
        return self.f / (self.position[2] - height)

    def plane_homography(self, height: float) -> np.ndarray:
        """Mat (x, y) in mm at a given height -> image pixels."""
        corners = np.array([[0, 0], [100, 0], [100, 100], [0, 100]], np.float32)
        lifted = np.column_stack([corners, np.full(4, height)])
        return cv2.getPerspectiveTransform(corners, self.project(lifted).astype(np.float32))


def overhead_camera(ws: Workspace, width=1920, height=1080, hfov_deg=65.0, margin=1.06, tilt_deg=(0, 0, 0), offset=(0, 0)):
    """A camera above the mat's centre, just far enough away to fit the whole mat."""
    half = math.tan(math.radians(hfov_deg) / 2)
    z = max(ws.width * margin / (2 * half), ws.height * margin / (2 * half * height / width))
    position = (ws.width / 2 + offset[0], ws.height / 2 + offset[1], z)
    return Camera(width, height, hfov_deg, position, tilt_deg)


def _board_texture(ws: Workspace) -> np.ndarray:
    s = TEXTURE_PX_PER_MM
    board = ws.board
    texture = np.full((round(board.height * s), round(board.width * s), 3), (226, 232, 234), np.uint8)
    channel_y = (board.hole_xy("f", 1)[1] + board.hole_xy("e", 1)[1]) / 2
    cv2.rectangle(
        texture,
        (0, round((channel_y - 1.2) * s)),
        (texture.shape[1], round((channel_y + 1.2) * s)),
        (200, 206, 208),
        -1,
    )
    holes = board.holes()
    half_hole = 0.6 * s
    for hole_id, (x, y, _, _) in holes.items():
        corner_a = (round(x * s - half_hole), round(y * s - half_hole))
        corner_b = (round(x * s + half_hole), round(y * s + half_hole))
        cv2.rectangle(texture, corner_a, corner_b, (34, 34, 36), -1, cv2.LINE_AA)
    # Rail stripes and row numbers break the grid's repetition, as on a real board.
    y_top = holes["T-:1"][1], holes["T+:1"][1]
    y_bottom = holes["B+:1"][1], holes["B-:1"][1]
    for y, color in ((y_top[0] - 1.8, (190, 90, 40)), (y_top[1] + 1.8, (50, 50, 190)),
                     (y_bottom[0] - 1.8, (50, 50, 190)), (y_bottom[1] + 1.8, (190, 90, 40))):
        cv2.line(texture, (round(2 * s), round(y * s)), (round((board.width - 2) * s), round(y * s)), color, 2, cv2.LINE_AA)
    for row in range(1, board.rows + 1):
        if row == 1 or row % 5 == 0:
            for column, dy in (("j", -1.6), ("a", 2.2)):
                x, y = board.hole_xy(column, row)
                cv2.putText(texture, str(row), (round((x - 1.2) * s), round((y + dy) * s)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.45, (120, 120, 120), 1, cv2.LINE_AA)
    return texture


def _uno_texture(pcb=(125, 110, 20)) -> np.ndarray:
    s = TEXTURE_PX_PER_MM
    texture = np.full((round(UNO_HEIGHT * s), round(UNO_WIDTH * s), 3), pcb, np.uint8)
    cv2.rectangle(texture, (round(-5 * s), round(10 * s)), (round(16 * s), round(22 * s)), (190, 190, 190), -1)
    cv2.rectangle(texture, (0, round(36 * s)), (round(13 * s), round(45 * s)), (30, 30, 30), -1)
    cv2.rectangle(texture, (round(28 * s), round(28 * s)), (round(63 * s), round(36 * s)), (35, 35, 35), -1)
    for first, last in UNO_HEADERS:
        x0, y0 = UNO_PINS[first][:2]
        x1, y1 = UNO_PINS[last][:2]
        left, right = min(x0, x1) - 1.27, max(x0, x1) + 1.27
        cv2.rectangle(texture, (round(left * s), round((y0 - 1.27) * s)), (round(right * s), round((y0 + 1.27) * s)),
                      (58, 58, 62), -1, cv2.LINE_AA)
    for x, y, _ in UNO_PINS.values():
        half = 0.9 * s
        cv2.rectangle(texture, (round(x * s - half), round(y * s - half)), (round(x * s + half), round(y * s + half)),
                      (8, 8, 8), -1)
    return texture


class SyntheticBench:
    def __init__(self, ws: Workspace, seed: int = 0, desk=(92, 112, 128), show_mat: bool = True, clutter: int = 0, uno_angle_deg: float = 0.0, uno_pcb=(125, 110, 20)):
        self.ws = ws
        self.rng = np.random.default_rng(seed)
        self.desk = desk
        self.show_mat = show_mat
        self.clutter = clutter
        self.uno_angle_deg = uno_angle_deg
        self.mat = render_mat(ws, TEXTURE_PX_PER_MM)
        self.board = _board_texture(ws)
        self.uno = _uno_texture(uno_pcb)

    def _terminal_point(self, terminal_id: str) -> np.ndarray:
        t = self.ws.terminals[terminal_id]
        height = UNO_TOP if t.group == "uno" else BOARD_TOP
        return np.array([t.x, t.y, height])

    def _paste_plane(self, image, camera, texture, xy, height, angle_deg=0.0):
        s = TEXTURE_PX_PER_MM
        plane = camera.plane_homography(height)
        c, n = math.cos(math.radians(angle_deg)), math.sin(math.radians(angle_deg))
        placement = np.array([[c / s, -n / s, xy[0]], [n / s, c / s, xy[1]], [0, 0, 1.0]])
        size = (image.shape[1], image.shape[0])
        warped = cv2.warpPerspective(texture, plane @ placement, size, flags=cv2.INTER_AREA)
        mask = cv2.warpPerspective(np.full(texture.shape[:2], 255, np.uint8), plane @ placement, size)
        alpha = (mask[..., None] / 255.0)
        image[:] = (image * (1 - alpha) + warped * alpha).astype(np.uint8)

    def _shadow(self, image, camera, draw, strength=0.35, blur_mm=1.2):
        """Darken the image using a mask drawn by `draw`."""
        mask = np.zeros(image.shape[:2], np.float32)
        draw(mask)
        sigma = max(0.5, blur_mm * camera.scale_at(BOARD_TOP))
        mask = cv2.GaussianBlur(mask, (0, 0), sigma)
        image[:] = (image * (1 - strength * mask[..., None])).astype(np.uint8)

    def _draw_wire(self, image, camera, part: PlacedPart, rng):
        a = self._terminal_point(part.between[0])
        b = self._terminal_point(part.between[1])
        a_top, b_top = a + (0, 0, HOUSING), b + (0, 0, HOUSING)
        span = np.linalg.norm(b[:2] - a[:2])
        lift = np.array([0, 0, 5 + 0.25 * span])
        side = np.array([b[1] - a[1], a[0] - b[0], 0]) / max(span, 1e-3) * rng.uniform(-0.2, 0.2) * span
        c1 = a_top + (b_top - a_top) * 0.25 + lift + side
        c2 = a_top + (b_top - a_top) * 0.75 + lift + side
        t = np.linspace(0, 1, 60)[:, None]
        curve = (1 - t) ** 3 * a_top + 3 * (1 - t) ** 2 * t * c1 + 3 * (1 - t) * t**2 * c2 + t**3 * b_top
        color = COLORS[part.color]
        scale = camera.scale_at(a_top[2])
        path = camera.project(curve)

        shadow_path = curve.copy()
        shadow_path[:, 2] = BOARD_TOP
        shadow_path[:, :2] += 2.0
        points = camera.project(shadow_path).astype(np.int32)
        self._shadow(image, camera, lambda m: cv2.polylines(m, [points], False, 1.0, max(1, round(1.8 * scale)), cv2.LINE_AA))

        cv2.polylines(image, [path.astype(np.int32)], False, color, max(1, round(1.5 * scale)), cv2.LINE_AA)
        for foot, top in ((a, a_top), (b, b_top)):
            ends = camera.project(np.array([foot, top])).astype(np.int32)
            cv2.line(image, tuple(ends[0]), tuple(ends[1]), (26, 26, 26), max(2, round(2.5 * scale)), cv2.LINE_AA)

    def _draw_resistor(self, image, camera, part: PlacedPart, rng):
        a = self._terminal_point(part.between[0])
        b = self._terminal_point(part.between[1])
        body_z = BOARD_TOP + 4.0
        direction = (b[:2] - a[:2]) / np.linalg.norm(b[:2] - a[:2])
        middle = (a[:2] + b[:2]) / 2
        end_a = np.array([*(middle - direction * 3.15), body_z])
        end_b = np.array([*(middle + direction * 3.15), body_z])
        scale = camera.scale_at(body_z)

        shade = np.array([[*(middle - direction * 3.15 + 1.5), BOARD_TOP], [*(middle + direction * 3.15 + 1.5), BOARD_TOP]])
        points = camera.project(shade).astype(np.int32)
        self._shadow(image, camera, lambda m: cv2.line(m, tuple(points[0]), tuple(points[1]), 1.0, max(1, round(2.4 * scale)), cv2.LINE_AA))

        lead_path_a = camera.project(np.array([a, [*a[:2], body_z], end_a])).astype(np.int32)
        lead_path_b = camera.project(np.array([b, [*b[:2], body_z], end_b])).astype(np.int32)
        cv2.polylines(image, [lead_path_a], False, _LEAD, max(1, round(0.6 * scale)), cv2.LINE_AA)
        cv2.polylines(image, [lead_path_b], False, _LEAD, max(1, round(0.6 * scale)), cv2.LINE_AA)
        ends = camera.project(np.array([end_a, end_b])).astype(np.int32)
        cv2.line(image, tuple(ends[0]), tuple(ends[1]), _RESISTOR_BODY, max(2, round(2.4 * scale)), cv2.LINE_AA)
        for fraction, band in zip((0.2, 0.38, 0.56, 0.82), _BANDS):
            centre = end_a + (end_b - end_a) * fraction
            left = centre + (*(np.array([-direction[1], direction[0]]) * 1.2), 0)
            right = centre - (*(np.array([-direction[1], direction[0]]) * 1.2), 0)
            band_points = camera.project(np.array([left, right])).astype(np.int32)
            cv2.line(image, tuple(band_points[0]), tuple(band_points[1]), band, max(1, round(0.7 * scale)), cv2.LINE_AA)

    def _draw_led(self, image, camera, part: PlacedPart, rng):
        a = self._terminal_point(part.between[0])
        b = self._terminal_point(part.between[1])
        middle = (a[:2] + b[:2]) / 2
        base = np.array([*middle, BOARD_TOP + 4.0])
        top = np.array([*middle, BOARD_TOP + 11.0])
        scale = camera.scale_at(top[2])
        ends = camera.project(np.array([base, top])).astype(np.int32)
        self._shadow(image, camera, lambda m: cv2.circle(
            m, tuple(camera.project(np.array([[*(middle + 1.5), BOARD_TOP]])).astype(np.int32)[0]),
            round(2.6 * scale), 1.0, -1, cv2.LINE_AA))
        color = COLORS[part.color]
        cv2.line(image, tuple(ends[0]), tuple(ends[1]), color, max(2, round(5.0 * scale)), cv2.LINE_AA)
        cv2.circle(image, tuple(ends[1]), round(2.5 * scale), color, -1, cv2.LINE_AA)
        highlight = tuple(int(min(255, c + 90)) for c in color)
        cv2.circle(image, tuple(ends[1] - round(0.7 * scale)), max(1, round(0.7 * scale)), highlight, -1, cv2.LINE_AA)

    def _draw_button(self, image, camera, part: PlacedPart, rng):
        corners = np.array([self._terminal_point(t)[:2] for t in part.between])
        middle = corners.mean(axis=0)
        z = BOARD_TOP + 3.5
        half = 3.0
        square = np.array([[*(middle + (dx, dy)), z] for dx, dy in ((-half, -half), (half, -half), (half, half), (-half, half))])
        points = camera.project(square).astype(np.int32)
        shadow = camera.project(square + (1.5, 1.5, BOARD_TOP - z)).astype(np.int32)
        self._shadow(image, camera, lambda m: cv2.fillConvexPoly(m, shadow, 1.0, cv2.LINE_AA))
        cv2.fillConvexPoly(image, points, (40, 40, 42), cv2.LINE_AA)
        cap = camera.project(np.array([[*middle, z + 2.0]])).astype(np.int32)[0]
        cv2.circle(image, tuple(cap), round(1.8 * camera.scale_at(z + 2)), (70, 70, 74), -1, cv2.LINE_AA)

    def render(self, parts: list[PlacedPart], camera: Camera, lighting_seed: int | None = None) -> np.ndarray:
        rng = np.random.default_rng(lighting_seed if lighting_seed is not None else self.rng.integers(1 << 31))
        image = np.full((camera.height, camera.width, 3), self.desk, np.uint8)
        clutter_rng = np.random.default_rng(99)
        for _ in range(self.clutter):
            # Dark odds and ends on the desk, some of them about the size of a hole.
            center = (int(clutter_rng.integers(camera.width)), int(clutter_rng.integers(camera.height)))
            radius = int(clutter_rng.integers(3, 14))
            cv2.circle(image, center, radius, tuple(int(v) for v in clutter_rng.integers(15, 60, 3)), -1, cv2.LINE_AA)
        if self.show_mat:
            self._paste_plane(image, camera, self.mat, (0, 0), 0.0)

        for xy, size, top in ((self.ws.uno_xy, (UNO_WIDTH, UNO_HEIGHT), UNO_TOP), (self.ws.board_xy, (self.ws.board.width, self.ws.board.height), BOARD_TOP)):
            quad = np.array([[xy[0] + 1, xy[1] + 1, 0], [xy[0] + size[0] + 2, xy[1] + 1, 0],
                             [xy[0] + size[0] + 2, xy[1] + size[1] + 2, 0], [xy[0] + 1, xy[1] + size[1] + 2, 0]])
            points = camera.project(quad).astype(np.int32)
            self._shadow(image, camera, lambda m: cv2.fillConvexPoly(m, points, 1.0, cv2.LINE_AA), strength=0.3, blur_mm=1.5)
        self._paste_plane(image, camera, self.uno, self.ws.uno_xy, UNO_TOP, self.uno_angle_deg)
        self._paste_plane(image, camera, self.board, self.ws.board_xy, BOARD_TOP)

        drawers = {"wire": self._draw_wire, "resistor": self._draw_resistor, "led": self._draw_led, "button": self._draw_button}
        for index, part in enumerate(parts):
            # The same part must keep its shape between renders of the same build.
            drawers[part.type](image, camera, part, np.random.default_rng(index + 1000))

        return self._photographic(image, rng)

    def _photographic(self, image: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        """Uneven light, exposure drift, noise, soft focus and JPEG, like a real capture."""
        h, w = image.shape[:2]
        ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
        tilt = rng.uniform(-0.08, 0.08, 2)
        gain = rng.uniform(0.96, 1.04)
        light = gain * (1 + tilt[0] * (xs / w - 0.5) + tilt[1] * (ys / h - 0.5))
        lit = image.astype(np.float32) * light[..., None]
        lit = cv2.GaussianBlur(lit, (0, 0), 0.8)
        lit += rng.normal(0, 2.0, lit.shape).astype(np.float32)
        result = np.clip(lit, 0, 255).astype(np.uint8)
        ok, encoded = cv2.imencode(".jpg", result, [cv2.IMWRITE_JPEG_QUALITY, 90])
        return cv2.imdecode(encoded, cv2.IMREAD_COLOR) if ok else result


def true_terminal_image_points(ws: Workspace, camera: Camera) -> dict[str, np.ndarray]:
    """Where each hole and pin really appears in the camera image."""
    out = {}
    for tid, t in ws.terminals.items():
        height = UNO_TOP if t.group == "uno" else BOARD_TOP
        out[tid] = camera.project(np.array([[t.x, t.y, height]]))[0]
    return out

