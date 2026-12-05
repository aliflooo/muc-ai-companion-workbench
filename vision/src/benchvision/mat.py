"""The printed mat: ArUco markers plus outlines showing where the board and Uno go."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .layout import UNO_HEIGHT, UNO_WIDTH, Workspace

ARUCO_DICT = cv2.aruco.DICT_4X4_50
_OUTLINE = (170, 170, 170)
_LABEL = (120, 120, 120)


def render_mat(ws: Workspace, px_per_mm: float = 12.0) -> np.ndarray:
    """Draw the mat as a BGR image at the given scale."""
    width, height = round(ws.width * px_per_mm), round(ws.height * px_per_mm)
    mat = np.full((height, width, 3), 255, np.uint8)
    dictionary = cv2.aruco.getPredefinedDictionary(ARUCO_DICT)
    size = round(ws.marker_size * px_per_mm)
    for marker_id, x, y in ws.markers:
        marker = cv2.aruco.generateImageMarker(dictionary, marker_id, size, borderBits=1)
        left, top = round(x * px_per_mm), round(y * px_per_mm)
        mat[top : top + size, left : left + size] = cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)

    def rect(x: float, y: float, w: float, h: float) -> None:
        corner_a = (round(x * px_per_mm), round(y * px_per_mm))
        corner_b = (round((x + w) * px_per_mm), round((y + h) * px_per_mm))
        cv2.rectangle(mat, corner_a, corner_b, _OUTLINE, max(1, round(px_per_mm / 6)), cv2.LINE_AA)

    rect(*ws.uno_xy, UNO_WIDTH, UNO_HEIGHT)
    rect(*ws.board_xy, ws.board.width, ws.board.height)
    return mat


def write_mat_pdf(ws: Workspace, path: Path, dpi: int = 300) -> None:
    """Write a US Letter landscape page with the mat at true scale and setup notes."""
    px_per_mm = dpi / 25.4
    page_w, page_h = round(11 * dpi), round(8.5 * dpi)
    page = np.full((page_h, page_w, 3), 255, np.uint8)
    mat = render_mat(ws, px_per_mm)
    mat_h, mat_w = mat.shape[:2]
    left, top = (page_w - mat_w) // 2, round(12 * px_per_mm)
    page[top : top + mat_h, left : left + mat_w] = mat

    def text(line: str, x_mm: float, y_mm: float, scale: float = 1.6, thickness: int = 3) -> None:
        origin = (left + round(x_mm * px_per_mm), top + round(y_mm * px_per_mm))
        cv2.putText(page, line, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, _LABEL, thickness, cv2.LINE_AA)

    ux, uy = ws.uno_xy
    bx, by = ws.board_xy
    text("UNO: USB to the left", ux + 3, uy + UNO_HEIGHT / 2)
    text("BREADBOARD: row 1 on the left", bx + 3, by + ws.board.height / 2)

    # Notes and a scale check sit below the mat, outside the area the camera needs.
    notes_y = ws.height + 12
    scale_bar_mm = 50
    bar_left = left + round(4 * px_per_mm)
    bar_top = top + round((notes_y - 4) * px_per_mm)
    cv2.rectangle(
        page,
        (bar_left, bar_top),
        (bar_left + round(scale_bar_mm * px_per_mm), bar_top + round(1.5 * px_per_mm)),
        (0, 0, 0),
        -1,
    )
    text(f"This bar should measure {scale_bar_mm} mm. Print at 100% / Actual size.", 60, notes_y - 2)
    text(f"Workbench Vision mat, {ws.board.name}-size breadboard.", 4, notes_y + 8)
    text("Keep all markers visible and uncovered. Fix the sheet to the desk with tape.", 4, notes_y + 16)

    path.parent.mkdir(parents=True, exist_ok=True)
    rgb = cv2.cvtColor(page, cv2.COLOR_BGR2RGB)
    Image.fromarray(rgb).save(path, "PDF", resolution=dpi)
