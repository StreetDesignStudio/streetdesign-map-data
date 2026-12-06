"""Find public traffic count and speed datasets for the 7 SoCal counties.

Searches ArcGIS Online (items and Hub), and the Socrata catalog. Writes
candidates.json with every hit: title, owner/domain, url, type, license text,
last modified and extent. Nothing here is published; a person reviews the list
and writes an explicit field map in sources.json before anything is built.
"""
import json, sys, time, urllib.parse, urllib.request

SOCAL = (-119.8, 32.5, -114.1, 35.8)  # Ventura..Imperial, SD..Kern line
QUERIES = ['traffic counts', 'traffic count', 'ADT', 'average daily traffic', 'traffic volumes',
           'traffic volume', 'speed survey', '85th percentile speed', 'speed study', 'AADT']
UA = {'User-Agent': 'sds-map-data-discovery/1.0'}

def get(url, tries=2, timeout=25):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            err = e; time.sleep(2 * (i + 1))
    return {'_error': str(err)}

def inside(ext):
    try:
        (x1, y1), (x2, y2) = ext
        return x2 >= SOCAL[0] and x1 <= SOCAL[2] and y2 >= SOCAL[1] and y1 <= SOCAL[3] and (x2 - x1) < 20
    except Exception:
        return False

def arcgis():
    out = {}
    bbox = ','.join(map(str, SOCAL))
    for q in QUERIES:
        start = 1
        while start and start <= 1000:
            p = urllib.parse.urlencode({'q': f'"{q}" (type:"Feature Service" OR type:"Map Service" OR type:"CSV" OR type:"Microsoft Excel")',
                                        'bbox': bbox, 'num': 100, 'start': start, 'f': 'json'})
            d = get('https://www.arcgis.com/sharing/rest/search?' + p)
            for it in d.get('results', []):
                if not inside(it.get('extent')):
                    continue
                out[it['id']] = {'src': 'arcgis', 'id': it['id'], 'title': it.get('title'), 'owner': it.get('owner'),
                                 'org': it.get('orgId'), 'type': it.get('type'), 'url': it.get('url'),
                                 'access': it.get('access'), 'license': (it.get('licenseInfo') or '')[:300],
                                 'modified': time.strftime('%Y-%m-%d', time.gmtime((it.get('modified') or 0) / 1000)),
                                 'extent': it.get('extent'), 'tags': it.get('tags', [])[:12], 'query': q,
                                 'snippet': (it.get('snippet') or '')[:200]}
            start = d.get('nextStart', -1)
            if start == -1: start = None
    return out

def socrata():
    out = {}
    for q in QUERIES:
        p = urllib.parse.urlencode({'q': q, 'limit': 200, 'search_context': '', 'only': 'dataset,map,file'})
        d = get('https://api.us.socrata.com/api/catalog/v1?' + p)
        for r in d.get('results', []):
            res, md = r.get('resource', {}), r.get('metadata', {})
            dom = md.get('domain', '')
            out[res.get('id') + '@' + dom] = {'src': 'socrata', 'id': res.get('id'), 'title': res.get('name'), 'domain': dom,
                                               'type': res.get('type'), 'url': r.get('permalink'),
                                               'license': md.get('license'), 'modified': (res.get('data_updated_at') or '')[:10],
                                               'query': q, 'snippet': (res.get('description') or '')[:200]}
    return out

def layer_info(c):
    """For feature services, read each layer's fields, count and edit date."""
    u = c.get('url') or ''
    if 'FeatureServer' not in u and 'MapServer' not in u:
        return
    d = get(u.rstrip('/') + '?f=json', tries=1)
    layers = []
    for l in (d.get('layers') or [])[:4]:
        lu = u.rstrip('/') + f"/{l['id']}"
        m = get(lu + '?f=json', tries=1)
        n = get(lu + '/query?where=1%3D1&returnCountOnly=true&f=json', tries=1)
        layers.append({'id': l['id'], 'name': l.get('name'), 'geom': m.get('geometryType'), 'count': n.get('count'),
                       'edited': time.strftime('%Y-%m-%d', time.gmtime(((m.get('editingInfo') or {}).get('lastEditDate') or 0) / 1000)),
                       'fields': [f['name'] for f in (m.get('fields') or [])][:60], 'error': m.get('_error') or n.get('_error')})
    c['layers'] = layers

if __name__ == '__main__':
    a, s = arcgis(), socrata()
    print('arcgis hits in SoCal extent:', len(a), ' socrata hits (all domains):', len(s))
    import re, concurrent.futures as cf
    hot = re.compile(r'traffic|count|adt|volume|speed|aadt', re.I)
    pick = [c for c in a.values() if hot.search((c['title'] or '') + ' ' + ' '.join(c['tags']))][:250]
    with cf.ThreadPoolExecutor(16) as ex:
        list(ex.map(layer_info, pick))
    json.dump({'arcgis': list(a.values()), 'socrata': list(s.values())}, open(sys.argv[1] if len(sys.argv) > 1 else 'candidates.json', 'w'), indent=1)
    for c in sorted(a.values(), key=lambda c: c['owner'] or ''):
        n = sum((l.get('count') or 0) for l in c.get('layers', []))
        print(f"ARCGIS | {c['owner']} | {c['title']} | {c['type']} | mod {c['modified']} | feats {n} | {c['url']}")
    for c in sorted(s.values(), key=lambda c: c['domain']):
        print(f"SOCRATA | {c['domain']} | {c['title']} | {c['type']} | mod {c['modified']} | {c['url']}")
