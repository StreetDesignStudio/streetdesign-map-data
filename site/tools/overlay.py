"""Evidence overlay: every source for a site drawn on the aerial. python overlay.py SITE OUT.png [crop_half_ft] [dx,dy]
dx,dy: shift applied to sources in EPSG:2229 (datum) before drawing."""
import sys, json, numpy as np
from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site = sys.argv[1]; outp = sys.argv[2]; crop = float(sys.argv[3]) if len(sys.argv) > 3 else None
dx, dy = (tuple(map(float, sys.argv[4].split(','))) if len(sys.argv) > 4 else (0.0, 0.0))
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px_ll(lon, lat):
    lat = np.radians(np.asarray(lat)); n = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * n * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * n * 256 - meta['py0']
def px_sp(xs, ys, shift=True):
    xs = np.asarray(xs) + (dx if shift else 0); ys = np.asarray(ys) + (dy if shift else 0)
    return px_ll(*TO_LL.transform(xs, ys))
d = ImageDraw.Draw(im)
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
STY = {'boe_curb': ((0, 255, 0), 3), 'centreline': ((0, 200, 255), 2), 'map20261206_crosswalk': ((255, 140, 0), 3),
       'map20261206_limit_line': ((255, 0, 0), 4), 'map20261206_lane_line': ((255, 0, 255), 3), 'map20261206_double_yellow': ((255, 255, 0), 3),
       'map20261206_mutcd_arrow': ((255, 255, 255), 2), 'arrows_r1': ((255, 255, 255), 2), 'map20261206_bikeway': ((0, 120, 0), 2), 'map20261206_bus_lane': ((220, 0, 0), 2)}
def lines(geom):
    t = geom['type']; c = geom['coordinates']
    if t == 'LineString': return [c]
    if t == 'MultiLineString': return c
    if t == 'Polygon': return c
    if t == 'MultiPolygon': return [r for p in c for r in p]
    return []
for k, fc in L.items():
    if k not in STY: continue
    col, w = STY[k]
    for f in fc['features']:
        for c in lines(f['geometry']):
            a = np.array(c); X, Y = px_sp(a[:, 0], a[:, 1]); d.line(list(zip(X, Y)), fill=col, width=w)
O = json.load(open(f'{D}/{site}_osm.json'))['elements']
for e in O:
    if e['type'] == 'way' and 'geometry' in e and e.get('tags', {}).get('highway') not in (None, 'footway', 'service', 'path', 'steps', 'cycleway'):
        g = e['geometry']; X, Y = px_ll([p['lon'] for p in g], [p['lat'] for p in g]); d.line(list(zip(X, Y)), fill=(40, 80, 255), width=2)
    if e['type'] == 'node':
        t = e.get('tags', {}); X, Y = px_ll(e['lon'], e['lat']); X, Y = float(X), float(Y)
        if t.get('highway') == 'traffic_signals': d.ellipse([X - 14, Y - 14, X + 14, Y + 14], outline=(255, 0, 0), width=5)
        elif t.get('highway') == 'stop': d.rectangle([X - 12, Y - 12, X + 12, Y + 12], outline=(255, 0, 0), width=5)
        elif t.get('highway') == 'crossing' or 'crossing' in t:
            colr = (255, 255, 255) if t.get('crossing') in ('marked', 'traffic_signals', 'zebra') else (150, 150, 150)
            d.ellipse([X - 8, Y - 8, X + 8, Y + 8], fill=colr)
if crop:
    cx, cy = px_sp(meta['site'][1], meta['site'][2], shift=False); s = crop / 0.2 if Z == 21 else crop / 0.41
    im = im.crop((int(cx - s), int(cy - s), int(cx + s), int(cy + s)))
im.thumbnail((2400, 2400)); im.save(outp, quality=90); print(outp, im.size)
