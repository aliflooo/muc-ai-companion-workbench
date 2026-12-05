"""try_res.py [text ...] : run detect._resistor_pins as it now stands on every cached resistor (see cache_res.py)
and compare with the answer key. Arguments filter the photos by name."""
import sys, os, glob, gzip, pickle, types, warnings
sys.path.insert(0, '.')
warnings.filterwarnings('ignore')
import numpy as np
import detect

here = os.path.dirname(os.path.abspath(__file__))
filters = [a for a in sys.argv[1:] if not a.startswith('-')]
totals = {True: [0, 0], False: [0, 0]}
for path in sorted(glob.glob(os.path.join(here, 'rescache', '*.pkl.gz'))):
    name = os.path.basename(path)[:-len('.jpg.pkl.gz')]
    if filters and not any(f in name for f in filters):
        continue
    data = pickle.load(gzip.open(path, 'rb'))
    holes, masks = data['holes'], data['masks']
    if holes is None:
        print('%-18s no resistor was recognised; want %s' % (name, data['truth']))
        for pins in data['truth']:
            totals[True][1] += len(pins)
        continue
    where = {lab: holes.points[i] for i, lab in enumerate(holes.labels)}
    used = set()
    for call in data['calls']:
        part = types.SimpleNamespace(pins=[], notes=[])
        detect._resistor_pins(part, call['mask_pts'], masks, holes, call['seated'])
        got = [p.hole.label if p.hole is not None else None for p in part.pins]
        centre = call['mask_pts'].mean(axis=0)
        best, best_d = None, 1e9
        for k, pins in enumerate(data['truth']):
            if k in used or not all(p in where for p in pins):
                continue
            d = float(np.linalg.norm(np.mean([where[p] for p in pins], axis=0) - centre))
            if d < best_d:
                best, best_d = k, d
        if best is None or best_d > 6 * detect.P:
            print('%-18s extra resistor %s' % (name, got))
            continue
        used.add(best)
        want = data['truth'][best]
        hits = len(set(got) & set(want))
        totals[call['seated']][0] += hits
        totals[call['seated']][1] += len(want)
        flag = '' if hits == len(want) else '   <-- was %s' % call['got'] if got != call['got'] else '   <--'
        if hits == len(want) and got != call['got']:
            flag = '   (was %s)' % call['got']
        print('%-18s want %-14s got %-16s %d/%d%s' % (name, ' '.join(want), ' '.join(str(g) for g in got), hits, len(want), flag))
    for k, pins in enumerate(data['truth']):
        if k not in used:
            totals[True][1] += len(pins)
            print('%-18s want %-14s not recognised as a resistor' % (name, ' '.join(pins)))
print('seated %d/%d   long legs %d/%d' % (totals[True][0], totals[True][1], totals[False][0], totals[False][1]))
