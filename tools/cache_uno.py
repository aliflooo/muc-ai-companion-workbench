"""cache_uno.py [layout ...] : save what the Arduino finder is given on each photo, and what it found,
so a change to it can be tried on every photo in seconds (see try_uno.py)."""
import sys, json, pickle, gzip, os
sys.path.insert(0, '.')
import cv2
import detect, capture, arduino

out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'unocache')
os.makedirs(out_dir, exist_ok=True)
truth = json.load(open('truth.json', encoding='utf-8'))
wanted = sys.argv[1:] or list(truth)
kept = {}
orig = arduino.find_uno


class Enough(Exception):
    pass


def rec(scene_img, valid, face_rect, camera):
    kept.update(scene=scene_img, valid=valid, face_rect=face_rect, camera=camera)
    kept['uno'] = orig(scene_img, valid, face_rect, camera)
    raise Enough


arduino.find_uno = rec
for name in wanted:
    layout = truth[name]
    for photo in layout['photos']:
        kept.clear()
        zoom = capture.photo_info(photo)['zoom']
        try:
            detect.analyze(cv2.imread(photo), zoom=zoom, led_leg_mm=layout.get('led_leg_mm'))
        except Enough:
            pass
        uno = kept['uno']
        ok, png = cv2.imencode('.png', kept['scene'])
        ok, valid_png = cv2.imencode('.png', kept['valid'])
        data = {'photo': photo, 'layout': name, 'scene_png': png, 'valid_png': valid_png,
                'face_rect': kept['face_rect'], 'camera': kept['camera'],
                'uno': None if uno is None else {'sockets': uno.sockets, 'affine': uno.affine,
                                                 'matched': uno.matched, 'visible': uno.visible},
                'pins': [x for p in layout['parts'] for x in p['pins'] if x.startswith('uno:')]}
        with gzip.open(os.path.join(out_dir, os.path.basename(photo) + '.pkl.gz'), 'wb', compresslevel=1) as f:
            pickle.dump(data, f, protocol=4)
        print(photo, 'none' if uno is None else 'matched %d of %d' % (uno.matched, uno.visible), flush=True)
