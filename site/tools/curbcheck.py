"""Exhaustive curb check: every 2 ft station along the shifted BOE curb inside the site.
At each station a 1 ft long, +-4 ft wide profile across the curb is read on the aerial. The curb face is the
strongest brightness step whose bright side faces the sidewalk. Station class: ok (<=0.5 ft), near (<=1.0),
off (>1.0), none (no clear step: car, shadow, tree). Writes SITE_curbcheck.json and a map image with stations coloured
(green ok, yellow near, red off, grey none)."""
import sys, json, numpy as np, shapely, shapely.ops, shapely.affinity
from PIL import Image, ImageDraw
from scipy import ndimage
from pyproj import Transformer
from shapely.geometry import shape, Point
Image.MAX_IMAGE_PIXELS = None
site, outp = sys.argv[1], sys.argv[2]; half = float(sys.argv[3]) if len(sys.argv) > 3 else 420
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
dx, dy = json.load(open(f'/home/user/prepilot/{site}_datum.json'))['shift_ft']
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'); G = ndimage.gaussian_filter(np.asarray(im.convert('L'), dtype=np.float32), 1.0)
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
M = json.load(open(f'/home/user/prepilot/{site}_model.json')); J = np.array(M['junction_xy'])
curbs = [shapely.affinity.translate(shape(f['geometry']), dx, dy) for f in L['boe_curb']['features']]
road = shapely.unary_union([shapely.geometry.LineString(l['axis']) for l in M['legs']]).buffer(8)
st = []
for c in curbs:
    for ln in getattr(c, 'geoms', [c]):
        for s in np.arange(0, ln.length, 2.0):
            p = np.array(ln.interpolate(s).coords[0])
            if np.abs(p - J).max() > half: continue
            a = np.array(ln.interpolate(max(0, s - 1.5)).coords[0]); b = np.array(ln.interpolate(min(ln.length, s + 1.5)).coords[0])
            t = (b - a); tn = np.linalg.norm(t)
            if not tn: continue
            t /= tn; n = np.array([-t[1], t[0]])
            # orient n toward the roadway (nearest leg axis)
            q = shapely.ops.nearest_points(road.boundary, Point(p))[0]
            if (np.array(q.coords[0]) - p) @ n < 0: n = -n
            offs = np.arange(-4, 4.01, 0.1); al = np.arange(-0.5, 0.51, 0.25)
            P = p[None, None, :] + offs[:, None, None] * n + al[None, :, None] * t
            X, Y = px(P[..., 0].ravel(), P[..., 1].ravel())
            v = ndimage.map_coordinates(G, [Y, X], order=1).reshape(len(offs), len(al)).mean(1)
            gr = np.gradient(v)        # along +n (toward road); curb face: sidewalk/curb top (bright) to gutter/shadow step
            k = np.argmax(np.abs(gr)); strength = float(np.abs(gr[k]))
            r = float(offs[k])
            cls = 'none' if strength < 3.0 else ('ok' if abs(r) <= 0.5 else ('near' if abs(r) <= 1.0 else 'off'))
            st.append({'x': float(p[0]), 'y': float(p[1]), 'r': round(r, 2), 'strength': round(strength, 1), 'cls': cls})
import collections
cnt = collections.Counter(s['cls'] for s in st)
json.dump({'site': site, 'stations': st, 'counts': dict(cnt)}, open(f'/home/user/prepilot/{site}_curbcheck.json', 'w'))
d = ImageDraw.Draw(im)
col = {'ok': (0, 255, 0), 'near': (255, 230, 0), 'off': (255, 0, 0), 'none': (160, 160, 160)}
for s in st:
    X, Y = px(s['x'], s['y']); X, Y = float(X), float(Y); d.ellipse([X - 4, Y - 4, X + 4, Y + 4], fill=col[s['cls']])
cx, cy = px(J[0], J[1]); S = half / 0.203
im = im.crop((int(cx - S), int(cy - S), int(cx + S), int(cy + S))); im.thumbnail((2400, 2400)); im.save(outp, quality=90)
print(dict(cnt), len(st))
