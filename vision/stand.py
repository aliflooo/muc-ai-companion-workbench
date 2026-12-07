"""What is fixed to the white stand, so that a reading can leave it out.

The stand holds the breadboard and the Arduino in fixed places, so its own fittings sit at
the same place beside the breadboard's holes in every photo, however the photo is turned.
Places are given in the board's own frame: (row, across), both in hole pitches. `row` is the
row number printed on the board. `across` counts from column a: a is 0, e is 4, f is 7 and j
is 11, so the Arduino's side of the board is beyond 11.

Measured on the photo of 2026-12-07 with the sensing breadboard's wiring in place:

- Two status LEDs (one of them is always lit, green or red) and an orange push button stand
  in a line beside the Arduino, at row -5.5: the LEDs at 39.5 and 34.5 across, the button at
  26.5. A lit LED throws a glow about 20 mm wide on the white stand. The stand's edge is
  five pitches beyond them, near row -10.5.
- The hole the stand's cables come up through lies between the board and the Arduino.
- Three wires run from the Arduino's RESET, 5V and GND into that hole, and a red and black
  pair comes out of it and into the last hole of each row of the rail beside column j.
- Since later that day a black and a red wire lie straight across the board's far end, at
  rows 25.5 and 26.5, from that rail to the one beside column a, so both pairs of rails are
  powered.
"""
import cv2
import numpy as np

import breadboard as bb

P = bb.PITCH
MM = bb.RECT_SCALE

# Rectangles as (row, across) of two opposite corners
STATUS = ((-10.0, 22.5), (-0.5, 45.0))      # the LEDs, the button and the glow round a lit LED: it stops short
                                            # of the stand's edge, where a wire on the desk may lie against it
CABLE_HOLE = ((11.8, 18.9), (17.7, 22.1))
PAIR_END = ((26.5, 12.8), (31.0, 16.6))     # where the red and black pair is plugged into the rail: its tips are
                                            # traced apart from its sleeve, 8 mm on
RAIL_LINK = ((24.8, -5.2), (27.9, 16.2))    # the two wires across the board that join the rails of its two sides
OWN_REACH_MM = 3.0                          # a wire this near the cable hole, or the stand's other wiring, belongs to it
# Where the stand's own wires are plugged in. A wire end read there is taken for one of them:
# each rail's whole last group of five, because a connector's hole is read a hole or two out.
# So are the sockets either side of the Arduino's three.
OWN_SOCKETS = {"IOREF", "RESET", "3V3", "5V", "GND1", "GND2"}
OWN_HOLES = {f"{side}{sign}{n}" for side in "AJ" for sign in "+-" for n in range(21, 26)}

_ACROSS = {letter: i + (2 if i >= 5 else 0) for i, letter in enumerate(bb.COLS)}  # the centre gap is three pitches


class Fixtures:
    """The stand's fittings in one scene: where they are, and which parts are its own wiring."""

    def __init__(self, holes, shape):
        """`holes` is the scene's HoleMap and `shape` the scene's (height, width)."""
        frame, scene = [], []
        for label, point in zip(holes.labels, holes.points):
            if label[0] in _ACROSS and label[1:].isdigit():
                frame.append((int(label[1:]), _ACROSS[label[0]], 1.0))
                scene.append(point)
        # (row, across, 1) to scene pixels: the board's printing may run either way in the scene
        self._to_scene = np.linalg.lstsq(np.array(frame, np.float64), np.array(scene, np.float64), rcond=None)[0]
        self.shape = shape[:2]
        self.status = self.zone(STATUS)
        self.cable_hole = self.zone(CABLE_HOLE)
        k = 2 * int(round(OWN_REACH_MM * MM)) + 1
        self._at_hole = cv2.dilate(self.cable_hole, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))

    def point(self, row, across):
        return np.array([row, across, 1.0]) @ self._to_scene

    def zone(self, corners):
        """Mask of a rectangle given by two opposite corners in the board's frame."""
        (r0, a0), (r1, a1) = corners
        outline = np.array([self.point(r0, a0), self.point(r1, a0), self.point(r1, a1), self.point(r0, a1)])
        mask = np.zeros(self.shape, np.uint8)
        cv2.fillConvexPoly(mask, np.round(outline).astype(np.int32), 255)
        return mask

    def clear_status(self, masks):
        """Take the status LEDs, the button and the glow out of what counts as a thing on the stand."""
        for name in ("colored", "dark", "thin", "stand_black"):
            masks[name][self.status > 0] = 0

    def own_wiring(self, parts, objects, fittings):
        """Sort out the stand's own wiring. Returns (the parts that are not, mask of what is).

        The stand's wires all lead to the cable hole, but for the two that join the rails
        across the board. Starting at the hole, where its red and black pair is plugged into
        the rail, and where those two lie, whatever touches what is already known to be the
        stand's is the stand's too: a wide object (wires lying side
        by side make one, and so does the hole with the sleeved pair coming out of it), then
        a wire or cable that reaches it. A wire with an end plugged in somewhere of the
        student's is never the stand's, whatever it touches: a jumper lying across the hole
        has such an end; the stand's red and black pair, with both ends in the rail's last
        holes, has none. The clamps over the board's ends are fittings of another kind and
        pass nothing on. Whatever is read lying wholly where the two rail wires lie is one
        of them, whichever holes its ends were read in.
        """
        h, w = self.shape
        rail_link = self.zone(RAIL_LINK)
        own = self._at_hole | self.zone(PAIR_END) | rail_link
        count, labels = cv2.connectedComponents(((objects > 0) & (fittings == 0)).astype(np.uint8), connectivity=8)
        reach = int(round(OWN_REACH_MM * MM))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1, 2 * reach + 1))

        def students(pin):
            return (pin.hole is not None and pin.hole.label not in OWN_HOLES)                 or (pin.socket is not None and pin.socket not in OWN_SOCKETS)

        open_parts = [part for part in parts if part.kind in ("wire", "cable") and part.path is not None
                      and not any(students(pin) for pin in part.pins)]
        taken, objects_in = [], set()
        grew = True
        while grew:
            grew = False
            touched = set(np.unique(labels[own > 0]).tolist()) - {0} - objects_in
            if touched:
                objects_in |= touched
                own |= cv2.dilate(np.isin(labels, list(touched)).astype(np.uint8) * 255, kernel)
                grew = True
            for part in open_parts:
                if any(part is other for other in taken):
                    continue
                points = [part.path] + [np.array([pin.tip]) for pin in part.pins if pin.tip is not None]
                xy = np.concatenate(points).round().astype(int)
                if own[np.clip(xy[:, 1], 0, h - 1), np.clip(xy[:, 0], 0, w - 1)].any():
                    taken.append(part)
                    cv2.polylines(own, [part.path.round().astype(np.int32)], False, 255, 2 * reach + 1)
                    grew = True
        # The pair's bare tips in the rail can pass for a small part plugged in there
        pair_end = self.zone(PAIR_END)

        def within(zone, xy):
            return zone[min(h - 1, max(0, int(xy[1]))), min(w - 1, max(0, int(xy[0])))] > 0

        for part in parts:
            if any(part is other for other in taken):
                continue
            # What lies wholly where the rail wires lie: its path if it has one, and its ends
            seen = [] if part.path is None else [tuple(p) for p in part.path]
            seen += [pin.hole.xy for pin in part.pins if pin.hole is not None and pin.hole.xy is not None]
            seen += [pin.tip for pin in part.pins if pin.tip is not None]
            if seen and all(within(rail_link, xy) for xy in seen):
                taken.append(part)
                continue
            if part.kind in ("wire", "cable") or not part.pins:
                continue
            if all(pin.hole is not None and pin.hole.label in OWN_HOLES and pin.hole.xy is not None
                   and within(pair_end, pin.hole.xy) for pin in part.pins):
                taken.append(part)
        return [part for part in parts if not any(part is other for other in taken)], own
