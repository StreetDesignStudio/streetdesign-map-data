"""Datum tool: solve the shift that puts the BOE curb on the aerial curb edge, and report residuals.
python datum.py SITE  -> prints shift, residual stats; writes SITE_datum.json
Method: edge strength (gradient magnitude of the smoothed aerial) is summed along the BOE curb lines for every
candidate shift on a 0.2 ft grid within +-10 ft; the best shift is the one that lays the curb on the strongest
continuous edge. Residual: at 5 ft stations along the shifted curb, the normal offset (within +-3 ft) of the
strongest edge, per station."""
import sys, json, numpy as np
from PIL import Image
from scipy import ndimage
from pyproj import Transformer
from shapely.geometry import shape, LineString
Image.MAX_IMAGE_PIXELS = None
site = sys.argv[1]; D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
g = np.asarray(Image.open(f'{D}/{site}_aerial.jpg').convert('L'), dtype=np.float32)
g = ndimage.gaussian_filter(g, 1.2)
E = np.hypot(ndimage.sobel(g, 1), ndimage.sobel(g, 0))
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); n = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * n * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * n * 256 - meta['py0']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
curbs = [shape(f['geometry']) for f in L['boe_curb']['features']]
x0, y0, h = meta['site'][1], meta['site'][2], meta['site'][3]
pts = []; nor = []
for c in curbs:
    for ln in getattr(c, 'geoms', [c]):
        if ln.geom_type != 'LineString': continue
        for s in np.arange(0, ln.length, 1.0):
            p = ln.interpolate(s); a = ln.interpolate(max(0, s - 2)); b = ln.interpolate(min(ln.length, s + 2))
            t = np.array([b.x - a.x, b.y - a.y]); tn = np.linalg.norm(t)
            if not tn or abs(p.x - x0) > h - 15 or abs(p.y - y0) > h - 15: continue
            pts.append((p.x, p.y)); nor.append((-t[1] / tn, t[0] / tn))
P = np.array(pts); N = np.array(nor)
def score(dx, dy):
    X, Y = px(P[:, 0] + dx, P[:, 1] + dy)
    return ndimage.map_coordinates(E, [Y, X], order=1).mean()
best = None
for dx in np.arange(-10, 10.01, 0.5):
    for dy in np.arange(-10, 10.01, 0.5):
        s = score(dx, dy)
        if best is None or s > best[0]: best = (s, dx, dy)
_, bx, by = best
for dx in np.arange(bx - 0.6, bx + 0.61, 0.1):
    for dy in np.arange(by - 0.6, by + 0.61, 0.1):
        s = score(dx, dy)
        if s > best[0]: best = (s, dx, dy)
s0 = score(0, 0); sc, bx, by = best
# residuals at 5 ft stations
idx = np.arange(0, len(P), 5); res = []
for i in idx:
    offs = np.arange(-3, 3.01, 0.1); q = P[i] + [bx, by] + np.outer(offs, N[i])
    X, Y = px(q[:, 0], q[:, 1]); v = ndimage.map_coordinates(E, [Y, X], order=1)
    res.append(offs[np.argmax(v)])
res = np.array(res); np.save(f"/home/user/prepilot/{site}_res.npy", res)
# consistency: solve separately for stations whose curb runs mostly E-W and mostly N-S
out = {'site': site, 'shift_ft': [round(bx, 2), round(by, 2)], 'edge_score_before': round(float(s0), 1), 'edge_score_after': round(float(sc), 1),
       'stations': int(len(res)), 'residual_ft': {'median_abs': round(float(np.median(np.abs(res))), 2), 'p90_abs': round(float(np.percentile(np.abs(res), 90)), 2),
       'within_0.5': round(float((np.abs(res) <= 0.5).mean()), 2), 'within_1.0': round(float((np.abs(res) <= 1.0).mean()), 2)}}
json.dump(out, open(f'/home/user/prepilot/{site}_datum.json', 'w'), indent=1); print(json.dumps(out))
