import sys, json, pickle, collections, numpy as np, shapely, shapely.affinity, time
sys.path.insert(0, '/home/user/xwcity'); import xwcity as X
from PIL import Image; from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site = sys.argv[1]; D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json'))
T = Transformer.from_crs(2229, 4326, always_xy=True)
aer = X.Aerial(Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'), meta['z'], meta['px0'], meta['py0'], T)
cx, cy, h = meta['site'][1], meta['site'][2], meta['site'][3]
box = shapely.box(cx - h, cy - h, cx + h, cy + h)
curb_all = pickle.load(open('/tmp/la_ar.pkl', 'rb'))[2]
tr = shapely.STRtree(curb_all); curbs = [curb_all[i].intersection(box) for i in tr.query(box)]
curbs = [c for c in curbs if not c.is_empty]
t0 = time.time(); dat = X.solve_datum(aer, curbs); print('datum', dat, round(time.time() - t0, 1), 's')
cs = [shapely.affinity.translate(c, dat['dx'], dat['dy']) for c in curbs]; cu = shapely.unary_union(cs)
legs = json.load(open('/tmp/ints_abcd.json')); J = collections.defaultdict(list)
inner = shapely.box(cx - h + 200, cy - h + 200, cx + h - 200, cy + h - 200)
for lid, cls, w, pl in legs:
    k = (round(pl[0][0]), round(pl[0][1]))
    if inner.contains(shapely.Point(k)): J[k].append((lid, cls, pl))
nodes = [(f'{k[0]}_{k[1]}', list(k), v) for k, v in J.items()]
print(len(nodes), 'nodes', sum(len(v) for k, v in J.items()), 'legs')
NI = X.NodeIndex([list(k) for k in J.keys()] + [[round(l[3][0][0]), round(l[3][0][1])] for l in legs if box.contains(shapely.Point(l[3][0]))])
t0 = time.time(); feats, rows = X.process(aer, nodes, cu, all_nodes=NI); feats, rows = X.dedupe(feats, rows); print('process', round(time.time() - t0, 1), 's')
print(collections.Counter(r['status'] for r in rows))
for r in rows:
    if r['status'] == 'crosswalk': print(r['node'], r['leg'], r['width_ft'], r['skew_deg'], r['pitch'], r['bars_drawn'], r['bars_seen'], r['stop_bar'] and (r['stop_bar']['src'], r['stop_bar']['clear_ft']), r['flags'])
json.dump({'type': 'FeatureCollection', 'features': feats, 'datum': dat}, open(f'/home/user/xwcity/{site}_city.geojson', 'w'))
json.dump(rows, open(f'/home/user/xwcity/{site}_rows.json', 'w'))
