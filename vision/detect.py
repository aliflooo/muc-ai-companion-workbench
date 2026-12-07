"""Find parts on and around the breadboard and work out which holes they are plugged into.

All geometry here is in "scene" coordinates: a top-down view of the board and the desk
around it, at breadboard.RECT_SCALE pixels per millimetre.
"""
from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np
from skimage.morphology import skeletonize

import arduino
import breadboard as bb
import stand

P = bb.PITCH
MM = bb.RECT_SCALE

HOUSING_HALF_WIDTH = 1.25 * MM  # jumper-wire connector housings are 2.5 mm square
PIN_PAST_HOUSING = 0.5 * MM     # how far past a housing's end its pin enters the board
BOARD_THICKNESS_MM = 9.5
LED_FLANGE_RADIUS = 2.9 * MM    # rim at the bottom of a 5 mm LED
LED_BODY_MM = 8.6               # height of a 5 mm LED's body, rim to top of dome
LED_LEG_HEIGHT_MM = 1.0         # gap between an LED's rim and the board: legs trimmed, body sitting down
LED_SEATED_MM = 2.0             # up to this gap the LED counts as sitting on the board
JOIN_ACROSS_OBJECT_MM = 25.0    # the longest stretch of a wire that a wide object (a USB plug, a cable) may hide
# Following a wire by its own colour where it is too dull to be traced (see _follow_own_colour)
OWN_COLOUR_LEAST = 12.0         # least colour (Lab chroma) a wire must have of its own
OWN_COLOUR_LIKE = 0.5           # a spot is the wire's colour when it is nearer to it than this share of the way to grey
OWN_COLOUR_GAP = 0.4            # pitches of some other colour the wire may pass under on the way
OWN_COLOUR_TURNS = (-20, -10, 0, 10, 20)  # degrees the wire may bend at each step of a tenth of a pitch
STRAYED_END = 1.5               # pitches of a traced line's end that may have strayed off the wire (see _back_on_own_colour)
STRAYED_STEADY = 0.3            # pitches of the wire's own colour that count as being back on the wire
SLIVER_REACH = 4.0 * MM         # a loose wire that never gets this far from a wide object is part of the object
BOARD_EDGE_PAST_RAIL = 1.2      # pitches from a rail's outer row of holes to just inside the board's edge
UNO_SOCKETS_OVERHANG_MM = 8.0   # how far the USB and power sockets show beyond the Arduino's edge
UNO_VIVID_ONLY_MM = 2.0         # on the Arduino and this far outside its outline, only vivid colours can be wires
UNO_EDGE_MM = 1.0               # how far the Arduino's circuit board shows outside its outline
POT_BODY_MM = (8.5, 12.5)       # width and height of a trimmer potentiometer's body as seen from above
POT_AREA_MM2 = (60.0, 125.0)    # and its area
POT_ROUNDNESS = 0.7             # share of its enclosing circle that the body fills
POT_ROUND_SIDE_NARROWER = 0.25  # pitches by which the round side must be narrower than any other, to be sure of it
POT_PIN_SPAN = 4.0              # pitches from the single pin to the line of the other two
POT_PIN_PAIR = 2.0              # pitches between those two
POT_LEAN_MM = 5.0               # height at which the middle of the body's outline shows, for the lean away from
                                # the camera: about half the body's height, since the outline takes in its foot too.
                                # Measured at the far end of the board (layout 11), where the lean is largest.
LED_FOOTPRINT = 4.0 * MM        # nothing that stays this close to an LED's middle is a separate part
LED_HIDES_HOLE = 0.2            # how filled in (see hole_fill) a hole under an LED looks, at least
LED_ACROSS_ROWS = 0.15          # how much nearer, in pitches, a pair across the rows must be to be believed
# Focal length over the photo's long side for the phone's main camera at 1x zoom
FOCAL_RATIO = 0.68
# A lead that could not be followed is taken to run straight out of the body for up to this
# many pitches, to a hole no further than this to the side
LEAD_LOST_REACH = 3.0
LEAD_LOST_ASIDE = 0.3
LEAD_GAP_MM = 1.0               # a lead is followed across a stretch this long with nothing to see, no further
LEAD_FAINT_TAIL = 0.4           # the end of a trace fainter than this share of its typical strength is not the lead
# How filled in a hole looks (see hole_fill) when a lead lies right across it, and the most
# an open hole shows
LEAD_COVERS_HOLE = 0.65
LEAD_HOLE_OPEN = 0.35
# A trimmed resistor's lead is read off one straight line (see _fit_lead and _lead_hole).
# Lengths are in pitches.
LEAD_STEP = 0.05                # how often the line is sampled
LEAD_RIDGE_ASIDE = 0.25         # how far either side of the line the board is sampled, to compare with the line
LEAD_RIDGE_SEEN = 12.0          # lightness by which a lead is darker than the board on both sides, at least
LEAD_RIDGE_MOST = 40.0          # darker than this counts no more
LEAD_HOLE_ZONE = 0.3            # this near a hole's centre the line is dark anyway and says nothing
LEAD_PAST_BODY = 0.3            # from here out, a hole can be the lead's own and colour on the line is another part
LEAD_STARTS_WITHIN = 0.6        # a lead shows by this far from the end of the body, or is not showing
LEAD_BREAK = 0.35               # plain board with nothing on it for this long: the lead has ended
LEAD_TURN = 45                  # degrees a lead may leave the body off the body's measured axis
LEAD_SHIFT = 0.4                # how far its line may start to the side of the measured end of the body
LEAD_FITTED = 60.0              # score (see _lead_seen) below which too little of a lead shows: under three or four clear steps
LEAD_ON_LINE = 0.35             # a hole no further than this from the line is on it
LEAD_REACH = 3.6                # a trimmed lead reaches its hole within this distance of the body
LEAD_RUNS_ON = 0.75             # share of the board between two holes on which a lead that carries on shows
LEAD_BOTH_SIGNS = 0.45          # a hole nearly half filled in and a lead on nearly half the board after it: together, it carries on
# Bare-ended wires, in pitches. A hole counts as just ahead of the sheath's end when it is
# this far along the wire's heading and no further than this to the side. Otherwise the
# traced shape stops this far past the centre of the hole the wire turns down into.
BARE_HOLE_AHEAD = (-0.1, 0.65)
BARE_HOLE_ASIDE = 0.45
RESISTOR_BANDING = 40.0         # least change in lightness along a resistor's body (see _banding)
HOLE_ROW_LIGHT_PERCENTILE = 88  # where the plastic's lightness sits along a line of holes
WIRE_ALONG_HOLES = 3.0          # pitches a dark run along a line of holes must cover to be a wire lying on it
BARE_AHEAD_AT_LED = 1.1         # how far ahead, in pitches, to look for the hole of a wire that stops at an LED
LED_TOUCH_MM = 1.2              # a wire end this close to an LED's area has stopped at the LED
BARE_TIP_PAST_HOLE = 0.24
PART_AHEAD_WITHIN = 0.3         # pitches ahead of a wire's end within which a tall part must begin for the wire to have stopped at it
TRACE_WANDERS = 1.5             # pitches a wire's trace may run on along a shadow or a mark after reaching an LED or a potentiometer
STRIPE_PAST_RAIL = 0.5          # pitches past a rail's last hole from where its printed stripe may have ended
BARE_METAL_MOST = 1.6           # most bare metal, in pitches, looked for between the end of a wire's sheath and its hole
BARE_METAL_TRACED = 0.75        # from this much, the trace has followed the metal to its hole
BARE_METAL_TURN = 25            # degrees the bare metal may bend off the wire's heading on its way to a hole
BARE_METAL_SHIFT = 0.2          # pitches the metal's line may start to the side of the traced end of the sheath
BARE_IN_HOLE = 0.35             # how near a hole's centre the metal's end must then land
HOOKED_END = 0.25               # pitches a bare wire's shape must run on, straight, past the end of its centre line for that end to count as hooked aside
# Black within a hole and a half of a wire's end that marks a connector there (mm2)
CONNECTOR_BLACK_MM2 = 3.0
BLACK_WIRE_MM = 15.0            # a thin black line at least this long, corner to corner, is a wire and not a connector's edge
BLACK_CHROMA_MOST = 14.0        # Lab chroma: black wires measure 2 to 12, the darkest coloured ones (green, blue) 19 and up
UNO_PLUGGED_WITHIN_MM = 1.0     # a wire with no end in the breadboard is in an Arduino socket only if it stops this near the Arduino's outline
HOUSING_COVERS = 0.1            # pitches past a connector's outline within which a hole still counts as hidden by it
HOUSING_GAP_LIGHT = 0.87        # share of the bare plastic's lightness that shows between a connector and an empty hole beside it
SEAM_ON_DESK = 7                # pixels (0.6 mm) round each coloured wire on the desk within which another colour is cut off from it; 4 on the board
HOLE_IN_VIEW = 0.35           # share of the plastic round a hole that shows clean, from which the hole is in plain view and empty
FRAME_SIDES_MM = (1.8, 4.5)   # shorter side at least, longer at most, of the black frame a connector seen end-on shows round its wire (2.8 to 3.2 square)
JOIN_UNDER_WIRE_MM = 30.0       # the longest stretch of a wire on the desk that another wire lying over it may hide: 15 mm on layout 13, 22 on layout 14
# Things on the desk that are told by their look. Sizes are of the outline as cut out by
# wide_objects, which is 1.5 mm larger all round than the thing. (Measured on layout 13 and
# on the potentiometers lying in three older photos.)
MOTOR_AREA_MM2 = (400, 900)     # a small DC motor's can from above: 613
MOTOR_SIDES_MM = ((25, 42), (17, 30))  # its longer and shorter side: 33 by 23.5
MOTOR_GREY_CHROMA = 20.0        # Lab chroma under which a spot counts as bare metal. The can picks up a blue tint from the
                                # light: its typical chroma is 2 to 3 on layout 13 and 7 to 11 on layout 14
MOTOR_GREY = 0.8                # share of it that is bare metal: 0.92 to 0.94. The corner of a clear parts box: 0.46
MOTOR_LIGHT = 90                # and its typical lightness, at least: 110 to 162. The box corner: 66. Black things: under 30
MOTOR_SOLID = 0.85              # share of its convex outline that it fills: 0.95
MOTOR_LEAD_AT_MM = 3.0          # a wire that stops this near the motor is one of its leads
MOTOR_LEAD_NEAR_MM = 60.0       # so is a red or black one that stops this near, against something that runs on to the motor
                                # (the black lead is lost where it tucks in beside the red one: 28 mm out on layout 14)
MOTOR_LEADS_UNLIKE = 15.0       # Lab chroma by which the red lead must stand clear of the black one to be sure which is which
FAN_AREA_MM2 = 800              # a propeller, at least: 2191 lying flat, 1120 standing on the motor with one blade edge-on. Other vivid things: 678 at most
FAN_VIVID = 0.9                 # share of it in one strong colour: 1.00
FAN_DENT_MM = 6.0               # how deep the gap between two blades cuts into its convex outline, at least
FAN_ON_MOTOR_MM = 3.0           # a propeller this near a motor's outline is taken to be on its shaft
FAN_ON_MOTOR_MM2 = 300          # least area of a strongly coloured part of the same object as a motor for it to be the motor's
                                # propeller, whatever its outline: 825 on layout 15 with two blades showing and one dent
THING_STRONG = 35.0             # Lab chroma from which a thing is strongly coloured (a yellow propeller: 60; a motor's can: 3 to 7)
THING_PART_MM2 = 160            # a wide object is taken apart by colour only if each part is at least this big
MOTOR_UNDER_FAN = (300, 18)     # least area and longer side of a motor's can with a propeller on it: the hub hides the shaft end (501 and 26)
LED_LYING_AREA_MM2 = (55, 115)  # a 5 mm LED lying on its side: 78
LED_LYING_SIDES_MM = ((10.5, 13.5), (7.0, 9.5))  # its longer and shorter side: 11.6 by 8.2. Three resistors in a clump: 9.9 by 9.1
LED_LYING_SOLID = 0.9           # share of its convex outline that it fills: 0.97
LED_LYING_CHROMA = 28.0         # its typical colour (Lab chroma), at least: 35 for a blue one. The clump of resistors: 16 to 24
LED_LYING_CLEAR_MM = 2.5        # width of the band of desk round it that is looked at
LED_LYING_ALONE = 0.03          # share of that band covered by anything: 0.003. Two wires lying together, which
                                # make a wide spot of the same size, have wire leading off it: 0.04 to 0.21
BUTTON_DESK_MM = 30.0           # the desk's own lightness is averaged over a square this wide round each spot
BUTTON_LIGHTER = 30.0           # how much lighter than the desk a push button's metal top is, at least: 55 to 65 (250 against 190)
BUTTON_LIGHTER_ON_STAND = 15.0  # the same on a white stand, over the bare stand thereabouts: 27 to 31 in the middle of its top, as light as a photo goes (244 to 251 of 255). The top holds together from 8 to 22; the stand's own grain reaches 7
BUTTON_STAND_BARE = 0.9         # share of the stand's own lightness over which a spot of it counts as bare (not a part, not a shadow)
BUTTON_STAND_KNOWN = 0.2        # share of the square round a spot that has to be bare stand for its lightness there to be known
BUTTON_SIDES_MM = (4.8, 8.0)    # shorter side at least and longer at most of that bright square: a 6 mm button, measured 6.2
BUTTON_SQUARE = 1.3             # its longer side over its shorter, at most
BUTTON_FILLS = 0.65             # share of the rectangle round it that it fills: 0.76, the rivets take its corners off
BUTTON_SPECK_MM = 0.75          # bright things narrower than this are dropped first: a part's bare leg (0.5) or the glint along a wire. The ring of metal round the plunger is 1.0 wide at its thinnest and has to stay
BUTTON_RIVET_MM = 2.0           # gaps in the bright top up to this wide are closed (the rivets at its corners are 1 mm)
BUTTON_PLUNGER_MM = 2.4       # width of the spot in its middle where the plunger is looked for (the plunger is 3.5 mm)
BUTTON_PLUNGER_DARKER = 40.0    # how much darker than the desk the plunger is, at least: 75 to 110
BUTTON_CLEAR_MM = 3.0           # nothing this near the breadboard, the Arduino or a wide object is a button
BUTTON_OBJECT_MM2 = 90          # a wide object smaller than this may be the button itself: its plunger alone (29 to 34), or all of it where its top counts as coloured (67 and 68). A loose LED (76 to 83) is looked at too; a potentiometer is 180 or more
RESISTOR_LOOSE_MM = 12.0      # a resistor loose on the desk shows as its body alone (6 mm): its bare legs are not picked out
RESISTOR_PALE = 18            # saturation (of 255) under which a loose resistor's body has no colour of its own (see _body_colour): grey rims and black connectors measure 6 to 11, the palest resistor 25
RESISTOR_ON_STAND = 0.8       # on a white stand its body is whatever is darker than this share of the stand's lightness (see _whole_on_stand): whole at 0.8 and 0.85, broken on one photo of nine at 0.7
RESISTOR_STAND_REACH_MM = 4.0  # how far beyond the piece that was traced the rest of the body is looked for
RESISTOR_BANDING_ON_STAND = 32.0  # the banding asked of a body on the stand: 38 to 62 there, where the same resistor gives 73 to 86 on the wood
POT_LYING_AREA_MM2 = (160, 330)  # a trimmer potentiometer on its side: 186 to 243. Connector housings: 112 at most
# A dull wire on the board that is neither coloured nor black enough to count (a dark green jumper in a bright photo)
DULL_WIRE_MM = 8.0                  # its length, at least
DULL_WIRE_WIDTH_MM = (0.8, 2.2)     # its average width: 1.29 and 1.36
DULL_WIRE_COLOUR = 9.0              # how far its typical colour (Lab a and b) is from the bare board's: 12.5 and 14.2. "Coloured" starts at 14
# A white stand under the board and the Arduino, in place of the bare desk
STAND_PALE_CHROMA = 14.0            # Lab chroma under which a spot is colourless: the stand measures 3 to 4, 11 in its shadows
STAND_LIGHT = 0.8                   # and its lightness, as a share of the lightest twentieth of what is round the board, at least
STAND_LEAST_BOARDS = 1.5            # white round the board, in board areas, from which it is a stand: 3.4. On a bare desk: 0.44 at most
STAND_UNLIKE_DESK = 15.0            # and how unlike the desk beside it (Lab a and b) that white is, at least: 34. Wood taken for white: 3
STAND_COLOURED = 16.0               # how unlike the stand's white (Lab a and b) a spot on it must be to count as coloured
STAND_EDGE_MM = 3.0                 # width of the band either side of the stand's edge where the desk may show as well
STAND_GAP_MM = 6.0                  # a gap in the stand's white up to this wide is something lying across it (a USB cable: 4)
STAND_SPUR_MM = 12.0                # white narrower than this that sticks out from the stand is something else touching it
STAND_FITTING_MM = 4.0              # black at least this broad that reaches onto the board from beside it is one of the stand's clamps (a connector: 2.5)
STAND_FITTING_EDGE_MM = 0.7         # how far past its black a clamp's blurred edge and shadow are taken to reach
STAND_BLACK_CHROMA = 20.0           # typical colour (Lab chroma) under which a broad dark thing on the stand is black: the cable hole measures 11
STAND_HOLE_FILLS = 0.82             # share of the rectangle round it that a hole in the stand fills: 0.89 with a wire across it. Potentiometers lying loose: 0.63 to 0.76
POT_LYING_SIDES_MM = (34, 11.5)  # its longer side at most, its shorter at least: 21 to 25 by 13 to 15.5
POT_LYING_DARK = 0.8            # share of it that is black


# ---------------------------------------------------------------------------
# Hole naming
# ---------------------------------------------------------------------------

@dataclass
class Hole:
    label: str        # "g52" on the terminal strips, "J-44" on a power rail
    net: str          # holes sharing a net are connected inside the board
    xy: tuple         # scene position
    distance: float   # how far the detected pin was from this hole, in pitches


class HoleMap:
    """Names every hole and finds the nearest one to a point.

    Rows run left to right in the scene. `flipped` means the board's printing is upside
    down in the scene: row 1 on the right and column a at the top.
    """

    def __init__(self, grid, polarity, flipped):
        self.grid = grid
        self.flipped = flipped
        self.labels, self.nets, points = [], [], []

        cols = bb.COLS if flipped else bb.COLS[::-1]  # top to bottom in the scene
        for ci, y in enumerate(grid.col_y):
            for ri, x in enumerate(grid.row_x):
                row = len(grid.row_x) - ri if flipped else ri + 1
                col = cols[ci]
                self.labels.append(f"{col}{row}")
                self.nets.append(f"row {row} {'a-e' if col in 'abcde' else 'f-j'}")
                points.append((x, y))

        # A rail is named after the terminal column it runs beside, plus its polarity
        sides = ["A", "A", "J", "J"] if flipped else ["J", "J", "A", "A"]
        for ki, y in enumerate(grid.rail_y):
            for hi, x in enumerate(grid.rail_x):
                index = len(grid.rail_x) - hi if flipped else hi + 1
                name = f"{sides[ki]}{polarity[ki]}"
                self.labels.append(f"{name}{index}")
                self.nets.append(f"rail {name}")
                points.append((x, y))
        self.points = np.array(points, dtype=np.float32)

    def at(self, i, distance=0.0):
        return Hole(self.labels[i], self.nets[i], tuple(self.points[i].round(1).tolist()), distance)

    def nearest(self, xy):
        return self.nearest_two(xy)[0]

    def nearest_two(self, xy):
        """The closest hole to a point, and the next closest."""
        d = np.linalg.norm(self.points - np.asarray(xy, dtype=np.float32), axis=1)
        first, second = np.argsort(d)[:2]
        return self.at(int(first), float(d[first] / P)), self.at(int(second), float(d[second] / P))


def rail_stripes(scene_img, grid):
    """Read the printed red (+) and blue (-) stripes beside each rail.

    Returns (polarity of the 4 rail rows top to bottom, True if red is printed above blue).
    """
    lab = cv2.cvtColor(scene_img, cv2.COLOR_BGR2LAB).astype(np.float32)
    x0, x1 = int(grid.rail_x[0]), int(grid.rail_x[-1])
    h = scene_img.shape[0]

    def stripe(y_from, y_to):
        """Signed colour of the strongest stripe between two heights: >0 red, <0 blue."""
        best = 0.0
        for yy in range(int(min(y_from, y_to)), int(max(y_from, y_to)) + 1):
            if 0 <= yy < h:
                a = float(np.median(lab[yy, x0:x1, 1])) - 128
                b = float(np.median(lab[yy, x0:x1, 2])) - 128
                value = a if a > 8 else (b if b < -12 else 0.0)
                if abs(value) > abs(best):
                    best = value
        return best

    polarity, red_above = [], []
    for outer, inner in [(0, 1), (3, 2)]:
        out_dir = np.sign(grid.rail_y[outer] - grid.rail_y[inner])
        s_outer = stripe(grid.rail_y[outer] + out_dir * 0.4 * P, grid.rail_y[outer] + out_dir * 1.3 * P)
        s_inner = stripe(grid.rail_y[inner] - out_dir * 0.4 * P, grid.rail_y[inner] - out_dir * 1.3 * P)
        # The row next to the red stripe is +, the row next to the blue stripe is -
        outer_plus = s_outer > s_inner
        polarity.append(("+", "-") if outer_plus else ("-", "+"))
        if s_outer != 0 or s_inner != 0:
            red_is_outer = outer_plus
            red_above.append(red_is_outer if out_dir < 0 else not red_is_outer)
    order = [polarity[0][0], polarity[0][1], polarity[1][1], polarity[1][0]]
    return order, (sum(red_above) > len(red_above) / 2 if red_above else None)


# ---------------------------------------------------------------------------
# Camera geometry
# ---------------------------------------------------------------------------

@dataclass
class Camera:
    """Where the camera is, for correcting how tall parts lean away from the point below it."""
    nadir: np.ndarray   # scene point directly below the camera
    height_mm: float    # camera height above the board's surface

    def ground_point(self, xy, height_mm):
        """Scene position directly below a point seen at `xy` that is `height_mm` above the board."""
        xy = np.asarray(xy, dtype=np.float32)
        return self.nadir + (xy - self.nadir) * (self.height_mm - height_mm) / self.height_mm


def estimate_camera(image_shape, H_scene, focal_ratio):
    """Work out where the camera is from how the board's plane sits in the photo.

    A phone on an arm is rarely level, so the point under the camera is not simply the
    middle of the picture. `focal_ratio` is the lens's focal length over the photo's
    longer side; a single view can't separate distance from zoom without it.
    """
    h, w = image_shape[:2]
    focal = focal_ratio * max(w, h)
    intrinsics = np.array([[focal, 0, w / 2], [0, focal, h / 2], [0, 0, 1.0]])
    mm_to_image = np.linalg.inv(H_scene) @ np.diag([MM, MM, 1.0])
    pose = np.linalg.inv(intrinsics) @ mm_to_image
    pose /= (np.linalg.norm(pose[:, 0]) + np.linalg.norm(pose[:, 1])) / 2
    if pose[2, 2] < 0:
        pose = -pose
    r1, r2, t = pose[:, 0], pose[:, 1], pose[:, 2]
    rotation = np.column_stack([r1, r2, np.cross(r1, r2)])
    centre = -rotation.T @ t  # camera position in scene millimetres
    return Camera(nadir=(centre[:2] * MM).astype(np.float32), height_mm=float(abs(centre[2])))


# ---------------------------------------------------------------------------
# Segmentation
# ---------------------------------------------------------------------------

def face(grid, shape):
    """The board's top face in the scene: x0, y0, x1, y1."""
    h, w = shape[:2]
    ends = grid.board.end_margin * P
    x0 = int(max(0, min(grid.row_x[0], grid.rail_x[0]) - ends))
    x1 = int(min(w, max(grid.row_x[-1], grid.rail_x[-1]) + ends))
    y0 = int(max(0, grid.rail_y[0] - 1.8 * P))
    y1 = int(min(h, grid.rail_y[-1] + 1.8 * P))
    return x0, y0, x1, y1


def _background(lab, blocks=6, hole_rows=None):
    """Clean-board colour at every pixel of the board face.

    At a given height the bare board looks the same all along its length (plastic or a
    printed stripe), so the median along x is the board without parts. Medians are taken
    in overlapping blocks and blended to follow uneven lighting.

    `hole_rows` marks the heights that run through a line of holes. There nearly half the
    pixels are holes, so a dark wire lying along the line for a third of a block becomes
    the median itself and vanishes into the background. On those heights the plastic's
    lightness is read from near the top of the range instead.
    """
    h, w = lab.shape[:2]
    edges = np.linspace(0, w, blocks + 1).astype(int)
    centers, medians = [], []
    for i in range(blocks - 1):
        a, b = edges[i], edges[i + 2]
        centers.append((a + b) / 2)
        typical = np.median(lab[:, a:b], axis=1)
        if hole_rows is not None and hole_rows.any():
            typical[hole_rows, 0] = np.percentile(lab[hole_rows, a:b, 0], HOLE_ROW_LIGHT_PERCENTILE, axis=1)
        medians.append(typical)
    medians = np.stack(medians, axis=1)  # (h, n, 3)
    pos = np.interp(np.arange(w), centers, np.arange(len(centers)))
    i0 = np.floor(pos).astype(int)
    i1 = np.minimum(i0 + 1, len(centers) - 1)
    t = (pos - i0)[None, :, None]
    return medians[:, i0] * (1 - t) + medians[:, i1] * t


def _line_kernels(length):
    kernels = []
    c = (length - 1) / 2
    for angle in range(0, 180, 15):
        k = np.zeros((length, length), np.uint8)
        dx, dy = np.cos(np.radians(angle)), np.sin(np.radians(angle))
        cv2.line(k, (int(round(c - dx * c)), int(round(c - dy * c))),
                 (int(round(c + dx * c)), int(round(c + dy * c))), 1, 1)
        kernels.append(k)
    return kernels


def _board_with_walls(grid, shape, camera):
    """The board's top face plus whichever of its side walls the camera can see.

    A wall shows on the sides facing away from the point under the camera, as a strip
    whose width grows with the distance from that point. Returns the widened rectangle
    and the strip widths (left, top, right, bottom).
    """
    h, w = shape[:2]
    fx0, fy0, fx1, fy1 = face(grid, shape)
    reach = BOARD_THICKNESS_MM / (camera.height_mm + BOARD_THICKNESS_MM)
    nx, ny = camera.nadir
    pad = 4
    left = int(max(0, fx0 - nx) * reach) + pad
    right = int(max(0, nx - fx1) * reach) + pad
    top = int(max(0, fy0 - ny) * reach) + pad
    bottom = int(max(0, ny - fy1) * reach) + pad
    rect = (max(0, fx0 - left), max(0, fy0 - top), min(w, fx1 + right), min(h, fy1 + bottom))
    return rect, (fx0 - rect[0], fy0 - rect[1], rect[2] - fx1, rect[3] - fy1)


def _stand(lab, chroma, desk, board_px):
    """The white stand a board is mounted on: (mask of its top, its Lab colour), or None.

    A breadboard on a bare desk has little white round it: its own side walls, the
    Arduino's printing, at most a sheet of paper. A stand shows as one pale, colourless
    area several times the board's size. Its top is that area with everything inside its
    outline filled in, which takes in whatever lies or is mounted on it.
    """
    # Colourless and light: a black Arduino or a grey motor is colourless too
    light = lab[..., 0]
    pale = desk & (chroma < STAND_PALE_CHROMA)
    if pale.sum() < STAND_LEAST_BOARDS * board_px:
        return None
    pale &= light > STAND_LIGHT * np.percentile(light[desk][::31], 95)
    if pale.sum() < STAND_LEAST_BOARDS * board_px:
        return None
    shrink = 4
    small = (cv2.resize(pale.astype(np.uint8) * 255, None, fx=1 / shrink, fy=1 / shrink, interpolation=cv2.INTER_AREA) > 127).astype(np.uint8)
    # A wire or a cable lying right across the stand must not split it in two. (Closed with
    # room to spare all round, or a stand near the picture's edge would grow out to it.)
    k = int(round(STAND_GAP_MM * MM / shrink)) | 1
    roomy = cv2.copyMakeBorder(small, k, k, k, k, cv2.BORDER_CONSTANT, value=0)
    small = cv2.morphologyEx(roomy, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))[k:-k, k:-k].copy()
    count, labels, stats, _ = cv2.connectedComponentsWithStats(small, connectivity=8)
    if count < 2:
        return None
    biggest = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
    if stats[biggest, cv2.CC_STAT_AREA] * shrink ** 2 < STAND_LEAST_BOARDS * board_px:
        return None
    outline = cv2.findContours((labels == biggest).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    filled = cv2.drawContours(np.zeros_like(small), outline, -1, 255, cv2.FILLED)
    # Pale things beside the stand that touch its edge (a bare lead, a strip of paper tape)
    # are not part of it: only what is as broad as a stand counts
    k = int(round(STAND_SPUR_MM * MM / shrink)) | 1
    filled = cv2.morphologyEx(filled, cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
    top = cv2.resize(filled, (desk.shape[1], desk.shape[0]), interpolation=cv2.INTER_NEAREST)
    on_top = pale & (top > 0)
    if not on_top.any():
        return None
    white = np.median(lab[on_top][::97], axis=0)
    # In dull light the wood itself measures as colourless (layout 2: chroma 13). A stand is
    # a second surface: its colour is clearly not that of the desk round it.
    beside = lab[desk & (top == 0)][::97]
    if len(beside):
        wood = np.median(beside, axis=0)
        if np.hypot(float(white[1]) - float(wood[1]), float(white[2]) - float(wood[2])) < STAND_UNLIKE_DESK:
            return None
    return top, white


def segment(scene_img, valid, grid, camera):
    """Masks of everything that is neither bare board nor bare desk.

    "colored" pixels differ in colour from their background; "dark" pixels are black
    things (connector housings, black wires, part bodies) but not holes or shadows;
    "thin" pixels are narrow things somewhat darker than the board, which keeps a wire
    in one piece where its colour is too close to the board's to stand out.
    """
    h, w = scene_img.shape[:2]
    (fx0, fy0, fx1, fy1), (wall_l, wall_t, wall_r, wall_b) = _board_with_walls(grid, scene_img.shape, camera)
    blurred = cv2.GaussianBlur(scene_img, (0, 0), 0.04 * P)
    lab = cv2.cvtColor(blurred, cv2.COLOR_BGR2LAB)
    light = lab[..., 0]

    on_face = np.zeros((h, w), bool)
    on_face[fy0:fy1, fx0:fx1] = True
    usable = cv2.erode(valid, np.ones((9, 9), np.uint8)) > 0

    # --- Desk: anything that is not wood-coloured, or is black
    desk = usable & ~on_face
    chroma = cv2.magnitude(lab[..., 1].astype(np.float32) - 128, lab[..., 2].astype(np.float32) - 128)
    stand = _stand(lab, chroma, desk, (fx1 - fx0) * (fy1 - fy0))
    sample = lab[desk if stand is None else desk & (stand[0] == 0)][::97]
    wood = np.median(sample, axis=0) if len(sample) else np.array([170, 138, 160])
    d_ab = cv2.magnitude(lab[..., 1].astype(np.float32) - float(wood[1]),
                         lab[..., 2].astype(np.float32) - float(wood[2]))
    colored = (d_ab > 20) & desk
    dark = (light < 0.45 * wood[0]) & desk
    if stand is not None:
        # On the stand its own white is the background, not the wood. Along its edge either
        # may show, so there a spot must be unlike both, and black to count as dark.
        top, white = stand
        k = int(2 * STAND_EDGE_MM * MM) | 1
        well_on = cv2.erode(top, np.ones((k, k), np.uint8)) > 0
        at_edge = (cv2.dilate(top, np.ones((k, k), np.uint8)) > 0) & ~well_on
        unlike_stand = cv2.magnitude(lab[..., 1].astype(np.float32) - float(white[1]),
                                     lab[..., 2].astype(np.float32) - float(white[2])) > STAND_COLOURED
        colored = np.where(well_on, unlike_stand, colored & (unlike_stand | ~at_edge)) & desk
        dark = np.where(well_on, light < 0.45 * white[0], dark & ((light < 60) | ~at_edge)) & desk

    # Right beside the board its white side walls and their shadow show up as "not wood".
    # Keep only clearly coloured or black pixels there, so the board gets no halo.
    near = np.zeros((h, w), bool)
    m = int(12 * MM)
    near[max(0, fy0 - m):fy1 + m, max(0, fx0 - m):fx1 + m] = True
    colored &= ~(near & (chroma < 16))
    dark &= ~(near & (light > 60))

    # --- Board face and visible walls: anything that differs from the clean board there
    face_lab = lab[fy0:fy1, fx0:fx1].astype(np.float32)
    heights = np.arange(fy0, fy1, dtype=np.float32)
    lines = np.concatenate([grid.col_y, grid.rail_y]).astype(np.float32)
    hole_rows = (np.abs(heights[:, None] - lines[None]) <= 0.3 * P).any(axis=1)
    # Blocks of the same length on any board: six along the full-size one
    blocks = max(2, round(6 * grid.board.length_mm / bb.FULL.length_mm))
    bg = _background(face_lab, blocks)
    # The end walls run across the board, so their clean colour is the median down each column
    inner = slice(wall_t, face_lab.shape[0] - wall_b)
    if wall_l:
        bg[:, :wall_l] = np.median(face_lab[inner, :wall_l], axis=0)[None]
    if wall_r:
        bg[:, -wall_r:] = np.median(face_lab[inner, -wall_r:], axis=0)[None]

    d_chroma = np.hypot(face_lab[..., 1] - bg[..., 1], face_lab[..., 2] - bg[..., 2])
    face_colored = d_chroma > 14
    # The printed rail stripes stop a little past the last hole. Beyond that the plastic is
    # white where the clean board, taken along the whole length, says "stripe", so it would
    # count as coloured. There, something is coloured only if it is unlike plain plastic too.
    plastic = np.median(face_lab[::4, ::4, 1:].reshape(-1, 2), axis=0)
    plastic_colour = plastic.copy()
    unlike_plastic = np.hypot(face_lab[..., 1] - plastic[0], face_lab[..., 2] - plastic[1]) > 14
    first = int(max(0, grid.rail_x[0] - STRIPE_PAST_RAIL * P - fx0))
    last = int(min(face_lab.shape[1], grid.rail_x[-1] + STRIPE_PAST_RAIL * P - fx0))
    face_colored[:, :first] &= unlike_plastic[:, :first]
    face_colored[:, last:] &= unlike_plastic[:, last:]
    face_dark = (face_lab[..., 0] < 0.45 * bg[..., 0]).astype(np.uint8) * 255

    # Narrow things at least a quarter darker than the board. Subtracting the opening
    # drops anything broad, which is how soft shadows differ from wires.
    darker = np.clip(bg[..., 0] - face_lab[..., 0], 0, None)
    k_broad = int(round(3.5 * MM)) | 1
    broad = cv2.morphologyEx(darker, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_broad, k_broad)))
    face_thin = ((darker - broad) > 0.28 * bg[..., 0]).astype(np.uint8) * 255

    # Holes are dark too, but they are isolated dots: keep only shapes that are longer
    # than a hole in at least one direction
    dark_long, thin_long = np.zeros_like(face_dark), np.zeros_like(face_thin)
    for k in _line_kernels(int(round(0.62 * P))):
        dark_long |= cv2.morphologyEx(face_dark, cv2.MORPH_OPEN, k)
        thin_long |= cv2.morphologyEx(face_thin, cv2.MORPH_OPEN, k)

    # A dark wire lying along a line of holes hides in the background above: with the
    # holes, it makes up most of what is at that height, so it becomes the "clean board".
    # Look again along the hole lines with the plastic's true lightness, and keep only
    # what stays dark for three holes on end, which a line of open holes never does.
    plastic = _background(face_lab, blocks, hole_rows=hole_rows)[..., 0]
    darker = np.clip(plastic - face_lab[..., 0], 0, None)
    broad = cv2.morphologyEx(darker, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_broad, k_broad)))
    along = (((darker - broad) > 0.28 * plastic) & hole_rows[:, None]).astype(np.uint8) * 255
    along = cv2.morphologyEx(along, cv2.MORPH_OPEN, np.ones((1, int(WIRE_ALONG_HOLES * P)), np.uint8))
    thin_long |= along

    # --- A stand's own fittings that reach onto the board: the clamps over its two ends.
    # Black, broader than any connector, and mostly beside the board, where a part plugged
    # into the board is mostly on it. What they cover of the board is no part.
    fittings = np.zeros((h, w), np.uint8)
    stand_black = np.zeros((h, w), np.uint8)
    if stand is not None:
        half = 0.5
        black = cv2.resize(((light < 0.45 * white[0]) & usable).astype(np.uint8) * 255, None, fx=half, fy=half,
                           interpolation=cv2.INTER_AREA)
        k = int(round(STAND_FITTING_MM * MM * half)) | 1
        broad_black = cv2.morphologyEx((black > 127).astype(np.uint8), cv2.MORPH_OPEN,
                                       cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(broad_black, connectivity=8)
        on_board = np.bincount(labels[int(fy0 * half):int(fy1 * half), int(fx0 * half):int(fx1 * half)].ravel(), minlength=count)
        mine = [i for i in range(1, count) if 0 < on_board[i] < 0.5 * stats[i, cv2.CC_STAT_AREA]]
        # The other broad black things on the stand, clear of the board: a hole in it, a
        # part lying on it, the Arduino in its cradle (see find_parts for what they mean)
        top_small = cv2.resize(top, (broad_black.shape[1], broad_black.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
        on_top = np.bincount(labels[top_small].ravel(), minlength=count)
        others = [i for i in range(1, count) if on_board[i] == 0 and on_top[i] > 0.9 * stats[i, cv2.CC_STAT_AREA]]
        stand_black = cv2.resize(np.isin(labels, others).astype(np.uint8) * 255, (w, h), interpolation=cv2.INTER_NEAREST)
        if mine:
            grow = 2 * int(round(STAND_FITTING_EDGE_MM * MM * half)) + 1
            shape = cv2.dilate(np.isin(labels, mine).astype(np.uint8) * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow, grow)))
            fittings = cv2.resize(shape, (w, h), interpolation=cv2.INTER_NEAREST)
            covered = fittings[fy0:fy1, fx0:fx1] > 0
            face_colored[covered] = False
            dark_long[covered] = 0
            thin_long[covered] = 0
            along[covered] = 0

    colored[fy0:fy1, fx0:fx1] = face_colored
    dark[fy0:fy1, fx0:fx1] = dark_long > 0
    thin = np.zeros((h, w), np.uint8)
    thin[fy0:fy1, fx0:fx1] = thin_long
    on_holes = np.zeros((h, w), np.uint8)
    on_holes[fy0:fy1, fx0:fx1] = along

    return {
        "colored": colored.astype(np.uint8) * 255,
        "dark": dark.astype(np.uint8) * 255,
        "thin": thin,
        # Dark runs along a line of holes: a wire lying on it, too dull to count as coloured
        "on_holes": on_holes,
        "wood": wood,
        "stand": None if stand is None else stand[0],
        "stand_white": None if stand is None else stand[1],  # the stand's own colour (Lab)
        # What the stand's own fittings cover, on the board and beside it
        "fittings": fittings,
        # Broad black things on the stand, clear of the board, as they are (not grown)
        "stand_black": stand_black,
        # Kept for tracing thin resistor leads, which are too faint for the masks above
        "face_light": face_lab[..., 0],
        "face_bg_light": bg[..., 0],
        "face_origin": (fx0, fy0),
        "face_plastic": plastic_colour,  # the bare board's own colour (Lab a and b)
    }


def wide_objects(mask, min_width_mm=3.2):
    """Regions of the mask wider than a jumper wire or its connector.

    That is the Arduino, the USB cable and other clutter. Wires that touch them would
    otherwise merge into one shape with them.
    """
    scale = 0.5
    small = cv2.resize(mask, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    small = (small > 127).astype(np.uint8) * 255
    k = int(round(min_width_mm * MM * scale)) | 1
    opened = cv2.morphologyEx(small, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    grow = int(round(1.5 * MM * scale))
    opened = cv2.dilate(opened, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1)))
    return cv2.resize(opened, (mask.shape[1], mask.shape[0]), interpolation=cv2.INTER_NEAREST)


# ---------------------------------------------------------------------------
# Tracing
# ---------------------------------------------------------------------------

_NEIGHBOURS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def _farthest(skel, start):
    """Breadth-first search over skeleton pixels; returns the farthest pixel and the parent map."""
    parents = {start: None}
    queue = deque([start])
    last = start
    h, w = skel.shape
    while queue:
        y, x = queue.popleft()
        last = (y, x)
        for dy, dx in _NEIGHBOURS:
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and skel[ny, nx] and (ny, nx) not in parents:
                parents[(ny, nx)] = (y, x)
                queue.append((ny, nx))
    return last, parents


def longest_path(mask):
    """Centre line of a blob from one end to the other, as an (N, 2) array of x, y points."""
    skel = skeletonize(mask > 0)
    ys, xs = np.nonzero(skel)
    if len(ys) == 0:
        return np.zeros((0, 2), np.float32)
    a, _ = _farthest(skel, (int(ys[0]), int(xs[0])))
    b, parents = _farthest(skel, a)
    path = []
    node = b
    while node is not None:
        path.append((node[1], node[0]))
        node = parents[node]
    return np.array(path, dtype=np.float32)


def _area_around(mask, point, radius):
    """Number of set pixels of `mask` within `radius` of a point."""
    h, w = mask.shape
    r = int(np.ceil(radius))
    cx, cy = int(round(point[0])), int(round(point[1]))
    x0, y0, x1, y1 = max(0, cx - r), max(0, cy - r), min(w, cx + r + 1), min(h, cy + r + 1)
    if x0 >= x1 or y0 >= y1:
        return 0.0
    yy, xx = np.mgrid[y0:y1, x0:x1]
    return float(((mask[y0:y1, x0:x1] > 0) & (np.hypot(xx - cx, yy - cy) <= radius)).sum())


def _path_length(path):
    return float(np.linalg.norm(np.diff(path, axis=0), axis=1).sum()) if len(path) > 1 else 0.0


def _tip(mask, dist, path, from_start):
    """Follow the centre line past its last point to the edge of the blob.

    Returns (pin, tip, direction). A connector's square foot sits flat on the board, so
    the pin is half a housing-width in from the tip; thin leads end at the tip itself.
    """
    pts = path if from_start else path[::-1]
    end = pts[0]
    back = pts[min(len(pts) - 1, int(0.8 * P))]
    direction = end - back
    norm = np.linalg.norm(direction)
    if norm < 1e-6:
        return end, end, np.zeros(2, np.float32)
    direction = direction / norm
    h, w = mask.shape
    tip = end.copy()
    for step in np.arange(0, 3 * P, 0.5):
        p = end + direction * step
        x, y = int(round(p[0])), int(round(p[1]))
        if not (0 <= x < w and 0 <= y < h) or not mask[y, x]:
            break
        tip = p
    # Width of the blob near its end decides how far in the pin is
    near_end = pts[:max(2, int(0.5 * P))]
    half_width = float(np.median(dist[near_end[:, 1].astype(int), near_end[:, 0].astype(int)]))
    pin = tip - direction * min(half_width, HOUSING_HALF_WIDTH)
    return pin, tip, direction


def _straight_on(mask, run):
    """Where a wire's shape ends when it is followed straight on from a little way back.

    `run` is the centre line starting at the end in question. The centre line's last
    millimetre or two can hook to one side: a wire lying over a hole leaves the hole's
    visible half stuck to its side, and next to the wire's end that pulls the line's end
    over (layout 15, third photo: the end read h8, the hole lain over, for i8). The
    heading is taken from before any such hook. Returns (end, heading), or None for a
    centre line too short to tell.
    """
    near, far = int(0.6 * P), int(2.0 * P)
    if len(run) <= far:
        return None
    straight = run[near] - run[far]
    straight = straight / (np.linalg.norm(straight) + 1e-6)
    h, w = mask.shape
    last = run[near]
    for step in np.arange(0, 3 * P, 0.5):
        p = run[near] + straight * step
        x, y = int(round(p[0])), int(round(p[1]))
        if not (0 <= x < w and 0 <= y < h) or not mask[y, x]:
            break
        last = p
    return last, straight


# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------

def color_name(bgr_pixels, pale=45):
    """Everyday colour name for a set of pixels. Under a saturation of `pale` they are white or grey."""
    if len(bgr_pixels) == 0:
        return "unknown"
    median = np.median(bgr_pixels.reshape(-1, 3), axis=0).astype(np.uint8).reshape(1, 1, 3)
    hue, sat, val = cv2.cvtColor(median, cv2.COLOR_BGR2HSV)[0, 0].astype(int)
    if val < 55 or (val < 90 and sat < 80):
        return "black"
    if sat < pale:
        return "white" if val > 185 else "gray"
    if hue < 8 or hue >= 170:
        return "red"
    if hue < 20:
        return "brown" if val < 130 else "orange"
    if hue < 34:
        return "yellow"
    if hue < 105:  # dark green jumper wires photograph as teal
        return "green"
    if hue < 131:
        return "blue"
    if hue < 160:
        return "purple"
    return "pink"


# ---------------------------------------------------------------------------
# Parts
# ---------------------------------------------------------------------------

@dataclass
class Pin:
    hole: Hole = None        # set when the pin is in a breadboard hole
    target: str = "free"     # "breadboard", "arduino", "object" (ends at some other big item), "out of view", "free"
    xy: tuple = None         # scene position of the end
    direction: tuple = (0.0, 0.0)  # which way the part was heading when it ended
    socket: str = None       # Arduino pin name when target is "arduino"
    certainty: float = None  # 0..1 for an Arduino pin
    housed: bool = False     # the wire ends in a black connector housing here
    tip: tuple = None        # where the traced shape stops, before any correction
    role: str = None         # what the pin is on a part whose pins differ: "wiper" or "end" on a potentiometer, "positive" or "negative" on a motor
    lead: str = None         # on a motor, the colour of the lead that ends here: "red" or "black"
    end_on: list = None      # for an end in a connector seen end-on: the holes the connector hides, nearest its middle first


@dataclass
class Part:
    kind: str                # "wire", "resistor", "led", "potentiometer", "cable", "motor", "fan", "button"
    color: str
    pins: list = field(default_factory=list)
    path: np.ndarray = None  # centre line in the scene
    box: tuple = None        # x, y, w, h in the scene
    on_board: bool = True
    confidence: float = 0.0
    notes: list = field(default_factory=list)
    attached_to: object = None  # the part this one is mounted on: a fan's motor


def _confidence(pins):
    """A part is as sure as its least sure pin. A breadboard pin is less sure the
    further it landed from the centre of its hole."""
    scores = []
    for p in pins:
        if p.hole is not None:
            scores.append(float(np.clip(1 - p.hole.distance / 0.6, 0.05, 1)))
        elif p.certainty is not None:
            scores.append(p.certainty)
    return min(scores) if scores else 0.3


def _neighbour_pairs(holes):
    """Every two holes one pitch apart, as (index, index, runs along the board's length).

    Two legs 2.54 mm apart fit any such pair. Along the board's length they land in
    different rows, which is how an LED is normally placed; across it, within one strip,
    both legs are on the same row and the LED is shorted, but it can still be put there.
    """
    gaps = holes.points[:, None] - holes.points[None]
    distance = np.linalg.norm(gaps, axis=2) / P
    first, second = np.nonzero((distance > 0.9) & (distance < 1.1))
    keep = first < second
    return [(int(i), int(j), bool(abs(gaps[i, j, 0]) > abs(gaps[i, j, 1]))) for i, j in zip(first[keep], second[keep])]


def find_leds(scene_img, masks, grid, holes, camera, leg_mm=None):
    """LEDs on the board: compact, strongly coloured blobs.

    Opening with a disc wider than a wire leaves only the domes, so a wire running past
    an LED does not swallow it. `leg_mm` is how far the LEDs stand off the board.
    """
    leg_mm = LED_LEG_HEIGHT_MM if leg_mm is None else leg_mm
    pairs = _neighbour_pairs(holes)
    fx0, fy0, fx1, fy1 = face(grid, scene_img.shape)
    colored = masks["colored"][fy0:fy1, fx0:fx1]
    k = int(round(2.2 * MM)) | 1
    domes = cv2.morphologyEx(colored, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(domes, connectivity=8)
    # The whole coloured shape each dome belongs to, to tell a dome from a fat bit of wire
    _, shapes, shape_stats, _ = cv2.connectedComponentsWithStats(colored, connectivity=8)
    leds, area_mask = [], np.zeros(masks["colored"].shape, np.uint8)
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        diameter_mm = 2 * np.sqrt(area / np.pi) / MM
        if not (2.5 <= diameter_mm <= 8) or max(w, h) / max(min(w, h), 1) > 1.7:
            continue
        blob = labels == i
        # Where a wire bends into its connector it bunches up as wide as a small dome
        whole = shapes[blob][0]
        if shape_stats[whole, cv2.CC_STAT_AREA] > 3 * area:
            continue
        ys, xs = np.nonzero(blob)
        pts = np.stack([xs + fx0, ys + fy0], axis=1).astype(np.float32)
        part = Part(kind="led", color=color_name(scene_img[fy0:fy1, fx0:fx1][blob]),
                    box=(int(x + fx0), int(y + fy0), int(w), int(h)))

        center = pts.mean(axis=0)
        outward = center - camera.nadir
        off_centre = float(np.linalg.norm(outward))
        outward /= off_centre + 1e-6
        if leg_mm > LED_SEATED_MM:
            # Standing on long legs, the body leans too far and too freely to say which way
            # its legs run, so they are taken to be in two different rows, the usual way.
            # Its rim is at the end nearest the point under the camera; the legs drop from
            # the rim to the board. (Fitted to layouts 1 and 2.)
            nearest_edge = center + outward * float(((pts - center) @ outward).min())
            base = camera.ground_point(nearest_edge + outward * LED_FLANGE_RADIUS, leg_mm)
            row_pitch = (grid.row_x[-1] - grid.row_x[0]) / (len(grid.row_x) - 1)
            a = holes.nearest((base[0] - row_pitch / 2, base[1]))
            b = holes.nearest((base[0] + row_pitch / 2, base[1]))
        else:
            # Sitting on the board, the body only leans the way everything tall does: away
            # from the point under the camera, more the higher up. The blob shows the whole
            # body, so its middle is the body's middle height, and the legs are back toward
            # the camera from there by the lean of that height.
            top = leg_mm + LED_BODY_MM
            lean = 0.5 * off_centre * (leg_mm / (camera.height_mm - leg_mm) + top / (camera.height_mm - top))
            base = center - outward * lean

            # The legs are in two neighbouring holes, and the body hides both of them
            # A hole is hidden if the LED's coloured shape lies over it. (Brightness is no
            # guide here: under a dark blue dome a hidden hole looks as black as an open one.)
            hx = np.clip(np.round(holes.points[:, 0]).astype(int) - fx0, 0, blob.shape[1] - 1)
            hy = np.clip(np.round(holes.points[:, 1]).astype(int) - fy0, 0, blob.shape[0] - 1)
            under = cv2.dilate(blob.astype(np.uint8), np.ones((5, 5), np.uint8))[hy, hx] > 0
            fill = masks["hole_fill"]
            hidden = under | (fill >= LED_HIDES_HOLE)
            best, best_cost = None, np.inf
            for must_be_hidden in (True, False):
                for i, j, along_board in pairs:
                    if must_be_hidden and not (hidden[i] and hidden[j]):
                        continue
                    middle = (holes.points[i] + holes.points[j]) / 2
                    cost = float(np.linalg.norm(middle - base)) / P + (0.0 if along_board else LED_ACROSS_ROWS)
                    if cost < best_cost:
                        best, best_cost = (i, j), cost
                if best is not None and best_cost < 1.0:
                    break
            if best is None:
                continue
            miss = float(np.linalg.norm((holes.points[best[0]] + holes.points[best[1]]) / 2 - base)) / P
            a, b = holes.at(best[0], miss), holes.at(best[1], miss)
        part.pins = [Pin(hole=a, target="breadboard", xy=a.xy), Pin(hole=b, target="breadboard", xy=b.xy)]
        part.confidence = _confidence(part.pins) * 0.6
        part.notes.append("legs are hidden under the dome; holes estimated from where the body stands")
        leds.append(part)

        full = np.zeros(area_mask.shape, np.uint8)
        full[fy0:fy1, fx0:fx1][blob] = 255
        grow = int(round(0.8 * MM))
        area_mask |= cv2.dilate(full, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1)))
    return leds, area_mask


def find_potentiometers(scene_img, masks, grid, holes, camera):
    """Trimmer potentiometers of the kind in the starter kit: a round black body about
    10 mm across with one flat side, standing on three pins.

    Seen from above, the single pin (the wiper) is under the edge of the round side and
    the other two are under the flat side, 5.08 mm apart. The two sides are 10.16 mm
    apart, so the part usually sits across the centre gap of the board. Nothing else on a
    breadboard is black, round and that big: connector housings are a fifth of the area.

    Returns (parts, mask of the bodies).
    """
    fx0, fy0, fx1, fy1 = face(grid, scene_img.shape)
    dark = masks["dark"][fy0:fy1, fx0:fx1]
    k = int(round(2.5 * MM)) | 1
    solid = cv2.morphologyEx(dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    pots, area_mask = [], np.zeros(masks["dark"].shape, np.uint8)
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        lo, hi = POT_BODY_MM
        if not (POT_AREA_MM2[0] <= area / MM ** 2 <= POT_AREA_MM2[1] and lo <= w / MM <= hi and lo <= h / MM <= hi):
            continue
        blob = labels[y:y + h, x:x + w] == i
        outline = max(cv2.findContours(blob.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)
        (_, _), radius = cv2.minEnclosingCircle(outline)
        if area / (np.pi * radius ** 2) < POT_ROUNDNESS:
            continue

        # Which side is round: a little way in from each edge of the outline's box, the
        # body is narrowest on the round side and nearly full width on the other three.
        inset = int(0.12 * min(w, h))
        widths = {(0, 1): blob[inset].sum(), (0, -1): blob[h - 1 - inset].sum(),
                  (1, 0): blob[:, inset].sum(), (-1, 0): blob[:, w - 1 - inset].sum()}
        ranked = sorted(widths, key=widths.get)
        toward_pair = np.array(ranked[0], dtype=np.float32)   # from the round side to the flat one
        sure = (widths[ranked[1]] - widths[ranked[0]]) / P >= POT_ROUND_SIDE_NARROWER
        across = np.array([-toward_pair[1], toward_pair[0]], dtype=np.float32)

        # The body stands well clear of the board, so it shows shifted away from the
        # point under the camera
        centre = camera.ground_point((x + w / 2 + fx0, y + h / 2 + fy0), POT_LEAN_MM)
        wanted = [("wiper", centre - toward_pair * 0.5 * POT_PIN_SPAN * P),
                  ("end", centre + toward_pair * 0.5 * POT_PIN_SPAN * P - across * 0.5 * POT_PIN_PAIR * P),
                  ("end", centre + toward_pair * 0.5 * POT_PIN_SPAN * P + across * 0.5 * POT_PIN_PAIR * P)]
        part = Part(kind="potentiometer", color="black", box=(int(x + fx0), int(y + fy0), int(w), int(h)))
        for role, xy in wanted:
            hole = holes.nearest(xy)
            pin = Pin(xy=tuple(np.round(xy, 1).tolist()), role=role)
            if hole.distance <= 0.6:
                pin.hole, pin.target, pin.xy = hole, "breadboard", hole.xy
            part.pins.append(pin)
        part.confidence = _confidence(part.pins) * (1.0 if sure else 0.4)
        if not all(pin.hole is not None for pin in part.pins):
            part.confidence *= 0.4
        if not sure:
            part.notes.append("could not tell which side of the body is round, so the single pin may be on the opposite side")
        pots.append(part)

        full = np.zeros(area_mask.shape, np.uint8)
        full[y + fy0:y + fy0 + h, x + fx0:x + fx0 + w][blob] = 255
        grow = int(round(1.5 * MM))
        area_mask |= cv2.dilate(full, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1)))
    return pots, area_mask


def find_housings(masks):
    """Label the black connector housings: dark blobs wider than a wire or a hole.

    Opening with a disc wider than both leaves the housings and drops the wires, the
    holes, and the thin spurs that holes and shadow cores leave on a housing's outline.
    """
    k = int(round(1.7 * MM)) | 1
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    opened = cv2.morphologyEx(masks["dark"], cv2.MORPH_OPEN, disc)
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(opened, connectivity=8)

    # Seen from straight above, a housing is a black ring around the coloured wire going
    # into it, which the opening above removes. Opening black and coloured pixels together
    # and keeping the mostly black blobs finds those. They are kept apart, as a fallback.
    solid = cv2.morphologyEx(masks["dark"] | masks["colored"], cv2.MORPH_OPEN, disc)
    r_count, r_labels, r_stats, r_centroids = cv2.connectedComponentsWithStats(solid, connectivity=8)
    black = np.bincount(r_labels.ravel(), weights=(masks["dark"].ravel() > 0), minlength=r_count)
    area = r_stats[:, cv2.CC_STAT_AREA]
    is_ring = (black / np.maximum(area, 1) >= 0.4) & (area > 2 * MM ** 2) & (area < 30 * MM ** 2)
    is_ring[0] = False
    return labels, stats, centroids, (r_stats[is_ring], r_centroids[is_ring])


@dataclass
class Housing:
    label: int             # blob label, or 0 for a housing only seen as a ring from above
    estimate: np.ndarray   # where the pin goes in, judged from the housing's shape
    axis: np.ndarray       # direction from the wire toward the pin
    upright: np.ndarray    # for a housing seen from above: where its foot is if it stands straight
    on_path: bool          # the wire's centre line runs into the housing
    center: np.ndarray = None  # middle of the black shape
    box: tuple = None      # its x, y, width and height


def _upright_foot(center, camera):
    """Foot of an upright housing whose top is seen at `center`.

    The camera sees the top pushed away from the point below the camera, so the foot is
    back toward that point: about half the housing's lean, plus a little for the pin.
    """
    toward = camera.nadir - center
    distance = float(np.linalg.norm(toward))
    toward = toward / (distance + 1e-6)
    lean = 14.0 * distance / (camera.height_mm - 14.0)
    return center + toward * (0.5 * lean + 0.3 * P), toward


def _housing_pin(housings, path, from_start, camera):
    """Where a jumper wire's pin goes into the board, from the housing at that end of the wire.

    Returns a Housing, or None when the wire has no housing there.
    """
    labels, stats, centroids, (ring_stats, ring_centroids) = housings
    h, w = labels.shape
    pts = path if from_start else path[::-1]
    xs = np.clip(pts[:, 0].astype(int), 0, w - 1)
    ys = np.clip(pts[:, 1].astype(int), 0, h - 1)
    on_path = labels[ys, xs]
    reach = min(len(pts), int(2 * P))
    hits = on_path[:reach][on_path[:reach] > 0]
    if len(hits) == 0:
        # No solid housing here. Is the wire's end at the rim of one seen from above?
        if len(ring_centroids) == 0:
            return None
        gaps = np.hypot(ring_centroids[:, 0] - pts[0][0], ring_centroids[:, 1] - pts[0][1])
        nearest = int(gaps.argmin())
        _, _, bw, bh, _ = ring_stats[nearest]
        if gaps[nearest] > 1.3 * P or max(bw, bh) >= 1.6 * 2 * HOUSING_HALF_WIDTH:
            return None
        middle = ring_centroids[nearest].astype(np.float32)
        foot, toward = _upright_foot(middle, camera)
        return Housing(0, foot, toward, foot, False, middle, tuple(int(v) for v in ring_stats[nearest][:4]))

    label = int(np.bincount(hits).argmax())
    x, y, bw, bh, area = stats[label]
    if area > 70 * MM ** 2:
        return None  # too big to be a connector

    # The wire joins the housing where its centre line first enters the blob
    inside = np.nonzero(on_path == label)[0]
    attach = pts[min(int(inside.max()) + 1, len(pts) - 1)]

    by, bx = np.nonzero(labels[y:y + bh, x:x + bw] == label)
    blob = np.stack([bx + x, by + y], axis=1).astype(np.float32)
    center = blob.mean(axis=0)
    axis = center - attach
    norm = float(np.linalg.norm(axis))
    if norm < 1.0:
        return None
    axis /= norm
    far = center + axis * float(((blob - center) @ axis).max())
    upright = _upright_foot(center, camera)[0] if max(bw, bh) < 1.6 * 2 * HOUSING_HALF_WIDTH else None

    # Housings rarely sit flush: a little bare pin shows past the far end and drops
    # into the hole right there. (Checked against holes read off the real board.)
    return Housing(label, far + axis * PIN_PAST_HOUSING, axis, upright, True, center, (int(x), int(y), int(bw), int(bh)))


def _holes_under(housing, holes):
    """The holes a connector seen end-on hides, nearest its middle first."""
    x, y, bw, bh = housing.box
    m = HOUSING_COVERS * P
    px, py = holes.points[:, 0], holes.points[:, 1]
    hidden = np.nonzero((px >= x - m) & (px <= x + bw + m) & (py >= y - m) & (py <= y + bh + m))[0]
    return sorted(hidden.tolist(), key=lambda i: float(np.linalg.norm(holes.points[i] - housing.center)))


def _clean_round(masks, xy):
    """Share of the plastic right round a hole that shows clean: as light as bare plastic,
    with nothing coloured or black on it. An empty hole in plain view has clean plastic
    nearly all round it; a hole with a connector standing in it or leaning over it has none."""
    ring = np.concatenate([_RING * 0.33 * P, _RING * 0.42 * P])
    h, w = masks["colored"].shape
    sx = np.clip(np.round(xy[0] + ring[:, 0]).astype(int), 0, w - 1)
    sy = np.clip(np.round(xy[1] + ring[:, 1]).astype(int), 0, h - 1)
    ox, oy = masks["face_origin"]
    light, plastic = masks["face_light"], masks["face_bg_light"]
    rx = np.clip(sx - ox, 0, light.shape[1] - 1)
    ry = np.clip(sy - oy, 0, light.shape[0] - 1)
    bright = light[ry, rx] / np.maximum(plastic[ry, rx], 1) >= 0.85
    return float((bright & (masks["colored"][sy, sx] == 0) & (masks["dark"][sy, sx] == 0)).mean())


def _standing_holes(masks, holes, housing, hidden):
    """Where a connector seen end-on has its pin if it stands on it: up to two holes, best first.

    The black shape is the connector's top. Standing straight, it hides its own hole.
    Pulled over a little by its wire, it shows its side as well, and the hole is at the
    foot of that side: a little back from the top toward the point under the camera. So
    the hole at the foot comes first and the holes under the top after it, and a hole
    with clean plastic round it is left out, because it is in plain view and empty.
    Measured as the clean share of the plastic round the hole: 0.00 to 0.03 at the hole
    the pin is in (layouts 13 to 15), 0.66 to 0.78 at the empty hole the foot points at
    when the connector stands straight (layouts 13 and 14).
    """
    foot = holes.nearest(housing.upright)
    order = ([holes.labels.index(foot.label)] if foot.distance <= 0.8 else []) + list(hidden)
    found = []
    for i in dict.fromkeys(order):
        if _clean_round(masks, holes.points[i]) < HOLE_IN_VIEW:
            found.append(holes.at(i))
    return found[:2] or None


def _framed_holes(black, tip, holes, camera):
    """The holes inside the black that frames a wire's end, nearest the connector's foot first.

    A connector seen end-on with its wire coming straight up out of it shows only as a
    black frame round the wire, and is not always picked out as a connector. The frame
    still says where it stands: the frame is the connector's top, and its foot is a little
    back toward the point under the camera (layout 13, second photo: the frame covers d30
    and e30 and its middle is nearer e30, but the camera is above the board's other edge
    and the foot is at d30). Returns up to two holes, or None.
    """
    h, w = black.shape
    r = int(1.5 * P)
    tx, ty = int(round(tip[0])), int(round(tip[1]))
    x0, y0, x1, y1 = max(0, tx - r), max(0, ty - r), min(w, tx + r + 1), min(h, ty + r + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    count, labels, stats, _ = cv2.connectedComponentsWithStats((black[y0:y1, x0:x1] > 0).astype(np.uint8), connectivity=8)
    if count < 2:
        return None
    ys, xs = np.nonzero(labels)
    close = np.hypot(xs + x0 - tip[0], ys + y0 - tip[1]) <= P
    if not close.any():
        return None
    frame = int(np.bincount(labels[ys[close], xs[close]]).argmax())  # the black with most of itself at the wire's end
    fx, fy, fw, fh = stats[frame, :4]
    if not (FRAME_SIDES_MM[0] * MM <= min(fw, fh) and max(fw, fh) <= FRAME_SIDES_MM[1] * MM):
        return None  # not the size of a connector seen end-on
    foot = _upright_foot(np.array([x0 + fx + fw / 2, y0 + fy + fh / 2], np.float32), camera)[0]
    m = HOUSING_COVERS * P
    px, py = holes.points[:, 0], holes.points[:, 1]
    inside = np.nonzero((px >= x0 + fx - m) & (px <= x0 + fx + fw + m) & (py >= y0 + fy - m) & (py <= y0 + fy + fh + m))[0]
    order = sorted(inside.tolist(), key=lambda i: float(np.linalg.norm(holes.points[i] - foot)))
    return [holes.at(i) for i in order[:2]] or None


def _in_plain_view(masks, holes, housing, pin_xy):
    """Whether the hole a connector's pin was put in is plainly empty, and apart from the connector.

    A jumper's connector leans the way its wire pulls, and its pin goes in at its far tip:
    the connector runs right up to that hole. The connector on a motor's thin lead stands
    straight on its pin and hides the hole, and the hole past it is then an open one with
    bare plastic between the two. Lightest spot on the way from the middle of the connector
    to the hole, as a share of the plastic: 0.90 and 0.93 on layout 13, 0.37 to 0.69 at
    twelve jumper connectors on layouts 1 and 2 (0.83 at one on layout 3, the nearest miss).
    """
    found = holes.nearest(pin_xy)
    if found.distance > 0.8 or masks["hole_fill"][holes.labels.index(found.label)] >= LEAD_HOLE_OPEN:
        return False
    fx0, fy0 = masks["face_origin"]
    light, plastic = masks["face_light"], masks["face_bg_light"]
    line = np.linspace(housing.center, found.xy, 40)
    xs = np.clip(np.round(line[:, 0]).astype(int) - fx0, 0, light.shape[1] - 1)
    ys = np.clip(np.round(line[:, 1]).astype(int) - fy0, 0, light.shape[0] - 1)
    return float((light[ys, xs] / np.maximum(plastic[ys, xs], 1)).max()) >= HOUSING_GAP_LIGHT


def _bare_pin(holes, tip, direction, sheath, reach=None, masks=None):
    """Where a wire with no connector goes into the board, from where its traced shape stops.

    `sheath` marks coloured and black pixels: the wire itself, but not the holes.
    `masks` (from segment) lets the bare metal be looked for directly when no hole lies
    at the end of the sheath.

    The bare metal starts where the sheath ends, so the pin is in the first hole at or just
    beyond the end of the sheath. Often the traced shape has already followed the metal
    into the dark of that hole. When the wire is not pushed fully home, the sheath stops
    up to half a hole short, sometimes right over the hole before.

    When no hole lies just ahead, the wire turns down at the very end of its sheath, whose
    rounded end then reaches a quarter of a pitch past the hole's centre.
    (Measured on layout 4 against the holes checked on the real board.)
    """
    h, w = sheath.shape
    end, bare = tip, 0.0
    for back in np.arange(0, BARE_METAL_MOST * P, 0.5):
        q = tip - direction * back
        x, y = int(round(q[0])), int(round(q[1]))
        if 1 <= x < w - 1 and 1 <= y < h - 1 and sheath[y - 1:y + 2, x - 1:x + 2].any():
            end, bare = q, back / P
            break
    if reach is None and bare >= BARE_METAL_TRACED:
        # The traced shape carries on well past the sheath: it has followed the bare metal
        # across the plastic and into its hole, however far from the sheath that is.
        in_hole = tip - direction * BARE_TIP_PAST_HOLE * P
        if holes.nearest(in_hole).distance <= BARE_IN_HOLE:
            return in_hole
    across = np.array([-direction[1], direction[0]], dtype=np.float32)
    offset = holes.points - end
    ahead, side = offset @ direction / P, offset @ across / P
    lo, hi = BARE_HOLE_AHEAD
    if reach is not None:
        # The wire was followed only as far as an LED standing beside its end. The LED's
        # dome leans over the board, so the wire's hole can be further on, under the dome.
        hi = reach
    candidates = np.nonzero((ahead >= lo) & (ahead <= hi) & (np.abs(side) <= BARE_HOLE_ASIDE))[0]
    if len(candidates):
        best = candidates[np.hypot(ahead[candidates] - 0.25, side[candidates]).argmin()]
        return end + direction * float(ahead[best]) * P
    past_tip = tip - direction * BARE_TIP_PAST_HOLE * P
    if masks is not None and reach is None and holes.nearest(past_tip).distance > 0.8:
        # No hole at the end of the sheath, and none where the traced shape stops: the
        # wire would be reported as plugged into nothing. Then it was stripped further
        # back, and up to a hole and a half of bare metal runs on to its hole. Whether
        # the traced shape followed that metal is a matter of luck (on two photos of
        # layout 11, taken minutes apart, it did once). So look for the metal itself: a
        # thin line showing all the way from the end of the sheath to a hole, as for a
        # resistor's lead. Only for an end that found no hole otherwise: tried on every
        # end, it moved one that was already right (layout 9, b33 to c32).
        direction = np.asarray(direction, dtype=np.float32)
        start, heading, profile, _, anchor = _fit_lead(masks, holes, end, direction, turn=BARE_METAL_TURN,
                                                       shift=BARE_METAL_SHIFT, reach=BARE_METAL_MOST)
        if anchor is not None:
            found = _lead_hole(holes, masks["hole_fill"], start, heading, profile)
            if found is not None:
                return holes.points[found[0]]
    return past_tip


def _stands_ahead(area, tip, direction):
    """Whether `area` (the tall parts) begins right at a wire's end, straight ahead of it.

    Measured on layouts 8 to 12: where a wire really stops at an LED or a potentiometer the
    part begins within 0.15 of a pitch; where it ends in a hole of its own beside one, 0.45
    or more.
    """
    h, w = area.shape
    for ahead in np.arange(0.0, PART_AHEAD_WITHIN + 0.01, 0.05):
        x, y = np.round(tip + direction * ahead * P).astype(int)
        if 0 <= x < w and 0 <= y < h and area[y, x]:
            return True
    return False


def _back_at_tall_part(run, at_tall_part):
    """Where a wire's trace last touched an LED or a potentiometer before it wandered off.

    `run` is the trace from its end backwards. Returns (point, heading there), with the
    heading taken from further back along the wire, or None if the last stretch of the
    trace never came near such a part.

    A wire plugged in right beside a tall part is cut where it meets the area kept clear
    round that part. Its trace is the longest line through what is left, and when a shadow
    or a printed mark touches the wire near the cut, that line turns off along it and ends
    away from the part (layout 12, second photo: the green wire beside the potentiometer).
    """
    h, w = at_tall_part.shape
    window = run[:int(TRACE_WANDERS * P)]
    xs = np.clip(window[:, 0].astype(int), 0, w - 1)
    ys = np.clip(window[:, 1].astype(int), 0, h - 1)
    touching = np.nonzero(at_tall_part[ys, xs])[0]
    if len(touching) == 0:
        return None
    rest = run[int(touching[0]):]
    near, far = int(0.6 * P), int(2.0 * P)
    if len(rest) <= far:
        return None
    straight = rest[near] - rest[far]
    heading = straight / (np.linalg.norm(straight) + 1e-6)
    return rest[near] + heading * float(np.linalg.norm(rest[0] - rest[near])), heading


_RING = np.array([[np.cos(a), np.sin(a)] for a in np.linspace(0, 2 * np.pi, 16, endpoint=False)], dtype=np.float32)


def _grey_patch_holes(housings, label, masks, holes, path):
    """Labels of the holes under a grey patch beside a housing.

    A housing rarely stands straight over its hole. In the photo its black body often
    ends up beside the hole, joined to it by a grey patch: the bare pin and its shadow.
    Such a hole is ringed by grey instead of clean plastic, touches the housing, and is
    neither under the black body nor under the wire. This is only a hint, used to choose
    between two holes the housing's shape cannot decide between.
    """
    labels, stats = housings[0], housings[1]
    x, y, bw, bh, _ = stats[label]
    light, bg = masks["face_light"], masks["face_bg_light"]
    colored, dark = masks["colored"], masks["dark"]
    ox, oy = masks["face_origin"]
    fh, fw = light.shape
    by, bx = np.nonzero(labels[y:y + bh, x:x + bw] == label)
    blob = np.stack([bx + x, by + y], axis=1).astype(np.float32)[::5]
    wire = path[::4]

    px, py = holes.points[:, 0], holes.points[:, 1]
    nearby = np.nonzero((px > x - P) & (px < x + bw + P) & (py > y - P) & (py < y + bh + P))[0]
    ring = np.concatenate([_RING * 0.33 * P, _RING * 0.42 * P])
    core = np.concatenate([np.zeros((1, 2), np.float32), _RING[::2] * 0.2 * P])
    found = set()
    for i in nearby:
        c = holes.points[i]
        if np.linalg.norm(blob - c, axis=1).min() > 0.8 * P:
            continue  # not touching this housing
        cx = np.round(c[0] + core[:, 0]).astype(int)
        cy = np.round(c[1] + core[:, 1]).astype(int)
        if float((labels[cy, cx] == label).mean()) >= 0.5:
            continue  # under the black body
        if np.linalg.norm(wire - c, axis=1).min() < 0.5 * P and not (labels[cy, cx] == label).any():
            continue  # the wire itself passes over this hole
        sx = np.round(c[0] + ring[:, 0]).astype(int)
        sy = np.round(c[1] + ring[:, 1]).astype(int)
        rx, ry = sx - ox, sy - oy
        if rx.min() < 0 or ry.min() < 0 or rx.max() >= fw or ry.max() >= fh:
            continue
        ratio = light[ry, rx] / (bg[ry, rx] + 1e-6)
        grey = (ratio < 0.75) & (ratio > 0.3) & (colored[sy, sx] == 0) & (dark[sy, sx] == 0)
        if float(grey.mean()) >= 0.5:
            found.add(holes.labels[int(i)])
    return found


def hole_fill(scene_img, holes):
    """How covered each hole looks: 0 for an open hole, 1 for one as light as the plastic.

    An open hole is black whether or not a thin leg goes down into it. A lead lying across
    a hole hides the black. Each hole is judged against the open holes around it, because
    the light changes across the board.
    """
    gray = cv2.cvtColor(scene_img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    h, w = gray.shape
    k = max(1, int(0.13 * P))

    def level(points):
        out = np.zeros(len(points), np.float32)
        for i, (x, y) in enumerate(np.round(points).astype(int)):
            x, y = int(np.clip(x, k, w - k - 1)), int(np.clip(y, k, h - k - 1))
            out[i] = np.median(gray[y - k:y + k + 1, x - k:x + k + 1])
        return out

    points = holes.points
    centre = level(points)
    corners = [level(points + np.array([sx, sy], np.float32) * 0.5 * P) for sx in (-1, 1) for sy in (-1, 1)]
    plastic = np.median(np.array(corners), axis=0)
    near = np.linalg.norm(points[:, None] - points[None], axis=2) < 4.2 * P
    np.fill_diagonal(near, False)
    fill = np.zeros(len(points), np.float32)
    for i in range(len(points)):
        open_level = float(np.median(centre[near[i]]))
        fill[i] = (centre[i] - open_level) / max(float(plastic[i]) - open_level, 1.0)
    return fill


_LATTICE_STEPS = np.array([(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1),
                           (2, 0), (-2, 0), (0, 2), (0, -2)], dtype=np.float32)


def _unlike_clean_board(masks, holes, points, direction):
    """How much each point differs from bare board, for following a thin lead.

    A lead may be darker than the board or, catching the light, brighter, and it runs
    across holes that are dark anyway. So among the holes each point is compared with
    the same spot a hole or two over, where the board repeats exactly: hole against
    hole, plastic against plastic. Away from the holes (the gutter, the strips beside
    the rails) it is compared with the board's clean colour at that height.
    """
    light, bg = masks["face_light"], masks["face_bg_light"]
    ox, oy = masks["face_origin"]
    h, w = light.shape

    def sample(image, pts):
        xs = np.clip(np.round(pts[:, 0] - ox).astype(int), 0, w - 1)
        ys = np.clip(np.round(pts[:, 1] - oy).astype(int), 0, h - 1)
        return image[ys, xs]

    grid = holes.grid
    pitch = np.array([(grid.row_x[-1] - grid.row_x[0]) / (len(grid.row_x) - 1), grid.col_y[1] - grid.col_y[0]], dtype=np.float32)
    here = holes.points[np.linalg.norm(holes.points[None] - points[:, None], axis=2).argmin(axis=1)]
    values = sample(light, points)

    # Steps sideways of the lead, so the comparison spot is not on the lead as well
    steps = _LATTICE_STEPS * pitch
    sideways = np.abs(steps @ direction) / np.linalg.norm(steps, axis=1) < 0.7
    others = []
    for step in steps[sideways]:
        gaps = np.linalg.norm(holes.points[None] - (here + step)[:, None], axis=2)
        there = holes.points[gaps.argmin(axis=1)]
        # No hole there means the pattern does not continue: the gutter, or off the board
        others.append(np.where(gaps.min(axis=1) < 0.3 * P, sample(light, points + (there - here)), np.nan))
    others = np.array(others)
    matches = (~np.isnan(others)).sum(axis=0)
    with np.errstate(all="ignore"):
        typical = np.nanmedian(others, axis=0)
    by_pattern = np.abs(values - np.nan_to_num(typical))
    by_colour = np.abs(values - sample(bg, points))
    # Right at a hole the clean colour says nothing (holes are dark anyway), so with no
    # neighbouring hole to compare against, a point there cannot be judged
    at_hole = np.linalg.norm(points - here, axis=1) < 0.45 * P
    by_colour = np.where(at_hole, 0.0, by_colour)
    return np.where(matches >= 2, by_pattern, np.where(matches == 1, np.minimum(by_pattern, 255), by_colour))


def _trace_lead(masks, holes, start, direction, max_mm=24.0, trail=None):
    """Follow the lead of a resistor standing off the board on long legs, outward from the
    end of its body. Returns where it ends.

    Such leads arc and bend, so this steers: at each step it looks a little way ahead
    over a fan of directions and goes where the board looks least like bare board. It
    stops when nothing lies ahead for a millimetre, or when the lead runs in under
    another part. (A trimmed resistor lying on the board is read by _fit_lead instead:
    steering let its trace turn onto whatever lay beside the lead's hole.)
    """
    heading = np.asarray(direction, dtype=np.float32)
    position = np.asarray(start, dtype=np.float32)
    end = position
    other_parts = masks["colored"] | masks["dark"]
    h, w = other_parts.shape
    fan = np.radians([-40, -25, -12, 0, 12, 25, 40])
    straightness = 1 - 0.3 * np.abs(fan) / fan.max()
    step, look, gap, travelled = 2.0, 5.0, 0.0, 0.0
    followed = []  # (point, how unlike bare board it was, heading there)
    reached_part = False
    for _ in range(int(max_mm * MM / step)):
        cos, sin = np.cos(fan), np.sin(fan)
        ways = np.stack([heading[0] * cos - heading[1] * sin, heading[0] * sin + heading[1] * cos], axis=1)
        ahead = position + look * ways
        evidence = _unlike_clean_board(masks, holes, ahead.astype(np.float32), heading)
        best = int((evidence * straightness).argmax())
        if evidence[best] > 18:
            x, y = int(np.clip(round(ahead[best][0]), 0, w - 1)), int(np.clip(round(ahead[best][1]), 0, h - 1))
            if travelled > 2.0 * MM and other_parts[y, x]:
                reached_part = True
                break
            heading = 0.6 * heading + 0.4 * ways[best]
            heading = heading / np.linalg.norm(heading)
            end, gap = ahead[best], 0.0
            followed.append((end, float(evidence[best]), heading))
            if trail is not None:
                trail.append(end)
        else:
            gap += step
            if gap > LEAD_GAP_MM * MM:
                break
        position = position + step * heading
        travelled += step
    if followed:
        # Past the hole a lead goes down into, the trace can carry on along a shadow or the
        # edge of the next hole. That tail is much fainter than the lead: drop it.
        strength = np.array([unlike for _, unlike, _ in followed])
        # A lead arching over the board fades in and out, so only the faint end is cut
        faint = strength < LEAD_FAINT_TAIL * np.median(strength)
        strong = np.nonzero(~faint)[0]
        last = int(strong[-1]) if len(strong) else 0
        if reached_part and last == len(followed) - 1:
            # Followed clearly all the way: the lead goes in under the other part, such as
            # the dome of an LED standing beside it, and its hole is hidden a little further on
            return end + heading * 0.5 * P
        end, _, heading = followed[last]
        if trail is not None:
            del trail[last + 1:]
    elif reached_part:
        return end + heading * 0.5 * P
    # The lead's bent tip and its shadow carry on a little past the hole it enters
    return end - heading * 0.2 * P


def _hole_zone(masks, holes):
    """Mask of the board within LEAD_HOLE_ZONE of any hole's centre. Made once per scan."""
    if "hole_zone" not in masks:
        zone = np.zeros(masks["colored"].shape, np.uint8)
        radius = int(round(LEAD_HOLE_ZONE * P))
        for x, y in holes.points:
            cv2.circle(zone, (int(round(x)), int(round(y))), radius, 255, -1)
        masks["hole_zone"] = zone
    return masks["hole_zone"]


def _lead_profile(masks, holes, start, direction):
    """What shows along a straight line out from `start`, step by step.

    Returns (distance in pitches, ridge, at_hole, other_part) per step. A lead is a thin
    dark line, so `ridge` is how much darker the line is than the board a little to
    both sides of it. A shadow, the glow of an LED or the edge of a part is darker on
    one side only and scores nothing, which is what lets a lead be told from the part
    standing next to its hole. A hole is a dark spot with board either side as well, so
    near a hole (`at_hole`) the ridge says nothing. `other_part` marks coloured or
    black things on the line.
    """
    aside = np.array([-direction[1], direction[0]], dtype=np.float32) * (LEAD_RIDGE_ASIDE * P)
    s = np.arange(LEAD_STEP, LEAD_REACH + 0.4 + 1e-6, LEAD_STEP)
    points = np.asarray(start, dtype=np.float32) + np.asarray(direction, dtype=np.float32) * (s[:, None] * P)
    light = masks["face_light"]
    ox, oy = masks["face_origin"]

    def lightness(pts):
        xs = np.clip(np.round(pts[:, 0] - ox).astype(int), 0, light.shape[1] - 1)
        ys = np.clip(np.round(pts[:, 1] - oy).astype(int), 0, light.shape[0] - 1)
        return light[ys, xs].astype(np.float32)

    h, w = masks["colored"].shape
    zone = _hole_zone(masks, holes)

    def on(mask, pts):
        xs = np.clip(np.round(pts[:, 0]).astype(int), 0, w - 1)
        ys = np.clip(np.round(pts[:, 1]).astype(int), 0, h - 1)
        return mask[ys, xs] > 0

    here = lightness(points)
    left, right = lightness(points + aside) - here, lightness(points - aside) - here
    ridge = np.clip(np.minimum(left, right), 0, LEAD_RIDGE_MOST)
    at_hole = on(zone, points)
    other_part = on(masks["colored"], points) | on(masks["dark"], points)
    return s, ridge, at_hole, other_part


def _lead_seen(s, ridge, at_hole, other_part, until=None):
    """How far along a line (see _lead_profile) a lead shows, and how well.

    Returns (length in pitches, score). The lead is followed from the body across
    holes, where nothing can be told, until plain board shows nothing for LEAD_BREAK or
    another part lies on the line. Each step that shows adds to the score and each
    plain step takes a little away, so the score is highest for the line that lies
    along the lead for its whole length.

    With `until`, the question is whether the lead shows all the way to that distance,
    where a hole is. If it gives out before, the length returned is None. A hole under
    another part counts as reached when the lead shows right up to that part.
    """
    score = best = length = gap = 0.0
    started = False
    for i in range(len(s)):
        if until is not None and s[i] > until:
            break
        if other_part[i]:
            if s[i] <= LEAD_PAST_BODY:
                continue  # the end of the resistor's own body
            if until is not None and not (gap <= 0.15 and until - s[i] < 1.0):
                return None, 0.0
            break
        if at_hole[i]:
            continue
        if ridge[i] >= LEAD_RIDGE_SEEN:
            started = True
            score += ridge[i] - 0.5 * LEAD_RIDGE_SEEN
            gap = 0.0
            if score > best:
                best, length = score, float(s[i])
        elif started or s[i] > LEAD_STARTS_WITHIN:
            score -= 0.5 * LEAD_RIDGE_SEEN
            gap += LEAD_STEP
            if gap > LEAD_BREAK:
                if until is not None:
                    return None, 0.0
                break
    if until is not None and best < LEAD_FITTED:
        return None, 0.0
    return length, best


def _fit_lead(masks, holes, body_end, direction, turn=None, shift=None, reach=None):
    """The straight line a trimmed lead follows from the end of a resistor's body.

    A lead is a thin dark line from the body to a hole, so the lines tried are those
    from the end of the body to each hole within reach, and one is kept only if the
    lead shows all the way along it. Among those, the line on which it shows best wins.
    Tying the far end to a hole matters: a line left free to point anywhere settles on
    the row numbers printed beside the holes, which are thin dark strokes as well.

    Leads are not in line with the body. Bent by hand, they leave it at up to 30
    degrees and curve a little, and the axis measured from the body's outline is itself
    up to 15 degrees out where a shadow thickens one side. Hence the wide cone
    (LEAD_TURN) and the start moved sideways (LEAD_SHIFT). A gentle curve stays within
    the width over which a lead shows.

    The bare end of a wire stripped further back than usual is the same thing, a thin
    line of metal from the end of the sheath to a hole, and is read the same way with a
    narrower cone and a shorter `reach`.

    Returns (start, direction, profile, length seen in pitches, hole the line was fitted
    to). With no hole reached (a lead catching the light is as bright as the plastic)
    the body's axis is returned and the hole is None.
    """
    turn = LEAD_TURN if turn is None else turn
    shift = LEAD_SHIFT if shift is None else shift
    reach = LEAD_REACH if reach is None else reach
    body_end = np.asarray(body_end, dtype=np.float32)
    direction = np.asarray(direction, dtype=np.float32)
    aside = np.array([-direction[1], direction[0]], dtype=np.float32)
    offset = (holes.points - body_end) / P
    ahead, side = offset @ direction, offset @ aside
    away = np.hypot(ahead, side)
    spread = float(np.tan(np.radians(turn)))
    in_cone = np.nonzero((away > LEAD_PAST_BODY) & (away < reach) & (ahead > 0)
                         & (np.abs(side) <= ahead * spread + shift))[0]
    best = None
    for j in in_cone:
        for moved in np.arange(-shift, shift + 0.01, 0.1):
            start = body_end + aside * (moved * P)
            line = holes.points[j] - start
            distance = float(np.linalg.norm(line)) / P
            heading = (line / (distance * P)).astype(np.float32)
            if distance <= LEAD_PAST_BODY or float(heading @ direction) < np.cos(np.radians(turn)):
                continue
            profile = _lead_profile(masks, holes, start, heading)
            length, score = _lead_seen(*profile, until=distance - LEAD_HOLE_ZONE)
            if length is None:
                continue
            # Of two lines showing the lead equally well, the one nearer the body's axis
            turned = float(np.degrees(np.arccos(np.clip(heading @ direction, -1, 1))))
            rank = score - 0.5 * turned - 20.0 * abs(float(moved))
            if best is None or rank > best[0]:
                best = (rank, start, heading, profile, int(j))
    if best is None:
        profile = _lead_profile(masks, holes, body_end, direction)
        return body_end, direction, profile, _lead_seen(*profile)[0], None
    _, start, heading, profile, anchor = best
    return start, heading, profile, _lead_seen(*profile)[0], anchor


def _lead_hole(holes, fill, start, direction, profile):
    """The hole a trimmed lead goes down into, given its line (see _fit_lead).

    The holes on the line are taken in turn from the body outward. The lead goes into
    the first one that it does not carry on past, and there are two signs that it
    carries on: it shows on the board between that hole and the next, or the hole
    looks filled in because the lead lies across it. A lead catching the light does not
    show on white plastic, so either sign alone is enough if it is strong, and both
    together if each is moderate. The bent end of a lead and its shadow reach a little
    past the hole it enters (up to 0.3 of a pitch), which is why "shows" means over most
    of the way to the next hole. A hole hidden under another part, such as the dome of
    an LED, is taken only if the lead is seen running right up to that part.
    Returns the hole's index and its distance from the line, or None.
    """
    s, ridge, at_hole, other_part = profile
    offset = (holes.points - start) / P
    ahead = offset @ direction
    aside = np.abs(offset @ np.array([-direction[1], direction[0]], dtype=np.float32))
    on_line = np.nonzero((aside < LEAD_ON_LINE) & (ahead > LEAD_PAST_BODY) & (ahead < LEAD_REACH))[0]
    on_line = on_line[np.argsort(ahead[on_line])]
    board = ~at_hole & ~other_part
    shows = ridge >= LEAD_RIDGE_SEEN
    part_at = next((float(s[i]) for i in range(len(s)) if other_part[i] and s[i] > LEAD_PAST_BODY), None)
    last = None
    for k, j in enumerate(on_line):
        here = float(ahead[j])
        if part_at is not None and here > part_at:
            before = board & (s > part_at - 0.3) & (s < part_at)
            if before.sum() >= 2 and float(shows[before].mean()) >= 0.5 and here < part_at + 1.0:
                last = int(j)
            break
        last = int(j)
        following = float(ahead[on_line[k + 1]]) if k + 1 < len(on_line) else None
        near = following is not None and following - here < 1.6
        # The board from this hole to the next one on the line, or for a pitch if that is far off
        until = following - LEAD_HOLE_ZONE if near else here + LEAD_HOLE_ZONE + 1.0
        if part_at is not None:
            until = min(until, part_at)
        between = board & (s > here + LEAD_HOLE_ZONE - 1e-6) & (s < until + 1e-6)
        shown = float(shows[between].mean()) if between.sum() >= 3 else 0.0
        lies_across = near and (fill[j] >= LEAD_COVERS_HOLE or (fill[j] >= LEAD_BOTH_SIGNS and shown >= LEAD_BOTH_SIGNS))
        if shown >= LEAD_RUNS_ON or lies_across:
            continue
        break
    if last is None:
        return None
    return last, float(aside[last])


def _next_hole_in_line(holes, fill, body_end, direction):
    """The hole a lead reaches when following it led nowhere: the next open one straight
    out from the end of the body.

    A bright lead shows against a printed stripe or across a hole, but not against white
    plastic, such as the strip between a rail's stripe and its holes. There the trace
    fades, or wanders off along the stripe. A lead cut short still runs straight out of
    the body into a hole, crossing at most a hole or two that it hides on the way.
    Returns a Hole or None.
    """
    heading = np.asarray(direction, dtype=np.float32)
    offset = (holes.points - np.asarray(body_end, dtype=np.float32)) / P
    ahead, side = offset @ heading, offset @ np.array([-heading[1], heading[0]], dtype=np.float32)
    onward = np.nonzero((ahead > 0.5) & (ahead < LEAD_LOST_REACH) & (np.abs(side) < LEAD_LOST_ASIDE))[0]
    for j in onward[np.argsort(ahead[onward])]:
        if fill[j] <= LEAD_HOLE_OPEN:
            return holes.at(int(j), float(abs(side[j])))
    return None


def _past_covered_hole(holes, fill, hole, body_end):
    """The hole a lead goes into, when it was followed only as far as a hole it lies across.

    A lead shows up best where it hides a hole and hardly at all on the plastic between
    holes, so following it can stop one hole early. A hole it goes down into stays black;
    one that looks filled in is being crossed, and the lead's own hole is the next one on,
    provided that one is open.
    """
    i = holes.labels.index(hole.label)
    if fill[i] < LEAD_COVERS_HOLE:
        return hole
    heading = holes.points[i] - np.asarray(body_end, dtype=np.float32)
    reach = float(np.linalg.norm(heading))
    if reach < 0.5 * P:
        return hole
    heading /= reach
    offset = (holes.points - holes.points[i]) / P
    ahead, side = offset @ heading, offset @ np.array([-heading[1], heading[0]], dtype=np.float32)
    onward = np.nonzero((ahead > 0.7) & (ahead < 1.3) & (np.abs(side) < 0.5))[0]
    if len(onward) == 0:
        return hole
    j = int(onward[np.abs(side[onward]).argmin()])
    if fill[j] > LEAD_HOLE_OPEN:
        return hole
    return holes.at(j, 0.3)


def _banding(patch, body):
    """How much the lightness changes along the length of a stubby bar.

    A resistor's body carries dark colour bands across it; a short jumper wire is one
    colour from end to end. Measured down the middle of the bar, leaving out its ends:
    resistors come out at 65 to 110, wires at 6 to 27 (all layouts up to 8).
    """
    ys, xs = np.nonzero(body)
    points = np.stack([xs, ys], axis=1).astype(np.float32)
    centre = points.mean(axis=0)
    _, _, vt = np.linalg.svd(points - centre, full_matrices=False)
    along, across = (points - centre) @ vt[0], (points - centre) @ vt[1]
    light = cv2.cvtColor(patch, cv2.COLOR_BGR2LAB)[ys, xs, 0].astype(np.float32)
    core = np.abs(across) < 0.5 * np.percentile(np.abs(across), 90)
    lo, hi = np.percentile(along, [10, 90])
    edges = np.linspace(lo, hi, max(4, int((hi - lo) / 2.0)))
    slot = np.digitize(along, edges)
    levels = [float(np.median(light[(slot == i) & core])) for i in range(1, len(edges)) if ((slot == i) & core).sum() >= 3]
    if len(levels) < 4:
        return 0.0
    return float(np.percentile(levels, 90) - np.percentile(levels, 10))


def _body_colour(pixels):
    """Everyday name of a resistor body's own colour, which shows between its bands.

    The bands are dark and of any colour, so the typical pixel of the whole body is a mix of
    body and bands. With a white stand in the frame the kit's pale blue body photographs
    paler, and that mix fell either side of the line between grey and coloured (saturation
    36 to 51, the line being 45): it was named grey on two photos of four (layout 18), and
    a grey bar is not taken for a resistor. The lighter half of the body is the body
    itself. It is paler than the mix, so the line for it is lower.
    """
    pixels = pixels.reshape(-1, 3)
    light = cv2.cvtColor(pixels.reshape(-1, 1, 3), cv2.COLOR_BGR2LAB)[:, 0, 0]
    return color_name(pixels[light >= np.median(light)], pale=RESISTOR_PALE)


def _whole_on_stand(light, masks, box, inside):
    """All of a pale part lying on a white stand, given the piece of it that was traced.

    A thing counts on the stand when it is unlike the stand in colour, or black. A resistor's
    body is neither all over: the kit's is a pale blue 13 to 18 from the stand's own bluish
    white, where 16 is asked, and about 0.7 as light as the stand, where black starts at
    0.45. Only its bands and its ends were traced, as a ragged piece 2.6 to 3.6 mm long on
    five photos of nine (layout 17). But all of it is plainly darker than the stand. So the
    traced piece is grown over what touches it and is darker than `RESISTOR_ON_STAND` of the
    stand's lightness: 6.6 to 6.9 by 2.4 to 2.7 mm on all nine.
    Returns (mask, x, y), the mask being of a window whose corner is at (x, y).
    """
    x, y, bw, bh = box
    h, w = light.shape
    m = int(RESISTOR_STAND_REACH_MM * MM)
    x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(w, x + bw + m), min(h, y + bh + m)
    seed = np.zeros((y1 - y0, x1 - x0), bool)
    seed[y - y0:y - y0 + bh, x - x0:x - x0 + bw] = inside
    darker = (light[y0:y1, x0:x1] < RESISTOR_ON_STAND * float(masks["stand_white"][0])) & (masks["stand"][y0:y1, x0:x1] > 0)
    _, labels = cv2.connectedComponents((darker | seed).astype(np.uint8), connectivity=8)
    return np.isin(labels, np.unique(labels[seed])), x0, y0


def _resistor_pins(part, mask_pts, masks, holes, seated=True):
    """A resistor's leads run on from both ends of its body and drop into holes.

    `seated` says the legs were trimmed so that the resistor lies on the board. Its
    leads then run straight and are read off a fitted line; leads left long arch over
    the board and are followed step by step.
    """
    center = mask_pts.mean(axis=0)
    _, _, vt = np.linalg.svd(mask_pts - center, full_matrices=False)
    axis = vt[0]
    along = (mask_pts - center) @ axis
    for sign, extreme in ((-1.0, along.min()), (1.0, along.max())):
        direction = axis * sign
        body_end = center + axis * extreme
        if seated:
            start, heading, profile, length, _ = _fit_lead(masks, holes, body_end, direction)
            found = _lead_hole(holes, masks["hole_fill"], start, heading, profile)
            lead_end = start + heading * (length * P)
            pin = Pin(xy=tuple(np.round(lead_end, 1).tolist()), direction=tuple(heading.tolist()))
            if found is not None:
                # The line runs through the hole it was fitted to, so how far the hole is
                # from the line says little. How sure the pin is goes by how far the
                # hole lies from where the lead was last seen instead.
                index, off_line = found
                reached = float((holes.points[index] - start) @ heading) / P
                hole = holes.at(index, max(off_line, abs(reached - length) - LEAD_HOLE_ZONE - 0.1))
            else:
                hole = holes.nearest(lead_end)
            if found is not None or hole.distance <= 0.75:
                pin.hole, pin.target, pin.xy = hole, "breadboard", hole.xy
            part.pins.append(pin)
            continue
        lead_end = _trace_lead(masks, holes, body_end, direction)
        hole = holes.nearest(lead_end)
        beside_body = holes.nearest(body_end)
        if hole.distance > 0.45 and beside_body.distance <= 0.6:
            # A lead ends in a hole. A line that stops on bare plastic was the shadow of
            # the body's raised end; the lead itself drops into the hole right beside it.
            hole = beside_body
        elif hole.distance > 0.45:
            hole = _next_hole_in_line(holes, masks["hole_fill"], body_end, direction) or hole
        else:
            hole = _past_covered_hole(holes, masks["hole_fill"], hole, body_end)
        pin = Pin(xy=tuple(np.round(lead_end, 1).tolist()), direction=tuple(direction.tolist()))
        if hole.distance <= 0.75:
            pin.hole, pin.target, pin.xy = hole, "breadboard", hole.xy
        part.pins.append(pin)


def _colour_seams(scene_img, colored, dark, desk=None):
    """Where two differently coloured things touch, such as one wire crossing another.

    Only sizeable patches of one colour count, so the bands on a resistor do not cut its
    body apart. Hues between two colour ranges belong to neither, which keeps a wire
    whose colour sits near a boundary (dark green jumpers photograph teal) in one piece.

    A black wire is one more colour to cross (a motor's red and black leads lie against
    each other for half their length). Only black wires count, which are thin and long:
    the black connector on the end of a coloured wire belongs to that wire.
    """
    hsv = cv2.cvtColor(scene_img, cv2.COLOR_BGR2HSV)
    hue, sat = hsv[..., 0], hsv[..., 1]
    vivid = (colored > 0) & (sat > 70)
    ranges = [(hue < 9) | (hue >= 169),        # red
              (hue >= 12) & (hue < 19),        # orange
              (hue >= 22) & (hue < 33),        # yellow
              (hue >= 40) & (hue < 100),       # green
              (hue >= 108) & (hue < 128),      # blue
              (hue >= 133) & (hue < 160)]      # purple
    touching = np.zeros(colored.shape, np.uint8)
    close_by = [None] * len(ranges)
    patches = np.zeros(colored.shape, np.uint8)
    for n, in_range in enumerate(ranges):
        patch = (vivid & in_range).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(patch, connectivity=8)
        big = stats[:, cv2.CC_STAT_AREA] >= 6 * MM ** 2
        big[0] = False
        if not big.any():
            continue
        patches |= big[labels].astype(np.uint8)
        # Wide enough to take in the blended pixels along each wire's edge
        touching += cv2.dilate(big[labels].astype(np.uint8), np.ones((9, 9), np.uint8))
        if desk is not None:
            close_by[n] = cv2.dilate(big[labels].astype(np.uint8), np.ones((2 * SEAM_ON_DESK + 1, 2 * SEAM_ON_DESK + 1), np.uint8))

    # Black by its own colour: a dark blue wire is "dark" as well, and on the desk a black
    # wire is "coloured", being unlike the wood. Shrinking it first drops the dark fringe
    # that runs along the edge of any coloured wire.
    lab = cv2.cvtColor(cv2.GaussianBlur(scene_img, (0, 0), 0.04 * P), cv2.COLOR_BGR2LAB)
    chroma = cv2.magnitude(lab[..., 1].astype(np.float32) - 128, lab[..., 2].astype(np.float32) - 128)
    all_black = ((dark > 0) & (chroma < BLACK_CHROMA_MOST)).astype(np.uint8)
    black = cv2.erode(all_black, np.ones((5, 5), np.uint8))
    k = int(round(1.7 * MM)) | 1  # wider than a wire, narrower than a connector (see find_housings)
    wide = cv2.morphologyEx(black, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    thin = ((black > 0) & (wide == 0)).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(thin, connectivity=8)
    long = np.hypot(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]) >= BLACK_WIRE_MM * MM
    long[0] = False
    wire = cv2.dilate(long[labels].astype(np.uint8), np.ones((5, 5), np.uint8)) & all_black  # at its full width again

    def near(mask, reach):
        return cv2.dilate(mask, np.ones((2 * reach + 1, 2 * reach + 1), np.uint8)) > 0

    # A moat round the black wire wherever something coloured comes close. The black wire
    # itself is never cut: where it dips under a coloured one only a sliver of it shows,
    # which is left with the coloured wire, and the two pieces are joined up afterwards.
    moat = near(wire, 3) & (wire == 0) & near(patches, 8)
    # Where the two part, the blended pixels and shadow along each one's edge reach further
    # than the moat, and would lead round its end
    between = near(wire, 8) & near(patches, 8) & (wire == 0) & (patches == 0)
    seams = (touching >= 2) | moat | between
    if desk is not None:
        # Two loose jumpers lying against each other on the desk: the bare end of one rests
        # on the other, with nearly a millimetre of metal and shadow between the two colours.
        # Only colours that are well apart count at this reach. An orange wire shows red
        # in places and yellow in others, and with neighbouring colours counted it was cut
        # along its own length and lost (four older photos).
        for a in range(len(ranges)):
            for b in range(a + 2, len(ranges)):
                if (a, b) != (0, len(ranges) - 1) and close_by[a] is not None and close_by[b] is not None:
                    seams |= (close_by[a] > 0) & (close_by[b] > 0) & (desk > 0)
    return seams


def _hidden_between(covered, a, b):
    """Whether the straight line from a to b runs over `covered` nearly all the way."""
    h, w = covered.shape
    steps = max(2, int(np.linalg.norm(np.subtract(b, a)) / 2))
    points = np.linspace(a, b, steps)
    xs = np.clip(np.round(points[:, 0]).astype(int), 0, w - 1)
    ys = np.clip(np.round(points[:, 1]).astype(int), 0, h - 1)
    return float((covered[ys, xs] > 0).mean()) >= 0.9


def _join_broken_wires(parts, covered=None, under=None):
    """Rejoin a wire that was traced as two pieces.

    That happens where it crosses a wide object such as the USB cable, where another
    wire passes over it, or where it comes up over the edge of the board.

    `covered` marks the wide objects and the Arduino. Two cut ends with nothing but such
    an object between them may be further apart: as far as the object is wide.

    `under` marks everything lying on the desk. A wire that dips under another one lying
    along it stays hidden for some way (a motor's two leads, twisted together), so two
    cut ends with something on the desk all the way between them may be further apart too.
    """
    wires = [p for p in parts if p.kind == "wire"]
    changed = True
    while changed:
        changed = False
        for a in wires:
            for b in wires:
                # A short stub next to a housing often gets the wrong colour name
                stub = min(getattr(a, "length_mm", 99), getattr(b, "length_mm", 99)) < 15
                if a is b or (a.color != b.color and not stub):
                    continue
                for pa in a.pins:
                    for pb in b.pins:
                        if pa.hole is not None or pb.hole is not None or pa.socket or pb.socket:
                            continue
                        if "out of view" in (pa.target, pb.target):
                            continue
                        across = np.subtract(pb.xy, pa.xy)
                        gap = float(np.linalg.norm(across))
                        across = across / (gap + 1e-6)
                        # Each cut end has to point at the other. (Comparing the two
                        # directions with each other fails when the wire curves there.)
                        aim_a, aim_b = float(np.dot(pa.direction, across)), float(np.dot(pb.direction, -across))
                        if stub:
                            # The stub is mostly housing, which points wherever it lies. Only the
                            # long piece has to aim at the stub.
                            facing = aim_a if getattr(a, "length_mm", 99) > getattr(b, "length_mm", 99) else aim_b
                        else:
                            facing = min(aim_a, aim_b)
                        reach = 14 * MM if pa.target == pb.target == "object" else 6 * MM
                        if pa.target == pb.target == "object" and covered is not None \
                                and gap < JOIN_ACROSS_OBJECT_MM * MM and _hidden_between(covered, pa.xy, pb.xy):
                            # A USB plug is 12 mm wide, and a wire crosses it at an angle
                            reach = JOIN_ACROSS_OBJECT_MM * MM
                        elif under is not None and a.color == b.color and 6 * MM <= gap < JOIN_UNDER_WIRE_MM * MM \
                                and _hidden_between(under, pa.xy, pb.xy):
                            reach = JOIN_UNDER_WIRE_MM * MM
                        if gap < reach and facing > 0.5:
                            a.pins = [p for p in a.pins if p is not pa] + [p for p in b.pins if p is not pb]
                            if getattr(b, "length_mm", 0) > getattr(a, "length_mm", 0):
                                a.color, a.bgr = b.color, b.bgr
                            a.length_mm = getattr(a, "length_mm", 0) + getattr(b, "length_mm", 0)
                            a.on_board = a.on_board or b.on_board
                            a.notes = a.notes + [note for note in b.notes if note not in a.notes]
                            a.confidence = _confidence(a.pins)
                            a.extra_paths = getattr(a, "extra_paths", []) + [b.path]
                            wires.remove(b)
                            parts.remove(b)
                            changed = True
                            break
                    if changed:
                        break
                if changed:
                    break
            if changed:
                break
    return parts


def _unlike_own_colour(ab, bgr):
    """A measure of how unlike a wire's own colour a spot is: 0 the same, 1 as far off as grey.

    None for a wire with too little colour of its own to be told by it.
    """
    own = cv2.cvtColor(np.uint8([[bgr]]), cv2.COLOR_BGR2LAB)[0, 0, 1:].astype(np.float32)
    strength = float(np.hypot(own[0] - 128, own[1] - 128))
    if strength < OWN_COLOUR_LEAST:
        return None
    h, w = ab.shape[:2]

    def unlike(p):
        x, y = int(round(float(p[0]))), int(round(float(p[1])))
        if not (0 <= x < w and 0 <= y < h):
            return 9.0
        return float(np.hypot(ab[y, x, 0] - own[0], ab[y, x, 1] - own[1])) / strength

    return unlike


def _back_on_own_colour(ab, part, tip):
    """Where a wire's own colour stops, for a traced line whose last stretch strayed off the wire.

    In a photo that is a little out of focus, the print beside a socket runs into the wire's
    end and the traced line hooks aside along it (layout 17, fourth photo: the red wire in
    RESET ended half a spacing to one side, in the smeared "RESET" label, and was then read
    as 3V3 by the rule for connectors). The line is walked back to where it is on the wire
    again, and the wire is followed from there by its own colour.
    Returns (end, heading there), or None if the line's end is on the wire as it is.
    """
    unlike = _unlike_own_colour(ab, part.bgr)
    if unlike is None:
        return None
    tip = np.asarray(tip, dtype=np.float32)
    runs = [run for path in [part.path] + getattr(part, "extra_paths", []) for run in (path, path[::-1])]
    run = min(runs, key=lambda r: float(np.linalg.norm(r[0] - tip)))
    if float(np.linalg.norm(run[0] - tip)) > P:
        return None
    steady, back = max(2, int(STRAYED_STEADY * P)), int(P)
    for i in range(min(int(STRAYED_END * P), len(run) - steady - back)):
        if all(unlike(run[i + k]) < OWN_COLOUR_LIKE for k in range(0, steady, 2)):
            if i == 0:
                return None
            heading = (run[i] - run[i + back]).astype(np.float32)
            heading = heading / (np.linalg.norm(heading) + 1e-6)
            start = np.asarray(run[i], dtype=np.float32)
            return _follow_own_colour(ab, start, heading, part.bgr) or (start, heading)
    return None


def _follow_own_colour(ab, start, heading, bgr, most=40.0):
    """Carry a wire's trace on by its own colour. Returns (end, heading there) or None.

    On the Arduino only vivid colours are traced, because the board itself is black, white
    and silver and reflects a little of everything. A dull wire (the dark green one, in
    afternoon light) falls under that bar and its trace stops at the Arduino's edge, short
    of its socket. No lower bar works for the whole board: on every photo checked, patches
    of tens of square millimetres are as faintly coloured as that wire. But the wire's own
    colour, measured along the stretch that was traced, is known, and nothing else on the
    board has it. `ab` holds the two colour channels of the scene in Lab.
    """
    unlike = _unlike_own_colour(ab, bgr)
    if unlike is None:
        return None  # grey or black: no colour to follow
    step = 0.1 * P
    point = np.asarray(start, dtype=np.float32).copy()
    heading = np.asarray(heading, dtype=np.float32)
    heading = heading / (np.linalg.norm(heading) + 1e-6)
    reached, reached_heading, off = None, heading, 0.0
    for _ in range(int(most / 0.1)):
        best, best_way = None, heading
        for degrees in OWN_COLOUR_TURNS:
            c, s = np.cos(np.deg2rad(degrees)), np.sin(np.deg2rad(degrees))
            way = np.array([c * heading[0] - s * heading[1], s * heading[0] + c * heading[1]], dtype=np.float32)
            # Judged a little way ahead, and straight on unless a turn is clearly better
            score = float(np.mean([unlike(point + way * step * k) for k in (1, 2, 3)])) + 0.001 * abs(degrees)
            if best is None or score < best:
                best, best_way = score, way
        if best < OWN_COLOUR_LIKE:
            heading = heading + best_way
            heading = heading / (np.linalg.norm(heading) + 1e-6)
            point = point + heading * step
            reached, reached_heading, off = point.copy(), heading.copy(), 0.0
        else:
            point = point + heading * step
            off += 0.1
            if off > OWN_COLOUR_GAP:
                break
    return None if reached is None else (reached, reached_heading)


def _arduino_pins(parts, uno, scene_img, masks, camera):
    """Name the Arduino socket for every wire end that stops at the Arduino."""
    ab = None
    reach = int(10 * MM) | 1
    near_uno = cv2.dilate(uno.outline(scene_img.shape, margin_mm=3.0), np.ones((reach, reach), np.uint8))
    at_uno = uno.outline(scene_img.shape, margin_mm=UNO_PLUGGED_WITHIN_MM)
    h, w = near_uno.shape
    ends = []
    for part in parts:
        if part.kind != "wire":
            continue
        for pin in part.pins:
            x, y = int(np.clip(pin.xy[0], 0, w - 1)), int(np.clip(pin.xy[1], 0, h - 1))
            # "free" too: where two wires meet at neighbouring sockets, the cut between
            # their colours can leave an end just short of the Arduino's outline
            if pin.target not in ("object", "free") or not near_uno[y, x]:
                continue
            # A connector's top shows well outside the outline, and a wire that goes on
            # to the breadboard is taken to be plugged in here. A wire with no end in
            # the breadboard may just be lying beside the Arduino (layout 13: a jumper
            # 5 mm from the header was read as plugged into SCL), so it has to stop on it.
            tx, ty = int(np.clip(pin.tip[0], 0, w - 1)), int(np.clip(pin.tip[1], 0, h - 1))
            if not any(q.hole is not None for q in part.pins) and not at_uno[ty, tx]:
                continue
            # Jumper wires are the same at both ends. One with a connector on the
            # breadboard has one here too, and is followed across the Arduino to where its
            # insulation stops, which is the top of that connector. One whose sheath runs
            # bare into its breadboard hole does the same here, and stops at the socket.
            other = [q for q in part.pins if q is not pin and q.hole is not None]
            bare = bool(other) and not any(q.housed for q in other)
            if bare:
                end = np.asarray(pin.tip, dtype=np.float32)
                heading = np.asarray(pin.direction, dtype=np.float32)
                if not arduino.reaches_socket(uno, end, heading):
                    # Stopped short of every socket: the wire may be too dull to trace on
                    # the Arduino. Only for an end that reaches no socket as it is.
                    if ab is None:
                        blurred = cv2.GaussianBlur(scene_img, (0, 0), 0.04 * P)
                        ab = cv2.cvtColor(blurred, cv2.COLOR_BGR2LAB)[..., 1:].astype(np.float32)
                    further = _follow_own_colour(ab, end, heading, part.bgr)
                    if further is None or not arduino.reaches_socket(uno, further[0], further[1]):
                        # Or the traced line strayed off the wire just before its end
                        further = _back_on_own_colour(ab, part, end)
                    if further is not None and arduino.reaches_socket(uno, further[0], further[1]):
                        end, heading = further
            else:
                end, heading = np.asarray(pin.xy, dtype=np.float32), None
            found = arduino.socket_for_wire(uno, end, masks["dark"], camera, bare_heading=heading, around=masks.get("uno_holder"))
            if found is not None:
                ends.append((found[2], part, pin, end, heading))

    # Surest first, because a socket holds only one wire
    taken = set()
    for _, part, pin, end, heading in sorted(ends, key=lambda item: -item[0]):
        found = arduino.socket_for_wire(uno, end, masks["dark"], camera, taken, bare_heading=heading, around=masks.get("uno_holder"))
        if found is None:
            continue
        name, socket_xy, certainty, runner_up = found
        taken.add(name)
        pin.target, pin.socket, pin.certainty = "arduino", name, certainty
        pin.xy = tuple(np.round(socket_xy, 1).tolist())
        if runner_up:
            part.notes.append(f"Arduino {name} could also be {runner_up}")
        part.confidence = _confidence(part.pins)


def _lead_chroma(wire):
    """How much colour a wire has (Lab chroma of its typical pixel): about 5 for black, 40 and up for red."""
    lab = cv2.cvtColor(np.asarray(wire.bgr, np.uint8).reshape(1, 1, 3), cv2.COLOR_BGR2LAB)[0, 0].astype(np.float32)
    return float(np.hypot(lab[1] - 128, lab[2] - 128))


def _two_parts(blob, chroma):
    """Take a wide object apart where a strongly coloured thing lies against one that is not.

    A propeller on a motor's shaft touches the motor's can, and the two come out of
    wide_objects as one outline. Returns the masks of the parts, or the object alone when
    it is all of a kind. Each part has to be sizeable by itself: a red lead across a motor
    or the label on a box is no second thing.
    """
    k = int(3 * MM) | 1
    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    strong = cv2.morphologyEx(((blob > 0) & (chroma > THING_STRONG)).astype(np.uint8), cv2.MORPH_OPEN, disc)
    rest = cv2.morphologyEx(((blob > 0) & (strong == 0)).astype(np.uint8), cv2.MORPH_OPEN, disc)
    found = []
    for mask in (strong, rest):
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        found.append([(labels == j).astype(np.uint8) for j in range(1, count)
                      if stats[j, cv2.CC_STAT_AREA] >= THING_PART_MM2 * MM ** 2])
    if not found[0] or not found[1]:
        return [blob]
    return found[0] + found[1]


def _desk_around(sheath, blob, x, y, band_mm):
    """Share of the band of desk round a thing that something lies on.

    `blob` is the thing's mask in its box at (x, y). An LED lying loose has clear desk all
    round it (its bare legs do not show); a wide spot where two wires touch has the wires
    leading off it.
    """
    h, w = sheath.shape
    bh, bw = blob.shape
    k = int(2 * band_mm * MM) | 1
    m = k // 2 + 1
    x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(w, x + bw + m), min(h, y + bh + m)
    body = np.zeros((y1 - y0, x1 - x0), np.uint8)
    body[y - y0:y - y0 + bh, x - x0:x - x0 + bw] = blob
    band = (cv2.dilate(body, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))) > 0) & (body == 0)
    return float((sheath[y0:y1, x0:x1] > 0)[band].mean()) if band.any() else 1.0


def _desk_things(scene_img, objects, sheath, parts, stand_black=None):
    """Name the wide objects on the desk that can be told by their look.

    A small DC motor, the propeller that goes on it, and a potentiometer or an LED lying
    loose. Returns the new parts. A motor's leads are taken out of `parts`: they are the
    motor's pins, and what matters is where their far ends go and which is which. The red
    lead is the positive one and the black lead the negative one (Jason, 2026-12-05: a
    motor's leads are always red and black). A propeller that touches a motor is on it.

    `stand_black` is the mask of the black things on a stand, where the board is on one.
    One of them that is a plain filled rectangle is a hole in the stand, not a part.
    """
    things = []
    h, w = objects.shape
    lab = cv2.cvtColor(cv2.GaussianBlur(scene_img, (0, 0), 0.04 * P), cv2.COLOR_BGR2LAB)
    colour = cv2.magnitude(lab[..., 1].astype(np.float32) - 128, lab[..., 2].astype(np.float32) - 128)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(objects, connectivity=8)
    grown = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(3 * MM) | 1, int(3 * MM) | 1))
    pieces = []
    for i in range(1, count):
        ox, oy, ow, oh, area = stats[i]
        if area / MM ** 2 < LED_LYING_AREA_MM2[0]:
            continue
        whole = (labels[oy:oy + oh, ox:ox + ow] == i).astype(np.uint8)
        apart = _two_parts(whole, colour[oy:oy + oh, ox:ox + ow]) if area / MM ** 2 >= 2 * THING_PART_MM2 else [whole]
        for piece in apart:
            px, py, pw, ph = cv2.boundingRect(piece)
            pieces.append((ox + px, oy + py, pw, ph, piece[py:py + ph, px:px + pw], i))

    with_fan = set()    # the objects with a large strongly coloured part: a propeller, or what may be one
    with_motor = set()  # the objects a motor was found in
    beside_motor = []   # (object, part) for strongly coloured parts that are a propeller only beside a motor
    for x, y, bw, bh, blob, whole_object in pieces:
        area_mm2 = float(blob.sum()) / MM ** 2
        core = cv2.erode(blob, grown) > 0  # the thing itself: its outline was grown by 1.5 mm
        if not core.any():
            continue
        local = max(cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
        (_, _), (rw, rh), _ = cv2.minAreaRect(local)
        long_mm, short_mm = max(rw, rh) / MM, min(rw, rh) / MM
        solid = cv2.contourArea(local) / max(1.0, cv2.contourArea(cv2.convexHull(local)))
        pixels = lab[y:y + bh, x:x + bw][core].astype(np.float32)
        light = pixels[:, 0]
        chroma = np.hypot(pixels[:, 1] - 128, pixels[:, 2] - 128)
        grey, vivid, dark = float((chroma < MOTOR_GREY_CHROMA).mean()), float((chroma > 35).mean()), float((light < 70).mean())
        outline = (local.reshape(-1, 2) + np.array([x, y])).astype(np.float32)
        box = (int(x), int(y), int(bw), int(bh))
        # With a propeller on its shaft a motor shows less of its can: the hub covers one end
        motor_area, motor_long = MOTOR_UNDER_FAN if whole_object in with_fan else (MOTOR_AREA_MM2[0], MOTOR_SIDES_MM[0][0])

        if area_mm2 < POT_LYING_AREA_MM2[0]:
            name = color_name(scene_img[y:y + bh, x:x + bw][core])
            if LED_LYING_AREA_MM2[0] <= area_mm2 <= LED_LYING_AREA_MM2[1] \
                    and LED_LYING_SIDES_MM[0][0] <= long_mm <= LED_LYING_SIDES_MM[0][1] \
                    and LED_LYING_SIDES_MM[1][0] <= short_mm <= LED_LYING_SIDES_MM[1][1] \
                    and solid > LED_LYING_SOLID and float(np.median(chroma)) >= LED_LYING_CHROMA \
                    and name not in ("black", "gray", "white") \
                    and _desk_around(sheath, blob, x, y, LED_LYING_CLEAR_MM) <= LED_LYING_ALONE:
                part = Part(kind="led", color=name, box=box, on_board=False, confidence=0.5,
                            notes=["lying loose on the desk"])
                part.outline = outline
                things.append(part)
        elif vivid > FAN_VIVID and area_mm2 >= FAN_ON_MOTOR_MM2:
            # A propeller's blades leave deep gaps between them in its convex outline
            dents = 0
            hull = cv2.convexHull(local, returnPoints=False)
            if len(hull) > 3:
                try:
                    defects = cv2.convexityDefects(local, hull)
                    if defects is not None:
                        dents = int((defects.reshape(-1, 4)[:, 3] / 256.0 > FAN_DENT_MM * MM).sum())
                except cv2.error:
                    pass
            part = Part(kind="fan", color=color_name(scene_img[y:y + bh, x:x + bw][core]), box=box, on_board=False,
                        confidence=0.6)
            part.outline = outline
            if dents >= 2 and area_mm2 >= FAN_AREA_MM2:
                things.append(part)
            else:
                # On a motor's shaft a propeller is seen from any side: two blades, or one,
                # and no gaps to count. It is one all the same if the rest of this object
                # turns out to be a motor.
                beside_motor.append((whole_object, part))
            with_fan.add(whole_object)
        elif dark > POT_LYING_DARK and POT_LYING_AREA_MM2[0] <= area_mm2 <= POT_LYING_AREA_MM2[1] \
                and long_mm <= POT_LYING_SIDES_MM[0] and short_mm >= POT_LYING_SIDES_MM[1]:
            # The hole a stand's power cables come up through is as big and as black. A
            # potentiometer's body and shaft leave a third of the rectangle round it empty.
            if stand_black is not None and cv2.contourArea(local) > STAND_HOLE_FILLS * rw * rh \
                    and float((stand_black[y:y + bh, x:x + bw][core] > 0).mean()) > 0.5:
                continue
            part = Part(kind="potentiometer", color="black", box=box, on_board=False, confidence=0.5,
                        notes=["lying loose on the desk"])
            part.outline = outline
            things.append(part)
        elif grey > MOTOR_GREY and float(np.median(light)) > MOTOR_LIGHT and solid > MOTOR_SOLID \
                and motor_area <= area_mm2 <= MOTOR_AREA_MM2[1] \
                and motor_long <= long_mm <= MOTOR_SIDES_MM[0][1] \
                and MOTOR_SIDES_MM[1][0] <= short_mm <= MOTOR_SIDES_MM[1][1]:
            part = Part(kind="motor", color="silver", box=box, on_board=False)
            part.outline = outline
            part.extra_paths = []
            # Its leads: a wire that stops at the motor, or one that stops near it against
            # something that runs on to the motor. One lead often dips under the other on
            # the way in, and is then lost a centimetre or two short.
            m = int(MOTOR_LEAD_NEAR_MM * MM)
            wx0, wy0, wx1, wy1 = max(0, x - m), max(0, y - m), min(w, x + bw + m), min(h, y + bh + m)
            body = np.zeros((wy1 - wy0, wx1 - wx0), np.uint8)
            body[y - wy0:y - wy0 + bh, x - wx0:x - wx0 + bw] = blob
            k = int(2 * MOTOR_LEAD_AT_MM * MM) | 1
            at_motor = cv2.dilate(body, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
            _, joined = cv2.connectedComponents(((sheath[wy0:wy1, wx0:wx1] > 0) | (at_motor > 0)).astype(np.uint8), connectivity=8)
            inside_y, inside_x = np.nonzero(body)
            runs_on = cv2.dilate((joined == joined[inside_y[0], inside_x[0]]).astype(np.uint8),
                                 np.ones((int(3 * MM) | 1, int(3 * MM) | 1), np.uint8))
            leads = []
            for wire in parts:
                if wire.kind != "wire" or len(wire.pins) != 2:
                    continue
                here = []
                for pin in wire.pins:
                    tx, ty = int(round(pin.tip[0])) - wx0, int(round(pin.tip[1])) - wy0
                    inside = 0 <= tx < wx1 - wx0 and 0 <= ty < wy1 - wy0
                    loose_end = pin.hole is None and pin.socket is None
                    here.append(0 if not (inside and loose_end) else 2 if at_motor[ty, tx] else 1 if runs_on[ty, tx] else 0)
                if max(here) == 1 and wire.color not in ("red", "black"):
                    continue  # away from the motor only its own leads count, and those are red and black
                if max(here) and min(here) == 0:
                    leads.append((max(here), wire, wire.pins[int(np.argmin(here))]))
            leads.sort(key=lambda lead: -lead[0])
            leads = [(wire, far, _lead_chroma(wire)) for _, wire, far in leads[:2]]  # a DC motor has two
            # Black is the one with no colour. Of two leads the less coloured is the black
            # one, whatever names the colours were given; one lead alone goes by its own.
            leads.sort(key=lambda lead: -lead[2])
            for n, (wire, far, chroma) in enumerate(leads):
                black = n == 1 if len(leads) == 2 else chroma < BLACK_CHROMA_MOST
                far.role, far.lead = ("negative", "black") if black else ("positive", "red")
                if far.end_on and far.hole is not None:
                    # A motor's leads are thin and limp. They do not lever the connector
                    # over the way a stiff jumper does, so one seen end-on stands on its
                    # pin, in the hole it hides, whatever its shape points at.
                    was = far.hole.label
                    far.hole, far.xy = far.end_on[0], far.end_on[0].xy
                    doubt = far.end_on[1].label if len(far.end_on) > 1 else was if was != far.hole.label else None
                    wire.notes = [note for note in wire.notes if not note.startswith(was + " could also be")]
                    if doubt:
                        wire.notes.append(f"{far.hole.label} could also be {doubt}")
                part.pins.append(far)
                part.extra_paths += [wire.path] + getattr(wire, "extra_paths", [])
                part.notes += wire.notes
                parts[:] = [p for p in parts if p is not wire]
            sure = len(leads) != 2 or (leads[0][2] - leads[1][2] >= MOTOR_LEADS_UNLIKE and leads[1][2] < BLACK_CHROMA_MOST)
            if not sure:
                part.notes.append("could not tell the red lead from the black one by colour; positive and negative may be swapped")
            part.confidence = min([0.6 if sure else 0.3] + [_confidence([pin]) for pin in part.pins])
            if len(part.pins) < 2:
                part.notes.append(f"{len(part.pins)} of its 2 leads found")
            things.append(part)
            with_motor.add(whole_object)

    things += [part for whole_object, part in beside_motor if whole_object in with_motor]
    # A propeller against a motor is on its shaft
    reach = FAN_ON_MOTOR_MM * MM
    for fan in [t for t in things if t.kind == "fan"]:
        for motor in [t for t in things if t.kind == "motor"]:
            fx, fy, fw, fh = fan.box
            mx, my, mw, mh = motor.box
            if fx - reach > mx + mw or mx - reach > fx + fw or fy - reach > my + mh or my - reach > fy + fh:
                continue
            a, b = fan.outline[::4], motor.outline[::4]
            gap = float(np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(axis=2)).min())
            if gap <= reach:
                fan.attached_to = motor
                fan.notes.append("on the motor's shaft")
                break
    return things


def _desk_buttons(scene_img, valid, keep_out, stand=None):
    """Push buttons (6 mm tactile switches) lying face up on the desk.

    A button's top is a small bright square of metal, about the desk's own colour but far
    lighter, so nothing else in the scanner marks it. It is looked for by itself: a square
    patch much lighter than the desk round it, with the dark plunger in its middle.
    `keep_out` marks the breadboard, the Arduino and the wide objects, which have white of
    their own. Returns the buttons as parts with no pins.

    `stand` is the white stand the bench is on, if there is one (see _stand). On it the top is
    only a little lighter than what it lies on, and as light as the photo goes, so "far
    lighter" cannot hold: at that bar the square came out as a broken ring and was dropped
    on seven photos of eight (layout 17). There it is judged against the bare stand round
    it, leaving out the parts and shadows on it and the desk beside it, with a lower bar.
    """
    h, w = valid.shape
    light = cv2.cvtColor(cv2.GaussianBlur(scene_img, (0, 0), 0.04 * P), cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
    desk = ((valid > 0) & (keep_out == 0)).astype(np.float32)
    k = int(BUTTON_DESK_MM * MM) | 1
    around = cv2.blur(light * desk, (k, k)) / np.maximum(cv2.blur(desk, (k, k)), 1e-3)  # the desk's lightness thereabouts
    white = (light - around >= BUTTON_LIGHTER) & (desk > 0)
    if stand is not None:
        top, stand_white = stand
        bare = ((top > 0) & (desk > 0) & (light > BUTTON_STAND_BARE * float(stand_white[0]))).astype(np.float32)
        known = cv2.blur(bare, (k, k))
        stand_light = cv2.blur(light * bare, (k, k)) / np.maximum(known, 1e-3)
        on_stand = (top > 0) & (known > BUTTON_STAND_KNOWN)
        white = np.where(on_stand, (light - stand_light >= BUTTON_LIGHTER_ON_STAND) & (desk > 0), white)
    white = white.astype(np.uint8)
    k = int(BUTTON_SPECK_MM * MM) | 1
    white = cv2.morphologyEx(white, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    # The four dark rivets at the corners cut the bright top into its four sides: join them up
    k = int(BUTTON_RIVET_MM * MM) | 1
    white = cv2.morphologyEx(white, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    buttons = []
    for outline in cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        (cx, cy), (rw, rh), _ = rect = cv2.minAreaRect(outline)
        long_mm, short_mm = max(rw, rh) / MM, min(rw, rh) / MM
        if not (BUTTON_SIDES_MM[0] <= short_mm and long_mm <= BUTTON_SIDES_MM[1] and long_mm <= BUTTON_SQUARE * short_mm):
            continue
        if cv2.contourArea(outline) < BUTTON_FILLS * rw * rh:
            continue
        # The plunger: a dark round spot in the middle of the square
        r = int(BUTTON_PLUNGER_MM / 2 * MM)
        x0, y0 = int(round(cx)) - r, int(round(cy)) - r
        if x0 < 0 or y0 < 0 or x0 + 2 * r + 1 > w or y0 + 2 * r + 1 > h:
            continue
        spot = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)) > 0
        middle = float(np.median(light[y0:y0 + 2 * r + 1, x0:x0 + 2 * r + 1][spot]))
        if float(around[int(round(cy)), int(round(cx))]) - middle < BUTTON_PLUNGER_DARKER:
            continue
        part = Part(kind="button", color="silver", box=cv2.boundingRect(outline), on_board=False, confidence=0.5,
                    notes=["lying loose on the desk"])
        part.outline = cv2.boxPoints(((cx, cy), (rw + 2 * MM, rh + 2 * MM), rect[2])).astype(np.float32)
        buttons.append(part)
    return buttons


def find_parts(scene_img, valid, grid, holes, camera, uno=None, led_leg_mm=None):
    masks = segment(scene_img, valid, grid, camera)
    masks["hole_fill"] = hole_fill(scene_img, holes)
    # On the stand its own status LEDs, button and wiring are always there, and are no part
    # of what was built (see stand.py)
    fixtures = stand.Fixtures(holes, scene_img.shape) if masks["stand"] is not None else None
    if fixtures is not None:
        fixtures.clear_status(masks)
    h, w = scene_img.shape[:2]
    fx0, fy0, fx1, fy1 = face(grid, scene_img.shape)

    parts, led_area = find_leds(scene_img, masks, grid, holes, camera, led_leg_mm)
    # The same setting says whether resistors were trimmed to lie on the board
    seated = (LED_LEG_HEIGHT_MM if led_leg_mm is None else led_leg_mm) <= LED_SEATED_MM

    # An LED's dome, its dark side and its rim all stay out of the tracing, so a wire that
    # runs up to an LED stops there instead of carrying on round it
    fg = (masks["colored"] | masks["dark"] | masks["thin"]) & ~led_area
    k = int(round(0.25 * P)) | 1
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))) & ~led_area
    reach = int(round(LED_TOUCH_MM * MM)) | 1
    at_led = cv2.dilate(led_area, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach)))

    housings = find_housings(masks)
    # Black that is neither a coloured wire nor an LED: on the board, that is a connector
    k = int(round(1.5 * MM)) | 1
    black = masks["dark"] & ~masks["colored"] & ~cv2.dilate(led_area, np.ones((k, k), np.uint8))
    # A potentiometer's body is black too, but it is no connector and no cable
    pots, pot_area = find_potentiometers(scene_img, masks, grid, holes, camera)
    fg &= ~pot_area
    black &= ~pot_area
    # Like an LED, a potentiometer stands tall and leans over the holes beside it, and the
    # margin kept clear round its body takes the last stretch of a wire plugged in there
    at_tall_part = at_led | cv2.dilate(pot_area, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach)))
    tall_parts = led_area | pot_area
    sheath = masks["colored"] | masks["dark"]

    # Wide items on the desk (the Arduino, the USB cable) would swallow the wires that
    # touch them, so cut them out; a wire then simply ends at the item's edge.
    desk_fg = fg.copy()
    desk_fg[fy0:fy1, fx0:fx1] = 0
    objects = wide_objects(desk_fg)
    objects[fy0:fy1, fx0:fx1] = 0
    # A stand's clamps are wide objects where they lie over the board as well
    objects |= masks["fittings"]

    uno_zone = np.zeros((h, w), np.uint8)
    on_stand = masks["stand"] is not None
    if uno is not None or on_stand:
        lab = cv2.cvtColor(scene_img, cv2.COLOR_BGR2LAB)
        chroma = cv2.magnitude(lab[..., 1].astype(np.float32) - 128, lab[..., 2].astype(np.float32) - 128)
        vivid = chroma > 30
    if uno is not None:
        # The Arduino gets its own rule, so that a wire running across it stays in one
        # piece. The board is black, white and silver, so on it and right at its edge only
        # vivid colours can be wires. A little further out everything is kept: nothing of
        # the Arduino reaches that far except the housings of wires plugged into it.
        # A coloured circuit board (the blue UNO R4) is vivid in places itself. There,
        # anything in the board's own hue is the board.
        own_hue = arduino.board_hue(uno, lab)
        if own_hue is not None:
            hue = np.degrees(np.arctan2(lab[..., 2].astype(np.float32) - 128, lab[..., 1].astype(np.float32) - 128))
            like_board = np.abs((hue - own_hue + 180) % 360 - 180) < arduino.BOARD_HUE_BAND
            vivid = vivid & ~(like_board & (uno.outline(scene_img.shape, margin_mm=UNO_EDGE_MM) > 0))
        on_uno = uno.outline(scene_img.shape, margin_mm=UNO_VIVID_ONLY_MM) > 0
        uno_zone = uno.outline(scene_img.shape, margin_mm=6.0)
        # The USB and power sockets stick out past one edge of the board. Their silver
        # and black bodies are the Arduino too, so the same rule holds beside that edge.
        sockets_side = uno.usb_side(scene_img.shape, UNO_SOCKETS_OVERHANG_MM)
        on_uno |= sockets_side > 0
        uno_zone |= sockets_side
        # An Arduino mounted in a black cradle shows the cradle's rim all round it. The rim
        # is the Arduino's too: no wire, and no connector's housing to follow to a socket.
        masks["uno_holder"] = arduino.holder(uno, masks["dark"])
        if masks["uno_holder"] is not None:
            on_uno |= masks["uno_holder"] > 0
            k = int(2 * MM) | 1
            uno_zone |= cv2.dilate(masks["uno_holder"], np.ones((k, k), np.uint8))
        uno_zone[fy0:fy1, fx0:fx1] = 0
        # The breadboard keeps its own rules, but only as far as its real edge. The area
        # treated as "board" reaches a millimetre past that, and an Arduino lying against
        # the board shows there as a dark line that joins onto any wire crossing it.
        by0 = int(max(fy0, grid.rail_y[0] - BOARD_EDGE_PAST_RAIL * P))
        by1 = int(min(fy1, grid.rail_y[-1] + BOARD_EDGE_PAST_RAIL * P))
        on_uno[by0:by1, fx0:fx1] = False
        fg[on_uno & ~vivid] = 0
        objects[uno_zone > 0] = 0

    # A stand has black things in it and on it that wires run across: the hole its power
    # cables come up through, a part lying on it. Each is a wide object over its whole
    # extent, right up to the Arduino, so that a wire cut by it ends cleanly at its edge.
    # But black is black all over: a vivid colour seen across it is a wire lying over it,
    # and stays in one piece.
    over_black = black_things = None
    if on_stand and masks["stand_black"].any():
        count, labels = cv2.connectedComponents(masks["stand_black"], connectivity=8)
        arduinos = None
        if uno is not None:
            arduinos = uno.outline(scene_img.shape, margin_mm=UNO_EDGE_MM)
            if masks["uno_holder"] is not None:
                arduinos = arduinos | masks["uno_holder"]
        mine = []
        for i in range(1, count):
            piece = labels == i
            if arduinos is not None and (arduinos[piece] > 0).any():
                continue  # the Arduino in its cradle, which has its own rules
            if float(np.median(chroma[piece][::13])) < STAND_BLACK_CHROMA:
                mine.append(i)
        if mine:
            grow = 2 * int(round(STAND_FITTING_EDGE_MM * MM)) + 1
            black_things = cv2.dilate(np.isin(labels, mine).astype(np.uint8) * 255,
                                      cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow, grow)))
            objects |= black_things
            over_black = (black_things > 0) & vivid & (masks["colored"] > 0)

    fg[objects > 0] = 0
    if over_black is not None:
        fg[over_black] = 255
    # Two wires of different colours that cross would trace as one tangled shape
    off_board = np.ones((h, w), np.uint8)
    off_board[fy0:fy1, fx0:fx1] = 0
    off_board[uno_zone > 0] = 0
    fg[_colour_seams(scene_img, masks["colored"], masks["dark"], off_board)] = 0
    reach = int(3 * MM) | 1
    near_object = cv2.dilate(objects, np.ones((reach, reach), np.uint8)) | uno_zone
    from_object = cv2.distanceTransform((objects == 0).astype(np.uint8), cv2.DIST_L2, 3)
    uno_edge = uno.outline(scene_img.shape, margin_mm=UNO_EDGE_MM) if uno is not None else np.zeros((h, w), np.uint8)
    edge = cv2.erode(valid, np.ones((int(4 * MM) | 1, int(4 * MM) | 1), np.uint8)) == 0

    led_centres = [(led.box[0] + led.box[2] / 2, led.box[1] + led.box[3] / 2) for led in parts]
    stand_light = None  # the scene's lightness, smoothed: made when a part on the stand is first measured
    masks["traced"] = fg  # the exact shapes that are followed below, for looking at when a trace goes wrong
    count, labels, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    for i in range(1, count):
        x, y, bw, bh, area = stats[i]
        area_mm2 = area / MM ** 2
        if area_mm2 < 3.0:
            continue
        inside = labels[y:y + bh, x:x + bw] == i
        mask = cv2.copyMakeBorder(inside.astype(np.uint8), 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=0)
        origin = np.array([x - 2, y - 2], dtype=np.float32)
        local_path = longest_path(mask)
        if len(local_path) < 2:
            continue
        length_mm = _path_length(local_path) / MM
        if length_mm < 4:
            continue
        dist = cv2.distanceTransform(mask, cv2.DIST_L2, 3)
        widths = 2 * dist[local_path[:, 1].astype(int), local_path[:, 0].astype(int)] / MM
        mean_width = area_mm2 / length_mm

        path = local_path + origin
        center = path[len(path) // 2]
        on_board = bool(fx0 <= center[0] < fx1 and fy0 <= center[1] < fy1)
        thin = local_path[widths <= np.percentile(widths, 60)] + origin
        thin_pixels = scene_img[thin[:, 1].astype(int), thin[:, 0].astype(int)]
        color = color_name(thin_pixels)
        local_colored = masks["colored"][y:y + bh, x:x + bw] > 0
        local_solid = (local_colored | (masks["dark"][y:y + bh, x:x + bw] > 0)
                       | (masks["on_holes"][y:y + bh, x:x + bw] > 0))
        dull = False
        if float(local_solid[inside].mean()) < 0.3:
            # A shadow: darker than the board, but neither coloured nor black. So is a dull
            # wire in a bright photo (the kit's dark green jumper). A shadow has the board's
            # own colour; the wire's is steadily a little off it, and it is as long and as
            # thin as a wire. It is kept for now, and believed if both its ends find holes.
            if not (on_board and length_mm >= DULL_WIRE_MM and DULL_WIRE_WIDTH_MM[0] <= mean_width <= DULL_WIRE_WIDTH_MM[1]):
                continue
            ab = cv2.cvtColor(cv2.GaussianBlur(scene_img[y:y + bh, x:x + bw], (0, 0), 0.04 * P), cv2.COLOR_BGR2LAB)[..., 1:].astype(np.float32)
            off_board = np.hypot(ab[..., 0][inside] - masks["face_plastic"][0], ab[..., 1][inside] - masks["face_plastic"][1])
            if float(np.median(off_board)) < DULL_WIRE_COLOUR:
                continue
            dull = True
        # The rim of an LED catches the light, and what is left of it beside the dome traces
        # as a wire curled round the LED. A real wire leaves the LED's footprint.
        if any(np.hypot(path[:, 0] - cx, path[:, 1] - cy).max() < LED_FOOTPRINT for cx, cy in led_centres):
            continue

        part = Part(kind="wire", color=color, path=path, box=(int(x), int(y), int(bw), int(bh)), on_board=on_board)
        part.bgr = np.median(thin_pixels.reshape(-1, 3), axis=0).astype(np.uint8)

        # A resistor body: a short, stubby, coloured bar somewhere over the board. It may
        # lie on the holes or stand off the board on arched leads, so it can be anywhere
        # between the first and last hole. (The printed + and - marks at the rail ends
        # are the same size, but sit beyond the ends of the rails.)
        # Opening with a disc wider than a wire leaves only the body, without its leads.
        k = int(round(1.4 * MM)) | 1
        thick = cv2.morphologyEx(inside.astype(np.uint8), cv2.MORPH_OPEN,
                                 cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))) > 0
        body_long = body_short = 0.0
        among_holes = False
        if thick.any() and length_mm < 45:
            (bcx, bcy), (rw, rh), _ = cv2.minAreaRect(cv2.findNonZero(thick.astype(np.uint8)))
            body_long, body_short = max(rw, rh) / MM, min(rw, rh) / MM
            bcx, bcy = bcx + x, bcy + y
            among_holes = (grid.rail_x[0] - 0.3 * P <= bcx <= grid.rail_x[-1] + 0.3 * P
                           and grid.rail_y[0] - 0.3 * P <= bcy <= grid.rail_y[-1] + 0.3 * P)
        if among_holes and 4.5 <= body_long <= 11 \
                and 1.4 <= body_short <= 3.6 and float(local_colored[thick].mean()) > 0.3 \
                and _banding(scene_img[y:y + bh, x:x + bw], thick) >= RESISTOR_BANDING:
            part.kind = "resistor"
            ys, xs = np.nonzero(thick)
            _resistor_pins(part, np.stack([xs + x, ys + y], axis=1).astype(np.float32), masks, holes, seated)
            part.color = color_name(scene_img[y:y + bh, x:x + bw][thick])
            part.confidence = _confidence(part.pins) * (1.0 if all(p.hole for p in part.pins) else 0.4)
            parts.append(part)
            continue
        # The same banded bar lying on the desk is a resistor that is not plugged in. Its
        # bare legs do not show against the wood, so the body is all there is of it. Clear
        # of any wide object: the wires in a parts box leave short banded slivers at its rim.
        cx, cy = int(np.clip(center[0], 0, w - 1)), int(np.clip(center[1], 0, h - 1))
        loose = not on_board and not among_holes and length_mm < RESISTOR_LOOSE_MM \
            and from_object[cy, cx] >= SLIVER_REACH and not uno_zone[cy, cx]
        # The bar that is measured: what was traced, with its corner in the scene
        shape, shape_at, bar, banding_least = mask[2:-2, 2:-2], (x, y), thick, RESISTOR_BANDING
        whole_body = False
        if loose and on_stand and masks["stand"][cy, cx]:
            # On the stand only part of a pale body is traced: measure all of it
            if stand_light is None:
                stand_light = cv2.GaussianBlur(lab[..., 0], (0, 0), 0.04 * P).astype(np.float32)
            whole, wx, wy = _whole_on_stand(stand_light, masks, (x, y, bw, bh), inside)
            whole_thick = cv2.morphologyEx(whole.astype(np.uint8), cv2.MORPH_OPEN,
                                           cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))) > 0
            if whole_thick.any():
                _, (rw, rh), _ = cv2.minAreaRect(cv2.findNonZero(whole_thick.astype(np.uint8)))
                body_long, body_short = max(rw, rh) / MM, min(rw, rh) / MM
                shape, shape_at, bar, banding_least = whole.astype(np.uint8), (wx, wy), whole_thick, RESISTOR_BANDING_ON_STAND
                whole_body = True
        bar_patch = scene_img[shape_at[1]:shape_at[1] + bar.shape[0], shape_at[0]:shape_at[0] + bar.shape[1]]
        # "Coloured" is asked of what was traced. A body found by its lightness is not
        # coloured all over, which is why it was grown; its own colour is asked of it below.
        if loose and 4.5 <= body_long <= 11 and 1.4 <= body_short <= 3.6 \
                and (whole_body or float(local_colored[thick].mean()) > 0.3) \
                and _body_colour(bar_patch[bar]) not in ("black", "gray", "white") \
                and _banding(bar_patch, bar) >= banding_least:
            part.kind, part.on_board = "resistor", False
            part.color = _body_colour(bar_patch[bar])
            part.confidence = 0.5
            part.notes.append("lying loose on the desk")
            k = int(2 * MM) | 1
            around = cv2.dilate(cv2.copyMakeBorder(shape, k, k, k, k, cv2.BORDER_CONSTANT, value=0),
                                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
            ring = max(cv2.findContours(around, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
            part.outline = ring.reshape(-1, 2).astype(np.float32) + np.array(shape_at, dtype=np.float32) - k
            parts.append(part)
            continue
        # Short flat jumpers are a few holes long. Only believe something that short if it
        # is coloured all along and not one of the + and - marks printed past the rail ends.
        short = length_mm < 12
        past_rails = center[0] < grid.rail_x[0] - 0.3 * P or center[0] > grid.rail_x[-1] + 0.3 * P
        if mean_width > 3.0:
            part.kind = "cable"
        elif short and (length_mm < 5 or float(local_colored[inside].mean()) < 0.6 or past_rails or not on_board):
            continue
        part.length_mm = length_mm

        full_mask = np.zeros((h, w), np.uint8)
        full_mask[y:y + bh, x:x + bw] = mask[2:-2, 2:-2]
        full_dist = np.zeros((h, w), np.float32)
        full_dist[y:y + bh, x:x + bw] = dist[2:-2, 2:-2]
        for from_start in (True, False):
            pin_xy, tip, direction = _tip(full_mask, full_dist, path, from_start)
            # Housings are only read this way on the breadboard; the Arduino end has its own rule
            near_board = fx0 - P <= tip[0] <= fx1 + P and fy0 - P <= tip[1] <= fy1 + P
            housing = _housing_pin(housings, path, from_start, camera) if near_board else None
            grey = set()
            stands_on = None
            if housing is not None:
                direction = housing.axis
                if housing.label:
                    grey = _grey_patch_holes(housings, housing.label, masks, holes, path)
                # How far the traced shape carries on beyond the housing's black body
                tail = float((tip - (housing.estimate - direction * PIN_PAST_HOUSING)) @ direction)
                if housing.on_path and 0.3 * P < tail < 1.6 * P:
                    # A thin grey tail is the bare pin and its shadow, and ends at the hole
                    pin_xy = tip - direction * 0.15 * P
                else:
                    pin_xy = housing.estimate
                if housing.upright is not None and holes.nearest(pin_xy).distance > 0.6:
                    # The shape points at no hole, as happens when the wire leaves a
                    # housing seen end-on sideways. Fall back on where it stands.
                    pin_xy = housing.upright
                hidden = _holes_under(housing, holes) if housing.upright is not None else []
                if housing.upright is not None:
                    stands_on = _standing_holes(masks, holes, housing, hidden)  # kept for a motor's lead (see _desk_things)
                if hidden and _in_plain_view(masks, holes, housing, pin_xy):
                    # Seen end-on, and the hole its far tip points at is empty: it stands
                    # on its pin, in the hole it hides
                    pin_xy = holes.points[hidden[0]].astype(np.float32)
                    if len(hidden) > 1:
                        part.notes.append(f"{holes.labels[hidden[0]]} could also be {holes.labels[hidden[1]]}")
            # A connector that was not picked out as a housing still leaves black around the
            # wire's end. A bare-ended wire leaves none: its coloured sheath runs to the hole.
            black_mm2 = _area_around(black, tip, 1.5 * P) / MM ** 2
            housed = housing is not None or black_mm2 >= CONNECTOR_BLACK_MM2
            if housing is None and near_board:
                stands_on = _framed_holes(black, tip, holes, camera)  # kept for a motor's lead, like the holes under a connector
            if not housed and near_board:
                ahead = _straight_on(full_mask, path if from_start else path[::-1])
                if ahead is not None and float((ahead[0] - tip) @ ahead[1]) >= HOOKED_END * P:
                    # The wire's shape runs on past where its centre line stops: the line
                    # hooked aside just before the end
                    tip, direction = ahead
                tx, ty = int(np.clip(round(tip[0]), 0, w - 1)), int(np.clip(round(tip[1]), 0, h - 1))
                reach = None
                if at_tall_part[ty, tx]:
                    # Right at the LED the traced line hooks along the LED's edge. Take the
                    # wire's heading from further back, and carry it straight on to here.
                    run = path if from_start else path[::-1]
                    near, far = int(0.6 * P), int(2.0 * P)
                    straight_on, tip_then = direction, tip
                    if len(run) > far:
                        straight = run[near] - run[far]
                        straight_on = straight / (np.linalg.norm(straight) + 1e-6)
                        tip_then = run[near] + straight_on * float(np.linalg.norm(run[0] - run[near]))
                    # The part has to stand in the wire's way. A wire that ends in a hole
                    # beside an LED is merely near it, and looking further on for its hole
                    # takes the next one along (layout 12, third photo: j15 for j16).
                    if _stands_ahead(tall_parts, tip_then, straight_on):
                        reach, direction, tip = BARE_AHEAD_AT_LED, straight_on, tip_then
                pin_xy = _bare_pin(holes, tip, direction, sheath, reach, masks)
                if reach is None and holes.nearest(pin_xy).distance > 0.8:
                    # No hole where the trace ends. If it reached a tall part on the way and
                    # then wandered off, read the end from there instead, as for a wire
                    # that stops at the part. Only for an end that found no hole.
                    back = _back_at_tall_part(path if from_start else path[::-1], at_tall_part)
                    if back is not None:
                        retry = _bare_pin(holes, back[0], back[1], sheath, BARE_AHEAD_AT_LED, masks)
                        if holes.nearest(retry).distance <= 0.8:
                            pin_xy, tip, direction = retry, back[0], back[1]
            hole, runner_up = holes.nearest_two(pin_xy)
            close_call = runner_up.distance - hole.distance < 0.35
            if len(grey) == 1:
                # Exactly one hole beside the housing sits under a grey patch (the bare pin
                # and its shadow). That beats the housing's shape, which misleads when the
                # housing is seen end-on or the wire lies back over it.
                patch = holes.at(holes.labels.index(next(iter(grey))), 0.3)
                if patch.label != hole.label and hole.distance <= 0.8:
                    part.notes.append(f"{patch.label} could also be {hole.label}")
                hole = patch
            elif close_call and runner_up.label in grey and hole.label not in grey and runner_up.distance <= 0.8:
                # The housing's shape can't decide between two holes: let the grey patch
                hole, runner_up = runner_up, hole
                part.notes.append(f"{hole.label} could also be {runner_up.label}")
            elif hole.distance <= 0.8 and close_call:
                part.notes.append(f"{hole.label} could also be {runner_up.label}")
            tx, ty = int(np.clip(round(tip[0]), 0, w - 1)), int(np.clip(round(tip[1]), 0, h - 1))
            pin = Pin(xy=(round(float(pin_xy[0]), 1), round(float(pin_xy[1]), 1)), direction=tuple(direction.tolist()),
                      housed=housed, tip=(float(tip[0]), float(tip[1])), end_on=stands_on)
            if hole.distance <= 0.8:
                pin.hole, pin.target, pin.xy = hole, "breadboard", hole.xy
            elif near_object[ty, tx]:
                pin.target = "object"
            elif edge[ty, tx]:
                pin.target = "out of view"
            part.pins.append(pin)
        if dull and not (part.kind == "wire" and len(part.pins) == 2 and all(p.hole is not None for p in part.pins)):
            continue  # a shadow after all: a wire's ends are in holes
        part.confidence = 0.5 if part.kind == "cable" else _confidence(part.pins)
        # Slivers of a wide object left outside its outline look like short wires. A coloured
        # piece with an end at the Arduino is kept: it may be the last stretch of a wire that
        # crossed a cable on its way to a socket.
        at_arduino = any(uno_zone[int(np.clip(round(p.tip[1]), 0, h - 1)), int(np.clip(round(p.tip[0]), 0, w - 1))] for p in part.pins)
        coloured_wire = part.color not in ("black", "gray", "white")
        if part.kind == "wire" and all(p.target == "object" for p in part.pins) and length_mm < 40                 and not (at_arduino and coloured_wire):
            continue
        if part.kind == "wire" and not any(p.hole is not None for p in part.pins):
            px = np.clip(path[:, 0].astype(int), 0, w - 1)
            py = np.clip(path[:, 1].astype(int), 0, h - 1)
            # A wire lying on the desk leaves a cable or a box it touches. One that never
            # gets clear of such a thing is the thing's own edge.
            if float(from_object[py, px].max()) < SLIVER_REACH:
                continue
            # The Arduino is black, and its circuit board shows a little way outside the
            # outline drawn at the height of its headers. A black line that never leaves
            # that margin is the board's edge. (A black wire could not be seen there anyway.)
            if part.color in ("black", "gray") and bool((uno_edge[py, px] > 0).all()):
                continue
        if short:
            # The rim of an LED's body, left over beside its dome, looks like a stubby wire
            # or cable. A real short jumper spans two different holes away from any LED.
            pinned = [p.hole.label for p in part.pins if p.hole is not None]
            beside_led = any(np.hypot(center[0] - (led.box[0] + led.box[2] / 2), center[1] - (led.box[1] + led.box[3] / 2)) < 5 * MM
                             for led in parts if led.kind == "led")
            if part.kind == "cable" or len(set(pinned)) < 2 or beside_led:
                continue
        parts.append(part)
    k = int(3 * MM) | 1
    on_desk = cv2.dilate(sheath, np.ones((k, k), np.uint8))
    on_desk[fy0:fy1, fx0:fx1] = 0
    parts = _join_broken_wires(parts, near_object, on_desk)
    if uno is not None:
        _arduino_pins(parts, uno, scene_img, masks, camera)
    stands_own = None
    if fixtures is not None:
        parts, stands_own = fixtures.own_wiring(parts, objects, masks["fittings"])
    things = _desk_things(scene_img, objects, sheath, parts, black_things)
    if stands_own is not None:
        # A bundle of the stand's wires is no motor or potentiometer lying about
        things = [t for t in things if t.box is None
                  or not stands_own[min(h - 1, t.box[1] + t.box[3] // 2), min(w - 1, t.box[0] + t.box[2] // 2)]]
    # White of their own: the breadboard (a little past its face, where its sides show), the
    # Arduino's printing, and whatever wide objects there are
    # A button's own dark plunger is just wide enough to be cut out as a wide object, and that
    # would hide the button (layout 15, second photo), so objects that small are looked at.
    # Beside a white stand the whole button is one: there the wood comes out more strongly
    # coloured in the photo, and the metal top counts as unlike it (layout 18).
    count, labels, stats, _ = cv2.connectedComponentsWithStats((objects > 0).astype(np.uint8), connectivity=8)
    small = [i for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] < BUTTON_OBJECT_MM2 * MM ** 2]
    sizeable = ((objects > 0) & ~np.isin(labels, small)).astype(np.uint8)
    k = int(2 * BUTTON_CLEAR_MM * MM) | 1
    keep_out = cv2.dilate(sizeable, np.ones((k, k), np.uint8)) | uno_zone
    m = int(BUTTON_CLEAR_MM * MM)
    keep_out[max(0, fy0 - m):fy1 + m, max(0, fx0 - m):fx1 + m] = 1
    if fixtures is not None:
        keep_out[fixtures.status > 0] = 1  # the stand's own push button is not one that is lying about
    on_stand_top = None if masks["stand"] is None else (masks["stand"], masks["stand_white"])
    things += _desk_buttons(scene_img, valid, keep_out, on_stand_top)
    if stands_own is not None:
        objects = objects & ~stands_own  # not outlined in the pictures either
    return parts + pots + things, masks, objects


# ---------------------------------------------------------------------------
# Top level
# ---------------------------------------------------------------------------

@dataclass
class Scan:
    """What one photo gave: the reading to report, and where everything is for drawing it."""
    result: dict
    located: tuple = None        # what breadboard.locate returned; None when no board was found
    scene_img: np.ndarray = None
    H_scene: np.ndarray = None   # photo pixels to scene pixels
    grid: bb.Grid = None
    uno: arduino.Uno = None
    parts: list = None           # the parts plugged in, then the loose ones
    objects: np.ndarray = None   # mask of the wide objects in the scene


def analyze(image, orientation="auto", focal_ratio=None, zoom=1.0, led_leg_mm=None):
    """Detect the board and its parts in a photo. Returns (result dict, debug images).

    The arguments are those of `scan`, which does the work.
    """
    s = scan(image, orientation, focal_ratio, zoom, led_leg_mm)
    if s.located is None:
        return s.result, {"scene": image.copy(), "board": image.copy()}
    debug = draw(s.scene_img, s.grid, s.parts, s.objects, s.uno)
    fx0, fy0, fx1, fy1 = face(s.grid, s.scene_img.shape)
    pad = int(8 * MM)
    board_view = debug[max(0, fy0 - pad):fy1 + pad, max(0, fx0 - pad):fx1 + pad]
    return s.result, {"scene": debug, "board": board_view}


def scan(image, orientation="auto", focal_ratio=None, zoom=1.0, led_leg_mm=None):
    """Detect the board and its parts in a photo. Returns a Scan.

    `orientation` is "auto", "normal" or "flipped" (see HoleMap). `focal_ratio` is the
    camera's focal length at 1x divided by the photo's longer side, and `zoom` is the zoom
    the photo was taken at. Together they give the camera's height, which sets how far
    tall things lean in the photo. A wrong zoom shifts the Arduino's pins by a socket or two.
    `led_leg_mm` is how far LEDs stand off the board: about 1 with trimmed legs (the
    default), about 8 for LEDs straight from the bag pushed in as far as they go. Resistors
    are taken to be trimmed, and lying on the board, whenever the LEDs are.
    """
    focal_ratio = (FOCAL_RATIO if focal_ratio is None else focal_ratio) * zoom
    located = bb.locate(image)
    if located is None:
        return Scan(result={"board_found": False, "parts": [], "loose": []})
    rect, H, grid0, quad = located
    scene_img, valid, H_scene, offset = bb.scene(image, H, (rect.shape[1], rect.shape[0]))
    grid = bb.shift_grid(grid0, offset)

    polarity, red_above_blue = rail_stripes(scene_img, grid)
    if orientation == "auto":
        # On this style of board the red stripe is printed below the blue one when the
        # labels read the right way up
        flipped = bool(red_above_blue)
    else:
        flipped = orientation == "flipped"
    holes = HoleMap(grid, polarity, flipped)
    camera = estimate_camera(image.shape, H_scene, focal_ratio)

    uno = arduino.find_uno(scene_img, valid, face(grid, scene_img.shape), camera)
    parts, masks, objects = find_parts(scene_img, valid, grid, holes, camera, uno, led_leg_mm)

    def pin_dict(pin):
        if pin.socket is not None:
            out = {"target": "arduino", "pin": pin.socket, "net": f"uno:{pin.socket}"}
        elif pin.hole is None:
            out = {"target": pin.target}
        else:
            out = {"target": "breadboard", "hole": pin.hole.label, "net": pin.hole.net,
                   "offset_pitches": round(pin.hole.distance, 2)}
        if pin.role:
            out["role"] = pin.role
        if pin.lead:
            out["lead"] = pin.lead
        return out

    def part_dict(p):
        out = {
            "type": p.kind,
            "color": p.color,
            "pins": [pin_dict(pin) for pin in p.pins],
            "confidence": round(p.confidence, 2),
            "notes": p.notes,
        }
        if p.attached_to is not None:
            out["attached_to"] = p.attached_to.kind
        return out

    # A part belongs to the circuit if any of its pins is in the breadboard or the Arduino,
    # and so does a part mounted on one that does (the fan on a plugged-in motor)
    wired = [p for p in parts if any(pin.hole is not None or pin.socket is not None for pin in p.pins)]
    plugged = [p for p in parts if any(p is q or p.attached_to is q for q in wired)]
    # Grey and white wires are outside what the scanner is asked to read, and a grey line
    # lying loose on the desk is more often the rim of a clear box or a clipped-off lead
    loose = [p for p in parts if not any(p is q for q in plugged)
             and not (p.kind in ("wire", "cable") and p.color in ("gray", "white"))]
    result = {
        "board_found": True,
        "board": {
            "size": grid.board.name,
            "px_per_hole": round(bb.source_px_per_mm(quad, grid.board) * bb.PITCH_MM, 1),
            "grid_score": round(grid.score, 2),
            "row_1_side": "right" if flipped else "left",
            "camera_height_mm": round(camera.height_mm),
        },
        "arduino": {"found": uno is not None, "sockets_matched": uno.matched if uno else 0},
        "parts": [part_dict(p) for p in plugged],
        "loose": [part_dict(p) for p in loose],
    }
    return Scan(result=result, located=located, scene_img=scene_img, H_scene=H_scene, grid=grid, uno=uno,
                parts=plugged + loose, objects=objects)


_POLARITY_MARKS = {"positive": " (+)", "negative": " (-)"}  # added to a pin's name in the pictures
_KIND_COLORS = {"wire": (0, 160, 255), "resistor": (255, 0, 200), "led": (0, 0, 255), "cable": (160, 160, 160),
                "potentiometer": (255, 255, 0), "motor": (60, 220, 60), "fan": (0, 220, 220), "button": (255, 140, 60)}


def part_name(p):
    """A part's name in the pictures: "wire red", "fan yellow on motor"."""
    return f"{p.kind} {p.color}" + (f" on {p.attached_to.kind}" if p.attached_to is not None else "")


def draw(scene_img, grid, parts, objects=None, uno=None):
    out = bb.draw_grid(scene_img, grid)
    if objects is not None:
        contours, _ = cv2.findContours(objects, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(out, contours, -1, (200, 200, 0), 2, cv2.LINE_AA)
    if uno is not None:
        for x, y in uno.sockets:
            cv2.circle(out, (int(round(x)), int(round(y))), max(2, int(0.18 * P)), (0, 200, 0), 1, cv2.LINE_AA)
    for p in parts:
        color = _KIND_COLORS[p.kind]
        for path in [p.path] + getattr(p, "extra_paths", []):
            if path is not None and len(path) > 1:
                cv2.polylines(out, [path.astype(np.int32)], False, color, 2, cv2.LINE_AA)
        if getattr(p, "outline", None) is not None:
            cv2.polylines(out, [p.outline.astype(np.int32)], True, color, 3, cv2.LINE_AA)
        x, y, w, h = p.box
        name = part_name(p)
        cv2.putText(out, name, (x, max(16, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(out, name, (x, max(16, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA)
        for pin in p.pins:
            if pin.xy is None:
                continue
            px, py = int(pin.xy[0]), int(pin.xy[1])
            if pin.socket is not None:
                cv2.circle(out, (px, py), int(0.42 * P), (0, 255, 255), 2, cv2.LINE_AA)
                label = f"uno {pin.socket}"
            elif pin.hole is None:
                cv2.drawMarker(out, (px, py), (0, 255, 255), cv2.MARKER_TILTED_CROSS, 16, 2, cv2.LINE_AA)
                label = pin.target
            else:
                cv2.circle(out, (px, py), int(0.42 * P), (0, 255, 255), 2, cv2.LINE_AA)
                label = pin.hole.label
            label += _POLARITY_MARKS.get(pin.role, "")
            cv2.putText(out, label, (px + 10, py + 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 4, cv2.LINE_AA)
            cv2.putText(out, label, (px + 10, py + 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1, cv2.LINE_AA)
    return out
