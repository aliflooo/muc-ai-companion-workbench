"""A stand-in for the sensing breadboard's Mega, for working on the app without the board.

It answers the firmware's serial commands (sensing_breadboard_mux.ino) with the lines the
firmware would send for one fixed circuit, so everything from host/sbb.py upward runs as it
does on the real board. The circuit, in rows 1 to 8:

    + rail -- wire -- 3L -- LED -- 4L -- 220 ohm -- 8L -- wire -- - rail
    1R -- 10k ohm -- 2R                         (connected to nothing else)

The numbers are made up to be plausible. Nothing here has been measured. The backend uses
it only when SENSING_PORT is set to "simulated", and marks every reading as simulated.
"""
import json
import time

STRIPS = [f"{i}L" for i in range(1, 9)] + [f"{i}R" for i in range(1, 9)]
OPEN = {"i": 0.0, "v": 0, "g": "h"}   # nothing flows this way, even on the microamp range


def _pair(a, b, forward, reverse):
    return {"a": a, "b": b, "f": forward, "r": reverse}


def _low(microamps, millivolts):
    return {"i": microamps, "v": millivolts, "g": "l"}


# What a scan reports, in the firmware's order: every pair of test points that conducts.
# Besides the five parts this includes the pairs that only conduct through two of them in
# series, which the firmware reports too and sbb.reduce_scan sets aside.
SCAN_PAIRS = [
    _pair("3L", "4L", _low(2290, 1840), OPEN),               # the LED, anode on 3L
    _pair("3L", "8L", _low(2130, 2310), OPEN),               # the LED and the resistor in series
    _pair("3L", "P+", _low(4100, 4), _low(4050, 5)),         # the wire to the + rail
    _pair("3L", "P-", _low(2180, 2320), OPEN),
    _pair("4L", "8L", _low(3160, 695), _low(3150, 694)),     # the 220 ohm resistor
    _pair("4L", "P+", OPEN, _low(2300, 1845)),
    _pair("4L", "P-", _low(3650, 803), _low(3640, 802)),
    _pair("8L", "P+", OPEN, _low(2140, 2315)),
    _pair("8L", "P-", _low(4100, 3), _low(4050, 4)),         # the wire to the - rail
    _pair("1R", "2R", _low(439, 4390), _low(438, 4385)),     # the 10k resistor
]
LIVE_MV = {"3L": 4975, "4L": 3120, "8L": 6}                  # with the rails on; the other strips float near 0
RAIL_MV, CURRENT_MA = 4980, 14.2


class StandInLine:
    """What sbb.Rig needs of a serial port: write a command, read the reply a line at a time."""

    def __init__(self):
        self.timeout = 15.0
        self._mode = "edit"
        self._limit = 300
        self._out = [json.dumps({"event": "boot", "fw": "stand-in"})]

    @property
    def in_waiting(self):
        return sum(len(line) + 1 for line in self._out)

    def readline(self):
        return (self._out.pop(0) + "\n").encode() if self._out else b""

    def close(self):
        self._out = []

    def write(self, data):
        words = data.decode().upper().split()
        for reply in self._answer(words) if words else []:
            self._out.append(json.dumps(reply))

    def _answer(self, words):
        live = self._mode == "live"
        if words[0] == "ID":
            return [{"id": "sensing-breadboard", "build": "mux", "fw": "stand-in", "strips": 16, "tp": STRIPS + ["P+", "P-"]}]
        if words[0] == "STATUS":
            return [{"mode": self._mode, "vcc_mv": 4987, "ref": True, "rail_mv": RAIL_MV if live else 0,
                     "ma": CURRENT_MA if live else 0.0, "limit_ma": self._limit, "trip": False,
                     "dut": "run" if live else "held", "ina": True}]
        if words[:2] in (["MODE", "LIVE"], ["MODE", "EDIT"]):
            self._mode = words[1].lower()
            time.sleep(0.3)   # the relays, and the rail check before power goes on
            return [{"mode": "live", "ma": CURRENT_MA}] if self._mode == "live" else [{"mode": "edit"}]
        if words[0] == "VOLTS":
            wobble = int(time.monotonic() * 3) % 5   # a few millivolts of noise, as a real reading has
            millivolts = [(LIVE_MV.get(strip, 0) + wobble) if live else 0 for strip in STRIPS]
            return [{"mode": self._mode, "vcc_mv": 4987, "mv": millivolts, "rail_mv": RAIL_MV if live else 0,
                     "ma": CURRENT_MA if live else 0.0}]
        if words[0] == "SCAN":
            if live:
                return [{"error": "scan_needs_edit_mode"}]
            time.sleep(1.5)   # a real scan takes a second or more
            return [{"scan": "start", "vcc_mv": 4987, "bias": "f" * 16}, *SCAN_PAIRS,
                    {"done": "scan", "rail_short": False, "pairs": 152, "hits": len(SCAN_PAIRS), "ms": 1500}]
        if words[0] == "LIMIT" and len(words) > 1 and words[1].isdigit() and 20 <= int(words[1]) <= 450:
            self._limit = int(words[1])
        if words[0] == "LIMIT":
            return [{"limit_ma": self._limit}]
        return [{"error": "unknown_command"}]
