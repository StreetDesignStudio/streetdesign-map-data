"""Contact sheet: per leg, straightened aerial | paint mask, with status text."""
import sys, json, pickle, collections, numpy as np, shapely, shapely.affinity
sys.path.insert(0, '/home/user/xwcity'); import xwcity as X
from PIL import Image, ImageDraw; from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site = sys.argv[1]; out = sys.argv[2]; D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json'))
T = Transformer.from_crs(2229, 4326, always_xy=True)
aer = X.Aerial(Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'), meta['z'], meta['px0'], meta['py0'], T)
cx, cy, h = meta['site'][1], meta['site'][2], meta['site'][3]
box = shapely.box(cx - h, cy - h, cx + h, cy + h)
curb_all = pickle.load(open('/tmp/la_ar.pkl', 'rb'))[2]; tr = shapely.STRtree(curb_all)
curbs = [c for c in (curb_all[i].intersection(box) for i in tr.query(box)) if not c.is_empty]
dat = json.load(open(f'/home/user/xwcity/{site}_city.geojson'))['datum']
cu = shapely.unary_union([shapely.affinity.translate(c, dat['dx'], dat['dy']) for c in curbs])
rows = json.load(open(f'/home/user/xwcity/{site}_rows.json'))
legs = {l[0]: l for l in json.load(open('/tmp/ints_abcd.json'))}
tiles = []
for r in rows:
    if r['status'] in ('internal link',): continue
    l = legs[r['leg']]; node = [float(v) for v in r['node'].split('_')]
    F = X.leg_frame(node, l[3], cu)
    if F is None: continue
    rr = X.read_leg(aer, F, smax=120)
    if rr is None: continue
    ss, offs, img, paint = rr
    a = Image.fromarray(img[::-1].clip(0, 255).astype(np.uint8)); b = Image.fromarray((paint[::-1] * 255).astype(np.uint8)).convert('RGB')
    W = a.width; H = a.height; c = Image.new('RGB', (W, H * 2 + 18), 'white'); c.paste(a, (0, 18)); c.paste(b, (0, 18 + H))
    ImageDraw.Draw(c).text((3, 3), f"{r['leg']} {r['status'][:30]} w{F['width']:.0f}", fill='black')
    c = c.resize((300, int(c.height * 300 / W))); tiles.append(c)
cols = 4; rws = (len(tiles) + cols - 1) // cols; Hm = max(t.height for t in tiles)
S = Image.new('RGB', (cols * 305, rws * (Hm + 5)), 'white')
for i, t in enumerate(tiles): S.paste(t, ((i % cols) * 305, (i // cols) * (Hm + 5)))
S.save(out, quality=85); print(len(tiles), S.size)
