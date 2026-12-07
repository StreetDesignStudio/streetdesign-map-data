"""Combine SoCal traffic count and 85th percentile speed layers into one schema.

Usage: python3 combine.py SRC_DIR OUT_DIR [PORTAL_DIR]
PORTAL_DIR holds fetch.py output (already in the combined schema).
SRC_DIR holds the published GeoJSON of each source layer (file name = layer id).
Writes socal_counts_speeds.geojson and combine-report.json (counts in, merges,
duplicates removed with reasons, counts out by metric, county and source).

Duplicate rules (each removal is listed in the report):
  D1 Caltrans 2024 AADT: rows sharing county+route+postmile and AADT are one location.
  D2 Caltrans 2023 AADT (LA, older layer): same route+postmile in LA as a 2024 row; kept
     on the 2024 record as prior_year/prior_volume.
  D3 Caltrans truck AADT: attached to the AADT record at the same county+route+postmile.
  D4 E&TS report rows listed in both the report ADT and report speed layers (same report,
     page and location): one record with both ADT and 85th percentile speed.
  D5 Two records of the same metric, year, direction and value within 30 m, from different
     source layers or with the same location text (distinct Caltrans postmiles are kept).
  D6 A report row read twice (earlier report layers and the plan library tables): same metric,
     city, street, first limit word, year and value. The earlier record stays; the later one is
     listed in its also_in.
Nothing is geocoded or estimated here; geometry and values come from the source layers.
"""
import collections, json, math, pathlib, sys

SRC, OUT = map(pathlib.Path, sys.argv[1:3])
PORTAL = pathlib.Path(sys.argv[3]) if len(sys.argv) > 3 else None
LAYERS = {
    'lacity_adt': ('LADOT 24-hour counts', 'City of Los Angeles public records'),
    'lacounty_adt': ('LA County Public Works traffic counts', 'LA County public records'),
    'glendale_adt': ('City of Glendale ADT 2024', 'City of Glendale public records'),
    'caltrans_aadt': ('Caltrans Traffic Census AADT (2023, LA)', 'Caltrans public data'),
    'speed_surveys': ('E&TS speed survey tables (LA County cities)', 'Public records'),
    'lacity_speeds': ('LADOT speed studies', 'City of Los Angeles public records'),
    'socal_caltrans_aadt': None, 'socal_caltrans_truck_aadt': None, 'socal_caltrans_ramp_adt': None,
    'sandiego_city_adt': None, 'socal_report_adt': None, 'socal_report_speeds_85th': None,
}
LA_CODES = {'LA': 'Los Angeles', 'ORA': 'Orange', 'SD': 'San Diego', 'SBD': 'San Bernardino', 'RIV': 'Riverside',
            'VEN': 'Ventura', 'IMP': 'Imperial'}

def load(i):
    p = SRC / f'{i}.geojson'
    return json.loads(p.read_text())['features'] if p.exists() else []

def num(v):
    try:
        return None if v in (None, '') else float(str(v).replace(',', ''))
    except ValueError:
        return None

def rec(layer, f, **kw):
    p = f['properties']
    name, lic = LAYERS.get(layer) or (p.get('source'), p.get('license'))
    r = {'uid': f"{layer}:{p.get('id') or p.get('src_id')}", 'metric': None, 'location': None, 'street': p.get('street'),
         'from_limit': p.get('from_limit') or p.get('from'), 'to_limit': p.get('to_limit') or p.get('to'),
         'city': p.get('city') or None, 'county': p.get('county') or None, 'agency': p.get('agency') or None,
         'volume': None, 'truck_aadt': None, 'truck_pct': None, 'p85_mph': None, 'posted_mph': num(p.get('posted')),
         'direction': p.get('dir') or None, 'year': p.get('year'), 'date': p.get('date'),
         'source_layer': layer, 'source_name': name, 'source_doc': p.get('source_report') or p.get('report') or p.get('pdf'),
         'source_page': p.get('source_page') or (p.get('page') if p.get('page') not in ('table', None) else None),
         'source_url': p.get('source_url') or p.get('pdf'), 'license': lic or p.get('license'),
         'observed_or_inferred': p.get('observed_or_inferred') or 'observed', 'also_in': []}
    r.update(kw)
    return {'type': 'Feature', 'geometry': f['geometry'], 'properties': r}

def anchor(g):
    c = g['coordinates']
    if g['type'] == 'Point': return c
    if g['type'] == 'LineString': return c[len(c) // 2]
    return c[0][len(c[0]) // 2]

def meters(a, b):
    return math.hypot((a[0] - b[0]) * 111320 * math.cos(math.radians(a[1])), (a[1] - b[1]) * 110540)

def main():
    rep = {'inputs': {}, 'removed': collections.Counter(), 'examples': collections.defaultdict(list)}
    out = []
    def drop(rule, why):
        rep['removed'][rule] += 1
        if len(rep['examples'][rule]) < 5: rep['examples'][rule].append(why)

    # Caltrans 2024 AADT (D1), 2023 LA (D2), truck (D3)
    ct = {}
    for f in load('socal_caltrans_aadt'):
        p = f['properties']; k = (p['county'], str(p['route']), round(float(p['postmile']), 3))
        if k in ct:
            prev = ct[k]['properties']
            if prev['volume'] == p['aadt']:
                drop('D1', p['id']); continue
            k = k + (p['id'],)
        ct[k] = rec('socal_caltrans_aadt', f, metric='AADT', location=p['location'], volume=p['aadt'])
    rep['inputs']['socal_caltrans_aadt'] = sum(1 for _ in load('socal_caltrans_aadt'))
    old = load('caltrans_aadt'); rep['inputs']['caltrans_aadt'] = len(old)
    for f in old:
        p = f['properties']; k = ('Los Angeles', str(p['route']).lstrip('0'), round(float(p['pm']), 3))
        hit = next((v for kk, v in ct.items() if kk[0] == k[0] and kk[1].lstrip('0') == k[1] and kk[2] == k[2]), None)
        if hit:
            hp = hit['properties']; hp['prior_year'] = p['year']; hp['prior_volume'] = p['aadt']
            hp['also_in'].append(f"caltrans_aadt:{p['src_id']}"); drop('D2', p['src_id']); continue
        ct[('old',) + k] = rec('caltrans_aadt', f, metric='AADT', county='Los Angeles', agency='Caltrans',
                               location=f"Route {p['route']} @ PM {p['pm']} - {p['desc']}", volume=p['aadt'])
    tr = load('socal_caltrans_truck_aadt'); rep['inputs']['socal_caltrans_truck_aadt'] = len(tr)
    for f in tr:
        p = f['properties']; k = (p['county'], str(p['route']), round(float(p['postmile']), 3))
        hit = ct.get(k)
        if hit:
            hp = hit['properties']
            hp['truck_aadt'] = max(hp['truck_aadt'] or 0, p['aadt']); hp['truck_pct'] = p.get('truck_pct')
            hp['also_in'].append(p['id']); drop('D3', p['id']); continue
        ct[k] = rec('socal_caltrans_truck_aadt', f, metric='AADT', location=p['location'], volume=p.get('vehicle_aadt'),
                    truck_aadt=p['aadt'], truck_pct=p.get('truck_pct'))
    out += ct.values()

    for f in load('socal_caltrans_ramp_adt'):
        p = f['properties']; out.append(rec('socal_caltrans_ramp_adt', f, metric='Ramp ADT', location=p['location'], volume=p['adt']))
    rep['inputs']['socal_caltrans_ramp_adt'] = len(load('socal_caltrans_ramp_adt'))

    # E&TS report rows (D4)
    ra, rs = load('socal_report_adt'), load('socal_report_speeds_85th')
    rep['inputs'].update(socal_report_adt=len(ra), socal_report_speeds_85th=len(rs))
    key = lambda p: (p.get('source_report'), p.get('source_page'), (p.get('location') or '').lower())
    sp = {key(f['properties']): f for f in rs}
    for f in ra:
        p = f['properties']; s = sp.pop(key(p), None)
        r = rec('socal_report_adt', f, metric='ADT', location=p['location'], volume=p.get('adt'), p85_mph=num(p.get('p85')))
        if s:
            r['properties']['also_in'].append('socal_report_speeds_85th:' + s['properties']['id']); drop('D4', s['properties']['id'])
        out.append(r)
    for f in sp.values():
        p = f['properties']; out.append(rec('socal_report_speeds_85th', f, metric='85th percentile speed', location=p['location'],
                                            volume=p.get('adt'), p85_mph=num(p.get('p85_mph') or p.get('p85'))))
    for layer, metric in [('sandiego_city_adt', 'ADT'), ('lacity_adt', 'ADT'), ('lacounty_adt', 'ADT'), ('glendale_adt', 'ADT'),
                          ('speed_surveys', '85th percentile speed'), ('lacity_speeds', '85th percentile speed')]:
        fs = load(layer); rep['inputs'][layer] = len(fs)
        for f in fs:
            p = f['properties']
            loc = p.get('location') or p.get('intersection') or ' '.join(x for x in [p.get('street'), p.get('at') or (f"{p.get('from')} to {p.get('to')}" if p.get('from') else '')] if x)
            kw = dict(metric=metric, location=loc, volume=p.get('adt') if metric == 'ADT' else num(p.get('adt') or p.get('volume')),
                      p85_mph=num(p.get('p85')) if 'speed' in metric else None)
            if layer.startswith(('lacity', 'lacounty', 'glendale', 'speed_surveys')):
                kw['county'] = 'Los Angeles'
                kw['agency'] = {'lacity_adt': 'LADOT', 'lacity_speeds': 'LADOT', 'lacounty_adt': 'LA County Public Works',
                                'glendale_adt': 'City of Glendale'}.get(layer, p.get('city'))
                kw['city'] = p.get('city') or {'lacity_adt': 'Los Angeles', 'lacity_speeds': 'Los Angeles', 'glendale_adt': 'Glendale'}.get(layer)
            out.append(rec(layer, f, **kw))

    if PORTAL:
        for p in sorted(PORTAL.glob('*.geojson')):
            fs = json.loads(p.read_text())['features']; rep['inputs'][p.stem] = len(fs)
            for f in fs:
                f['properties']['also_in'] = list(f['properties'].get('also_in') or []); out.append(f)
    # D6 same report row read into two text tables
    def key(p):
        w = lambda t: ''.join(ch for ch in (t or '').lower() if ch.isalnum() or ch == ' ').split()
        st = [x for x in w(p.get('street')) if x not in ('street', 'st', 'avenue', 'ave', 'road', 'rd', 'boulevard', 'blvd', 'drive', 'dr')]
        val = p['volume'] if p['metric'] != '85th percentile speed' else p['p85_mph']
        fl = w(p.get('from_limit'))
        return (p['metric'], (p.get('city') or '').lower(), ' '.join(st), (fl or [''])[0], str(p.get('year')), val)
    seen, dd = {}, []
    for f in out:
        p = f['properties']
        if p.get('street') and p.get('city'):
            k = key(p)
            if k in seen and seen[k]['properties']['source_layer'] != p['source_layer']:
                seen[k]['properties']['also_in'].append(p['uid']); drop('D6', f"{p['uid']} = {seen[k]['properties']['uid']}"); continue
            seen.setdefault(k, f)
        dd.append(f)
    out = dd
    # D5 generic near-identical duplicates across sources
    grid = collections.defaultdict(list); keep = []
    for f in out:
        p = f['properties']; a = anchor(f['geometry']); cell = (round(a[0], 3), round(a[1], 3))
        val = p['volume'] if p['metric'] != '85th percentile speed' else p['p85_mph']
        twin = None
        for dx in (-0.001, 0, 0.001):
            for dy in (-0.001, 0, 0.001):
                for g in grid[(round(cell[0] + dx, 3), round(cell[1] + dy, 3))]:
                    q = g['properties']; qv = q['volume'] if q['metric'] != '85th percentile speed' else q['p85_mph']
                    if q['metric'] == p['metric'] and q['year'] == p['year'] and qv == val and val is not None \
                            and q['direction'] == p['direction'] and meters(anchor(g['geometry']), a) < 30 \
                            and (q['source_layer'] != p['source_layer'] or q['location'] == p['location']):
                        twin = g
        if twin:
            twin['properties']['also_in'].append(p['uid']); drop('D5', f"{p['uid']} = {twin['properties']['uid']}"); continue
        grid[cell].append(f); keep.append(f)

    for f in keep:
        p = f['properties']
        p['kind'] = 'count+speed' if p['volume'] and p['p85_mph'] else ('speed' if p['metric'] == '85th percentile speed' else 'count')
        p['count_type'] = (p['metric'] if p['metric'] != '85th percentile speed' else 'ADT (speed survey)') if p['volume'] else None
        p['also_in'] = ', '.join(p['also_in']) or None
        p['label'] = f"{p['p85_mph']:.0f} mph" if p['kind'] == 'speed' else (f"{p['volume']/1000:.1f}k" if p['volume'] else None)
    OUT.mkdir(parents=True, exist_ok=True)
    fc = lambda fs: json.dumps({'type': 'FeatureCollection', 'features': fs}, separators=(',', ':'))
    (OUT / 'socal_counts_speeds.geojson').write_text(fc(keep))
    # Two map views of the same records: every record with a volume, every record with a speed.
    (OUT / 'socal_counts_combined.geojson').write_text(fc([f for f in keep if f['properties']['volume']]))
    (OUT / 'socal_speeds_combined.geojson').write_text(fc([f for f in keep if f['properties']['p85_mph']]))
    C = lambda k: dict(collections.Counter(f['properties'][k] for f in keep).most_common())
    report = {'inputs': rep['inputs'], 'input_total': sum(rep['inputs'].values()), 'removed': dict(rep['removed']),
              'removed_total': sum(rep['removed'].values()), 'removed_examples': rep['examples'], 'output_total': len(keep),
              'by_metric': C('metric'), 'by_kind': C('kind'), 'by_county': C('county'), 'by_source_layer': C('source_layer'),
              'by_agency': C('agency'), 'by_year': C('year'),
              'count_view': sum(1 for f in keep if f['properties']['volume']), 'speed_view': sum(1 for f in keep if f['properties']['p85_mph']),
              'count_types': dict(collections.Counter(f['properties']['count_type'] for f in keep if f['properties']['volume']))}
    (OUT / 'combine-report.json').write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps({k: v for k, v in report.items() if k != 'removed_examples' and k != 'by_agency'}, indent=1, default=str))

if __name__ == '__main__':
    main()
