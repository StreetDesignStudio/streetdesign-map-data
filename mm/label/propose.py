# SAM-assisted label proposals for one chip. propose(chip_jpg, sam_predictor) -> list of elements (pixel coords, 0.25 ft/px)
import numpy as np, cv2
from scipy.ndimage import median_filter
RES = 0.25
def paint_masks(a):
    L = a.mean(2); bg = cv2.medianBlur(L.astype(np.uint8), 41).astype(float); S = a.max(2) - a.min(2)
    R, G, B = a[..., 0], a[..., 1], a[..., 2]
    sh = bg < 90  # in shadow paint is dark in absolute terms: use contrast to the local background
    white = np.where(sh, (L > bg * 1.3 + 6) & (S < 40), (L > bg + 20) & (S < 45) & (L > 110))
    yellow = np.where(sh, (R > bg * 1.15) & (G > 0.75 * R) & (B < 0.8 * R) & (R - B > 18), (R > bg + 10) & (G > 0.75 * R) & (B < 0.78 * R) & (R - B > 35))
    return white, yellow
def comps(m):
    m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    for i in range(1, n):
        if st[i, 4] * RES * RES < 1.5: continue
        ys, xs = np.nonzero(lab[st[i, 1]:st[i, 1] + st[i, 3], st[i, 0]:st[i, 0] + st[i, 2]] == i)
        pts = np.c_[xs + st[i, 0], ys + st[i, 1]].astype(np.float32)
        (cx, cy), (w, h), ang = cv2.minAreaRect(pts)
        L, W = max(w, h) * RES, min(w, h) * RES
        if W > 4.5 or L > 160:
            sub = np.zeros((st[i, 3] + 2, st[i, 2] + 2), np.uint8); sub[ys + 1, xs + 1] = 255
            hl = cv2.HoughLinesP(cv2.ximgproc.thinning(sub), 1, np.pi / 360, 30, minLineLength=40, maxLineGap=6)
            segs = sorted([l[0] + [st[i, 0] - 1, st[i, 1] - 1] * 2 for l in (hl.reshape(-1, 1, 4) if hl is not None else [])], key=lambda s: -np.hypot(s[2] - s[0], s[3] - s[1]))
            kept = []
            def dseg(p, s):
                a, b = np.array(s[:2], float), np.array(s[2:], float); t = np.clip(np.dot(p - a, b - a) / max(np.dot(b - a, b - a), 1e-9), 0, 1)
                return np.linalg.norm(p - (a + t * (b - a)))
            for sg in segs:
                if not any(dseg(np.array(sg[:2], float), k) < 4 and dseg(np.array(sg[2:], float), k) < 4 for k in kept): kept.append(sg)
            for x1, y1, x2, y2 in kept:
                Lh = np.hypot(x2 - x1, y2 - y1) * RES
                yield None, ((x1 + x2) / 2, (y1 + y2) / 2, Lh, 1.0, np.degrees(np.arctan2(y2 - y1, x2 - x1)))
            continue
        a = np.radians(ang if w >= h else ang + 90); n = np.array([-np.sin(a), np.cos(a)])
        if L >= 8 and 1.4 < W <= 4.5:  # two parallel lines merged (double yellow, double white): one line per across-profile peak
            o = (pts - [cx, cy]) @ n; hst, ed = np.histogram(o, bins=np.arange(o.min(), o.max() + 1.01, 1.0))
            pk = [i for i in range(len(hst)) if hst[i] >= max(hst) * 0.5 and (i == 0 or hst[i] >= hst[i - 1]) and (i == len(hst) - 1 or hst[i] > hst[i + 1])]
            pk = [i for j, i in enumerate(pk) if j == 0 or i - pk[j - 1] >= 3]
            gap = min(hst[pk[0]:pk[-1] + 1]) if len(pk) >= 2 else max(hst)
            if len(pk) >= 2 and (ed[pk[-1]] - ed[pk[0]]) * RES >= 0.6 and gap < 0.3 * min(hst[i] for i in pk):  # a real gap between the stripes
                for i in pk: yield None, (cx + n[0] * (ed[i] + 0.5), cy + n[1] * (ed[i] + 0.5), L, 0.5, np.degrees(a))
                continue
        yield pts, (cx, cy, L, W, ang if w >= h else ang + 90)
def guess(L, W, fill):
    if 1.2 <= L < 3.5 and 0.4 <= W <= 1.5 and fill > 0.6: return 'dash'
    if 0.6 <= W <= 3.6 and 3.5 <= L <= 45 and fill > 0.55: return 'bar_or_stop'
    if (W <= 1.4 and L >= 8 and fill > 0.5) or (W <= 2.6 and L > 30 and fill > 0.4): return 'line'
    return 'other'
def propose(img, pred=None, ways=None):
    a = np.asarray(img, float); white, yellow = paint_masks(a); out = []
    if pred is not None: pred.set_image(np.asarray(img))
    for col, m in (('white', white), ('yellow', yellow)):
        for pts, (cx, cy, L, W, ang) in comps(m):
            fill = len(pts) * RES * RES / max(L * W, 0.01) if pts is not None else 1.0
            e = {'k': len(out), 'color': col, 'cx': float(cx), 'cy': float(cy), 'L': round(L, 2), 'W': round(W, 2), 'ang': round(float(ang), 1), 'fill': round(fill, 2), 'guess': guess(L, W, fill)}
            box = cv2.boxPoints(((cx, cy), (L / RES, W / RES), ang)); e['poly'] = box.round(1).tolist()
            if pts is None: e['guess'] = 'line'; e['src'] = 'split'
            if pred is not None and e['guess'] == 'bar_or_stop':
                x0, y0 = box.min(0) - 3; x1, y1 = box.max(0) + 3
                ms, sc, _ = pred.predict(box=np.array([x0, y0, x1, y1]), multimask_output=False)
                cs, _ = cv2.findContours(ms[0].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                if cs:
                    c = max(cs, key=cv2.contourArea); (sx, sy), (sw, sh), sa = cv2.minAreaRect(c.astype(np.float32))
                    e.update(sam=round(float(sc[0]), 3), sam_L=round(max(sw, sh) * RES, 2), sam_W=round(min(sw, sh) * RES, 2),
                             sam_poly=cv2.approxPolyDP(c, 1.0, True)[:, 0].tolist())
            out.append(e)
    import rules
    return rules.apply(out, ways)
