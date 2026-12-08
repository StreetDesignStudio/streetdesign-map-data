#!/usr/bin/env python3
"""Fold source-specific layers into one normalized layer per asset.

  python3 pipeline/assets/fold_layers.py SRC_DIR AGENCY_DIR OUT_DIR [COUNTIES_GEOJSON]

SRC_DIR     per-source GeoJSON files of the older single-source layers (<id>.geojson)
AGENCY_DIR  <id>.geojsonl.gz files written by build_layers.py (branch data/socal-assets-layers)
OUT_DIR     <asset>.geojsonl and <asset>.json (summary) per folded layer

Nothing is fetched and nothing is invented: each record keeps its geometry and its own attributes,
and gains the same source fields the other SoCal asset layers carry (agency, source_name, source_url,
source_date, source_date_basis, license, source_type, source_id, year) plus a few normalized fields
per asset. GTFS records get their county from the (simplified) county outlines when given; city only
where the record or its single-city source has one.
"""
import datetime, gzip, json, os, sys
from collections import Counter

# id of the older layer -> source facts as published in the map registry
SRC = {
    'transit_stops': dict(source_name="Operator GTFS feed (Mobility Database catalog)", source_url='https://mobilitydatabase.org/', license="Each operator's GTFS terms", basis='feed read date'),
    'transit_routes': dict(source_name="Operator GTFS feed (Mobility Database catalog)", source_url='https://mobilitydatabase.org/', license="Each operator's GTFS terms", basis='feed read date'),
    'ladot_meters': dict(agency='LADOT', source_name='LADOT Metered Parking Inventory & Policies', source_url='https://data.lacity.org/d/s49e-q6j2', license='Los Angeles Open Data', basis='inventory read date'),
    'smgov_meters': dict(agency='City of Santa Monica', source_name='Parking Meters Updates 2026', source_url='https://gis.santamonica.gov/server/rest/services/Parking_Meters_Updates_2026/MapServer/1', license='Santa Monica open data', basis='layer title year'),
    'pasadena_meters': dict(agency='City of Pasadena', source_name='Parking Meters', source_url='https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services/Parking_Meters/FeatureServer/0', license='Pasadena open data', basis='record last edit'),
    'pasadena_meter_districts': dict(agency='City of Pasadena', source_name='Parking Meter Districts', source_url='https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services/Parking_Meter_Districts/FeatureServer/1', license='Pasadena open data', basis='agency last edit'),
    'smgov_preferential': dict(agency='City of Santa Monica', source_name='Preferential Parking', source_url='https://gis.santamonica.gov/server/rest/services/Preferential_Parking/MapServer/0', license='Santa Monica open data', basis='agency last edit'),
    'sweeping_la': dict(agency='LA Sanitation', source_name='Posted Street Sweeping Routes', source_url='https://services1.arcgis.com/PTh9WC0Sf2WS7AAq/arcgis/rest/services/Posted_Street_Sweeping_Routes_Update/FeatureServer/0', license='Public ArcGIS layer', basis='agency last edit'),
    'sweeping_county': dict(agency='LA County Public Works', source_name='Road Maintenance Division Street Sweeping Routes', source_url='https://services.arcgis.com/RmCCgQtiZLDCtblq/arcgis/rest/services/Los_Angeles_County_Public_Works_Road_Maintenance_Division_Street_Sweeping_Routes/FeatureServer/0', license='LA County open data', basis='agency last edit'),
    'sweeping_longbeach': dict(agency='City of Long Beach', source_name='Street Sweeping', source_url='https://services6.arcgis.com/yCArG7wGXGyWLqav/arcgis/rest/services/Street_Sweeping/FeatureServer/0', license='Long Beach open data', basis='agency last edit'),
}
CITY = {'ladot_meters': 'Los Angeles', 'smgov_meters': 'Santa Monica', 'pasadena_meters': 'Pasadena', 'pasadena_meter_districts': 'Pasadena',
        'smgov_preferential': 'Santa Monica', 'sweeping_la': 'Los Angeles', 'sweeping_longbeach': 'Long Beach'}

def first(p, *keys):
    for k in keys:
        v = p.get(k)
        if v not in (None, ''): return v
    return None

def put(p, **kw):
    for k, v in kw.items():
        if v not in (None, ''): p[k] = v

# ---- per-asset normalizers: (properties, older layer id or None for build_layers records) -> properties ----
def n_stop(p, lid):
    if lid:      # GTFS: the feed does not say bus or rail per stop here, so the type stays general
        put(p, stop_name=p.pop('stop', None), stop_code=p.pop('code', None), asset_type='transit_stop', agency=p.get('operator'))
    else:
        nm = first(p, 'busstop_name') or ' at '.join(str(x) for x in (first(p, 'on_street', 'along'), first(p, 'cross_stre', 'at')) if x)
        put(p, stop_name=nm, stop_code=first(p, 'bus_stop_n', 'metro_busstop_id'), asset_type='bus_stop')
    return p

def n_route(p, lid):
    if lid: put(p, agency=p.get('operator'))
    else: put(p, route=first(p, 'route_number', 'name'), mode='Bus', w=1.6)   # city inventories list other operators' routes too: no operator claimed
    return p

def n_meter(p, lid):
    put(p, asset_type='parking_meter', meter_id=first(p, 'space', 'meter', 'pole'), meter_type=first(p, 'metertype', 'meter_type'),
        time_limit=first(p, 'timelimit') or (('%s HR' % p['max_hr']) if p.get('max_hr') not in (None, '') else None))
    p.pop('metertype', None)
    return p

def n_sweep(p, lid):
    put(p, frequency=first(p, 'weeks', 'freq'))
    return p

KIND = {'pasadena_meter_districts': 'Parking meter district', 'smgov_preferential': 'Preferential parking (permit) street'}
def n_reg(p, lid):
    if lid: p['kind'] = KIND[lid]
    put(p, zone=first(p, 'zone', 'permit_zone', 'permit_zon', 'name'), street=first(p, 'street', 'st_name'),
        rule=first(p, 'rule', 'type', 'limits'), hours=first(p, 'hours', 'time_range'))
    return p

LAYERS = [
    dict(id='socal_transit_stops', title='Transit stops', group='transit', geom='point', tile=(10, 14), norm=n_stop,
         old=['transit_stops'], agency=[('socal_transit_stops_agency', None)]),
    dict(id='socal_transit_routes', title='Transit routes', group='transit', geom='line', tile=(7, 13), norm=n_route,
         old=['transit_routes'], agency=[('socal_transit_routes_agency', None)]),
    dict(id='socal_parking_meters', title='Parking meters', group='parking', geom='point', tile=(11, 15), norm=n_meter,
         old=['ladot_meters', 'smgov_meters', 'pasadena_meters'], agency=[]),
    dict(id='socal_street_sweeping', title='Street sweeping', group='parking', geom='polygon', tile=(10, 14), norm=n_sweep,
         old=['sweeping_la', 'sweeping_county', 'sweeping_longbeach'], agency=[('socal_parking_zones', 'Street sweeping zone')]),
    dict(id='socal_parking_regulations', title='Parking regulations (permit, preferential, restrictions, zones)', group='parking', geom='polygon', tile=(10, 14), norm=n_reg,
         old=['smgov_preferential', 'pasadena_meter_districts'],
         agency=[('socal_parking_restrictions', None), ('socal_parking_zones', '!Street sweeping zone')]),
]

class Counties:
    def __init__(self, path):
        from shapely.geometry import shape
        self.c = [(f['properties'], shape(f['geometry'])) for f in json.load(open(path))['features']]
        self.key = next(k for k in ('name', 'NAME', 'county', 'NAMELSAD') if k in self.c[0][0])
    def find(self, x, y):
        from shapely.geometry import Point
        pt = Point(x, y)
        for p, g in self.c:
            if g.contains(pt): return str(p[self.key]).replace(' County', '')
        return None

def anypt(g):
    c = g['coordinates']
    while isinstance(c[0], (list, tuple)): c = c[len(c) // 2] if isinstance(c[0][0], (int, float)) else c[0]
    return c[0], c[1]

def main():
    src_dir, ag_dir, out = sys.argv[1:4]
    counties = Counties(sys.argv[4]) if len(sys.argv) > 4 else None
    os.makedirs(out, exist_ok=True)
    built = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
    for L in LAYERS:
        summ = {'id': L['id'], 'title': L['title'], 'built': built, 'count': 0, 'folded_from': [], 'sources': [], 'left_out': [],
                'by_county': Counter(), 'by_agency': Counter(), 'by_year': Counter(), 'geometry': Counter(), 'no_county': 0}
        w = open(os.path.join(out, L['id'] + '.geojsonl'), 'w', encoding='utf-8')
        def emit(p, g):
            if not p.get('county') and counties:
                c = counties.find(*anypt(g))
                if c: p['county'] = c
            if not p.get('county'): summ['no_county'] += 1
            assert isinstance(p.get('year'), int) and p.get('agency') and p.get('source_name'), p
            w.write(json.dumps({'type': 'Feature', 'properties': {k: v for k, v in p.items() if v not in (None, '')}, 'geometry': g}, separators=(',', ':')) + '\n')
            summ['count'] += 1; summ['by_county'][p.get('county') or 'not placed in a county'] += 1
            summ['by_agency'][p['agency']] += 1; summ['by_year'][str(p['year'])] += 1; summ['geometry'][g['type']] += 1
        for lid in L['old']:
            S = SRC[lid]; n = 0
            for f in json.load(open(os.path.join(src_dir, lid + '.geojson')))['features']:
                if not f.get('geometry'): continue
                p = dict(f['properties'])
                rid = str(p.pop('id', '')).split(':', 1)[-1]; p.pop('layer', None); src = p.pop('src', None)
                sid = str(p.pop('src_id', '') or rid)
                date = str(p.pop('date', '') or '')
                p['year'] = int(p['year'])
                p = L['norm'](p, lid)
                p.update(agency=S.get('agency') or p.get('agency') or src, source_name=S['source_name'], source_url=S['source_url'], source_date=date,
                         source_date_basis=S['basis'], license=S['license'], source_type='agency', source_id=sid, source_layer=lid)
                if lid in CITY: p['city'] = CITY[lid]
                if not lid.startswith('transit_'): p['county'] = 'Los Angeles'    # every one of these sources is an LA County agency
                emit(p, f['geometry']); n += 1
            summ['folded_from'].append(lid)
            summ['sources'].append({'folded_from': lid, 'agency': S.get('agency') or 'Transit operators (agency field per record)', 'layer': S['source_name'], 'url': S['source_url'], 'kept': n})
        for aid, kind in L['agency']:
            per = Counter(); meta = {}
            for line in gzip.open(os.path.join(ag_dir, aid + '.geojsonl.gz'), 'rt', encoding='utf-8'):
                f = json.loads(line); p = f['properties']
                k = p.get('kind')
                if kind and ((kind.startswith('!') and k == kind[1:]) or (not kind.startswith('!') and k != kind)): continue
                p['source_layer'] = aid
                p = L['norm'](p, None)
                emit(p, f['geometry']); per[(p['agency'], p['source_name'])] += 1; meta[(p['agency'], p['source_name'])] = p['source_url']
            if aid not in summ['folded_from']: summ['folded_from'].append(aid)
            for (ag, nm), n in per.items():
                summ['sources'].append({'folded_from': aid, 'agency': ag, 'layer': nm, 'url': meta[(ag, nm)], 'kept': n})
            sj = os.path.join(ag_dir, aid + '.json')
            if os.path.exists(sj): summ['left_out'] += [dict(x, folded_from=aid) for x in json.load(open(sj)).get('left_out', [])]
        w.close()
        for k in ('by_county', 'by_agency', 'by_year', 'geometry'): summ[k] = dict(sorted(summ[k].items(), key=lambda kv: -kv[1]))
        summ['tile'] = {'Z': L['tile'][0], 'z': L['tile'][1]}; summ['group'] = L['group']; summ['geom'] = L['geom']
        json.dump(summ, open(os.path.join(out, L['id'] + '.json'), 'w'), indent=1)
        print('== %s: %d records from %s; geometry %s; no county %d' % (L['id'], summ['count'], ', '.join(summ['folded_from']), summ['geometry'], summ['no_county']), flush=True)

if __name__ == '__main__':
    main()
