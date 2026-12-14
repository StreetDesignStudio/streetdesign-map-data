#!/usr/bin/env python3
"""Build SoCal asset layers (one layer per asset, every agency in one schema).

    python3 build_layers.py OUT_DIR [layer_id ...]

Reads pipeline/assets/layer_sources.json. For every layer it downloads each agency
source (ArcGIS REST), keeps the agency's own attributes, adds city, county, agency,
source name, source URL, source id, source date and license to every record, drops
records outside the seven SoCal counties, and writes OUT_DIR/<id>.geojsonl plus
OUT_DIR/<id>.json (counts by source, city and county, sources left out and why).
Overlapping control observations go to OUT_DIR/review/<id>.controls.jsonl.gz,
separate from production tiles, with source references and candidate distances.

Rules: nothing is invented. An inventory is kept when the agency's last edit is
2021-01-01 or later; where no edit date is published the download date is shown and
flagged. OpenStreetMap and Census TIGER are fill only, used where no agency record
exists, and are labeled as such on every record.

Runs on a GitHub runner (agency servers are not reachable from the cloud workspace).
Needs: pyshp, shapely. OSM fill needs osmium-tool and a Geofabrik extract (OSM_PBF).
"""
import json, os, re, sys, time, io, zipfile, datetime, subprocess, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
if __package__:
    from .dedupe_layers import Near, Review
else:
    from dedupe_layers import Near, Review

HERE = os.path.dirname(os.path.abspath(__file__))
UA = {'User-Agent': 'socal-asset-layers/1.0 (public data inventory)'}
SINCE = '2021-01-01'
TODAY = datetime.date.today().isoformat()
COUNTIES = {'025': 'Imperial', '037': 'Los Angeles', '059': 'Orange', '065': 'Riverside',
            '071': 'San Bernardino', '073': 'San Diego', '111': 'Ventura'}
SOCAL_BOX = (-121.0, 32.4, -114.0, 35.9)
SYSTEM = re.compile(r'^(shape|shape[._]|objectid|fid$|globalid|created_?(user|date)|last_?edited|creationdate|creator$|editdate|editor$|se_anno|st_area|st_length|x_coord|y_coord|latitude|longitude|lat$|long$)', re.I)


def http(url, data=None, tries=4, timeout=120):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data else None, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa
            last = e
            time.sleep(2 + 4 * i)
    raise last


def jget(url, data=None, **kw):
    d = json.loads(http(url, data, **kw))
    if isinstance(d, dict) and d.get('error'):
        raise RuntimeError(str(d['error'])[:200])
    return d


# ---------- places ----------
class Places:
    def __init__(self, tiger_dir):
        import shapefile
        from shapely.geometry import shape
        from shapely.strtree import STRtree
        from shapely.prepared import prep
        os.makedirs(tiger_dir, exist_ok=True)
        self.c_geoms, self.c_names, self.p_geoms, self.p_names = [], [], [], []
        for name, url in (('county', 'https://www2.census.gov/geo/tiger/TIGER2025/COUNTY/tl_2025_us_county.zip'),
                          ('place', 'https://www2.census.gov/geo/tiger/TIGER2025/PLACE/tl_2025_06_place.zip')):
            p = os.path.join(tiger_dir, os.path.basename(url))
            if not os.path.exists(p):
                open(p, 'wb').write(http(url, timeout=600))
            z = zipfile.ZipFile(p)
            base = [n for n in z.namelist() if n.endswith('.shp')][0][:-4]
            sf = shapefile.Reader(shp=io.BytesIO(z.read(base + '.shp')), dbf=io.BytesIO(z.read(base + '.dbf')), shx=io.BytesIO(z.read(base + '.shx')))
            for sr in sf.iterShapeRecords():
                rec = sr.record.as_dict()
                if name == 'county':
                    if rec['STATEFP'] == '06' and rec['COUNTYFP'] in COUNTIES:
                        self.c_geoms.append(shape(sr.shape.__geo_interface__)); self.c_names.append(COUNTIES[rec['COUNTYFP']])
                else:
                    g = shape(sr.shape.__geo_interface__)
                    b = g.bounds
                    if b[2] < SOCAL_BOX[0] or b[0] > SOCAL_BOX[2] or b[3] < SOCAL_BOX[1] or b[1] > SOCAL_BOX[3]:
                        continue
                    # incorporated cities only (CLASSFP C1..C9); CDPs are reported as unincorporated
                    if str(rec.get('CLASSFP', '')).startswith('C'):
                        self.p_geoms.append(g); self.p_names.append(rec['NAME'])
        self.ct = STRtree(self.c_geoms); self.pt = STRtree(self.p_geoms)
        self.cprep = [prep(g) for g in self.c_geoms]; self.pprep = [prep(g) for g in self.p_geoms]

    def locate(self, x, y):
        from shapely.geometry import Point
        pt = Point(x, y)
        county = city = ''
        for i in self.ct.query(pt):
            if self.cprep[i].contains(pt):
                county = self.c_names[i]; break
        if county:
            for i in self.pt.query(pt):
                if self.pprep[i].contains(pt):
                    city = self.p_names[i]; break
        return county, city


def rep_point(geom):
    """A representative coordinate of a GeoJSON geometry (middle vertex)."""
    c = geom.get('coordinates')
    t = geom.get('type')
    try:
        if t == 'Point': return c[0], c[1]
        if t == 'MultiPoint': return c[0][0], c[0][1]
        if t == 'LineString': m = c[len(c) // 2]; return m[0], m[1]
        if t == 'MultiLineString': l = max(c, key=len); m = l[len(l) // 2]; return m[0], m[1]
        if t == 'Polygon': r = c[0]
        elif t == 'MultiPolygon': r = max((p[0] for p in c), key=len)
        else: return None
        xs = [p[0] for p in r]; ys = [p[1] for p in r]
        return sum(xs) / len(xs), sum(ys) / len(ys)
    except Exception:
        return None


def rnd(c):
    if isinstance(c, (int, float)): return round(c, 6)
    if c and isinstance(c[0], (int, float)): return [round(c[0], 6), round(c[1], 6)]
    return [rnd(x) for x in c]


# ---------- ArcGIS ----------
def esri_to_geojson(g):
    if not g: return None
    if 'x' in g: return {'type': 'Point', 'coordinates': [g['x'], g['y']]}
    if 'points' in g: return {'type': 'MultiPoint', 'coordinates': g['points']}
    if 'paths' in g:
        return {'type': 'LineString', 'coordinates': g['paths'][0]} if len(g['paths']) == 1 else {'type': 'MultiLineString', 'coordinates': g['paths']}
    if 'rings' in g:
        def area(r): return sum((r[i][0] * r[i + 1][1] - r[i + 1][0] * r[i][1]) for i in range(len(r) - 1))
        polys = []
        for r in g['rings']:
            if area(r) <= 0 or not polys: polys.append([r])   # clockwise = outer ring in Esri JSON
            else: polys[-1].append(r)
        return {'type': 'Polygon', 'coordinates': polys[0]} if len(polys) == 1 else {'type': 'MultiPolygon', 'coordinates': polys}
    return None


_ORG = {}
def org_name(url):
    m = re.search(r'services\d*\.arcgis\.com/([A-Za-z0-9]+)/', url)
    if not m: return ''
    k = m.group(1)
    if k not in _ORG:
        try: _ORG[k] = (jget('https://www.arcgis.com/sharing/rest/portals/%s?f=json' % k).get('name') or '').strip()
        except Exception: _ORG[k] = ''
    return _ORG[k]


def arcgis_layers(url):
    """A layer URL returns itself; a service URL returns every feature layer in it."""
    if re.search(r'/\d+$', url): return [url]
    d = jget(url + '?f=json')
    return ['%s/%s' % (url, l['id']) for l in d.get('layers', []) if not l.get('subLayerIds')]


def arcgis_fetch(url, where='1=1', bbox=None, chunk=None, out_fields='*'):
    info = jget(url + '?f=json')
    oid = info.get('objectIdField') or next((f['name'] for f in info.get('fields', []) if f.get('type') == 'esriFieldTypeOID'), 'OBJECTID')
    q = {'where': where, 'returnIdsOnly': 'true', 'f': 'json'}
    if bbox:
        q.update(geometry=','.join(map(str, bbox)), geometryType='esriGeometryEnvelope', inSR=4326, spatialRel='esriSpatialRelIntersects')
    ids = sorted(jget(url + '/query', q, timeout=300).get('objectIds') or [])
    poly = 'Polygon' in (info.get('geometryType') or '')
    n = chunk or (150 if poly else 500)
    n = min(n, info.get('maxRecordCount') or n)
    chunks = [ids[i:i + n] for i in range(0, len(ids), n)]
    domains = {f['name']: {str(c['code']): c['name'] for c in f['domain']['codedValues']} for f in info.get('fields', [])
               if (f.get('domain') or {}).get('codedValues')}
    dates = {f['name'] for f in info.get('fields', []) if f.get('type') == 'esriFieldTypeDate'}

    def one(c):
        d = jget(url + '/query', {'objectIds': ','.join(map(str, c)), 'outFields': out_fields, 'outSR': 4326, 'f': 'json', 'returnGeometry': 'true'}, timeout=300)
        out = []
        for f in d.get('features', []):
            g = esri_to_geojson(f.get('geometry'))
            if not g: continue
            a = f.get('attributes') or {}
            for k in list(a):
                v = a[k]
                if v is None: continue
                if k in domains and str(v) in domains[k]: a[k] = domains[k][str(v)]
                elif k in dates and isinstance(v, (int, float)):
                    try: a[k] = datetime.datetime.fromtimestamp(v / 1000, datetime.timezone.utc).date().isoformat()
                    except Exception: pass
            out.append((a.get(oid), a, g))
        return out
    feats = []
    with ThreadPoolExecutor(6) as ex:
        for part in ex.map(one, chunks): feats.extend(part)
    # the agency's last update of the layer: the later of its data edit and its layer edit
    ei = info.get('editingInfo') or {}
    edit = max([v for v in (ei.get('dataLastEditDate'), ei.get('lastEditDate')) if v] or [0])
    edited = datetime.datetime.fromtimestamp(edit / 1000, datetime.timezone.utc).date().isoformat() if edit else ''
    return info, feats, edited, len(ids)


def clean_props(a, keep=None, drop=None):
    out = {}
    for k, v in a.items():
        if v is None or v == '' or SYSTEM.search(k): continue
        if keep and not re.search(keep, k, re.I): continue
        if drop and re.search(drop, k, re.I): continue
        if isinstance(v, str):
            v = v.strip()
            if not v or v.lower() in ('null', '<null>', 'n/a'): continue
            v = v[:140]
        elif isinstance(v, float): v = round(v, 3)
        out[k.lower()] = v
    return out


def pick(a, patterns):
    """First non-empty attribute whose name matches one of the patterns, in priority order."""
    for p in patterns:
        for k, v in a.items():
            if v not in (None, '') and re.fullmatch(p, k, re.I):
                return str(v).strip()
    return ''


# ---------- normalized road class (centerlines) ----------
ROAD_CLASS = [  # first match wins; tested against the agency's own class text, lower case
    ('ramp', r'ramp'),
    ('other', r'railroad|planned|paper|pedestrian|walkway|bikeway|bicycle|unpaved|trail|4wd|recreation|transitway|unknown|ps[eu]+do'),
    ('freeway', r'freeway|^primary road$'),
    ('alley', r'alley'),
    ('private', r'private|driveway|military'),
    ('major', r'arterial|primary|secondary|major|highway'),
    ('minor', r'minor|local|collector|service|access|mountain'),
]

def road_class(c):
    """freeway, ramp, major, minor, alley, private or other, from the class the source publishes; '' where it publishes none."""
    c = (c or '').strip().lower()
    if not c: return ''
    return next((k for k, pat in ROAD_CLASS if re.search(pat, c)), 'other')


# ---------- TIGER fill (centerlines) ----------
MTFCC = {'S1100': 'Primary road', 'S1200': 'Secondary road', 'S1400': 'Local street', 'S1500': 'Vehicular trail',
         'S1630': 'Ramp', 'S1640': 'Service drive', 'S1730': 'Alley', 'S1740': 'Private road', 'S1780': 'Parking lot road'}

def tiger_roads(fips, tiger_dir):
    import shapefile
    url = 'https://www2.census.gov/geo/tiger/TIGER2025/ROADS/tl_2025_06%s_roads.zip' % fips
    p = os.path.join(tiger_dir, os.path.basename(url))
    if not os.path.exists(p): open(p, 'wb').write(http(url, timeout=600))
    z = zipfile.ZipFile(p); base = [n for n in z.namelist() if n.endswith('.shp')][0][:-4]
    sf = shapefile.Reader(shp=io.BytesIO(z.read(base + '.shp')), dbf=io.BytesIO(z.read(base + '.dbf')), shx=io.BytesIO(z.read(base + '.shx')))
    for sr in sf.iterShapeRecords():
        r = sr.record.as_dict()
        if r['MTFCC'] not in MTFCC or r['MTFCC'] in ('S1500', 'S1780'): continue
        yield r['LINEARID'], {'name': (r.get('FULLNAME') or '').strip(), 'class': MTFCC[r['MTFCC']]}, sr.shape.__geo_interface__


# ---------- OSM fill (intersection control) ----------
def osm_control(pbf, work):
    """Signals, stops, yields and roundabouts from an OSM extract, as (osm_id, props, geometry)."""
    flt = os.path.join(work, 'ctl.osm.pbf'); seq = os.path.join(work, 'ctl.geojsonseq')
    subprocess.run(['osmium', 'tags-filter', '-O', '-o', flt, pbf,
                    'n/highway=traffic_signals,stop,give_way,mini_roundabout', 'w/junction=roundabout,circular'], check=True)
    subprocess.run(['osmium', 'export', '-O', '-f', 'geojsonseq', '-a', 'type,id,timestamp', '-o', seq, flt], check=True)
    rings = []
    for line in open(seq, encoding='utf-8'):
        line = line.strip('\x1e\n ')
        if not line: continue
        f = json.loads(line); p = f['properties']; g = f['geometry']
        ts = p.get('@timestamp')
        date = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).date().isoformat() if isinstance(ts, (int, float)) else str(ts or '')[:10]
        if g['type'] == 'Point':
            h = p.get('highway')
            if h == 'traffic_signals':
                ts = p.get('traffic_signals', '')
                c = 'Pedestrian signal' if (ts == 'pedestrian_crossing' or p.get('crossing') == 'traffic_signals' and ts == 'crossing') else \
                    'Flashing or emergency signal' if ts in ('blinker', 'emergency', 'blink_mode', 'ramp_meter') else 'Signal'
            elif h == 'stop':
                c = 'All-way stop' if p.get('stop') == 'all' else 'Two-way stop' if p.get('stop') == 'minor' else 'Stop'
            elif h == 'give_way': c = 'Yield'
            elif h == 'mini_roundabout': c = 'Mini roundabout'
            else: continue
            yield 'node/%s' % p.get('@id'), {'control': c, 'direction': p.get('direction', ''), 'date': date}, g
        elif p.get('junction') in ('roundabout', 'circular'):
            c = g['coordinates'] if g['type'] == 'LineString' else (g['coordinates'][0] if g['type'] == 'Polygon' else g['coordinates'][0][0] if g['type'] == 'MultiPolygon' else g['coordinates'][0])
            xs = [q[0] for q in c]; ys = [q[1] for q in c]
            rings.append((sum(xs) / len(xs), sum(ys) / len(ys), p.get('@id'), date, c[0] == c[-1]))
    # An open way can be a fragment of a ring. Never publish its midpoint as
    # another roundabout. Keep the source observation for review below.
    for x, y, wid, date, closed in sorted(rings, key=lambda r: (not r[4], str(r[2]))):
        props = {'control': 'Roundabout', 'date': date, 'closed_way': closed,
                 'geometry_basis': 'inferred mean of OSM way vertices'}
        yield 'way/%s' % wid, props, {'type': 'Point', 'coordinates': [x, y]}


# Public control references only. Never forward arbitrary service fields,
# review comments, contact details or project photo metadata into the queue.
CONTROL_FIELDS = {
    'agency', 'source_url', 'source_id', 'source_type', 'source_name',
    'source_date', 'source_date_basis', 'county', 'city', 'year', 'license',
    'control', 'direction', 'face', 'sign_type', 'street', 'xstreet', 'st1',
    'st2', 'st3', 'closed_way', 'geometry_basis', 'status',
}


def reference(props):
    return (props['source_url'], props['source_id'], props['control'])


# ---------- build ----------
def build(layer, out, places, tiger_dir):
    lid = layer['id']
    path = os.path.join(out, lid + '.geojsonl')
    summ = {'id': lid, 'title': layer['title'], 'built': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 'count': 0,
            'sources': [], 'left_out': list(layer.get('left_out', [])), 'by_county': Counter(), 'by_city': Counter(), 'by_control': Counter(), 'by_road_class': Counter(), 'outside_region': 0}
    # These are search radii only. A nearby crossing may be on another
    # approach or have a different control. Keep every competing observation
    # out of production tiles until a reviewer resolves the association.
    near_sig = Near(45); near_sign = Near(20); near_ring = Near(35)
    review = Review(out, lid, 'controls')
    reasons = Counter()
    covered_counties = set()
    w = open(path, 'w', encoding='utf-8')

    def emit(props, geom, src, *, reason=None, matches=()):
        pt = rep_point(geom)
        if not pt: return False
        county, city = places.locate(pt[0], pt[1])
        if not county:
            summ['outside_region'] += 1; return False
        props.update(county=county, city=city or 'Unincorporated ' + county + ' County')
        props['year'] = int(TODAY[:4])     # inventory as read on the build date; the map's year filter needs it
        if layer.get('asset_type'): props['asset_type'] = layer['asset_type']
        if lid == 'socal_centerlines':
            rc = road_class(props.get('class'))
            if rc: props['road_class'] = rc
            summ['by_road_class'][rc or 'not published'] += 1
        props.update(src)
        if reason:
            candidates = [
                dict(source_url=url, source_id=oid, control=control, distance_m=round(distance, 3))
                for distance, (url, oid, control) in sorted(matches)
            ]
            feature = {'type': 'Feature', 'geometry': geom,
                       'properties': {k: v for k, v in props.items() if k in CONTROL_FIELDS}}
            review.write({'reason': reason, 'observation': feature, 'candidates': candidates})
            reasons[reason] += 1
            return True
        w.write(json.dumps({'type': 'Feature', 'properties': props, 'geometry': {'type': geom['type'], 'coordinates': rnd(geom['coordinates'])}}, separators=(',', ':')) + '\n')
        summ['count'] += 1; summ['by_county'][county] += 1; summ['by_city'][props['city']] += 1
        if 'control' in props: summ['by_control'][props['control']] += 1
        return True

    for s in layer['sources']:
        kind = s.get('type', 'arcgis')
        if kind == 'arcgis':
            try: urls = arcgis_layers(s['url'])
            except Exception as e:
                summ['left_out'].append({'url': s['url'], 'reason': 'not reachable: %s' % str(e)[:120]}); print('  FAIL', s['url'], e, flush=True); continue
            for url in urls:
                t0 = time.time()
                try:
                    name = jget(url + '?f=json').get('name') or ''
                    if s.get('layer_match') and not re.search(s['layer_match'], name, re.I): continue
                    info, feats, edited, total = arcgis_fetch(url, s.get('where', '1=1'), s.get('bbox'), s.get('chunk'))
                except Exception as e:
                    summ['left_out'].append({'url': url, 'reason': 'not reachable: %s' % str(e)[:120]}); print('  FAIL', url, e, flush=True); continue
                if edited and edited < SINCE and not s.get('keep_old'):
                    summ['left_out'].append({'url': url, 'layer': name, 'records': total, 'reason': 'agency last edit %s is before %s' % (edited, SINCE)})
                    print('  OLD ', name, edited, total, flush=True); continue
                agency = s.get('agency') or org_name(url) or urllib.parse.urlparse(url).netloc
                lic = (s.get('license') or re.sub(r'\s+', ' ', info.get('copyrightText') or '').strip() or 'Public agency web service; no license text published')[:160]
                src = {'agency': agency, 'source_name': name, 'source_url': url, 'source_date': edited or TODAY,
                       'source_date_basis': 'agency last edit' if edited else 'download date (agency publishes no edit date)', 'license': lic, 'source_type': 'agency'}
                kept = 0; pending = []; held = 0
                for oid, a, g in feats:
                    if layer.get('pick'):
                        p = {k: pick(a, pats) for k, pats in layer['pick'].items()}
                        p = {k: v for k, v in p.items() if v}
                    else:
                        p = clean_props(a, s.get('keep') or layer.get('keep'), s.get('drop') or layer.get('drop'))
                    for k, v in (s.get('set') or {}).items(): p[k] = v
                    if s.get('name_parts'):     # street name published in pieces (prefix, name, suffix)
                        nm = ' '.join(pick(a, [f]) for f in s['name_parts']).split()
                        if nm: p['name'] = ' '.join(nm)
                    if s.get('rot_from'):       # symbol rotation in degrees, only where the agency publishes it
                        try: p['rot'] = round(float(pick(a, [s['rot_from']])) % 360, 1)
                        except (TypeError, ValueError): pass
                    if s.get('control_from'):
                        v = pick(a, [s['control_from']])
                        c = next((lab for pat, lab in s['control_map'] if re.search(pat, v, re.I)), None)
                        if not c: continue
                        p['control'] = c
                    p['source_id'] = str(oid)
                    if lid == 'socal_intersection_control' and 'control' in p:
                        x, y = rep_point(g)
                        idx = near_sig if 'ignal' in p['control'] else near_sign
                        matches = list(idx.matches(x, y))
                        if matches:
                            held += emit(p, g, src, reason='near_higher_priority_agency', matches=matches)
                            continue
                    if emit(p, g, src):
                        kept += 1
                        if lid == 'socal_intersection_control' and 'control' in p:
                            pending.append((idx, x, y, reference(p)))
                # Never let out-of-region or held rows block a later source.
                for idx, x, y, ref in pending: idx.add(x, y, ref)
                if total and not kept and not held:
                    g0 = feats[0][2] if feats else None
                    summ['left_out'].append({'url': url, 'layer': name, 'records': total, 'reason': 'no record could be placed inside the region (%d returned with geometry)' % len(feats)})
                    print('  NONE', name, 'features', len(feats), 'first geometry', json.dumps(g0)[:160], flush=True)
                    continue
                summ['sources'].append({'agency': agency, 'layer': name, 'url': url, 'edited': edited or 'not published', 'records_at_source': total, 'kept': kept,
                                        **({'held_for_control_review': held} if held else {})})
                for c in s.get('covers', []): covered_counties.add(c)
                print('  ok  %-40s %-30s %7d of %7d  %s  %.0fs' % (agency[:40], name[:30], kept, total, edited or '-', time.time() - t0), flush=True)
        elif kind == 'tiger_fill':
            for fips, cname in COUNTIES.items():
                if cname in covered_counties: continue
                src = {'agency': 'U.S. Census Bureau', 'source_name': 'TIGER/Line 2025 roads (fill where no agency centerline was read)',
                       'source_url': 'https://www2.census.gov/geo/tiger/TIGER2025/ROADS/tl_2025_06%s_roads.zip' % fips,
                       'source_date': '2025-01-01', 'source_date_basis': 'TIGER/Line vintage', 'license': 'Public domain (U.S. Census Bureau)', 'source_type': 'fill'}
                kept = 0
                for oid, p, g in tiger_roads(fips, tiger_dir):
                    p['source_id'] = oid
                    kept += emit(p, g, src)
                summ['sources'].append({'agency': 'U.S. Census Bureau', 'layer': 'TIGER/Line 2025 roads, %s County' % cname, 'url': src['source_url'], 'edited': '2025', 'kept': kept})
                print('  ok  TIGER fill %-20s %7d' % (cname, kept), flush=True)
        elif kind == 'osm_control_fill':
            pbf = os.environ.get('OSM_PBF')
            if not pbf or not os.path.exists(pbf):
                summ['left_out'].append({'url': 'OpenStreetMap', 'reason': 'OSM extract not available on this run'}); continue
            src = {'agency': 'OpenStreetMap contributors', 'source_name': 'OpenStreetMap (Geofabrik Southern California extract)',
                   'source_url': 'https://www.openstreetmap.org/', 'source_date_basis': 'OSM object last edit', 'license': 'ODbL', 'source_type': 'fill'}
            kept = Counter(); held = Counter()
            for oid, p, g in osm_control(pbf, out):
                x, y = g['coordinates']
                c = p['control']
                p = {k: v for k, v in p.items() if v not in (None, '')}
                p['source_id'] = oid
                s2 = dict(src); edit_date = p.pop('date', '')
                s2['source_date'] = edit_date or TODAY
                if not edit_date: s2['source_date_basis'] = 'download date (OSM edit date unavailable)'
                s2['source_url'] = 'https://www.openstreetmap.org/' + oid
                reason, matches = None, []
                if c == 'Roundabout':
                    matches = list(near_ring.matches(x, y))
                    if not p.get('closed_way'): reason = 'open_roundabout_way'
                    elif matches: reason = 'near_roundabout_way'
                elif 'ignal' in c or c in ('Stop', 'All-way stop', 'Two-way stop', 'Yield'):
                    index = near_sig if 'ignal' in c else near_sign
                    matches = list(index.matches(x, y))
                    if matches: reason = 'osm_near_agency'
                if reason:
                    held[c] += emit(p, g, s2, reason=reason, matches=matches)
                elif emit(p, g, s2):
                    kept[c] += 1
                    if c == 'Roundabout': near_ring.add(x, y, reference(p))
            summ['sources'].append({'agency': 'OpenStreetMap contributors', 'layer': 'highway=traffic_signals, stop, give_way, mini_roundabout; junction=roundabout',
                                    'url': 'https://download.geofabrik.de/north-america/us/california/socal.html', 'edited': TODAY, 'kept': sum(kept.values()),
                                    'kept_by_control': dict(kept), 'held_for_review_by_control': dict(held)})
            print('  ok  OSM fill', dict(kept), 'held for review', dict(held), flush=True)
    w.close()
    audit = review.finish()
    if lid == 'socal_intersection_control' or audit['count']:
        summ['control_review'] = dict(audit, by_reason=dict(reasons),
                                      status='Unresolved observations excluded from counts and tiles')
    for k in ('by_county', 'by_city', 'by_control', 'by_road_class'): summ[k] = dict(sorted(summ[k].items(), key=lambda kv: -kv[1]))
    for k in ('by_control', 'by_road_class'):
        if not summ[k]: del summ[k]
    with open(os.path.join(out, lid + '.json'), 'w', encoding='utf-8') as summary:
        json.dump(summ, summary, indent=1)
    print('== %s: %d records, %d sources, %d left out, %d outside region' % (lid, summ['count'], len(summ['sources']), len(summ['left_out']), summ['outside_region']), flush=True)
    return summ


def main():
    out = sys.argv[1]; want = set(sys.argv[2:])
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(HERE, 'layer_sources.json'), encoding='utf-8') as source:
        cfg = json.load(source)
    tiger_dir = os.environ.get('TIGER_DIR', '/tmp/tiger')
    places = Places(tiger_dir)
    print('places: %d counties, %d cities' % (len(places.c_names), len(places.p_names)), flush=True)
    failed = []
    for layer in cfg['layers']:
        if want and layer['id'] not in want: continue
        print('\n##', layer['id'], flush=True)
        try: build(layer, out, places, tiger_dir)
        except Exception as e:
            import traceback; traceback.print_exc()
            print('!! %s FAILED: %s' % (layer['id'], e), flush=True)
            failed.append(layer['id'])
    if failed:
        raise SystemExit('Incomplete layer build, publication stopped: ' + ', '.join(failed))


if __name__ == '__main__':
    main()
