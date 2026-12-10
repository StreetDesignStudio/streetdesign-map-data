# Image stats per junction (LARIAC6 2020, z20, 200 ft box) for stratified sampling. Args: cand.json out.json
import json, sys, io, time, urllib.request, concurrent.futures as cf, numpy as np
from PIL import Image
TILE = 'https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/tile/{z}/{y}/{x}'
Z = 20
def get(u):
    for a in range(4):
        try: return urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'sds-mm'}), timeout=60).read()
        except Exception: time.sleep(1 + 2 * a)
def px(lon, lat):
    la = np.radians(lat); n = 2 ** Z * 256
    return (lon + 180) / 360 * n, (1 - np.log(np.tan(la) + 1 / np.cos(la)) / np.pi) / 2 * n
def stats(j):
    X, Y = px(j['lon'], j['lat']); r = 200 / 0.4898 / 2  # half box in z20 px (0.149 m = 0.49 ft)
    tx0, tx1, ty0, ty1 = int((X - r) // 256), int((X + r) // 256), int((Y - r) // 256), int((Y + r) // 256)
    im = Image.new('RGB', ((tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256)); miss = 0
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            b = get(TILE.format(z=Z, x=tx, y=ty))
            if b: im.paste(Image.open(io.BytesIO(b)).convert('RGB'), ((tx - tx0) * 256, (ty - ty0) * 256))
            else: miss += 1
    a = np.asarray(im, float)[int(Y - r) - ty0 * 256:int(Y + r) - ty0 * 256, int(X - r) - tx0 * 256:int(X + r) - tx0 * 256]
    R, G, B = a[..., 0], a[..., 1], a[..., 2]; L = a.mean(2); S = a.max(2) - a.min(2)
    mid = (L > 70) & (L < 190) & (S < 25)
    return {'id': j['id'], 'miss': miss, 'shadow': float((L < 55).mean()), 'veg': float(((G > R + 8) & (G > B) & (L < 160)).mean()),
            'white': float(((L > 200) & (S < 30)).mean()), 'yellow': float(((R > 150) & (G > 120) & (B < R - 60)).mean()),
            'pave': float(np.median(L[mid])) if mid.sum() > 100 else None}
C = json.load(open(sys.argv[1])); out = []
with cf.ThreadPoolExecutor(4) as ex:
    for i, s in enumerate(ex.map(stats, C)):
        out.append(s)
        if i % 200 == 0: print(i, flush=True)
json.dump(out, open(sys.argv[2], 'w'))
