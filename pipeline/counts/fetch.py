"""Download the portal sources in sources.json and write one GeoJSON per source in the
combined schema (see combine.py). Usage: python3 fetch.py SOURCES_JSON OUT_DIR
Each output row keeps agency, source name, URL, license and source id. Rows without
a date, older than `since`, or without a value are counted in fetch-report.json."""
import collections, datetime, json, pathlib, sys, urllib.parse, urllib.request

def get(u, timeout=90):
    with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'sds-map-data-fetch/1.0'}), timeout=timeout) as r:
        return json.load(r)

def features(url, where='1=1'):
    out, off = [], 0
    while True:
        q = urllib.parse.urlencode({'where': where, 'outFields': '*', 'outSR': 4326, 'f': 'geojson',
                                    'resultOffset': off, 'resultRecordCount': 1000})
        d = get(f'{url}/query?{q}')
        fs = d.get('features', [])
        out += fs
        if not fs or not (d.get('exceededTransferLimit') or (d.get('properties') or {}).get('exceededTransferLimit')) and len(fs) < 1000:
            return out
        off += len(fs)

def org_name(url):
    try:
        org = url.split('/')[3]
        return get(f'https://www.arcgis.com/sharing/rest/portals/{org}?f=json').get('name')
    except Exception as e:
        return f'unknown ({e})'

def year_of(v):
    if v in (None, '', 0, '0'): return None, None
    if isinstance(v, (int, float)) and v > 1e10:
        d = datetime.datetime.fromtimestamp(v / 1000, datetime.timezone.utc).date(); return d.year, d.isoformat()
    s = str(v).strip()[:4]
    return (int(s), None) if s.isdigit() else (None, None)

def num(v):
    try: return None if v in (None, '') else float(str(v).replace(',', ''))
    except ValueError: return None

def main():
    cfg = json.loads(pathlib.Path(sys.argv[1]).read_text()); out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
    since, report = cfg['since'], {}
    for s in cfg['sources']:
        rep = collections.Counter(); rows = []
        try:
            raw = features(s['url'], s.get('where', '1=1'))
        except Exception as e:
            report[s['id']] = {'status': 'blocked', 'error': str(e)}; print(s['id'], 'BLOCKED', e); continue
        rep['downloaded'] = len(raw)
        org = org_name(s['url'])
        for f in raw:
            p = f['properties']
            if not f.get('geometry'): rep['no_geometry'] += 1; continue
            base = {'street': p.get(s.get('street')) if s.get('street') else None, 'from_limit': p.get(s['from']) if s.get('from') else None,
                    'to_limit': p.get(s['to']) if s.get('to') else None, 'city': s.get('city'), 'county': s['county'], 'agency': s['agency'],
                    'truck_aadt': None, 'truck_pct': None, 'posted_mph': num(p.get(s['posted'])) if s.get('posted') else None,
                    'source_layer': s['id'], 'source_name': s['name'], 'source_doc': p.get(s['doc']) if s.get('doc') else None, 'source_page': None,
                    'source_url': s['url'], 'license': s['license'], 'observed_or_inferred': 'observed', 'also_in': []}
            loc = p.get(s['location']) if s.get('location') else ' '.join(x for x in [base['street'], f"{base['from_limit']} to {base['to_limit']}" if base['from_limit'] else ''] if x)
            sid = p.get(s['src_id'])
            def emit(**kw):
                r = dict(base, uid=f"{s['id']}:{sid}" + (f":{kw.pop('suffix')}" if 'suffix' in kw else ''), location=(loc or '').strip(), **kw)
                rows.append({'type': 'Feature', 'geometry': f['geometry'], 'properties': r})
            if s.get('year_columns'):
                for col, yr in s['year_columns'].items():
                    v = num(p.get(col))
                    if v and yr >= since:
                        emit(metric='ADT', volume=int(round(v * s.get('scale', 1))), p85_mph=None, direction=None, year=yr, date=s.get('year_note', {}).get(col, str(yr)), suffix=yr)
                        break
                else: rep['no_value_since'] += 1
                continue
            yr, date = year_of(p.get(s.get('date') or s.get('year')))
            if yr is None: rep['undated'] += 1; continue
            if yr < since: rep['before_since'] += 1; continue
            if yr > datetime.date.today().year or (date and date > datetime.date.today().isoformat()): rep['future_date'] += 1; continue
            date = date or str(yr)
            if s['metric'] == 'ADT':
                v = num(p.get(s['volume']))
                if not v: rep['no_value'] += 1; continue
                emit(metric='ADT', volume=int(round(v * s.get('scale', 1))), p85_mph=None, direction=None, year=yr, date=date)
            elif s.get('p85_by_direction'):
                n = 0
                for d, col in s['p85_by_direction'].items():
                    v = num(p.get(col))
                    if v: emit(metric='85th percentile speed', volume=None, p85_mph=v, direction=d, year=yr, date=date, suffix=d); n += 1
                if not n: rep['no_value'] += 1
            else:
                v = num(p.get(s['p85']))
                if not v: rep['no_value'] += 1; continue
                emit(metric='85th percentile speed', volume=None, p85_mph=v, direction=p.get(s.get('direction')), year=yr, date=date)
        rep['kept'] = len(rows)
        (out / f"{s['id']}.geojson").write_text(json.dumps({'type': 'FeatureCollection', 'features': rows}, separators=(',', ':')))
        report[s['id']] = {'status': 'ok', 'publisher_org': org, **rep, 'years': dict(collections.Counter(r['properties']['year'] for r in rows))}
        print(s['id'], json.dumps(report[s['id']]))
    (out / 'fetch-report.json').write_text(json.dumps(report, indent=1))

if __name__ == '__main__':
    main()
