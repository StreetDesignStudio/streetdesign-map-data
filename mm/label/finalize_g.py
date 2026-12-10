# Gated-class labels (XB, XL, SB) for the label region (centre 800 px = 200 ft) of one chip, from proposals + reviewer decisions.
# decisions: {"neg": [k], "set": {"k": "XB|XL|SB|NEG"}, "hidden": {"k": "car|shadow|tree"}, "worn": [k],
#             "add": [[x, y, "CLS"]] (chip px, SAM point prompt), "miss": ["text"], "note": ""}
# Every gated proposal in the region not listed is accepted as read. Crosswalks = connected bars/edge lines (parallel, 1.5-30 ft apart).
import json, numpy as np, cv2
from rules import rel
G, R0, R1 = ('XB', 'XL', 'SB'), 240, 1040
def inreg(e): return R0 <= e['cx'] <= R1 and R0 <= e['cy'] <= R1
def finalize(jid, props, dec, labeler, pred=None, img=None, year='2020'):
    P = {str(e['k']): e for e in props if not e.get('inferred') and inreg(e)}
    S = {k: e['cls'] for k, e in P.items() if e.get('cls') in G}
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
    xs = [i for i, e in enumerate(els) if e['cls'] in ('XB', 'XL')]; grp = {i: i for i in xs}
    def root(i):
        while grp[i] != i: i = grp[i]
        return i
    for i in xs:
        for j in xs:
            if i < j and rel(els[i], els[j])[0] < 12 and rel(els[i], els[j])[1] < 30 and rel(els[i], els[j])[2] < max(8, 0.6 * min(els[i]['L'], els[j]['L'])): grp[root(j)] = root(i)
    xw = {}
    for i in xs: xw.setdefault(root(i), []).append(i)
    xw = [{'members': g, 'style': 'continental' if any(els[i]['cls'] == 'XB' for i in g) else 'two-line'} for g in xw.values()]
    return {'id': jid, 'year': year, 'labeler': labeler, 'region_px': [R0, R0, R1, R1], 'classes': list(G), 'elements': els,
            'crosswalks': xw, 'miss': dec.get('miss', []), 'note': dec.get('note', '')}
