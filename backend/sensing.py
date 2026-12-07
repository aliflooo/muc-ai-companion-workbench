"""Bridge to the sensing breadboard in sensing/.

The sensing breadboard is an Arduino Mega wired under rows 1 to 8 of the breadboard and its
two powered rails. It has two modes, and what it can tell depends on which it is in:

- Power off ("edit"): the rails are cut. A scan measures between every pair of its 18 test
  points and finds each resistor with its value, each LED or diode with its direction, each
  capacitor and each jumper wire.
- Power on ("live"): the rails are powered, and it reads the voltage on each of the 16
  strips, the rail voltage and the current.

sensing/host/sbb.py talks to the Mega and names the parts. This module keeps one connection
open, asks for the board's state twice a second while a page is watching, and puts the
answers in the words the rest of the app uses.

The connection stays open for as long as the backend runs. Opening the Mega's port resets
it, and a reset cuts the power to the student's circuit, so it is not closed and reopened
between pages. While it is open no other program (the Arduino IDE's Serial Monitor or
upload, sensing/run_full.bat) can use that port.
"""
import logging
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

HOST_DIR = Path(__file__).resolve().parents[1] / "sensing" / "host"
SENSING_DIR = HOST_DIR.parent

ASK_EVERY = 0.5         # seconds between questions to the board while a page is watching
WATCHED_FOR = 10.0      # seconds after a page last asked before the questions stop
RETRY_AFTER = 3.0       # seconds before looking for the board again
PROBE_TIMEOUT = 3.0     # seconds to wait for a port to say it is the sensing breadboard
LINE_TIMEOUT = 15.0     # seconds to wait for one line of a reply: a scan stops to time large capacitors
SWING_OVER = 5.0        # seconds of voltages kept, to tell a steady strip from a switching one
SCAN_GOOD_FOR = 5.0     # a question to the assistant rescans when the last scan is older than this
LEAK_FLOOR_UA = 1.0     # a one-way trickle below this is not reported: the empty board shows 0.4 uA from strip 8R to the + rail
# The board's own leakage. On its weak range (470 kilohm, about 10 uA) the firmware counts
# 0.10 uA as conduction, and each strip leaks about that much by itself through its three
# switches (0.10 to 0.16 uA measured, 2026-12-07). Parts add the leaks of the strips they
# join: an LED with a resistor on its - leg joins three, and its + leg's strip then seemed to
# conduct to all fifteen others at 12 megohm or more. So a weak-range current below this
# counts as none. The price: a resistor above about 4 megohm is not seen.
OWN_LEAK_UA = 1.0
# A strip with a wire to something outside the sensed rows, such as an Arduino pin that is not
# driving, loses a few microamps there whatever it is measured against. It then seems to
# conduct weakly to every other test point (a jumper from D8 to b5 gave thirty such lines,
# 2026-12-07). No part does that, so a strip with weak readings to this many others is
# reported as wired to the outside and its weak readings are dropped.
OUTSIDE_AT = 4
# From a rail into a strip the firmware reads the current where the strip is pulled low, so
# whatever the outside feeds into the strip is counted too: a pin that is not driving gave
# about 100 uA there with the whole supply across the pair (seen on the board, 2026-12-07),
# which would be named a diode from the rail. A diode or an LED drops less than this share of
# the supply, so on a strip wired to the outside such a one-way reading is dropped.
OUTSIDE_NO_DIODE_ABOVE = 0.8
# The same two test points of the empty board now and then time as a capacitor of 1.0 nF
# (1 scan in 15). Up to this much between them is the board's own wiring, not a part.
STRAY_PAIR = frozenset(("8R", "P+"))
STRAY_BELOW_NF = 2.0
NO_SUPPLY_BELOW_MV = 1000   # with the power on, a rail below this has no supply behind it

# USB ids worth asking whether they are the sensing breadboard: an Arduino Mega 2560, and the
# serial chips its copies use. Asking resets whatever is on the port, so nothing else is tried.
# In particular the student's own Arduino is left alone.
MEGA_IDS = {(0x2341, 0x0042), (0x2341, 0x0010), (0x2A03, 0x0042), (0x2A03, 0x0010),
            (0x1A86, 0x7523), (0x1A86, 0x5523), (0x10C4, 0xEA60), (0x0403, 0x6001)}

# The firmware names a strip by a number and its side of the centre gap: 3L and 3R. L is holes
# a-e and R holes f-j, the camera's names for them. Which printed row each strip is under is
# a matter of how this stand is wired, so it is a table, found on the board on 2026-12-07 with
# parts in known holes. The numbers run against the board's printing (strip 1 is under row 8),
# and on the a-e side two pairs of neighbours are crossed in the stand's wiring: strips 6 and 7
# (rows 2 and 3) and strips 4 and 5 (rows 4 and 5). If the stand is rewired, change it here.
SIDES = {"L": "a-e", "R": "f-j"}
ROW_UNDER = {
    "L": {1: 8, 2: 7, 3: 6, 4: 4, 5: 5, 6: 2, 7: 3, 8: 1},
    "R": {1: 8, 2: 7, 3: 6, 4: 5, 5: 4, 6: 3, 7: 2, 8: 1},
}
# The two strips of each printed row, a-e first: {1: ['8L', '8R'], ...}
STRIPS_OF_ROW = {row: [f"{next(n for n, r in ROW_UNDER[side].items() if r == row)}{side}" for side in "LR"]
                 for row in range(1, 9)}


def board_row(test_point: str) -> int:
    """The row printed on the breadboard that one of the firmware's strips ('3L') is under."""
    return ROW_UNDER[test_point[-1]][int(test_point[:-1])]

# A jumper from a row straight to one of the Arduino's GND pins goes around the stand's switch,
# and the firmware then finds every row held low and measures none (seen on the board,
# 2026-12-07: all sixteen with the jumper in c3, none with it out). Why one grounded row
# takes the other fifteen with it is not known. When this many rows are held, the card and
# the assistant are told what it means instead of being given the list.
BLIND_FROM = 12
BLIND = {
    "l": ("Every row reads as held low from outside, so nothing in rows 1 to 8 can be measured. A jumper from a row "
          "straight to one of the Arduino's GND pins does this, because it goes around the stand's switch. "
          "Take the jumper's end out of the Arduino's GND pin and put that end in a - rail. Its other end stays in its row."),
    "h": ("Every row reads as held high from outside, so nothing in rows 1 to 8 can be measured. A jumper from a row "
          "straight to one of the Arduino's power pins does this, because it goes around the stand's switch. "
          "Take the jumper's end out of the Arduino's pin and put that end in a + rail. Its other end stays in its row."),
}


def blind(scan: dict[str, Any]) -> str | None:
    """Why the scan measured nothing, when nearly every row was held from outside. None otherwise."""
    held = [level for level in scan.get("bias", "") if level != "f"]
    if len(held) < BLIND_FROM:
        return None
    return BLIND["h" if held.count("h") > held.count("l") else "l"]


REFUSALS = {
    "rail_short": "Power stays off: the + and - rails are shorted together. Look for a wire or part joining them.",
    "over_current": "Power went off again at once: the circuit drew more current than the limit allows.",
    "scan_needs_edit_mode": "A scan needs the power off.",
}


class Unavailable(RuntimeError):
    """There is no sensing breadboard to ask: not plugged in, port busy, or pyserial missing."""


class Refused(RuntimeError):
    """The board would not do it, for a reason worth showing: a rail short, or the wrong mode."""


def net(test_point: str) -> str:
    """A test point in the camera's words: 3L is 'row 6 a-e', P+ is '+ rail'."""
    if test_point in ("P+", "P-"):
        return f"{test_point[1]} rail"
    return f"row {board_row(test_point)} {SIDES[test_point[-1]]}"


def _ohms(value: float) -> str:
    for size, unit in ((1e6, "M"), (1e3, "k")):
        if value >= size:
            return f"{value / size:.3g} {unit}Ω"
    return f"{value:.3g} Ω"


def describe(part: dict[str, Any]) -> str:
    """One measured part in a line, for the readings card."""
    kind = part["type"]
    if kind == "resistor":
        return f"{_ohms(part['nominal'])} resistor: {net(part['a'])} to {net(part['b'])} (measured {_ohms(part['ohm'])})"
    if kind == "diode":
        name = part["kind"]
        name = "LED" + name[3:] if name.startswith("led") else name.capitalize()
        return f"{name}: + leg in {net(part['anode'])}, - leg in {net(part['cathode'])} ({part['vf_mv'] / 1000:.2f} V across it)"
    if kind == "capacitor":
        return f"{part['text']} capacitor: {net(part['a'])} to {net(part['b'])}"
    if kind == "leak":
        return f"A few microamps flow from {net(part['anode'])} to {net(part['cathode'])}, one way only"
    return f"Something conducts both ways, unequally, between {net(part['a'])} and {net(part['b'])}: a diode with a part across it, or two parts"


def _named(part: dict[str, Any]) -> dict[str, Any]:
    """A measured part for the assistant: test points as nets, without the scan's bookkeeping."""
    out = {key: value for key, value in part.items() if key not in ("derived", "via")}
    for key in ("a", "b", "anode", "cathode"):
        if key in out:
            out[key] = net(out[key])
    return out


def _without_own_leakage(line: dict[str, Any]) -> dict[str, Any]:
    """One line of the firmware's scan, with a weak-range current that is only the board's own
    leakage set to none. Lines that are not a measured pair pass unchanged."""
    if "a" not in line or "f" not in line:
        return line
    line = dict(line)
    for way in ("f", "r"):
        measured = line[way]
        if measured.get("g") == "h" and measured.get("i", 0.0) < OWN_LEAK_UA:
            line[way] = {**measured, "i": 0.0}
    return line


def _is_pair(line: dict[str, Any]) -> bool:
    return "a" in line and "f" in line


def _weak(line: dict[str, Any]) -> bool:
    """Whether a measured pair shows only what a leak shows: microamps on the weak range, or a
    trace of capacitance, and nothing on the strong range that a real part would pass."""
    sbb = _sbb()
    ways = (line["f"], line["r"])
    if any(way.get("g") == "l" and way.get("i", 0.0) >= sbb.LO_MIN_UA for way in ways):
        return False
    return (0 < line.get("c_nf", 0) < STRAY_BELOW_NF
            or any(way.get("g") == "h" and way.get("i", 0.0) >= sbb.HI_MIN_UA for way in ways))


def _wired_outside(lines: list[dict[str, Any]]) -> set[str]:
    """The strips that read weakly against so many test points that it is no part: something
    outside the sensed rows is draining them. The worst strip is taken first and its pairs set
    aside before the rest are counted, so the empty strips it was measured against are not
    taken for more of the same."""
    pairs = [(line["a"], line["b"]) for line in lines if _is_pair(line) and _weak(line)]
    outside: set[str] = set()
    while True:
        others: dict[str, set[str]] = {}
        for a, b in pairs:
            if a not in outside and b not in outside:
                others.setdefault(a, set()).add(b)
                others.setdefault(b, set()).add(a)
        strips = {point: seen for point, seen in others.items() if not point.startswith("P")}
        worst = max(strips, key=lambda point: len(strips[point]), default=None)
        if worst is None or len(strips[worst]) < OUTSIDE_AT:
            return outside
        outside.add(worst)


def _without_outside(line: dict[str, Any], outside: set[str], vcc_mv: float) -> dict[str, Any]:
    """One line of the scan with what a strip wired to the outside adds to it taken out: every
    weak-range current, a trace of capacitance, and what it feeds back when a rail is measured
    into it. What the strong range measured through a part stays, so the parts on such a
    strip are still named."""
    if not _is_pair(line) or not {line["a"], line["b"]} & outside:
        return line
    line = dict(line)
    for way in ("f", "r"):
        if line[way].get("g") == "h":
            line[way] = {**line[way], "i": 0.0}
    strong = [way for way in ("f", "r") if line[way].get("g") == "l" and line[way].get("i", 0.0) >= _sbb().LO_MIN_UA]
    if line["b"].startswith("P") and strong == ["r"] and line["r"].get("v", 0.0) > OUTSIDE_NO_DIODE_ABOVE * vcc_mv:
        line["r"] = {**line["r"], "i": 0.0}
    if line.get("c_nf", 0) < STRAY_BELOW_NF:
        line.pop("c_nf", None)
    return line


def _outside_groups(outside: set[str], scan: dict[str, Any]) -> list[list[str]]:
    """The strips wired to the outside, those joined by a part or a wire together: the drain is
    seen on each of them, and the wire may leave from any one."""
    order = _sbb().TP
    group = {point: {point} for point in outside}
    for pair in scan["pairs"]:
        a, b = pair["a"], pair["b"]
        if pair["type"] != "open" and a in group and b in group and group[a] is not group[b]:
            group[a] |= group[b]
            for point in group[b]:
                group[point] = group[a]
    seen = {id(members): sorted(members, key=order.index) for members in group.values()}
    return sorted(seen.values(), key=lambda members: order.index(members[0]))


def _scan(rig: Any) -> dict[str, Any]:
    """A scan as sbb names it, from the firmware's lines with what is not a part taken out:
    the board's own leakage, and the drain of a strip that is wired to something outside.

    sbb's own Rig.scan() names the parts from the lines as they come. Taking these out first
    lets it see an LED as an LED (not as something conducting both ways) and drop the path
    through an LED and its resistor as the two parts it is made of. `outside` is added to
    the scan: the strips wired to the outside, in groups. `raw` is the firmware's own lines.
    """
    raw = rig.cmd("SCAN", multi=True)
    lines = [_without_own_leakage(line) for line in raw]
    outside = _wired_outside(lines)
    vcc_mv = next((line["vcc_mv"] for line in raw if line.get("vcc_mv")), 5000.0)
    scan = _sbb().parse_scan([_without_outside(line, outside, vcc_mv) for line in lines])
    scan["outside"], scan["raw"] = _outside_groups(outside, scan), raw
    return scan


def describe_outside(group: list[str]) -> str:
    """One group of strips wired to the outside in a line, for the readings card."""
    names = [net(point) for point in group]
    where = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
    return f"A wire leaves rows 1 to 8 from {where}, to an Arduino pin or the like"


def _real_parts(scan: dict[str, Any]) -> list[dict[str, Any]]:
    """The scan's parts without what the board shows with nothing plugged in: a faint leakage,
    and a trace of capacitance between one strip and the + rail."""
    def own(part):
        if part["type"] == "leak":
            return part.get("ua", 0.0) < LEAK_FLOOR_UA
        return (part["type"] == "capacitor" and frozenset((part["a"], part["b"])) == STRAY_PAIR
                and part.get("nf", 0.0) < STRAY_BELOW_NF)
    return [part for part in scan["parts"] if not own(part)]


def _sbb():
    """sensing/host/sbb.py, the board's own Python client."""
    if str(HOST_DIR) not in sys.path:
        sys.path.insert(0, str(HOST_DIR))
    import sbb
    return sbb


def _stand_in():
    """sbb's Rig over the stand-in board in sensing/standin.py, which needs no port and no pyserial."""
    sbb = _sbb()
    if str(SENSING_DIR) not in sys.path:
        sys.path.insert(0, str(SENSING_DIR))
    import standin

    class StandInRig(sbb.Rig):
        def __init__(self):   # sbb.Rig's own opens a serial port; this one is handed its line
            self.ser, self.events = standin.StandInLine(), []

    return StandInRig()


def _open() -> tuple[Any, bool]:
    """Find the sensing breadboard and open it. Returns (sbb's Rig, whether it is the stand-in)."""
    port = os.getenv("SENSING_PORT", "").strip()
    if port.lower() == "simulated":
        return _stand_in(), True
    sbb = _sbb()
    try:
        if port:
            ports = [port]
        else:
            from serial.tools import list_ports
            ports = [found.device for found in list_ports.comports() if (found.vid, found.pid) in MEGA_IDS]
        if not ports:
            raise Unavailable("No sensing breadboard found. Plug in its Arduino Mega, or name its port as SENSING_PORT in .env.")
        problems = []
        for name in ports:
            try:
                rig = sbb.Rig(name, timeout=LINE_TIMEOUT)
            except (OSError, ValueError) as exc:
                busy = "denied" in str(exc).lower() or "busy" in str(exc).lower()
                problems.append(f"{name} is in use by another program. Close the Arduino Serial Monitor." if busy else f"{name} could not be opened: {exc}")
                continue
            # The port's timeout is left as it was opened: changing it on Windows sets the port
            # up afresh, which resets the Mega. So the wait for the ID is counted here instead.
            identity: dict[str, Any] = {}
            try:
                rig.ser.write(b"ID\n")
                give_up = time.monotonic() + PROBE_TIMEOUT
                while time.monotonic() < give_up and "id" not in identity:
                    if rig.ser.in_waiting:
                        identity = rig._line() or {}
                    else:
                        time.sleep(0.05)
            except (OSError, ValueError) as exc:
                identity = {"error": str(exc)}
            if identity.get("id") == "sensing-breadboard":
                return rig, False
            rig.ser.close()
            problems.append(f"{name} did not answer as the sensing breadboard. Upload sensing/sensing_breadboard_mux to the Mega.")
        raise Unavailable(" ".join(problems))
    except ImportError as exc:
        raise Unavailable("The sensing breadboard needs pyserial, which is not installed: pip install -r requirements.txt") from exc


class Board:
    """The one sensing breadboard, shared by every page that is watching."""

    def __init__(self):
        self._line = threading.RLock()    # the serial line: one command and its reply at a time
        self._lock = threading.Lock()     # everything below
        self._rig: Any = None
        self._simulated = False
        self._thread: threading.Thread | None = None
        self._asked = 0.0                 # when a page last asked
        self._problem: str | None = None  # why there is no board, in words for the page
        self._status: dict[str, Any] | None = None
        self._volts: dict[str, Any] | None = None
        self._read_at = 0.0               # when the status and voltages were read
        self._zero_ma = 0.0               # what the current sensor reads with the rails cut: its own offset
        self._recent: deque[tuple[float, dict[str, float]]] = deque()   # (when, the strips' millivolts)
        self._scan: dict[str, Any] | None = None
        self._scan_at = 0.0
        self._scanning = False

    # ------------------------------------------------------------ watching
    def _watch(self) -> None:
        """Note that a page is asking, and start asking the board if nothing is."""
        with self._lock:
            self._asked = time.monotonic()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="sensing-board", daemon=True)
                self._thread.start()

    def _run(self) -> None:
        while time.monotonic() - self._asked < WATCHED_FOR:
            if self._rig is None:
                try:
                    rig, simulated = _open()
                except Unavailable as exc:
                    with self._lock:
                        self._problem = str(exc)
                    time.sleep(RETRY_AFTER)
                    continue
                with self._lock:
                    self._rig, self._simulated, self._problem = rig, simulated, None
                    self._status = self._volts = self._scan = None
                    self._recent.clear()
            began = time.monotonic()
            try:
                self._read()
                # Parts are measured with the power off: once when the board is first seen, and
                # again each time the power goes off, since that is when parts get changed.
                with self._lock:
                    due = self._status["mode"] == "edit" and (self._scan is None or self._scan.get("stale"))
                if due:
                    self._measure_parts()
            except (Refused, Unavailable):
                pass   # the power came on, or the board was dropped, in between: the next round sees it
            except (OSError, ValueError, TimeoutError, KeyError, IndexError, TypeError) as exc:
                self._drop(f"The sensing breadboard stopped answering ({exc}). Looking for it again.")
                time.sleep(RETRY_AFTER)
                continue
            time.sleep(max(0.0, ASK_EVERY - (time.monotonic() - began)))

    def _drop(self, problem: str) -> None:
        logger.warning(problem)
        with self._lock:
            rig, self._rig, self._problem, self._status = self._rig, None, problem, None
        try:
            rig.ser.close()
        except Exception:   # the port is already gone
            pass

    def _rig_or_raise(self) -> Any:
        rig = self._rig
        if rig is None:
            raise Unavailable(self._problem or "The sensing breadboard is not connected yet.")
        return rig

    # ------------------------------------------------------------ asking the board
    def _read(self) -> None:
        """Ask for the mode, the rail and the current, and with the power on the strips' voltages."""
        rig = self._rig_or_raise()
        with self._line:
            status = rig.status()
            if "mode" not in status:
                raise ValueError(f"unexpected reply to STATUS: {status}")
            volts = rig.volts() if status["mode"] == "live" else None
            del rig.events[:-20]
        now = time.monotonic()
        with self._lock:
            if self._status and self._status["mode"] == "live" and status["mode"] == "edit" and self._scan:
                self._scan["stale"] = True   # the power went off: parts may be about to change
            self._status, self._volts, self._read_at = status, volts, now
            if status["mode"] == "edit" and status.get("ina") and not status.get("trip"):
                self._zero_ma = status["ma"] if not self._zero_ma else 0.8 * self._zero_ma + 0.2 * status["ma"]
            if volts and "strips" in volts:
                self._recent.append((now, volts["strips"]))
            else:
                self._recent.clear()
            while self._recent and now - self._recent[0][0] > SWING_OVER:
                self._recent.popleft()

    def _measure_parts(self, unless_newer_than: float | None = None) -> None:
        """Scan for parts. Takes a second or more, and the board answers nothing else meanwhile.

        With `unless_newer_than` (seconds) a scan that recent is good enough and none is made.
        """
        rig = self._rig_or_raise()
        with self._line:
            with self._lock:   # another request may have scanned while this one waited for the line
                if (unless_newer_than is not None and self._scan is not None and not self._scan.get("stale")
                        and time.monotonic() - self._scan_at < unless_newer_than):
                    return
            self._scanning = True
            try:
                scan = _scan(rig)
            finally:
                self._scanning = False
        if scan.get("error"):
            raise Refused(REFUSALS.get(scan["error"], f"The board would not scan: {scan['error']}"))
        with self._lock:
            self._scan, self._scan_at = scan, time.monotonic()

    def port(self) -> str | None:
        """The serial port the sensing breadboard is on, or None: not connected, or the stand-in."""
        rig = self._rig
        return None if rig is None or self._simulated else getattr(rig.ser, "port", None)

    def hold_arduino(self, hold: bool) -> bool:
        """Hold the student's Arduino in reset, or let it run. The stand holds it for as long as
        the power is off, and an Arduino held in reset takes no upload. Returns whether the
        board was told: False without a board, or when it did not take the command."""
        rig = self._rig
        if rig is None:
            return False
        try:
            with self._line:
                reply = rig.cmd("DUT HOLD" if hold else "DUT RELEASE")[0]
        except (OSError, ValueError, TimeoutError, KeyError, IndexError, TypeError):
            return False
        return reply.get("dut") == ("held" if hold else "run")

    def holds_arduino(self) -> bool:
        """Whether the stand is holding the student's Arduino in reset, as last read."""
        with self._lock:
            return bool(self._status) and self._status.get("dut") == "held"

    def raw_scan(self) -> list[dict[str, Any]] | None:
        """The firmware's own lines of the last scan, for looking into a reading that seems wrong."""
        with self._lock:
            return None if self._scan is None else self._scan.get("raw")

    def scan(self) -> None:
        """Measure the parts again now, as the card's button asks."""
        self._watch()
        self._guarded(self._measure_parts)

    def set_power(self, on: bool) -> None:
        """Switch the rails on or off. The board refuses to switch on over a shorted rail."""
        self._watch()

        def switch():
            rig = self._rig_or_raise()
            with self._line:
                reply = rig.live() if on else rig.edit()
            if "error" in reply:
                raise Refused(REFUSALS.get(reply["error"], f"The board refused: {reply['error']}"))
            self._read()

        self._guarded(switch)

    def _guarded(self, action) -> None:
        """Run something that talks to the board from a page's request, and drop the board if it has gone."""
        try:
            action()
        except (OSError, ValueError, TimeoutError, KeyError, IndexError, TypeError) as exc:
            self._drop(f"The sensing breadboard stopped answering ({exc}). Looking for it again.")
            raise Unavailable(self._problem) from exc

    def _current(self, status: dict[str, Any]) -> float:
        """The rails' current in milliamps, less what the sensor reads with the rails cut."""
        return max(0.0, status["ma"] - self._zero_ma)

    # ------------------------------------------------------------ what the app is told
    def status(self) -> dict[str, Any]:
        """What the readings card shows. Asking keeps the board being read."""
        self._watch()
        now = time.monotonic()
        with self._lock:
            status, volts, scan = self._status, self._volts, self._scan
            if self._rig is None or status is None:
                waiting = self._problem is None
                return {"connected": False, "simulated": False, "tone": "busy" if waiting else "bad",
                        "message": "Looking for the sensing breadboard" if waiting else self._problem}
            live = status["mode"] == "live"
            sensor = bool(status.get("ina"))
            rail = status["rail_mv"] / 1000 if sensor and live else None
            current = self._current(status) if sensor and live else None
            if status.get("trip"):
                tone, message = "bad", f"Power off: the circuit drew more than {status['limit_ma']} mA and the board cut the power"
            elif live and sensor and status["rail_mv"] < NO_SUPPLY_BELOW_MV:
                tone, message = "busy", (f"Power on, but the rails read {rail:.2f} V: no supply is reaching them. "
                                         "Check that the Arduino is plugged in and its 5 V wire is in place.")
            elif live:
                tone, message = "live", "Power on" if sensor else "Power on. The current sensor is not answering."
            else:
                tone, message = "good", "Power off: safe to change parts"
            rows = None
            if live and volts and "strips" in volts:
                rows = {str(row): [round(volts["strips"][point] / 1000, 2) for point in points]
                        for row, points in STRIPS_OF_ROW.items()}
            card: dict[str, Any] = {
                "connected": True, "simulated": self._simulated, "tone": tone, "message": message,
                "power": "on" if live else "off", "tripped": bool(status.get("trip")),
                "rail_v": None if rail is None else round(rail, 2),
                "current_ma": None if current is None else round(current, 1),
                "power_mw": None if rail is None or current is None else round(rail * current, 1),
                "rows": rows, "scanning": self._scanning, "parts": None,
            }
            if scan:
                wires = [" to ".join(net(point) for point in group) for group in scan["nets"]]
                cannot = blind(scan)
                card["parts"] = {
                    "age_seconds": round(now - self._scan_at),
                    "lines": ([describe(part) for part in _real_parts(scan)] + [f"Wire: {wire}" for wire in wires]
                              + [describe_outside(group) for group in scan.get("outside", [])]),
                    "rail_short": bool(scan["rail_short"]),
                    "not_measured": [] if cannot else [net(point) for point in scan["skipped"]],
                    "cannot_measure": cannot,
                }
            return card

    def reading(self) -> dict[str, Any] | None:
        """The board's readings for the assistant (`measurements` in /api/assist), or None without a board.

        With the power off the parts are measured afresh unless they just were, so the answer
        is about the board as it is now. That can take a few seconds.
        """
        self._watch()
        if self._rig is None:
            return None
        try:
            if time.monotonic() - self._read_at > 2 * ASK_EVERY:
                self._guarded(self._read)
            with self._lock:
                off = self._status is not None and self._status["mode"] == "edit"
            if off:
                self._guarded(lambda: self._measure_parts(unless_newer_than=SCAN_GOOD_FOR))
        except (Unavailable, Refused):
            pass   # what was read before, if anything, still goes with its age
        now = time.monotonic()
        with self._lock:
            status, scan = self._status, self._scan
            if self._rig is None or status is None:
                return None
            live = status["mode"] == "live"
            sensor = bool(status.get("ina"))
            notes = []
            if not sensor:
                notes.append("The current sensor (INA219) is not answering, so there is no rail voltage or current.")
            if not status.get("ref", True):
                notes.append("The voltage reference is missing, so voltages are accurate to about 10 % only.")
            out: dict[str, Any] = {
                "source": "sensing breadboard", "simulated": self._simulated,
                "covers": "rows 1 to 8 and the two powered rails only",
                "power": "on" if live else "off", "tripped_on_over_current": bool(status.get("trip")),
                "age_seconds": round(now - self._read_at, 1), "current_limit_ma": status.get("limit_ma"),
            }
            if notes:
                out["notes"] = notes
            if live and sensor:
                out["rail_mv"], out["current_ma"] = status["rail_mv"], round(self._current(status), 1)
            if live and self._recent:
                latest = self._recent[-1][1]
                out["strips_mv"] = {
                    net(point): {"now": latest[point], "min": min(strips[point] for _, strips in self._recent),
                                 "max": max(strips[point] for _, strips in self._recent)}
                    for point in latest
                }
                out["strips_mv_window_seconds"] = round(now - self._recent[0][0], 1)
            if scan:
                summary = _sbb().for_llm(scan)
                out["parts_scan"] = {
                    "taken_with_power": "off", "age_seconds": round(now - self._scan_at),
                    "measured_parts": [_named(part) for part in _real_parts(scan)],
                    "joined_by_wire": [[net(point) for point in group] for group in summary["jumpered_strips"]],
                    "wired_to_outside": [[net(point) for point in group] for group in scan.get("outside", [])],
                    "rail_short": summary["rail_short"],
                    "not_measured_driven_from_outside": [net(point) for point in summary["strips_driven_externally"]],
                    "limits": summary["limits"],
                }
                if blind(scan):
                    out["parts_scan"]["cannot_measure"] = blind(scan)
            return out


board = Board()
