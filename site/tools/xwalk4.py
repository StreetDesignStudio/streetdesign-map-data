"""Crosswalk reader v4 (straightened leg frame from legframe.py, paint mask from xwalk3.py).
Close paint along s (3 ft), keep bar components (5-22 ft along s, 0.8-3.6 ft across), RANSAC a line through bar
centres s = a + b*off (skew), >= 4 bars, nearest the junction first. Edges from bar ends, lateral span from bars.
Regularize: parallel edges, width rounded to whole ft (>= 10), ends on the curb offsets."""
import sys, json, numpy as np
from scipy import ndimage
site = sys.argv[1]; R = 0.2
FR = json.load(open(f'/home/user/prepilot/{site}_frames.json')); rng = np.random.default_rng(1); out = []
for F in FR:
    li = F['leg']; paint = np.load(f'/home/user/prepilot/xw/{site}_L{li}_paint.npy') > 0.5
    lft, rgt = F['curb_left'], F['curb_right']; offs = np.arange(rgt + 0.5, lft - 0.5, R)[:paint.shape[0]]; ss = np.arange(paint.shape[1]) * R
    pc = ndimage.binary_closing(paint, structure=np.ones((1, 15)))
    pc = ndimage.binary_opening(pc, structure=np.ones((2, 1)))
    lab, n = ndimage.label(pc); bars = []
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        m = lab[sl] == k; h = (sl[0].stop - sl[0].start) * R; w = (sl[1].stop - sl[1].start) * R
        if 5 <= w <= 35 and 0.6 <= h <= 3.6 and m.mean() > 0.5:
            bars.append({'o': float(offs[sl[0]].mean()), 's0': float(ss[sl[1].start]), 's1': float(ss[sl[1].stop - 1]), 'h': h})
    found = []; pool = list(range(len(bars)))
    for _ in range(4):
        if len(pool) < 4: break
        B = np.array([[bars[i]['o'], (bars[i]['s0'] + bars[i]['s1']) / 2] for i in pool]); best = None
        for _ in range(3000):
            i, j = rng.choice(len(pool), 2, replace=False)
            if abs(B[i, 0] - B[j, 0]) < 3: continue
            b = (B[j, 1] - B[i, 1]) / (B[j, 0] - B[i, 0])
            if abs(b) > 1.5: continue
            a = B[i, 1] - b * B[i, 0]; inl = np.abs(B[:, 1] - (a + b * B[:, 0])) < 2.5
            rows = len(set(np.round(B[inl, 0] / 3)))
            score = rows - 0.002 * a
            if rows >= 4 and (best is None or score > best[0]): best = (score, a, b, inl)
        if best is None: break
        _, a, b, inl = best; sel = [pool[i] for i in np.where(inl)[0]]
        o = np.array([bars[i]['o'] for i in sel]); s0 = np.array([bars[i]['s0'] for i in sel]); s1 = np.array([bars[i]['s1'] for i in sel])
        A_ = np.vstack([np.ones_like(o), o]).T; c0 = np.linalg.lstsq(A_, s0, rcond=None)[0]; c1 = np.linalg.lstsq(A_, s1, rcond=None)[0]
        bb = (c0[1] + c1[1]) / 2; near = float(np.median(s0 - bb * o)); far = float(np.median(s1 - bb * o))
        oo = np.sort(o); gaps = np.diff(oo)
        found.append({'n_bars': len(sel), 'skew_b': float(bb), 'near': near, 'far': far, 'raw_width': far - near,
                      'off_min': float(oo[0]), 'off_max': float(oo[-1]), 'bar_pitch': float(np.median(gaps[gaps > 1.5])) if (gaps > 1.5).any() else None,
                      'bar_h': float(np.median([bars[i]['h'] for i in sel])), 'bar_o': sorted(o.tolist()), 'resid_sd': float(np.std(np.r_[s0 - (near + bb * o), s1 - (far + bb * o)]))})
        pool = [p for p in pool if p not in sel]
    found.sort(key=lambda x: x['near'])
    found = [x for x in found if x['n_bars'] >= 5 and (x['bar_pitch'] is None or x['bar_pitch'] < 12)]
    for x in found:
        k = np.sqrt(1 + x['skew_b'] ** 2); x['width_perp_raw'] = x['raw_width'] / k
        x['width'] = max(10.0, float(np.round(x['width_perp_raw']))); mid = (x['near'] + x['far']) / 2
        x['near_r'], x['far_r'] = mid - x['width'] * k / 2, mid + x['width'] * k / 2
        x['covers'] = (x['off_max'] - x['off_min']) / (lft - rgt)
    out.append({'leg': li, 'name': F['name'], 'curb_left': lft, 'curb_right': rgt, 'n_bars': len(bars), 'crosswalks': found})
    print(li, F['name'], 'bars', len(bars))
    for x in found: print('   near %.1f far %.1f w %.1f->%.0f skew %.3f bars %d off %.1f..%.1f covers %.2f pitch %s sd %.2f' % (x['near'], x['far'], x['width_perp_raw'], x['width'], x['skew_b'], x['n_bars'], x['off_min'], x['off_max'], x['covers'], x['bar_pitch'] and round(x['bar_pitch'], 1), x['resid_sd']))
json.dump(out, open(f'/home/user/prepilot/{site}_xw4.json', 'w'))
