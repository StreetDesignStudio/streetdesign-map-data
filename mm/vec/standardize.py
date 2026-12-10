# Standardization protocol for crosswalk bars (continental and ladder), run after refine.py.
# S1 one angle: bars of a crosswalk are parallel. Common angle = length-weighted median; a bar within 12 deg takes it.
# S2 fragments: pieces whose centres sit within 0.6 bar width across the row are one bar (union of their extents).
# S0 one row: small bar groups (any size) parallel to a bigger crosswalk (12 deg), centred on its row (2 ft) and within two
#    pitches of its end bar join it. Fragments in shadow often come out as their own short groups.
# S3 identical bars: standard width and end lines = medians of the full bars (L >= 0.6 of median L). Every bar takes the
#    standard width. Interior bars take the standard ends (a short interior bar is worn or shaded paint, drawn full as SSS
#    base map rules draw faded markings). The two end bars of the row keep a painted end more than 2 ft off the standard
#    (curb cut at a skewed end): paint governs there.
# S4 even spacing: centres within 0.5 ft of the comb slot (median pitch, least-squares phase) move onto it.
# S5 noise: a piece shorter than 0.3 of the standard length that is in no slot is dropped. Gaps are counted, never filled.
# usage: python3 standardize.py labeldir_in labeldir_out
import json, os, sys, numpy as np
RES = 0.25
def rect(c, d, s0, s1, w, n):  # bar from s0 to s1 along d, width w (px), centre line through c
    return [(c + d * s + n * t * w / 2).tolist() for s, t in ((s0, -1), (s1, -1), (s1, 1), (s0, 1))]
def std_xw(E, mem):
    B = [i for i in mem if E[i]['cls'] == 'XB']
    if len(B) < 3: return mem, {}
    a = np.radians([E[i]['ang'] % 180 for i in B]); L = np.array([E[i]['L'] for i in B])
    z = np.exp(2j * a); ref = np.angle(np.sum(z * L)) / 2  # S1 length-weighted mean axis on the doubled circle
    dev = np.degrees(np.angle(z * np.exp(-2j * ref))) / 2
    d = np.array([np.cos(ref), np.sin(ref)]); n = np.array([-d[1], d[0]])
    pts = {i: np.array(E[i]['poly']) for i in B}; o = np.mean([p.mean(0) for p in pts.values()], 0)
    rows = []
    for k, i in enumerate(B):
        P = pts[i] - o; s = P @ d; t = P @ n
        rows.append([i, s.min(), s.max(), t.mean(), E[i]['W'] / RES, abs(dev[k]) <= 12])
    rows.sort(key=lambda r: r[3]); W0 = np.median([r[4] for r in rows]); merged = []
    for r in rows:  # S2
        if merged and abs(r[3] - merged[-1][3]) < 0.6 * W0 and r[5] and merged[-1][5]:
            m = merged[-1]; m[1], m[2] = min(m[1], r[1]), max(m[2], r[2]); m[3] = (m[3] + r[3]) / 2; m[0] = m[0] if isinstance(m[0], list) else [m[0]]; m[0].append(r[0])
        else: merged.append(list(r))
    Ls = np.array([m[2] - m[1] for m in merged]); full = [m for m in merged if m[2] - m[1] >= 0.6 * np.median(Ls)]
    sw = np.median([m[4] for m in full])
    def edge(k):  # end line of the bars: s = a + b t (a skewed crosswalk has slanted end lines), robust refit on inliers
        tt, ss = np.array([m[3] for m in full]), np.array([m[k] for m in full])
        if len(full) < 3: return lambda v: float(np.median(ss))
        c = np.polyfit(tt, ss, 1); ok = np.abs(np.polyval(c, tt) - ss) < 2 / RES
        if ok.sum() >= 3: c = np.polyfit(tt[ok], ss[ok], 1)
        return lambda v: float(np.polyval(c, v))
    e0, e1 = edge(1), edge(2); s0, s1 = np.median([m[1] for m in full]), np.median([m[2] for m in full])
    t = np.array([m[3] for m in full]); st = {'bars_in': len(B), 'merged': len(B) - len(merged), 'snapped': 0, 'dropped': 0, 'gaps': 0}
    p = np.median(np.diff(t)) if len(t) > 2 else None
    if p and p > 0:
        ph = np.median((t - t[0]) - np.round((t - t[0]) / p) * p) + t[0]; slot = lambda v: ph + np.round((v - ph) / p) * p
        st['gaps'] = int(max(0, round((t.max() - t.min()) / p) + 1 - len(t)))
    keep, out = [], {}
    for m in merged:
        ids = m[0] if isinstance(m[0], list) else [m[0]]; i = ids[0]; e = dict(E[i]); L0 = m[2] - m[1]
        if L0 < 0.3 * (s1 - s0) and not (p and abs(m[3] - slot(m[3])) < 0.5 / RES): st['dropped'] += 1; continue
        end = m is merged[0] or m is merged[-1]
        f0, f1 = e0(m[3]), e1(m[3])
        a0, a1 = (m[1] if end and abs(m[1] - f0) > 2 / RES else f0), (m[2] if end and abs(m[2] - f1) > 2 / RES else f1)
        w = sw; tc = m[3]
        if p and abs(tc - slot(tc)) <= 0.5 / RES: tc = slot(tc)
        if m[5]:
            c = o + n * tc; e.update(poly=rect(c, d, a0, a1, w, n), cx=float((c + d * (a0 + a1) / 2)[0]), cy=float((c + d * (a0 + a1) / 2)[1]),
                                     ang=float(np.degrees(ref)), L=round((a1 - a0) * RES, 2), W=round(w * RES, 2), std='S1-S4', poly_paint=E[i]['poly'], parts=len(ids))
            st['snapped'] += 1
        out[i] = e; keep.append(i)
    return keep, out, st
def frame(E, mem):
    B = [i for i in mem if E[i]['cls'] == 'XB']
    if not B: return None
    L = np.array([E[i]['L'] for i in B]); ref = np.angle(np.sum(np.exp(2j * np.radians([E[i]['ang'] % 180 for i in B])) * L)) / 2
    d = np.array([np.cos(ref), np.sin(ref)]); n = np.array([-d[1], d[0]]); c = np.array([[E[i]['cx'], E[i]['cy']] for i in B])
    t = np.sort(c @ n); return ref, d, n, np.median(c @ d), t, (np.median(np.diff(t)) if len(t) > 1 else 3 / RES)

def join(E, X):  # S0
    X.sort(key=lambda x: -sum(E[i]['cls'] == 'XB' for i in x['members']))
    for a in X:
        fa = frame(E, a['members'])
        if fa is None or len(fa[4]) < 3: continue
        for b in X:
            if b is a or not b['members']: continue
            fb = frame(E, b['members'])
            if fb is None or len(fb[4]) >= len(fa[4]): continue
            da = abs(np.degrees(np.angle(np.exp(2j * (fa[0] - fb[0])))) / 2)
            cb = np.array([[E[i]['cx'], E[i]['cy']] for i in b['members'] if E[i]['cls'] == 'XB'])
            on_row = np.all(np.abs(cb @ fa[1] - fa[3]) < 2 / RES); tb = cb @ fa[2]
            gap = min(np.abs(tb[:, None] - fa[4][None]).min(), 1e9)
            if da < 12 and on_row and gap < 2.2 * fa[5]:
                a['members'] += b['members']; b['members'] = []; fa = frame(E, a['members'])
    X[:] = [x for x in X if x['members']]

if __name__ == '__main__':
    li, lo = sys.argv[1:3]; os.makedirs(lo, exist_ok=True); T = {}
    for f in sorted(os.listdir(li)):
        if not f.endswith('.json'): continue
        L = json.load(open(f'{li}/{f}')); E = L['elements']; drop = set(); new = {}; join(E, L['crosswalks'])
        for x in L['crosswalks']:
            r = std_xw(E, x['members'])
            if len(r) == 2: continue
            keep, out, st = r; B = {i for i in x['members'] if E[i]['cls'] == 'XB'}
            drop |= B - set(keep); new.update(out); x['std'] = st
            for k, v in st.items(): T[k] = T.get(k, 0) + v
        idx, els = {}, []
        for i, e in enumerate(E):
            if i in drop: continue
            idx[i] = len(els); els.append(new.get(i, e))
        for x in L['crosswalks']: x['members'] = [idx[i] for i in x['members'] if i in idx]
        L['elements'] = els; L['crosswalks'] = [x for x in L['crosswalks'] if x['members']]; L['standardize'] = 'standardize.py v1'
        json.dump(L, open(f'{lo}/{f}', 'w'))
    print(T)
