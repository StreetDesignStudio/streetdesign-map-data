"""Find public agency GIS layers for every street asset class in the 7 SoCal counties.

Searches ArcGIS Online for feature and map services inside the SoCal box, one query set per
asset class, then reads each hit's layers (name, geometry type, record count, last edit, fields).
Writes candidates.json and ledger.csv (one row per layer). Nothing is published from here:
the ledger is reviewed, and a source is only built after its fields and dates are read.
"""
import csv, json, re, sys, time, urllib.parse, urllib.request, concurrent.futures as cf

SOCAL = (-119.8, 32.5, -114.1, 35.8)
UA = {'User-Agent': 'sds-map-data-discovery/1.0'}
ASSETS = {
    'curb_line': (['curb', 'curbs', 'curb line', 'edge of pavement', 'curb face', 'curb and gutter'], r'curb|edge.?of.?pav|gutter|\beop\b'),
    'sidewalk': (['sidewalk', 'sidewalks', 'sidewalk inventory', 'back of sidewalk', 'pedestrian network'], r'sidewalk|walkway|parkway'),
    'pavement_area': (['pavement area', 'pavement polygons', 'road polygons', 'planimetrics', 'impervious'], r'paveme|planimetr|imperv|road.?(poly|area|edge)'),
    'driveway': (['driveway', 'driveways', 'driveway apron'], r'drivew|apron'),
    'curb_ramp': (['curb ramp', 'curb ramps', 'ADA ramps', 'pedestrian ramps', 'ADA transition plan'], r'ramp|ada'),
    'pavement_marking': (['pavement markings', 'striping', 'crosswalk', 'crosswalks', 'pavement legends', 'traffic markings'], r'marking|strip|crosswalk|legend|stop.?bar|limit.?line'),
    'curb_marking': (['red curb', 'curb paint', 'painted curb', 'curb zones', 'loading zones'], r'red.?curb|curb.?(paint|color|zone|mark)|loading.?zone|painted'),
    'bike_lane': (['bike lanes', 'bikeways', 'bicycle facilities', 'bike network'], r'bik|bicycl'),
    'bus_lane': (['bus lanes', 'bus only lanes', 'transit lanes'], r'bus.?(only|lane)|transit.?lane'),
    'median': (['medians', 'raised median', 'street medians'], r'median'),
    'speed_hump': (['speed humps', 'speed bumps', 'traffic calming', 'speed cushions'], r'hump|bump|calming|cushion'),
    'signal': (['traffic signals', 'signalized intersections', 'traffic signal'], r'signal'),
    'stop_yield': (['stop signs', 'stop sign inventory', 'traffic control signs'], r'stop|yield|control'),
    'sign': (['sign inventory', 'traffic signs', 'street signs', 'signs'], r'sign'),
    'street_light': (['street lights', 'streetlights', 'street lighting'], r'light'),
    'speed_limit': (['speed limits', 'posted speed', 'speed zones'], r'speed'),
    'parking_restriction': (['parking restrictions', 'parking regulations', 'no parking', 'curb regulations'], r'parking|no.?stopping'),
    'parking_meter': (['parking meters', 'metered parking', 'pay stations'], r'meter|pay.?station'),
    'permit_parking': (['permit parking', 'preferential parking', 'parking districts'], r'permit|preferential|parking.?district'),
    'street_sweeping': (['street sweeping', 'sweeping routes', 'sweeping schedule'], r'sweep'),
    'transit': (['bus stops', 'transit stops', 'bus routes', 'transit routes'], r'bus|transit|route|stop'),
    'bus_shelter': (['bus shelters', 'bus benches', 'transit amenities', 'street furniture'], r'shelter|bench|furnitur|amenit'),
    'centerline': (['street centerlines', 'street centerline', 'road centerlines'], r'centerline|street|road'),
    'lane': (['number of lanes', 'lane configuration', 'roadway lanes', 'street width'], r'lane|width'),
    'parcel': (['parcels', 'assessor parcels'], r'parcel'),
    'street_tree': (['street trees', 'tree inventory', 'city trees'], r'tree'),
    'walk_bike_count': (['bicycle counts', 'pedestrian counts', 'bike ped counts', 'active transportation counts'], r'(bik|bicycl|ped).*(count|vol)|count.*(bik|ped)'),
    'turning_count': (['turning movement counts', 'intersection counts', 'TMC counts'], r'turning|tmc|intersection.?count'),
    'traffic_count': (['traffic counts', 'ADT', 'average daily traffic', 'traffic volumes'], r'traffic|adt|volume|count'),
    'speed_survey': (['speed survey', '85th percentile', 'speed study'], r'speed|85'),
}
COUNTY_BOX = {  # rough boxes used only to label a hit; the ledger keeps the real extent
    'Ventura': (-119.48, 33.95, -118.63, 34.90), 'Los Angeles': (-118.95, 33.70, -117.65, 34.82),
    'Orange': (-118.12, 33.38, -117.41, 33.95), 'San Bernardino': (-117.80, 33.87, -114.13, 35.81),
    'Riverside': (-117.68, 33.42, -114.43, 34.08), 'San Diego': (-117.60, 32.53, -116.08, 33.51),
    'Imperial': (-116.11, 32.62, -114.46, 33.43)}

def get(url, tries=2, timeout=25):
    err = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            err = e; time.sleep(1.5 * (i + 1))
    return {'_error': str(err)}

def inside(ext):
    try:
        (x1, y1), (x2, y2) = ext
        return x2 >= SOCAL[0] and x1 <= SOCAL[2] and y2 >= SOCAL[1] and y1 <= SOCAL[3] and (x2 - x1) < 8 and (y2 - y1) < 6
    except Exception:
        return False

def county(ext):
    try:
        (x1, y1), (x2, y2) = ext; cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    except Exception:
        return ''
    if (x2 - x1) > 3: return 'Regional'
    hit = [n for n, (a, b, c, d) in COUNTY_BOX.items() if a <= cx <= c and b <= cy <= d]
    return '/'.join(hit)

def search(asset, q):
    out, start = {}, 1
    bbox = ','.join(map(str, SOCAL))
    while start and start <= 500:
        p = urllib.parse.urlencode({'q': f'"{q}" (type:"Feature Service" OR type:"Map Service")', 'bbox': bbox, 'num': 100, 'start': start, 'f': 'json'})
        d = get('https://www.arcgis.com/sharing/rest/search?' + p)
        for it in d.get('results', []):
            if not inside(it.get('extent')): continue
            out[it['id']] = {'asset': asset, 'query': q, 'id': it['id'], 'title': it.get('title'), 'owner': it.get('owner'), 'url': it.get('url'),
                             'access': it.get('access'), 'license': re.sub(r'<[^>]+>', ' ', it.get('licenseInfo') or '')[:200],
                             'modified': time.strftime('%Y-%m-%d', time.gmtime((it.get('modified') or 0) / 1000)), 'extent': it.get('extent'),
                             'county': county(it.get('extent')), 'views': it.get('numViews'), 'snippet': (it.get('snippet') or '')[:160]}
        start = d.get('nextStart', -1)
        if start == -1: start = None
    return out

def layer_info(c):
    u = (c.get('url') or '').rstrip('/')
    if 'FeatureServer' not in u and 'MapServer' not in u: c['layers'] = []; return
    if re.search(r'/(FeatureServer|MapServer)/\d+$', u):
        ids = [(int(u.rsplit('/', 1)[1]), None)]; u = u.rsplit('/', 1)[0]
    else:
        d = get(u + '?f=json', tries=1)
        ids = [(l['id'], l.get('name')) for l in (d.get('layers') or [])[:25]]
        if d.get('_error'): c['error'] = d['_error']
    rx = re.compile(ASSETS[c['asset']][1], re.I); layers = []
    for lid, name in ids:
        if name and len(ids) > 3 and not rx.search(name): continue
        m = get(f'{u}/{lid}?f=json', tries=1)
        n = get(f'{u}/{lid}/query?where=1%3D1&returnCountOnly=true&f=json', tries=1)
        layers.append({'url': f'{u}/{lid}', 'name': m.get('name') or name, 'geom': (m.get('geometryType') or '').replace('esriGeometry', ''),
                       'count': n.get('count'), 'edited': time.strftime('%Y-%m-%d', time.gmtime(((m.get('editingInfo') or {}).get('lastEditDate') or 0) / 1000)),
                       'fields': [f['name'] for f in (m.get('fields') or [])][:40], 'error': m.get('_error') or n.get('_error')})
        if len(layers) >= 6: break
    c['layers'] = layers

if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else '.'
    jobs = [(a, q) for a, (qs, _) in ASSETS.items() for q in qs]
    hits = {}
    with cf.ThreadPoolExecutor(8) as ex:
        for res in ex.map(lambda j: search(*j), jobs):
            for k, v in res.items(): hits.setdefault((v['asset'], k), v)
    cand = []
    for (a, _), c in hits.items():
        if re.search(ASSETS[a][1], (c['title'] or '') + ' ' + (c['snippet'] or ''), re.I): cand.append(c)
    print('raw hits', len(hits), 'title-matched', len(cand))
    with cf.ThreadPoolExecutor(24) as ex: list(ex.map(layer_info, cand))
    json.dump(cand, open(f'{out}/candidates.json', 'w'), indent=1)
    rows = []
    for c in cand:
        for l in c.get('layers') or [{}]:
            rows.append([c['asset'], c['county'], c['owner'], c['title'], l.get('name'), l.get('geom'), l.get('count'), l.get('edited'), c['modified'],
                         l.get('url') or c.get('url'), c['license'][:80], ' '.join(l.get('fields') or [])[:300], l.get('error') or c.get('error') or ''])
    rows.sort(key=lambda r: (r[0], r[1] or '', -(r[6] or 0)))
    with open(f'{out}/ledger.csv', 'w', newline='') as f:
        w = csv.writer(f); w.writerow(['asset', 'county', 'owner', 'title', 'layer', 'geom', 'count', 'layer_edited', 'item_modified', 'url', 'license', 'fields', 'error']); w.writerows(rows)
    import collections
    print('layers', len(rows)); print(collections.Counter(r[0] for r in rows if r[6]))
