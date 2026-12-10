# Pre-selection for image stats: stratified by city, top class and control. Args: junctions.json out.json seed
import json, sys, random, collections
J = json.load(open(sys.argv[1])); rnd = random.Random(int(sys.argv[3]))
N = {'LA': 1800, 'Burbank': 350, 'Pasadena': 350}
def g(j):
    c = j['cls'][0]; c = 'art' if c in ('trunk', 'primary', 'secondary') else 'col' if c == 'tertiary' else 'loc'
    return (j['city'], c, 'sig' if j['signal'] else 'stop' if j['stop'] else 'none')
S = collections.defaultdict(list)
for j in J: S[g(j)].append(j)
out = []
for city, n in N.items():
    ks = sorted(k for k in S if k[0] == city); left = n
    for i, k in enumerate(sorted(ks, key=lambda k: len(S[k]))):
        take = min(len(S[k]), left // (len(ks) - i)); left -= take
        out += rnd.sample(S[k], take)
json.dump(out, open(sys.argv[2], 'w')); print(len(out), collections.Counter(g(j) for j in out))
