"""Run the sensing breadboard end to end through host/sbb.py: status, self-test, scan (in the form the AI receives),
power on, read voltages and current, power off. Usage: python protopilot_run.py COM4"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "host"))
import sbb  # noqa: E402

port = sys.argv[1]
out = {"port": port}
rig = sbb.Rig(port)
try:
    out["status"] = rig.status()
    out["selftest"] = rig.selftest()
    scan = rig.scan()
    out["scan_for_ai"] = sbb.for_llm(scan)
    out["scan_ms"] = scan.get("ms")
    if scan["rail_short"]:
        out["live"] = "skipped: the rails are shorted"
    else:
        out["live"] = rig.live()
        time.sleep(0.6)
        out["volts_live"] = rig.volts()
        out["status_live"] = rig.status()
        out["back_to_edit"] = rig.edit()
except Exception as e:                       # always leave the rails off
    out["error"] = repr(e)
    try:
        out["back_to_edit"] = rig.edit()
    except Exception as e2:
        out["edit_error"] = repr(e2)
out["events"] = rig.events
with open(os.path.join(HERE, "full_run_output.json"), "w") as f:
    json.dump(out, f, indent=2)
print(json.dumps(out, indent=2))
