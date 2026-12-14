#!/usr/bin/env python3
"""Check a bounded inventory against independently reviewed asset locations.

Input and evidence are private build inputs. Nothing here publishes a layer.
See PLACEMENT.md for the review contract and release boundaries.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

import pyproj
import shapely as sh
from shapely.geometry import shape

VERSION = 'sds-placement-v1'
CITY = 'Los Angeles'
EXCEPTION = 'Simi Valley'
UNINC = 'Unincorporated'
SCOPES = ('city', 'neighbors', 'county')
NAD = 'EPSG:2229'
WGS = 'EPSG:4326'
TO_FT = pyproj.Transformer.from_crs(WGS, NAD, always_xy=True).transform
TO_LL = pyproj.Transformer.from_crs(NAD, WGS, always_xy=True).transform
SHA = re.compile('[0-9a-f]{64}')
UNKNOWN = {'none', 'null', 'unknown', 'n/a', 'na', 'tbd', 'unspecified', '?', '-'}
GEOMETRIES = {'Point': 0, 'MultiPoint': 1, 'LineString': 1, 'MultiLineString': 2,
              'Polygon': 2, 'MultiPolygon': 3}
SITE_TYPES = {'signalized intersection', 'intersection', 'intersection control', 'signal site'}
PAINT = {'pavement_marking', 'crosswalk', 'curb_color', 'red_curb', 'limit_line', 'lane_line',
         'arrow', 'legend', 'bike_paint', 'bus_paint', 'yield_line', 'hatching', 'centerline'}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def encode(item):
    return json.dumps(item, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':')).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def distinct(pairs):
    row = {}
    for k, v in pairs:
        require(k not in row, 'duplicate_json_key')
        row[k] = v
    return row


def parse(raw):
    def reject(_):
        raise ValueError('nonfinite_number')
    return json.loads(raw, object_pairs_hook=distinct, parse_constant=reject)


def known(s):
    return isinstance(s, str) and bool(s.strip()) and s.strip().lower() not in UNKNOWN


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def day(s):
    require(isinstance(s, str) and re.fullmatch(r'\d{4}-\d\d-\d\d', s), 'invalid_date')
    return date.fromisoformat(s)


def valid_url(value):
    if not known(value):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname or ''
        _ = url.port
    except ValueError:
        return False
    return (url.scheme == 'https' and '.' in host and not url.username and not url.password
            and not url.query and not url.fragment and not any(c.isspace() for c in value)
            and host.split('.')[-1].isalpha() and not set(host.split('.')) &
            {'example', 'localhost', 'invalid', 'test', 'internal', 'local'})


def geometry(obj, crs=WGS):
    """Reject silent ring closure, dropped dimensions and swapped coordinate axes."""
    require(isinstance(obj, dict) and obj.get('type') in GEOMETRIES, 'geometry_type')
    require(crs in (WGS, NAD) and obj.get('crs', crs) == crs, 'crs')
    kind = obj['type']

    def walk(a, depth):
        require(isinstance(a, list) and a, 'empty_coordinates')
        if depth == 0:
            require(len(a) == 2 and all(number(c) for c in a), 'invalid_coordinate')
            if crs == WGS:
                require(-180 <= a[0] <= 180 and -90 <= a[1] <= 90, 'lon_lat')
            return
        if depth == 1 and kind.endswith('Polygon'):
            require(len(a) >= 4 and a[0] == a[-1], 'open_ring')
        for child in a:
            walk(child, depth - 1)

    walk(obj.get('coordinates'), GEOMETRIES[kind])
    g = shape(obj)
    require(not g.is_empty and g.is_valid and g.is_simple, 'invalid_shape')
    # Restrict this import to the regional operating envelope. This is a CRS
    # sanity check, never the jurisdiction test.
    ll = g if crs == WGS else sh.transform(g, TO_LL, interleaved=False)
    x0, y0, x1, y1 = ll.bounds
    require(-121 <= x0 <= x1 <= -114 and 32.4 <= y0 <= y1 <= 35.9, 'region_or_axes')
    ft = sh.transform(g, TO_FT, interleaved=False) if crs == WGS else g
    require(ft.is_valid and not ft.is_empty, 'projected_geometry')
    return ft


class Districts:
    """Full Land polygons including enclaves. Boundaries and splits are review cases."""
    def __init__(self, boundaries, scope, neighbors=None, adjacent_land=None):
        require(scope in SCOPES, 'invalid_scope')
        groups = defaultdict(list)
        for path, extra in ((boundaries, False), (adjacent_land, True)):
            if path is None:
                continue
            src = parse(Path(path).read_bytes())
            require(src.get('crs', {}).get('properties', {}).get('name') == NAD,
                    'boundaries_must_be_epsg2229')
            require(not src.get('exceededTransferLimit'), 'truncated_boundaries')
            for f in src['features']:
                p = f['properties']
                if extra:
                    require(p.get('CITY_NAME') == EXCEPTION or p.get('IN_OUT') == 'YES',
                            'adjacent_land_identity')
                    name = EXCEPTION
                else:
                    if p.get('FEAT_TYPE') != 'Land':
                        continue
                    name = p['CITY_NAME']
                g = shape(f['geometry'])
                require(known(name) and g.geom_type in ('Polygon', 'MultiPolygon')
                        and g.is_valid and not g.is_empty, 'invalid_land')
                groups[name].append(g)
        self.all = {name: sh.union_all(g) for name, g in groups.items()}
        require(CITY in self.all, 'missing_la_city')
        require(len(self.all.keys() - {EXCEPTION}) == 89 and UNINC in self.all, 'check_county_edition')
        if scope != 'city':
            require(neighbors and adjacent_land, 'need_neighbors_and_simi_valley')
            raw = parse(Path(neighbors).read_bytes())
            if isinstance(raw, dict):
                raw = raw.get('dpwLines', raw)
            require(isinstance(raw, (list, dict)), 'invalid_neighbors')
            near = set(raw) - {UNINC, CITY, EXCEPTION}
            require(len(near) == 27 and near <= self.all.keys() and EXCEPTION in self.all,
                    'check_neighbor_edition')
            self.active = near | {CITY, EXCEPTION} if scope == 'neighbors' else set(self.all) - {EXCEPTION}
        else:
            self.active = {CITY}
        self.names = sorted(self.all)
        self.tree = sh.STRtree([self.all[name] for name in self.names])
        for g in self.all.values():
            sh.prepare(g)

    def locate(self, g, radius=0):
        if radius:
            hits = [self.names[i] for i in self.tree.query(g, predicate='dwithin', distance=radius)]
        else:
            hits = [self.names[i] for i in self.tree.query(g)
                    if self.all[self.names[i]].intersects(g)]
        if not set(hits) & self.active:
            return None
        require(len(hits) == 1 and self.all[hits[0]].contains_properly(g)
                and (not radius or self.all[hits[0]].boundary.distance(g) > radius),
                'boundary_overlap_or_crossing')
        return hits[0]


def read_rows(source):
    with (gzip.open if str(source).endswith('.gz') else open)(source, 'rb') as stream:
        for line, raw in enumerate(stream, 1):
            try:
                row = parse(raw)
                key = digest(row)
            except (ValueError, UnicodeError, OverflowError):
                # Preserve immutable file digest + line number. Never re-emit
                # malformed input as a GeoJSON record.
                yield line, hashlib.sha256(raw).hexdigest(), None
            else:
                yield line, key, row


def source_identity(p):
    sid = p.get('source_id')
    if not (known(sid) or type(sid) is int):
        return None
    if not known(p.get('agency')) or not valid_url(p.get('source_url')):
        return None
    return (p['agency'], p['source_url'], str(sid))


def input_reasons(f, p, as_of):
    errors = []
    if not source_identity(p):
        errors.append('missing_source_identity')
    if not known(p.get('asset_type')) and not known(p.get('control')):
        errors.append('unclassified')
    try:
        require(day(p.get('source_date')) <= as_of, 'future_date')
    except ValueError:
        errors.append('source_date')
    if not known(p.get('license')):
        errors.append('missing_source_terms')
    fields = ('status', 'sgn_status', 'status_code', 'status_text', 'gisstatus')
    states = [str(p[k]).strip().lower() for k in fields if k in p]
    if p.get('asset_type') == 'mutcd_sign':
        if (str(p.get('status')).strip().lower() != 'active'
                or str(p.get('sgn_status')).strip().lower() != 'operating'):
            states.append('unconfirmed')
    if 'add_shelter_status' in p and not str(p['add_shelter_status']).startswith('Existing '):
        states.append(str(p['add_shelter_status']).lower())
    active = [s in ('active', 'operating', 'existing', 'operational', 'in service') for s in states]
    if not all(active):
        errors.append('lifecycle_conflict' if any(active) else 'lifecycle_unconfirmed')
    if any(re.search(r'\b(proposed|pending|future|planned|approved)\b', s) for s in states):
        errors.append('future_or_proposed')
    if any(re.search(r'\b(inactive|abandoned|removed|retired|deleted|superseded|eliminated|not operating|not operational)\b', s) for s in states):
        errors.append('retired_or_inactive')
    if any(re.search(r'\bservice[ -]?(connection|line)s?\b', str(p.get(k, '')).replace('_', ' '), re.I)
           for k in ('asset', 'asset_type', 'type', 'subtype', 'description', 'source_name')):
        errors.append('service_connection')
    if p.get('merged_records', 1) != 1 or p.get('conflict') or p.get('ambiguous'):
        errors.append('unresolved_identity')
    role = ' '.join(str(p.get(k, '')) for k in ('geometry_role', 'geometry_basis', 'location_method')).lower()
    if any(k in role for k in ('camera', 'sensor', 'photo', 'geocod', 'address', 'centroid', 'inferred')):
        errors.append('non_asset_position')
    if (str(p.get('asset', '')).lower() in SITE_TYPES or p.get('control')) and p.get('asset_type') in {
            'traffic_signal_head', 'traffic_signal_pole', 'traffic_signal_cabinet'}:
        errors.append('site_not_equipment')
    if p.get('asset_type') == 'mutcd_sign':
        code = str(p.get('sgn_code') or p.get('mutcd_code') or p.get('code') or '')
        if not known(code) or not any(c.isdigit() for c in code):
            errors.append('unread_panel')
    if p.get('asset_type') in {'traffic_signal_head', 'traffic_signal_pole', 'fire_hydrant',
                               'signpost', 'utility_pole', 'mutcd_sign'}:
        if f['geometry']['type'] != 'Point':
            errors.append('point_required')
    return errors


def curb_check(curb, point, error):
    """Evaluate side and offset from a reviewer-selected, directed curb segment."""
    require(isinstance(curb, dict) and point.geom_type == 'Point', 'curb_reference')
    require(known(curb.get('id')) and SHA.fullmatch(str(curb.get('edition_sha256', ''))),
            'curb_edition')
    line = geometry(curb['segment'])
    require(line.geom_type == 'LineString' and len(line.coords) == 2, 'curb_segment')
    station = line.project(point)
    require(0 < station < line.length, 'outside_curb_segment')
    (x, y), (u, v) = line.coords
    signed = ((u - x) * (point.y - y) - (v - y) * (point.x - x)) / line.length
    require(abs(signed) > error, 'ambiguous_curb_side')
    require(curb.get('side') == ('left' if signed > 0 else 'right'), 'wrong_curb_side')
    require(number(curb.get('offset_ft')) and curb['offset_ft'] >= 0
            and abs(abs(signed) - curb['offset_ft']) <= error, 'curb_offset')
    return round(abs(signed), 4)


def evidence_file(root, key):
    require(root and SHA.fullmatch(str(key)), 'evidence_id')
    path = Path(root) / key
    require(not path.is_symlink() and path.is_file() and path.stat().st_size
            and file_digest(path) == key, 'missing_or_changed_evidence')
    return path


def inspect_evidence(ev, path, asset_id):
    if ev['kind'] == 'survey':
        record = parse(path.read_bytes())
        require(record.get('type') == 'Feature' and record.get('id') == asset_id
                and record.get('geometry') == ev['geometry']
                and all(record['properties'].get(k) == ev[k]
                        for k in ('observed_on', 'error_ft', 'reference')), 'survey_mismatch')
        return
    from PIL import Image
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            im.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError('invalid_image') from exc
    require(known(ev.get('registration')), 'missing_image_registration')
    if 'sensor_geometry' in ev:
        sensor = geometry(ev['sensor_geometry'])
        require(sensor.geom_type == 'Point' and not sensor.equals(geometry(ev['geometry'])),
                'sensor_position')


def check_review(r, f, jurisdiction, regions, as_of, evidence_root, max_error_ft):
    """The trusted adjudication ledger is outside the observation stream."""
    p = f['properties']
    require(r.get('decision') == 'accept', 'not_approved')
    require(known(r.get('asset_id')) and known(r.get('reviewer')), 'review_identity')
    reviewed = day(r['reviewed_on'])
    require(day(p['source_date']) <= reviewed <= as_of <= day(r['valid_through']),
            'stale_or_future_review')
    require(known(r.get('publication_basis')) and r.get('publishable') is True,
            'no_publication_rights')
    require(r.get('identity_checked') is True and r.get('jurisdiction') == jurisdiction,
            'identity_or_jurisdiction')
    err = r.get('error_ft')
    require(number(max_error_ft) and number(err) and 0 < err <= max_error_ft, 'position_budget')
    require(r['final_geometry']['type'] == f['geometry']['type'], 'changed_geometry_type')
    final = geometry(r['final_geometry'])
    require(regions.locate(final, err) == jurisdiction, 'corrected_jurisdiction')
    require(r.get('method') in ('survey', 'paired_imagery'), 'unsupported_placement')
    require(known(r.get('rationale')), 'missing_rationale')
    seen, roles, references = set(), set(), set()
    for ev in r.get('evidence', []):
        role = ev.get('kind')
        require(role in ('survey', 'aerial', 'street', 'field') and ev.get('visibility') == 'clear'
                and ev.get('target') == 'asset', 'unusable_observation')
        require(day(ev['observed_on']) <= reviewed and known(ev.get('reference'))
                and known(ev.get('license')), 'observation_metadata')
        require(ev['sha256'] not in seen and ev['reference'] not in references,
                'reused_observation')
        inspect_evidence(ev, evidence_file(evidence_root, ev['sha256']), r['asset_id'])
        seen.add(ev['sha256'])
        references.add(ev['reference'])
        roles.add(role)
        measured = geometry(ev['geometry'])
        bound = ev.get('error_ft')
        require(measured.geom_type == final.geom_type and number(bound) and 0 < bound <= err,
                'observation_budget')
        # Same geometry family and full-shape comparison, not centroid agreement.
        allowance = err - bound
        if not measured.equals(final):
            require(allowance > 0 and measured.buffer(allowance).covers(final)
                    and final.buffer(allowance).covers(measured), 'conflicting_positions')
    if r['method'] == 'survey':
        require('survey' in roles, 'survey_required')
    else:
        require('aerial' in roles and roles & {'street', 'field'}, 'two_views_required')
    if p.get('asset_type') in PAINT:
        require('aerial' in roles and roles & {'street', 'field'}, 'paint_views_required')
    curb = r.get('curb')
    require(r.get('placement') in ('curbside', 'independent'), 'placement_context')
    if curb is not None or p.get('snapped') or r.get('placement') == 'curbside':
        require(r['placement'] == 'curbside', 'curb_reference')
        offset = curb_check(curb, final, err)
        ref = parse(evidence_file(evidence_root, curb['edition_sha256']).read_bytes())
        require(ref.get('type') == 'Feature' and ref.get('id') == curb['id']
                and ref.get('geometry') == curb['segment'], 'curb_mismatch')
    else:
        offset = None
    raw = geometry(f['geometry'], f.get('crs', p.get('crs', WGS)))
    result = {
        'asset_id': r['asset_id'], 'asset_type': p.get('asset_type') or 'intersection_control',
        'jurisdiction': jurisdiction, 'agency': p['agency'], 'source_id': str(p['source_id']),
        'source_url': p['source_url'], 'source_date': p['source_date'],
        'source_date_basis': p['source_date_basis'] if known(p.get('source_date_basis')) else 'unspecified',
        'publication_basis': r['publication_basis'], 'method': r['method'],
        'reviewed_on': r['reviewed_on'], 'valid_through': r['valid_through'],
        'error_ft': err, 'position_shift_ft': round(sh.hausdorff_distance(raw, final), 4),
        'observation_sha256': digest(f), 'review_sha256': digest(r),
        'geometry_role': 'control_site' if p.get('control') else 'reviewed_asset',
        'verification': 'placement_reviewed',
    }
    if offset is not None:
        result.update(curb_offset_ft=offset, curb_side=curb['side'], curb_id=curb['id'])
    for k in ('sgn_code', 'mutcd_code', 'code', 'control', 'facing', 'sgn_dir', 'maintainer'):
        if known(p.get(k)) or number(p.get(k)):
            result[k] = p[k]
    return {'type': 'Feature', 'geometry': {k: r['final_geometry'][k] for k in ('type', 'coordinates')},
            'properties': result}


def read_reviews(path):
    if path is None:
        return {}
    records = parse(Path(path).read_bytes())
    require(isinstance(records, dict) and all(SHA.fullmatch(k) and isinstance(v, dict)
                                               for k, v in records.items()), 'invalid_ledger')
    return records


def eligible_rows(source, reviews):
    """Preflight only reviewed keys so an unreviewed million-row feed stays bounded."""
    ids, duplicates, dates = {}, set(), {}
    if reviews:
        for _, key, f in read_rows(source):
            if key not in reviews:
                continue
            p = f.get('properties') if isinstance(f, dict) else None
            if not isinstance(p, dict):
                continue
            if key in ids:
                duplicates.add(key)
            ids[key] = source_identity(p)
            dates[key] = p.get('source_date')
        live = Counter(ident for key, ident in ids.items() if reviews[key].get('decision') == 'accept')
        for _, key, f in read_rows(source):
            # Unknown duplicates can occur before or after the accepted record.
            p = f.get('properties') if isinstance(f, dict) else None
            if key not in ids and isinstance(p, dict):
                ident = source_identity(p)
                if ident in live:
                    live[ident] += 1
        duplicates.update(key for key, ident in ids.items() if live[ident] > 1)
    assets = Counter(r['asset_id'] for r in reviews.values()
                     if r.get('decision') == 'accept' and known(r.get('asset_id')))
    duplicates.update(k for k, r in reviews.items()
                      if known(r.get('asset_id')) and assets[r['asset_id']] > 1)
    return duplicates, set(reviews) - ids.keys(), ids, dates


def verify_prior(prior, scope, hashes, as_of, max_error_ft, ledger):
    if scope == 'city':
        return True
    if not prior:
        return False
    path = Path(prior)
    data = parse(path.read_bytes())
    required = ('source', 'boundaries') + (('neighbors', 'adjacent_land') if scope == 'county' else ())
    valid = (data.get('version') == VERSION and data.get('scope') == SCOPES[SCOPES.index(scope)-1]
            and data.get('release_ready') is True and data.get('as_of') == as_of.isoformat()
            and data.get('max_error_ft') == max_error_ft and not data.get('reasons')
            and all(data['inputs'].get(k) == hashes[k] for k in required)
            and all(file_digest(path.parent / name) == data['outputs'].get(name)
                    for name in ('verified.geojsonl.gz', 'review.jsonl.gz', 'history.jsonl.gz')))
    if not valid:
        return False
    count = 0
    for _, _, f in read_rows(path.parent / 'verified.geojsonl.gz'):
        p = f['properties']
        if digest(ledger.get(p['observation_sha256'])) != p['review_sha256']:
            return False
        count += 1
    return 0 < count == data['counts']['verified']


def run(source, out, *, boundaries, scope='city', as_of, reviews=None, evidence_root=None,
        neighbors=None, max_error_ft=None, prior=None, adjacent_land=None):
    """Build one private candidate edition. The caller must honor release_ready."""
    out = Path(out)
    require(not out.exists(), 'output_exists')
    when = day(as_of)
    require(max_error_ft is None or (number(max_error_ft) and max_error_ft > 0), 'max_error_ft')
    files = dict(source=source, boundaries=boundaries, reviews=reviews, neighbors=neighbors,
                 adjacent_land=adjacent_land, prior=prior)
    hashes = {k: file_digest(v) for k, v in files.items() if v is not None}
    ledger = read_reviews(reviews)
    blocked_ids, orphans, identities, dates = eligible_rows(source, ledger)
    areas = Districts(boundaries, scope, neighbors, adjacent_land)
    prior_ok = verify_prior(prior, scope, hashes, when, max_error_ft, ledger)
    counts, reasons, by_type = Counter(), Counter(), Counter()
    verified_keys, replaced = set(), set()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as td:
        stage = Path(td) / 'placement'
        stage.mkdir()
        with ExitStack() as stack:
            def stream(name):
                return stack.enter_context(gzip.GzipFile(stage / name, 'wb', mtime=0))
            safe = stream('verified.geojsonl.gz')
            held = stream('review.jsonl.gz')
            log = stream('history.jsonl.gz')
            for n, key, f in read_rows(source):
                counts['input'] += 1
                r = ledger.get(key)
                issues = []
                town, final, status = None, None, None
                try:
                    require(isinstance(f, dict) and f.get('type') == 'Feature'
                            and isinstance(f.get('properties'), dict), 'invalid_feature')
                    p = f['properties']
                    crs = f.get('crs', p.get('crs', WGS))
                    require(p.get('crs', crs) == crs, 'mixed_crs')
                    units = 'degrees' if crs == WGS else 'us_survey_feet'
                    require(p.get('units', units) == units and f.get('units', units) == units,
                            'wrong_units')
                    town = areas.locate(geometry(f.get('geometry'), crs))
                    recorded = p.get('city')
                    if known(recorded):
                        recorded = recorded.strip()
                    if recorded == 'Unincorporated Los Angeles County':
                        recorded = UNINC
                    county = p.get('county')
                    if known(county):
                        county = county.strip().removesuffix(' County')
                    if not town:
                        require(recorded not in areas.active and not (scope == 'county' and county == CITY),
                                'claimed_inside')
                        status = 'outside'
                    else:
                        by_type[str(p.get('asset_type') or ('intersection_control' if p.get('control') else 'unknown'))] += 1
                        expected_county = 'Ventura' if town == EXCEPTION else CITY
                        if (known(recorded) and recorded != town) or (known(county) and county != expected_county):
                            issues.append('jurisdiction_conflict')
                        if key in blocked_ids:
                            issues.append('duplicate_identity')
                        if r and r.get('decision') == 'superseded':
                            newer = r.get('replaced_by')
                            require(known(r.get('reviewer')) and newer in ledger
                                    and ledger[newer].get('decision') == 'accept'
                                    and known(r.get('asset_id')) and r['asset_id'] == ledger[newer].get('asset_id')
                                    and identities[key] and identities[key] == identities.get(newer)
                                    and day(dates[key]) < day(dates[newer]) <= day(r['reviewed_on']) <= when,
                                    'invalid_replacement')
                            replaced.add(newer)
                            status = 'superseded'
                        else:
                            issues.extend(input_reasons(f, p, when))
                            if not r:
                                issues.append('unreviewed')
                            elif not issues:
                                final = check_review(r, f, town, areas, when, evidence_root, max_error_ft)
                                if not prior_ok:
                                    issues.append('prior_scope')
                                else:
                                    status = 'verified'
                except (ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError,
                        sh.errors.GEOSException, pyproj.exceptions.ProjError) as exc:
                    text = str(exc)
                    issues.append(text if isinstance(exc, ValueError) and re.fullmatch('[a-z_]+', text)
                                  else 'invalid_record')
                entry = {'row': n, 'observation_sha256': key, 'jurisdiction': town}
                if issues or not status:
                    status = 'review'
                    entry['reasons'] = sorted(set(issues or ['unknown_status']))
                    reasons.update(entry['reasons'])
                    held.write(encode(entry) + b'\n')
                if status == 'verified':
                    verified_keys.add(key)
                    safe.write(encode(final) + b'\n')
                counts[status] += 1
                if status != 'outside':
                    log.write(encode(dict(entry, status=status, source=f,
                                          review_sha256=digest(r) if r else None)) + b'\n')
        require(all(file_digest(v) == hashes[k] for k, v in files.items() if v is not None),
                'inputs_changed')
        reasons['unmatched_reviews'] += len(orphans)
        reasons['missing_replacements'] += len(replaced - verified_keys)
        if not prior_ok:
            reasons['prior_scope_required'] += 1
        reasons = +reasons
        totals = {k: counts[k] for k in ('input', 'outside', 'review', 'superseded', 'verified')}
        require(totals['input'] == sum(totals[k] for k in totals if k != 'input'), 'conservation')
        manifest = dict(version=VERSION, scope=scope, as_of=as_of, max_error_ft=max_error_ft,
                        inputs=hashes, counts=totals, reasons=dict(reasons), by_type=dict(by_type),
                        release_ready=(counts['verified'] > 0 and not reasons),
                        outputs={p.name: file_digest(p) for p in stage.iterdir()})
        (stage / 'manifest.json').write_bytes(encode(manifest) + b'\n')
        os.rename(stage, out)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('out')
    parser.add_argument('--boundaries', required=True)
    parser.add_argument('--as-of', required=True)
    parser.add_argument('--scope', choices=SCOPES, default='city')
    for name in ('neighbors', 'adjacent-land', 'reviews', 'evidence-root', 'prior'):
        parser.add_argument('--' + name)
    parser.add_argument('--max-error-ft', type=float)
    parser.add_argument('--release', action='store_true', help='Exit 2 unless all in-scope placements pass.')
    args = vars(parser.parse_args())
    strict = args.pop('release')
    result = run(**args)
    print(json.dumps(result, sort_keys=True))
    if strict and not result['release_ready']:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
