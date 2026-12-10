"""Crosswalk reader v2, map space. Resample the aerial to a north-up EPSG:2229 grid (0.2 ft) around the junction,
mask paint (white/yellow over local road background), split into connected components, keep bar-shaped ones
(6-20 ft long, 0.8-3.5 ft wide), chain bars of one orientation into continental crosswalks, and long thin lines
into transverse lines (crosswalk edges or stop bars). Writes SITE_xwbars.json and a debug image."""
import sys, json, numpy as np, shapely, shapely.affinity
from PIL import Image, ImageDraw
from scipy import ndimage
from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site = sys.argv[1]; HALF = float(sys.argv[2]) if len(sys.argv) > 2 else 220
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
M = json.load(open(f'/home/user/prepilot/{site}_model.json')); J = np.array(M['junction_xy'])
A = np.asarray(Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'), dtype=np.float32)
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
R = 0.2; xs = np.arange(J[0] - HALF, J[0] + HALF, R); ys = np.arange(J[1] + HALF, J[1] - HALF, -R)
GX, GY = np.meshgrid(xs, ys)
X, Y = px(GX.ravel(), GY.ravel())
img = np.stack([ndimage.map_coordinates(A[..., c], [Y, X], order=1).reshape(GX.shape) for c in range(3)], -1)
np.save(f'/home/user/prepilot/xw/{site}_grid.npy', img.astype(np.uint8))
v = img.max(-1); sat = (img.max(-1) - img.min(-1)) / np.maximum(img.max(-1), 1)
bg = ndimage.median_filter(v[::4, ::4], size=15); bg = ndimage.zoom(bg, (v.shape[0] / bg.shape[0], v.shape[1] / bg.shape[1]), order=1)[:v.shape[0], :v.shape[1]]
white = (v > bg + 35) & (sat < 0.22)
yellow = (v > bg + 20) & (img[..., 0] > img[..., 2] + 30) & (img[..., 1] > img[..., 2] + 18)
paint = ndimage.binary_opening(white | yellow, iterations=1)
lab, n = ndimage.label(paint)
objs = ndimage.find_objects(lab)
comps = []
for k, sl in enumerate(objs, 1):
    m = lab[sl] == k; cnt = m.sum()
    if cnt < 40: continue
    yy, xx = np.nonzero(m); yy = yy + sl[0].start; xx = xx + sl[1].start
    P = np.c_[xs[xx], ys[yy]]; c = P.mean(0); U, S, Vt = np.linalg.svd(P - c, full_matrices=False)
    d = Vt[0]; pr = (P - c) @ d; pq = (P - c) @ Vt[1]
    Lg = pr.max() - pr.min() + R; Wd = pq.max() - pq.min() + R
    fill = cnt * R * R / max(Lg * Wd, 1e-6)
    ang = (np.degrees(np.arctan2(d[1], d[0])) + 180) % 180
    col = 'Y' if yellow[yy, xx].mean() > 0.5 else 'W'
    comps.append({'c': c.tolist(), 'ang': float(ang), 'L': float(Lg), 'W': float(Wd), 'fill': float(fill), 'col': col, 'end0': (c + d * pr.min()).tolist(), 'end1': (c + d * pr.max()).tolist()})
bars = [i for i, q in enumerate(comps) if 2 <= q['L'] <= 24 and 0.8 <= q['W'] <= 3.8 and q['fill'] > 0.4 and q['L'] / q['W'] > 1.1]
lines = [i for i, q in enumerate(comps) if q['L'] > 14 and q['W'] <= 2.2 and q['L'] / q['W'] > 8]
# chain bars
def adiff(a, b): d = abs(a - b) % 180; return min(d, 180 - d)
parent = list(range(len(comps)))
def find(i):
    while parent[i] != i: parent[i] = parent[parent[i]]; i = parent[i]
    return i
for a in bars:
    for b in bars:
        if b <= a: continue
        qa, qb = comps[a], comps[b]
        if adiff(qa['ang'], qb['ang']) > 10: continue
        d = np.radians(qa['ang']); u = np.array([np.cos(d), np.sin(d)]); w = np.array([-u[1], u[0]])
        dv = np.array(qb['c']) - np.array(qa['c'])
        along, across = abs(dv @ u), abs(dv @ w)
        if (across < 1.5 and along < 14) or (1.5 <= across < 8.5 and along < 9): parent[find(a)] = find(b)
groups = {}
for a in bars: groups.setdefault(find(a), []).append(a)
xws = []
for g in groups.values():
    if len(g) < 4: continue
    _a = np.radians(comps[g[0]]['ang']); _w = np.array([-np.sin(_a), np.cos(_a)])
    _t = np.sort([np.array(comps[i]['c']) @ _w for i in g]); rows = 1 + int((np.diff(_t) > 1.5).sum())
    if rows < 4: continue
    angs = np.array([comps[i]['ang'] for i in g]); ref = angs[0]
    a = np.degrees(np.arctan2(np.mean(np.sin(np.radians(2 * angs))), np.mean(np.cos(np.radians(2 * angs))))) / 2 % 180
    u = np.array([np.cos(np.radians(a)), np.sin(np.radians(a))]); w = np.array([-u[1], u[0]])
    C = np.array([comps[i]['c'] for i in g]); c0 = C.mean(0)
    e0 = np.array([min((np.array(comps[i]['end0']) - c0) @ u, (np.array(comps[i]['end1']) - c0) @ u) for i in g])
    e1 = np.array([max((np.array(comps[i]['end0']) - c0) @ u, (np.array(comps[i]['end1']) - c0) @ u) for i in g])
    t = np.sort((C - c0) @ w)
    xws.append({'n_bars': len(g), 'ang': float(a), 'centre': c0.tolist(), 'u': u.tolist(), 'w': w.tolist(),
                'edge0': float(np.percentile(e0, 15)), 'edge1': float(np.percentile(e1, 85)), 'rows': rows, 'edge_sd': float(np.std(e0) + np.std(e1)) / 2,
                'span': [float(t[0]), float(t[-1])], 'bar_w': float(np.median([comps[i]['W'] for i in g])),
                'bar_gap': float(np.median(np.diff(t))) if len(t) > 1 else None, 'col': max(set(comps[i]['col'] for i in g), key=[comps[i]['col'] for i in g].count), 'bars': g})
out = {'site': site, 'grid': {'x0': float(xs[0]), 'y0': float(ys[0]), 'R': R}, 'components': comps, 'crosswalks': xws, 'lines': lines}
json.dump(out, open(f'/home/user/prepilot/{site}_xwbars.json', 'w'))
# debug image
im = Image.fromarray(img.astype(np.uint8)); d = ImageDraw.Draw(im)
def P2(p): return ((p[0] - xs[0]) / R, (ys[0] - p[1]) / R)
for i in lines:
    q = comps[i]; d.line([P2(q['end0']), P2(q['end1'])], fill=(255, 140, 0), width=4)
for x in xws:
    c0 = np.array(x['centre']); u = np.array(x['u']); w = np.array(x['w'])
    for e in (x['edge0'], x['edge1']):
        d.line([P2(c0 + u * e + w * x['span'][0]), P2(c0 + u * e + w * x['span'][1])], fill=(255, 0, 255), width=5)
    for i in x['bars']:
        d.line([P2(comps[i]['end0']), P2(comps[i]['end1'])], fill=(0, 255, 255), width=2)
im.thumbnail((1800, 1800)); im.save(f'/home/user/prepilot/xw/{site}_xwbars_debug.jpg', quality=88)
print(len(comps), 'components', len(bars), 'bars', len(lines), 'lines', len(xws), 'crosswalks')
for x in xws: print({k: (round(v, 1) if isinstance(v, float) else v) for k, v in x.items() if k not in ('bars', 'u', 'w', 'centre')})
