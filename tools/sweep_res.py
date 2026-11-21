"""sweep_res.py : how many trimmed resistor ends still read right when each setting of the lead rule is moved off
its value, and when the body's outline is turned or shifted. Shows how much room each setting has."""
import sys, os, glob, gzip, pickle, types, warnings
sys.path.insert(0, '.')
warnings.filterwarnings('ignore')
import numpy as np
import detect

here = os.path.dirname(os.path.abspath(__file__))
cases = []
for path in sorted(glob.glob(os.path.join(here, 'rescache', '*.pkl.gz'))):
    data = pickle.load(gzip.open(path, 'rb'))
    if data['holes'] is None or not any(c['seated'] for c in data['calls']):
        continue
    holes, masks = data['holes'], data['masks']
    masks = {k: masks[k] for k in ('face_light', 'face_origin', 'colored', 'dark', 'hole_fill', 'face_bg_light')}
    where = {lab: holes.points[i] for i, lab in enumerate(holes.labels)}
    for call in data['calls']:
        centre = call['mask_pts'].mean(axis=0)
        want = min((t for t in data['truth'] if all(p in where for p in t)),
                   key=lambda t: np.linalg.norm(np.mean([where[p] for p in t], axis=0) - centre))
        cases.append((os.path.basename(path).split('.')[0], call['mask_pts'], masks, holes, want))
print(len(cases), 'resistors,', 2 * len(cases), 'ends')


def run(turn=0.0, shift=(0.0, 0.0), names=False):
    right, wrong = 0, []
    for name, pts, masks, holes, want in cases:
        masks.pop('hole_zone', None)
        centre = pts.mean(axis=0)
        t = np.radians(turn)
        rot = np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]], dtype=np.float32)
        moved = ((pts - centre) @ rot.T + centre + np.array(shift, dtype=np.float32) * detect.P).astype(np.float32)
        part = types.SimpleNamespace(pins=[], notes=[])
        detect._resistor_pins(part, moved, masks, holes, True)
        got = [p.hole.label if p.hole is not None else None for p in part.pins]
        hits = len(set(got) & set(want))
        right += hits
        if hits < len(want):
            wrong.append('%s %s->%s' % (name, '/'.join(want), '/'.join(str(g) for g in got)))
    return right, wrong


base, _ = run()
print('as set: %d' % base)
for name, values in [('LEAD_RIDGE_SEEN', (8.0, 10.0, 14.0, 16.0, 20.0)), ('LEAD_RIDGE_ASIDE', (0.2, 0.3)),
                     ('LEAD_HOLE_ZONE', (0.25, 0.35)), ('LEAD_BREAK', (0.25, 0.45)), ('LEAD_ON_LINE', (0.3, 0.4, 0.45)),
                     ('LEAD_RUNS_ON', (0.6, 0.65, 0.85, 0.9)), ('LEAD_COVERS_HOLE', (0.55, 0.6, 0.7, 0.75)),
                     ('LEAD_BOTH_SIGNS', (0.35, 0.4, 0.5, 0.55, 2.0)), ('LEAD_TURN', (35, 55)), ('LEAD_SHIFT', (0.3, 0.5)),
                     ('LEAD_FITTED', (30.0, 100.0)), ('LEAD_PAST_BODY', (0.2, 0.4)), ('LEAD_STARTS_WITHIN', (0.4, 0.8))]:
    keep = getattr(detect, name)
    for v in values:
        setattr(detect, name, v)
        right, wrong = run()
        print('%-18s %-5s (set %s): %d   %s' % (name, v, keep, right, '; '.join(wrong)))
    setattr(detect, name, keep)
for turn in (-10, -6, 6, 10):
    right, wrong = run(turn=turn)
    print('outline turned %+d deg: %d   %s' % (turn, right, '; '.join(wrong)))
for shift in ((0.15, 0), (-0.15, 0), (0, 0.15), (0, -0.15)):
    right, wrong = run(shift=shift)
    print('outline shifted %s pitches: %d   %s' % (shift, right, '; '.join(wrong)))
