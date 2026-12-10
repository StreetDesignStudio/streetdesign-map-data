# Export the training set for the GPU runs: chips + class masks from the labels.
# mask: 0 background, 1 crosswalk bar (XB), 2 crosswalk edge line (XL), 3 stop bar (SB), 255 ignore
# (outside the 200 ft label region, and elements marked hidden). Test and held-out chips go as images only (scored locally).
# usage: python3 export.py chipdir sample.json[,sample2.json] trainlabels outdir
import json, os, sys, shutil, cv2, numpy as np
cd, sp, tl, od = sys.argv[1:5]; R0, R1 = 240, 1040; C = {'XB': 1, 'XL': 2, 'SB': 3}
os.makedirs(f'{od}/img', exist_ok=True); os.makedirs(f'{od}/mask', exist_ok=True)
S = []
for q in sp.split(','):
    s = json.load(open(q)); S += s if isinstance(s, list) else next(v for v in s.values() if isinstance(v, list))
split = {}
for j in S:
    i = str(j['id']); f = f'{cd}/{i}_2020.jpg'
    if not os.path.exists(f): continue
    if j['split'] in ('train', 'val'):
        p = f'{tl}/{i}.json'
        if not os.path.exists(p): continue
        L = json.load(open(p))
        if L.get('exclude'): continue
        m = np.full((1280, 1280), 255, np.uint8); m[R0:R1, R0:R1] = 0
        for cls in ('XL', 'XB', 'SB'):
            for e in L['elements']:
                if e['cls'] == cls: cv2.fillPoly(m, [np.round(np.array(e['poly'])).astype(np.int32)], 255 if e.get('state') == 'hidden' else C[cls])
        m[:R0] = 255; m[R1:] = 255; m[:, :R0] = 255; m[:, R1:] = 255
        cv2.imwrite(f'{od}/mask/{i}.png', m)
    shutil.copy(f, f'{od}/img/{i}.jpg'); split.setdefault(j['split'], []).append(i)
json.dump(split, open(f'{od}/splits.json', 'w'))
print({k: len(v) for k, v in split.items()})
