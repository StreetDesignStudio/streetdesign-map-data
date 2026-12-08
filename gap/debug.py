import json, sys, math, numpy as np
sys.path.insert(0, 'gap'); import gapfill as G
from PIL import Image, ImageDraw
from shapely.geometry import LineString
gaps = json.load(open('gap/gaps.json')); idx = [int(i) for i in open('gap/debug.txt').read().split()]
import os; os.makedirs('gapout/debug', exist_ok=True)
for i in idx:
    g = gaps[i]; L = LineString(g['line']); sg = g['side']
    a0 = max(0.0, g['t0'] - 40); a1 = min(L.length, g['t1'] + 40); reach = g['prior_ft'] + 12
    xs, ys = [], []
    for t in np.linspace(a0, a1, 9):
        p = L.interpolate(t); xs.append(p.x); ys.append(p.y)
    x0, x1 = min(xs) - reach - 5, max(xs) + reach + 5; y0, y1 = min(ys) - reach - 5, max(ys) + reach + 5
    img = G.Mosaic(x0, y0, x1, y1)
    o = np.arange(max(2.0, g['prior_ft'] - 8), g['prior_ft'] + 8, 0.25)
    tin = np.arange(g['t0'], g['t1'] + 0.01, 2.5)
    D, N = G.profiles(img, L, tin, sg, o); rg = G.ridge(D, tin, o)
    im = Image.fromarray(np.nan_to_num(img.img).astype(np.uint8)).convert('RGB'); dr = ImageDraw.Draw(im)
    def px(x, y):
        X, Y = G.gpx(np.array([x]), np.array([y])); return (float(X[0] - img.tx0 * 256), float(Y[0] - img.ty0 * 256))
    dr.line([px(*c) for c in L.coords], fill=(0, 0, 255), width=2)
    for (cx, cy, n), t in zip(N, tin):
        dr.line([px(cx + n[0] * o[0], cy + n[1] * o[0]), px(cx + n[0] * o[-1], cy + n[1] * o[-1])], fill=(255, 255, 0), width=1)
        if not np.isnan(D[list(tin).index(t), 0]):
            j = int(np.argmax(D[list(tin).index(t)])); dr.ellipse([*(np.array(px(cx + n[0] * o[j], cy + n[1] * o[j])) - 2), *(np.array(px(cx + n[0] * o[j], cy + n[1] * o[j])) + 2)], fill=(255, 0, 0))
    if rg:
        sc, off, sl, tm, second, sup = rg
        pts = []
        for (cx, cy, n), t in zip(N, tin):
            oo = off + sl * (t - tm); pts.append(px(cx + n[0] * oo, cy + n[1] * oo))
        dr.line(pts, fill=(0, 255, 0), width=2)
    im.save(f'gapout/debug/gap{i}.png'); print(i, g['name'], rg)
