#!/usr/bin/env python3
"""Source inventory for every LA County city: which published GIS layer covers which city, per asset.

    python3 lacounty_matrix.py LEDGER_CSV OUT_DIR

LEDGER_CSV is the SoCal discovery ledger (discover_assets.py). For each ledger layer in or over
LA County the layer's own extent is read (one request), then assigned:
  city       the extent sits inside one city (its centre is in the city and it is no larger than
             three times the city's box)
  countywide the extent spans a large part of the county; it is listed for every city it overlaps
  multi      anything between (listed for the cities whose boxes it overlaps)
Writes lacounty_sources.csv (one row per layer per city) and lacounty_matrix.csv (one row per city,
one column per asset: best scope and record count). Nothing is downloaded but extents; verdicts are
from the layer's own metadata, so a listed layer still needs a read before it is used.
"""
import csv, io, json, os, re, sys, time, zipfile, urllib.request, urllib.parse, datetime
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
UA = {'User-Agent': 'socal-asset-layers/1.0 (public data inventory)'}

def jget(url, tries=3, timeout=60):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as e:
            err = e; time.sleep(2 + 3 * i)
    return {'error': str(err)[:120]}

def cities(tiger_dir='/tmp/tiger'):
    import shapefile
    from shapely.geometry import shape
    os.makedirs(tiger_dir, exist_ok=True)
    out = []
    for kind, url in (('county', 'https://www2.census.gov/geo/tiger/TIGER2025/COUNTY/tl_2025_us_county.zip'), ('place', 'https://www2.census.gov/geo/tiger/TIGER2025/PLACE/tl_2025_06_place.zip')):
        p = os.path.join(tiger_dir, os.path.basename(url))
        if not os.path.exists(p):
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=600) as r: open(p, 'wb').write(r.read())
        z = zipfile.ZipFile(p); b = [n for n in z.namelist() if n.endswith('.shp')][0][:-4]
        sf = shapefile.Reader(shp=io.BytesIO(z.read(b + '.shp')), dbf=io.BytesIO(z.read(b + '.dbf')), shx=io.BytesIO(z.read(b + '.shx')))
        for sr in sf.iterShapeRecords():
            r = sr.record.as_dict()
            if kind == 'county':
                if r['STATEFP'] == '06' and r['COUNTYFP'] == '037': county = shape(sr.shape.__geo_interface__)
            elif str(r.get('CLASSFP', '')).startswith('C'):
                g = shape(sr.shape.__geo_interface__)
                if county.contains(g.representative_point()): out.append((r['NAME'], g))
    return county, sorted(out)

def main():
    ledger, out = sys.argv[1], sys.argv[2]; os.makedirs(out, exist_ok=True)
    from shapely.geometry import box, Point
    county, C = cities()
    print(len(C), 'incorporated cities in LA County', flush=True)
    cb = county.bounds
    rows = {}
    for r in csv.DictReader(open(ledger, encoding='utf-8')):
        try: n = int(float(r['count']))
        except Exception: n = 0
        if n <= 0 or r['county'] not in ('Los Angeles', 'Regional', 'Ventura/Los Angeles', ''): continue
        k = (r['asset'], r['url'])
        if k not in rows: rows[k] = dict(r, count=n)
    urls = sorted({u for _, u in rows})
    print(len(rows), 'ledger rows,', len(urls), 'layers to read', flush=True)
    def ext(u):
        d = jget(u + '/query?' + urllib.parse.urlencode({'where': '1=1', 'returnExtentOnly': 'true', 'outSR': 4326, 'f': 'json'}))
        e = d.get('extent') or {}
        try:
            b = (float(e['xmin']), float(e['ymin']), float(e['xmax']), float(e['ymax']))
            return u, b if all(x == x and abs(x) < 400 for x in b) else None
        except Exception: return u, None
    with ThreadPoolExecutor(8) as ex: E = dict(ex.map(ext, urls))
    print(sum(1 for v in E.values() if v), 'extents read', flush=True)
    carea = (cb[2] - cb[0]) * (cb[3] - cb[1])
    long_rows = []; matrix = defaultdict(dict)
    rank = {'city': 3, 'multi': 2, 'countywide': 1}
    for (asset, u), r in rows.items():
        b = E.get(u)
        if not b:
            continue
        g = box(*b)
        if not g.intersects(county): continue
        w, h = b[2] - b[0], b[3] - b[1]; area = max(w * h, 1e-9); ctr = Point((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        hits = []
        for name, cg in C:
            cbx = cg.bounds; ca = max((cbx[2] - cbx[0]) * (cbx[3] - cbx[1]), 1e-9)
            if not g.intersects(box(*cbx)): continue
            if cg.contains(ctr) and area <= 3 * ca: hits = [(name, 'city')]; break
            hits.append((name, 'countywide' if area > 0.25 * carea else 'multi'))
        if not hits and county.contains(ctr): hits = [('Unincorporated Los Angeles County', 'multi')]
        if any(s == 'countywide' for _, s in hits): hits.append(('Unincorporated Los Angeles County', 'countywide'))
        for name, scope in hits:
            long_rows.append({'city': name, 'asset': asset, 'scope': scope, 'title': r['title'], 'layer': r['layer'], 'geom': r['geom'], 'records_total': r['count'],
                              'layer_edited': r['layer_edited'], 'license': re.sub(r'\s+', ' ', r['license'])[:160], 'url': u})
            cur = matrix[name].get(asset)
            if not cur or (rank[scope], r['count']) > (rank[cur[0]], cur[1]): matrix[name][asset] = (scope, r['count'], 1 + (cur[2] if cur else 0))
            else: matrix[name][asset] = (cur[0], cur[1], cur[2] + 1)
    long_rows.sort(key=lambda x: (x['city'], x['asset'], -rank[x['scope']], -x['records_total']))
    with open(os.path.join(out, 'lacounty_sources.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(long_rows[0])); w.writeheader(); w.writerows(long_rows)
    assets = sorted({a for a, _ in rows})
    with open(os.path.join(out, 'lacounty_matrix.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['city'] + assets)
        for name in [n for n, _ in C] + ['Unincorporated Los Angeles County']:
            w.writerow([name] + [('%s (%d layers, largest %d records)' % (matrix[name][a][0], matrix[name][a][2], matrix[name][a][1])) if a in matrix[name] else 'none found' for a in assets])
    print('rows', len(long_rows), 'cities', len(matrix), flush=True)

if __name__ == '__main__':
    main()
