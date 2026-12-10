# Final stratified sample with geographic splits (2-mile blocks). Args: presel.json imgstats.json out.json seed
import json, sys, random, collections
P = json.load(open(sys.argv[1])); S = {s['id']: s for s in json.load(open(sys.argv[2]))}; rnd = random.Random(int(sys.argv[4]))
Q = {('LA', 'test'): 160, ('LA', 'val'): 60, ('LA', 'train'): 260, ('Burbank', 'heldout'): 60, ('Pasadena', 'heldout'): 60}
def strat(j):
    s = S[j['id']]; c = j['cls'][0]
    return ('art' if c in ('trunk', 'primary', 'secondary') else 'col' if c == 'tertiary' else 'loc',
            'sig' if j['signal'] else 'stop' if j['stop'] else 'none',
            'marked' if set(j['xing']) & {'zebra', 'ladder', 'lines', 'marked', 'ladder:skewed', 'traffic_signals', 'uncontrolled', 'yes', 'crossing'} else 'unk',
            'shade' if s['shadow'] > 0.13 else 'sun', 'conc' if (s['pave'] or 0) > 130 else 'asph', 'skew' if (j['skew'] or 0) > 15 else 'sq')
blocks = sorted({j['block'] for j in P if j['city'] == 'LA'}); rnd.shuffle(blocks)
n = collections.Counter(j['block'] for j in P); tot = sum(n[b] for b in blocks); acc = 0; split = {}
for b in blocks:
    split[b] = 'test' if acc < 0.33 * tot else 'val' if acc < 0.46 * tot else 'train'; acc += n[b]
out = []
for (city, sp), q in Q.items():
    pool = [j for j in P if j['city'] == city and (city != 'LA' or split[j['block']] == sp)]
    G = collections.defaultdict(list)
    for j in pool: G[strat(j)].append(j)
    for g in G.values(): rnd.shuffle(g)
    keys = sorted(G); pick = []
    while len(pick) < q and any(G.values()):
        for k in keys:
            if G[k] and len(pick) < q: pick.append(G[k].pop())
    for j in pick: j.update(split=sp, strat='|'.join(strat(j)), **{k: S[j['id']][k] for k in ('shadow', 'veg', 'white', 'yellow', 'pave')})
    out += pick; print(city, sp, len(pick), 'of', len(pool))
dbl = rnd.sample([j['id'] for j in out], round(0.1 * len(out)))
for j in out: j['double'] = j['id'] in dbl
json.dump(out, open(sys.argv[3], 'w'), indent=0)
for f in range(6): print(f, collections.Counter(j['strat'].split('|')[f] for j in out))
