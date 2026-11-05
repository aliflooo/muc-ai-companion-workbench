"""Physical layout of the bench: breadboard, Arduino Uno and printed mat.

All lengths are in millimetres. The mat frame has its origin at the mat's top-left
corner, x to the right and y down, as seen from above with the Uno on the left.

Terminal names:
  a1 ... j30     breadboard holes (row 1 on the left, column j on top)
  T+:3, B-:12    power rail holes (Top or Bottom rail, polarity, position along it)
  uno:D13        Arduino header pins
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

PITCH = 2.54
MIL = 0.0254
BOARD_TOP = 9.5  # breadboard top surface above the mat

# Distance of each row of holes from the outer top rail, in hole pitches.
_RAIL_Y = {"top_outer": 0, "top_inner": 1, "bottom_inner": 18, "bottom_outer": 19}
_COLUMN_Y = {"j": 4, "i": 5, "h": 6, "g": 7, "f": 8, "e": 11, "d": 12, "c": 13, "b": 14, "a": 15}
_SPAN_Y = 19

COLUMNS = "abcdefghij"


@dataclass(frozen=True)
class Terminal:
    """A hole or pin something can be plugged into. x and y are in mat mm."""

    id: str
    x: float
    y: float
    net: str
    group: str  # "board", "rail" or "uno"


@dataclass(frozen=True)
class PlacedPart:
    """A part and the terminals it plugs into, as a build step or a known test answer."""

    type: str
    between: tuple[str, ...]
    color: str = "tan"


@dataclass(frozen=True)
class BoardSpec:
    """A solderless breadboard. Clones vary, so check these against a real photo."""

    name: str
    rows: int
    width: float
    height: float
    rail_holes: int
    rail_first_row: int
    top_rail: tuple[str, str] = ("-", "+")  # polarity of (outer, inner)
    bottom_rail: tuple[str, str] = ("+", "-")  # polarity of (inner, outer)

    @property
    def origin(self) -> tuple[float, float]:
        """Position of hole row 1 / outer top rail, relative to the board's corner."""
        return (self.width - (self.rows - 1) * PITCH) / 2, (self.height - _SPAN_Y * PITCH) / 2

    def hole_xy(self, column: str, row: float) -> tuple[float, float]:
        """Position of a main-grid hole relative to the board's corner."""
        ox, oy = self.origin
        return ox + (row - 1) * PITCH, oy + _COLUMN_Y[column] * PITCH

    def rail_row(self, index: int) -> int:
        """Row that a rail hole lines up with. Rail holes come in fives with a gap."""
        return self.rail_first_row + (index - 1) + (index - 1) // 5

    def holes(self) -> dict[str, tuple[float, float, str, str]]:
        """Every hole: id -> (x, y, net, group), relative to the board's corner."""
        out: dict[str, tuple[float, float, str, str]] = {}
        for row in range(1, self.rows + 1):
            for column in COLUMNS:
                x, y = self.hole_xy(column, row)
                side = "a-e" if column in "abcde" else "f-j"
                out[f"{column}{row}"] = (x, y, f"row{row}:{side}", "board")
        ox, oy = self.origin
        rails = [
            ("T", self.top_rail[0], _RAIL_Y["top_outer"]),
            ("T", self.top_rail[1], _RAIL_Y["top_inner"]),
            ("B", self.bottom_rail[0], _RAIL_Y["bottom_inner"]),
            ("B", self.bottom_rail[1], _RAIL_Y["bottom_outer"]),
        ]
        for side, polarity, y_pitches in rails:
            for index in range(1, self.rail_holes + 1):
                x = ox + (self.rail_row(index) - 1) * PITCH
                y = oy + y_pitches * PITCH
                out[f"{side}{polarity}:{index}"] = (x, y, f"{side}{polarity}", "rail")
        return out


HALF = BoardSpec("half", rows=30, width=82.5, height=55.0, rail_holes=25, rail_first_row=2)
FULL = BoardSpec("full", rows=63, width=165.0, height=55.0, rail_holes=50, rail_first_row=3)
BOARDS = {"half": HALF, "full": FULL}

UNO_WIDTH = 2700 * MIL
UNO_HEIGHT = 2100 * MIL


def _uno_pins() -> dict[str, tuple[float, float, str]]:
    """Uno R3 header pins: name -> (x, y, net), relative to the PCB corner.

    The frame has the USB edge on the left and the digital header on top. Offsets
    match KiCad's Arduino_UNO_R3 footprint, including the off-grid D7 to D8 gap.
    """
    pins: dict[str, tuple[float, float, str]] = {}

    def add(name: str, x_mil: float, y_mil: float, net: str | None = None) -> None:
        pins[name] = (x_mil * MIL, y_mil * MIL, net or f"uno:{name}")

    for i in range(8):  # D0 to D7 run right to left
        add(f"D{i}", 2500 - 100 * i, 100)
    top_row = ["D8", "D9", "D10", "D11", "D12", "D13", "GND3", "AREF", "SDA", "SCL"]
    for i, name in enumerate(top_row):
        add(name, 1640 - 100 * i, 100, "uno:GND" if name.startswith("GND") else None)
    bottom_row = ["NC", "IOREF", "RESET", "3V3", "5V", "GND1", "GND2", "VIN"]
    for i, name in enumerate(bottom_row):
        add(name, 1100 + 100 * i, 2000, "uno:GND" if name.startswith("GND") else None)
    for i in range(6):
        add(f"A{i}", 2000 + 100 * i, 2000)
    return pins


UNO_PINS = _uno_pins()

# Black header strips: (first_pin, last_pin), used to find the Uno in an image.
UNO_HEADERS = [("D0", "D7"), ("D8", "SCL"), ("NC", "VIN"), ("A0", "A5")]


@dataclass(frozen=True)
class Workspace:
    """Where everything nominally sits on the printed mat."""

    board: BoardSpec
    width: float
    height: float
    board_xy: tuple[float, float]
    uno_xy: tuple[float, float]
    marker_size: float
    markers: tuple[tuple[int, float, float], ...]  # (aruco id, x, y of top-left corner)

    @cached_property
    def terminals(self) -> dict[str, Terminal]:
        out: dict[str, Terminal] = {}
        bx, by = self.board_xy
        for tid, (x, y, net, group) in self.board.holes().items():
            out[tid] = Terminal(tid, bx + x, by + y, net, group)
        ux, uy = self.uno_xy
        for name, (x, y, net) in UNO_PINS.items():
            tid = f"uno:{name}"
            out[tid] = Terminal(tid, ux + x, uy + y, net, "uno")
        return out

    def net(self, terminal_id: str) -> str:
        return self.terminals[terminal_id].net

    def main_grid(self) -> list[Terminal]:
        return [t for t in self.terminals.values() if t.group == "board"]


def make_workspace(board: str = "half") -> Workspace:
    """Uno on the left with USB facing left, breadboard on the right, markers above and below."""
    spec = BOARDS[board]
    marker = 16.0
    edge = 3.0
    gap = 4.0
    side = 10.0
    board_y = edge + marker + gap
    uno_xy = (side, board_y + (spec.height - UNO_HEIGHT) / 2)
    board_xy = (uno_xy[0] + UNO_WIDTH + 8.0, board_y)
    width = board_xy[0] + spec.width + side
    height = board_y + spec.height + gap + marker + edge

    per_row = max(3, round(width / 45))
    step = (width - 2 * edge - marker) / (per_row - 1)
    bottom_y = height - edge - marker
    markers = []
    for i in range(per_row):
        markers.append((i, edge + i * step, edge))
    for i in range(per_row):
        markers.append((per_row + i, edge + i * step, bottom_y))
    return Workspace(spec, width, height, board_xy, uno_xy, marker, tuple(markers))
