"""Ground-truth crop sheets: straightened views across the shifted BOE curb at sampled street-curb stations.
Each tile: 20 ft along (horizontal) x 10 ft across, 0.05 ft/px, road side at the bottom. Ticks every 0.5 ft at both
edges, long tick at 0 (shifted BOE). No line drawn on the curb itself. Writes gt/SITE_sheetK.png and gt/SITE_gt_stations.json."""
import sys, json, numpy as np, shapely, shapely.ops, shapely.affinity
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage
from pyproj import Transformer
from shapely.geometry import shape, Point, LineString
Image.MAX_IMAGE_PIXELS = None
site = sys.argv[1]; N = int(sys.argv[2]); seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
dx, dy = json.load(open(f'/home/user/prepilot/{site}_datum.json'))['shift_ft']
A = np.asarray(Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'), dtype=np.float32)
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
L = json.load(open(f'/home/user/prepilot/{site}_local.json')); M = json.load(open(f'/home/user/prepilot/{site}_model.json'))
J = np.array(M['junction_xy'])
curbs = [shapely.affinity.translate(shape(f['geometry']), dx, dy) for f in L['boe_curb']['features']]
axes = [LineString(l['axis']) for l in M['legs']]
cand = []
for c in curbs:
    for ln in getattr(c, 'geoms', [c]):
        for s in np.arange(0, ln.length, 2.0):
            p = Point(ln.interpolate(s)); pa = np.array(p.coords[0])
            dists = [a.distance(p) for a in axes]; i = int(np.argmin(dists))
            if dists[i] > 50 or np.abs(pa - J).max() > 420: continue
            a = np.array(ln.interpolate(max(0, s - 1.5)).coords[0]); b = np.array(ln.interpolate(min(ln.length, s + 1.5)).coords[0])
            t = b - a; tn = np.linalg.norm(t)
            if not tn: continue
            t /= tn; n = np.array([-t[1], t[0]])
            q = np.array(shapely.ops.nearest_points(axes[i], p)[0].coords[0])
            if (q - pa) @ n < 0: n = -n   # n points to the road
            cand.append((i, pa, t, n))
rng = np.random.default_rng(seed)
per = {}
for c in cand: per.setdefault(c[0], []).append(c)
pick = []
for i, lst in sorted(per.items()):
    k = max(1, round(N * len(lst) / len(cand)))
    idx = np.sort(rng.choice(len(lst), min(k, len(lst)), replace=False)); pick += [lst[j] for j in idx]
R = 0.05; al = np.arange(-10, 10 + 1e-6, R); ac = np.arange(-5, 5 + 1e-6, R)   # ac + = toward road (bottom)
tiles, recs = [], []
for j, (i, p, t, n) in enumerate(pick):
    P = p[None, None, :] + ac[:, None, None] * n + al[None, :, None] * t
    X, Y = px(P[..., 0].ravel(), P[..., 1].ravel())
    img = np.stack([ndimage.map_coordinates(A[..., ch], [Y, X], order=1).reshape(len(ac), len(al)) for ch in range(3)], -1)
    T = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)); W, H = T.size
    T2 = Image.new('RGB', (W + 60, H + 24), (255, 255, 255)); T2.paste(T, (30, 0)); d = ImageDraw.Draw(T2)
    for o in np.arange(-5, 5.01, 0.5):
        y = int(round((o + 5) / R)); ln = 28 if abs(o) < 1e-6 else (18 if abs(o - round(o)) < 1e-6 else 9)
        colr = (255, 0, 0) if abs(o) < 1e-6 else (0, 0, 0)
        d.line([(30 - ln, y), (29, y)], fill=colr, width=2); d.line([(30 + W, y), (30 + W + ln, y)], fill=colr, width=2)
        if abs(o - round(o)) < 1e-6 and o != 0: d.text((0, y - 6), f'{o:+.0f}', fill=(0, 0, 255))
    lab = f'#{j}  leg{i} {M["legs"][i]["name"]}'
    d.text((34, H + 6), lab, fill=(0, 0, 0)); tiles.append(T2)
    recs.append({'id': j, 'leg': i, 'x': float(p[0]), 'y': float(p[1]), 't': t.tolist(), 'n_road': n.tolist()})
per_sheet = 8; cols = 2
for k in range(0, len(tiles), per_sheet):
    ts = tiles[k:k + per_sheet]; w, h = ts[0].size; rows = (len(ts) + cols - 1) // cols
    S = Image.new('RGB', (cols * w + 10, rows * h + 10 * rows), (255, 255, 255))
    for m, tt in enumerate(ts): S.paste(tt, ((m % cols) * (w + 10), (m // cols) * (h + 10)))
    S.save(f'/home/user/prepilot/gt/{site}_sheet{k // per_sheet}.png')
json.dump(recs, open(f'/home/user/prepilot/gt/{site}_gt_stations.json', 'w'))
print(len(cand), 'candidates', len(pick), 'picked', {i: len(v) for i, v in per.items()})
