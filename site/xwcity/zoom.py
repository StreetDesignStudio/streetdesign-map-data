import sys, json, numpy as np, collections
from shapely.geometry import shape
import shapely
from PIL import Image, ImageDraw
from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site, out = sys.argv[1], sys.argv[2]
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
TO = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
F = json.load(open(f'/home/user/xwcity/{site}_city.geojson'))['features']; G = collections.defaultdict(list)
for f in F: G[f['properties']['cl']].append(f)
col = {'crosswalk_line': (255, 0, 255), 'crosswalk_bar': (255, 0, 255), 'crosswalk_edge': (0, 255, 255), 'stop_bar': (255, 150, 0)}
tiles = []
for cl, fs in G.items():
    u = shapely.unary_union([shape(f['geometry']) for f in fs]).bounds
    X0, Y0 = px(u[0] - 12, u[3] + 12); X1, Y1 = px(u[2] + 12, u[1] - 12)
    c = im.crop((int(X0), int(Y0), int(X1), int(Y1))); s = 520 / max(c.size); c = c.resize((int(c.width * s), int(c.height * s)))
    L = c.copy(); d = ImageDraw.Draw(L)
    for f in fs:
        g = shape(f['geometry']); cs = np.array(g.exterior.coords if g.geom_type == 'Polygon' else g.coords); a, b = px(cs[:, 0], cs[:, 1])
        d.line([((p - int(X0)) * s, (q - int(Y0)) * s) for p, q in zip(a, b)], fill=col[f['properties']['kind']], width=1)
    T = Image.new('RGB', (1050, 540), 'white'); T.paste(c, (0, 18)); T.paste(L, (530, 18)); ImageDraw.Draw(T).text((4, 3), f'{site} {cl}', fill='black'); tiles.append(T)
S = Image.new('RGB', (2100, 540 * ((len(tiles) + 1) // 2)), 'white')
for i, t in enumerate(tiles): S.paste(t, ((i % 2) * 1050, (i // 2) * 540))
S.save(out, quality=85); print(len(tiles))
