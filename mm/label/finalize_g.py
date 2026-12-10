# Gated-class labels (XB, XL, SB) for the label region (centre 800 px = 200 ft) of one chip, from proposals + reviewer decisions.
# decisions: {"keep": [k] (only these gated proposals stay; else all stay), "keepbox": [[x0, y0, x1, y1]] (also keep those inside), "neg": [k], "set": {"k": "XB|XL|SB|NEG"}, "hidden": {"k": "car|shadow|tree"}, "worn": [k],
#             "add": [[x, y, "CLS"]] (chip px, SAM point prompt), "ladder": [[x1, y1, x2, y2, hw, (bar deg)]] (crosswalk centreline end to end,
#             half width in chip px, bar direction if not square: bars read from paint along it), "seg": [[x1, y1, x2, y2, w_ft, "CLS"]] (lines read by the reviewer),
#             "xbpt": [[ladder index, x, y]] (bars the reader missed), "xwgroups": [[k]] (proposals forming one crosswalk), "miss": ["text"], "note": "", "exclude": "reason" (ambiguous truth: left out of scoring, counted in the datasheet)}
# Every gated proposal in the region not listed is accepted as read. Crosswalks = connected bars/edge lines (parallel, 1.5-30 ft apart).
import json, numpy as np, cv2
from scipy.signal import find_peaks
from rules import rel
G, R0, R1 = ('XB', 'XL', 'SB'), 240, 1040
def inreg(e): return R0 <= e['cx'] <= R1 and R0 <= e['cy'] <= R1
def ladder_bars(g, x1, y1, x2, y2, hw, deg=None):
    # Bars of a ladder crosswalk read from paint: brightness along the centreline over the middle 60% of the width,
    # peaks (R+G so yellow counts) with prominence >= 30% of median-to-95th percentile (at least 8), 2+ ft apart, 0.6-3.5 ft wide at half height
    # are bars; each bar spans the width between the edge lines.
    L = int(np.hypot(x2 - x1, y2 - y1)); u = np.array([x2 - x1, y2 - y1]) / L; n = np.array([-u[1], u[0]]) if deg is None else np.array([np.cos(np.radians(deg)), np.sin(np.radians(deg))])
    n = n / abs(n @ np.array([-u[1], u[0]]))  # bar direction scaled so the bar spans the width between the edge lines
    prof = np.array([np.mean([g[int(round(y1 + t * u[1] + s * n[1])), int(round(x1 + t * u[0] + s * n[0]))] for s in np.linspace(-0.6 * hw, 0.6 * hw, 9)]) for t in range(L)])
    m = np.median(prof); pk, pr = find_peaks(np.convolve(prof, np.ones(3) / 3, 'same'), prominence=max(8, 0.3 * (np.percentile(prof, 95) - m)), distance=8, width=(2.4, 14), rel_height=0.5)
    out = []
    iv = []
    for a, t in zip(pr['left_ips'], pr['right_ips']):  # one bar can give two peaks: merge overlapping extents
        if iv and a < iv[-1][1] + 1: iv[-1][1] = max(iv[-1][1], t)
        else: iv.append([a, t])
    if iv: mw = np.median([t - a for a, t in iv]); iv = [[a, t] for a, t in iv if t - a >= 0.5 * mw]  # drop slivers under half the typical bar width
    for a, t in iv:
        c = np.array([x1, y1]) + u * (a + t) / 2; w = (t - a) / 2
        poly = [(c + u * du * w + n * dn * hw).tolist() for du, dn in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        out.append({'k': None, 'cls': 'XB', 'color': 'white', 'cx': float(c[0]), 'cy': float(c[1]), 'ang': float(np.degrees(np.arctan2(n[1], n[0]))),
                    'L': 2 * hw * float(np.linalg.norm(n)) / 4, 'W': float(t - a) / 4, 'state': 'clear', 'poly': poly, 'from': 'ladder'})
    return out
def finalize(jid, props, dec, labeler, pred=None, img=None, year='2020'):
    P = {str(e['k']): e for e in props if not e.get('inferred') and inreg(e)}
    S = {k: e['cls'] for k, e in P.items() if e.get('cls') in G}
    inbox = lambda k: any(a <= P[k]['cx'] <= c and b <= P[k]['cy'] <= d for a, b, c, d in dec.get('keepbox', []))
    if 'keep' in dec: S = {k: (c if int(k) in dec['keep'] or inbox(k) else 'NEG') for k, c in S.items()}
    for k in dec.get('neg', []): S[str(k)] = 'NEG'
    for k, c in dec.get('set', {}).items(): S[str(k)] = c
    els = [{'k': int(k), 'cls': c, 'color': P[k].get('expect', P[k]['color']), 'cx': P[k]['cx'], 'cy': P[k]['cy'], 'ang': P[k]['ang'],
            'L': P[k].get('sam_L', P[k]['L']), 'W': P[k].get('sam_W', P[k]['W']),
            'state': 'hidden' if k in dec.get('hidden', {}) else 'worn' if int(k) in dec.get('worn', []) else 'clear',
            'cause': dec.get('hidden', {}).get(k), 'poly': P[k].get('sam_poly') or P[k]['poly'], 'from': 'proposal'} for k, c in S.items() if c != 'NEG']
    if dec.get('add') and pred is not None:
        pred.set_image(np.asarray(img))
        for x, y, c in dec['add']:
            m, s, _ = pred.predict(point_coords=np.array([[x, y]]), point_labels=np.array([1]), multimask_output=False)
            cs, _ = cv2.findContours(m[0].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not cs: continue
            (cx, cy), (w, h), a = cv2.minAreaRect(max(cs, key=cv2.contourArea)); L, W = max(w, h), min(w, h)
            els.append({'k': None, 'cls': c, 'color': 'white', 'cx': cx, 'cy': cy, 'ang': a if w >= h else a + 90, 'L': L / 4, 'W': W / 4, 'state': 'clear',
                        'poly': cv2.approxPolyDP(max(cs, key=cv2.contourArea), 1.0, True)[:, 0].tolist(), 'from': 'added', 'sam': float(s[0])})
    for li, l in enumerate(dec.get('ladder', [])):
        B = ladder_bars(np.asarray(img, float)[..., :2].mean(2), *l); els += [dict(b, xw=f'L{li}') for b in B]
        x1, y1, x2, y2, hw, *dg = l; u = np.array([x2 - x1, y2 - y1]) / np.hypot(x2 - x1, y2 - y1)
        n = np.array([-u[1], u[0]]) if not dg else np.array([np.cos(np.radians(dg[0])), np.sin(np.radians(dg[0]))]); n = n / abs(n @ np.array([-u[1], u[0]]))
        for lj, x, y in dec.get('xbpt', []):  # bars the reader missed, placed by the reviewer on this ladder (2 ft wide)
            if lj != li: continue
            c = np.array([x, y], float); poly = [(c + u * du * 4 + n * dn * hw).tolist() for du, dn in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            els.append({'k': None, 'cls': 'XB', 'color': 'white', 'cx': x, 'cy': y, 'ang': float(np.degrees(np.arctan2(n[1], n[0]))), 'L': 2 * hw * float(np.linalg.norm(n)) / 4,
                        'W': 2.0, 'state': 'clear', 'poly': poly, 'from': 'reviewer_bar', 'xw': f'L{li}'})
    for x1, y1, x2, y2, w, c in dec.get('seg', []):
        u = np.array([x2 - x1, y2 - y1]) / np.hypot(x2 - x1, y2 - y1); n = np.array([-u[1], u[0]]) * w * 2  # half width in px
        poly = [(np.array(p) + q).tolist() for p, q in (((x1, y1), -n), ((x2, y2), -n), ((x2, y2), n), ((x1, y1), n))]
        els.append({'k': None, 'cls': c, 'color': 'white', 'cx': (x1 + x2) / 2, 'cy': (y1 + y2) / 2, 'ang': float(np.degrees(np.arctan2(u[1], u[0]))),
                    'L': float(np.hypot(x2 - x1, y2 - y1)) / 4, 'W': w, 'state': 'clear', 'poly': poly, 'from': 'reviewer_line'})
    for gi, g in enumerate(dec.get('xwgroups', [])):  # reviewer grouping of proposal bars/lines into one crosswalk
        for e in els:
            if e['k'] in g: e['xw'] = f'G{gi}'
    for li, (x1, y1, x2, y2, hw, *_) in enumerate(dec.get('ladder', [])):  # edge lines of a ladder join its bars
        c = {'cx': (x1 + x2) / 2, 'cy': (y1 + y2) / 2, 'ang': np.degrees(np.arctan2(y2 - y1, x2 - x1))}; half = np.hypot(x2 - x1, y2 - y1) / 2 * 0.25
        for e in els:
            if e['cls'] == 'XL' and 'xw' not in e and rel(c, e)[0] < 12 and rel(c, e)[1] < (hw + 12) * 0.25 and rel(c, e)[2] < half + 4: e['xw'] = f'L{li}'
    xs = [i for i, e in enumerate(els) if e['cls'] in ('XB', 'XL')]; grp = {i: i for i in xs}
    def root(i):
        while grp[i] != i: i = grp[i]
        return i
    for i in xs:
        for j in xs:
            a, b = els[i].get('xw'), els[j].get('xw')
            if i >= j: continue
            r, line = rel(els[i], els[j]), els[i]['cls'] == els[j]['cls'] == 'XL'  # two-line: parallel lines whose extents overlap
            near = r[1] < 30 if line else r[1] < 16  # bars: next bar within 16 ft (up to two bars may be hidden), linked one to the next
            if a and b and a != b: continue  # reviewer grouping governs
            if els[i]['cls'] != els[j]['cls'] and not (a and a == b): continue  # bars and edge lines join only through a ladder
            if (a and a == b) or (r[0] < 12 and near and r[2] < ((els[i]['L'] + els[j]['L']) / 2 if line else max(8, 0.8 * max(els[i]['L'], els[j]['L'])))): grp[root(j)] = root(i)
    xw = {}
    for i in xs: xw.setdefault(root(i), []).append(i)
    xw = [{'members': g, 'style': {(1, 1): 'ladder', (1, 0): 'continental', (0, 1): 'two-line'}[(any(els[i]['cls'] == 'XB' for i in g), any(els[i]['cls'] == 'XL' for i in g))]} for g in xw.values()]
    return {'id': jid, 'year': year, 'labeler': labeler, 'region_px': [R0, R0, R1, R1], 'classes': list(G), 'elements': els,
            'crosswalks': xw, 'miss': dec.get('miss', []), 'note': dec.get('note', ''), 'exclude': dec.get('exclude')}
