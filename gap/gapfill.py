"""Curb gap fill (reads the cached LARIAC6 z20 tiles, about 0.4 ft per pixel, with 4 requests at a time) from the LARIAC6 2020 aerial (runs on the GitHub runner, which can reach the county image server).

For each gap (centerline interval on one side with no curb line) a chip of the aerial is read, a cross-profile is
taken every 2.5 ft, and the dark-to-light edge (asphalt to gutter) is found near the prior offset. The edge is
calibrated against the existing curb line 40 ft either side of the gap. A gap is filled only where most stations
show a clear edge on a straight or smoothly varying offset; the rest stays open and is listed.
"""
import json, sys, io, math, time, urllib.request, urllib.parse, concurrent.futures as cf
import numpy as np
from PIL import Image
from shapely.geometry import LineString
TILE = 'https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/tile/{z}/{y}/{x}'
Z = 20
from pyproj import Transformer
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
import threading
_cache = {}; _lock = threading.Lock()
def tile(x, y):
    k = (x, y)
    with _lock:
        if k in _cache: return _cache[k]
    for a in range(4):
        try:
            b = urllib.request.urlopen(TILE.format(z=Z, x=x, y=y), timeout=30).read()
            im = np.asarray(Image.open(io.BytesIO(b)).convert('L'), dtype=np.float32); break
        except Exception as e:
            im = None; time.sleep(1 + 2 * a)
    with _lock:
        if len(_cache) > 4000: _cache.clear()
        _cache[k] = im
    return im
def gpx(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); n = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * n * 256, (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * n * 256
class Mosaic:
    def __init__(self, x0, y0, x1, y1):
        X, Y = gpx(np.array([x0, x1, x0, x1]), np.array([y0, y0, y1, y1]))
        self.tx0, self.tx1 = int(X.min() // 256), int(X.max() // 256); self.ty0, self.ty1 = int(Y.min() // 256), int(Y.max() // 256)
        h = (self.ty1 - self.ty0 + 1) * 256; w = (self.tx1 - self.tx0 + 1) * 256
        self.img = np.full((h, w), np.nan, np.float32)
        for tx in range(self.tx0, self.tx1 + 1):
            for ty in range(self.ty0, self.ty1 + 1):
                t = tile(tx, ty)
                if t is not None and t.shape == (256, 256): self.img[(ty - self.ty0) * 256:(ty - self.ty0 + 1) * 256, (tx - self.tx0) * 256:(tx - self.tx0 + 1) * 256] = t
        time.sleep(0.05)
    def sample(self, xs, ys):
        X, Y = gpx(xs, ys); c = X - self.tx0 * 256; r = Y - self.ty0 * 256
        h, w = self.img.shape; c = np.clip(c, 0, w - 1.001); r = np.clip(r, 0, h - 1.001)
        c0 = c.astype(int); r0 = r.astype(int); fc = c - c0; fr = r - r0; I = self.img
        return I[r0, c0] * (1 - fc) * (1 - fr) + I[r0, c0 + 1] * fc * (1 - fr) + I[r0 + 1, c0] * (1 - fc) * fr + I[r0 + 1, c0 + 1] * fc * fr
def profiles(img, L, ts, sg, o):
    """Outward derivative (asphalt to gutter is positive) at offsets o for each station t, z-scored per station."""
    D = np.full((len(ts), len(o)), np.nan, np.float32); N = []
    for i, t in enumerate(ts):
        p = L.interpolate(t); q = L.interpolate(min(L.length, t + 1)); r = L.interpolate(max(0, t - 1))
        dx, dy = q.x - r.x, q.y - r.y; s = math.hypot(dx, dy); n = (-dy / s * sg, dx / s * sg); N.append((p.x, p.y, n))
        v = img.sample(p.x + n[0] * o, p.y + n[1] * o)
        if np.isnan(v).any(): continue
        v = np.convolve(v, np.ones(3) / 3, mode='same'); d = np.gradient(v); d[:2] = 0; d[-2:] = 0
        D[i] = (d - np.mean(d)) / (np.std(d) + 1e-6)
    return D, N
def ridge(D, ts, o, slopes=np.linspace(-0.02, 0.02, 9)):
    """Best straight ridge offset(t) = a + slope*(t - tm) through the derivative image (median over stations)."""
    ok = ~np.isnan(D[:, 0]);
    if ok.sum() < 4: return None
    tm = float(np.mean(ts[ok])); best = None
    step = o[1] - o[0]
    for sl in slopes:
        sh = np.round(sl * (ts - tm) / step).astype(int)
        acc = []
        for j in range(len(o)):
            idx = j + sh; m = ok & (idx >= 0) & (idx < len(o))
            if m.sum() < max(4, 0.5 * ok.sum()): acc.append(-9); continue
            acc.append(float(np.median(D[m, idx[m]])))
        acc = np.array(acc); j = int(np.argmax(acc))
        if best is None or acc[j] > best[0]:
            # second ridge more than 2 ft away
            far = np.abs(o - o[j]) > 2.0; second = float(acc[far].max()) if far.any() else -9
            sup = 0
            for i in np.where(ok)[0]:
                jj = j + sh[i]
                if 0 <= jj < len(o):
                    lo, hi = max(0, jj - 3), min(len(o), jj + 4)
                    if D[i, jj] >= 1.5 and D[i, jj] >= D[i, lo:hi].max() - 1e-6: sup += 1
            best = (acc[j], float(o[j]), float(sl), tm, second, sup / ok.sum())
    return best
def run_gap(g):
    L = LineString(g['line']); sg = g['side']
    a0 = max(0.0, g['t0'] - 40); a1 = min(L.length, g['t1'] + 40)
    reach = g['prior_ft'] + 12
    xs, ys = [], []
    for t in np.linspace(a0, a1, 9):
        p = L.interpolate(t); xs.append(p.x); ys.append(p.y)
    x0, x1 = min(xs) - reach - 5, max(xs) + reach + 5; y0, y1 = min(ys) - reach - 5, max(ys) + reach + 5
    if (x1 - x0) > 1500 or (y1 - y0) > 1500: return {**g, 'status': 'too_long'}
    img = Mosaic(x0, y0, x1, y1)
    o = np.arange(max(2.0, g['prior_ft'] - 8), g['prior_ft'] + 8, 0.25)
    tin = np.arange(g['t0'], g['t1'] + 0.01, 2.5)
    tcal = np.concatenate([np.arange(a0, g['t0'] - 2, 2.5), np.arange(g['t1'] + 2.5, a1, 2.5)])
    D, N = profiles(img, L, tin, sg, o)
    rg = ridge(D, tin, o)
    res = {**g, 'n': int(len(tin))}
    if rg is None: return {**res, 'status': 'no_image'}
    score, off, sl, tm, second, sup = rg
    res.update({'ridge_z': round(score, 2), 'ridge_off_ft': off, 'slope': sl, 'second_z': round(second, 2), 'support': round(sup, 2)})
    bias = 0.0; cal_n = 0
    if g['prior_src'] == 'same_side' and len(tcal) >= 6:
        Dc, _ = profiles(img, L, tcal, sg, o); rc = ridge(Dc, tcal, o, slopes=np.array([0.0]))
        if rc and rc[0] >= 1.0: bias = rc[1] - g['prior_ft']; cal_n = int(len(tcal))
    res.update({'bias_ft': round(bias, 2), 'cal_n': cal_n})
    if score < 1.0 or sup < 0.4: return {**res, 'status': 'weak_edge'}
    if second > 0.85 * score: return {**res, 'status': 'ambiguous'}
    curb = []
    for t in np.arange(g['t0'], g['t1'] + 0.01, 5.0):
        p = L.interpolate(t); q = L.interpolate(min(L.length, t + 1)); r = L.interpolate(max(0, t - 1))
        dx, dy = q.x - r.x, q.y - r.y; s_ = math.hypot(dx, dy); n = (-dy / s_ * sg, dx / s_ * sg)
        oo = off + sl * (t - tm) - bias
        curb.append([round(p.x + n[0] * oo, 2), round(p.y + n[1] * oo, 2)])
    return {**res, 'status': 'filled', 'offset_ft': round(off - bias, 2), 'curb': curb}
if __name__ == '__main__':
    gaps = json.load(open(sys.argv[1])); lo, hi = int(sys.argv[2]), int(sys.argv[3]); gaps = gaps[lo:hi]
    out = []
    with cf.ThreadPoolExecutor(4) as ex:
        futs = {ex.submit(run_gap, g): g for g in gaps}
        for i, f in enumerate(cf.as_completed(futs)):
            try: r = f.result()
            except Exception as e: r = {**futs[f], 'status': 'error', 'err': str(e)[:200]}
            r.pop('line', None); out.append(r)
            if i % 200 == 0: print(i, flush=True)
    json.dump(out, open(sys.argv[4], 'w'), separators=(',', ':'))
    import collections; print(collections.Counter(r['status'] for r in out))
