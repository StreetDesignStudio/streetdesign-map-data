import sys, json, pickle, collections, numpy as np, shapely, shapely.affinity, time
sys.path.insert(0, '/home/user/xwcity'); import xwcity as X, xwmap as M
from PIL import Image; from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site = sys.argv[1]; hh = float(sys.argv[2]) if len(sys.argv) > 2 else 330; D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json'))
T = Transformer.from_crs(2229, 4326, always_xy=True)
aer = X.Aerial(Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'), meta['z'], meta['px0'], meta['py0'], T)
cx, cy, h = meta['site'][1], meta['site'][2], meta['site'][3]
box = shapely.box(cx - h, cy - h, cx + h, cy + h)
curb_all = pickle.load(open('/tmp/la_ar.pkl', 'rb'))[2]; tr = shapely.STRtree(curb_all)
curbs = [c for c in (curb_all[i].intersection(box) for i in tr.query(box)) if not c.is_empty]
dat = X.solve_datum(aer, curbs); cu = shapely.unary_union([shapely.affinity.translate(c, dat['dx'], dat['dy']) for c in curbs])
legs = json.load(open('/tmp/ints_abcd.json')); nodes = np.array(sorted({(round(l[3][0][0]), round(l[3][0][1])) for l in legs if box.contains(shapely.Point(l[3][0]))}), float)
road = M.road_area(legs, (cx - hh, cy - hh, cx + hh, cy + hh)); shapely.prepare(road)
import os
if os.environ.get('XWSAM'):
    import xwsam; X.SAM = xwsam.SamReader(aer, '/tmp/models/sam_vit_b.pth')
t0 = time.time(); feats, rows, bars, cls = M.process_cell(aer, (cx - hh, cy - hh, cx + hh, cy + hh), cu, nodes, road=road); print('cell', round(time.time() - t0, 1), 's', len(bars), 'bars', len(cls), 'clusters')
print(collections.Counter(r['status'] for r in rows))
for r in rows:
    if r['status'] == 'qa': print('QA painted bars in clusters', r['cluster_bars'], 'not drawn', r['cluster_bars_not_drawn'], r['missed_xy'][:8]); continue
    if r.get('style') == 'transverse': print(r['cl'], 'two-line', r['width_ft'], r['width_read'], r['line_w'], r['stop_bar'], r['flags'])
    elif 'width_ft' in r: print(r['cl'], r['status'][:12], r['n_cluster'], r['width_ft'], r['skew_deg'], r['pitch'], r['bars_drawn'], r['bars_seen'], r['stop_bar'] and (r['stop_bar']['src'], r['stop_bar']['clear_ft']), r['flags'])
json.dump({'type': 'FeatureCollection', 'features': feats, 'datum': dat}, open(f'/home/user/xwcity/{site}_city.geojson', 'w'))
json.dump(rows, open(f'/home/user/xwcity/{site}_rows.json', 'w'), default=str)
