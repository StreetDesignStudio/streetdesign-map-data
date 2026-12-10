import sys, json, numpy as np
from shapely.geometry import shape
from PIL import Image, ImageDraw
from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site, cx, cy, half, out = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
TO = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
X0, Y0 = px(cx - half, cy + half); X1, Y1 = px(cx + half, cy - half); X0, Y0 = int(X0), int(Y0)
c = im.crop((X0, Y0, int(X1), int(Y1))); sc = 1800 / c.width; c = c.resize((1800, 1800), Image.LANCZOS); d = ImageDraw.Draw(c)
col = {'crosswalk_line': (255, 0, 255), 'crosswalk_bar': (255, 0, 255), 'crosswalk_edge': (0, 255, 255), 'stop_bar': (255, 150, 0)}
for f in json.load(open(f'/home/user/xwcity/{site}_city.geojson'))['features']:
    g = shape(f['geometry']); cs = g.exterior.coords if g.geom_type == 'Polygon' else g.coords
    xs, ys = np.array(cs).T; X, Y = px(xs, ys)
    d.line([((a - X0) * sc, (b - Y0) * sc) for a, b in zip(X, Y)], fill=col[f['properties']['kind']], width=2)
c.save(out, quality=88)
