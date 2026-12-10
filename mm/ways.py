# OSM carriageways per chip (one Overpass query per city, ODbL). Args: sample.json out.json
import json, sys, time, urllib.request, urllib.parse
from pyproj import Transformer
TF = Transformer.from_crs(4326, 2229, always_xy=True)
HW = 'trunk|primary|secondary|tertiary|unclassified|residential|primary_link|secondary_link|tertiary_link'
QID = {'LA': 'Q65', 'Burbank': 'Q39561', 'Pasadena': 'Q485176'}
def op(q):
    for i in range(8):
        try: return json.loads(urllib.request.urlopen(urllib.request.Request(['https://overpass-api.de/api/interpreter', 'https://overpass.kumi.systems/api/interpreter'][i % 2], data=urllib.parse.urlencode({'data': q}).encode(), headers={'User-Agent': 'sds-markings/1'}), timeout=900).read())
        except Exception as e: print('retry', e, flush=True); time.sleep(30)
S = json.load(open(sys.argv[1])); out = {}
for city, qid in QID.items():
    d = op(f'[out:json][timeout:800];area["wikidata"="{qid}"]->.a;way(area.a)[highway~"^({HW})$"];out geom;')
    W = []
    for e in d['elements']:
        xy = [TF.transform(g['lon'], g['lat']) for g in e.get('geometry', [])]
        if xy: W.append((xy, e['tags'].get('oneway') == 'yes', e['tags'].get('lanes'), e['tags'].get('name')))
    print(city, len(W), flush=True)
    for j in S:
        if j['city'] != city: continue
        x0, y1 = j['x'] - 160, j['y'] + 160; r = []
        for xy, ow, ln, nm in W:
            if any(x0 - 50 < x < x0 + 370 and y1 - 370 < y < y1 + 50 for x, y in xy):
                r.append({'xy': [[(x - x0) / 0.25, (y1 - y) / 0.25] for x, y in xy], 'oneway': ow, 'lanes': ln, 'name': nm})
        out[j['id']] = r
json.dump(out, open(sys.argv[2], 'w')); print('chips', len(out))
