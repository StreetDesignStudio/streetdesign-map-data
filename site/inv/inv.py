"""Inventory of free high-resolution ortho imagery for LA, Burbank, Pasadena: services, years, resolution, copyright/license text."""
import json, urllib.request, urllib.parse, sys
def get(u, t=30):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=t) as r: return json.loads(r.read())
    except Exception as e: return {'_error': str(e)[:200]}
out = {'roots': {}, 'services': [], 'agol': {}}
for root in ['https://image.gis.lacounty.gov/image/rest/services', 'https://cache.gis.lacounty.gov/cache/rest/services',
             'https://public.gis.lacounty.gov/public/rest/services', 'https://gis.cityofpasadena.net/arcgis/rest/services',
             'https://maps.burbankca.gov/arcgis/rest/services', 'https://gis.burbankca.gov/arcgis/rest/services', 'https://gis.burbankca.gov/server/rest/services', 'https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services']:
    j = get(root + '?f=json'); out['roots'][root] = {k: j.get(k) for k in ('folders', 'services', '_error')}
    todo = [(root, s) for s in j.get('services', [])] + [(root + '/' + f, None) for f in j.get('folders', [])]
    for base, s in list(todo):
        if s is None:
            jj = get(base + '?f=json'); todo += [(base.rsplit('/', 1)[0] if False else root, x) for x in jj.get('services', [])]
    seen = set()
    for base, s in todo:
        if not s or s['type'] not in ('ImageServer', 'MapServer'): continue
        name = s['name']
        out.setdefault('all_names', []).append(root + ' ' + name + ' ' + s['type'])
        if not any(k in name.lower() for k in ('aerial', 'ortho', 'lariac', 'image', 'imagery', 'photo', 'rgb', 'pictometry', 'eagle')): continue
        u = f"{root}/{name}/{s['type']}"
        if u in seen: continue
        seen.add(u); m = get(u + '?f=json')
        out['services'].append({'url': u, 'name': name, 'type': s['type'], 'pixelSizeX': m.get('pixelSizeX'), 'tileInfo_lods': len((m.get('tileInfo') or {}).get('lods', [])),
                                'copyright': m.get('copyrightText'), 'description': (m.get('description') or m.get('serviceDescription') or '')[:400],
                                'extent': m.get('extent') or m.get('fullExtent'), 'error': m.get('_error'), 'documentInfo': m.get('documentInfo'), 'lods_res': [l.get('resolution') for l in (m.get('tileInfo') or {}).get('lods', [])][-3:], 'spatialReference': (m.get('spatialReference') or {}).get('latestWkid')})
for q in ['orthoimagery Pasadena', 'aerial imagery Pasadena', 'orthoimagery Burbank', 'aerial imagery Burbank', 'LARIAC imagery']:
    j = get('https://www.arcgis.com/sharing/rest/search?' + urllib.parse.urlencode({'q': q, 'f': 'json', 'num': 20}))
    out['agol'][q] = [{'title': r.get('title'), 'type': r.get('type'), 'url': r.get('url'), 'owner': r.get('owner'), 'access': r.get('access'),
                       'licenseInfo': (r.get('licenseInfo') or '')[:300], 'modified': r.get('modified')} for r in j.get('results', [])]
json.dump(out, open(sys.argv[1], 'w'), indent=1)
print(len(out['services']), 'services')
