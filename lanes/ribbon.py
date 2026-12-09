"""Straightened RGB ribbons (0.25 ft across, 0.5 ft along) for listed segments, for visual checks."""
import json, sys, os, math
import numpy as np
from PIL import Image
from shapely.geometry import LineString
sys.path.insert(0, os.path.dirname(__file__))
import stripes as S
segs = json.load(open(sys.argv[1])); want = set(int(x) for x in open(sys.argv[2]).read().split())
os.makedirs(sys.argv[3], exist_ok=True)
for sid, typ, hw, coords in segs:
    if sid not in want: continue
    L = LineString(coords); R = hw + 8.0; off = np.arange(-R, R + 1e-6, S.RES)
    rows = []
    for t in np.arange(0, L.length, 0.5):
        a = L.interpolate(max(0, t - 2)); b = L.interpolate(min(L.length, t + 2)); p = L.interpolate(t)
        dx, dy = b.x - a.x, b.y - a.y; s = math.hypot(dx, dy) or 1; nx, ny = -dy / s, dx / s
        rows.append(S.sample(p.x + nx * off, p.y + ny * off))
    im = np.nan_to_num(np.array(rows)).clip(0, 255).astype(np.uint8)
    Image.fromarray(im).save(f'{sys.argv[3]}/{sid}.png')
    print(sid, im.shape, flush=True)
