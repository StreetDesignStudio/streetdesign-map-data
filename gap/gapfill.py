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
WIN = 60.0
DEBUG_EVERY = int(__import__('os').environ.get('DEBUG_EVERY', '0'))
def run_win(g, L, w0, w1, dbg=None):
    sg = g['side']
    a0 = max(0.0, w0 - 40); a1 = min(L.length, w1 + 40)
    reach = g['prior_ft'] + 12
    xs, ys = [], []
    for t in np.linspace(a0, a1, 9):
        p = L.interpolate(t); xs.append(p.x); ys.append(p.y)
    x0, x1 = min(xs) - reach - 5, max(xs) + reach + 5; y0, y1 = min(ys) - reach - 5, max(ys) + reach + 5
    img = Mosaic(x0, y0, x1, y1)
    o = np.arange(max(2.0, g['prior_ft'] - 8), g['prior_ft'] + 8, 0.25)
    tin = np.arange(w0, w1 + 0.01, 2.5)
    tcal = np.concatenate([np.arange(a0, w0 - 2, 2.5), np.arange(w1 + 2.5, a1, 2.5)])
    D, N = profiles(img, L, tin, sg, o)
    rg = ridge(D, tin, o)
    res = {'w0': round(w0, 1), 'w1': round(w1, 1), 'n': int(len(tin))}
    if rg is None: return {**res, 'status': 'no_image'}
    score, off, sl, tm, second, sup = rg
    res.update({'ridge_z': round(score, 2), 'ridge_off_ft': off, 'slope': sl, 'tm': tm, 'second_z': round(second, 2), 'support': round(sup, 2)})
    bias = 0.0
    # calibrate only against real curb on the same side right next to the gap window
    if g['prior_src'] == 'same_side' and len(tcal) >= 6 and (w0 - g['t0'] < 1 or g['t1'] - w1 < 1):
        Dc, _ = profiles(img, L, tcal, sg, o); rc = ridge(Dc, tcal, o, slopes=np.array([0.0]))
        if rc and rc[0] >= 1.0 and abs(rc[1] - g['prior_ft']) <= 3: bias = rc[1] - g['prior_ft']
    res['bias_ft'] = round(bias, 2)
    strong = score >= 1.5 and second <= 0.7 * score and sup >= 0.2
    classic = score >= 1.0 and sup >= 0.4 and second <= 0.85 * score
    if not (strong or classic):
        res['status'] = 'weak_edge' if score < 1.5 or sup < 0.2 else 'ambiguous'
    else:
        res['status'] = 'filled'; res['rule'] = 'strong' if strong else 'support'
        res['confidence'] = 'M' if (score >= 2.5 and sup >= 0.4 and second <= 0.6 * score) else 'L'
        res['offset_ft'] = round(off - bias, 2)
    if dbg:
        from PIL import Image as I2, ImageDraw
        im = I2.fromarray(np.nan_to_num(img.img).astype(np.uint8)).convert('RGB'); dr = ImageDraw.Draw(im)
        def px(x, y):
            X, Y = gpx(np.array([x]), np.array([y])); return (float(X[0] - img.tx0 * 256), float(Y[0] - img.ty0 * 256))
        dr.line([px(*c) for c in L.coords], fill=(0, 0, 255), width=2)
        pts = []
        for (cx, cy, n), t in zip(N, tin):
            oo = off + sl * (t - tm) - bias; pts.append(px(cx + n[0] * oo, cy + n[1] * oo))
        dr.line(pts, fill=(0, 255, 0) if res['status'] == 'filled' else (255, 0, 0), width=2)
        W, H = im.size; c = np.mean(pts, axis=0); r = 260
        im.crop((int(c[0]) - r, int(c[1]) - r, int(c[0]) + r, int(c[1]) + r)).save(dbg)
    return res
def run_gap(g, idx=0):
    L = LineString(g['line']); t0, t1 = g['t0'], g['t1']
    n = max(1, int(math.ceil((t1 - t0) / WIN))); edges = np.linspace(t0, t1, n + 1)
    wins = []
    for k in range(n):
        dbg = None
        if DEBUG_EVERY and (idx * 7 + k) % DEBUG_EVERY == 0:
            import os; os.makedirs('gapout/debug3', exist_ok=True); dbg = f'gapout/debug3/g{idx}_w{k}.png'
        try: wins.append(run_win(g, L, float(edges[k]), float(edges[k + 1]), dbg))
        except Exception as e: wins.append({'w0': float(edges[k]), 'w1': float(edges[k + 1]), 'status': 'error', 'err': str(e)[:120]})
    # continuity: a filled window whose offset jumps more than 2 ft from a filled neighbour is held
    for k, w in enumerate(wins):
        if w['status'] != 'filled': continue
        nb = [wins[m] for m in (k - 1, k + 1) if 0 <= m < len(wins) and wins[m]['status'] == 'filled']
        if nb and all(abs(w['offset_ft'] - b['offset_ft']) > 2.0 for b in nb): w['status'] = 'step'
    # also hold a fill far from the prior offset (prior from curb on the same or opposite side)
    for w in wins:
        if w['status'] == 'filled' and g['prior_src'] != 'coverage_width' and abs(w['offset_ft'] - g['prior_ft']) > 4.0: w['status'] = 'off_prior'
    pieces = []; cur = []
    for w in wins:
        if w['status'] == 'filled':
            for t in np.arange(w['w0'], w['w1'] + 0.01, 5.0):
                p = L.interpolate(t); q = L.interpolate(min(L.length, t + 1)); r = L.interpolate(max(0, t - 1))
                dx, dy = q.x - r.x, q.y - r.y; s_ = math.hypot(dx, dy); nn = (-dy / s_ * g['side'], dx / s_ * g['side'])
                oo = w['ridge_off_ft'] + w['slope'] * (t - w['tm']) - w['bias_ft']
                cur.append([round(p.x + nn[0] * oo, 2), round(p.y + nn[1] * oo, 2), w['confidence']])
        elif cur: pieces.append(cur); cur = []
    if cur: pieces.append(cur)
    filled_ft = sum(w['w1'] - w['w0'] for w in wins if w['status'] == 'filled')
    st = 'filled' if filled_ft >= 0.99 * (t1 - t0) else ('partial' if filled_ft > 0 else wins[0]['status'] if len(wins) == 1 else 'open')
    for w in wins: w.pop('tm', None)
    return {**g, 'status': st, 'filled_ft': round(filled_ft, 1), 'windows': wins, 'pieces': pieces}
if __name__ == '__main__':
    gaps = json.load(open(sys.argv[1])); lo, hi = int(sys.argv[2]), int(sys.argv[3]); gaps = gaps[lo:hi]
    out = []
    with cf.ThreadPoolExecutor(4) as ex:
        futs = {ex.submit(run_gap, g, lo + k): g for k, g in enumerate(gaps)}
        for i, f in enumerate(cf.as_completed(futs)):
            try: r = f.result()
            except Exception as e: r = {**futs[f], 'status': 'error', 'err': str(e)[:200]}
            r.pop('line', None); out.append(r)
            if i % 200 == 0: print(i, flush=True)
    json.dump(out, open(sys.argv[4], 'w'), separators=(',', ':'))
    import collections; print(collections.Counter(r['status'] for r in out))
