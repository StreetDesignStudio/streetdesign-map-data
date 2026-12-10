# First-pass classes for proposals (reviewer confirms every one at full resolution).
# XB crosswalk bar, XL crosswalk edge line, SB stop bar, LL lane/centre line, LD dash, NEG not paint or not a marking.
import numpy as np
from rules import rel, heading
RES = 0.25
def classify(props, ways):
    for e in props: e['cls'] = 'NEG'
    for e in props:  # skip-line dashes: narrow segments 4-16 ft long (4-6 in paint reads under 1.1 ft)
        if e['guess'] in ('bar_or_stop', 'line') and e['W'] <= 1.1 and 4 <= e['L'] <= 16: e['guess'] = 'dash'
    bars = [e for e in props if e['guess'] == 'bar_or_stop' and 0.8 <= e.get('sam_W', e['W']) <= 4.2 and e.get('sam', 1) > 0.7]
    for e in bars:  # XB: 3+ parallel bars, pitch 2-9 ft, side by side
        mates = [f for f in bars if f is not e and rel(e, f)[0] < 10 and 1.5 < rel(e, f)[1] < 9.5 and rel(e, f)[2] < max(6, 0.6 * min(e['L'], f['L']))]  # skewed crosswalks stagger bars along their length
        if mates: e['cls'] = 'XB'
    for _ in range(2):  # need a chain of 3
        for e in bars:
            if e['cls'] == 'XB' and sum(f['cls'] == 'XB' and rel(e, f)[0] < 10 and rel(e, f)[1] < 9.5 and rel(e, f)[2] < max(6, 0.6 * min(e['L'], f['L'])) for f in bars if f is not e) == 0: e['cls'] = 'NEG'
    for e in props:
        if e['cls'] != 'NEG' or e['guess'] not in ('line', 'dash', 'bar_or_stop'): continue
        h = heading(e, ways); tr = h is not None and abs((e['ang'] - h + 90) % 180 - 90) > 45
        if e['guess'] == 'bar_or_stop' and not tr and 6 <= e['L'] <= 16 and e['W'] <= 1.8: e['guess'] = 'dash'  # skip-line dash (4-6 in paint blurs to 1.3-1.6 ft)
        if e['guess'] == 'dash':  # dashes come in chains: another dash or line in line with it 2-45 ft away
            if any(f is not e and f['guess'] in ('dash', 'line') and rel(e, f)[0] < 8 and rel(e, f)[1] < 1.0 and 2 < rel(e, f)[2] < 90 for f in props): e['cls'] = 'LD'
        elif e['guess'] == 'line' and not tr: e['cls'] = 'LL'
        elif e['guess'] == 'line' and tr and e['L'] >= 8: e['cls'] = 'XL'
        elif e['guess'] == 'bar_or_stop' and tr and e['L'] >= 8 and e['color'] == 'white': e['cls'] = 'SB'
        elif e['guess'] == 'bar_or_stop' and e['color'] == 'yellow' and e['L'] >= 8 and not tr: e['cls'] = 'LL'
    xl = [e for e in props if e['cls'] == 'XL']  # a transverse line with no parallel partner 6-30 ft away is a stop bar candidate
    for e in xl:
        if not any(f is not e and rel(e, f)[0] < 12 and 6 <= rel(e, f)[1] <= 30 for f in xl): e['cls'] = 'SB'
    return props
