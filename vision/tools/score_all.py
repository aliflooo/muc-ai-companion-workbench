"""Score every photo in truth.json, a few at a time, and keep each full result.

Run from workbench-vision:  tools/score_all.py OUT_DIR [processes] [only-text]
No more than 3 processes: scans slow each other down and six at once can run out of memory.
Each photo's result is written to OUT_DIR/<photo>.json, for comparing runs field by field.
"""
import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(".").resolve()
sys.path.insert(0, str(ROOT))


def one(job):
    import cv2
    import capture
    import detect
    import evaluate
    name, photo, led, parts, things, out = job
    cv2.setNumThreads(2)
    image = cv2.imread(str(ROOT / photo))
    zoom = capture.photo_info(ROOT / photo)["zoom"]
    t = time.perf_counter()
    scan = detect.scan(image, zoom=zoom, led_leg_mm=led)
    took = time.perf_counter() - t
    result = scan.result
    rows, extras = evaluate.score_photo(result, parts)
    hits = sum(h for _, _, h in rows)
    pins = sum(len(want["pins"]) for want, _, _ in rows)
    lines = [f"{photo}: {hits}/{pins} pins  ({took:.1f} s)"]
    for want, got, h in rows:
        if h == len(want["pins"]):
            continue
        found = " -> ".join(got["pins"]) if got else "not found"
        lines.append(f"    {want['type']:9} want {' -> '.join(want['pins']):22} got {found}")
    for got in extras:
        lines.append(f"    extra {got['type']:9} {' -> '.join(got['pins'])}")
    for p in result.get("loose", []):
        lines.append(f"    loose {p['type']:9} {p['color']:7} " + " -> ".join(x["target"] for x in p["pins"]))
    line, found, wanted = evaluate.things_line(result, things)
    if line:
        lines.append(line)
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / (Path(photo).stem + ".json")).write_text(json.dumps(result, indent=1, sort_keys=True))
    return name, hits, pins, lines, took, found, wanted


if __name__ == "__main__":
    out = sys.argv[1]
    procs = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    only = sys.argv[3] if len(sys.argv) > 3 else ""
    truth = json.loads((ROOT / "truth.json").read_text())
    jobs = [(name, photo, layout.get("led_leg_mm"), layout["parts"], layout.get("things"), out)
            for name, layout in truth.items() for photo in layout["photos"] if only in photo]
    t = time.time()
    with Pool(procs) as pool:
        done = pool.map(one, jobs, chunksize=1)
    hits = sum(d[1] for d in done)
    pins = sum(d[2] for d in done)
    Path(out, "lines.txt").write_text("\n".join("\n".join(d[3]) for d in done) + "\n")
    for d in done:
        print(d[3][0] + "".join("  |" + line[3:] for line in d[3][1:] if line.startswith("    things ")))
    print(f"TOTAL {hits}/{pins} pins, {sum(d[5] for d in done)}/{sum(d[6] for d in done)} things on the desk   "
          f"{len(done)} photos in {time.time() - t:.0f} s")
