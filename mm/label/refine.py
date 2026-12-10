# Snap labeled bars and lines to the paint: the labeler decides what exists, the image decides where its edges are.
# Per element (XB, XL, SB, state clear): median profile across the bar (R+G mean, so yellow counts) over the middle 70% of
# its length, half-max crossings give both long edges to subpixel; a profile along the centre gives the two ends.
# A side is moved only where the paint step is clear (contrast >= 12) and the move is <= 1.5 ft; otherwise it stays as labeled.
# usage: python3 refine.py chipdir labeldir_in labeldir_out
import json, os, sys, cv2, numpy as np
RES = 0.25  # ft per px
WMAX = {'XB': 4.0, 'XL': 2.5, 'SB': 3.5}

def sample(g, pts):
    m = pts.astype(np.float32); return cv2.remap(g, m[..., 0], m[..., 1], cv2.INTER_LINEAR)

def crossing(p, i0, lvl, step):  # first subpixel crossing below lvl walking from i0 by step
    i = i0
    while 0 <= i + step < len(p):
        if p[i + step] < lvl: return i + step * (p[i] - lvl) / max(p[i] - p[i + step], 1e-6)
        i += step
    return None

def edges(prof, lo, hi):  # prof sampled at offsets; return (left, right) crossings in index units around the core [lo, hi]
    core = prof[lo:hi + 1]
    if not len(core): return None
    pk = np.percentile(core, 75); bg = np.percentile(np.r_[prof[:max(lo - 2, 1)], prof[hi + 2:]], 30)
    if pk - bg < 12: return None
    lvl, im = (pk + bg) / 2, lo + int(np.argmax(core))
    a, b = crossing(prof, im, lvl, -1), crossing(prof, im, lvl, 1)
    return (a, b) if a is not None and b is not None else None

def refine_el(g, e):
    if e['cls'] not in WMAX or e.get('state') != 'clear' or len(e['poly']) < 3: return e, False
    (cx, cy), (w, h), a = cv2.minAreaRect(np.array(e['poly'], np.float32))
    if w < h: w, h, a = h, w, a + 90
    u = np.array([np.cos(np.radians(a)), np.sin(np.radians(a))]); n = np.array([-u[1], u[0]]); c = np.array([cx, cy])
    hl, hw, pad, st = w / 2, h / 2, 1.5 / RES, 0.25
    # across: offsets -hw-pad..hw+pad, stations over the middle 70% of the length
    off = np.arange(-hw - pad - 4, hw + pad + 4 + st, st); sta = np.linspace(-0.7 * hl, 0.7 * hl, max(5, int(w / 8)))
    P = sample(g, c + sta[:, None, None] * u + off[None, :, None] * n); prof = np.median(P, 0)
    lo, hi = np.searchsorted(off, -hw + 0.3 * hw), np.searchsorted(off, hw - 0.3 * hw)
    r = edges(prof, lo, hi); moved = False
    if r:
        l, rr = np.interp(r[0], np.arange(len(off)), off), np.interp(r[1], np.arange(len(off)), off)
        if abs(l + hw) <= pad and abs(rr - hw) <= pad and 0.3 / RES <= rr - l <= WMAX[e['cls']] / RES:
            c, hw, moved = c + (l + rr) / 2 * n, (rr - l) / 2, True
    # along: centre profile over the middle half of the width
    off2 = np.arange(-hl - pad - 4, hl + pad + 4 + st, st); acr = np.linspace(-0.5 * hw, 0.5 * hw, 3)
    Q = np.median(sample(g, c + off2[None, :, None] * u + acr[:, None, None] * n), 0)
    lo, hi = np.searchsorted(off2, -0.6 * hl), np.searchsorted(off2, 0.6 * hl)
    r = edges(Q, lo, hi)
    if r:
        l, rr = np.interp(r[0], np.arange(len(off2)), off2), np.interp(r[1], np.arange(len(off2)), off2)
        if abs(l + hl) <= pad: hl1 = l
        else: hl1 = -hl
        hr1 = rr if abs(rr - hl) <= pad else hl
        if hr1 - hl1 > 0.5 * w: c, hl, moved = c + (hl1 + hr1) / 2 * u, (hr1 - hl1) / 2, moved or (hl1, hr1) != (-hl, hl)
    if not moved: return e, False
    poly = [list(map(float, c + s * hl * u + t * hw * n)) for s, t in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    e = dict(e, poly=poly, cx=float(c[0]), cy=float(c[1]), L=round(2 * hl * RES, 2), W=round(2 * hw * RES, 2), refined=True, poly_label=e['poly'])
    return e, True

if __name__ == '__main__':
    cd, li, lo_ = sys.argv[1:4]; os.makedirs(lo_, exist_ok=True); nm = nt = 0
    for f in sorted(os.listdir(li)):
        if not f.endswith('.json') or f.startswith('decisions'): continue
        L = json.load(open(f'{li}/{f}')); im = cv2.imread(f"{cd}/{L['id']}_{L['year']}.jpg")
        if im is not None:
            g = (im[..., 2].astype(np.float32) + im[..., 1]) / 2; out = []
            for e in L['elements']:
                e2, m = refine_el(g, e); out.append(e2); nm += m; nt += e['cls'] in WMAX and e.get('state') == 'clear'
            L['elements'] = out; L['refine'] = 'refine.py v1'
        json.dump(L, open(f'{lo_}/{f}', 'w'))
    print('refined', nm, 'of', nt)
