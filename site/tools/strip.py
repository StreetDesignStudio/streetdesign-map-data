"""Evidence strip per approach: the aerial straightened along the leg axis at 0.2 ft per pixel, contrast enhanced,
with the shifted BOE curb (green), an offset scale every 5 ft (left side positive), and station ticks every 25 ft.
python strip.py SITE LEG_INDEX OUT.png [extra_ft]  -> also writes OUT.json with the per-station curb offsets"""
import sys, json, numpy as np, shapely
from PIL import Image, ImageDraw, ImageOps, ImageFont
from scipy import ndimage
from pyproj import Transformer
from shapely.geometry import LineString, shape
from shapely.ops import unary_union
Image.MAX_IMAGE_PIXELS = None
site, li, outp = sys.argv[1], int(sys.argv[2]), sys.argv[3]; extra = float(sys.argv[4]) if len(sys.argv) > 4 else 20
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
M = json.load(open(f'/home/user/prepilot/{site}_model.json')); leg = M['legs'][li]; dx, dy = M['datum_shift']
A = np.asarray(Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'), dtype=np.float32)
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
curbs = unary_union([shapely.affinity.translate(shape(f['geometry']), dx, dy) for f in L['boe_curb']['features']])
ax = LineString(leg['axis']); ext = min(ax.length, leg['extent_ft'] + extra)
R = 0.2; ss = np.arange(0, ext, R)
def frame(s):
    p = np.array(ax.interpolate(s).coords[0]); a = np.array(ax.interpolate(max(0, s - 15)).coords[0]); b = np.array(ax.interpolate(min(ax.length, s + 15)).coords[0])
    t = (b - a) / np.linalg.norm(b - a); return p, np.array([-t[1], t[0]])
# curb offsets per 1 ft station to size the strip
co = []
for s in np.arange(0, ext, 1.0):
    p, n = frame(s); ray = LineString([p - n * 90, p + n * 90]); hit = ray.intersection(curbs)
    vs = [float((np.array(q.coords[0]) - p) @ n) for q in getattr(hit, 'geoms', [hit]) if q.geom_type == 'Point']
    co.append({'s': float(s), 'left': min([v for v in vs if v > 0], default=None), 'right': max([v for v in vs if v < 0], default=None)})
lefts = [c['left'] for c in co if c['left']]; rights = [c['right'] for c in co if c['right']]
hi = (np.percentile(lefts, 90) if lefts else 40) + 12; lo = (np.percentile(rights, 10) if rights else -40) - 12
offs = np.arange(hi, lo, -R)
P = np.zeros((len(offs), len(ss), 2))
for j, s in enumerate(ss):
    p, n = frame(s); P[:, j, :] = p + np.outer(offs, n)
X, Y = px(P[..., 0].ravel(), P[..., 1].ravel())
img = np.stack([ndimage.map_coordinates(A[..., c], [Y, X], order=1).reshape(P.shape[:2]) for c in range(3)], -1)
im = ImageOps.autocontrast(Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)), cutoff=1)
pad = 70; W, H = im.size
can = Image.new('RGB', (W + pad, H + 40), 'white'); can.paste(im, (pad, 0)); d = ImageDraw.Draw(can)
for c in co:
    for v in (c['left'], c['right']):
        if v is None: continue
        y = (hi - v) / R; x = pad + c['s'] / R; d.ellipse([x - 1.5, y - 1.5, x + 1.5, y + 1.5], fill=(0, 255, 0))
for o in np.arange(np.ceil(lo / 5) * 5, hi, 5):
    y = (hi - o) / R; d.line([(pad - 10, y), (pad, y)], fill=(0, 0, 0), width=2); d.text((2, y - 6), f'{o:+.0f}', fill=(0, 0, 0))
    d.line([(pad, y), (pad + 12, y)], fill=(255, 255, 255), width=1)
for s in np.arange(0, ext, 25):
    x = pad + s / R; d.line([(x, H), (x, H + 10)], fill=(0, 0, 0), width=2); d.text((x - 8, H + 14), f'{s:.0f}', fill=(0, 0, 0))
d.text((pad, H + 26), f"{leg['leg']}  station 0 = junction centre, ft; offset + = left of outbound direction", fill=(0, 0, 0))
can.save(outp); json.dump({'leg': leg['leg'], 'hi': float(hi), 'lo': float(lo), 'res': R, 'curb': co}, open(outp.rsplit('.', 1)[0] + '.json', 'w'))
print(outp, can.size)
