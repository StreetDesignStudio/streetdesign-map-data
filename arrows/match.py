"""Match each photo-read lane arrow against the paint on the LARIAC6 2020 aerial (z20 cached tiles, 4 requests at a time).

For each arrow a chip is resampled in the street frame (s along the street, t across it, 0.25 ft cells) around the
photo position. Five CA MUTCD A24A contours (through, left, right, through-left, through-right) in both directions are
correlated with the chip (normalized). Output per arrow: best type, direction, position and score, and the runner-up.
"""
import json, sys, math, os, concurrent.futures as cf
import numpy as np, cv2
from PIL import Image, ImageDraw
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'gap'))
DEBUG_EVERY = int(os.environ.get('DEBUG_EVERY', '0'))
RES = 0.25; FT_PER_UNIT = 10.0 / 9200.0
S = json.load(open(os.path.join(os.path.dirname(__file__), 'mutcd-arrows.json')))['symbols']
def template(kind, sgn, sc=1.0):
    mir = kind in ('right', 'through-right'); sk = {'right': 'left', 'through-right': 'through-left'}.get(kind, kind)
    s = S[sk]; x1, y1, x2, y2 = s['source_bounds']; cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    # arrow frame: along = tip direction (+s), across = driver's left (+t)
    pts = [(-(py - cy) * FT_PER_UNIT * sc, -(px - cx) * FT_PER_UNIT * sc * (-1 if mir else 1)) for px, py in s['points']]
    if sgn < 0: pts = [(-a, -b) for a, b in pts]
    A = [a for a, b in pts]; B = [b for a, b in pts]
    pad = 1.5; a0, a1, b0, b1 = min(A) - pad, max(A) + pad, min(B) - pad, max(B) + pad
    W = int(round((a1 - a0) / RES)); H = int(round((b1 - b0) / RES))
    im = Image.new('L', (W, H), 0)
    ImageDraw.Draw(im).polygon([((a - a0) / RES, (b1 - b) / RES) for a, b in pts], fill=255)
    return np.asarray(im, np.float32) / 255.0, (a0, b1)   # row 0 = max t
KINDS = ['through', 'left', 'right', 'through-left', 'through-right']
SCALES = (0.7, 0.85, 1.0, 1.2)
TPL = {(k, s, sc): template(k, s, sc) for k in KINDS for s in (1, -1) for sc in SCALES}
def run(rec):
    i, cx, cy, ux, uy, kind, src = rec
    import gapfill as G
    nx, ny = -uy, ux
    SA, TA = 22.0, 12.0
    sv = np.arange(-SA, SA + 1e-6, RES); tv = np.arange(TA, -TA - 1e-6, -RES)
    Sg, Tg = np.meshgrid(sv, tv)
    X = cx + Sg * ux + Tg * nx; Y = cy + Sg * uy + Tg * ny
    img = G.Mosaic(X.min() - 2, Y.min() - 2, X.max() + 2, Y.max() + 2)
    chip = img.sample(X.ravel(), Y.ravel()).reshape(X.shape).astype(np.float32)
    if np.isnan(chip).mean() > 0.2: return {'i': i, 'status': 'no_image'}
    chip = np.nan_to_num(chip, nan=float(np.nanmean(chip)))
    raw = chip
    # paint only: white top-hat (removes asphalt shading), then take out long stripes along the street (lane lines, edge lines)
    k4 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(4 / RES) | 1, int(4 / RES) | 1))
    th = chip - cv2.morphologyEx(chip, cv2.MORPH_OPEN, k4)
    lines = cv2.morphologyEx(th, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (int(15 / RES), 1)))
    chip = np.clip(th - lines, 0, None).astype(np.float32)
    res = []
    for (k, sg, sc), (tp, (a0, b1)) in TPL.items():
        if tp.shape[0] >= chip.shape[0] or tp.shape[1] >= chip.shape[1]: continue
        r = cv2.matchTemplate(chip, tp, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        col, row = loc
        # template origin (a0,b1) maps to chip cell (row,col): s = sv[col] - a0 ; t = tv[row] - b1  -> arrow centre offset
        ds = sv[col] - a0; dt = tv[row] - b1
        res.append((float(mx), k, sg, round(float(ds), 2), round(float(dt), 2), sc))
    res.sort(reverse=True)
    best = res[0]
    # a lane-line dash looks like a through arrow: compare with plain bars of the same length at the matched spot
    bar = -1.0
    for Lb in (6.0, 8.0, 10.0, 12.0):
        for wb in (0.5, 0.75, 1.0):
            tb = np.zeros((int((wb + 3) / RES), int((Lb + 3) / RES)), np.float32)
            tb[int(1.5 / RES):int((1.5 + wb) / RES), int(1.5 / RES):int((1.5 + Lb) / RES)] = 1
            rb = cv2.matchTemplate(chip, tb, cv2.TM_CCOEFF_NORMED)
            # bar centre in chip cells near the arrow centre
            cc = (best[3] + SA) / RES; rr = (TA - best[4]) / RES
            c0 = int(cc - tb.shape[1] / 2); r0 = int(rr - tb.shape[0] / 2); w = int(2 / RES)
            win = rb[max(0, r0 - w):max(0, r0 + w + 1), max(0, c0 - w):max(0, c0 + w + 1)]
            if win.size: bar = max(bar, float(win.max()))
    second_kind = next((r for r in res if r[1] != best[1] or r[2] != best[2]), None)
    photo = max((r for r in res if r[1] == kind), default=None)
    if DEBUG_EVERY and i % DEBUG_EVERY == 0:
        os.makedirs('arrows/out/debug', exist_ok=True)
        g = np.clip((raw - raw.min()) / (np.ptp(raw) + 1e-6) * 255, 0, 255).astype(np.uint8)
        im = Image.fromarray(g).convert('RGB'); dr = ImageDraw.Draw(im)
        tp, (a0, b1) = TPL[(best[1], best[2], best[5])]; c0 = int(round((best[3] + a0 + SA) / RES)); r0 = int(round((TA - (best[4] + b1)) / RES))
        ys, xs = np.nonzero(tp > 0.5)
        for y_, x_ in zip(ys[::3], xs[::3]): dr.point((c0 + x_, r0 + y_), fill=(0, 255, 255))
        im = im.resize((im.width * 2, im.height * 2)); ImageDraw.Draw(im).text((2, 2), f"{i} photo={kind} best={best[1]}{'+' if best[2]>0 else '-'} {best[0]:.2f} bar {bar:.2f}", fill=(255, 255, 0))
        im.save(f'arrows/out/debug/a{i}.png')
    return {'i': i, 'status': 'ok', 'bar': round(bar, 3), 'best': best, 'second': second_kind, 'photo_kind_best': photo,
            'chip_mean': round(float(chip.mean()), 1), 'chip_std': round(float(chip.std()), 1)}
def safe(q):
    try: return run(q)
    except Exception as e: return {'i': q[0], 'status': 'error', 'err': str(e)[:150]}
if __name__ == '__main__':
    recs = json.load(open(sys.argv[1]))[int(sys.argv[2]):int(sys.argv[3])]
    out = []
    with cf.ThreadPoolExecutor(4) as ex:
        for n, r in enumerate(ex.map(safe, recs)):
            out.append(r)
            if n % 500 == 0: print(n, flush=True)
    json.dump(out, open(sys.argv[4], 'w'), separators=(',', ':'))
