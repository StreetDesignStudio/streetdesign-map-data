"""Pre-pilot evidence fetch on the runner: LARIAC 2020 aerial mosaic and OSM for each site.
Args: sites.json ([[name, x, y, half_ft], ...] EPSG:2229)  outdir"""
import json, sys, os, io, time, urllib.request, urllib.parse, concurrent.futures as cf
import numpy as np
from PIL import Image
from pyproj import Transformer
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
TILE = 'https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/tile/{z}/{y}/{x}'
def get(url, tries=4, data=None):
    for a in range(tries):
        try: return urllib.request.urlopen(urllib.request.Request(url, data=data, headers={'User-Agent': 'sds-prepilot'}), timeout=60).read()
        except Exception as e: err = e; time.sleep(1 + 2 * a)
    print('fail', url, err); return None
def px(lon, lat, z):
    lat = np.radians(lat); n = 2 ** z
    return (lon + 180) / 360 * n * 256, (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * n * 256
sites = json.load(open(sys.argv[1])); out = sys.argv[2]; os.makedirs(out, exist_ok=True)
probe = {}
for z in (20, 21, 22):
    lon, lat = TO_LL.transform(sites[0][1], sites[0][2]); X, Y = px(lon, lat, z)
    b = get(TILE.format(z=z, x=int(X // 256), y=int(Y // 256)), 2)
    probe[z] = None if b is None else len(b)
print('zoom probe', probe)
Z = max([z for z, v in probe.items() if v], default=20)
for name, x, y, h in sites:
    lon0, lat0 = TO_LL.transform(x - h, y - h); lon1, lat1 = TO_LL.transform(x + h, y + h)
    X0, Y1 = px(lon0, lat0, Z); X1, Y0 = px(lon1, lat1, Z)
    tx0, tx1, ty0, ty1 = int(X0 // 256), int(X1 // 256), int(Y0 // 256), int(Y1 // 256)
    W, H = (tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256
    im = Image.new('RGB', (W, H))
    jobs = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]
    with cf.ThreadPoolExecutor(4) as ex:
        for (tx, ty), b in zip(jobs, ex.map(lambda t: get(TILE.format(z=Z, x=t[0], y=t[1])), jobs)):
            if b: im.paste(Image.open(io.BytesIO(b)).convert('RGB'), ((tx - tx0) * 256, (ty - ty0) * 256))
    im.save(f'{out}/{name}_aerial.jpg', quality=92)
    json.dump({'z': Z, 'px0': tx0 * 256, 'py0': ty0 * 256, 'w': W, 'h': H, 'site': [name, x, y, h]}, open(f'{out}/{name}_aerial.json', 'w'))
    q = f'[out:json][timeout:90];(way["highway"]({lat0},{lon0},{lat1},{lon1});node({lat0},{lon0},{lat1},{lon1})["highway"];node({lat0},{lon0},{lat1},{lon1})["crossing"];way["footway"="crossing"]({lat0},{lon0},{lat1},{lon1});relation["type"="restriction"]({lat0},{lon0},{lat1},{lon1}););out body geom;'
    b = None
    for ep in ('https://overpass-api.de/api/interpreter', 'https://overpass.kumi.systems/api/interpreter'):
        b = get(ep, 2, data=urllib.parse.urlencode({'data': q}).encode())
        if b: break
    if b: open(f'{out}/{name}_osm.json', 'wb').write(b)
    print(name, W, H, 'osm', len(b) if b else None, flush=True)
