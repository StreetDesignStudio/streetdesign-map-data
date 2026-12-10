# Test-set extension v1b: the random LA test split (sample_v1) held 158 crosswalks against the planned 400+.
# Adds LA junctions from the same frozen test blocks only (no new blocks, no train/val leakage): 100 signals + 20 marked
# unsignalized crossings, round-robin over blocks, seed 12. Args: junctions.json sample_v1.json out.json
import json, sys, random
from collections import defaultdict
J, S = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
tb, ids = {s['block'] for s in S if s['split'] == 'test'}, {s['id'] for s in S}
C = [x for x in J if x['city'] == 'LA' and x['block'] in tb and x['id'] not in ids]
random.seed(12); random.shuffle(C)
def pick(pool, n):
    by = defaultdict(list)
    for x in pool: by[x['block']].append(x)
    out, bs = [], sorted(by)
    while len(out) < n and any(by.values()):
        for b in bs:
            if by[b] and len(out) < n: out.append(by[b].pop())
    return out
E = pick([x for x in C if x['signal']], 100) + pick([x for x in C if not x['signal'] and x['xing']], 20)
for x in E: x.update(split='test', ext='v1b', double=False)
json.dump(E, open(sys.argv[3], 'w')); print(len(E), len({x['block'] for x in E}))
