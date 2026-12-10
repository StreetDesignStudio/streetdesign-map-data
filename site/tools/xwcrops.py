"""Per-crosswalk proof crops: aerial alone | aerial + drawn crosswalk (1 px outlines), 3x, centred on each crosswalk."""
import sys, json, numpy as np
from shapely.geometry import shape
from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site, gj, outp = sys.argv[1], sys.argv[2], sys.argv[3]; half = 48; sc = 3
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
TO = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
F = json.load(open(gj))['features']; legs = []
for f in F:
    if f['properties']['leg'] not in legs: legs.append(f['properties']['leg'])
# legs with same name appear twice (two Sunset legs): group by order of edge pairs
groups = []; cur = None
for f in F:
    if f['properties']['kind'] == 'crosswalk_edge' and f['properties']['side'] == 'near': cur = [f]; groups.append(cur)
    else: cur.append(f)
fnt = ImageFont.truetype('/tmp/fonts/Archivo-Bold.ttf', 26); panels = []
for g in groups:
    allg = [shape(f['geometry']) for f in g]; c = np.mean([np.array(x.centroid.coords[0]) for x in allg[:2]], 0)
    X0, Y0 = px(c[0] - half, c[1] + half); X1, Y1 = px(c[0] + half, c[1] - half); X0, Y0 = int(X0), int(Y0)
    a = im.crop((X0, Y0, int(X1), int(Y1))); a = a.resize((a.width * sc, a.height * sc), Image.LANCZOS); b = a.copy(); d = ImageDraw.Draw(b)
    def pl(cs):
        xs, ys = np.array(cs).T; X, Y = px(xs, ys); return [((p - X0) * sc, (q - Y0) * sc) for p, q in zip(X, Y)]
    for f, s in zip(g, allg):
        if s.geom_type == 'Polygon': d.line(pl(s.exterior.coords), fill=(255, 0, 255), width=1)
        else: d.line(pl(s.coords), fill=(0, 255, 255), width=2)
    W, H = a.size; p = Image.new('RGB', (2 * W + 20, H + 50), 'white'); p.paste(a, (0, 50)); p.paste(b, (W + 20, 50))
    ImageDraw.Draw(p).text((6, 10), f"{g[0]['properties']['leg']}  ·  width {g[0]['properties']['width_ft']:.0f} ft  ·  aerial | drawn", fill=(0, 0, 0), font=fnt)
    panels.append(p)
for i, p in enumerate(panels): p.save(outp.replace('.jpg', f'_{i}.jpg'), quality=90)
print(len(panels), panels[0].size)
