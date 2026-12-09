"""Aerial check sheets: LARIAC6 2020 z20 tiles with lines drawn over them.
Args: lines.json ([[kind, [[x,y],...] EPSG:2229], ...])  views.json ([[name, x, y, size_ft], ...])  outdir"""
import json, sys, os
import numpy as np
from PIL import Image, ImageDraw
sys.path.insert(0, os.path.dirname(__file__))
import stripes2 as S
C = {'double_yellow': (255, 200, 0), 'solid_yellow': (255, 140, 0), 'broken_yellow': (255, 255, 0), 'solid_white': (0, 255, 255),
     'broken_white': (255, 0, 255), 'old_line': (255, 0, 0), 'curb': (0, 255, 0)}
lines = json.load(open(sys.argv[1])); views = json.load(open(sys.argv[2])); os.makedirs(sys.argv[3], exist_ok=True)
for name, x, y, size in views:
    h = size / 2
    X, Y = S.gpx(np.array([x - h, x + h]), np.array([y - h, y + h]))
    x0, x1 = int(min(X)), int(max(X)); y0, y1 = int(min(Y)), int(max(Y))
    im = Image.new('RGB', (x1 - x0, y1 - y0))
    for tx in range(x0 // 256, x1 // 256 + 1):
        for ty in range(y0 // 256, y1 // 256 + 1):
            t = S.tile(tx, ty)
            if t is not None: im.paste(Image.fromarray(t.astype(np.uint8)), (tx * 256 - x0, ty * 256 - y0))
    raw = im.copy(); d = ImageDraw.Draw(im)
    for kind, co in lines:
        co = np.array(co)
        if co[:, 0].max() < x - h or co[:, 0].min() > x + h or co[:, 1].max() < y - h or co[:, 1].min() > y + h: continue
        px, py = S.gpx(co[:, 0], co[:, 1])
        d.line(list(zip((px - x0).tolist(), (py - y0).tolist())), fill=C.get(kind, (255, 255, 255)), width=2)
    both = Image.new('RGB', (im.width * 2 + 6, im.height), 'white'); both.paste(raw, (0, 0)); both.paste(im, (im.width + 6, 0))
    both.save(f'{sys.argv[3]}/{name}.png'); print(name, both.size, flush=True)
