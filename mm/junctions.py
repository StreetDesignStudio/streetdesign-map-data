# Junction candidates for LA City, Burbank, Pasadena from OSM (ODbL). Output mm/out/junctions_<tag>.json
import json, sys, time, urllib.request, urllib.parse, math, collections
from pyproj import Transformer
TR = Transformer.from_crs(4326, 2229, always_xy=True)
CITIES = {'LA': 'Q65', 'Burbank': 'Q39561', 'Pasadena': 'Q485176'}
CLS = ['trunk', 'primary', 'secondary', 'tertiary', 'unclassified', 'residential']
EP = ['https://overpass-api.de/api/interpreter', 'https://overpass.kumi.systems/api/interpreter']
def op(q):
    for i in range(6):
        try:
            r = urllib.request.urlopen(urllib.request.Request(EP[i % 2], data=urllib.parse.urlencode({'data': q}).encode(), headers={'User-Agent': 'sds-markings/1'}), timeout=600)
            return json.loads(r.read())
        except Exception as e: print('retry', e, flush=True); time.sleep(20)
    raise SystemExit('overpass failed')
out = []
for city, qid in CITIES.items():
    hw = '|'.join(CLS)
    d = op(f'[out:json][timeout:500];area["wikidata"="{qid}"]->.a;(way(area.a)[highway~"^({hw})$"];)->.w;.w out body;node(w.w);out skel qt;'
           f'(node(area.a)[highway~"^(crossing|traffic_signals|stop)$"];);out body;')
    nodes, use, tagged = {}, collections.defaultdict(list), []
    for e in d['elements']:
        if e['type'] == 'node':
            nodes[e['id']] = (e['lon'], e['lat'])
            if 'tags' in e: tagged.append(e)
    for e in d['elements']:
        if e['type'] == 'way':
            for n in e['nodes']: use[n].append((e['tags'].get('name') or e['tags'].get('ref') or f"w{e['id']}", e['tags']['highway'], e['tags'].get('oneway') == 'yes'))
    J = []
    for n, ws in use.items():
        names = {w[0] for w in ws}
        if len(names) >= 2 and n in nodes:
            x, y = TR.transform(*nodes[n])
            cls = sorted({w[1] for w in ws}, key=CLS.index)
            J.append({'n': n, 'x': x, 'y': y, 'lon': nodes[n][0], 'lat': nodes[n][1], 'names': sorted(names), 'cls': cls, 'oneway': any(w[2] for w in ws)})
    # merge junction nodes within 60 ft (divided roads)
    J.sort(key=lambda j: CLS.index(j['cls'][0])); keep = []; grid = {}
    for j in J:
        k = (int(j['x'] // 60), int(j['y'] // 60))
        if any(math.hypot(j['x'] - o['x'], j['y'] - o['y']) < 60 for dx in (-1, 0, 1) for dy in (-1, 0, 1) for o in grid.get((k[0] + dx, k[1] + dy), [])): continue
        grid.setdefault(k, []).append(j); keep.append(j)
    T = [(TR.transform(e['lon'], e['lat']), e['tags']) for e in tagged]
    tg = {}
    for (x, y), t in T: tg.setdefault((int(x // 120), int(y // 120)), []).append((x, y, t))
    for j in keep:
        near = [t for dx in (-1, 0, 1) for dy in (-1, 0, 1) for (x, y, t) in tg.get((int(j['x'] // 120) + dx, int(j['y'] // 120) + dy), []) if math.hypot(x - j['x'], y - j['y']) < 120]
        j['signal'] = any(t.get('highway') == 'traffic_signals' for t in near)
        j['stop'] = any(t.get('highway') == 'stop' for t in near)
        j['xing'] = sorted({t.get('crossing:markings') or t.get('crossing') or 'crossing' for t in near if t.get('highway') == 'crossing'})
        j['city'] = city; j['block'] = f"{city[:3]}_{int(j['x'] // 10560)}_{int(j['y'] // 10560)}"
        j['id'] = f"{city[:3]}{j.pop('n')}"
    print(city, len(J), len(keep), flush=True); out += keep
json.dump(out, open(sys.argv[1], 'w')); print('total', len(out))
