"""Chain the window measurements of one leg into longitudinal lines, and draw them on the evidence strip.
python chains.py SITE LEG_INDEX -> strips/SITE_legN_lines.json and strips/SITE_legN_lines.png
A chain links windows 12.5 ft apart whose offsets differ by 1.2 ft or less, same colour; nearby peaks
in one window (within 0.8 ft) are one line. Pattern from fill: solid >= 0.8, broken 0.15 to 0.65 with 2+ pieces."""
import sys, json, collections, numpy as np
from PIL import Image, ImageDraw
site, li = sys.argv[1], int(sys.argv[2])
B = f'/home/user/prepilot/strips/{site}_leg{li}'
W = json.load(open(B + '_paint.json'))['windows']; S = json.load(open(B + '.json'))
by = collections.defaultdict(list)
for w in W: by[(w['s0'], w['col'])].append(w)
pk = collections.defaultdict(list)
for (s0, col), ws in by.items():
    ws = sorted(ws, key=lambda w: -w['fill']); kept = []
    for w in ws:
        if all(abs(w['off'] - k['off']) > 0.8 for k in kept): kept.append(w)
    pk[s0] += kept
chains = []
for s0 in sorted(pk):
    for w in pk[s0]:
        best = None
        for c in chains:
            last = c[-1]
            if last['col'] == w['col'] and abs(last['s0'] + 12.5 - s0) < 0.01 and abs(last['off'] - w['off']) <= 1.2:
                if best is None or abs(last['off'] - w['off']) < abs(best[-1]['off'] - w['off']): best = c
        if best is not None and best[-1]['s0'] != s0: best.append(w)
        else: chains.append([w])
lines = []
for c in chains:
    if len(c) < 2: continue
    fills = np.array([w['fill'] for w in c]); pieces = np.array([w['n_pieces'] for w in c])
    pat = 'solid' if np.median(fills) >= 0.8 else ('broken' if 0.15 <= np.median(fills) <= 0.65 and np.median(pieces) >= 2 else 'unclear')
    lines.append({'col': c[0]['col'], 'pattern': pat, 's_from': c[0]['s0'], 's_to': c[-1]['s0'] + 25, 'off_start': c[0]['off'], 'off_end': c[-1]['off'],
                  'offs': [[w['s0'] + 12.5, w['off']] for w in c], 'fill_med': round(float(np.median(fills)), 2)})
json.dump({'leg': S['leg'], 'lines': lines}, open(B + '_lines.json', 'w'), indent=0)
im = Image.open(B + '.png').convert('RGB'); d = ImageDraw.Draw(im); pad = 70; R = S['res']
C = {('white', 'solid'): (0, 255, 255), ('white', 'broken'): (255, 0, 255), ('yellow', 'solid'): (255, 170, 0), ('yellow', 'broken'): (255, 255, 0)}
for l in lines:
    col = C.get((l['col'], l['pattern']), (255, 0, 0))
    pts = [(pad + s / R, (S['hi'] - o) / R + 6) for s, o in l['offs']]
    d.line(pts, fill=col, width=3)
im.save(B + '_lines.png'); print(S['leg'], len(lines), collections.Counter((l['col'], l['pattern']) for l in lines))
