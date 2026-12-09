"""Paint measurement on an evidence strip: for 25 ft windows along the leg, lateral paint profiles (white and yellow)
give the offset, colour and pattern of each longitudinal line. Output feeds the street model; meanings are assigned
in the model, not here.
python profile.py SITE LEG_INDEX -> strips/SITE_legN_paint.json"""
import sys, json, numpy as np
from PIL import Image
from scipy import ndimage
from pyproj import Transformer
from shapely.geometry import LineString
Image.MAX_IMAGE_PIXELS = None
site, li = sys.argv[1], int(sys.argv[2])
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
M = json.load(open(f'/home/user/prepilot/{site}_model.json')); leg = M['legs'][li]
A = np.asarray(Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'), dtype=np.float32)
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
S = json.load(open(f'/home/user/prepilot/strips/{site}_leg{li}.json'))
ax = LineString(leg['axis']); R = 0.2
ext = min(ax.length, leg['extent_ft'] + 20); ss = np.arange(0, ext, R); offs = np.arange(S['hi'], S['lo'], -R)
def frame(s):
    p = np.array(ax.interpolate(s).coords[0]); a = np.array(ax.interpolate(max(0, s - 15)).coords[0]); b = np.array(ax.interpolate(min(ax.length, s + 15)).coords[0])
    t = (b - a) / np.linalg.norm(b - a); return p, np.array([-t[1], t[0]])
P = np.zeros((len(offs), len(ss), 2))
for j, s in enumerate(ss):
    p, n = frame(s); P[:, j, :] = p + np.outer(offs, n)
X, Y = px(P[..., 0].ravel(), P[..., 1].ravel())
I = np.stack([ndimage.map_coordinates(A[..., c], [Y, X], order=1).reshape(P.shape[:2]) for c in range(3)], -1)
r, g, b = I[..., 0], I[..., 1], I[..., 2]
lum = (r + g + b) / 3
base = ndimage.median_filter(lum, size=(31, 1))            # 6 ft lateral running median = local pavement
white = (lum - base > 28) & (np.abs(r - b) < 40)
yel = ((r + g) / 2 - b > 35) & (r > base * 1.0)
curb = {round(c['s']): c for c in S['curb']}
out = []
for s0 in np.arange(0, ext - 25, 12.5):
    j0, j1 = int(s0 / R), int((s0 + 25) / R)
    for col, m in (('white', white), ('yellow', yel)):
        f = m[:, j0:j1].mean(1)
        f = ndimage.uniform_filter1d(f, 3)
        pk = [i for i in range(2, len(f) - 2) if f[i] == f[i - 2:i + 3].max() and f[i] > 0.15]
        for i in pk:
            o = float(offs[i]); c = curb.get(round(s0 + 12.5)) or {}
            if (c.get('left') and o > c['left'] - 1.0) or (c.get('right') and o < c['right'] + 1.0): continue
            # width of the paint band, and dash rhythm along the band
            band = m[max(0, i - 2):i + 3, j0:j1].any(0)
            runs = np.diff(np.r_[0, band.astype(int), 0]); starts = np.where(runs == 1)[0]; ends = np.where(runs == -1)[0]
            seg = (ends - starts) * R
            out.append({'s0': float(s0), 'off': round(o, 2), 'col': col, 'fill': round(float(f[i]), 2), 'n_pieces': int(len(seg)),
                        'longest': round(float(seg.max()) if len(seg) else 0, 1)})
json.dump({'leg': leg['leg'], 'windows': out}, open(f'/home/user/prepilot/strips/{site}_leg{li}_paint.json', 'w'))
print(leg['leg'], len(out))
