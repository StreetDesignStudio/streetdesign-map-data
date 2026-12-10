"""Map-space crosswalk finder: bars are found in a north-up raster of the cell, independent of leg geometry.
bars -> clusters (same direction, regular spacing) -> local frame per cluster (t along the bars) -> xwcity.find_crosswalks/build."""
import numpy as np, shapely
from scipy import ndimage
import xwcity as X
R = X.R

def axial(ds):
    """Mean of undirected directions (doubled-angle mean)."""
    a = np.array([np.arctan2(d[1], d[0]) for d in ds]); m = 0.5 * np.arctan2(np.sin(2 * a).mean(), np.cos(2 * a).mean())
    return np.array([np.cos(m), np.sin(m)])

def raster(aer, x0, y0, x1, y1):
    xs = np.arange(x0, x1, R); ys = np.arange(y1, y0, -R)
    P = np.stack(np.meshgrid(xs, ys), -1)
    out = np.zeros(P.shape[:2] + (3,), np.float32)
    for i in range(0, P.shape[0], 500): out[i:i + 500] = aer.sample(P[i:i + 500])
    return xs, ys, out

def paint_mask(img):
    v = img.max(-1); sat = (img.max(-1) - img.min(-1)) / np.maximum(v, 1)
    bg = X.bgmed(v); yv = (img[..., 0] + img[..., 1]) / 2 - img[..., 2]; ybg = X.bgmed(yv)
    yel = (yv > ybg + 12) & (img[..., 0] > img[..., 2] + 20) & (v > bg - 12)
    white = ((v > bg + np.where(bg > 150, 18, 22)) | ((bg < 100) & (v > bg * 1.3) & (v > bg + 10))) & (sat < 0.35)
    return white | yel, yel

def disk(r):
    k = np.arange(-r, r + 1); return (k[:, None] ** 2 + k[None, :] ** 2) <= r * r

def find_bars(paint, xs, ys):
    core = ndimage.binary_opening(paint, structure=disk(3))          # kills lines under ~1.2 ft wide
    core = ndimage.binary_closing(core, structure=disk(1))
    lab, nl = ndimage.label(core); bars = []; keep = np.zeros(nl + 1, bool)
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        m = lab[sl] == k; npx = m.sum()
        if npx < 100 or npx > 6000: continue
        rr, cc = np.nonzero(m); X_ = xs[cc + sl[1].start]; Y_ = ys[rr + sl[0].start]
        Q = np.c_[X_, Y_]; c = Q.mean(0); U, S, Vt = np.linalg.svd(Q - c, full_matrices=False)
        d = Vt[0]; e = Vt[1]; a = (Q - c) @ d; b = (Q - c) @ e
        L = a.max() - a.min() + R; W = b.max() - b.min() + R
        if not (5 <= L <= 50 and 1.0 <= W <= 3.8): continue
        if npx * R * R / (L * W) < 0.65: continue
        if d[1] < 0 or (d[1] == 0 and d[0] < 0): d = -d
        bars.append({'c': c, 'd': d, 'L': float(L), 'W': float(W)}); keep[k] = True
    find_bars.core = keep[lab]
    return bars

def cluster(bars):
    n = len(bars); par = list(range(n))
    def f(i):
        while par[i] != i: par[i] = par[par[i]]; i = par[i]
        return i
    C = np.array([b['c'] for b in bars]) if bars else np.zeros((0, 2)); tr = shapely.STRtree(shapely.points(C)) if n else None
    for i, b in enumerate(bars):
        for j in tr.query(shapely.Point(b['c']).buffer(30)):
            if j <= i: continue
            bj = bars[j]
            if abs(b['d'] @ bj['d']) < np.cos(np.radians(6)): continue
            dv = bj['c'] - b['c']; e = np.array([-b['d'][1], b['d'][0]])
            pe = abs(dv @ e)
            if 2.5 <= pe <= 14 and abs(dv @ b['d']) <= 3 * pe + 3: par[f(i)] = f(j)
    g = {}
    for i in range(n): g.setdefault(f(i), []).append(i)
    cl = [v for v in g.values() if len(v) >= 2]
    # merge clusters of one crosswalk split by a car or wear: same bar direction, centres on one crossing line
    def line_of(v):
        C = np.array([bars[i]['c'] for i in v]); d = axial([bars[i]['d'] for i in v])
        if len(v) >= 2:
            U, S, Vt = np.linalg.svd(C - C.mean(0)); ax = Vt[0]
        else: ax = np.array([-d[1], d[0]])
        return C, d, ax
    merged = True
    while merged:
        merged = False
        for i in range(len(cl)):
            for j in range(i + 1, len(cl)):
                Ci, di, ai = line_of(cl[i]); Cj, dj, aj = line_of(cl[j])
                if abs(di @ dj) < np.cos(np.radians(5)): continue
                big, sm = (i, j) if len(cl[i]) >= len(cl[j]) else (j, i)
                Cb, db, ab = line_of(cl[big]); Cs = np.array([bars[k]['c'] for k in cl[sm]])
                nrm = np.array([-ab[1], ab[0]]); off = np.abs((Cs - Cb.mean(0)) @ nrm)
                gap = np.min(np.linalg.norm(Cs[:, None] - Cb[None], axis=2))
                if off.max() < 4 and gap < 25:
                    cl[big] = cl[big] + cl[sm]; cl.pop(sm); merged = True; break
            if merged: break
    return [v for v in cl if len(v) >= 4]

def frame_for(cl, bars, curbs_u, node_xy):
    B = [bars[i] for i in cl]; d = axial([b['d'] for b in B])
    C = np.array([b['c'] for b in B]); c = C.mean(0)
    if node_xy is not None and (c - node_xy) @ d < 0: d = -d
    t = d; n = np.array([-t[1], t[0]]); o = (C - c) @ n; omin, omax = o.min(), o.max()
    side = {}
    for sg in (1, -1):
        seg = shapely.LineString([c, c + sg * n * 120]); h = seg.intersection(curbs_u)
        ds = sorted(float((np.array(q.coords[0]) - c) @ n) * sg for q in getattr(h, 'geoms', [h]) if q.geom_type == 'Point')
        ext = omax if sg > 0 else -omin
        ds = [x for x in ds if x > ext - 2]
        side[sg] = ds[0] if ds else None
    lft = side[1] if side[1] is not None else omax + 6; rgt = -side[-1] if side[-1] is not None else omin - 6
    return {'t': t, 'n': n, 'origin': c, 'curb_left': float(lft), 'curb_right': float(rgt), 'width': float(lft - rgt),
            'curb_hits': (side[1] is not None, side[-1] is not None)}

def process_cell(aer, box, curbs_u, nodes_xy, oneway_of=None, road=None):
    """box: (x0, y0, x1, y1) EPSG:2229. nodes_xy: array of junction nodes. Returns features, rows."""
    xs, ys, img = raster(aer, *box); paint, yel = paint_mask(img); bars = find_bars(paint, xs, ys)
    if road is not None: bars = [b for b in bars if road.contains(shapely.Point(b['c']))]
    cls = cluster(bars)
    ntr = shapely.STRtree(shapely.points(nodes_xy)) if len(nodes_xy) else None
    def one(cl, nid):
        c = np.mean([bars[i]['c'] for i in cl], 0)
        j = ntr.nearest(shapely.Point(c)) if ntr is not None else None
        nxy = nodes_xy[j] if j is not None and np.linalg.norm(nodes_xy[j] - c) < 250 else None
        F = frame_for(cl, bars, curbs_u, nxy)
        O, t, n = F['origin'], F['t'], F['n']; Lm = max(bars[i]['L'] for i in cl)
        # skewed crosswalks drift along the strip: widen the along range by the skew times the cross range, so end bars are not cut off
        oo = np.array([(bars[i]['c'] - O) @ n for i in cl]); so = np.array([(bars[i]['c'] - O) @ t for i in cl])
        bsk = abs(float(np.polyfit(oo, so, 1)[0])) if len(cl) >= 3 and np.ptp(oo) > 4 else 0.0; bsk = min(bsk, 3.0)
        ext = bsk * (max(abs(F['curb_left']), abs(F['curb_right'])) + 40)
        r = X.read_leg(aer, F, smax=Lm / 2 + 60 + ext, s0=-(Lm / 2 + 25 + ext), pad=40)
        if r is None: return None, {'cl': nid, 'status': 'outside mosaic'}
        ss, offs, im2, p2 = r
        bl = [(float((bars[i]['c'] - O) @ n), float((bars[i]['c'] - O) @ t - bars[i]['L'] / 2), float((bars[i]['c'] - O) @ t + bars[i]['L'] / 2), bars[i]['W']) for i in cl]
        xw = X.fit_bars(bl) or X.find_crosswalks(ss, offs, p2)
        if not xw: return None, {'cl': nid, 'status': 'cluster, no crosswalk fit', 'n': len(cl)}
        # approach side = the side with lane lines (the junction side has almost none); flip the frame if the node guess was wrong
        def dens(a, b_):
            i0, i1 = int((a - ss[0]) / X.R), int((b_ - ss[0]) / X.R); i0 = max(0, i0); i1 = min(p2.shape[1], i1)
            return float(p2[:, i0:i1].mean()) if i1 - i0 > 20 else 0.0
        fw, bk = dens(xw[0]['far'] + 12, xw[0]['far'] + 45), dens(xw[0]['near'] - 45, xw[0]['near'] - 12)
        if bk > 3 * fw + 0.01:
            F = dict(F, t=-t, n=-n, curb_left=-F['curb_right'], curb_right=-F['curb_left'], side_flipped=True); O, t, n = F['origin'], F['t'], F['n']
            ext = bsk * (max(abs(F['curb_left']), abs(F['curb_right'])) + 40)
            r = X.read_leg(aer, F, smax=Lm / 2 + 60 + ext, s0=-(Lm / 2 + 25 + ext), pad=40)
            if r is None: return None, {'cl': nid, 'status': 'outside mosaic'}
            ss, offs, im2, p2 = r
            bl = [(float((bars[i]['c'] - O) @ n), float((bars[i]['c'] - O) @ t - bars[i]['L'] / 2), float((bars[i]['c'] - O) @ t + bars[i]['L'] / 2), bars[i]['W']) for i in cl]
            xw = X.fit_bars(bl) or X.find_crosswalks(ss, offs, p2)
            if not xw: return None, {'cl': nid, 'status': 'cluster, no crosswalk fit', 'n': len(cl)}
        # bar direction from the paint: per bar, the paint centroid across the bar along its length; a slope means the frame is rotated off the bars
        for _r in range(2):
            sl_ = []
            for (bo, bs0, bs1, bW) in bl:
                ri = np.where(np.abs(offs - bo) <= bW / 2 + 1.2)[0]
                c0_, c1_ = int((bs0 + 1.0 - ss[0]) / X.R), int((bs1 - 1.0 - ss[0]) / X.R)
                if len(ri) < 4 or c0_ < 0 or c1_ > p2.shape[1] or c1_ - c0_ < 25: continue
                sub = p2[ri, c0_:c1_].astype(float); wsum = sub.sum(0); okc_ = wsum >= 3
                if okc_.sum() < 20: continue
                cen = (sub * offs[ri][:, None]).sum(0)[okc_] / wsum[okc_]; sc_ = ss[c0_:c1_][okc_]
                sl_.append(np.polyfit(sc_, cen, 1)[0])
            if len(sl_) < 4: break
            dth = float(np.arctan(np.median(sl_)))
            if abs(np.degrees(dth)) < 1.0 or abs(np.degrees(dth)) > 15: break
            t2 = np.cos(dth) * t + np.sin(dth) * n; t2 /= np.linalg.norm(t2); n2 = np.array([-t2[1], t2[0]])
            F = dict(F, t=t2, n=n2, rotated_deg=round(float(np.degrees(dth)), 1) + F.get('rotated_deg', 0)); O, t, n = F['origin'], F['t'], F['n']
            r = X.read_leg(aer, F, smax=Lm / 2 + 60 + ext, s0=-(Lm / 2 + 25 + ext), pad=40)
            if r is None: return None, {'cl': nid, 'status': 'outside mosaic'}
            ss, offs, im2, p2 = r
            bl = [(float((bars[i]['c'] - O) @ n), float((bars[i]['c'] - O) @ t - bars[i]['L'] / 2), float((bars[i]['c'] - O) @ t + bars[i]['L'] / 2), bars[i]['W']) for i in cl]
            xw = X.fit_bars(bl) or X.find_crosswalks(ss, offs, p2)
            if not xw: return None, {'cl': nid, 'status': 'cluster, no crosswalk fit', 'n': len(cl)}
        # bar length (= crosswalk width along the bars) from the bars themselves: upper quartile, since shadow and wear only shorten a read bar
        Ls = np.array([bars[i]['L'] for i in cl]); Lq = float(np.percentile(Ls, 75)) if len(Ls) >= 4 else float(Ls.max())
        x0 = dict(xw[0]); mid_ = (x0['near'] + x0['far']) / 2
        if Lq > x0['raw'] + 0.75: x0.update(raw=Lq, near=mid_ - Lq / 2, far=mid_ + Lq / 2)
        xw = [x0]
        res = X.build(F, xw[0], ss, offs, im2, p2, curbs_u, None)
        if res is None: return None, {'cl': nid, 'status': 'no bars fit'}
        fs, q = res
        q.update(cl=nid, rotated_deg=F.get('rotated_deg', 0.0), side_flipped=F.get('side_flipped', False), n_cluster=len(cl), midblock=nxy is None, curb_hits=F['curb_hits'], width=round(F['width'], 1))
        if q['bars_seen'] < 0.5 * q['bars_drawn']: return None, dict(q, status='held: under half the bars seen')
        return fs, dict(q, status='crosswalk')
    cls = [list(c) for c in cls]; res = [one(c, f'c{k}') for k, c in enumerate(cls)]
    # one crosswalk split into two clusters: drawn bars overlap or touch with the same direction -> merge clusters, rebuild
    for _ in range(6):
        hull = {k: shapely.unary_union([g for kind, g, pr in r[0] if kind == 'crosswalk_bar']).convex_hull for k, r in enumerate(res) if r[0]}
        dirs = {k: axial([bars[i]['d'] for i in cls[k]]) for k in hull}
        pair = next(((i, j) for i in hull for j in hull if i < j and abs(dirs[i] @ dirs[j]) / np.linalg.norm(dirs[i]) / np.linalg.norm(dirs[j]) > np.cos(np.radians(6))
                     and hull[i].buffer(2).intersects(hull[j])), None)
        if pair is None: break
        i, j = pair; cls[i] = cls[i] + cls[j]; cls[j] = []; res[j] = (None, {'cl': f'c{j}', 'status': f'merged into c{i}'}); res[i] = one(cls[i], f'c{i}')
    feats = []; rows = []
    for k, (fs, q) in enumerate(res):
        rows.append(q)
        if fs:
            for kind, g, pr in fs: feats.append({'type': 'Feature', 'geometry': shapely.geometry.mapping(g), 'properties': dict(pr, kind=kind, cl=f'c{k}')})
    drawn_u = shapely.unary_union([shapely.geometry.shape(f['geometry']) for f in feats if f['properties']['kind'] == 'crosswalk_bar'])
    inxw = set(i for c_ in cls for i in c_)
    missed = [i for i in inxw if drawn_u.is_empty or not drawn_u.buffer(0.75).contains(shapely.Point(bars[i]['c']))]
    rows.append({'cl': 'qa', 'status': 'qa', 'cluster_bars': len(inxw), 'cluster_bars_not_drawn': len(missed),
                 'missed_xy': [[round(float(v), 1) for v in bars[i]['c']] for i in missed]})
    # two-line (transverse) crosswalks
    lines = find_lines(paint, find_bars.core, xs, ys)
    if road is not None: lines = [l for l in lines if road.contains(shapely.Point(l['c']))]
    cl_list = [g for g in getattr(curbs_u, 'geoms', [curbs_u]) if g.geom_type == 'LineString']; ct = shapely.STRtree(cl_list)
    pairs, singles = pair_transverse(lines, cl_list, ct)
    xwp = [shapely.geometry.shape(f['geometry']) for f in feats if f['properties']['kind'] == 'crosswalk_bar']
    xwu = shapely.unary_union(xwp).buffer(3) if xwp else None
    for k, (a, b, sp, ov) in enumerate(pairs):
        c = (a['c'] + b['c']) / 2
        if xwu is not None and xwu.contains(shapely.Point(c)): continue
        j = ntr.nearest(shapely.Point(c)) if ntr is not None else None
        nxy = nodes_xy[j] if j is not None and np.linalg.norm(nodes_xy[j] - c) < 250 else None
        nid = f't{k}'
        if min(a['L'], b['L']) < 20:
            # a two-line crosswalk spans the roadway; short line pairs are parking stalls, stubs or legends
            rows.append({'cl': nid, 'status': 'two-line candidate held: lines under 20 ft', 'length_read': round(min(a['L'], b['L']), 1)}); continue
        fs, q = build_transverse(a, b, singles, curbs_u, nxy)
        rows.append(dict(q, cl=nid, status='crosswalk', midblock=nxy is None))
        for kind, g, pr in fs: feats.append({'type': 'Feature', 'geometry': shapely.geometry.mapping(g), 'properties': dict(pr, kind=kind, cl=nid)})
    return feats, rows, bars, cls

def find_lines(paint, core, xs, ys):
    """Transverse-style lines: 0.6-2.2 ft wide, 8 ft or longer, not part of a bar. Hough on the skeleton, width read across."""
    import cv2
    from skimage.morphology import skeletonize
    th = ndimage.binary_opening(paint, structure=disk(1)) & ~ndimage.binary_dilation(core, iterations=3)
    sk = skeletonize(th).astype(np.uint8) * 255
    segs = cv2.HoughLinesP(sk, 1, np.pi / 360, threshold=30, minLineLength=40, maxLineGap=15)
    out = []
    if segs is None: return out
    for x0, y0, x1, y1 in segs.reshape(-1, 4):
        p0 = np.array([xs[x0], ys[y0]]); p1 = np.array([xs[x1], ys[y1]]); d = p1 - p0; L = np.linalg.norm(d)
        if L < 8: continue
        d /= L; e = np.array([-d[1], d[0]]); ws = []
        for s in np.arange(1, L - 1, 1.0):
            q = p0 + d * s + e[None, :] * np.arange(-2.5, 2.51, R)[:, None]
            jj = np.round((q[:, 0] - xs[0]) / R).astype(int); ii = np.round((ys[0] - q[:, 1]) / R).astype(int)
            okk = (ii >= 0) & (jj >= 0) & (ii < th.shape[0]) & (jj < th.shape[1])
            v = np.zeros(len(q), bool); v[okk] = th[ii[okk], jj[okk]]
            mid = len(v) // 2
            if not v[mid - 2:mid + 3].any(): continue
            k0 = k1 = mid + int(np.argmax(v[mid - 2:mid + 3])) - 2
            while k0 > 0 and v[k0 - 1]: k0 -= 1
            while k1 < len(v) - 1 and v[k1 + 1]: k1 += 1
            ws.append((k1 - k0 + 1) * R)
        if len(ws) < 0.6 * (L - 2): continue
        W = float(np.median(ws))
        if not (0.6 <= W <= 2.2): continue
        if d[1] < 0 or (d[1] == 0 and d[0] < 0): d = -d; p0, p1 = p1, p0
        out.append({'c': (p0 + p1) / 2, 'd': d, 'L': float(L), 'W': W, 'a0': p0, 'a1': p1})
    # merge collinear pieces (cars, wear)
    out.sort(key=lambda l: -l['L']); merged = []
    for l in out:
        for mm in merged:
            if abs(l['d'] @ mm['d']) > np.cos(np.radians(3)):
                e = np.array([-mm['d'][1], mm['d'][0]]); off = abs((l['c'] - mm['c']) @ e)
                s = [(p - mm['c']) @ mm['d'] for p in (l['a0'], l['a1'], mm['a0'], mm['a1'])]
                gap = max(min(s[0], s[1]) - max(s[2], s[3]), min(s[2], s[3]) - max(s[0], s[1]))
                if off < 0.8 and gap < 25:
                    lo, hi = min(s), max(s); mm['a0'] = mm['c'] + mm['d'] * lo; mm['a1'] = mm['c'] + mm['d'] * hi
                    mm['L'] = hi - lo; mm['n'] = mm.get('n', 1) + 1; break
        else: merged.append(dict(l))
    return merged

def curb_dir(curbs_list, tree, p):
    i = tree.nearest(shapely.Point(p)); g = curbs_list[i]; s = g.project(shapely.Point(p))
    a = np.array(g.interpolate(max(0, s - 3)).coords[0]); b = np.array(g.interpolate(min(g.length, s + 3)).coords[0])
    d = b - a; nd = np.linalg.norm(d); return (d / nd if nd > 0 else None), g.distance(shapely.Point(p))

def pair_transverse(lines, curbs_list, tree):
    """Pairs of parallel lines 6-20 ft apart, overlapping 60%+, crossing the street (40+ deg to the nearest curb)."""
    ok = []
    for l in lines:
        cd, dist = curb_dir(curbs_list, tree, l['c'])
        if cd is None or l['L'] < 12: continue
        if abs(cd @ l['d']) > np.cos(np.radians(40)): continue      # runs along the street: lane line, edge line
        ok.append(l)
    pairs = []; used = set()
    cand = []
    for i, a in enumerate(ok):
        for j, b in enumerate(ok):
            if j <= i or abs(a['d'] @ b['d']) < np.cos(np.radians(4)): continue
            e = np.array([-a['d'][1], a['d'][0]]); sp = abs((b['c'] - a['c']) @ e)
            if not 8.5 <= sp <= 26: continue
            s = sorted([(p - a['c']) @ a['d'] for p in (a['a0'], a['a1'])]); t = sorted([(p - a['c']) @ a['d'] for p in (b['a0'], b['a1'])])
            ov = min(s[1], t[1]) - max(s[0], t[0])
            if ov < 0.6 * min(a['L'], b['L']) or ov < 10: continue
            cand.append((-ov, sp, i, j))
    for ov, sp, i, j in sorted(cand):
        if i in used or j in used: continue
        used |= {i, j}; pairs.append((ok[i], ok[j], sp, -ov))
    return pairs, [l for k, l in enumerate(ok) if k not in used]

def road_area(legs, box):
    """Coarse street area from the junction legs: each leg buffered by half its width + 12 ft, plus a 70 ft disc at each node."""
    B = shapely.box(*box).buffer(300); gs = []
    for lid, cls, w, pl in legs:
        ln = shapely.LineString(pl)
        if not ln.intersects(B): continue
        gs.append(ln.buffer(max(w or 30, 30) / 2 + 12, cap_style='flat')); gs.append(shapely.Point(pl[0]).buffer(70))
    return shapely.unary_union(gs) if gs else None

def curb_ends(p, d, curbs_u, lo, hi, reach=12):
    """Extend a line through p along d to the nearest curb on each side (searching from the painted ends +-reach)."""
    res = []
    for sg, e in ((-1, lo), (1, hi)):
        seg = shapely.LineString([p + d * (e - sg * 6), p + d * (e + sg * reach)]); h = seg.intersection(curbs_u)
        pts = [float((np.array(q.coords[0]) - p) @ d) for q in getattr(h, 'geoms', [h]) if q.geom_type == 'Point']
        pts = [x for x in pts if sg * (x - e) > -6]
        res.append((min(pts, key=lambda x: sg * x), True) if pts else (e, False))
    return res

def build_transverse(a, b, singles, curbs_u, node_xy):
    d = a['d'] + (b['d'] if a['d'] @ b['d'] > 0 else -b['d']); d /= np.linalg.norm(d); e = np.array([-d[1], d[0]])
    c = (a['c'] + b['c']) / 2; oa = float((a['c'] - c) @ e); ob = float((b['c'] - c) @ e)
    sp = abs(oa - ob); W = max(10.0, float(np.round(sp))); sg = 1 if oa > ob else -1
    feats = []; flags = []; ends = []
    for o in (sg * W / 2, -sg * W / 2):
        p = c + e * o; ls = [((q - p) @ d) for l in (a, b) for q in (l['a0'], l['a1'])]
        (s0, h0), (s1, h1) = curb_ends(p, d, curbs_u, min(ls), max(ls))
        if not (h0 and h1): flags.append('edge end without curb hit')
        ends.append((p, s0, s1)); feats.append(('crosswalk_line', shapely.LineString([p + d * s0, p + d * s1]).buffer(0.5, cap_style='flat'), {}))
    q = {'style': 'transverse', 'width_ft': W, 'width_read': round(sp, 2), 'line_w': round((a['W'] + b['W']) / 2, 2),
         'length_read': round(min(a['L'], b['L']), 1)}
    # painted stop bar: a single line parallel within 6 deg, 4-30 ft beyond the outer line, on the side away from the junction
    out = e if node_xy is None or (c - node_xy) @ e > 0 else -e
    outer = c + out * W / 2; best = None
    for l in singles:
        if abs(l['d'] @ d) < np.cos(np.radians(6)): continue
        g = float((l['c'] - outer) @ out)
        if 3 <= g <= 30 and (best is None or g < best[0]): best = (g, l)
    if best:
        g, l = best; q['stop_bar'] = {'src': 'paint', 'clear_ft': round(g - 0.5, 1)}
        feats.append(('stop_bar', shapely.LineString([l['a0'], l['a1']]).buffer(0.5, cap_style='flat'), {'src': 'paint', 'flag': 'stop bar under 4 ft clear' if g - 0.5 < 3.7 else None}))
        if g - 0.5 < 3.7: flags.append('stop bar under 4 ft clear')
    else: q['stop_bar'] = None
    q['flags'] = flags
    return feats, q
