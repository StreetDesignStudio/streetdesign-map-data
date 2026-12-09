"""Datum proof sheet: full resolution crops at curb points, BOE curb before (red) and after the shift (green).
python curbcrops.py SITE OUT.jpg N"""
import sys, json, numpy as np
from PIL import Image, ImageDraw
from pyproj import Transformer
from shapely.geometry import shape
Image.MAX_IMAGE_PIXELS = None
site, outp, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
dat = json.load(open(f'/home/user/prepilot/{site}_datum.json')); dx, dy = dat['shift_ft']
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
curbs = [shape(f['geometry']) for f in L['boe_curb']['features']]
d = ImageDraw.Draw(im)
for c in curbs:
    for ln in getattr(c, 'geoms', [c]):
        a = np.array(ln.coords)
        X, Y = px(a[:, 0], a[:, 1]); d.line(list(zip(X, Y)), fill=(255, 40, 40), width=2)
        X, Y = px(a[:, 0] + dx, a[:, 1] + dy); d.line(list(zip(X, Y)), fill=(40, 255, 40), width=2)
x0, y0, h = meta['site'][1], meta['site'][2], meta['site'][3]
rng = np.random.default_rng(3); cand = []
for c in curbs:
    for ln in getattr(c, 'geoms', [c]):
        for s in np.arange(10, ln.length - 10, 40):
            p = ln.interpolate(s)
            if abs(p.x - x0) < h - 60 and abs(p.y - y0) < h - 60: cand.append((p.x, p.y))
pick = [cand[i] for i in rng.choice(len(cand), size=min(n, len(cand)), replace=False)]
S = 30 / 0.203  # 60 ft crops
tiles = []
for (x, y) in pick:
    X, Y = px(x + dx, y + dy); X, Y = float(X), float(Y)
    t = im.crop((int(X - S), int(Y - S), int(X + S), int(Y + S))).resize((600, 600)); tiles.append(t)
cols = 4; rows = (len(tiles) + cols - 1) // cols
sheet = Image.new('RGB', (cols * 606, rows * 606), 'white')
for i, t in enumerate(tiles): sheet.paste(t, ((i % cols) * 606, (i // cols) * 606))
sheet.save(outp, quality=90); print(outp, sheet.size)
