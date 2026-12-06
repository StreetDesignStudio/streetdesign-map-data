"""Batch discovery by city: search ArcGIS Online for each city's count and speed layers.

Usage: discover_cities.py CITIES_TXT OUT_JSON
CITIES_TXT lines are 'City|County'. For each city, searches titles and tags for
traffic count, ADT, volume and speed survey items, keeps hits whose extent is in
SoCal, then reads layer fields, record counts and the newest value of each date
field. A person reviews the output before anything goes in sources.json.
"""
import json, re, sys, time, urllib.parse, urllib.request, concurrent.futures as cf

SOCAL = (-119.8, 32.5, -114.1, 35.8)
UA = {'User-Agent': 'sds-map-data-discovery/1.0'}
HOT = re.compile(r'traffic.?count|count|\badt\b|aadt|volume|speed.?(survey|study|zone|data)|85', re.I)
SKIP = re.compile(r'predict|hump|limit.?finder|bikeway|calming|parcel|zoning', re.I)

def get(url, timeout=20):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            return json.load(r)
    except Exception as e:
        return {'_error': str(e)[:120]}

def inside(ext):
    try:
        (x1, y1), (x2, y2) = ext
        return x2 >= SOCAL[0] and x1 <= SOCAL[2] and y2 >= SOCAL[1] and y1 <= SOCAL[3] and (x2 - x1) < 6
    except Exception:
        return False

def search(city):
    out = {}
    for q in [f'"{city}" traffic counts', f'"{city}" ADT', f'"{city}" traffic volume', f'"{city}" speed survey']:
        p = urllib.parse.urlencode({'q': q + ' (type:"Feature Service" OR type:"Map Service")', 'num': 50, 'f': 'json'})
        for it in get('https://www.arcgis.com/sharing/rest/search?' + p).get('results', []):
            t = (it.get('title') or '') + ' ' + ' '.join(it.get('tags') or [])
            if inside(it.get('extent')) and HOT.search(t) and not SKIP.search(t):
                out[it['id']] = {'id': it['id'], 'title': it.get('title'), 'owner': it.get('owner'),
                                 'url': it.get('url'), 'access': it.get('access'),
                                 'license': re.sub('<[^>]+>', '', it.get('licenseInfo') or '')[:200],
                                 'modified': time.strftime('%Y-%m-%d', time.gmtime((it.get('modified') or 0) / 1000))}
    return city, out

def layers(c):
    u = (c.get('url') or '').rstrip('/')
    if not re.search(r'(Feature|Map)Server(/\d+)?$', u):
        return
    base = re.sub(r'/\d+$', '', u)
    ids = [int(u.rsplit('/', 1)[1])] if re.search(r'/\d+$', u) else [l['id'] for l in (get(base + '?f=json').get('layers') or [])[:6]]
    c['layers'] = []
    for i in ids:
        lu = f'{base}/{i}'
        m = get(lu + '?f=json')
        n = get(lu + '/query?where=1%3D1&returnCountOnly=true&f=json').get('count')
        dates = [f['name'] for f in (m.get('fields') or []) if f.get('type') == 'esriFieldTypeDate']
        newest = {}
        for d in dates[:3]:
            s = get(lu + '/query?' + urllib.parse.urlencode({'where': '1=1', 'f': 'json', 'outStatistics': json.dumps(
                [{'statisticType': 'max', 'onStatisticField': d, 'outStatisticFieldName': 'mx'}])}))
            v = ((s.get('features') or [{}])[0].get('attributes') or {}).get('mx')
            if isinstance(v, (int, float)):
                newest[d] = time.strftime('%Y-%m-%d', time.gmtime(v / 1000))
        c['layers'].append({'id': i, 'name': m.get('name'), 'geom': m.get('geometryType'), 'count': n, 'newest': newest,
                            'fields': [f['name'] for f in (m.get('fields') or [])][:50], 'error': m.get('_error')})

if __name__ == '__main__':
    cities = [l.split('|') for l in open(sys.argv[1]).read().split('\n') if '|' in l]
    found = {}
    with cf.ThreadPoolExecutor(8) as ex:
        for city, hits in ex.map(lambda ck: search(ck[0]), cities):
            for k, v in hits.items():
                found.setdefault(k, v).setdefault('cities', []).append(city)
    with cf.ThreadPoolExecutor(16) as ex:
        list(ex.map(layers, found.values()))
    json.dump(list(found.values()), open(sys.argv[2], 'w'), indent=1)
    print('cities searched', len(cities), 'items', len(found))
    for c in sorted(found.values(), key=lambda c: c['owner'] or ''):
        for l in c.get('layers') or [{}]:
            print(f"HIT | {','.join(c['cities'][:3])} | {c['owner']} | {c['title']} | L{l.get('id')} {l.get('name')} | n={l.get('count')} | newest={l.get('newest')} | {c['url']}")
            print(f"    fields: {','.join((l.get('fields') or [])[:40])}")
