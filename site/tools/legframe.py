"""Straight leg frame from the verified curb: walk the OSM leg axis 50-250 ft out, cast normals, take the nearest curb
hit on each side, RANSAC a straight line through each side's hits, share the direction. Frame origin = junction
centre projected on the centreline. Writes SITE_frames.json: per leg t (unit along outbound), n (left), origin, curb
offsets left/right, inlier counts, residual sd."""
import sys, json, numpy as np, shapely, shapely.affinity
from shapely.geometry import LineString, shape
from shapely.ops import unary_union
site = sys.argv[1]
M = json.load(open(f'/home/user/prepilot/{site}_model.json')); J = np.array(M['junction_xy'])
dx, dy = json.load(open(f'/home/user/prepilot/{site}_datum.json'))['shift_ft']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
curbs = unary_union([shapely.affinity.translate(shape(f['geometry']), dx, dy) for f in L['boe_curb']['features']])
rng = np.random.default_rng(0); out = []
def ransac(P, it=400, tol=0.6):
    best = None
    for _ in range(it):
        i, j = rng.choice(len(P), 2, replace=False); d = P[j] - P[i]; nd = np.linalg.norm(d)
        if nd < 20: continue
        d /= nd; nn = np.array([-d[1], d[0]]); r = np.abs((P - P[i]) @ nn); inl = r < tol
        if best is None or inl.sum() > best.sum(): best = inl
    Q = P[best]; c = Q.mean(0); U, S, Vt = np.linalg.svd(Q - c); return c, Vt[0], best
for li, leg in enumerate(M['legs']):
    ax = LineString(leg['axis']); hits = {1: [], -1: []}
    for s in np.arange(40, min(ax.length, 260), 1.0):
        p = np.array(ax.interpolate(s).coords[0]); a = np.array(ax.interpolate(s - 5).coords[0]); b = np.array(ax.interpolate(min(ax.length, s + 5)).coords[0])
        t = (b - a) / np.linalg.norm(b - a); n = np.array([-t[1], t[0]])
        h = LineString([p - n * 70, p + n * 70]).intersection(curbs)
        for q in getattr(h, 'geoms', [h]):
            if q.geom_type != 'Point': continue
            o = (np.array(q.coords[0]) - p) @ n
            hits[1 if o > 0 else -1].append((abs(o), np.array(q.coords[0]), s))
    side = {}
    for sd in (1, -1):
        # nearest hit per station
        byS = {}
        for o, q, s in hits[sd]:
            if s not in byS or o < byS[s][0]: byS[s] = (o, q)
        P = np.array([q for o, q in byS.values()])
        c, d, inl = ransac(P); side[sd] = (c, d, inl, P)
    d1, d2 = side[1][1], side[-1][1]
    if d1 @ d2 < 0: d2 = -d2
    t = (d1 + d2); t /= np.linalg.norm(t)
    b = np.radians(leg['bearing_out']); tb = np.array([np.sin(b), np.cos(b)])
    if t @ tb < 0: t = -t
    n = np.array([-t[1], t[0]])
    oL = float((side[1][0] - J) @ n); oR = float((side[-1][0] - J) @ n)
    mid = (oL + oR) / 2; origin = J + n * mid
    rec = {'leg': li, 'name': leg['name'], 'bearing_fit': float((np.degrees(np.arctan2(t[0], t[1])) + 360) % 360), 't': t.tolist(), 'n': n.tolist(), 'origin': origin.tolist(),
           'curb_left': oL - mid, 'curb_right': oR - mid, 'width': oL - oR,
           'inliers': [int(side[1][2].sum()), int(len(side[1][3])), int(side[-1][2].sum()), int(len(side[-1][3]))]}
    out.append(rec); print(li, leg['name'], round(rec['bearing_fit'], 1), 'width', round(rec['width'], 1), 'inliers', rec['inliers'])
json.dump(out, open(f'/home/user/prepilot/{site}_frames.json', 'w'))
