"""cache_res.py [layout ...] : run the scanner on each photo once and save what the resistor rule is given,
so a new rule can be tried on every resistor in seconds (see try_res.py)."""
import sys, json, pickle, gzip, os
sys.path.insert(0, '.')
import cv2, numpy as np
import detect, capture

out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rescache')
os.makedirs(out_dir, exist_ok=True)
truth = json.load(open('truth.json', encoding='utf-8'))
wanted = sys.argv[1:] or list(truth)
calls, kept = [], {}
orig = detect._resistor_pins


def rec(part, mask_pts, masks, holes, seated=True):
    n = len(part.pins)
    orig(part, mask_pts, masks, holes, seated)
    calls.append({'mask_pts': mask_pts.copy(), 'seated': seated,
                  'got': [p.hole.label if p.hole is not None else None for p in part.pins[n:]]})
    kept['holes'] = holes


orig_fp = detect.find_parts


def fp(scene_img, *a, **k):
    kept['scene'] = scene_img
    out = orig_fp(scene_img, *a, **k)
    kept['masks'] = out[1]
    return out


detect._resistor_pins = rec
detect.find_parts = fp
for name in wanted:
    layout = truth[name]
    for photo in layout['photos']:
        calls.clear(); kept.clear()
        zoom = capture.photo_info(photo)['zoom']
        result, _ = detect.analyze(cv2.imread(photo), zoom=zoom, led_leg_mm=layout.get('led_leg_mm'))
        masks = kept['masks']
        keep = {k: masks[k] for k in ('face_light', 'face_bg_light', 'face_origin', 'colored', 'dark', 'hole_fill')}
        ok, jpg = cv2.imencode('.jpg', kept['scene'], [cv2.IMWRITE_JPEG_QUALITY, 92])
        data = {'photo': photo, 'layout': name, 'calls': list(calls), 'masks': keep, 'holes': kept.get('holes'),
                'scene_jpg': jpg, 'truth': [p['pins'] for p in layout['parts'] if p['type'] == 'resistor']}
        path = os.path.join(out_dir, os.path.basename(photo) + '.pkl.gz')
        with gzip.open(path, 'wb', compresslevel=1) as f:
            pickle.dump(data, f, protocol=4)
        print(photo, 'resistors seen:', [c['got'] for c in calls], 'want:', data['truth'], flush=True)
