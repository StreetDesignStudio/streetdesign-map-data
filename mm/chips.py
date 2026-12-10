# North-up EPSG:2229 image chips per junction, 0.25 ft/px, 320 ft square, from cached ortho tiles.
# Args: junctions.json outdir year(2020|2014|2011) [start end]. Writes {id}_{year}.jpg + {id}_{year}.json (x0, y0, res)
import json, sys, os, io, time, urllib.request, numpy as np
from PIL import Image
from pyproj import Transformer
from scipy.ndimage import map_coordinates
T = Transformer.from_crs(2229, 4326, always_xy=True)
SRC = {'2020': ('https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/tile/{z}/{y}/{x}', 21),
       '2014': ('https://cache.gis.lacounty.gov/cache/rest/services/LACounty_Cache/LACounty_Aerial_2014/MapServer/tile/{z}/{y}/{x}', 21),
       '2011': ('https://cache.gis.lacounty.gov/cache/rest/services/LACounty_Cache/LACounty_Aerial_2011/MapServer/tile/{z}/{y}/{x}', 21)}
RES, SIZE = 0.25, 320.0
def get(u):
    for a in range(4):
        try: return urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'sds-mm'}), timeout=60).read()
        except Exception: time.sleep(1 + 2 * a)
def chip(j, year):
    url, Z = SRC[year]; n = 2 ** Z * 256
    x0, y1 = j['x'] - SIZE / 2, j['y'] + SIZE / 2; N = int(SIZE / RES)
    gx, gy = np.meshgrid(x0 + (np.arange(N) + 0.5) * RES, y1 - (np.arange(N) + 0.5) * RES)
    lon, lat = T.transform(gx, gy); la = np.radians(lat)
    px = (lon + 180) / 360 * n; py = (1 - np.log(np.tan(la) + 1 / np.cos(la)) / np.pi) / 2 * n
    tx0, ty0 = int(px.min() // 256), int(py.min() // 256); tx1, ty1 = int(px.max() // 256), int(py.max() // 256)
    m = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256, 3), np.uint8); miss = 0
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            b = get(url.format(z=Z, x=tx, y=ty))
            if b: m[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = np.asarray(Image.open(io.BytesIO(b)).convert('RGB'))
            else: miss += 1
    cy, cx = py - ty0 * 256 - 0.5, px - tx0 * 256 - 0.5
    out = np.stack([map_coordinates(m[..., c], [cy, cx], order=1) for c in range(3)], -1)
    return Image.fromarray(out), {'id': j['id'], 'year': year, 'x0': x0, 'y1': y1, 'res': RES, 'n': N, 'miss': miss}
if __name__ == '__main__':
    J = json.load(open(sys.argv[1])); od = sys.argv[2]; yr = sys.argv[3]; os.makedirs(od, exist_ok=True)
    a, b = (int(sys.argv[4]), int(sys.argv[5])) if len(sys.argv) > 5 else (0, len(J))
    import concurrent.futures as cf
    def one(j):
        if os.path.exists(f"{od}/{j['id']}_{yr}.json"): return
        im, meta = chip(j, yr); im.save(f"{od}/{j['id']}_{yr}.jpg", quality=93); json.dump(meta, open(f"{od}/{j['id']}_{yr}.json", 'w'))
    with cf.ThreadPoolExecutor(4) as ex: list(ex.map(one, J[a:b]))
