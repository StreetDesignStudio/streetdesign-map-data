"""Map-space crosswalk finder: bars are found in a north-up raster of the cell, independent of leg geometry.
bars -> clusters (same direction, regular spacing) -> local frame per cluster (t along the bars) -> xwcity.find_crosswalks/build."""
import numpy as np, shapely
from scipy import ndimage
import xwcity as X
R = X.R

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
    white = (v > bg + np.where(bg > 150, 18, 22)) & (sat < 0.35)
    return white | yel, yel

def disk(r):
    k = np.arange(-r, r + 1); return (k[:, None] ** 2 + k[None, :] ** 2) <= r * r

def find_bars(paint, xs, ys):
    core = ndimage.binary_opening(paint, structure=disk(3))          # kills lines under ~1.2 ft wide
    core = ndimage.binary_closing(core, structure=disk(1))
    lab, nl = ndimage.label(core); bars = []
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
        bars.append({'c': c, 'd': d, 'L': float(L), 'W': float(W)})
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
    return [v for v in g.values() if len(v) >= 4]

def frame_for(cl, bars, curbs_u, node_xy):
    B = [bars[i] for i in cl]; d = np.mean([b['d'] for b in B], 0); d /= np.linalg.norm(d)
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

def process_cell(aer, box, curbs_u, nodes_xy, oneway_of=None):
    """box: (x0, y0, x1, y1) EPSG:2229. nodes_xy: array of junction nodes. Returns features, rows."""
    xs, ys, img = raster(aer, *box); paint, yel = paint_mask(img); bars = find_bars(paint, xs, ys); cls = cluster(bars)
    ntr = shapely.STRtree(shapely.points(nodes_xy)) if len(nodes_xy) else None
    feats = []; rows = []
    for k, cl in enumerate(cls):
        c = np.mean([bars[i]['c'] for i in cl], 0)
        j = ntr.nearest(shapely.Point(c)) if ntr is not None else None
        nxy = nodes_xy[j] if j is not None and np.linalg.norm(nodes_xy[j] - c) < 250 else None
        F = frame_for(cl, bars, curbs_u, nxy); nid = f'c{k}'
        O, t, n = F['origin'], F['t'], F['n']; Lm = max(bars[i]['L'] for i in cl)
        r = X.read_leg(aer, F, smax=Lm / 2 + 60, s0=-(Lm / 2 + 25))
        if r is None: rows.append({'cl': nid, 'status': 'outside mosaic'}); continue
        ss, offs, im2, p2 = r
        bl = [(float((bars[i]['c'] - O) @ n), float((bars[i]['c'] - O) @ t - bars[i]['L'] / 2), float((bars[i]['c'] - O) @ t + bars[i]['L'] / 2), bars[i]['W']) for i in cl]
        xw = X.fit_bars(bl) or X.find_crosswalks(ss, offs, p2)
        if not xw: rows.append({'cl': nid, 'status': 'cluster, no crosswalk fit', 'n': len(cl)}); continue
        res = X.build(F, xw[0], ss, offs, im2, p2, curbs_u, None if nxy is not None else None)
        if res is None: rows.append({'cl': nid, 'status': 'no bars fit'}); continue
        fs, q = res
        q.update(cl=nid, n_cluster=len(cl), midblock=nxy is None, curb_hits=F['curb_hits'], width=round(F['width'], 1))
        if q['bars_seen'] < 0.5 * q['bars_drawn']: rows.append(dict(q, status='held: under half the bars seen')); continue
        rows.append(dict(q, status='crosswalk'))
        for kind, g, pr in fs: feats.append({'type': 'Feature', 'geometry': shapely.geometry.mapping(g), 'properties': dict(pr, kind=kind, cl=nid)})
    return feats, rows, bars, cls
