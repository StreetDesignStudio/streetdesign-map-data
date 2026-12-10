# Apply a reviewer's decisions to first-pass classes and write label v1 for one junction.
# decisions: {"set": {"k": "CLS"|"NEG"}, "hidden": {"k": "car|shadow|tree"}, "worn": [k], "add": [[x, y, "CLS"], ...], "xw": [[k, ...], ...], "note": ""}
# Output: {"id", "year", "labeler", "elements": [{cls, color, state, poly (px), from}], "crosswalks": [{bars:[i], style}], "note"}
import json, numpy as np, cv2
def finalize(jid, props, dec, labeler, pred=None, img=None, year='2020'):
    P = {str(e['k']): e for e in props}
    for k, c in dec.get('set', {}).items(): P[k]['cls'] = c
    els = []
    for k, e in P.items():
        if e.get('cls', 'NEG') == 'NEG': continue
        st = 'hidden' if k in dec.get('hidden', {}) else 'worn' if int(k) in dec.get('worn', []) else 'clear'
        els.append({'k': int(k), 'cls': e['cls'], 'color': e.get('expect') if e.get('expect') in ('white', 'yellow') and not dec.get('keep_read_colour') else e['color'],
                    'state': st, 'cause': dec.get('hidden', {}).get(k), 'poly': e.get('sam_poly') or e['poly'], 'from': 'proposal'})
    if dec.get('add') and pred is not None:
        pred.set_image(np.asarray(img))
        for x, y, c in dec['add']:
            m, s, _ = pred.predict(point_coords=np.array([[x, y]]), point_labels=np.array([1]), multimask_output=False)
            cs, _ = cv2.findContours(m[0].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if cs: els.append({'k': None, 'cls': c, 'color': 'white', 'state': 'clear', 'poly': cv2.approxPolyDP(max(cs, key=cv2.contourArea), 1.0, True)[:, 0].tolist(), 'from': 'added', 'sam': float(s[0])})
    idx = {e['k']: i for i, e in enumerate(els) if e['k'] is not None}
    xw = [{'bars': [idx[k] for k in g if k in idx], 'style': 'continental'} for g in dec.get('xw', [])]
    return {'id': jid, 'year': year, 'labeler': labeler, 'elements': els, 'crosswalks': xw, 'note': dec.get('note', '')}
