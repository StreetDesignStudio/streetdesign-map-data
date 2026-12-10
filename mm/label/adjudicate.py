# Build the adjudicated test labels from two labelers (refined by refine.py) and the adjudication decisions.
# Items come from the disagreement kit (same order): (chip, type, x, y, index, other). Decisions per item:
#   c1 = first labeler governs; c2 = second labeler governs; add / drop = add the c2 crosswalk / drop the c1 crosswalk;
#   c2rep = replace the c1 crosswalk(s) by the c2 crosswalks over them. SB2 c2 adds the c2 bar (dropping c1 bars it overlaps),
#   SB1 c2 drops the c1 bar, SBd c2 takes the c2 geometry. whole_c2 chips take the c2 label as is.
# Then bars: a c2 bar missing from a c1 crosswalk joins it when its paint step is clear (refined) and it overlaps no bar there.
# usage: python3 adjudicate.py items.json decisions.json c1dir c2dir outdir
import json, sys, os, copy, numpy as np
from shapely.geometry import Polygon, MultiPoint
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'eval')); import score as S
P = lambda e: Polygon(e['poly']).buffer(0)
hull = lambda E, x: MultiPoint([q for b in x['members'] for q in E[b]['poly']]).convex_hull

def build(A, B, its, D, cid):
    EA, EB = A['elements'], B['elements']; drop, add, xadd, xdrop = set(), [], set(), set()
    for n, (c, t, x, y, i, ov) in its:
        d = D['items'].get(str(n), 'c1')
        if d == 'c1': continue
        if t.startswith('XW'):
            if d == 'add': xadd.add(i)
            elif d == 'drop': xdrop.add(i)
            elif d == 'c2rep':
                ca = [i] if t.startswith('XW1') else ov
                xdrop.update(ca); hs = [hull(EA, A['crosswalks'][k]) for k in ca]
                xadd.update(j for j, xb in enumerate(B['crosswalks']) if xb.get('members') and any(hull(EB, xb).intersects(h) for h in hs))
                if t.startswith('XW2'): xadd.add(i)
        elif t == 'SB2': add.append(i)
        elif t == 'SB1': drop.add(i)
        elif t == 'SBd': drop.add(i); add.append(ov)
    for k in xdrop: drop.update(A['crosswalks'][k]['members'])
    for j in add:  # a c2 stop bar replaces the c1 stop bars it overlaps
        pj = P(EB[j]).buffer(4); drop.update(i for i, e in enumerate(EA) if e['cls'] == 'SB' and P(e).intersects(pj))
    for x, y, r in D.get('drop_sb_near', {}).get(cid, []):
        drop.update(i for i, e in enumerate(EA) if e['cls'] == 'SB' and np.hypot(e['cx'] - x, e['cy'] - y) < r)
    els, remap = [], {}
    for i, e in enumerate(EA):
        if i not in drop: remap[i] = len(els); els.append(dict(e, src='c1'))
    xws = [{'members': [remap[m] for m in x['members'] if m in remap], 'style': x['style'], 'src': 'c1'}
           for k, x in enumerate(A['crosswalks']) if k not in xdrop]
    for j in add: els.append(dict(EB[j], src='c2'))
    for j in sorted(xadd):
        x = B['crosswalks'][j]; base = len(els); els += [dict(EB[m], src='c2') for m in x['members']]
        xws.append({'members': list(range(base, base + len(x['members']))), 'style': x['style'], 'src': 'c2'})
    for x1, y1, x2, y2, w in D.get('seg', {}).get(cid, []):
        u = np.array([x2 - x1, y2 - y1]); L = np.linalg.norm(u); u /= L; n = np.array([-u[1], u[0]]) * w / S.RES / 2
        p = [[x1 + n[0], y1 + n[1]], [x2 + n[0], y2 + n[1]], [x2 - n[0], y2 - n[1]], [x1 - n[0], y1 - n[1]]]
        els.append({'cls': 'SB', 'color': 'white', 'cx': (x1 + x2) / 2, 'cy': (y1 + y2) / 2, 'ang': float(np.degrees(np.arctan2(u[1], u[0]))),
                    'L': round(L * S.RES, 2), 'W': w, 'state': 'clear', 'cause': None, 'poly': p, 'from': 'adjudicator_line', 'src': 'adj'})
    nb = 0  # bar union inside c1 crosswalks
    for x in xws:
        if x['src'] != 'c1' or not x['members']: continue
        h = MultiPoint([q for m in x['members'] for q in els[m]['poly']]).convex_hull.buffer(16)
        have = [P(els[m]) for m in x['members'] if els[m]['cls'] == 'XB']
        for e in EB:
            if e['cls'] != 'XB' or not e.get('refined') or not h.contains(P(e).centroid): continue
            pe = P(e)
            if any(pe.intersection(q).area > 0.2 * min(pe.area, q.area) for q in have): continue
            x['members'].append(len(els)); els.append(dict(e, src='c2', joined=True)); have.append(pe); nb += 1
    out = dict(A, labeler='adj', elements=els, crosswalks=[x for x in xws if x['members']], adjudication={'drop': len(drop), 'add_sb': len(add), 'add_xw': len(xadd), 'union_bars': nb})
    return out

if __name__ == '__main__':
    items, D = json.load(open(sys.argv[1])), json.load(open(sys.argv[2])); c1, c2, od = sys.argv[3:6]; os.makedirs(od, exist_ok=True)
    by = {}
    for n, it in enumerate(items): by.setdefault(it[0], []).append((n, it))
    tot = {}
    for f in sorted(os.listdir(c1)):
        if not f.endswith('.json') or f.startswith('decisions'): continue
        cid = f[:-5]; A, B = json.load(open(f'{c1}/{f}')), json.load(open(f'{c2}/{f}'))
        if cid in D['whole_c2']: out = dict(B, labeler='adj', adjudication='whole_c2', exclude=B.get('exclude'))
        elif A.get('exclude'): out = dict(A, labeler='adj')
        else: out = build(A, B, by.get(cid, []), D, cid)
        if isinstance(out.get('adjudication'), dict):
            for k, v in out['adjudication'].items(): tot[k] = tot.get(k, 0) + v
        json.dump(out, open(f'{od}/{f}', 'w'))
    print(tot)
