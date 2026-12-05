"""Compare two scoring runs result by result: tools/compare_runs.py DIR_A DIR_B [key-to-ignore ...]"""
import json, sys
from pathlib import Path

a, b = Path(sys.argv[1]), Path(sys.argv[2])
ignore = set(sys.argv[3:])

def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in ignore}
    if isinstance(x, list):
        return [strip(v) for v in x]
    return x

same = 0
names = sorted(p.name for p in a.glob("*.json"))
for name in names:
    if not (b / name).exists():
        print("MISSING", name); continue
    ra, rb = strip(json.loads((a / name).read_text())), strip(json.loads((b / name).read_text()))
    if ra == rb:
        same += 1
        continue
    print("DIFFERENT", name)
    def ends(r):
        return sorted(f"{p['type']} {p['color']}: " + " -> ".join(x.get('hole') or x.get('pin') or x['target'] for x in p['pins']) for g in ('parts', 'loose') for p in r.get(g, []))
    ea, eb = ends(ra), ends(rb)
    for line in sorted(set(ea) - set(eb)): print("    -", line)
    for line in sorted(set(eb) - set(ea)): print("    +", line)
    if ea == eb: print("    (same parts and ends; other fields differ)")
print(f"{same} of {len(names)} identical")
