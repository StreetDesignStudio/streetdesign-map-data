"""Curb gap fill from the LARIAC6 2020 aerial (runs on the GitHub runner, which can reach the county image server).

For each gap (centerline interval on one side with no curb line) a chip of the aerial is read, a cross-profile is
taken every 2.5 ft, and the dark-to-light edge (asphalt to gutter) is found near the prior offset. The edge is
calibrated against the existing curb line 40 ft either side of the gap. A gap is filled only where most stations
show a clear edge on a straight or smoothly varying offset; the rest stays open and is listed.
"""
import json, sys, io, math, time, urllib.request, urllib.parse, concurrent.futures as cf
import numpy as np
from PIL import Image
from shapely.geometry import LineString
URL = 'https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/exportImage'
RES = 0.33  # ft per pixel
def chip(x0, y0, x1, y1):
    w = int((x1 - x0) / RES); h = int((y1 - y0) / RES)
    p = {'bbox': f'{x0},{y0},{x1},{y1}', 'bboxSR': 2229, 'imageSR': 2229, 'size': f'{w},{h}', 'format': 'png', 'f': 'image'}
    for k in range(4):
        try:
            b = urllib.request.urlopen(URL + '?' + urllib.parse.urlencode(p), timeout=90).read()
            return np.asarray(Image.open(io.BytesIO(b)).convert('L'), dtype=np.float32)
        except Exception as e:
            time.sleep(2 + 3 * k); err = e
    raise err
def sample(img, x0, y1, xs, ys):
    c = (xs - x0) / RES; r = (y1 - ys) / RES
    h, w = img.shape; c = np.clip(c, 0, w - 1.001); r = np.clip(r, 0, h - 1.001)
    c0 = c.astype(int); r0 = r.astype(int); fc = c - c0; fr = r - r0
    return (img[r0, c0] * (1 - fc) * (1 - fr) + img[r0, c0 + 1] * fc * (1 - fr) + img[r0 + 1, c0] * (1 - fc) * fr + img[r0 + 1, c0 + 1] * fc * fr)
def edge(img, x0, y1, c, n, prior, span=7.0):
    o = np.arange(max(2.0, prior - span), prior + span, 0.25)
    v = sample(img, x0, y1, c[0] + n[0] * o, c[1] + n[1] * o)
    v = np.convolve(v, np.ones(3) / 3, mode='same')
    d = np.gradient(v)  # outward derivative: asphalt (dark) to gutter (light) is positive
    d[:2] = 0; d[-2:] = 0
    i = int(np.argmax(d)); z = d[i] / (np.std(d) + 1e-6)
    return float(o[i]), float(z)
def run_gap(g):
    L = LineString(g['line']); sg = g['side']
    a0 = max(0.0, g['t0'] - 40); a1 = min(L.length, g['t1'] + 40)
    reach = g['prior_ft'] + 10
    pts = [L.interpolate(t) for t in (a0, a1)]
    xs = [p.x for p in pts]; ys = [p.y for p in pts]
    for t in np.linspace(a0, a1, 9):
        p = L.interpolate(t); xs.append(p.x); ys.append(p.y)
    x0, x1 = min(xs) - reach - 5, max(xs) + reach + 5; y0, y1 = min(ys) - reach - 5, max(ys) + reach + 5
    if (x1 - x0) / RES > 3800 or (y1 - y0) / RES > 3800: return {**g, 'status': 'too_long'}
    img = chip(x0, y0, x1, y1)
    rows = []
    for t in np.arange(a0 + 2, a1 - 2, 2.5):
        p = L.interpolate(t); q = L.interpolate(min(L.length, t + 1)); r = L.interpolate(max(0, t - 1))
        dx, dy = q.x - r.x, q.y - r.y; s = math.hypot(dx, dy); n = (-dy / s * sg, dx / s * sg)
        off, z = edge(img, x0, y1, (p.x, p.y), n, g['prior_ft'])
        rows.append((t, off, z, g['t0'] <= t <= g['t1']))
    R = np.array([(t, o, z, ing) for t, o, z, ing in rows]) if rows else np.zeros((0, 4))
    cal = R[(R[:, 3] == 0) & (R[:, 2] > 2.5)] if len(R) else R
    bias = float(np.median(cal[:, 1] - g['prior_ft'])) if len(cal) >= 4 else None
    gin = R[R[:, 3] == 1]
    ok = gin[gin[:, 2] > 2.5]
    res = {**g, 'n': int(len(gin)), 'n_ok': int(len(ok)), 'cal_n': int(len(cal)), 'bias_ft': bias}
    if len(gin) == 0 or len(ok) / len(gin) < 0.6 or len(ok) < 4: return {**res, 'status': 'weak_edge'}
    # robust line fit of offset on station
    A = np.vstack([ok[:, 0], np.ones(len(ok))]).T; keep = np.ones(len(ok), bool)
    for _ in range(3):
        k, b = np.linalg.lstsq(A[keep], ok[keep, 1], rcond=None)[0]
        r = ok[:, 1] - (k * ok[:, 0] + b); keep = np.abs(r) < max(0.5, 2.5 * np.std(r[keep]))
    sd = float(np.std(r[keep])); slope = float(k)
    if sd > 0.6 or abs(slope) > 0.05 or keep.sum() / len(gin) < 0.5: return {**res, 'status': 'inconsistent', 'sd_ft': sd, 'slope': slope}
    # the detected edge is mapped to the curb line convention of the neighbours: curb offset = edge - (edge-curb bias on calibration)
    cal_ok = cal is not None and len(cal) >= 4
    shift = bias if cal_ok else 0.0
    curb = []
    for t in np.arange(g['t0'], g['t1'] + 0.01, 5.0):
        p = L.interpolate(t); q = L.interpolate(min(L.length, t + 1)); rr = L.interpolate(max(0, t - 1))
        dx, dy = q.x - rr.x, q.y - rr.y; s = math.hypot(dx, dy); n = (-dy / s * sg, dx / s * sg)
        o = k * t + b - shift
        curb.append([round(p.x + n[0] * o, 2), round(p.y + n[1] * o, 2)])
    return {**res, 'status': 'filled', 'sd_ft': sd, 'slope': slope, 'offset_ft': float(np.median(k * ok[:, 0] + b - shift)), 'calibrated': cal_ok, 'curb': curb}
if __name__ == '__main__':
    gaps = json.load(open(sys.argv[1])); lo, hi = int(sys.argv[2]), int(sys.argv[3]); gaps = gaps[lo:hi]
    out = []
    with cf.ThreadPoolExecutor(12) as ex:
        futs = {ex.submit(run_gap, g): g for g in gaps}
        for i, f in enumerate(cf.as_completed(futs)):
            try: r = f.result()
            except Exception as e: r = {**futs[f], 'status': 'error', 'err': str(e)[:200]}
            r.pop('line', None); out.append(r)
            if i % 200 == 0: print(i, flush=True)
    json.dump(out, open(sys.argv[4], 'w'), separators=(',', ':'))
    import collections; print(collections.Counter(r['status'] for r in out))
