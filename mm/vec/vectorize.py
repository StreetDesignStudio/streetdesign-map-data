# Vector stage v1: probability maps -> elements -> crosswalks (grouping of finalize_g.py) -> label json, scored like the labels.
# Per class: p >= threshold, components, minimum-area rectangle. Line classes (XL, SB) whose component is not a straight
# strip (fill of its rectangle < 0.75: corners of box crosswalks, bent stop lines) are split into straight lines by
# sequential RANSAC on the skeleton (runs >= 4 ft, gaps <= 1.5 ft); width from the distance transform.
# Bars (XB) and edge lines (XL) grouped apart are merged into one ladder when the XL lines run along the bar ends.
# usage: python3 vectorize.py preddir ids.txt outdir [tXB tXL tSB]   (pred png: BGR = SB, XL, XB, offset 200 px)
import json, os, sys, cv2, numpy as np
from skimage.morphology import skeletonize
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'label')); import finalize_g as F
from shapely.geometry import MultiPoint
OFF, RES = 200, 0.25; MINA = {'XB': 1.5, 'XL': 2.0, 'SB': 2.0}  # min area sq ft

def rect(c, ang, L, W):
    u = np.array([np.cos(np.radians(ang)), np.sin(np.radians(ang))]); nn = np.array([-u[1], u[0]])
    return [(c + su * L / 2 * u + sn * W / 2 * nn).tolist() for su, sn in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

def split_lines(mask, rng):  # straight lines in a component: [(centre, angle, length px, width px)]
    dt = cv2.distanceTransform(mask, cv2.DIST_L2, 3); sk = np.argwhere(skeletonize(mask > 0))[:, ::-1].astype(float); out = []
    while len(sk) >= 16:
        best = None
        for _ in range(150):
            a, b = sk[rng.integers(len(sk), size=2)]; d = b - a; n = np.hypot(*d)
            if n < 4: continue
            u = d / n; r = np.abs((sk - a) @ np.array([-u[1], u[0]])); k = (r < 1.5).sum()
            if best is None or k > best[0]: best = (k, a, u)
        if best is None: break
        _, a, u = best; inl = np.abs((sk - a) @ np.array([-u[1], u[0]])) < 1.5; t = (sk[inl] - a) @ u; o = np.argsort(t); ts = t[o]
        cuts = np.r_[0, np.nonzero(np.diff(ts) > 6)[0] + 1, len(ts)]; i = int(np.argmax(np.diff(cuts)))
        run = sk[inl][o][cuts[i]:cuts[i + 1]]
        if len(run) < 16: break
        c = run.mean(0); _, _, vt = np.linalg.svd(run - c); u = vt[0]; tt = (run - c) @ u
        w = 2 * float(np.median(dt[run[:, 1].astype(int), run[:, 0].astype(int)]))
        out.append((c + u * (tt.max() + tt.min()) / 2, float(np.degrees(np.arctan2(u[1], u[0]))), tt.max() - tt.min() + w, max(w, 2.0)))
        seg = np.abs((sk - c) @ np.array([-u[1], u[0]])) < w / 2 + 2; along = ((sk - c) @ u >= tt.min() - w) & ((sk - c) @ u <= tt.max() + w)
        sk = sk[~(seg & along)]
    return out

def elements(p, cls, t):
    m = (p >= t).astype(np.uint8); n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8); out = []
    for i in range(1, n):
        if st[i, 4] * RES * RES < MINA[cls]: continue
        ys, xs = np.nonzero(lab[st[i, 1]:st[i, 1] + st[i, 3], st[i, 0]:st[i, 0] + st[i, 2]] == i)
        pts = np.c_[xs + st[i, 0], ys + st[i, 1]].astype(np.float32)
        (cx, cy), (w, h), a = cv2.minAreaRect(pts); L, W = max(w, h) + 1, min(w, h) + 1; ang = a if w >= h else a + 90
        conf = round(float(p[lab == i].mean()) / 255, 3); parts = [(np.array([cx, cy]), ang, L, W)]
        if cls != 'XB' and st[i, 4] < 0.75 * L * W:
            x0, y0 = st[i, 0] - 2, st[i, 1] - 2; sub = np.pad((lab[st[i, 1]:st[i, 1] + st[i, 3], st[i, 0]:st[i, 0] + st[i, 2]] == i).astype(np.uint8), 2)
            parts = [(c + [x0, y0], a2, L2, W2) for c, a2, L2, W2 in split_lines(sub, np.random.default_rng(i))] or parts
        for c, a2, L2, W2 in parts:
            c = np.asarray(c, float) + OFF
            out.append({'cls': cls, 'color': 'white', 'cx': float(c[0]), 'cy': float(c[1]), 'ang': float(a2), 'L': L2 * RES, 'W': W2 * RES, 'poly': rect(c, a2, L2, W2), 'conf': conf})
    return out

def vectorize(png, jid, th):
    q = cv2.imread(png); P = []
    for ch, cls in ((2, 'XB'), (1, 'XL'), (0, 'SB')): P += elements(q[..., ch].astype(np.float32), cls, th[cls] * 255)
    for k, e in enumerate(P): e['k'] = k
    L = F.finalize(jid, P, {}, 'model')
    for e in L['elements']: e['conf'] = P[e['k']]['conf']
    E, X = L['elements'], L['crosswalks']; hull = lambda x: MultiPoint([q for m in x['members'] for q in E[m]['poly']]).convex_hull
    bars = [x for x in X if x['style'] == 'continental']; lines = [x for x in X if x['style'] == 'two-line']; gone = set()
    for b in bars:  # ladder = bar group plus the line group that covers its bar ends
        hb = hull(b)
        for l in lines:
            if id(l) in gone: continue
            if hull(l).buffer(8).contains(hb.centroid) and hb.intersection(hull(l)).area > 0.5 * hb.area:
                b['members'] += l['members']; b['style'] = 'ladder'; gone.add(id(l))
    L['crosswalks'] = [x for x in X if id(x) not in gone]
    return L

if __name__ == '__main__':
    pd, ids, od = sys.argv[1], open(sys.argv[2]).read().split(), sys.argv[3]; os.makedirs(od, exist_ok=True)
    t = [float(v) for v in sys.argv[4:7]] if len(sys.argv) > 6 else [0.5, 0.5, 0.5]; th = dict(zip(('XB', 'XL', 'SB'), t))
    for j in ids: json.dump(vectorize(f'{pd}/{j}.png', j, th), open(f'{od}/{j}.json', 'w'))
