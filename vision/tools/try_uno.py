"""try_uno.py [photo name part ...] : rerun the Arduino finder on the inputs saved by cache_uno.py.

For each photo: how many sockets lined up, and how far the sockets have moved from where the finder
put them when the cache was made (in socket pitches; under 0.3 is the same fit).
"""
import sys, glob, gzip, pickle, os, time, warnings
sys.path.insert(0, '.')
warnings.filterwarnings('ignore')
import cv2, numpy as np
import arduino

cache = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'unocache')
wanted = sys.argv[1:]
same = moved = gained = lost = 0
for path in sorted(glob.glob(os.path.join(cache, '*.pkl.gz'))):
    if wanted and not any(w in os.path.basename(path) for w in wanted):
        continue
    with gzip.open(path, 'rb') as f:
        d = pickle.load(f)
    scene = cv2.imdecode(d['scene_png'], cv2.IMREAD_COLOR)
    valid = cv2.imdecode(d['valid_png'], cv2.IMREAD_UNCHANGED)
    t = time.time()
    uno = arduino.find_uno(scene, valid, d['face_rect'], d['camera'])
    took = time.time() - t
    before = d['uno']
    if uno is None and before is None:
        note = 'none, as before'
        same += 1
    elif uno is None:
        note = 'LOST (was matched %d of %d)' % (before['matched'], before['visible'])
        lost += 1
    elif before is None:
        note = 'NEW: matched %d of %d' % (uno.matched, uno.visible)
        gained += 1
    else:
        shift = float(np.linalg.norm(uno.sockets - before['sockets'], axis=1).max() / arduino.P)
        note = 'matched %d of %d (was %d), sockets moved %.2f' % (uno.matched, uno.visible, before['matched'], shift)
        if shift < 0.3:
            same += 1
        else:
            moved += 1
            note += '  MOVED'
    print('%-26s %-9s %s  [%.1fs]' % (d['photo'].split('/')[-1], d['layout'], note, took), flush=True)
print('same %d, moved %d, new %d, lost %d' % (same, moved, gained, lost))
