# Gate scores against labels (chip pixel coords, 0.25 ft/px). Pred and truth use the label format of mm/label/finalize_g.py
# (crosswalk = members: its bars and edge lines; a prediction may give a crosswalk 'poly' (shapely) instead, e.g. area models).
# Crosswalk P/R: a predicted crosswalk matches a true one when their bar-hull IoU >= 0.3 (one to one).
# Bars matched: share of painted true bars (state clear/worn) with a predicted bar of IoU >= 0.3.
# Edges: per readable true bar edge (long side), mean distance from the matched predicted edge, share within 0.5 ft.
# Region: only elements centred in the truth label region count; crosswalk hulls are clipped to it (>= 25 sq ft inside).
# Stop bars: centreline distance (mean of end-point distances to the true line) within 1 ft; outside-lane count from a flag set by the frame check.
import json, sys, numpy as np
from shapely.geometry import Polygon, MultiPoint, LineString, box
RES = 0.25
REG = None  # label region of the chip being scored (truth region_px): elements count when their centre is inside, crosswalks are clipped to it
def inreg(p): return REG is None or REG.contains(p.centroid)
def polys(L, c): return [(i, q) for i, q in ((i, Polygon(e['poly']).buffer(0)) for i, e in enumerate(L['elements']) if e['cls'] == c and len(e['poly']) >= 3) if inreg(q)]
def iou(a, b): u = a.union(b).area; return a.intersection(b).area / u if u else 0
def match(A, B, t):
    pairs = sorted(((iou(a, b), i, j) for i, a in A for j, b in B if a.distance(b) < 2), reverse=True); ua, ub, m = set(), set(), []
    for s, i, j in pairs:
        if s >= t and i not in ua and j not in ub: ua.add(i); ub.add(j); m.append((i, j))
    return m
def long_edges(p):
    r = p.minimum_rotated_rectangle; c = list(r.exterior.coords)[:4]
    e = sorted([(LineString([c[k], c[(k + 1) % 4]])) for k in range(4)], key=lambda l: -l.length); return e[:2]
def centreline(p):
    r = p.minimum_rotated_rectangle; c = list(r.exterior.coords)[:4]
    e = sorted([(c[k], c[(k + 1) % 4]) for k in range(4)], key=lambda q: np.hypot(q[1][0] - q[0][0], q[1][1] - q[0][1]))[:2]  # short edges
    return LineString([np.mean(e[0], 0), np.mean(e[1], 0)])
def score(T, P):
    global REG
    out = {}; REG = box(*T['region_px']) if T.get('region_px') else None
    hull = lambda L, x: x['poly'] if 'poly' in x else MultiPoint([q for b in x['members'] for q in L['elements'][b]['poly']]).convex_hull
    clip = lambda h: h if REG is None else h.intersection(REG)
    xt = [(i, h) for i, h in ((i, clip(hull(T, x))) for i, x in enumerate(T['crosswalks']) if x.get('members') or 'poly' in x) if h.area >= 400]  # >= 25 sq ft inside
    xp = [(i, h) for i, h in ((i, clip(hull(P, x))) for i, x in enumerate(P['crosswalks']) if x.get('members') or 'poly' in x) if h.area >= 400]
    m = match(xt, xp, 0.3); out['xw'] = {'tp': len(m), 'fn': len(xt) - len(m), 'fp': len(xp) - len(m)}
    bt = [(i, p) for i, p in polys(T, 'XB') if T['elements'][i]['state'] != 'hidden']; bp = polys(P, 'XB'); mb = match(bt, bp, 0.3)
    out['bars'] = {'painted': len(bt), 'matched': len(mb)}
    BT, BP = dict(bt), dict(bp); d = []
    for i, j in mb:
        if T['elements'][i]['state'] != 'clear': continue
        for et in long_edges(BT[i]):
            ep = min(long_edges(BP[j]), key=lambda l: l.centroid.distance(et.centroid))
            d.append(np.mean([ep.distance(et.interpolate(f, normalized=True)) for f in (0.1, 0.5, 0.9)]) * RES)
    out['edges'] = {'n': len(d), 'within_0.5': int(sum(x <= 0.5 for x in d))}
    st = polys(T, 'SB'); sp = polys(P, 'SB'); ms = match(st, sp, 0.1); S1, S2 = dict(st), dict(sp); ds = []
    for i, j in ms:
        ct, cp = centreline(S1[i]), centreline(S2[j])
        ds.append(np.mean([ct.distance(cp.interpolate(f, normalized=True)) for f in (0.1, 0.5, 0.9)]) * RES)
    out['stop'] = {'true': len(st), 'pred': len(sp), 'matched': len(ms), 'within_1ft': int(sum(x <= 1.0 for x in ds)),
                   'outside_lanes': sum(1 for e in P['elements'] if e['cls'] == 'SB' and e.get('outside_lanes') and inreg(Polygon(e['poly'])))}
    return out
def total(rows):
    t = {}
    for r in rows:
        for k, v in r.items():
            for kk, vv in v.items(): t.setdefault(k, {}).setdefault(kk, 0); t[k][kk] += vv
    x = t.get('xw', {}); b = t.get('bars', {}); e = t.get('edges', {}); s = t.get('stop', {})
    g = {'xw_precision': x.get('tp', 0) / max(x.get('tp', 0) + x.get('fp', 0), 1), 'xw_recall': x.get('tp', 0) / max(x.get('tp', 0) + x.get('fn', 0), 1),
         'bars_matched': b.get('matched', 0) / max(b.get('painted', 0), 1), 'edges_within_0.5ft': e.get('within_0.5', 0) / max(e.get('n', 0), 1),
         'stop_within_1ft': s.get('within_1ft', 0) / max(s.get('true', 0), 1), 'stop_outside_lanes': s.get('outside_lanes', 0)}
    g['pass'] = {'xw_precision': g['xw_precision'] >= 0.98, 'xw_recall': g['xw_recall'] >= 0.95, 'bars': g['bars_matched'] >= 0.95,
                 'edges': g['edges_within_0.5ft'] >= 0.90, 'stop': g['stop_within_1ft'] >= 0.90, 'stop_outside': g['stop_outside_lanes'] == 0}
    return t, g
