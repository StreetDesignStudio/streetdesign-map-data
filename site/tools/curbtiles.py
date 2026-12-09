"""Curb review tiles: every 120 ft cell covering the site's approaches, aerial at 3x, only the shifted BOE curb (thin cyan).
Usage: curbtiles.py SITE CELLS.json OUTDIR"""
import sys, json, numpy as np, shapely, shapely.affinity
from PIL import Image, ImageDraw
from pyproj import Transformer
from shapely.geometry import shape
Image.MAX_IMAGE_PIXELS = None
site, cells, out = sys.argv[1], json.load(open(sys.argv[2])), sys.argv[3]
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
dx, dy = json.load(open(f'/home/user/prepilot/{site}_datum.json'))['shift_ft']
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
lines = []
for f in L['boe_curb']['features']:
    g = shapely.affinity.translate(shape(f['geometry']), dx, dy)
    for ln in getattr(g, 'geoms', [g]):
        xs, ys = np.array(ln.coords).T; X, Y = px(xs, ys); lines.append((np.asarray(X), np.asarray(Y)))
sc = 3; half = 62
for i, (cx, cy) in enumerate(cells):
    X0, Y0 = px(cx - half, cy + half); X1, Y1 = px(cx + half, cy - half); X0, Y0 = int(X0), int(Y0)
    c = im.crop((X0, Y0, int(X1), int(Y1))); c = c.resize((c.width * sc, c.height * sc), Image.LANCZOS); d = ImageDraw.Draw(c)
    for X, Y in lines:
        if X.max() < X0 or X.min() > X1 or Y.max() < Y0 or Y.min() > Y1: continue
        d.line([((x - X0) * sc, (y - Y0) * sc) for x, y in zip(X, Y)], fill=(0, 255, 255), width=1)
    d.rectangle([0, 0, 300, 34], fill=(0, 0, 0)); d.text((8, 10), f'cell {i}  E{cx:.0f} N{cy:.0f}  10 ft bar ->', fill=(255, 255, 255))
    p = 10 / 0.2025 * sc
    d.line([(310, 17), (310 + p, 17)], fill=(255, 255, 0), width=5)
    c.save(f'{out}/cell{i:02d}.jpg', quality=88)
print(len(cells))
