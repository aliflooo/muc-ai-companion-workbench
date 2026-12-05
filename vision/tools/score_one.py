"""score_one.py <layout> <photo> [variant dir] : score one photo against a layout's key, optionally with another copy of the code."""
import sys, json, os, warnings
if len(sys.argv) > 3:
    sys.path.insert(0, os.path.abspath('src'))
    sys.path.insert(0, sys.argv[3])
sys.path.insert(1 if len(sys.argv) > 3 else 0, '.')
warnings.filterwarnings('ignore')
import cv2, capture, detect, evaluate
truth = json.load(open('truth.json', encoding='utf-8'))
layout, photo = sys.argv[1], sys.argv[2]
result, _ = detect.analyze(cv2.imread(photo), zoom=capture.photo_info(photo)['zoom'], led_leg_mm=truth[layout].get('led_leg_mm'))
rows, extras = evaluate.score_photo(result, truth[layout]['parts'])
print(photo, 'with', os.path.dirname(os.path.abspath(detect.__file__)))
print('  ', sum(h for _, _, h in rows), 'of', sum(len(w['pins']) for w, _, _ in rows), '; arduino', result.get('arduino'))
for want, got, h in rows:
    if h != len(want['pins']):
        print('   want', want['pins'], 'got', got['pins'] if got else None)
for got in extras:
    print('   extra', got['type'], got['pins'])
print('   loose', [(p['color'], [x['target'] for x in p['pins']]) for p in result.get('loose', [])])
