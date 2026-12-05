"""sweep_uno.py : stress test of the Arduino finder on the inputs saved by cache_uno.py.

Each of its settings is moved in turn, and each photo is made darker, brighter, softer and coarser.
For every variation: on how many photos the Arduino is still found with its sockets where the
unmodified finder puts them (within 0.3 of a socket pitch).
"""
import sys, glob, gzip, pickle, os, warnings
sys.path.insert(0, '.')
warnings.filterwarnings('ignore')
import cv2, numpy as np
import arduino

cache = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'unocache')
photos = []
for path in sorted(glob.glob(os.path.join(cache, '*.pkl.gz'))):
    with gzip.open(path, 'rb') as f:
        d = pickle.load(f)
    d['scene'] = cv2.imdecode(d['scene_png'], cv2.IMREAD_COLOR)
    d['valid'] = cv2.imdecode(d['valid_png'], cv2.IMREAD_UNCHANGED)
    photos.append(d)


def run(change=None):
    out = {}
    for d in photos:
        scene = d['scene'] if change is None else change(d['scene'])
        out[d['photo']] = arduino.find_uno(scene, d['valid'], d['face_rect'], d['camera'])
    return out


def soft(img):
    return cv2.GaussianBlur(img, (0, 0), 1.2)


def coarse(img):
    h, w = img.shape[:2]
    small = cv2.resize(img, (int(w * 0.75), int(h * 0.75)), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)


base = run()
print('unmodified: found on %d of %d photos' % (sum(u is not None for u in base.values()), len(base)))


def report(label, got):
    same, problems = 0, []
    for photo, uno in got.items():
        ref = base[photo]
        if ref is None:
            same += uno is None
            continue
        name = photo.split('/')[-1]
        if uno is None:
            problems.append(name + ' lost')
            continue
        shift = float(np.linalg.norm(uno.sockets - ref.sockets, axis=1).max() / arduino.P)
        if shift < 0.3:
            same += 1
        else:
            problems.append('%s moved %.1f' % (name, shift))
    print('%-34s %2d of %d   %s' % (label, same, len(got), '; '.join(problems)), flush=True)


settings = [
    ('SOCKET_LEVELS', (20, 30, 40)), ('SOCKET_LEVELS', (30, 40, 50)), ('SOCKET_LEVELS', (25, 35, 45, 55)),
    ('SOCKET_LEVELS', (15, 25, 35, 45)), ('SOCKET_LEVELS', (20, 40)),
    ('SOCKET_SAME_MM', 0.7), ('SOCKET_SAME_MM', 1.3),
    ('UNO_STARTS', 2), ('UNO_STARTS', 4),
    ('MOUNT_HOLE_WORTH', 1), ('MOUNT_HOLE_WORTH', 3), ('MOUNT_HOLE_WORTH', 0),
    ('MIN_MATCHED_PINS', 14),
]
for name, value in settings:
    keep = getattr(arduino, name)
    setattr(arduino, name, value)
    report('%s = %s' % (name, value), run())
    setattr(arduino, name, keep)
for label, change in [
    ('darker (x0.8)', lambda img: cv2.convertScaleAbs(img, alpha=0.8)),
    ('brighter (x1.2)', lambda img: cv2.convertScaleAbs(img, alpha=1.2)),
    ('lower contrast (x0.7 + 40)', lambda img: cv2.convertScaleAbs(img, alpha=0.7, beta=40)),
    ('softer (blur 1.2 px)', soft),
    ('coarser (3/4 resolution)', coarse),
]:
    report(label, run(change))
