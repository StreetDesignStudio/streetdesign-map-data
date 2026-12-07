"""Place count tables that give a street and a side of a cross street ('ARCHIBALD AVENUE, South of Fourth Street').

Usage: text_counts.py RAW_DIR TIGER_DIR OUT_DIR
Reads the tables listed in TABLES from RAW_DIR (the data/socal-counts-raw branch), finds where the street meets the
cross street in TIGER/Line 2025 roads inside the city (500 m pad), and draws the street from that corner, on the
named side, to the next crossing road (at most 400 m). Rows whose corner is not found, or is found in more than one
place, are listed in text-counts-report.json and left out. Geometry is a placement from the agency's text, so each
record carries location_method; the count values are observed.
"""
import html, json, pathlib, re, sys, zipfile, collections
import geopandas as gpd
from shapely.geometry import Point, LineString
from shapely.ops import linemerge, substring, nearest_points

SUF = {'avenue': 'ave', 'av': 'ave', 'street': 'st', 'boulevard': 'blvd', 'blv': 'blvd', 'bl': 'blvd', 'canyon': 'cyn', 'drive': 'dr', 'road': 'rd', 'place': 'pl', 'lane': 'ln',
       'court': 'ct', 'parkway': 'pkwy', 'highway': 'hwy', 'way': 'way', 'circle': 'cir', 'trail': 'trl'}
ORD = {'first': '1st', 'second': '2nd', 'third': '3rd', 'fourth': '4th', 'fifth': '5th', 'sixth': '6th', 'seventh': '7th', 'eighth': '8th', 'ninth': '9th'}
DIRS = {'n', 's', 'e', 'w', 'north', 'south', 'east', 'west'}
FIX = {'misson': 'mission', 'eucalytus': 'eucalyptus', 'rancho': 'ranch'}
ALIAS = {'la ave': 'los angeles ave'}


def lines_only(g):
    """Keep only the line parts of a clip result (a clip can return stray points)."""
    if g['type'] != 'GeometryCollection':
        return g
    parts = []
    for x in g['geometries']:
        if x['type'] == 'LineString': parts.append(x['coordinates'])
        elif x['type'] == 'MultiLineString': parts.extend(x['coordinates'])
    return {'type': 'LineString', 'coordinates': parts[0]} if len(parts) == 1 else {'type': 'MultiLineString', 'coordinates': parts}

def norm(s):
    s = re.sub(r'\(.*?\)', ' ', str(s or '').lower()); s = re.sub(r'["\'.,]', '', s); w = [FIX.get(x, ORD.get(x, x)) for x in s.split()]
    while len(w) > 2 and w[0] in DIRS: w = w[1:]            # keep lettered streets: "E St"
    if len(w) > 1 and w[-1] in SUF: w[-1] = SUF[w[-1]]
    k = ' '.join(w); return ALIAS.get(k, k)

def route(s):
    """'I-10', 'SR-60', '(SR118)', '(US101)' -> TIGER names"""
    out = []
    for kind, n in re.findall(r'\b(I|SR|US)\s*-?\s*(\d+)\b', str(s or ''), re.I):
        out += {'i': [f'i- {n}'], 'sr': [f'state rte {n}', f'state hwy {n}'], 'us': [f'us hwy {n}']}[kind.lower()]
    return out
def base(k):
    w = k.split(); return ' '.join(w[:-1]) if len(w) > 1 and w[-1] in SUF.values() else k

def ontario(raw):
    t = (raw / 'ontario_counts.html').read_text(encoding='utf8')
    tb = re.findall(r'<table.*?</table>', t, re.S)[0]
    rows = [[html.unescape(re.sub('<[^>]+>', '', x)).strip() for x in re.findall(r'<t[dh].*?</t[dh]>', tr, re.S)] for tr in re.findall(r'<tr.*?</tr>', tb, re.S)]
    for i, (street, seg, cls, vol, date) in enumerate(rows[1:]):
        m = re.match(r'(North|South|East|West) of (.+)', seg, re.I)
        mo, d, y = (int(x) for x in date.split('/'))
        yield {'id': f'ontario_adt:{i + 1}', 'street': street.title(), 'side': m.group(1)[0].lower(), 'cross': m.group(2).strip(),
               'volume': int(vol.replace(',', '')), 'date': f'{y:04d}-{mo:02d}-{d:02d}', 'year': y, 'note': 'classification count' if cls == 'C' else None}

def ventura_county(raw):
    """2023 Traffic Volumes of Ventura County Roadways (unincorporated). Uses the 2023 ADT column; '*' values are skipped."""
    import subprocess
    txt = subprocess.run(['pdftotext', '-layout', str(raw / 'venturacounty_booklet_2023.html'), '-'], capture_output=True, text=True).stdout
    street, i = None, 0
    for line in txt.split('\n'):
        m = re.match(r'^\s*([nsew])/o\s+(.+?)\s{2,}(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+\S+\s+\S+\s+\S+%\s*$', line)
        if m and street:
            v = m.group(7)
            if not re.fullmatch(r'\d+', v): continue
            i += 1
            yield {'id': f'venturacounty_adt:{i}', 'street': street, 'side': m.group(1), 'cross': m.group(2).strip(), 'volume': int(v),
                   'date': '2023', 'year': 2023, 'note': 'weekday ADT counted Sep 10 to Dec 15 2023, rounded to nearest 100'}
        elif re.match(r'^[A-Z0-9][A-Z0-9 .\'&()/-]+$', line.strip()) and not re.search(r'\d{4}|ADT|LOCATION|TRAFFIC', line):
            street = line.strip().title()

PLANLIB = pathlib.Path(__file__).parent / 'inputs' / 'sds-plan-library_traffic-observations.v1.json'
SKIP_AGENCY = ('Caltrans', 'California Transportation Commission', 'Los Angeles County Public Works', 'County of San Diego')

def planlib(agency_prefix):
    """E&TS and count tables already read from agency PDFs by the SDS plan library (record_id, page and quoted line kept).
    Caltrans rows are left to the official Caltrans GIS layers. ATP application rows and San Diego County TAC rows are left out:
    the first are secondary, and the TAC table's 85th percentile column is not clear in the quoted line."""
    d = json.loads(PLANLIB.read_text())
    for o in d['observations']:
        if not o['agency'].startswith(agency_prefix) or o['agency'].startswith(SKIP_AGENCY): continue
        lim = re.split(r'\s+to\s+|\s*-\s*', o.get('limits') or '', maxsplit=1, flags=re.I)
        if len(lim) != 2: continue
        p85 = o.get('p85_mph') if o['metric_type'] == '85th_percentile_speed' else None
        vol = o.get('volume') if o['metric_type'] in ('ADT', 'AADT') else None
        if p85 is None and vol is None: continue
        yield {'id': f"planlib:{o['id']}", 'street': o['street'], 'from': lim[0].strip(), 'to': lim[1].strip(), 'p85': p85, 'volume': vol,
               'posted': o.get('posted_mph'), 'year': int(o['year']), 'date': str(o['year']), 'doc': o['document_title'], 'page': o.get('page_number'),
               'record': o.get('record_id'), 'quote': o.get('verbatim_evidence'), 'metric': 'ADT' if vol else '85th percentile speed'}

def aga_ets(raw, fname, doc, page):
    """AGA Engineers E&TS 'Segment Spot Speed Survey' table with a text layer (Garden Grove 2021)."""
    import subprocess
    txt = subprocess.run(['pdftotext', '-layout', str(raw / fname), '-'], capture_output=True, text=True).stdout
    tail = r'\s{2,}(.+?)\s{2,}([NSEW]/[NSEW])\s+(\d{1,2})/(\d{1,2})/(\d{4})\s+\d+-\d+\s+\d+\s+\d+\s+(\d+)\s+(\d+)'
    street = None
    for line in txt.split('\n'):
        m = re.match(r'^\s{0,14}(\S.*?)\s{2,}(\d{1,3})' + tail, line) or re.match(r'^\s{15,}()(\d{1,3})' + tail, line)
        if not m: continue
        if m.group(1): street = m.group(1)
        no, loc, d, mo, dy, yr, p85, posted = m.groups()[1:]
        lim = re.split(r'\s+to\s+', re.sub(r'\(.*?\)', '', loc), maxsplit=1)
        if len(lim) != 2: continue
        yield {'id': f'{fname.split("_")[0]}:{no}', 'street': street, 'from': lim[0].strip(), 'to': lim[1].strip(), 'p85': int(p85), 'volume': None,
               'posted': int(posted), 'year': int(yr), 'date': f'{int(yr):04d}-{int(mo):02d}-{int(dy):02d}', 'doc': doc, 'page': page, 'record': f'segment {no}',
               'quote': f'{street} {loc}: 85th {p85} mph, posted {posted} mph, {mo}/{dy}/{yr}', 'metric': '85th percentile speed'}

def tsv_ets(raw, fname, doc, page):
    """Checked transcription of an E&TS table whose text is drawn as graphics (inputs/<fname>)."""
    rows = (pathlib.Path(__file__).parent / 'inputs' / fname).read_text().strip().split('\n')
    for line in rows[1:]:
        no, street, a, b, d, date, p85, posted = line.split('\t')
        yield {'id': f'{fname.split("_")[0]}:{no}', 'street': street, 'from': a, 'to': b, 'p85': int(p85), 'volume': None, 'posted': int(posted),
               'year': int(date[:4]), 'date': date, 'doc': doc, 'page': page, 'record': f'segment {no}',
               'quote': f'{street}, {a} to {b}: 85th {p85} mph, posted {posted} mph, {date} (transcribed from the table image)', 'metric': '85th percentile speed'}

def _pdftext(raw, fname):
    import subprocess
    return subprocess.run(['pdftotext', '-layout', str(raw / fname), '-'], capture_output=True, text=True).stdout

MON = {m: i + 1 for i, m in enumerate('jan feb mar apr may jun jul aug sep oct nov dec'.split())}
def oxnard_ets(raw):
    """City of Oxnard 2022 E&TS, 'Spot Speed Data Calculations Summary' (segment, street, from, to, date, pace, 50th, 85th, posted)."""
    doc = 'City of Oxnard 2022 Engineering and Traffic Survey, Exhibit A, Spot Speed Data Calculations Summary'
    for line in _pdftext(raw, 'ets_oxnard_2022.pdf').split('\n'):
        m = re.match(r'^\s+(\d{1,3})\s(\S.*?)\s{2,}(\S.*?)\s{2,}(\S.*?)\s{2,}(\S+)\s+\d\d-\d\d\s+[\d.]+%\s+(\d\d)\s+(\d\d)\s+(\d\d)\s*$', line)
        if not m: continue
        no, street, a, b, d, p50, p85, posted = m.groups()
        dm = re.fullmatch(r'(\d{1,2})-([A-Za-z]{3})', d)
        date = f'2022-{MON[dm.group(2).lower()]:02d}-{int(dm.group(1)):02d}' if dm and dm.group(2).lower() in MON else '2022'
        yield {'id': f'oxnard_ets:{no}', 'street': street, 'from': a, 'to': b, 'p85': int(p85), 'volume': None, 'posted': int(posted), 'year': 2022, 'date': date,
               'doc': doc, 'page': None, 'record': f'segment {no}', 'quote': f'{street}, {a} to {b}: 85th {p85} mph, posted {posted} mph, surveyed {d} 2022',
               'metric': '85th percentile speed'}

def placentia_ets(raw):
    """City of Placentia 2023 E&TS (LIN Consulting, 3/13/2024), Table 1-1. Cells wrap: the line above and the line below a
    numbered row carry the rest of its street, from and to cells (columns read by position)."""
    doc = 'City of Placentia 2023 Engineering and Traffic Survey (3/13/2024), Table 1-1 Speed Zone Recommendations'
    L = _pdftext(raw, 'ets_placentia.pdf').split('\n')
    try: a0 = next(i for i, l in enumerate(L) if 'Table 1-1. Speed Zone Recommendations' in l and '....' not in l)
    except StopIteration: return
    num = re.compile(r'^\s{0,4}(\d{1,2})\s(.*?)\s(\d\d)\s+(\d\d\.\d)\s+(\d\d)\s+(\d\d)(\s|$)')
    def cells(line, end):
        """Split the left part of a line into (start column, text) runs separated by 2+ spaces."""
        return [(m.start(), m.group().strip()) for m in re.finditer(r'\S+(?: \S+)*', line[:end])]
    rows = [i for i in range(a0, len(L)) if num.match(L[i])]
    for k, i in enumerate(rows):
        m = num.match(L[i]); end = m.start(3)
        if int(m.group(1)) != k + 1: break                      # table ended
        parts = cells(L[i], end)[1:]                             # drop the row number
        for j in (i - 1, i + 1):
            if 0 <= j < len(L) and not num.match(L[j]) and 'Table 1-1' not in L[j] and 'Page |' not in L[j] and 'LIN Consulting' not in L[j]:
                parts += [(c, t) for c, t in cells(L[j], end)]
        col = {0: [], 1: [], 2: []}
        for c, t in sorted(parts, key=lambda ct: 0):            # keep reading order: above, row, below
            col[0 if c < 22 else 1 if c < 38 else 2].append(t)
        # reading order is above, on the row, below
        def order(ci):
            above = [t for c, t in cells(L[i - 1], end) if (0 if c < 22 else 1 if c < 38 else 2) == ci] if not num.match(L[i - 1]) else []
            on = [t for c, t in cells(L[i], end)[1:] if (0 if c < 22 else 1 if c < 38 else 2) == ci]
            below = [t for c, t in cells(L[i + 1], end) if (0 if c < 22 else 1 if c < 38 else 2) == ci] if i + 1 < len(L) and not num.match(L[i + 1]) else []
            return ' '.join(above + on + below).strip()
        street, a, b = order(0), order(1), order(2)
        if not (street and a and b) or re.search(r'Posted|Speed|Limit|\(mph\)|No\.', street + a + b): continue
        no, posted, p85 = m.group(1), m.group(3), m.group(4)
        yield {'id': f'placentia_ets:{no}', 'street': street, 'from': a, 'to': b, 'p85': float(p85), 'volume': None, 'posted': int(posted), 'year': 2023, 'date': '2023',
               'doc': doc, 'page': None, 'record': f'segment {no}', 'quote': f'{street}, {a} to {b}: 85th {p85} mph, posted {posted} mph, surveyed October to November 2023',
               'metric': '85th percentile speed'}

def burbank_npp(raw):
    """City of Burbank, Rancho Providencia Neighborhood Protection Plan, Appendix F: 24 hour directional speed surveys
    (Counts Unlimited, November 2022). One record per location: the first survey day, both directions combined; the other
    days are quoted."""
    doc = 'City of Burbank, Rancho Providencia Neighborhood Protection Plan, Appendix F: Average Daily Traffic and Speeds, Intermediate Data 2022'
    seen = collections.OrderedDict()
    for pn, pg in enumerate(_pdftext(raw, 'ets_burbank_appF_2022.pdf').split('\f')):
        L = pg.split('\n')
        k = next((j for j, l in enumerate(L) if l.startswith('City of Burbank')), None)
        if k is None or k + 4 >= len(L): continue
        street, lim, dirs = L[k + 1][:60].strip(), L[k + 2][:60].strip(), L[k + 4].strip()[:40].strip()
        d = re.search(r'^\s*(\d\d)/(\d\d)/(\d\d)\s', pg, re.M); v = re.search(r'85th Percentile :\s+(\d+) MPH', pg)
        mm = re.match(r'B/\s*(.+?)\s+-\s+(.+)$', lim)
        if not (d and v and mm and ',' in dirs): continue
        seen.setdefault((street, mm.group(1), mm.group(2)), []).append((f'20{d.group(3)}-{d.group(1)}-{d.group(2)}', int(v.group(1)), pn + 1))
    for n, ((street, a, b), days) in enumerate(seen.items()):
        date, p85, page = days[0]
        yield {'id': f'burbank_npp:{n + 1}', 'street': street, 'from': a, 'to': b, 'p85': p85, 'volume': None, 'posted': None, 'year': int(date[:4]), 'date': date,
               'doc': doc, 'page': page, 'record': f'{street} between {a} and {b}',
               'quote': f'{street} between {a} and {b}, both directions, 24 hour 85th percentile by day: ' + ', '.join(f'{dd} {vv} mph' for dd, vv, _ in days),
               'metric': '85th percentile speed'}

def planlib_table(tid, prefix, city, county, fips):
    return {'id': tid, 'rows': lambda raw, p=prefix: planlib(p), 'mode': 'between', 'city': city, 'county': county, 'fips': fips,
            'agency': None, 'name': 'Agency E&TS and count reports, read by the SDS plan library', 'url': None,
            'license': 'Public record (agency report)'}

TABLES = [{'id': 'ontario_adt', 'rows': ontario, 'city': 'Ontario', 'county': 'San Bernardino', 'fips': '071', 'agency': 'City of Ontario',
           'name': 'City of Ontario Traffic Counts 2024 (Public Works, Engineering)',
           'url': 'https://www.ontarioca.gov/government/public-works/engineering/traffic-transportation/traffic-counts',
           'license': 'Public record, City of Ontario website'},
          {'id': 'venturacounty_adt', 'rows': ventura_county, 'city': None, 'county': 'Ventura', 'fips': '111', 'agency': 'County of Ventura',
           'name': '2023 Traffic Volumes of Ventura County Roadways (Public Works Agency, Roads and Transportation)',
           'url': 'https://publicworks.venturacounty.gov/2023-traffic-volume-booklet', 'license': 'Public record, County of Ventura'},
          planlib_table('hemet_ets', 'City of Hemet', 'Hemet', 'Riverside', '065'),
          planlib_table('sanmarcos_ets', 'City of San Marcos', 'San Marcos', 'San Diego', '073'),
          planlib_table('pomona_ets', 'City of Pomona', 'Pomona', 'Los Angeles', '037'),
          planlib_table('culvercity_ets', 'City of Culver City', 'Culver City', 'Los Angeles', '037'),
          planlib_table('malibu_ets', 'City of Malibu', 'Malibu', 'Los Angeles', '037'),
          planlib_table('longbeach_ab645', 'City of Long Beach', 'Long Beach', 'Los Angeles', '037'),
          {'id': 'gardengrove_ets', 'rows': lambda raw: aga_ets(raw, 'gardengrove_ets_2021.pdf', '2021 Garden Grove Citywide Engineering and Traffic Survey (Dec 2021), Table 2', 12),
           'mode': 'between', 'city': 'Garden Grove', 'county': 'Orange', 'fips': '059', 'agency': 'City of Garden Grove', 'license': 'Public record (agency report)',
           'url': 'https://ggcity.org/records_request/requests/7815/correspondences/32697/download/2021_Garden_Grove_Engineering_and_Traffic_Survey_Report_12-20-2021.pdf'},
          {'id': 'tustin_ets', 'rows': lambda raw: tsv_ets(raw, 'tustin_ets_2025_table2.tsv', '2025 City of Tustin Engineering & Traffic Survey (Jan 2025), Table 2', 11),
           'mode': 'between', 'city': 'Tustin', 'county': 'Orange', 'fips': '059', 'agency': 'City of Tustin', 'license': 'Public record (agency report)',
           'url': 'https://www.tustinca.org/DocumentCenter/View/16394/-2025-Citywide-Engineering-and-Traffic-Study'},
          planlib_table('lakeelsinore_ets', 'City of Lake Elsinore', 'Lake Elsinore', 'Riverside', '065'),
          {'id': 'oxnard_ets', 'rows': oxnard_ets, 'mode': 'between', 'city': 'Oxnard', 'county': 'Ventura', 'fips': '111', 'agency': 'City of Oxnard',
           'license': 'Public record (agency report)', 'url': 'https://oxnard.gov/wp-content/uploads/Exhibit-A-2022-Engineering-and-Traffic-Survey.pdf'},
          {'id': 'placentia_ets', 'rows': placentia_ets, 'mode': 'between', 'city': 'Placentia', 'county': 'Orange', 'fips': '059', 'agency': 'City of Placentia',
           'license': 'Public record (agency report)', 'url': 'https://www.placentia.org/ArchiveCenter/ViewFile/Item/6508'},
          {'id': 'burbank_npp', 'rows': burbank_npp, 'mode': 'between', 'city': 'Burbank', 'county': 'Los Angeles', 'fips': '037', 'agency': 'City of Burbank',
           'license': 'Public record (agency report)',
           'url': 'https://www.burbankca.gov/documents/d/community-development/10032023-appendix-f_average-daily-traffic-and-speeds-intermediate-2022-001-1-pdf'}]

def main():
    raw, tiger, out = (pathlib.Path(a) for a in sys.argv[1:4]); out.mkdir(parents=True, exist_ok=True)
    places = gpd.read_file(tiger / 'tl_2025_06_place.zip', columns=['NAME', 'CLASSFP']).to_crs(3310)
    report = {}
    for T in TABLES:
        roads = gpd.read_file(tiger / f"tl_2025_06{T['fips']}_roads.zip", columns=['FULLNAME', 'MTFCC']).to_crs(3310)
        if T.get('city'):
            area = places[places.NAME == T['city']].geometry.union_all().buffer(500); roads = roads[roads.intersects(area)]
        roads = roads.copy(); roads['k'] = roads.FULLNAME.map(lambda n: norm(n) if n else ''); roads['b'] = roads.k.map(base)
        named = roads[roads.FULLNAME.notna()]
        def lines(name):
            for k in [norm(name)] + route(name):
                g = named[named.k == k]
                if g.empty: g = named[named.b == base(k)]
                if not g.empty: return g.geometry.union_all()
            return None
        rep = collections.Counter(); bad = []; feats = []
        def corners(a, b):
            x = a.intersection(b); pts = [g for g in getattr(x, 'geoms', [x]) if g.geom_type == 'Point'] if not x.is_empty else []
            if not pts:
                pa, pb = nearest_points(a, b)
                if pa.distance(pb) < 40: pts = [pa]
            return pts
        for r in T['rows'](raw):
            if T.get('mode') == 'between':
                ends = [re.sub(r'^(north|south|east|west|n|s|e|w)?\s*(ern)?\s*city\s+limits?\s*(at|@)?\s*', '', x.strip(), flags=re.I) for x in (r['from'], r['to'])]
                ends = [re.sub(r'\s*\(.*?\)', '', x).split('/')[0].strip() for x in ends]
                s, a, b = lines(r['street']), (lines(ends[0]) if ends[0] else None), (lines(ends[1]) if ends[1] else None)
                if s is None or a is None or b is None:
                    rep['street_not_found'] += 1; bad.append([r['street'], r['from'], r['to'], 'name not in TIGER']); continue
                best = None
                for p in corners(s, a):
                    for q in corners(s, b):
                        d = p.distance(q)
                        if 30 < d < 8000 and (best is None or d < best[0]): best = (d, p, q)
                if not best: rep['no_corner'] += 1; bad.append([r['street'], r['from'], r['to'], 'limits not found on street']); continue
                _, p, q = best; m = linemerge(s) if s.geom_type == 'MultiLineString' else s
                part = [g for g in getattr(m, 'geoms', [m]) if g.distance(p) < 15 and g.distance(q) < 15]
                if part:
                    g = min(part, key=lambda g: g.length); t1, t2 = sorted((g.project(p), g.project(q)))
                    line = substring(g, t1, t2)
                else:                                   # divided road or broken linework: take the street inside a corridor between the corners
                    d = p.distance(q); clip = s.intersection(LineString([p, q]).buffer(max(60, 0.15 * d), cap_style=2))
                    clip = linemerge(clip) if clip.geom_type == 'MultiLineString' else clip
                    if clip.is_empty or not (0.8 * d < clip.length < 2.3 * d + 200):
                        rep['split_street'] += 1; bad.append([r['street'], r['from'], r['to'], 'street broken between limits']); continue
                    line = clip
                if line.length > 2.3 * p.distance(q) + 200: rep['detour'] += 1; bad.append([r['street'], r['from'], r['to'], 'path between limits is not direct']); continue
                geo = gpd.GeoSeries([line], crs=3310).to_crs(4326).iloc[0]
                agency = re.sub(r',.*', '', T['agency'] or ('City of ' + T['city']))
                props = {'uid': r['id'], 'metric': r['metric'], 'location': f"{r['street']}, {r['from']} to {r['to']}", 'street': r['street'],
                         'from_limit': r['from'], 'to_limit': r['to'], 'city': T['city'], 'county': T['county'], 'agency': agency,
                         'volume': r['volume'], 'truck_aadt': None, 'truck_pct': None, 'p85_mph': r['p85'], 'posted_mph': r['posted'], 'direction': None,
                         'year': r['year'], 'date': r['date'], 'source_layer': T['id'], 'source_name': r['doc'], 'source_doc': r['record'],
                         'source_page': r['page'], 'source_url': T.get('url'), 'license': T['license'], 'observed_or_inferred': 'observed', 'also_in': [],
                         'location_method': 'Placed from report limits: street between its corners with both limit streets (TIGER 2025)',
                         'note': 'Report line: ' + (r['quote'] or '')[:200]}
                feats.append({'type': 'Feature', 'geometry': lines_only(geo.__geo_interface__), 'properties': props}); rep['placed'] += 1
                continue
            s, c = lines(r['street']), lines(r['cross'])
            if s is None or c is None: rep['street_not_found'] += 1; bad.append([r['street'], r['cross'], 'name not in TIGER']); continue
            x = s.intersection(c); pts = [g for g in getattr(x, 'geoms', [x]) if g.geom_type == 'Point'] if not x.is_empty else []
            if not pts:
                pa, pb = nearest_points(s, c)
                if pa.distance(pb) < 40: pts = [pa]
            spread = max((p.distance(q) for p in pts for q in pts), default=0)
            if not pts: rep['no_corner'] += 1; bad.append([r['street'], r['cross'], 'streets do not meet']); continue
            if spread > 250: rep['corner_ambiguous'] += 1; bad.append([r['street'], r['cross'], f'meet in {len(pts)} places']); continue
            P = pts[0]; m = linemerge(s) if s.geom_type == 'MultiLineString' else s
            g = min(getattr(m, 'geoms', [m]), key=lambda q: q.distance(P)); t = g.project(P)
            a, b = g.interpolate(max(0, t - 30)), g.interpolate(min(g.length, t + 30))
            dx, dy = b.x - a.x, b.y - a.y
            fwd = {'n': dy > 0, 's': dy < 0, 'e': dx > 0, 'w': dx < 0}[r['side']]
            ks = norm(r['street'])
            xs = []
            for i in roads.sindex.query(g.buffer(8)):
                row = roads.iloc[i]
                if row.k and (row.k == ks or row.b == base(ks)): continue
                if row.MTFCC not in ('S1100', 'S1200', 'S1400'): continue
                for e in (row.geometry.coords[0], row.geometry.coords[-1]):
                    q = Point(e)
                    if q.distance(g) < 8: xs.append(g.project(q))
            ahead = [u for u in xs if (u > t + 25 if fwd else u < t - 25)]
            stop = (min(ahead) if fwd else max(ahead)) if ahead else (g.length if fwd else 0)
            stop = min(stop, t + 400) if fwd else max(stop, t - 400)
            if abs(stop - t) < 25: rep['too_short'] += 1; bad.append([r['street'], r['cross'], 'street ends at corner']); continue
            line = substring(g, min(t, stop), max(t, stop))
            geo = gpd.GeoSeries([line], crs=3310).to_crs(4326).iloc[0]
            side = {'n': 'North', 's': 'South', 'e': 'East', 'w': 'West'}[r['side']]
            props = {'uid': r['id'], 'metric': 'ADT', 'location': f"{r['street']}, {side} of {r['cross']}", 'street': r['street'],
                     'from_limit': r['cross'], 'to_limit': None, 'city': T['city'] or 'Unincorporated', 'county': T['county'], 'agency': T['agency'],
                     'volume': r['volume'], 'truck_aadt': None, 'truck_pct': None, 'p85_mph': None, 'posted_mph': None, 'direction': None,
                     'year': r['year'], 'date': r['date'], 'source_layer': T['id'], 'source_name': T['name'], 'source_doc': None,
                     'source_page': None, 'source_url': T['url'], 'license': T['license'], 'observed_or_inferred': 'observed', 'also_in': [],
                     'location_method': f'Placed from agency text: street from its corner with {r["cross"]} to the next crossing road (TIGER 2025)',
                     'note': r.get('note')}
            feats.append({'type': 'Feature', 'geometry': lines_only(geo.__geo_interface__), 'properties': props}); rep['placed'] += 1
        (out / f"{T['id']}.geojson").write_text(json.dumps({'type': 'FeatureCollection', 'features': feats}))
        report[T['id']] = dict(rep, unplaced=bad); print(T['id'], dict(rep)); [print('  UNPLACED', b) for b in bad]
    (out / 'text-counts-report.json').write_text(json.dumps(report, indent=1))

if __name__ == '__main__':
    main()
