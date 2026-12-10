# Read paint colour of labeled elements from the image (seg, ladder and xbpt elements come out white by default).
# yellowness y = (R+G)/2 - B; dy = median y inside the element minus median y in a 2 ft ring around it.
# dl = the same for brightness (R+G+B)/3. White paint rises far more in brightness than in yellowness.
# One crosswalk keeps one colour: its members take the crosswalk median. Yellow if dy >= 8 and dy >= 0.45 dl
# (calibrated on 141 train/val chips against labeler notes: whites dy/dl 0.05-0.2, yellows 0.5-1.0).
# usage: python3 paintcolor.py chipdir labeldir_in labeldir_out
import json, os, sys, cv2, numpy as np

def dy(Y, e, V):
    p = np.array(e['poly'], np.int32); m = np.zeros(Y.shape, np.uint8); cv2.fillPoly(m, [p], 1)
    if m.sum() < 6: return None
    r = cv2.dilate(m, np.ones((17, 17), np.uint8)) - cv2.dilate(m, np.ones((3, 3), np.uint8))
    return [float(np.median(A[m > 0]) - np.median(A[r > 0])) for A in (Y, V)]

if __name__ == '__main__':
    cd, li, lo = sys.argv[1:4]; os.makedirs(lo, exist_ok=True); ch = 0
    for f in sorted(os.listdir(li)):
        if not f.endswith('.json'): continue
        L = json.load(open(f'{li}/{f}')); im = cv2.imread(f"{cd}/{L['id']}_{L['year']}.jpg")
        if im is not None and not L.get('exclude'):
            im = im.astype(np.float32); Y = (im[..., 2] + im[..., 1]) / 2 - im[..., 0]; V = im.mean(2)
            d = [dy(Y, e, V) for e in L['elements']]
            for x in L['crosswalks']:
                v = [d[i] for i in x['members'] if d[i] is not None]
                for i in x['members']: d[i] = list(map(float, np.median(v, 0))) if v else None
            for e, v in zip(L['elements'], d):
                e['dy'] = None if v is None else [round(t, 1) for t in v]
                if v is not None and e['cls'] in ('XB', 'XL'):  # stop bars stay white (rule C1)
                    c = 'yellow' if v[0] >= 8 and v[0] >= 0.45 * v[1] else 'white'
                    if c != e['color']: e['color_label'] = e['color']; e['color'] = c; ch += 1
            L['paintcolor'] = 'paintcolor.py v1'
        json.dump(L, open(f'{lo}/{f}', 'w'))
    print('colour changed', ch)
