"""Burbank + Pasadena source inventory for every street asset class.

Crawls the service directories of the two cities and the countywide agencies, plus an ArcGIS Online
search limited to each city's box, and reads every layer: name, geometry, record count (total and
inside each city box), last edit date, coordinate system and item license. OpenStreetMap counts per
asset come from Overpass. Writes inventory.csv (one row per layer per asset) and raw.json.
Read-only. A verdict column is left for review; nothing is built from here.
"""
import csv, json, re, sys, time, urllib.parse, urllib.request, concurrent.futures as cf
sys.path.insert(0, __file__.rsplit('/', 1)[0])
from discover_assets import ASSETS, UA

BOX = {'Burbank': (-118.370, 34.142, -118.280, 34.222), 'Pasadena': (-118.198, 34.117, -118.065, 34.252)}
ROOTS = {  # service directories crawled in full (layer names are matched to assets afterwards)
    'City of Pasadena (ArcGIS Online)': 'https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services',
    'City of Pasadena (Lucity)': 'https://lucitymobile.cityofpasadena.net/lucitygis/rest/services',
    'LA County eGIS (public)': 'https://public.gis.lacounty.gov/public/rest/services',
    'LA County Public Works': 'https://dpw.gis.lacounty.gov/dpw/rest/services',
    'LA County ArcGIS Online': 'https://services.arcgis.com/RmCCgQtiZLDCtblq/arcgis/rest/services',
    'LA Metro (ArcGIS Online)': 'https://services1.arcgis.com/JYgTGbqfzEGMxWdK/arcgis/rest/services',
    'Caltrans GIS': 'https://caltrans-gis.dot.ca.gov/arcgis/rest/services',
    'City of Burbank (ArcGIS Online)': 'https://services1.arcgis.com/CijXhfQhHrc77J4u/arcgis/rest/services',
    'City of Burbank (webgis)': 'http://gis.burbankca.gov/webgis/rest/services',
    'City of Burbank (burgis)': 'https://mobilegis.burbankca.gov/burgis/rest/services',
}
STRICT = {  # matched against the layer name only (service name is used only when the service has one layer)
    'curb_line': r'\bcurbs?\b(?!.*(mark|ramp|paint|zone))|edge.?of.?pav|curb.?(face|line)|gutter', 'curb_marking': r'curb.?(mark|paint|zone|color)|red.?curb|loading.?zone',
    'sidewalk': r'sidewalk', 'pavement_area': r'pavement(?!.*(mark|condition|manage))|planimetr|road.?(poly|edge|area)|impervious', 'driveway': r'drivew|apron',
    'curb_ramp': r'curb.?ramp|ada.?ramp|access.?ramp|ped(estrian)?.?ramp', 'pavement_marking': r'pavement.?mark|strip(e|ing)|crosswalk|stop.?bar|limit.?line|legend(?!s?$)',
    'bike_lane': r'bik(e|eway)s?.?(lane|route|path|way|network|facilit|class)|bikeway|bicycle', 'bus_lane': r'bus.?(only|lane)|transit.?lane', 'median': r'\bmedian',
    'speed_hump': r'speed.?(hump|bump|cushion|table)|traffic.?calming|traffic.?circle|roundabout', 'signal': r'traffic.?signal|signal(ized)?.?(intersection|location)|^signals?$',
    'stop_yield': r'stop.?sign|all.?way.?stop|\byield|stop.?control|intersection.?control', 'sign': r'(traffic|street|parking|regulatory|warning).?signs?\b|sign.?(inventory|support|post)|^signs?$',
    'street_light': r'street.?lights?|streetlight|luminaire|light.?pole', 'speed_limit': r'speed.?(limit|zone)|posted.?speed', 'parking_restriction': r'parking.?(restrict|regulat|zone|sign)|no.?parking|no.?stopping|time.?limit',
    'parking_meter': r'meter|pay.?station', 'permit_parking': r'(permit|preferential).?parking|parking.?(permit|district)', 'street_sweeping': r'sweep',
    'transit': r'bus.?(stop|route|line)|transit.?(stop|route|line)|rail.?(line|station)|metro.?(stop|station|line|rail|bus)', 'bus_shelter': r'shelter|bench',
    'centerline': r'center.?line|^streets?$|^roads?$|street.?(segment|network)|cams', 'lane': r'number.?of.?lanes|lane.?(config|count)|street.?width|roadway.?width',
    'parcel': r'^parcels?$|assessor.?parcel|parcel(s)?.?(poly|bound)|^land.?parcels?$', 'street_tree': r'street.?tree|tree.?inventory|^trees?$|row.?tree',
    'walk_bike_count': r'(bik|bicycl|ped).*count|count.*(bik|ped)', 'turning_count': r'turning|\btmc\b', 'traffic_count': r'traffic.?(count|volume)|\ba?adt\b|daily.?traffic',
    'speed_survey': r'speed.?(survey|study)|85th|e&ts|engineering.?and.?traffic', 'collision': r'collision|crash',
    'imagery': r'lariac|ortho|imagery|aerial|oblique', 'lidar': r'lidar|\bdem\b|\bdsm\b|elevation|contour|point.?cloud', 'utility_power': r'power.?pole|utility.?pole|\bpoles?$',
    'row': r'right.?of.?way|\brow\b|street.?easement', 'intersection': r'intersection', 'address': r'address.?point|^addresses$',
}
ORG_SEARCH = ['City of Burbank', 'Burbank Water and Power', 'Burbank', 'Pasadena Water and Power', 'Pasadena', 'LARIAC', 'LA County LiDAR']

def get(url, tries=2, timeout=30):
    err = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return json.load(r)
        except Exception as e:
            err = e; time.sleep(1.5 * (i + 1))
    return {'_error': str(err)[:120]}

def crawl(root, depth=0):
    d = get(root + '?f=json'); out = []
    if d.get('_error'): return [{'_root_error': d['_error'], 'url': root}]
    base = root.split('/rest/services')[0] + '/rest/services'
    for s in d.get('services') or []:
        if s['type'] in ('FeatureServer', 'MapServer', 'ImageServer'):
            out.append({'url': s.get('url') or f"{base}/{s['name']}/{s['type']}", 'service': s['name'], 'stype': s['type']})
    if depth < 2:
        for f in d.get('folders') or []:
            out += crawl(f'{base}/{f}', depth + 1)
    return out

def agol(city, box):
    out = {}
    for q in ORG_SEARCH + [q for qs, _ in ASSETS.values() for q in qs[:2]]:
        start = 1
        while start and start <= 300:
            term = f'{q}' if q in ORG_SEARCH else f'"{q}" {city}'
            p = urllib.parse.urlencode({'q': f'{term} (type:"Feature Service" OR type:"Map Service" OR type:"Image Service")',
                                        'bbox': ','.join(map(str, box)), 'num': 100, 'start': start, 'f': 'json'})
            d = get('https://www.arcgis.com/sharing/rest/search?' + p)
            for it in d.get('results', []):
                ext = it.get('extent') or []
                try: small = (ext[1][0] - ext[0][0]) < 1.5
                except Exception: small = False
                txt = ' '.join(str(it.get(k) or '') for k in ('title', 'owner', 'snippet', 'url', 'tags'))
                if not small and not re.search(r'burbank|pasadena|lariac|l\.?a\.? ?county|los angeles county|metro', txt, re.I): continue
                if it.get('url'):
                    out[it['url'].rstrip('/')] = {'url': it['url'].rstrip('/'), 'service': it.get('title'), 'stype': it.get('type'), 'owner': it.get('owner'),
                                                  'license': re.sub(r'<[^>]+>', ' ', it.get('licenseInfo') or '')[:160], 'access': it.get('access'),
                                                  'item_modified': time.strftime('%Y-%m-%d', time.gmtime((it.get('modified') or 0) / 1000))}
            start = d.get('nextStart', -1)
            if start == -1: start = None
    return out

ALLRX = {a: re.compile(rx, re.I) for a, rx in STRICT.items()}

def assets_of(name):
    return [a for a, rx in ALLRX.items() if rx.search(name or '')]

def read(svc):
    u = svc['url']; rows = []
    if re.search(r'/(FeatureServer|MapServer)/\d+$', u):
        ids = [(int(u.rsplit('/', 1)[1]), None)]; u = u.rsplit('/', 1)[0]
    else:
        d = get(u + '?f=json', tries=1)
        if d.get('_error'):
            return [dict(svc, layer=None, error=d['_error'])]
        if svc.get('stype') in ('ImageServer', 'Image Service'):
            return [dict(svc, layer=d.get('name') or svc['service'], geom='Raster', wkid=(d.get('spatialReference') or {}).get('latestWkid') or (d.get('spatialReference') or {}).get('wkid'),
                         pixel=d.get('pixelSizeX'), assets=assets_of(str(svc['service']).replace('_', ' ')) or ['imagery'], edited=None, count=None)]
        ids = [(l['id'], l.get('name')) for l in (d.get('layers') or [])[:40]]
        svc.setdefault('license', (d.get('copyrightText') or '')[:160])
    for lid, name in ids:
        nm = (name or '') if (name and len(ids) > 1) else f"{svc.get('service') or ''} {name or ''}".replace('_', ' ')
        ast = assets_of(nm.replace('_', ' '))
        if not ast: continue
        m = get(f'{u}/{lid}?f=json', tries=1)
        if m.get('type') == 'Group Layer': continue
        row = dict(svc, url=f'{u}/{lid}', layer=m.get('name') or name, geom=(m.get('geometryType') or '').replace('esriGeometry', ''),
                   wkid=((m.get('extent') or {}).get('spatialReference') or {}).get('latestWkid') or ((m.get('extent') or {}).get('spatialReference') or {}).get('wkid'),
                   edited=time.strftime('%Y-%m-%d', time.gmtime(((m.get('editingInfo') or {}).get('lastEditDate') or 0) / 1000)),
                   fields=' '.join(f['name'] for f in (m.get('fields') or [])[:40]), assets=ast, error=m.get('_error'),
                   license=svc.get('license') or (m.get('copyrightText') or '')[:160])
        n = get(f'{u}/{lid}/query?where=1%3D1&returnCountOnly=true&f=json', tries=1); row['count'] = n.get('count')
        for city, b in BOX.items():
            p = urllib.parse.urlencode({'where': '1=1', 'geometry': ','.join(map(str, b)), 'geometryType': 'esriGeometryEnvelope', 'inSR': 4326,
                                        'spatialRel': 'esriSpatialRelIntersects', 'returnCountOnly': 'true', 'f': 'json'})
            row['n_' + city] = get(f'{u}/{lid}/query?{p}', tries=1).get('count')
        rows.append(row)
    return rows

OSM = {'curb_line': 'nwr["barrier"="kerb"]', 'sidewalk': 'way["footway"="sidewalk"]', 'driveway': 'way["service"="driveway"]', 'curb_ramp': 'node["kerb"="lowered"]',
       'pavement_marking': 'nwr["highway"="crossing"]', 'bike_lane': 'way[~"^cycleway"~"."]', 'bus_lane': 'way[~"^(bus:lanes|lanes:bus|busway)"~"."]',
       'speed_hump': 'node["traffic_calming"]', 'signal': 'node["highway"="traffic_signals"]', 'stop_yield': 'node["highway"~"^(stop|give_way)$"]',
       'sign': 'node["traffic_sign"]', 'street_light': 'node["highway"="street_lamp"]', 'speed_limit': 'way["maxspeed"]["highway"]', 'parking_restriction': 'way[~"^parking:"~"."]',
       'transit': 'node["highway"="bus_stop"]', 'bus_shelter': 'node["highway"="bus_stop"]["shelter"="yes"]', 'centerline': 'way["highway"~"^(motorway|trunk|primary|secondary|tertiary|residential|unclassified)"]',
       'lane': 'way["lanes"]["highway"]', 'street_tree': 'node["natural"="tree"]', 'median': 'way["highway"]["dual_carriageway"="yes"]'}

def osm():
    rows = []
    for city, (w, s, e, n) in BOX.items():
        for a, sel in OSM.items():
            q = f'[out:json][timeout:60];{sel}({s},{w},{n},{e});out count;'
            try:
                req = urllib.request.Request('https://overpass-api.de/api/interpreter', data=urllib.parse.urlencode({'data': q}).encode(), headers=UA)
                d = json.load(urllib.request.urlopen(req, timeout=90)); c = int(d['elements'][0]['tags']['total'])
                err = None
            except Exception as ex:
                c, err = None, str(ex)[:80]
            rows.append({'assets': [a], 'owner': 'OpenStreetMap contributors', 'service': 'OpenStreetMap (Overpass)', 'layer': sel, 'url': 'https://overpass-api.de/api/interpreter',
                         'geom': 'mixed', 'wkid': 4326, 'license': 'ODbL 1.0', 'n_' + city: c, 'error': err, 'edited': time.strftime('%Y-%m-%d')})
            time.sleep(1.2)
    return rows

if __name__ == '__main__':
    out = sys.argv[1] if len(sys.argv) > 1 else '.'
    svcs = {}
    for label, root in ROOTS.items():
        got = crawl(root); print(label, len(got), [g for g in got if g.get('_root_error')][:1])
        for g in got:
            if not g.get('_root_error'): g['owner'] = label; svcs.setdefault(g['url'].rstrip('/'), g)
            else: svcs[root] = {'url': root, 'service': label, 'owner': label, 'stype': 'directory', '_dir_error': g['_root_error']}
    for city, b in BOX.items():
        a = agol(city, b); print('agol', city, len(a))
        for k, v in a.items(): svcs.setdefault(k, v)
    todo = [s for s in svcs.values() if not s.get('_dir_error')]
    print('services to read', len(todo))
    rows = [dict(s, layer=None, error=s['_dir_error'], assets=['(directory)']) for s in svcs.values() if s.get('_dir_error')]
    with cf.ThreadPoolExecutor(24) as ex:
        for r in ex.map(read, todo): rows += r
    rows += osm()
    json.dump(rows, open(f'{out}/raw.json', 'w'))
    cols = ['asset', 'source_owner', 'service', 'layer', 'geom', 'count_total', 'count_burbank_box', 'count_pasadena_box', 'layer_edited', 'item_modified', 'crs_wkid', 'license', 'url', 'fields', 'error', 'verdict']
    with open(f'{out}/inventory.csv', 'w', newline='') as f:
        w = csv.writer(f); w.writerow(cols); n = 0
        for r in sorted(rows, key=lambda r: (str((r.get('assets') or ['~'])[0]), str(r.get('owner')))):
            for a in r.get('assets') or []:
                if not r.get('layer') and not r.get('error'): continue
                w.writerow([a, r.get('owner'), r.get('service'), r.get('layer'), r.get('geom'), r.get('count'), r.get('n_Burbank'), r.get('n_Pasadena'), r.get('edited'), r.get('item_modified'),
                            r.get('wkid'), (r.get('license') or '').strip(), r.get('url'), (r.get('fields') or '')[:300], r.get('error') or '', '']); n += 1
    print('rows', n)
