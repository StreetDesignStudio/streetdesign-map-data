# Phase 2 baselines on the frozen test (label region only). Args: labeldir propsdir t2ndir out.json
# B1 rule proposals (propose + autoclass, unreviewed) through the same grouping as the labels.
# B2 Tile2Net zero-shot: crosswalk class p > 0.5, components of 50+ sq ft are crosswalks (area only: no bars, no stop bars).
import sys, os, json, glob, numpy as np, cv2
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'label'))
import finalize_g as F, score as S
from PIL import Image
from shapely.geometry import Polygon
ld, pd, td, out = sys.argv[1:5]; R0, R1 = F.R0, F.R1; rows = {'B1': [], 'B2': []}; per = {}
for f in sorted(glob.glob(f'{ld}/LA*.json')):
    T = json.load(open(f))
    if T.get('exclude'): continue
    jid = T['id']; P = json.load(open(f'{pd}/{jid}_2020.json'))['props']
    b1 = F.finalize(jid, P, {}, 'B1'); r1 = S.score(T, b1); rows['B1'].append(r1)
    m = np.asarray(Image.open(f'{td}/{jid}_xw.png')) > 127; m[:R0] = 0; m[R1:] = 0; m[:, :R0] = 0; m[:, R1:] = 0
    cs, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    b2 = {'elements': [], 'crosswalks': [{'poly': Polygon(c[:, 0]).buffer(0)} for c in cs if len(c) >= 3 and cv2.contourArea(c) * 0.0625 >= 50]}
    r2 = S.score(T, b2); rows['B2'].append({'xw': r2['xw']}); per[jid] = {'B1': r1, 'B2': r2['xw']}
res = {k: S.total(v)[1] for k, v in rows.items()}; tot = {k: S.total(v)[0] for k, v in rows.items()}
json.dump({'gates': res, 'totals': tot, 'per_chip': per}, open(out, 'w'), indent=1, default=str)
for k in res: print(k, json.dumps(tot[k]), json.dumps({a: (round(b, 3) if isinstance(b, float) else b) for a, b in res[k].items()}))
