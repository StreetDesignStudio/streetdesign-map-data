"""Read painted stripes across each street from the LARIAC6 2020 aerial (cached z20 RGB tiles, 4 requests at a time).

Input: segments [[id, type, half_width_ft, [[x,y],...] (EPSG:2229)], ...]
For each station every STEP ft along the centreline, a colour profile is sampled across the street at 0.25 ft
(offsets -R..R, R = half width + 8 ft). Stripes are narrow bright peaks above the local asphalt level. Each peak is
reported with offset, width, contrast and colour ratio br (blue rise / red-green rise; white about 1, yellow about 0.5).
Output per segment: stations [[t, [[offset, width, contrast, br, yellow rise], ...]], ...]
"""
import json, sys, os, io, math, time, gzip, threading, urllib.request, concurrent.futures as cf
import numpy as np
from PIL import Image
from shapely.geometry import LineString
from pyproj import Transformer
TILE = 'https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/tile/{z}/{y}/{x}'
Z = 20; RES = 0.25; STEP = float(os.environ.get('STEP', '5'))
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
def runmed(v, w):
    pad = np.pad(v, w // 2, mode='edge')
    return np.median(np.lib.stride_tricks.sliding_window_view(pad, w), axis=1)
def peaks(prof, off):
    """prof: (n,3) RGB along the cross-section. Return narrow bright stripes with colour ratio
    br = rise in blue / rise in red-green over the local asphalt (white paint about 1, yellow paint about 0.5)."""
    if np.isnan(prof).mean() > 0.3: return None
    prof = np.where(np.isnan(prof), np.nanmedian(prof, axis=0), prof)
    w = int(6 / RES) | 1
    base = np.stack([runmed(prof[:, c], w) for c in range(3)], 1)
    dl = prof - base
    d = (dl[:, 0] + dl[:, 1]) / 2                        # red-green rise: white and yellow paint both rise
    dy = d - dl[:, 2]                                    # yellowness rise: yellow paint drops blue against asphalt
    thr = float(os.environ.get('THR', '14')); thy = float(os.environ.get('THY', '8'))
    hot = (d > thr) | (dy > thy)
    out = []; i = 0; n = len(d)
    while i < n:
        if hot[i]:
            j = i
            while j + 1 < n and hot[j + 1]: j += 1
            wd = (j - i + 1) * RES
            if 0.25 <= wd <= 2.0:
                k = i + int(np.argmax(d[i:j + 1] + dy[i:j + 1]))
                q = dl[i:j + 1].mean(0); rg = (q[0] + q[1]) / 2
                br = float(q[2] / rg) if rg > 1 else 1.0
                out.append([round(float(off[k]), 2), round(wd, 2), round(float(d[i:j + 1].max()), 1), round(br, 2),
                            round(float(dy[i:j + 1].max()), 1)])
            i = j + 1
        else: i += 1
    return out
def run(seg):
    sid, typ, hw, coords = seg
    L = LineString(coords); R = hw + 8.0
    off = np.arange(-R, R + 1e-6, RES)
    ts = np.arange(STEP / 2, L.length, STEP)
    st = []
    for t in ts:
        a = L.interpolate(max(0, t - 2)); b = L.interpolate(min(L.length, t + 2)); p = L.interpolate(t)
        dx, dy = b.x - a.x, b.y - a.y; s = math.hypot(dx, dy) or 1; nx, ny = -dy / s, dx / s
        prof = sample(p.x + nx * off, p.y + ny * off)
        pk = peaks(prof, off)
        if pk is not None: st.append([round(float(t), 1), pk])
    return {'id': sid, 'len': round(L.length, 1), 'st': st}
if __name__ == '__main__':
    segs = json.load(open(sys.argv[1]))[int(sys.argv[2]):int(sys.argv[3])]
    out = []
    with cf.ThreadPoolExecutor(4) as ex:
        for n, r in enumerate(ex.map(lambda s: (lambda: run(s))(), segs)):
            out.append(r)
            if n % 200 == 0: print(n, flush=True)
    with gzip.open(sys.argv[4], 'wt') as f: json.dump(out, f, separators=(',', ':'))
