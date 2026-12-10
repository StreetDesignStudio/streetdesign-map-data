"""Citywide crosswalk + stop bar reader (LA City). One cell = mosaic of LARIAC 2020 z21 tiles + curb lines + junction legs.
Steps per cell: (1) datum: shift of the drawn curb onto the aerial by edge strength (grid search around the prior);
(2) per junction node and leg: straight leg frame from the shifted curb (RANSAC on both sides), straightened paint mask;
(3) continental bars -> RANSAC skew line -> edges; comb fit for pitch/phase/bar width; curb-to-curb regularization;
(4) stop bar: first painted transverse line behind the crosswalk on the approach half (yellow centre to curb),
fallback 4 ft clear, parallel to the crosswalk; (5) QA metrics per object. Output GeoJSON features in EPSG:2229.
Crosswalk styles read now: continental. Transverse (two-line) and ladder are flagged for the next pass."""
import json, numpy as np, shapely
from shapely.geometry import LineString, Polygon, Point, mapping
from scipy import ndimage
R = 0.2; CLEAR = 4.0
rng = np.random.default_rng(0)

class Aerial:
    def __init__(self, img, z, px0, py0, to_ll):
        self.A = np.asarray(img, dtype=np.float32); self.z = z; self.px0 = px0; self.py0 = py0; self.T = to_ll
        self.G = ndimage.gaussian_filter(self.A.max(-1), 1.0)
    def px(self, xs, ys):
        lon, lat = self.T.transform(xs, ys); lat = np.radians(lat); k = 2 ** self.z
        return (np.asarray(lon) + 180) / 360 * k * 256 - self.px0, (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - self.py0
    def sample(self, P):
        X, Y = self.px(P[..., 0].ravel(), P[..., 1].ravel())
        return np.stack([ndimage.map_coordinates(self.A[..., c], [Y, X], order=1, cval=0).reshape(P.shape[:-1]) for c in range(3)], -1)
    def inside(self, P):
        X, Y = self.px(P[..., 0].ravel(), P[..., 1].ravel())
        return (X > 2).all() and (Y > 2).all() and (X < self.A.shape[1] - 3).all() and (Y < self.A.shape[0] - 3).all()

def solve_datum(aer, curbs, prior=(-4.3, 3.0), span=3.0):
    """Edge strength of the aerial along the curb lines for shifts around the prior (0.25 ft, then 0.1 ft)."""
    pts = []
    for g in curbs:
        for ln in getattr(g, 'geoms', [g]):
            L = ln.length
            for s in np.arange(0, L, 4.0):
                a = np.array(ln.interpolate(max(0, s - 1)).coords[0]); b = np.array(ln.interpolate(min(L, s + 1)).coords[0])
                d = b - a; nd = np.linalg.norm(d)
                if nd > 0: pts.append((np.array(ln.interpolate(s).coords[0]), np.array([-d[1], d[0]]) / nd))
    if len(pts) < 50: return None
    P = np.array([p for p, n in pts]); N = np.array([n for p, n in pts])
    gy, gx = np.gradient(aer.G)
    def score(dx, dy):
        Q = P + np.array([dx, dy]); X, Y = aer.px(Q[:, 0], Q[:, 1])
        ok = (X > 1) & (Y > 1) & (X < aer.G.shape[1] - 2) & (Y < aer.G.shape[0] - 2)
        gxv = ndimage.map_coordinates(gx, [Y[ok], X[ok]], order=1); gyv = ndimage.map_coordinates(gy, [Y[ok], X[ok]], order=1)
        # normal in pixel space: east = +x, north = -y
        return float(np.abs(gxv * N[ok, 0] - gyv * N[ok, 1]).mean())
    best = max(((score(prior[0] + a, prior[1] + b), prior[0] + a, prior[1] + b) for a in np.arange(-span, span + 0.01, 0.25) for b in np.arange(-span, span + 0.01, 0.25)))
    best2 = max(((score(best[1] + a, best[2] + b), best[1] + a, best[2] + b) for a in np.arange(-0.3, 0.31, 0.1) for b in np.arange(-0.3, 0.31, 0.1)))
    base = score(*prior)
    return {'dx': round(best2[1], 2), 'dy': round(best2[2], 2), 'score': best2[0], 'score_prior': base, 'n': len(P)}

def ransac_line(P, it=300, tol=0.6):
    best = None
    for _ in range(it):
        i, j = rng.choice(len(P), 2, replace=False); d = P[j] - P[i]; nd = np.linalg.norm(d)
        if nd < 20: continue
        d /= nd; nn = np.array([-d[1], d[0]]); inl = np.abs((P - P[i]) @ nn) < tol
        if best is None or inl.sum() > best.sum(): best = inl
    if best is None: return None
    Q = P[best]; c = Q.mean(0); U, S, Vt = np.linalg.svd(Q - c); return c, Vt[0], int(best.sum())

def leg_frame(node, poly, curbs_u):
    ax = LineString(poly)
    if ax.length < 250:      # extend straight to 250 ft along the last 40 ft direction
        e = np.array(ax.coords[-1]); a = np.array(ax.interpolate(max(0, ax.length - 40)).coords[0]); d = e - a
        if np.linalg.norm(d) > 0: ax = LineString(list(ax.coords) + [tuple(e + d / np.linalg.norm(d) * (250 - ax.length))])
    hits = {1: {}, -1: {}}
    for s in np.arange(30, min(ax.length, 240), 1.0):
        p = np.array(ax.interpolate(s).coords[0]); a = np.array(ax.interpolate(max(0, s - 5)).coords[0]); b = np.array(ax.interpolate(min(ax.length, s + 5)).coords[0])
        t = (b - a) / np.linalg.norm(b - a); n = np.array([-t[1], t[0]])
        h = LineString([p - n * 70, p + n * 70]).intersection(curbs_u)
        for q in getattr(h, 'geoms', [h]):
            if q.geom_type != 'Point': continue
            o = (np.array(q.coords[0]) - p) @ n; sd = 1 if o > 0 else -1
            if s not in hits[sd] or abs(o) < hits[sd][s][0]: hits[sd][s] = (abs(o), np.array(q.coords[0]))
    fits = {}
    for sd in (1, -1):
        P = np.array([q for o, q in hits[sd].values()])
        if len(P) < 20: return None
        r = ransac_line(P)
        if r is None or r[2] < 15: return None
        fits[sd] = r
    d1, d2 = fits[1][1], fits[-1][1]
    if d1 @ d2 < 0: d2 = -d2
    if d1 @ d2 < np.cos(np.radians(8)): return None          # curbs not parallel: no straight frame
    t = d1 + d2; t /= np.linalg.norm(t)
    t0 = np.array(ax.interpolate(80).coords[0]) - np.array(node)
    if t @ t0 < 0: t = -t
    n = np.array([-t[1], t[0]]); J = np.array(node)
    oL = float((fits[1][0] - J) @ n); oR = float((fits[-1][0] - J) @ n)
    if not (oL > 5 and oR < -5): return None
    mid = (oL + oR) / 2
    return {'t': t, 'n': n, 'origin': J + n * mid, 'curb_left': oL - mid, 'curb_right': oR - mid, 'width': oL - oR, 'inliers': (fits[1][2], fits[-1][2])}

def bgmed(v):
    vs = v[::5, ::5]; bgs = ndimage.median_filter(vs, size=(13, 13))
    bg = ndimage.zoom(bgs, (v.shape[0] / vs.shape[0], v.shape[1] / vs.shape[1]), order=1)[:v.shape[0], :v.shape[1]]
    if bg.shape != v.shape: bg = np.pad(bg, ((0, v.shape[0] - bg.shape[0]), (0, v.shape[1] - bg.shape[1])), mode='edge')
    return bg

def line_fp(L, th):
    """Line footprint L px long, direction th (rad) from the offset axis (rows)."""
    k = np.arange(-L // 2, L // 2 + 1); r = np.round(k * np.cos(th)).astype(int); c = np.round(k * np.sin(th)).astype(int)
    fp = np.zeros((r.max() - r.min() + 1, c.max() - c.min() + 1), bool); fp[r - r.min(), c - c.min()] = True; return fp

def read_leg(aer, F, smax=170, s0=-30, pad=0.0):
    t, n, O = F['t'], F['n'], F['origin']; lft, rgt = F['curb_left'], F['curb_right']
    ss = np.arange(s0, smax, R); offs = np.arange(rgt + 0.5 - pad, lft - 0.5 + pad, R)
    P = O[None, None, :] + ss[None, :, None] * t + offs[:, None, None] * n
    if not aer.inside(P): return None
    img = aer.sample(P); v = img.max(-1); sat = (img.max(-1) - img.min(-1)) / np.maximum(v, 1)
    bg = bgmed(v); yv = (img[..., 0] + img[..., 1]) / 2 - img[..., 2]; ybg = bgmed(yv)
    yel = (yv > ybg + 12) & (img[..., 0] > img[..., 2] + 20) & (v > bg - 12)
    white = ((v > bg + np.where(bg > 150, 18, 22)) | ((bg < 100) & (v > bg * 1.3) & (v > bg + 10))) & (sat < 0.35)
    paint = white | yel
    return ss, offs, img, paint

def split_transverse(paint, minlen=8.0):
    """Transverse lines (run across the leg, any skew to 40 deg) vs the rest. Returns (trans, rest)."""
    L = int(minlen / R); tr = np.zeros_like(paint)
    for th in np.radians(np.arange(-40, 41, 4)): tr |= ndimage.binary_opening(paint, structure=line_fp(L, th))
    rest = paint & ~ndimage.binary_dilation(tr, iterations=2)
    return tr, rest

def find_crosswalks(ss, offs, paint):
    tr_, rest = split_transverse(paint)
    pc = ndimage.binary_closing(rest, structure=np.ones((1, 15)))
    pc = ndimage.binary_opening(pc, structure=np.ones((2, 1)))
    lab, nl = ndimage.label(pc); bars = []
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        m = lab[sl] == k; h = (sl[0].stop - sl[0].start) * R; w = (sl[1].stop - sl[1].start) * R
        if 5 <= w <= 50 and 0.6 <= h <= 3.6 and m.mean() > 0.5:
            bars.append((float(offs[sl[0]].mean()), float(ss[sl[1].start]), float(ss[sl[1].stop - 1]), h))
    return fit_bars(bars)

def fit_bars(bars, maxb=2.8):
    """bars: (offset, s_start, s_end, h). RANSAC on bar centres -> crosswalk edges, skew, residual.
    Fragments of one bar (same offset within 1 ft, gap under 6 ft) are merged first."""
    bars = sorted(bars); mg = []
    for b_ in bars:
        for k_, m_ in enumerate(mg):
            if abs(m_[0] - b_[0]) < 1.0 and b_[1] < m_[2] + 6 and b_[2] > m_[1] - 6:
                mg[k_] = ((m_[0] + b_[0]) / 2, min(m_[1], b_[1]), max(m_[2], b_[2]), max(m_[3], b_[3])); break
        else: mg.append(b_)
    bars = mg
    found = []; pool = list(range(len(bars)))
    for _ in range(3):
        if len(pool) < 5: break
        B = np.array([[bars[i][0], (bars[i][1] + bars[i][2]) / 2] for i in pool]); best = None
        for _ in range(2000):
            i, j = rng.choice(len(pool), 2, replace=False)
            if abs(B[i, 0] - B[j, 0]) < 3: continue
            b = (B[j, 1] - B[i, 1]) / (B[j, 0] - B[i, 0])
            if abs(b) > maxb: continue
            a = B[i, 1] - b * B[i, 0]; inl = np.abs(B[:, 1] - (a + b * B[:, 0])) < 2.5
            rows = len(set(np.round(B[inl, 0] / 3)))
            if rows >= 5 and (best is None or rows - 0.002 * a > best[0]): best = (rows - 0.002 * a, a, b, inl)
        if best is None: break
        _, a, b, inl = best; sel = [pool[i] for i in np.where(inl)[0]]
        o = np.array([bars[i][0] for i in sel]); s0 = np.array([bars[i][1] for i in sel]); s1 = np.array([bars[i][2] for i in sel])
        A_ = np.vstack([np.ones_like(o), o]).T; c0 = np.linalg.lstsq(A_, s0, rcond=None)[0]; c1 = np.linalg.lstsq(A_, s1, rcond=None)[0]
        bb = (c0[1] + c1[1]) / 2; near = float(np.median(s0 - bb * o)); far = float(np.median(s1 - bb * o))
        gaps = np.diff(np.sort(o)); pitch = float(np.median(gaps[gaps > 1.5])) if (gaps > 1.5).any() else None
        if pitch is None or pitch < 12:
            found.append({'n_bars': len(sel), 'b': float(bb), 'near': near, 'far': far, 'raw': far - near, 'o': sorted(o.tolist()),
                          'resid': float(np.std(np.r_[s0 - (near + bb * o), s1 - (far + bb * o)]))})
        pool = [p for p in pool if p not in sel]
    found.sort(key=lambda x: abs((x['near'] + x['far']) / 2))
    return found[:1]          # the crosswalk nearest the junction on this leg

def comb(offs, prof):
    best = None
    for pitch in np.arange(4.0, 9.01, 0.05):
        for bw in (1.5, 2.0, 2.5, 3.0):
            if bw > pitch - 1: continue
            for ph in np.arange(0, pitch, 0.1):
                m = ((offs - ph) % pitch) < bw
                if m.all() or not m.any(): continue
                sc = prof[m].mean() - prof[~m].mean()
                if best is None or sc > best[0]: best = (float(sc), float(pitch), bw, float(ph))
    return best

def build(F, x, ss, offs, img, paint, curbs_u, oneway):
    import os
    t, n, O = F['t'], F['n'], F['origin']; P = lambda s_, o: O + s_ * t + o * n
    b = x['b']; k = np.sqrt(1 + b * b); wp = x['raw'] / k; W = max(10.0, float(np.round(wp))); mid = (x['near'] + x['far']) / 2
    near, far = mid - W * k / 2, mid + W * k / 2; omid = (min(x['o']) + max(x['o'])) / 2
    def ends(s0):
        e = []
        for sg in (-1, 1):
            seg = LineString([P(s0 + b * o, o) for o in (omid, omid + sg * 140)]); h = seg.intersection(curbs_u)
            pts = [np.array(q.coords[0]) for q in getattr(h, 'geoms', [h]) if q.geom_type == 'Point']
            if pts:
                p0 = P(s0 + b * omid, omid); q = min(pts, key=lambda q: np.linalg.norm(q - p0)); e.append(float((q - O) @ n))
            else: e.append(None)
        return e
    en, ef = ends(near), ends(far); flags = []
    if None in en + ef: flags.append('edge end without curb hit'); 
    en = [en[0] if en[0] is not None else min(x['o']) - 2, en[1] if en[1] is not None else max(x['o']) + 2]
    ef = [ef[0] if ef[0] is not None else min(x['o']) - 2, ef[1] if ef[1] is not None else max(x['o']) + 2]
    prof = np.zeros(len(offs))
    for i, o in enumerate(offs):
        a0 = int((near + b * o + 1.0 - ss[0]) / R); a1 = int((far + b * o - 1.0 - ss[0]) / R)
        if 0 <= a0 < a1 <= paint.shape[1]: prof[i] = paint[i, a0:a1].mean()
    cb = comb(offs, prof)
    if cb is None: return None
    _, pitch, bw, ph = cb
    # refine skew and edges from every painted bar in the strip (a small cluster gives a noisy skew that drifts along the crosswalk)
    for _it in range(2):
        pts_ = []
        for kk in range(int((offs[0] - ph) / pitch) - 1, int((offs[-1] - ph) / pitch) + 2):
            oc = ph + kk * pitch + bw / 2; m = (offs >= oc - bw / 2 + 0.3) & (offs < oc + bw / 2 - 0.3)
            if m.sum() < 3: continue
            row = paint[m].mean(0); on = row > 0.45; sc = mid + b * oc; c0 = int((sc - ss[0]) / R)
            if not (0 <= c0 < len(on)): continue
            if not on[c0]:
                near_on = np.where(on[max(0, c0 - 10):c0 + 11])[0]
                if not len(near_on): continue
                c0 = max(0, c0 - 10) + int(near_on[np.argmin(np.abs(near_on - 10))])
            a_ = c0; z_ = c0
            while a_ > 0 and (on[a_ - 1] or (a_ > 1 and on[a_ - 2])): a_ -= 1
            while z_ < len(on) - 1 and (on[z_ + 1] or (z_ < len(on) - 2 and on[z_ + 2])): z_ += 1
            Ln = (z_ - a_ + 1) * R
            if 0.6 * W * k <= Ln <= 1.5 * W * k: pts_.append((oc, ss[a_], ss[z_]))
        if len(pts_) < 6: break
        Pq = np.array(pts_)
        def theil(x_, y_):
            sl = [(y_[j] - y_[i]) / (x_[j] - x_[i]) for i in range(len(x_)) for j in range(i + 1, len(x_)) if abs(x_[j] - x_[i]) > 2]
            bb = float(np.median(sl)); return bb, float(np.median(y_ - bb * x_))
        b1, n1 = theil(Pq[:, 0], Pq[:, 1]); b2, f1 = theil(Pq[:, 0], Pq[:, 2])
        bn = (b1 + b2) / 2
        if abs(np.degrees(np.arctan(bn) - np.arctan(b))) > 25: break
        b = bn; k = np.sqrt(1 + b * b); nn_ = float(np.median(Pq[:, 1] - b * Pq[:, 0])); ff_ = float(np.median(Pq[:, 2] - b * Pq[:, 0]))
        W = max(10.0, float(np.round((ff_ - nn_) / k))); mid = (nn_ + ff_) / 2; near, far = mid - W * k / 2, mid + W * k / 2
        en, ef = ends(near), ends(far)
        en = [en[0] if en[0] is not None else min(x['o']) - 2, en[1] if en[1] is not None else max(x['o']) + 2]
        ef = [ef[0] if ef[0] is not None else min(x['o']) - 2, ef[1] if ef[1] is not None else max(x['o']) + 2]
        prof = np.zeros(len(offs))
        for i, o in enumerate(offs):
            a0 = int((near + b * o + 1.0 - ss[0]) / R); a1 = int((far + b * o - 1.0 - ss[0]) / R)
            if 0 <= a0 < a1 <= paint.shape[1]: prof[i] = paint[i, a0:a1].mean()
        cb = comb(offs, prof)
        if cb is None: return None
        _, pitch, bw, ph = cb; x = dict(x, b=b)
    # bar length from the paint along the bars (shadow-cut bars in the fit made crosswalks too narrow); whole feet, min 10
    rows_b = np.where(((offs - ph) % pitch > 0.3) & ((offs - ph) % pitch < bw - 0.3))[0]
    if len(rows_b) > 10:
        sg = np.arange(mid - 25, mid + 25, R); acc = np.zeros(len(sg)); cnt = np.zeros(len(sg))
        for i in rows_b:
            ii = ((sg + b * offs[i] - ss[0]) / R).astype(int); ok = (ii >= 0) & (ii < paint.shape[1])
            acc[ok] += paint[i, ii[ok]]; cnt[ok] += 1
        cp = acc / np.maximum(cnt, 1); on = cp > 0.3; c0 = int(np.argmin(np.abs(sg - (mid + b * omid))))
        if on[c0]:
            a_ = c0; z_ = c0
            while a_ > 0 and on[a_ - 1]: a_ -= 1
            while z_ < len(on) - 1 and on[z_ + 1]: z_ += 1
            L_ = (z_ - a_ + 1) * R; w2 = L_ / k
            if False:
                W = max(10.0, float(np.round(w2))); mid = (sg[a_] + sg[z_]) / 2 - b * omid
                near, far = mid - W * k / 2, mid + W * k / 2
                en, ef = ends(near), ends(far)
                en = [en[0] if en[0] is not None else min(x['o']) - 2, en[1] if en[1] is not None else max(x['o']) + 2]
                ef = [ef[0] if ef[0] is not None else min(x['o']) - 2, ef[1] if ef[1] is not None else max(x['o']) + 2]
                prof = np.zeros(len(offs))
                for i, o in enumerate(offs):
                    a0 = int((near + b * o + 1.0 - ss[0]) / R); a1 = int((far + b * o - 1.0 - ss[0]) / R)
                    if 0 <= a0 < a1 <= paint.shape[1]: prof[i] = paint[i, a0:a1].mean()
                flags.append(f'width from paint {w2:.1f} ft')
    quad = Polygon([P(near + b * en[0], en[0]), P(near + b * en[1], en[1]), P(far + b * ef[1], ef[1]), P(far + b * ef[0], ef[0])])
    feats = []; seen = 0; drawn = 0; GAP = 0.5
    def barpoly(oc, dl=0.0): return Polygon([P(near + dl + b * o, o) for o in (oc - bw / 2, oc + bw / 2)] + [P(far + dl + b * o, o) for o in (oc + bw / 2, oc - bw / 2)])
    qb = quad.buffer(0.05); okc = [oc for oc in np.arange(min(en[0], ef[0]), max(en[1], ef[1]), 0.1)
                                  if barpoly(oc).within(qb) and barpoly(oc).distance(curbs_u) >= GAP]
    if not okc: return None
    # longest contiguous run of valid bar centres = curb to curb span (islands split it)
    runs = []; r0 = okc[0]; pv = okc[0]
    for oc in okc[1:]:
        if oc - pv > 0.25: runs.append((r0, pv)); r0 = oc
        pv = oc
    runs.append((r0, pv)); o_lo, o_hi = max(runs, key=lambda r: r[1] - r[0])
    # paint governs: the run covers every bar used in the fit, then grows while the comb positions are painted
    o_lo = min(o_lo, min(x['o'])); o_hi = max(o_hi, max(x['o']))
    k0 = int(np.ceil((o_lo - bw / 2 - ph) / pitch)); k1 = int(np.floor((o_hi - bw / 2 - ph) / pitch))
    def pshare(kk, side=1):
        o0 = ph + kk * pitch; m = (offs >= o0) & (offs < o0 + bw)
        # the gap between this bar and the run (inner side) must be bare
        g = (offs >= o0 + bw + 0.4) & (offs < o0 + pitch - 0.4) if side < 0 else (offs >= o0 - pitch + bw + 0.4) & (offs < o0 - 0.4)
        if m.sum() <= 3 or m.sum() < 0.8 * bw / R or g.sum() < 2: return 0.0
        return prof[m].mean() if prof[g].mean() < 0.15 else 0.0
    while pshare(k0 - 1, -1) > 0.3: k0 -= 1
    while pshare(k1 + 1, 1) > 0.3: k1 += 1
    # paint governs along the bars too: where the painted bars step off the straight edge line (bent edge, offset far half), follow them
    def sh_at(kk, dl, gap=False):
        o0 = ph + kk * pitch
        m = ((offs >= o0 + bw + 0.4) & (offs < o0 + pitch - 0.4)) if gap else ((offs >= o0) & (offs < o0 + bw))
        rr = np.where(m)[0]
        if len(rr) < 3: return 0.0
        vals = []
        for i in rr:
            a0 = int((near + dl + b * offs[i] + 1.0 - ss[0]) / R); a1 = int((far + dl + b * offs[i] - 1.0 - ss[0]) / R)
            if a0 < 0 or a1 > paint.shape[1] or a1 <= a0: return 0.0
            vals.append(paint[i, a0:a1].mean())
        return float(np.mean(vals))
    def best_dl(kk, prev):
        c_ = [(sh_at(kk, d), d) for d in np.arange(prev - 3.0, prev + 3.01, 0.25)]
        return max(c_, key=lambda z: (z[0], -abs(z[1] - prev)))
    dls = {kk: 0.0 for kk in range(k0, k1 + 1)}
    for sg in (-1, 1):
        kk = k0 if sg < 0 else k1; n_ = 0
        while n_ < 25:
            v0, d0 = best_dl(kk + sg, dls[kk])
            gk = kk + sg if sg < 0 else kk
            if v0 < 0.5 or sh_at(gk, (d0 + dls[kk]) / 2, gap=True) > 0.2: break
            kk += sg; dls[kk] = d0; n_ += 1
        if sg < 0: k0 = kk
        else: k1 = kk
    if os.environ.get('XWDBG'):
        build.cnt = getattr(build, 'cnt', 0) + 1; np.savez_compressed(f'/tmp/dbg_{build.cnt}.npz', ss=ss, offs=offs, paint=paint, img=img, near=near, far=far, b=b, ph=ph, pitch=pitch, bw=bw, k0=k0, k1=k1)
    if os.environ.get('XWDBG'): print('DBGS',k0,k1,{kk:[(round(d,1),round(sh_at(kk,d),2)) for d in np.arange(-12,12.1,2)] for kk in range(k0-4,k0)})
    # inside the run, a bar that reads bare in place but painted a little along is shifted too
    for kk in range(k0, k1 + 1):
        if sh_at(kk, dls[kk]) < 0.25:
            nb = [dls[j] for j in (kk - 1, kk + 1) if j in dls]; v0, d0 = best_dl(kk, float(np.mean(nb)) if nb else 0.0)
            if v0 >= 0.5: dls[kk] = d0
    vv = img.max(-1); vmed = float(np.median(vv)); sat_ = (img.max(-1) - img.min(-1)) / np.maximum(vv, 1)
    info = {}
    for kk in range(k0, k1 + 1):
        oc = ph + kk * pitch + bw / 2; o0 = oc - bw / 2; m = (offs >= o0) & (offs < o0 + bw)
        rows_ = np.where(m)[0]; pv = sh_at(kk, dls[kk]) if m.sum() > 3 else 0.0; occ = 0.0
        if len(rows_):
            a0 = max(0, int((near + dls[kk] + b * oc + 1.0 - ss[0]) / R)); a1 = min(vv.shape[1], int((far + dls[kk] + b * oc - 1.0 - ss[0]) / R))
            if a1 > a0:
                blk = vv[rows_][:, a0:a1]; st = sat_[rows_][:, a0:a1]
                occ = float(((blk < 0.75 * vmed) | (st > 0.35)).mean())
        info[kk] = (pv, occ)
    painted = [kk for kk in info if info[kk][0] > 0.25]
    if os.environ.get('XWDBG'): print('DBG k0,k1',k0,k1,'offs',round(offs[0],1),round(offs[-1],1),'olo,ohi',round(o_lo,1),round(o_hi,1),'ph,pitch',round(ph,2),pitch,{kk:(round(a,2),round(c,2)) for kk,(a,c) in info.items()})
    if not painted: return None
    # end bars beyond the painted run are kept only where hidden (shadow, car); bare pavement there means the curb source is off
    lo_k, hi_k = min(painted), max(painted)
    while lo_k - 1 >= k0 and info[lo_k - 1][1] > 0.4: lo_k -= 1
    while hi_k + 1 <= k1 and info[hi_k + 1][1] > 0.4: hi_k += 1
    # nudge: a painted run ending one bar short of the curb run goes on to the curb (curb to curb with the end gap)
    if lo_k - 1 == k0: lo_k = k0
    if hi_k + 1 == k1: hi_k = k1
    trimmed = (lo_k - k0) + (k1 - hi_k)
    def band(oc, dl):
        m = (offs >= oc - bw / 2) & (offs < oc + bw / 2); rr = np.where(m)[0]
        if len(rr) <= 3: return 0.0
        v_ = []
        for i in rr:
            a0 = max(0, int((near + dl + b * offs[i] + 1.0 - ss[0]) / R)); a1 = min(paint.shape[1], int((far + dl + b * offs[i] - 1.0 - ss[0]) / R))
            v_.append(paint[i, a0:a1].mean() if a1 > a0 else 0.0)
        return float(np.mean(v_))
    shifts = []; ne_pts = []; fe_pts = []
    for kk in range(lo_k, hi_k + 1):
        oc = ph + kk * pitch + bw / 2; drawn += 1; seen += int(info[kk][0] > 0.25); dl = dls.get(kk, 0.0)
        # paint governs each bar: move it onto its painted bar (within 1.2 ft of the regular comb) where that reads clearly better
        best = max(((band(oc + d_, dl), d_) for d_ in np.arange(-1.2, 1.21, 0.1)), key=lambda z: z[0])
        if best[0] > band(oc, dl) + 0.08 and best[0] > 0.4: oc += best[1]; shifts.append(best[1])
        feats.append(('crosswalk_bar', barpoly(oc, dl), {}))
        for o in (oc - bw / 2, oc + bw / 2): ne_pts.append(P(near + dl + b * o, o)); fe_pts.append(P(far + dl + b * o, o))
    o_first = ph + lo_k * pitch; o_last = ph + hi_k * pitch + bw
    q_gap = [round(float(o_first - (o_lo - bw / 2)) + GAP, 2), round(float((o_hi + bw / 2) - o_last) + GAP, 2)]
    if trimmed: flags.append(f'{trimmed} end bar(s) on bare pavement dropped: curb source off')
    en = [o_first - GAP, o_last + GAP]; ef = [o_first - GAP, o_last + GAP]
    if drawn == 0: return None
    d_lo, d_hi = dls.get(lo_k, 0.0), dls.get(hi_k, 0.0)
    if max(abs(dls.get(kk, 0.0)) for kk in range(lo_k, hi_k + 1)) < 0.3:
        feats.append(('crosswalk_edge', LineString([P(near + b * o, o) for o in en]), {'side': 'near'}))
        feats.append(('crosswalk_edge', LineString([P(far + b * o, o) for o in ef]), {'side': 'far'}))
    else:
        # bent edges follow the painted bar ends; flagged for review
        e0, e1 = en
        feats.append(('crosswalk_edge', LineString([P(near + d_lo + b * e0, e0)] + ne_pts + [P(near + d_hi + b * e1, e1)]).simplify(0.3), {'side': 'near'}))
        feats.append(('crosswalk_edge', LineString([P(far + d_lo + b * e0, e0)] + fe_pts + [P(far + d_hi + b * e1, e1)]).simplify(0.3), {'side': 'far'}))
        flags.append(f'edges follow painted bars (shift up to {max(abs(v) for v in dls.values()):.1f} ft)')
    q = {'width_ft': W, 'width_read': round(wp, 2), 'skew_deg': round(float(np.degrees(np.arctan(b))), 1), 'pitch': round(pitch, 2), 'bar_w': bw,
         'bars_drawn': drawn, 'end_gap_ft': q_gap, 'bars_moved_to_paint': len(shifts), 'bars_seen': seen, 'bar_resid_sd': round(x['resid'], 2), 'bars_read': x['n_bars']}
    if seen < 0.6 * drawn: flags.append('under 60% of drawn bars seen in paint')
    if x['resid'] > 2.0: flags.append('bar ends scattered (resid sd > 2 ft)')
    # stop bar
    yel = (img[..., 0] > img[..., 2] + 30) & (img[..., 1] > img[..., 2] + 18) & (img.max(-1) > 110)
    a0, a1 = int((far + 20 - ss[0]) / R), min(paint.shape[1], int((far + 120 - ss[0]) / R)); yc_ = yel[:, a0:a1].sum(1) if a1 > a0 else np.zeros(len(offs))
    if oneway == 'out': sbq = None
    else:
        if oneway == 'in': lo, hi, csrc = F['curb_right'], F['curb_left'], 'one-way inbound'
        elif yc_.max() > 30: yc = float(np.average(offs, weights=yc_.astype(float) ** 2)); lo, hi, csrc = yc + 0.5, F['curb_left'], 'yellow paint'
        else: lo, hi, csrc = 0.0, F['curb_left'], 'frame centre'
        lo, hi = max(lo, o_first - GAP), min(hi, o_last + GAP)
        span = (offs > lo + 0.5) & (offs < hi - 0.5); cands = {}
        for kq in sorted(set([b] + list(b + np.linspace(-0.27, 0.27, 7)))):
            for c in np.arange(far + 1.0, far + 26, 0.2):
                if min(c + kq * lo - (far + b * lo), c + kq * hi - (far + b * hi)) < 1.5: continue
                s_ = c + kq * offs[span]; ii = ((s_ - ss[0]) / R).astype(int); ok = (ii >= 0) & (ii < paint.shape[1] - 5)
                if ok.mean() < 0.9: continue
                v = np.stack([paint[np.where(span)[0][ok], ii[ok] + d] for d in range(5)], 0).max(0).mean()
                key = round(c, 1)
                if key not in cands or v > cands[key][0]: cands[key] = (float(v), float(c), float(kq))
        sbq = None
        if cands:
            cs = sorted(cands); sc = np.array([cands[c][0] for c in cs])
            first = [i for i in range(1, len(cs) - 1) if sc[i] >= 0.5 and sc[i] >= sc[i - 1] and sc[i] >= sc[i + 1]]
            sh, c, kq = cands[cs[first[0]]] if first else cands[cs[int(np.argmax(sc))]]
            om = (lo + hi) / 2; clear = (c + kq * om) - (far + b * om) - 0.5
            if sh >= 0.5:
                src = 'paint'; fl = None
                # nudge toward the typical form: parallel offset of the crosswalk edge, 4 or 5 ft clear
                if abs(np.degrees(np.arctan(kq) - np.arctan(b))) < 6: kq = b
                else: fl = 'stop bar not parallel to crosswalk (paint kept)'
                clear = (c + kq * om) - (far + b * om) - 0.5
                for typ in (4.0, 5.0):
                    if abs(clear - typ) <= 0.75: clear = typ
                c = far + b * om + clear + 0.5 - kq * om
                if clear < 3.25: fl = 'stop bar under 4 ft clear (paint kept)'
                elif clear > 6.0 and fl is None: fl = f'stop bar {clear:.1f} ft clear (paint kept)'
            else: c = far + CLEAR + 0.5; kq = b; clear = CLEAR; src = 'rule 4 ft clear'; fl = 'stop bar not readable in paint'
            ln = LineString([P(c + kq * o, o) for o in (lo, hi + 8)]); h = ln.intersection(curbs_u)
            pts = [float((np.array(qq.coords[0]) - O) @ n) for qq in getattr(h, 'geoms', [h]) if qq.geom_type == 'Point']
            pts = [p for p in pts if p > lo + 3]; hi2 = min(pts) if pts else hi
            if src == 'paint':
                # paint governs the extent too: keep the painted run of the bar (gaps under 4 ft bridged), nudged to the yellow or curb within 2 ft
                sp2 = (offs > lo - 10) & (offs < hi2); oo_ = offs[sp2]; ii = ((c + kq * oo_ - ss[0]) / R).astype(int)
                okk = (ii >= 2) & (ii < paint.shape[1] - 3); pv_ = np.zeros(len(oo_), bool)
                pv_[okk] = np.stack([paint[np.where(sp2)[0][okk], ii[okk] + d] for d in range(-2, 3)], 0).mean(0) > 0.4
                runs_ = []; st_ = None; last_ = None
                for o_, v_ in zip(oo_, pv_):
                    if v_:
                        if st_ is None or o_ - last_ > 4.0:
                            if st_ is not None: runs_.append((st_, last_))
                            st_ = o_
                        last_ = o_
                if st_ is not None: runs_.append((st_, last_))
                runs_ = [r_ for r_ in runs_ if r_[1] - r_[0] >= 6]
                if runs_:
                    om_ = (lo + hi2) / 2; r_ = max(runs_, key=lambda r_: (r_[1] - r_[0]) - 0.2 * abs((r_[0] + r_[1]) / 2 - om_))
                    a_, z_ = max(r_[0], lo - 10), min(r_[1], hi2)
                    if abs(a_ - lo) <= 2: a_ = lo
                    if abs(z_ - hi2) <= 2: z_ = hi2
                    if (a_, z_) != (lo, hi2): fl = (fl + '; ' if fl else '') + 'stop bar extent from paint'
                    lo, hi2 = a_, z_
            poly = Polygon([P(c - 0.5 + kq * o, o) for o in (lo, hi2)] + [P(c + 0.5 + kq * o, o) for o in (hi2, lo)])
            cxw = P((near + far) / 2 + b * omid, omid)
            crosses = LineString([cxw, np.array(poly.centroid.coords[0])]).intersects(curbs_u)
            if src == 'paint' and (poly.centroid.distance(curbs_u) < 3.0 or hi2 - lo < 6 or crosses):
                c = far + CLEAR + 0.5; kq = b; clear = CLEAR; src = 'rule 4 ft clear'; fl = 'painted stop bar rejected (on curb or short)'
                poly = Polygon([P(c - 0.5 + kq * o, o) for o in (lo, hi2)] + [P(c + 0.5 + kq * o, o) for o in (hi2, lo)])
            sbq = {'src': src, 'share': round(sh, 2), 'clear_ft': round(float(clear), 1), 'centre_src': csrc}
            if LineString([cxw, np.array(poly.centroid.coords[0])]).intersects(curbs_u) or hi - lo < 6: sbq = None
            else:
                feats.append(('stop_bar', poly, dict(sbq, flag=fl)))
                if fl: flags.append(fl)
    q['stop_bar'] = sbq; q['flags'] = flags
    return feats, q

def process(aer, nodes, curbs_u, oneway_of=None, all_nodes=None):
    """nodes: list of (node_id, [x, y], [(leg_id, class, polyline), ...]). Returns features, per-leg QA rows."""
    out = []; rows = []
    for nid, node, legs in nodes:
        seen_dir = []
        for lid, cls, poly in legs:
            d = np.array(LineString(poly).interpolate(min(60, LineString(poly).length)).coords[0]) - np.array(node)
            ang = np.degrees(np.arctan2(d[1], d[0]))
            if any(abs((ang - a + 180) % 360 - 180) < 5 for a in seen_dir): continue
            seen_dir.append(ang)
            if all_nodes is not None and LineString(poly).length < 130:
                e = shapely.Point(poly[-1])
                if any(e.distance(shapely.Point(q)) < 5 for q in all_nodes.query_nodes(poly[-1])):
                    rows.append({'node': nid, 'leg': lid, 'status': 'internal link'}); continue
            F = leg_frame(node, poly, curbs_u)
            if F is None: rows.append({'node': nid, 'leg': lid, 'status': 'no frame'}); continue
            r = read_leg(aer, F)
            if r is None: rows.append({'node': nid, 'leg': lid, 'status': 'outside mosaic'}); continue
            ss, offs, img, paint = r
            xs = find_crosswalks(ss, offs, paint)
            if not xs: rows.append({'node': nid, 'leg': lid, 'status': 'no continental crosswalk read', 'width': round(F['width'], 1)}); continue
            ow = oneway_of(lid) if oneway_of else None
            res = build(F, xs[0], ss, offs, img, paint, curbs_u, ow)
            if res is None: rows.append({'node': nid, 'leg': lid, 'status': 'crosswalk read, no bars fit'}); continue
            feats, q = res
            if q['bars_seen'] < 0.5 * q['bars_drawn']:
                rows.append(dict(q, node=nid, leg=lid, status='held: under half the bars seen', width=round(F['width'], 1))); continue
            for kind, g, pr in feats:
                out.append({'type': 'Feature', 'geometry': mapping(g), 'properties': dict(pr, kind=kind, node=nid, leg=lid, cls=cls)})
            rows.append(dict(q, node=nid, leg=lid, status='crosswalk', width=round(F['width'], 1)))
    return out, rows

class NodeIndex:
    def __init__(self, pts):
        self.pts = np.array(pts, float); self.tr = shapely.STRtree(shapely.points(self.pts))
    def query_nodes(self, p):
        return [tuple(self.pts[i]) for i in self.tr.query(shapely.Point(p).buffer(6))]

def dedupe(feats, rows):
    """Merge crosswalks drawn twice (same leg reached from two nodes of one junction): keep the one with more bars seen."""
    import collections
    grp = collections.defaultdict(list)
    for f in feats: grp[(f['properties']['node'], f['properties']['leg'])].append(f)
    polys = {}
    for k, fs in grp.items():
        bars = [shapely.geometry.shape(f['geometry']) for f in fs if f['properties']['kind'] == 'crosswalk_bar']
        if bars: polys[k] = shapely.unary_union(bars).convex_hull
    q = {(r['node'], r['leg']): r for r in rows if r['status'] == 'crosswalk'}
    keys = sorted(polys, key=lambda k: -(q[k]['bars_seen'] if k in q else 0)); keep = []
    for k in keys:
        if all(polys[k].intersection(polys[j]).area < 0.3 * min(polys[k].area, polys[j].area) for j in keep): keep.append(k)
        elif k in q: q[k]['status'] = 'duplicate of another node'
    ks = set(keep)
    return [f for f in feats if (f['properties']['node'], f['properties']['leg']) in ks], rows
