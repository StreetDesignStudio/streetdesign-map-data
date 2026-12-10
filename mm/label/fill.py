# Dash fill (rule D1). Skip lines repeat a fixed pattern, and lanes of one street section share it.
# 1 chains: collinear dashes (angle < 5 deg, lateral < 1 ft). 2 sections: parallel chains within 60 ft laterally.
# 3 the section period is the longest period that keeps every chain in phase (coherence >= 95% of best), dash length = median dash.
# 4 each chain keeps its own phase; slots inside the section's painted extent with no dash are predicted,
#   never across a crosswalk, stop bar or transverse line (the line from the chain's nearest dash to the slot may not cross one).
# 5 p = 0.45 x section slot fill rate + 0.15 x pattern regularity + 0.4 x footprint evidence
#   (faint paint seen 1.0, covered by car or deep shadow 0.5, clean pavement seen 0.1).
# Fills under p 0.3 are dropped. Fills are proposals (inferred=True, p, state hidden|worn|missing), never painted truth.
import numpy as np
from shapely.geometry import Polygon, LineString
RES = 0.25
def contrast(a, c, u, n, L):
    smp = lambda off: np.array([a[int(np.clip(q[1], 0, a.shape[0] - 1)), int(np.clip(q[0], 0, a.shape[1] - 1))].mean()
                                for q in [c + u * s / RES + n * off / RES for s in np.linspace(-L / 2, L / 2, 9)]])
    on, bg = smp(0.0), np.r_[smp(-2.0), smp(2.0)]
    return float(np.median(on) - np.median(bg)), float(np.median(bg))
def fill(props, img):
    a = np.asarray(img, float)
    D = [e for e in props if not e.get('inferred') and (e.get('cls') == 'LD' or (e.get('cls') == 'LL' and e['L'] < 16))]
    if len(D) < 3: return props
    stop = [Polygon(e.get('sam_poly') or e['poly']).buffer(4 / RES) for e in props if e.get('cls') in ('XB', 'XL', 'SB') and len(e.get('sam_poly') or e['poly']) >= 3]
    hard = [Polygon(e.get('sam_poly') or e['poly']).buffer(0) for e in props if e.get('cls') in ('XB', 'XL', 'SB') and len(e.get('sam_poly') or e['poly']) >= 3]
    paint = [Polygon(e.get('sam_poly') or e['poly']).buffer(0.75 / RES) for e in props if e.get('cls') in ('LL', 'LD', 'XB', 'XL', 'SB') and len(e.get('sam_poly') or e['poly']) >= 3]
    ang = np.median([e['ang'] % 180 for e in D]); secs = {}
    for e in D:  # sections by direction
        secs.setdefault((round(((e['ang'] % 180) - ang) / 6), e['L'] >= 4.5), []).append(e)  # short extension dashes and skip dashes apart
    add = []
    for S in secs.values():
        if len(S) < 3: continue
        t = np.radians(np.median([e['ang'] % 180 for e in S])); u = np.array([np.cos(t), np.sin(t)]); n = np.array([-u[1], u[0]])
        o = np.array([np.dot([e['cx'], e['cy']], n) * RES for e in S]); s = np.array([np.dot([e['cx'], e['cy']], u) * RES for e in S])
        ch = []
        for i in np.argsort(o):
            if ch and abs(o[i] - np.mean(o[ch[-1]])) < 1.0: ch[-1].append(i)
            else: ch.append([i])
        multi = [c for c in ch if len(c) >= 2]
        if not multi: continue
        Ld = float(np.median([e['L'] for e in S]))
        def coh(P): return sum(abs(np.mean(np.exp(2j * np.pi * s[c] / P))) * len(c) for c in multi) / sum(len(c) for c in multi)
        Ps = np.arange(max(Ld * 1.5, 4.0), 80.0, 0.1); C = np.array([coh(P) for P in Ps])
        if C.max() < 0.8: continue
        P = float(Ps[np.where(C >= 0.95 * C.max())[0][-1]])  # the longest period that fits (shorter ones are its harmonics)
        P = float(Ps[np.argmax(np.where(np.abs(Ps - P) < 2, C, 0))])
        res = [((x - s[c][0]) / P) - round((x - s[c][0]) / P) for c in ch if len(c) > 1 for x in s[c]]
        reg = float(np.clip(1 - np.std(res) / 0.15, 0, 1)) if res else 0.5
        tot = 0; got = 0; cand = []
        for c in ch:
            if len(c) < 2: continue
            nb = [d for d in ch if d is not c and len(d) >= 2 and abs(np.mean(o[d]) - np.mean(o[c])) < 15]  # adjacent lanes
            lo = min([s[c].min()] + [s[d].min() for d in nb]); hi = max([s[c].max()] + [s[d].max() for d in nb])
            ph = np.median([(x - s[c][0]) % P for x in s[c]]) + s[c][0]
            k0, k1 = int(np.floor((lo - ph) / P)), int(np.ceil((hi - ph) / P))
            for m in range(k0, k1 + 1):
                sc = ph + m * P
                if sc < lo - 1 or sc > hi + 1: continue
                tot += 1
                if np.min(np.abs(s[c] - sc)) < 0.3 * P: got += 1; continue
                j = c[int(np.argmin(np.abs(s[c] - sc)))]; cand.append((sc, float(np.mean(o[c])), (u * s[j] + n * o[j]) / RES))
        rate = got / max(tot, 1)
        for sc, oc, src in cand:
            c = (u * sc + n * oc) / RES
            if any(p.contains(Polygon([c + u * 1, c - u * 1, c + n])) for p in stop): continue
            if any(LineString([src, c]).intersects(p) for p in hard): continue
            if any(p.contains(Polygon([c + u * 1, c - u * 1, c + n * 0.5])) for p in paint): continue  # already painted (a solid line or another dash)  # never across a crosswalk, stop bar or transverse line
            dc, bgv = contrast(a, c, u, n, Ld); cov = bgv < 55 or dc < -25
            ev = 1.0 if dc > 12 else 0.5 if cov else 0.1
            p = round(float(np.clip(0.45 * rate + 0.15 * reg + 0.4 * ev, 0, 1)), 2)
            if p < 0.3: continue
            box = [list(c + u * sx / (2 * RES) + n * sy / (2 * RES)) for sx, sy in ((-Ld, -0.5), (Ld, -0.5), (Ld, 0.5), (-Ld, 0.5))]
            add.append({'k': len(props) + len(add), 'color': S[0]['color'], 'cx': float(c[0]), 'cy': float(c[1]), 'L': round(Ld, 2), 'W': 0.5,
                        'ang': round(float(np.degrees(t)), 1), 'guess': 'dash', 'cls': 'LD', 'inferred': True, 'p': p,
                        'state': 'hidden' if cov else 'worn' if dc > 4 else 'missing', 'poly': box,
                        'rule': f'D1 dash fill: period {P:.1f} ft, dash {Ld:.1f} ft, section {got}/{tot} slots painted'})
    return props + add
