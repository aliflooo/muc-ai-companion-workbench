"""Debug view: find the board in an image, fit the hole grid, and save the overlay."""
import sys
from pathlib import Path

import cv2

import breadboard as bb

src = Path(sys.argv[1])
out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else src.parent
img = cv2.imread(str(src))

quad, board = bb.find_board_quad(img) or (None, None)
if quad is None:
    sys.exit("No breadboard found")
print(f"board corners: {quad.round(1).tolist()}")
print(f"source resolution: {bb.source_px_per_mm(quad, board):.2f} px/mm = {bb.source_px_per_mm(quad, board) * bb.PITCH_MM:.1f} px per hole")

outline = img.copy()
cv2.polylines(outline, [quad.astype(int)], True, (0, 0, 255), 1, cv2.LINE_AA)
cv2.imwrite(str(out_dir / f"{src.stem}_outline.jpg"), outline)

rect, H = bb.rectify(img, quad, board)
grid = bb.fit_grid(rect, board=board)
print(f"grid score: {grid.score:.2f}")
print(f"row pitch: {(grid.row_x[-1] - grid.row_x[0]) / (board.rows - 1) / bb.RECT_SCALE:.3f} mm, first row at {grid.row_x[0] / bb.RECT_SCALE:.2f} mm, last at {grid.row_x[-1] / bb.RECT_SCALE:.2f} mm")
print(f"columns (mm): {(grid.col_y / bb.RECT_SCALE).round(2).tolist()}  rails: {(grid.rail_y / bb.RECT_SCALE).round(2).tolist()}")
cv2.imwrite(str(out_dir / f"{src.stem}_rect.jpg"), rect)
cv2.imwrite(str(out_dir / f"{src.stem}_grid.jpg"), bb.draw_grid(rect, grid))
