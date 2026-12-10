"""Runner: for each cell in inputs.json fetch the LARIAC 2020 mosaic (4 threads), solve the curb datum,
read crosswalks + stop bars, write geojson, QA rows and a proof image. Args: inputs.json outdir [start end]"""
import json, sys, os, io, time, urllib.request, concurrent.futures as cf, traceback
import numpy as np, shapely, shapely.affinity
from PIL import Image, ImageDraw
from pyproj import Transformer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xwcity as X, xwmap as M
Image.MAX_IMAGE_PIXELS = None
T = Transformer.from_crs(2229, 4326, always_xy=True)
TILE = 'https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/tile/{z}/{y}/{x}'
Z = 21
def get(url, tries=4):
    for a in range(tries):
        try: return urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'sds-xw'}), timeout=60).read()
        except Exception as e: err = e; time.sleep(1 + 2 * a)
    return None
def pxz(lon, lat):
    lat = np.radians(lat); n = 2 ** Z
    return (lon + 180) / 360 * n * 256, (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * n * 256
def mosaic(x0, y0, x1, y1):
    lon0, lat0 = T.transform(x0, y0); lon1, lat1 = T.transform(x1, y1)
    X0, Y1 = pxz(lon0, lat0); X1, Y0 = pxz(lon1, lat1)
    tx0, tx1, ty0, ty1 = int(X0 // 256), int(X1 // 256), int(Y0 // 256), int(Y1 // 256)
    im = Image.new('RGB', ((tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256))
    jobs = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]; miss = 0
    with cf.ThreadPoolExecutor(4) as ex:
        for (tx, ty), b in zip(jobs, ex.map(lambda t: get(TILE.format(z=Z, x=t[0], y=t[1])), jobs)):
            if b: im.paste(Image.open(io.BytesIO(b)).convert('RGB'), ((tx - tx0) * 256, (ty - ty0) * 256))
            else: miss += 1
    return im, tx0 * 256, ty0 * 256, len(jobs), miss
COL = {'crosswalk_bar': (255, 0, 255), 'crosswalk_line': (255, 0, 255), 'crosswalk_edge': (0, 255, 255), 'stop_bar': (255, 150, 0)}
def proof(aer, im, feats, x, y, h, out, title):
    X0, Y0 = aer.px(np.array([x - h]), np.array([y + h])); X1, Y1 = aer.px(np.array([x + h]), np.array([y - h]))
    c = im.crop((int(X0[0]), int(Y0[0]), int(X1[0]), int(Y1[0]))); sc = 1000 / c.width; c = c.resize((1000, 1000), Image.LANCZOS)
    L = c.copy(); d = ImageDraw.Draw(L)
    for f in feats:
        g = shapely.geometry.shape(f['geometry']); cs = np.array(g.exterior.coords if g.geom_type == 'Polygon' else g.coords)
        px_, py_ = aer.px(cs[:, 0], cs[:, 1]); d.line([((a - X0[0]) * sc, (b - Y0[0]) * sc) for a, b in zip(px_, py_)], fill=COL[f['properties']['kind']], width=2)
    S = Image.new('RGB', (2010, 1030), 'white'); S.paste(c, (0, 30)); S.paste(L, (1010, 30)); ImageDraw.Draw(S).text((6, 8), title, fill='black')
    S.save(out, quality=80)
def main():
    cells = json.load(open(sys.argv[1])); out = sys.argv[2]; os.makedirs(out, exist_ok=True)
    a, b = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (0, len(cells))
    for cell in cells[a:b]:
        cid, x, y, h = cell['id'], cell['x'], cell['y'], cell['h']; t0 = time.time()
        try:
            im, px0, py0, nt, miss = mosaic(x - h - 120, y - h - 120, x + h + 120, y + h + 120)
            aer = X.Aerial(im, Z, px0, py0, T)
            curbs = [shapely.LineString(c) for c in cell['curbs']]
            dat = X.solve_datum(aer, curbs) if len(curbs) else None
            dx, dy = (dat['dx'], dat['dy']) if dat else (-4.3, 3.0)
            cu = shapely.unary_union([shapely.affinity.translate(c, dx, dy) for c in curbs]) if curbs else shapely.GeometryCollection()
            legs = cell['legs']; nodes = np.array(sorted({(round(l[3][0][0]), round(l[3][0][1])) for l in legs}), float)
            box = (x - h, y - h, x + h, y + h); road = M.road_area(legs, box)
            if road is not None: shapely.prepare(road)
            if os.environ.get('XWSAM_CKPT'):
                import xwsam; X.SAM = xwsam.SamReader(aer, os.environ['XWSAM_CKPT'])
            feats, rows, bars, cls = M.process_cell(aer, box, cu, nodes, road=road)
            for f in feats: f['properties']['cell'] = cid
            json.dump({'type': 'FeatureCollection', 'features': feats, 'datum': dat and {k: float(v) for k, v in dat.items()}}, open(f'{out}/{cid}.geojson', 'w'))
            json.dump({'cell': cid, 'x': x, 'y': y, 'tiles': nt, 'missing_tiles': miss, 'datum': [dx, dy], 'rows': rows, 'sec': round(time.time() - t0, 1)}, open(f'{out}/{cid}_rows.json', 'w'), default=str)
            n = sum(1 for r in rows if r['status'] == 'crosswalk')
            proof(aer, im, feats, x, y, h, f'{out}/{cid}.jpg', f'{cid}  {x:.0f},{y:.0f}  crosswalks {n}  datum {dx},{dy}')
            print(cid, n, 'crosswalks', round(time.time() - t0, 1), 's', flush=True)
        except Exception:
            traceback.print_exc(); json.dump({'cell': cid, 'error': traceback.format_exc()}, open(f'{out}/{cid}_rows.json', 'w'))
main()
