"""Host side of the sensing breadboard: serial client, part classifier, and checks against an expected circuit.

    rig = Rig("/dev/ttyACM0")            # or "COM5"
    scan = rig.scan()                    # EDIT mode: what is plugged in
    report = check(scan, expected)       # compare with the circuit the LLM asked the user to build
    rig.live(); volts = rig.volts()      # LIVE mode: powered measurements

The classifier is pure Python (no serial needed) so it can be unit-tested and tuned without the board.
"""
from __future__ import annotations

import json
import subprocess
import time

TP = [f"{i}L" for i in range(1, 9)] + [f"{i}R" for i in range(1, 9)] + ["P+", "P-"]
E24 = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1]
LINK_MAX_OHM = 12.0          # below this a pair counts as a jumper wire
LO_MIN_UA, HI_MIN_UA = 40.0, 0.10


# ---------------------------------------------------------------------------- transport
class Rig:
    """Talks to the Mega over USB serial. One JSON object per line."""

    def __init__(self, port: str, baud: int = 115200, timeout: float = 15.0):
        import serial  # pyserial
        self.ser = serial.Serial(port, baud, timeout=timeout)
        time.sleep(2.0)                      # the Mega resets when the port opens
        self.events: list[dict] = []
        self._drain()

    def _drain(self):
        while self.ser.in_waiting:
            self._line()

    def _line(self) -> dict | None:
        raw = self.ser.readline().decode("ascii", "replace").strip()
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"error": "bad_json", "raw": raw}

    def cmd(self, text: str, multi: bool = False) -> list[dict]:
        self.ser.write((text + "\n").encode())
        out = []
        while True:
            obj = self._line()
            if obj is None:
                raise TimeoutError(f"no reply to {text!r}")
            if "event" in obj:
                self.events.append(obj)
                continue
            out.append(obj)
            if not multi or "done" in obj or "error" in obj:
                return out

    def scan(self) -> dict:
        return parse_scan(self.cmd("SCAN", multi=True))

    def pair(self, a: str, b: str) -> dict:
        return classify(self.cmd(f"PAIR {a} {b}")[0])

    def selftest(self) -> dict:
        return selftest_report(self.cmd("SELFTEST")[0])

    def edit(self) -> dict: return self.cmd("MODE EDIT")[0]
    def live(self, force: bool = False) -> dict: return self.cmd("MODE LIVE FORCE" if force else "MODE LIVE")[0]
    def status(self) -> dict: return self.cmd("STATUS")[0]

    def volts(self) -> dict:
        v = self.cmd("VOLTS")[0]
        if "mv" in v:
            v["strips"] = dict(zip(TP[:16], v.pop("mv")))
        return v


class SimRig:
    """Same interface, backed by the PC build of the firmware (firmware/sim/sim). For tests and demos."""

    def __init__(self, sim_path: str, elements: list[str]):
        self.sim, self.elements = sim_path, elements

    def _run(self, *cmds: str) -> list[dict]:
        out = subprocess.run([self.sim, *self.elements, "--", *cmds], capture_output=True, text=True, check=True).stdout
        return [json.loads(l) for l in out.splitlines() if l.strip()]

    def scan(self) -> dict:
        return parse_scan([o for o in self._run("SCAN") if "event" not in o])

    def selftest(self) -> dict:
        return selftest_report([o for o in self._run("SELFTEST") if "selftest" in o][0])

    def run(self, *cmds: str) -> list[dict]:
        return [o for o in self._run(*cmds) if "event" not in o]


def selftest_report(raw: dict) -> dict:
    """Name the likely loose wire for each failure. Handles both builds:
    direct-wired (a list per strip) and mux (tester core, LM4040, and mux links per strip)."""
    st = raw.get("selftest", [])
    faults = []
    if isinstance(st, list):                                   # direct-wired build
        for i, r in enumerate(st):
            if r["r680"] and r["r470"]:
                continue
            if not r["r680"] and not r["r470"]:
                why = f"A{i} jumper, the N bridge, or the strip is driven from outside"
            elif not r["r680"]:
                why = f"D{22 + i} jumper or the 680R"
            else:
                why = f"D{38 + i} jumper or the 470k"
            faults.append({"tp": r["tp"], "check": why})
        return {"ok": not faults, "faults": faults}
    for c in st.get("core", []):                               # mux build
        k = c["tp"]
        if not c["r680"] and not c["r470"]:
            faults.append({"tp": f"TP{k}", "check": f"A{k - 1} jumper to the TP{k} row"})
        elif not c["r680"]:
            faults.append({"tp": f"TP{k}", "check": f"D{20 + 2 * k} jumper or the TP{k} 680R"})
        elif not c["r470"]:
            faults.append({"tp": f"TP{k}", "check": f"D{21 + 2 * k} jumper or the TP{k} 470k"})
    if not st.get("ref", True):
        faults.append({"tp": "REF", "check": "LM4040 on A3 missing or wired backwards (using the less accurate bandgap)"})
    for i, r in enumerate(st.get("strips", [])):
        o12, o13, o23 = r["m12"] < 0, r["m13"] < 0, r["m23"] < 0
        if not (o12 or o13 or o23):
            if max(r["m12"], r["m13"], r["m23"]) > 450:
                faults.append({"tp": r["tp"], "check": "poor contact on one of its mux pins (path over 450 ohm)"})
            continue
        r1, r2, r3, pin = i + 1, i + 18, i + 35, f"C{15 - i}"
        if o12 and o13 and not o23:
            why = f"mux 1 pin {pin} (row {r1}) not seated, or the jumper from row {r1} to row {r2}"
        elif o12 and o23 and not o13:
            why = f"mux 2 pin {pin} (row {r2}) not seated"
        elif o13 and o23 and not o12:
            why = f"mux 3 pin {pin} (row {r3}) not seated, or the jumper from row {r2} to row {r3}"
        else:
            why = f"several links at rows {r1}, {r2} and {r3}: check the mux pins and the two jumpers"
        faults.append({"tp": r["tp"], "check": why})
    return {"ok": not faults, "faults": faults}


# ---------------------------------------------------------------------------- classification
def nearest_e24(ohm: float) -> float:
    if ohm <= 0:
        return 0.0
    import math
    dec = 10 ** math.floor(math.log10(ohm))
    best = min((m * dec * k for k in (1, 10) for m in E24), key=lambda x: abs(x - ohm))
    return float(f"{best:.3g}")


def _z(m: dict) -> float | None:
    lim = HI_MIN_UA if m["g"] == "h" else LO_MIN_UA
    if m["i"] < lim:
        return None
    return max(m["v"], 0.0) / (m["i"] * 1e-3)          # mV / mA = ohm


def classify(rec: dict) -> dict:
    """Turn one raw pair record from the firmware into {a, b, type, ...}."""
    a, b, f, r = rec["a"], rec["b"], rec["f"], rec["r"]
    out = {"a": a, "b": b}
    if rec.get("c_nf", 0) > 0:
        c = rec["c_nf"]
        out.update(type="capacitor", nf=round(c, 1), text=f"{c/1000:.3g} uF" if c >= 1000 else f"{c:.3g} nF")
        return out
    zf, zr = _z(f), _z(r)
    if zf is None and zr is None:
        out["type"] = "open"
        return out
    if zf is not None and zr is not None:
        hi, lo = max(zf, zr), min(zf, zr)
        if hi < LINK_MAX_OHM:
            out.update(type="link", ohm=round((zf + zr) / 2, 1))
        elif hi - lo <= 0.08 * hi + 5:
            ohm = (zf + zr) / 2
            out.update(type="resistor", ohm=round(ohm, 1), nominal=nearest_e24(ohm))
        else:
            out.update(type="asymmetric", ohm_ab=round(zf), ohm_ba=round(zr),
                       note="conducts both ways but unequally: a diode with a parallel path, or two parts")
        return out
    fwd = f if zf is not None else r
    anode, cathode = (a, b) if zf is not None else (b, a)
    vf = fwd["v"]
    if fwd["g"] == "h":
        out.update(type="leak", anode=anode, cathode=cathode, ua=fwd["i"], note="only microamps flow one way")
        return out
    if vf < 450: kind = "diode (schottky/germanium)"
    elif vf < 900: kind = "diode (silicon)"
    elif vf < 1500: kind = "diode (IR LED or two junctions)"
    elif vf < 2450: kind = "led (red/yellow/green)"
    else: kind = "led (blue/white) or a diode in series with a resistor"
    out.update(type="diode", kind=kind, anode=anode, cathode=cathode, vf_mv=round(vf), ma=round(fwd["i"] / 1000, 2))
    return out


def parse_scan(lines: list[dict]) -> dict:
    head = next((l for l in lines if l.get("scan") == "start"), {})
    tail = next((l for l in lines if "done" in l), {})
    err = next((l for l in lines if "error" in l), None)
    pairs = [classify(l) for l in lines if "a" in l and "f" in l]
    scan = {"vcc_mv": head.get("vcc_mv"), "bias": head.get("bias", ""), "active": head.get("active", []),
            "rail_short": tail.get("rail_short", False), "ms": tail.get("ms"), "pairs": pairs}
    if err:
        scan["error"] = err["error"]
    scan["skipped"] = [TP[i] for i, ch in enumerate(scan["bias"]) if ch != "f"]
    reduce_scan(scan)
    return scan


def reduce_scan(scan: dict) -> None:
    """Group jumpered strips into nets and flag pairs that are only series paths through a third point."""
    parent = {t: t for t in TP}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for p in scan["pairs"]:
        if p["type"] == "link":
            parent[find(p["a"])] = find(p["b"])
    groups: dict[str, list[str]] = {}
    for t in TP:
        groups.setdefault(find(t), []).append(t)
    scan["nets"] = [g for g in groups.values() if len(g) > 1]
    net = {t: min(g, key=TP.index) for g in groups.values() for t in g}

    best: dict[tuple, dict] = {}
    for p in scan["pairs"]:
        if p["type"] in ("link", "open"):
            continue
        key = tuple(sorted((net[p["a"]], net[p["b"]]), key=TP.index))
        if key[0] == key[1] or key in best:
            continue
        best[key] = p
    conduct = lambda p, x, y: (p["type"] in ("resistor", "asymmetric") or
                               (p["type"] == "diode" and net[p["anode"]] == x and net[p["cathode"]] == y))
    for (x, z), p in best.items():
        p["derived"] = False
        for y in {k for key in best for k in key} - {x, z}:
            k1 = tuple(sorted((x, y), key=TP.index)); k2 = tuple(sorted((y, z), key=TP.index))
            if k1 not in best or k2 not in best:
                continue
            p1, p2 = best[k1], best[k2]
            if p["type"] == "resistor" and p1["type"] == "resistor" and p2["type"] == "resistor":
                if abs(p["ohm"] - (p1["ohm"] + p2["ohm"])) <= 0.12 * p["ohm"] + 10:
                    p["derived"] = True
            elif p["type"] == "diode":
                an, ca = net[p["anode"]], net[p["cathode"]]
                if conduct(p1, an, y) and conduct(p2, y, ca) or conduct(p2, an, y) and conduct(p1, y, ca):
                    dio = [q for q in (p1, p2) if q["type"] == "diode"]
                    # a series path reads higher than the diode inside it, so only a lower-Vf diode can explain p
                    if dio and all(q["vf_mv"] < p["vf_mv"] - 20 for q in dio):
                        p["derived"] = True
            if p["derived"]:
                p["via"] = y
                break
    scan["parts"] = [p for p in best.values() if not p["derived"]]


# ---------------------------------------------------------------------------- compare with the intended circuit
def check(scan: dict, expected: list[dict], tol: float = 0.10) -> dict:
    """expected: [{"ref":"R1","type":"resistor","ohm":220,"a":"2L","b":"5L"},
                  {"ref":"D1","type":"led","anode":"5L","cathode":"P-"},
                  {"ref":"C1","type":"capacitor","nf":100,"a":"3L","b":"P-"},
                  {"ref":"W1","type":"wire","a":"1L","b":"P+"}]"""
    net = {t: t for t in TP}
    for g in scan.get("nets", []):
        for t in g:
            net[t] = min(g, key=TP.index)
    by: dict = {}
    for p in scan["pairs"]:                     # first record per pair of nets: the one reduce_scan analysed
        if p["type"] not in ("open", "link"):
            by.setdefault(frozenset((net[p["a"]], net[p["b"]])), p)
    links = {frozenset((p["a"], p["b"])) for p in scan["pairs"] if p["type"] == "link"}
    used, findings = set(), []
    for e in expected:
        a, b = (e.get("anode"), e.get("cathode")) if "anode" in e else (e["a"], e["b"])
        key = frozenset((net[a], net[b]))
        t = e["type"]
        skipped = [x for x in (a, b) if x in scan.get("skipped", [])]
        if skipped:
            findings.append({"ref": e["ref"], "status": "not_checked", "why": f"{skipped[0]} is driven from outside"})
            continue
        if t == "wire":
            ok = net[a] == net[b]
            findings.append({"ref": e["ref"], "status": "ok" if ok else "missing", **({} if ok else {"why": f"no connection between {a} and {b}"})})
            if ok:
                used.add(frozenset((a, b)))
            continue
        p = by.get(key)
        if p is None:
            findings.append({"ref": e["ref"], "status": "missing", "why": f"nothing measured between {a} and {b}: absent, a leg not seated, or in the wrong row"})
            continue
        used.add(key)
        if t == "resistor":
            if p["type"] != "resistor":
                findings.append({"ref": e["ref"], "status": "wrong_part", "found": p})
            elif abs(p["ohm"] - e["ohm"]) > tol * e["ohm"] + 5:
                findings.append({"ref": e["ref"], "status": "wrong_value", "expected_ohm": e["ohm"], "measured_ohm": p["ohm"], "looks_like": p["nominal"]})
            else:
                findings.append({"ref": e["ref"], "status": "ok", "measured_ohm": p["ohm"]})
        elif t in ("led", "diode"):
            if p["type"] != "diode":
                findings.append({"ref": e["ref"], "status": "wrong_part", "found": p})
            elif net[p["anode"]] != net[e["anode"]]:
                findings.append({"ref": e["ref"], "status": "reversed", "why": f"anode is on {p['anode']}, expected {e['anode']}"})
            else:
                findings.append({"ref": e["ref"], "status": "ok", "vf_mv": p["vf_mv"], "kind": p["kind"]})
        elif t == "capacitor":
            if p["type"] != "capacitor":
                findings.append({"ref": e["ref"], "status": "wrong_part", "found": p})
            elif "nf" in e and not (0.5 * e["nf"] <= p["nf"] <= 2.0 * e["nf"]):
                findings.append({"ref": e["ref"], "status": "wrong_value", "expected_nf": e["nf"], "measured_nf": p["nf"]})
            else:
                findings.append({"ref": e["ref"], "status": "ok", "measured_nf": p["nf"]})
        else:
            findings.append({"ref": e["ref"], "status": "not_checked", "why": f"type {t} is not identified electrically"})
    extra = [p for k, p in by.items() if k not in used and not p.get("derived")]
    extra_links = [sorted(l, key=TP.index) for l in links if l not in used]
    return {"all_ok": all(f["status"] == "ok" for f in findings) and not extra and not scan.get("rail_short"),
            "rail_short": scan.get("rail_short", False), "findings": findings, "unexpected": extra, "unexpected_wires": extra_links}


def for_llm(scan: dict, report: dict | None = None) -> dict:
    """Compact form to put in the model's context."""
    out = {"measured_parts": scan["parts"], "jumpered_strips": scan["nets"], "rail_short": scan["rail_short"],
           "strips_driven_externally": scan["skipped"],
           "limits": "rows 1-8 only; ICs are not identified; values are +-10 %; parallel parts read as one"}
    if report:
        out["check"] = report
    return out


# Tool definitions for the debugging agent (Anthropic tool-use format)
TOOLS = [
    {"name": "scan_board", "description": "Cut power to the breadboard and identify every part and wire in rows 1-8 "
     "(resistor values, LED/diode direction, capacitors, jumpers). Use before powering a build and after the user changes parts.",
     "input_schema": {"type": "object", "properties": {}, "required": []}},
    {"name": "measure_pair", "description": "Re-measure between two test points with power off. Test points: 1L-8L, 1R-8R, P+, P-.",
     "input_schema": {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}, "required": ["a", "b"]}},
    {"name": "set_power", "description": "Switch the breadboard rails on (live) or off (edit). Going live is refused if the rails are shorted.",
     "input_schema": {"type": "object", "properties": {"state": {"type": "string", "enum": ["live", "edit"]}}, "required": ["state"]}},
    {"name": "read_voltages", "description": "With power on, read the voltage on all 16 sensed strips, the rail voltage and the supply current.",
     "input_schema": {"type": "object", "properties": {}, "required": []}},
]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Sensing breadboard client")
    ap.add_argument("--port", required=True)
    ap.add_argument("action", choices=["scan", "volts", "status", "live", "edit"])
    args = ap.parse_args()
    rig = Rig(args.port)
    res = {"scan": lambda: for_llm(rig.scan()), "volts": rig.volts, "status": rig.status, "live": rig.live, "edit": rig.edit}[args.action]()
    print(json.dumps(res, indent=2))
