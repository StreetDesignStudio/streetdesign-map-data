"""Read painted longitudinal lines across each street from the LARIAC6 2020 aerial (cached z20 RGB tiles, 4 requests at a time).

Input: segments [[id, type, half_width_ft, [[x,y],...] (EPSG:2229)], ...]
The street is cut into windows of WIN ft along the centreline. Each window is sampled as a straightened grid
(1 ft along, 0.25 ft across, offsets -R..R, R = half width + 8 ft). In each grid row the local asphalt level is the running
median over 6 ft per colour channel. Two rises are measured per pixel:
  d  = red-green rise over the asphalt (white and yellow paint both rise)
  dy = yellowness rise ((R+G)/2 - B against the asphalt; yellow paint is high, white about 0)
Per column the window keeps: fw = share of rows with d > 14, fy = share of rows with dy > 7, md = mean d of hit rows,
my = mean dy over all rows. Columns that stand out from their neighbours become line candidates.
Output per segment: {'id','len','win':[[t_center, [[offset, width, fw, fy, md, my, br], ...]], ...]}
"""
import json, sys, os, io, math, time, gzip, threading, urllib.request, concurrent.futures as cf
import numpy as np
from PIL import Image
from shapely.geometry import LineString
from pyproj import Transformer
TILE = 'https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/tile/{z}/{y}/{x}'
Z = 20; RES = 0.25; WIN = float(os.environ.get('WIN', '40')); ALONG = 1.0
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
_cache = {}; _lock = threading.Lock(); _order = []


def tile(x, y):
    k = (x, y)
    with _lock:
        if k in _cache: return _cache[k]
    im = None
    for a in range(4):
        try:
            b = urllib.request.urlopen(TILE.format(z=Z, x=x, y=y), timeout=30).read()
            im = np.asarray(Image.open(io.BytesIO(b)).convert('RGB'), dtype=np.float32); break
        except Exception:
            time.sleep(1 + 2 * a)
    with _lock:
        _cache[k] = im; _order.append(k)
        if len(_order) > 6000:
            for q in _order[:2000]: _cache.pop(q, None)
            del _order[:2000]
    return im


def gpx(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); n = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * n * 256, (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * n * 256


def sample(xs, ys):
    X, Y = gpx(xs, ys); tx = (X // 256).astype(int); ty = (Y // 256).astype(int)
    out = np.full((len(X), 3), np.nan, np.float32)
    for k in set(zip(tx.tolist(), ty.tolist())):
        t = tile(*k)
        if t is None or t.shape[:2] != (256, 256): continue
        m = (tx == k[0]) & (ty == k[1])
        c = np.clip(X[m] - k[0] * 256, 0, 254.999); r = np.clip(Y[m] - k[1] * 256, 0, 254.999)
        c0 = c.astype(int); r0 = r.astype(int); fc = (c - c0)[:, None]; fr = (r - r0)[:, None]
        out[m] = t[r0, c0] * (1 - fc) * (1 - fr) + t[r0, c0 + 1] * fc * (1 - fr) + t[r0 + 1, c0] * (1 - fc) * fr + t[r0 + 1, c0 + 1] * fc * fr
    return out


def grid(L, t0, t1, off):
    ts = np.arange(t0 + ALONG / 2, t1, ALONG)
    P = []; N = []
    for t in ts:
        a = L.interpolate(max(0, t - 3)); b = L.interpolate(min(L.length, t + 3)); p = L.interpolate(t)
        dx, dy = b.x - a.x, b.y - a.y; s = math.hypot(dx, dy) or 1
        P.append((p.x, p.y)); N.append((-dy / s, dx / s))
    P = np.array(P); N = np.array(N)
    xs = (P[:, 0:1] + N[:, 0:1] * off[None, :]).ravel(); ys = (P[:, 1:2] + N[:, 1:2] * off[None, :]).ravel()
    return sample(xs, ys).reshape(len(ts), len(off), 3)


def window_peaks(G, off):
    """G: rows x cols x 3. Return line candidates for this window."""
    if np.isnan(G).mean() > 0.3: return None
    G = np.where(np.isnan(G), np.nanmedian(G.reshape(-1, 3), axis=0), G)
    w = int(6 / RES) | 1
    pad = np.pad(G, ((0, 0), (w // 2, w // 2), (0, 0)), mode='edge')
    base = np.median(np.lib.stride_tricks.sliding_window_view(pad, w, axis=1), axis=-1)
    dl = G - base
    d = (dl[..., 0] + dl[..., 1]) / 2
    dy = d - dl[..., 2]
    hit = d > 14; hity = dy > 7
    fw = hit.mean(0); fy = hity.mean(0); my = dy.mean(0)
    md = np.where(hit.any(0), np.where(hit, d, 0).sum(0) / np.maximum(hit.sum(0), 1), 0)
    bsum = np.where(hit, dl[..., 2], 0).sum(0); rgsum = np.where(hit, d, 0).sum(0)
    br = np.where(rgsum > 1, bsum / np.maximum(rgsum, 1), 1.0)
    score = np.maximum(fw, fy)
    # local background of the score: running median over 4 ft
    w2 = int(4 / RES) | 1
    sb = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(score, w2 // 2, mode='edge'), w2), axis=-1)
    s = score - sb
    out = []; n = len(s); i = 0
    while i < n:
        if s[i] > 0.12:
            j = i
            while j + 1 < n and s[j + 1] > 0.12: j += 1
            wd = (j - i + 1) * RES
            if wd <= 2.0:
                k = i + int(np.argmax(score[i:j + 1]))
                out.append([round(float(off[k]), 2), round(wd, 2), round(float(fw[k]), 2), round(float(fy[k]), 2),
                            round(float(md[k]), 1), round(float(my[k]), 1), round(float(br[k]), 2)])
            i = j + 1
        else: i += 1
    return out


def run(seg):
    sid, typ, hw, coords = seg
    L = LineString(coords); R = hw + 8.0
    off = np.arange(-R, R + 1e-6, RES)
    win = []
    nw = max(1, int(round(L.length / WIN)))
    edges = np.linspace(0, L.length, nw + 1)
    for a, b in zip(edges[:-1], edges[1:]):
        if b - a < 8: continue
        pk = window_peaks(grid(L, a, b, off), off)
        if pk is not None: win.append([round(float((a + b) / 2), 1), round(float(b - a), 1), pk])
    return {'id': sid, 'len': round(L.length, 1), 'win': win}


if __name__ == '__main__':
    segs = json.load(open(sys.argv[1]))[int(sys.argv[2]):int(sys.argv[3])]
    out = []
    with cf.ThreadPoolExecutor(4) as ex:
        for n, r in enumerate(ex.map(run, segs)):
            out.append(r)
            if n % 200 == 0: print(n, flush=True)
    with gzip.open(sys.argv[4], 'wt') as f: json.dump(out, f, separators=(',', ':'))
