"""Build a private, non-publishing street review queue from archived SDS layers.

Run with --help. See marking_review.md for the source and evidence contracts.
A task is one directed approach and one inspection subject, never an asset count.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image
import mapbox_vector_tile
import numpy as np
from pmtiles.reader import MmapSource, Reader
from pyproj import Transformer
import shapely as sh
from shapely.geometry import shape

SNAPSHOT = '152d7d9b48a1587f18ccceaa65608c1c173f821a'
ROOT = f'https://github.com/StreetDesignStudio/streetdesign-map-data/tree/{SNAPSHOT}/data/basemap/'
ARCHIVES = {
    'arrows': ('2026-12-09-lane-arrows-r1/lane_arrows_la.pmtiles', 'f8eacf2b11b6c3ef08e4a847813329a1e06ac453f1f3e5de44fdb5776f51f3dd'),
    'withheld': ('2026-12-09-lane-arrows-r1/review_arrows_la.geojson', '4a40fdf2b4721e143c6b3318a995df44d14eee585ad8f7af77b4d39010fff76e'),
    'lines': ('2026-12-09-lane-lines-r3/lane_lines_la.pmtiles', '182dbbb18634a72ed323a35213cd35fcff96a688a7cc15bac6128befca732689'),
    'line_review': ('2026-12-09-lane-lines-r3/review_lane_lines_la.geojson', '6fb2690736b8eb5c8562986b2ae55057ad02e56b5596237e746113e9a2117f87'),
    'other': ('2026-12-06/pavement_markings.pmtiles', '409cbe9534b0befd12689e55ec604e0087e8257adb20471637051c881955a6d4'),
    'curb': ('2026-11-30/curb_face.pmtiles', 'c5f066d0cfe77734f1d857ac2798bdac5801a1791a5d91df271ba4d57d716c52'),
    'driveway': ('2026-12-06/driveways_90deg.pmtiles', 'f23a823121916364070f4a08df57e54028cf93bc98871ec61445b81281d06185'),
    'ramp': ('2026-12-06/curb_ramps_standardized.pmtiles', '5723181c211a242310f6e1cd0cec888aac26d388bbeeaa4b605cf011e1a0a6f5'),
    'red_curb': ('2026-12-08-redcurb-r2/red_curbs_la_curbline.pmtiles', '778cd7aed27fb22f6673a0b00a5d49184e47aa64973adc3f5e94571e8bed8273'),
}
# Search on BOTH sides of the directed leg, only over its longitudinal extent.
# This radius is a candidate retrieval parameter, never a prescribed width.
RADIUS_FT = 80
SUBJECTS = ('curb', 'driveway', 'ramp', 'red_curb', 'crosswalk', 'limit_line', 'lane_line',
            'centerline', 'arrow', 'legend', 'bike_paint', 'bus_paint', 'yield_line',
            'hatching', 'other_paint')
MANUAL = {'yield_line', 'hatching', 'other_paint'}
TO_FT = Transformer.from_crs(4326, 2229, always_xy=True).transform
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True).transform


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def digest(value):
    return sha256(packed(value).encode()).hexdigest()


def sources(root):
    for key, (name, expected) in ARCHIVES.items():
        file = root/name
        if sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError('Different or damaged edition: ' + name)
        yield key, file


def category(layer, p):
    """Assign the active edition of each class. Never mistake a route for paint."""
    kind = p.get('kind')
    if layer in ('ramp', 'driveway', 'curb'):
        return layer
    if layer == 'red_curb':
        return 'red_curb'
    if layer in ('withheld', 'arrows'):
        return 'arrow'
    if layer in ('lines', 'line_review'):
        if kind in ('solid_yellow', 'double_yellow', 'dashed_yellow'):
            return 'centerline'
        if kind == 'lane_line':
            return 'lane_line'
        raise ValueError('Unknown line kind: ' + str(kind))
    if kind in ('double_yellow', 'lane_line', 'mutcd_arrow', 'lane_dim', 'lane_dim_lbl',
                'curb_dim', 'curb_dim_lbl', 'slow_street'):
        return None  # superseded, dimension or traffic program
    return {'crosswalk': 'crosswalk', 'crosswalk_std': 'crosswalk', 'limit_line': 'limit_line',
            'pavement_legend': 'legend', 'bikeway': 'bike_paint', 'bus_lane': 'bus_paint'}[kind]


def review_flags(layer, p):
    flags = set(filter(None, str(p.get('qa_flags', '')).split(',')))
    basis = ' '.join(str(p.get(k, '')) for k in ('provenance', 'basis', 'verification', 'confid')).lower()
    if any(k in basis for k in ('reconstruct', 'estimate', 'inferred', 'rule')):
        flags.add('inferred')
    if any(k in basis for k in ('google', 'gsv')):
        flags.add('restricted_source')
    if layer in ('ramp', 'driveway'):
        flags.add('standardized')
    if layer == 'red_curb' and p.get('geom_basis') == 'curb_line':
        flags.add('curb_aligned')
    if p.get('kind') in ('bus_lane', 'bikeway'):
        flags.add('route_only')
    if layer == 'withheld':
        flags.update(('withheld', p['reason']))
    if p.get('kind_changed'):
        flags.add('arrow_direction_changed')
    if layer in ('arrows', 'lines', 'line_review'):
        flags.add('2020_aerial')
    return sorted(flags)


def read_legs(path, land):
    data = json.loads(path.read_bytes())
    if data.get('type') != 'FeatureCollection' or not data['features']:
        raise ValueError('Supply nonempty WGS84 directed legs')
    if 'crs' in data and not data['crs']['properties']['name'].endswith(('4326', 'CRS84')):
        raise ValueError('WGS84 required')
    out, identities = {}, set()
    # Only the line validity check tolerates rounding at CAMS boundary clips.
    extent = land.buffer(.25)
    sh.prepare(extent)
    for f in data['features']:
        p = f['properties']
        key, j = p['id'], p['junction_id']
        if p.get('kind') not in ('junction', 'candidate'):
            raise ValueError('Classify the junction before review')
        if not all(isinstance(s, str) and s.strip() for s in (key, j)) or key in out:
            raise ValueError('Missing or repeated leg ID: ' + str(key))
        line = sh.transform(shape(f['geometry']), TO_FT, interleaved=False)
        if (line.geom_type != 'LineString' or line.is_empty or not line.is_valid or
                not line.length or not line.is_simple or not extent.covers(line)):
            raise ValueError('Invalid or out-of-area leg: ' + key)
        identify = (j, sh.normalize(sh.set_precision(line, .01)).wkb)
        if identify in identities:
            raise ValueError('Repeated centerline in one junction: ' + key)
        identities.add(identify)
        out[key] = f, line
    return out


def city_land(path):
    raw = path.read_bytes()
    locked = json.loads(Path(__file__).with_name('la-source-lock.json').read_bytes())
    if sha256(raw).hexdigest() != locked['geom1.geojson']['sha256']:
        raise ValueError('Different DPW land edition')
    data = json.loads(raw)
    if not data['crs']['properties']['name'].endswith('2229') or data.get('exceededTransferLimit'):
        raise ValueError('Los Angeles County DPW land boundaries in EPSG:2229 required')
    polygons = [sh.make_valid(shape(f['geometry'])) for f in data['features']
                if f['properties']['CITY_NAME'] == 'Los Angeles' and f['properties']['FEAT_TYPE'] == 'Land']
    if not polygons:
        raise ValueError('Missing LA land polygon')
    land = sh.union_all(polygons)
    sh.prepare(land)
    return land


def tile_xy(lon, lat, zoom):
    n = 2 ** zoom
    return int((lon + 180.) * n / 360.), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * n / 2)


def decode_tile(reader, z, x, y):
    data = reader.get(z, x, y)
    if data is None:
        return
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    layers = mapbox_vector_tile.decode(data, default_options={'y_coord_down': True})
    for layer, features in layers.items():
        extent = features['extent']
        n = extent * (2**z)

        def convert(xs, ys):
            lon = 360. * (xs + extent*x)/n - 180.
            lat = np.degrees(np.arctan(np.sinh(math.pi * (1 - 2 * (ys + extent*y)/n))))
            return TO_FT(lon, lat)

        for i, f in enumerate(features['features']):
            g = shape(f['geometry'])
            # Ignore records located exclusively in an adjacent tile's buffer.
            a, b, c, d = g.bounds
            if a >= extent or b >= extent or c < 0 or d < 0:
                continue
            yield sh.transform(g, convert, interleaved=False), f['properties'], f'{z}/{x}/{y}/{layer}/{i}'


def candidates(path, zones):
    """Only fetch maximum zoom. Keep original tile addresses for independent checks."""
    with path.open('rb') as file:
        reader = Reader(MmapSource(file))
        z = reader.header()['max_zoom']
        tiles = set()
        for g in zones:
            west, south, east, north = sh.transform(g, TO_LL, interleaved=False).bounds
            a, b = tile_xy(west, north, z)
            c, d = tile_xy(east, south, z)
            tiles.update((x, y) for x in range(a, c+1) for y in range(b, d+1))
        for x, y in sorted(tiles):
            yield from decode_tile(reader, z, x, y)


def record_key(layer, geom, p):
    # True feature IDs take precedence over tile fragments. Missing IDs are
    # addressed by normalized geometry and attributes, not a proximity merge.
    if layer in ('arrows', 'withheld'):
        return f"arrow:{p['src_index']}"
    if layer == 'curb' and p.get('id'):
        return f"curb:{p['id']}:{p.get('part_no','')}"
    return layer + ':' + digest([sh.normalize(geom).wkb_hex, p])[:24]


def screen(index, fragments, zones):
    """Flag distinct source pairs at the actual conflict location within a leg.

    2D intersections of candidate drawings require review, including grade,
    time and tile cuts. No snapping or automatic duplicate merges here.
    """
    pairs = set()
    for i, parts in fragments.items():
        refs, geometries = zip(*parts)
        tree = sh.STRtree(geometries)
        for a, b in tree.query(geometries, predicate='intersects').T:
            if a >= b or refs[a] == refs[b]:
                continue
            left, right = sorted((refs[a], refs[b]))
            one, two = index[left]['subject'], index[right]['subject']
            subjects = {one, two}
            x, y = geometries[a], geometries[b]
            if one == two:
                # A common endpoint is normal. Shared drawing length may
                # indicate a duplicate record or a clipped tile fragment.
                flag = 'overlapping_records'
            elif subjects == {'ramp', 'driveway'}:
                flag = 'ramp_driveway_contact'
            elif ('curb' in subjects and subjects & {'centerline', 'lane_line', 'limit_line', 'crosswalk', 'arrow'}
                  and x.crosses(y)):
                flag = 'crosses_curb_reference'
            elif 'arrow' in subjects and subjects & {'lane_line', 'centerline'}:
                flag = 'line_arrow_contact'
            else:
                continue
            if (flag, left, right) in pairs:
                continue
            contact = x.intersection(y).intersection(zones[i])
            if contact.is_empty or (one == two and not contact.length and not x.equals(y)):
                continue
            pairs.add((flag, left, right))
    for flag, left, right in sorted(pairs):
        for key, related in ((left, right), (right, left)):
            row = index[key]
            row.setdefault('check_against', {}).setdefault(flag, []).append(related)
            row['flags'] = sorted(set(row['flags']) | {flag})
    return Counter(flag for flag, _, _ in pairs)


def collect(legs, files, land):
    # Nearby candidates outside LA City belong in a later pass.
    zones = [line.buffer(RADIUS_FT, cap_style='flat') for _, line in legs.values()]
    zones = [g if land.covers(g) else g.intersection(land) for g in zones]
    if any(g.is_empty or g.area == 0 for g in zones):
        raise ValueError('A leg has no LA City search area')
    tree = sh.STRtree(zones)
    keys = list(legs)
    index, bags, audits = {}, defaultdict(set), {}
    fragments = defaultdict(list)
    for layer, path in files.items():
        if layer in ('withheld', 'line_review'):
            features = json.loads(path.read_bytes())['features']
            counts = Counter(f['properties'].get('reason') or f['properties']['qa_flags'] for f in features)
            if layer == 'withheld' and len({f['properties']['src_index'] for f in features}) != len(features):
                raise ValueError('Repeated withheld arrow identity')
            audits[layer] = {'records': len(features), 'matched': 0, 'reasons': counts}
            # R3 review lines are the flagged subset of its PMTiles, never additive.
            if layer == 'line_review':
                continue
            records = ((sh.transform(shape(f['geometry']), TO_FT, interleaved=False),
                        f['properties'], f'src_index={f["properties"]["src_index"]}') for f in features)
        else:
            records = candidates(path, zones)
        for g, p, locator in records:
            subject = category(layer, p)
            if not subject:
                continue
            if g.is_empty or not g.is_valid:
                raise ValueError(f'Invalid archived candidate {layer}/{locator}')
            hits = tree.query(g, predicate='intersects')
            if not len(hits):
                continue
            if layer == 'withheld':
                audits[layer]['matched'] += 1
            key = record_key(layer, g, p)
            entry = index.setdefault(key, {'archive': layer, 'subject': subject, 'locators': [],
                                           'flags': review_flags(layer, p), 'attributes': p})
            if entry['archive'] != layer or entry['attributes'] != p:
                raise ValueError('Contradictory source key: ' + key)
            entry['locators'].append(locator)
            for i in hits:
                bags[keys[i], subject].add(key)
                fragments[i].append((key, g))
    # The R3 line review file is not spatially joined in addition to the PMTiles.
    audits['line_review'].pop('matched')
    audits['geometry_pairs'] = screen(index, fragments, zones)
    return index, bags, audits


# This code only checks a private review record. It never releases geometry.
# A derived footprint needs an independent geometry correction, even where
# the underlying source was a valid signal, parking rule or asset observation.
NEEDS_CORRECTION = {'withheld', 'restricted_source', 'standardized', 'inferred',
                    'route_only', 'curb_aligned'}
# NavigateLA 161 supplies a location point. A drawing attributed to that
# point has no agency-sourced stripe endpoints. Keep the old fingerprints
# stable and enforce this distinction when assessing a proposed decision.
POINT_SOURCE = 'authoritative_ladot_161'


def point_derived(record):
    return record.get('attributes', {}).get('provenance') == POINT_SOURCE


def needs_independent_geometry(record):
    return point_derived(record) or bool(NEEDS_CORRECTION.intersection(record['flags']))


PROVIDERS = {
    'overhead': {'image.gis.lacounty.gov', 'server.arcgisonline.com', 'wayback.maptiles.arcgis.com'},
    'street': {'graph.mapillary.com', 'api.kartaview.org'},
}


def tasks(legs, index, bags):
    for key, (f, _) in sorted(legs.items()):
        p = f['properties']
        for subject in SUBJECTS:
            refs = sorted(bags.get((key, subject), ()))
            flags = {flag for ref in refs for flag in index[ref]['flags']}
            if subject in MANUAL:
                flags.add('manual_search')
            task = {'task_id': key + '/' + subject, 'leg_id': key, 'junction_id': p['junction_id'],
                    'kind': subject, 'records': refs, 'flags': sorted(flags)}
            # A changed leg, source selection or processing edition invalidates
            # an earlier observation. Adding unrelated map labels does not.
            conflicts = [index[k].get('check_against', {}) for k in refs]
            task['fingerprint'] = digest([SNAPSHOT, RADIUS_FT, task, f['geometry'], p.get('source_id'), conflicts])
            yield task


def filled(x):
    return isinstance(x, str) and bool(x.strip()) and x.strip().lower() not in {
        '-', '?', 'unknown', 'n/a', 'none', 'tbd', 'pending', 'unsure',
    }


@lru_cache(maxsize=128)
def checked_image(path, expected, modified_ns):
    if sha256(path.read_bytes()).hexdigest() != expected:
        return False
    with Image.open(path) as image:
        image.verify()
    with Image.open(path) as image:
        image.load()
        # Reject obvious placeholder tiles. Resolution and legibility are
        # separate observations a human has to record for each inspection.
        low, high = image.convert('L').getextrema()
        return high > low


def capture_ok(capture, view, root, earliest, inspected):
    if not isinstance(capture, dict):
        return False
    if capture.get('licensed_for_inventory') is not True or not all(
            filled(capture.get(k)) for k in ('license', 'source', 'captured', 'file', 'sha256')):
        return False
    try:
        source = urlparse(capture['source'])
        if (source.username or source.password or source.query or source.fragment or
                not source.path.strip('/') or not (
                    source.scheme == 'https' and source.hostname in PROVIDERS[view] or
                    source.scheme == 'owned' and source.hostname == view)):
            return False
        if any(x in capture['source'].lower() for x in
               ('google', 'gstatic', 'ggpht', 'streetview', 'landcover')):
            return False
        if not earliest <= date.fromisoformat(capture['captured']) <= inspected:
            return False
        path = (root / capture['file']).resolve(strict=True)
        return (path.is_relative_to(root.resolve()) and path.is_file() and
                checked_image(path, capture['sha256'], path.stat().st_mtime_ns))
    except (ValueError, OSError, RuntimeError, SyntaxError, Image.DecompressionBombError):
        return False


def blockers(task, index, review, root, earliest, as_of):
    """Explicit per-view observations. Null or contradictory facts stay open."""
    if review is None:
        return ['not_inspected']
    if task['fingerprint'] != review.get('fingerprint'):
        return ['changed_input']
    if not filled(review.get('reviewer')) or not filled(review.get('notes')):
        return ['missing_review_record']
    try:
        inspected = date.fromisoformat(review['inspected'])
        if not earliest <= inspected <= as_of:
            return ['invalid_review_date']
    except (ValueError, KeyError, TypeError):
        return ['invalid_review_date']
    reasons = []
    if review.get('uncertain') is not False:
        reasons.append('field_uncertain')
    if review.get('omissions_checked') is not True:
        reasons.append('omissions_unchecked')
    hashes, counts = set(), []
    for name in PROVIDERS:
        view = review.get(name)
        if (not isinstance(view, dict) or view.get('full_leg_clear') is not True or
                type(view.get('count')) is not int or view['count'] < 0 or
                not filled(view.get('details')) or not isinstance(view.get('captures'), list)
                or not view['captures']):
            reasons.append('incomplete_' + name)
            continue
        counts.append(view['count'])
        for capture in view['captures']:
            if not capture_ok(capture, name, root, earliest, inspected):
                reasons.append('unusable_' + name)
            elif capture['sha256'] in hashes:
                reasons.append('repeated_image')
            else:
                hashes.add(capture['sha256'])
    decisions = review.get('decisions')
    if (not isinstance(decisions, dict) or set(decisions) != set(task['records']) or
            any(v not in ('confirm', 'reject', 'other_leg', 'duplicate') for v in decisions.values())):
        return reasons + ['unresolved_records']
    yes = [k for k, v in decisions.items() if v == 'confirm']
    if any(needs_independent_geometry(index[k]) for k in yes):
        reasons.append('independent_geometry_required')
    if yes and review.get('geometry_checked') is not True:
        reasons.append('geometry_unchecked')
    if any(index[k].get('check_against') for k in yes) and not filled(review.get('conflict_resolution')):
        reasons.append('drawing_conflict_unresolved')
    if 'duplicate' in decisions.values() and not yes:
        reasons.append('unresolved_duplicate')
    if len(counts) == 2 and counts[0] != counts[1]:
        reasons.append('views_disagree')
    if any(n != len(yes) for n in counts):
        reasons.append('omission_or_count_conflict')
    return sorted(set(reasons))


def assess(rows, index, reviews, root, earliest, as_of, *, context=None):
    claimed = defaultdict(list)
    referrals = []
    extra = set(reviews)
    for task in rows:
        key = task['task_id']
        extra.discard(key)
        review = reviews.get(key)
        task['holds'] = blockers(task, index, review, root, earliest, as_of)
        if context:
            context(task,review)
        if review and review.get('fingerprint') == task['fingerprint']:
            actions = review.get('decisions')
            if isinstance(actions, dict):
                for k in task['records']:
                    if actions.get(k) == 'confirm':
                        claimed[k].append(task)
                    elif actions.get(k) == 'other_leg':
                        referrals.append((k, task))
    if extra:
        raise ValueError('Unknown review task: ' + min(extra))
    for key, claims in claimed.items():
        duplicates = index[key].get('check_against', {}).get('overlapping_records', [])
        if any(ref in claimed for ref in duplicates):
            for task in claims:
                if 'overlapping_claims' not in task['holds']:
                    task['holds'].append('overlapping_claims')
        if len(claims) > 1:
            for task in claims:
                if 'claimed_on_multiple_legs' not in task['holds']:
                    task['holds'].append('claimed_on_multiple_legs')
    # Propagate failed referrals until every remaining owner also passed.
    changed = True
    while changed:
        changed = False
        for key, task in referrals:
            if len(claimed[key]) != 1 or claimed[key][0]['holds']:
                if 'unresolved_other_leg' not in task['holds']:
                    task['holds'].append('unresolved_other_leg')
                    changed = True


def totals():
    return dict(tasks=0, reviewed=0, held=0, with_records=0, without_records=0)


def report(legs, rows, audits, as_of):
    by_kind = {k: totals() for k in SUBJECTS}
    by_leg = {k: totals() for k in legs}
    by_junction = {}
    for f, _ in legs.values():
        j = f['properties']['junction_id']
        by_junction.setdefault(j, dict(totals(), legs=0))['legs'] += 1
    summary = dict(totals(), version=1, scope='la_city', as_of=str(as_of), legs=len(legs),
                   by_kind=by_kind, by_junction=by_junction, archive_audit=audits,
                   holds=Counter(), release_authorized=False)
    for t in rows:
        for group in (summary, by_kind[t['kind']], by_junction[t['junction_id']], by_leg[t['leg_id']]):
            group['tasks'] += 1
            group['held' if t['holds'] else 'reviewed'] += 1
            group['with_records' if t['records'] else 'without_records'] += 1
        summary['holds'].update(t['holds'])
    features = [dict(f, properties=dict(f['properties'], **by_leg[k])) for k, (f, _) in legs.items()]
    return summary, dict(type='FeatureCollection', features=features)


def load_reviews(path):
    reviews = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r['task_id'] in reviews:
            raise ValueError('Repeated review: ' + r['task_id'])
        reviews[r['task_id']] = r
    return reviews


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--legs', type=Path, required=True, help='Directed WGS84 junction and candidate lines')
    parser.add_argument('--land', type=Path, required=True, help='DPW layer 1 Land GeoJSON, EPSG:2229')
    parser.add_argument('--archive', type=Path, required=True, help='Pinned data/basemap directory')
    parser.add_argument('--out', type=Path, required=True, help='Private output directory')
    parser.add_argument('--as-of', type=date.fromisoformat, required=True)
    parser.add_argument('--reviews', type=Path, help='Inspector JSONL')
    parser.add_argument('--evidence-dir', type=Path, help='Private local capture directory')
    parser.add_argument('--earliest-capture', type=date.fromisoformat, help='Earliest permitted image date')
    parser.add_argument('--require-reviewed', action='store_true', help='Exit 2 if any tasks are held')
    args = parser.parse_args(argv)
    if args.reviews and (not args.evidence_dir or not args.evidence_dir.is_dir() or
                         not args.earliest_capture or args.earliest_capture > args.as_of):
        parser.error('Provide an evidence directory and valid earliest capture date with reviews')
    reviews = load_reviews(args.reviews) if args.reviews else {}
    land = city_land(args.land)
    all_legs = read_legs(args.legs, land)
    legs = {k: v for k, v in all_legs.items() if v[0]['properties']['kind'] == 'junction'}
    if not legs:
        parser.error('No primary network junction legs')
    index, bags, audit = collect(legs, dict(sources(args.archive)), land)
    rows = list(tasks(legs, index, bags))
    assess(rows, index, reviews, args.evidence_dir, args.earliest_capture, args.as_of)
    summary, geo = report(legs, rows, audit, args.as_of)
    summary['excluded_candidate_legs'] = len(all_legs) - len(legs)
    summary['archive_records'] = Counter(r['archive'] for r in index.values())
    summary['snapshot'] = SNAPSHOT
    summary['earliest_capture'] = str(args.earliest_capture) if args.earliest_capture else None
    manifest = {'sources': {k: {'url': ROOT + n, 'sha256': h} for k, (n, h) in ARCHIVES.items()},
                'legs_sha256': sha256(args.legs.read_bytes()).hexdigest(),
                'land_sha256': sha256(args.land.read_bytes()).hexdigest(),
                'search_ft': RADIUS_FT, 'projected_crs': 'EPSG:2229', 'legs_crs': 'EPSG:4326',
                'use': 'Private inspection only. Verify rights before any reuse.'}
    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in [('review-manifest.json', manifest), ('review-legs.geojson', geo),
                       ('review-sources.json', index), ('review-summary.json', summary)]:
        (args.out/name).write_text(packed(data) + '\n', encoding='utf-8')
    with (args.out/'review-queue.jsonl').open('w', encoding='utf-8') as fp:
        for t in rows:
            fp.write(packed(t) + '\n')
    print(packed({k: v for k, v in summary.items() if not k.startswith('by_')}))
    return 2 if args.require_reviewed and summary['held'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
