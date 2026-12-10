# Lane colour rules (CA MUTCD 3A/3B), applied to proposals. Paint fixes position, OSM gives only street direction.
# C1 transverse lines and bars (crosswalks, stop lines) are white; yellow only at school crosswalks (flag).
# C2 a line collinear with a yellow-read line is yellow (one line keeps one colour); its parallel partner within 1.6 ft is yellow (double line).
# C3 yellow sits only between opposing directions: other longitudinal lines across the same section are white.
# C4 a yellow read away from the yellow group of its section is a conflict (curb, leaves, faded white).
import numpy as np
RES = 0.25
def rel(e, f):  # angle difference (deg), lateral and along offsets of f from e (ft)
    t = np.radians(e['ang']); dx, dy = f['cx'] - e['cx'], f['cy'] - e['cy']
    return abs((e['ang'] - f['ang'] + 90) % 180 - 90), abs(-dx * np.sin(t) + dy * np.cos(t)) * RES, abs(dx * np.cos(t) + dy * np.sin(t)) * RES
def heading(e, ways):
    best = None; p = np.array([e['cx'], e['cy']])
    for w in ways or []:
        P = np.array(w['xy'], float)
        for a, b in zip(P[:-1], P[1:]):
            v = b - a; L = np.hypot(*v)
            if L < 1: continue
            q = a + np.clip(np.dot(p - a, v) / L ** 2, 0, 1) * v; d = np.hypot(*(p - q))
            if best is None or d < best[0]: best = (d, np.degrees(np.arctan2(v[1], v[0])))
    return best[1] if best and best[0] * RES < 80 else None
def apply(props, ways):
    lon = []
    for e in props:
        if e['guess'] not in ('line', 'dash', 'bar_or_stop'): continue
        h = heading(e, ways)
        tr = h is not None and abs((e['ang'] - h + 90) % 180 - 90) > 45
        if e['color'] == 'yellow' and e['guess'] == 'bar_or_stop' and any(rel(s, e)[0] < 6 and rel(s, e)[1] < 2.5 and rel(s, e)[2] < s['L'] / 2 + 30 for s in props if s is not e and s['color'] == 'yellow' and s['L'] >= 8 and s['guess'] == 'line'):
            e['expect'] = 'yellow'; e['rule'] = 'C2 part of a yellow line or median'
        elif tr or (e['guess'] == 'bar_or_stop' and h is None): e['expect'] = 'white'; e['rule'] = 'C1 transverse or bar: white (yellow only school)'
        elif e['guess'] == 'bar_or_stop' and e['color'] == 'yellow' and e['L'] >= 8: lon.append(e)  # merged double yellow
        elif e['guess'] == 'bar_or_stop': e['expect'] = 'white'; e['rule'] = 'C1 bar parallel to traffic: crosswalk bar, white'
        else: lon.append(e)
    seeds = [e for e in lon if e['color'] == 'yellow' and e['L'] >= 8]
    for e in lon:
        rs = [(s, rel(s, e)) for s in seeds if s is not e]
        if e in seeds or any(da < 4 and lat < 1.0 and al < (s['L'] + e['L']) / 2 + 40 for s, (da, lat, al) in rs): e['expect'] = 'yellow'; e['rule'] = 'C2 continuous with a yellow line'
        elif any(da < 5 and 0.3 < lat < 1.6 and al < 30 for s, (da, lat, al) in rs): e['expect'] = 'yellow'; e['rule'] = 'C2 double line partner'
        elif any(da < 6 and lat < 60 and al < 60 for s, (da, lat, al) in rs): e['expect'] = 'white'; e['rule'] = 'C3 same section as the yellow group: white'
        else: e['expect'] = 'unknown'; e['rule'] = 'no yellow group in section: colour from paint'
    for e in seeds:  # C4: a yellow seed that has a longer yellow group more than 25 ft lateral in its section is suspect
        if any(s is not e and s['L'] > 2 * e['L'] and rel(s, e)[0] < 6 and 25 < rel(s, e)[1] < 60 and rel(s, e)[2] < 60 for s in seeds):
            e['expect'] = 'white'; e['rule'] = 'C4 yellow away from the section yellow group'
    for e in props:
        if e.get('expect') in ('white', 'yellow'): e['conflict'] = e['expect'] != e['color']
    return props
