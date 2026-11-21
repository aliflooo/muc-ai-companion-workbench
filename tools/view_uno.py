"""view_uno.py <photo name part> <out.png> : draw the Arduino fit on a photo cached by cache_uno.py.

Yellow circles: the socket-like dots the finder starts from. Green crosses with names: where it now puts
each socket. Red crosses: where it put them when the cache was made.
"""
import sys, glob, gzip, pickle, os, warnings
sys.path.insert(0, '.')
warnings.filterwarnings('ignore')
import cv2, numpy as np
import arduino

cache = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'unocache')
path = [p for p in sorted(glob.glob(os.path.join(cache, '*.pkl.gz'))) if sys.argv[1] in os.path.basename(p)][0]
with gzip.open(path, 'rb') as f:
    d = pickle.load(f)
scene = cv2.imdecode(d['scene_png'], cv2.IMREAD_COLOR)
valid = cv2.imdecode(d['valid_png'], cv2.IMREAD_UNCHANGED)
gray = cv2.cvtColor(scene, cv2.COLOR_BGR2GRAY)
fx0, fy0, fx1, fy1 = d['face_rect']
m = int(1.5 * arduino.MM)
board_area = (slice(max(0, fy0 - m), fy1 + m), slice(max(0, fx0 - m), fx1 + m))
dots = arduino._socket_dots(gray, valid > 0, board_area)
uno = arduino.find_uno(scene, valid, d['face_rect'], d['camera'])
view = scene.copy()
for x, y in dots:
    cv2.circle(view, (int(x), int(y)), 9, (0, 255, 255), 1)
points = [dots]
if d['uno'] is not None:
    for x, y in d['uno']['sockets']:
        cv2.drawMarker(view, (int(x), int(y)), (0, 0, 255), cv2.MARKER_TILTED_CROSS, 10, 1)
    points.append(d['uno']['sockets'])
if uno is not None:
    for name, (x, y) in zip(uno.names, uno.sockets):
        cv2.drawMarker(view, (int(x), int(y)), (0, 255, 0), cv2.MARKER_CROSS, 12, 1)
        cv2.putText(view, name, (int(x) - 12, int(y) - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 255, 0), 1, cv2.LINE_AA)
    points = [uno.sockets] + points[1:]
    print(d['photo'], 'matched', uno.matched, 'of', uno.visible, '; dots', len(dots))
else:
    print(d['photo'], 'not found; dots', len(dots))
focus = np.vstack(points[:2]) if len(points) > 1 else points[0]
pad = int(12 * arduino.MM)
x0, y0 = np.maximum(focus.min(axis=0).astype(int) - pad, 0)
x1, y1 = focus.max(axis=0).astype(int) + pad
cv2.imwrite(sys.argv[2], cv2.resize(view[y0:y1, x0:x1], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
