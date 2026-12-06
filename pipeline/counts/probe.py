"""Print fields, record count, date span and 3 sample rows for candidate layers.
Usage: python3 probe.py URL [URL ...] (FeatureServer/MapServer service or layer URLs)."""
import json, sys, urllib.parse, urllib.request
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'sds-map-data-probe/1.0'}), timeout=45) as r:
            return json.load(r)
    except Exception as e:
        return {'_error': str(e)}
for base in sys.argv[1:]:
    base = base.rstrip('/')
    layers = [base] if base.split('/')[-1].isdigit() else [f"{base}/{l['id']}" for l in (get(base + '?f=json').get('layers') or [])[:4]]
    for u in layers:
        m = get(u + '?f=json')
        print('=' * 100); print(u); print('name:', m.get('name'), '| geom:', m.get('geometryType'), '| err:', m.get('_error') or m.get('error'))
        print('copyright:', (m.get('copyrightText') or '')[:200]); print('desc:', (m.get('description') or '')[:300].replace('\n', ' '))
        print('fields:', [(f['name'], f['type'].replace('esriFieldType', '')) for f in m.get('fields') or []])
        n = get(u + '/query?where=1%3D1&returnCountOnly=true&f=json'); print('count:', n.get('count'), n.get('_error') or '')
        s = get(u + '/query?' + urllib.parse.urlencode({'where': '1=1', 'outFields': '*', 'resultRecordCount': 3, 'returnGeometry': 'false', 'f': 'json'}))
        for f in s.get('features', [])[:3]: print('  row:', json.dumps(f['attributes'], default=str)[:600])
        for fld in m.get('fields') or []:
            if fld['type'] in ('esriFieldTypeDate',) or any(k in fld['name'].lower() for k in ('date', 'year', 'yr')):
                st = get(u + '/query?' + urllib.parse.urlencode({'where': '1=1', 'f': 'json', 'outStatistics': json.dumps([
                    {'statisticType': 'min', 'onStatisticField': fld['name'], 'outStatisticFieldName': 'lo'},
                    {'statisticType': 'max', 'onStatisticField': fld['name'], 'outStatisticFieldName': 'hi'}])}))
                print('  span', fld['name'], [ (x['attributes']) for x in st.get('features', [])][:1], st.get('error', ''))
