"""Screen LA City point observations against the published curb reference.

From the map-data checkout, with the same inputs and packages as la_inventory:
    git show 152d7d9b48a1587f18ccceaa65608c1c173f821a:data/basemap/2026-11-30/curb_face.pmtiles > curb_face.pmtiles
    python3 -B pipeline/assets/curb_alignment.py inputs curb_face.pmtiles work

Inspect work/curb-audit.json and work/curb-review.geojsonl.gz. Distances are
horizontal, unsigned, in EPSG:2229 US survey feet. They cannot establish
street side, grade, surveyed accuracy, missing physical curbs or visibility.
This tool never changes a coordinate. A review row is not a correction.
"""
import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path

import mapbox_vector_tile as mvt
import numpy as np
from pmtiles.reader import MmapSource, Reader, all_tiles
import shapely as sh
from shapely.geometry import shape

if __package__:
    from . import la_inventory as inv
else:
    import la_inventory as inv


# The manifest is pinned to the same immutable gh-pages revision as the points.
CURB_SHA = 'c5f066d0cfe77734f1d857ac2798bdac5801a1791a5d91df271ba4d57d716c52'
CURB_PATH = 'basemap/2026-11-30/curb_face.pmtiles'
SCREEN = {'sign_labeled', 'sign_review', 'bus_bench', 'bus_stop', 'catch_basin',
          'ev_charger', 'fire_hydrant', 'parking_meter', 'pedestrian_signal_equipment',
          'streetlight', 'traffic_signal_cabinet', 'utility_pole'}
# Heads may hang over travel lanes. A site is an intersection location, not a pole.
CONTEXT = {'traffic_signal_head', 'signal_site'}


def role(asset):
    if asset in CONTEXT:
        return 'context_only'
    if asset in SCREEN or asset.removesuffix('_review') in SCREEN:
        return 'screen'
    return 'excluded'


def land(path):
    data = json.loads(path.read_text())
    if (data.get('exceededTransferLimit') or
            data.get('crs', {}).get('properties', {}).get('name') != 'EPSG:2229'):
        raise ValueError('DPW polygons are truncated or use the wrong CRS')
    groups = defaultdict(list)
    for feature in data['features']:
        p = feature['properties']
        if p['FEAT_TYPE'] == 'Land':
            groups[p['CITY_NAME']].append(sh.make_valid(shape(feature['geometry'])))
    if inv.LA not in groups or len(groups) != 89:
        raise ValueError('Missing or changed DPW land roster')
    return {name: sh.union_all(parts) for name, parts in sorted(groups.items())}


def curb_index(path):
    """Index every maximum-zoom line part. Keep buffers for seam queries.

    Buffered copies here do not multiply observations. We take the minimum
    distance only, then use the first indexed part to break exact ties.
    """
    lines, refs, tiles = [], [], set()
    with path.open('rb') as fp:
        archive = MmapSource(fp)
        zoom = Reader(archive).header()['max_zoom']
        for (z, x, y), payload in all_tiles(archive):
            if z != zoom:
                continue
            layer = mvt.decode(gzip.decompress(payload) if payload[:2] == b'\x1f\x8b' else payload,
                               default_options={'y_coord_down': True}).get('curb_face')
            if not layer:
                continue
            extent = layer['extent']
            lengths, parts = [], []
            for i, feature in enumerate(layer['features']):
                geom, props = feature['geometry'], feature['properties']
                if geom['type'] not in ('LineString', 'MultiLineString'):
                    raise ValueError('Unexpected curb geometry')
                members = geom['coordinates'] if geom['type'] == 'MultiLineString' else [geom['coordinates']]
                for j, part in enumerate(members):
                    if len(part) < 2:
                        continue
                    lengths.append(len(part))
                    parts.extend(part)
                    refs.append((f'{z}/{x}/{y}:{i}:{j}', props.get('src_id') or props.get('id'),
                                 props.get('confid'), props.get('review')))
            if not parts:
                continue
            tiles.add((x, y))
            u, v = np.asarray(parts).T
            lon = (x + u / extent) / 2**z * 360 - 180
            lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y + v / extent) / 2**z))))
            east, north = inv.TO_LOCAL(lon, lat)
            if not np.all(np.isfinite([east, north])):
                raise ValueError('Invalid curb coordinates')
            indices = np.repeat(np.arange(len(lengths)), lengths)
            lines.extend(sh.linestrings(east, north, indices=indices))
    if not lines or len(lines) != len(refs):
        raise ValueError('No usable curb reference')
    return sh.STRtree(lines), refs, tiles, zoom


def nearest(tree, points, radius):
    """Return NaN and -1 for unmatched points, never fabricate a distance."""
    if not len(tree) or not math.isfinite(radius) or radius <= 0:
        raise ValueError('A nonempty reference and positive finite search radius are required')
    distances = np.full(len(points), np.nan)
    refs = np.full(len(points), -1, dtype=int)
    (row, ref), distance = tree.query_nearest(points, max_distance=radius, return_distance=True)
    if row.size:
        order = np.lexsort((ref, distance, row))
        first = order[np.r_[True, np.diff(row[order]) != 0]]
        distances[row[first]] = distance[first]
        refs[row[first]] = ref[first]
    return distances, refs


def partition(distances, threshold):
    missing = ~np.isfinite(distances)
    large = ~missing & (distances > threshold)
    return ~missing & ~large, large, missing


def summarize(values, threshold):
    counts = Counter()
    distances = np.asarray(values)
    within, large, missing = partition(distances, threshold)
    counts.update(total=len(values), within_screen_ft=int(within.sum()),
                  over_screen_with_reference=int(large.sum()), no_reference_in_radius=int(missing.sum()))
    if counts['total'] != sum(counts[k] for k in counts if k != 'total'):
        raise ValueError('Distance accounting mismatch')
    found = distances[~missing]
    report = dict(counts, matched=len(found), matched_quantiles_ft=None)
    if found.size:
        p = (25, 50, 75, 90, 95, 99, 100)
        report['matched_quantiles_ft'] = {
            f'p{q}': round(float(n), 3) for q, n in zip(p, np.percentile(found, p))
        }
    return report


def tile_at(lon, lat, z):
    return (math.floor((lon + 180) / 360 * 2**z),
            math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * 2**(z - 1)))


def check_batch(batch, filename, cities, reference, screen, radius, writer, totals, values, queue):
    tree, refs, tiles, zoom = reference
    ordinals, longitude, latitude, kinds = zip(*batch)
    lon, lat, kinds = np.asarray(longitude), np.asarray(latitude), np.asarray(kinds)
    x, y = inv.TO_LOCAL(lon, lat)
    if not np.all(np.isfinite([x, y])):
        raise ValueError('Invalid point coordinates')
    owners = inv.locate(cities, x, y)
    local = np.flatnonzero(owners == list(cities).index(inv.LA))
    totals.update(kinds[local].tolist())
    idx = np.array([j for j in local if role(kinds[j]) != 'excluded'], dtype=int)
    if not idx.size:
        return
    points = sh.points(x[idx], y[idx])
    distances, ref_ids = nearest(tree, points, radius)
    for kind in set(kinds[idx]):
        values[str(kind)].append(distances[kinds[idx] == kind])
    _, large, missing = partition(distances, screen)
    review = np.flatnonzero((large | missing) & np.array([role(k) == 'screen' for k in kinds[idx]]))
    matched = review[large[review]]
    targets = {}
    if matched.size:
        connectors = sh.shortest_line(points[matched], tree.geometries[ref_ids[matched]])
        foot = sh.get_point(connectors, -1)
        lng, phi = inv.TO_WORLD(sh.get_x(foot), sh.get_y(foot))
        targets = dict(zip(matched, zip(lng, phi)))
    for r in review:
        j = idx[r]
        asset = str(kinds[j])
        tile_exists = tile_at(lon[j], lat[j], zoom) in tiles
        if missing[r]:
            reason = 'no_curb_in_radius' if tile_exists else 'no_local_curb_tile'
        else:
            reason = 'offset_review'
        queue[asset][reason] += 1
        p = {'source': filename, 'point_ordinal': ordinals[j], 'asset_class': asset,
             'reason': reason, 'has_local_curb_tile': tile_exists, 'distance_ft': None}
        if large[r]:
            part, source_id, confidence, flagged = refs[ref_ids[r]]
            p.update(distance_ft=round(float(distances[r]), 4), curb_part=part,
                     curb_source_id=source_id, curb_confidence=confidence, curb_review=flagged,
                     curb_lon=round(float(targets[r][0]), 9), curb_lat=round(float(targets[r][1]), 9))
        feature = {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [lon[j], lat[j]]},
                   'properties': p}
        writer.write(json.dumps(feature, separators=(',', ':'), allow_nan=False).encode() + b'\n')


def run(inputs, curb, out, screen=15., radius=100., inventory=None):
    if not 0 <= screen < radius or not math.isfinite(radius):
        raise ValueError('Require 0 <= screening distance < finite reference radius')
    manifest = {}
    for path in (curb, inputs / 'geom1.geojson', *(inputs / f for f in inv.TILES)):
        if not path.is_file() or not path.stat().st_size:
            raise ValueError('Missing or empty input ' + path.name)
        uri = inv.REPO + CURB_PATH if path == curb else inv.URLS[path.name]
        manifest[path.name] = {'sha256': sha256(path.read_bytes()).hexdigest(), 'url': uri}
    if manifest[curb.name]['sha256'] != CURB_SHA:
        raise ValueError('Curb archive differs from the pinned LA curb manifest')
    lock = json.loads(Path(__file__).with_name('la-source-lock.json').read_text())
    for name in ('geom1.geojson', *inv.TILES):
        if any(manifest[name][key] != lock[name][key] for key in ('url', 'sha256')):
            raise ValueError('Source drift: reconcile la-source-lock.json before screening ' + name)
    cities = land(inputs / 'geom1.geojson')
    reference = curb_index(curb)
    _, refs, tiles, zoom = reference
    print(f'Curb reference: {len(refs)} line parts including buffers, {len(tiles)} tiles at z{zoom}', flush=True)
    out.mkdir(parents=True, exist_ok=True)
    output = out / 'curb-review.geojsonl.gz'
    stats, values, queue = defaultdict(Counter), defaultdict(list), defaultdict(Counter)
    totals = Counter()
    with gzip.GzipFile(output, mode='wb', compresslevel=5, mtime=0) as writer:
        for filename in inv.TILES:
            batch = []
            count = Counter()
            for n, point in enumerate(inv.tile_points(inputs / filename, stats[filename]), 1):
                batch.append((n, *point))
                if len(batch) == 30000:
                    check_batch(batch, filename, cities, reference, screen, radius, writer, count, values, queue)
                    batch.clear()
            if batch:
                check_batch(batch, filename, cities, reference, screen, radius, writer, count, values, queue)
            stats[filename]['los_angeles_city'] = sum(count.values())
            totals.update(count)
            print(filename, stats[filename], flush=True)

    if not totals or not values:
        raise ValueError('No local observations to screen')
    if inventory:
        submitted = json.loads(inventory.read_text())
        if submitted['sourceCommit'] != inv.EDITION:
            raise ValueError('Wrong inventory edition')
        expected = submitted['scopes']['city']['counts']
        if dict(totals) != {k: v for k, v in expected.items() if not k.startswith('socal_')}:
            raise ValueError('Check LA counts against the inventory before using this report')
    by_class = {}
    for kind, chunks in values.items():
        summary = summarize(np.concatenate(chunks), screen)
        if role(kind) == 'screen':
            rows = queue[kind]
            if (rows['offset_review'] != summary['over_screen_with_reference'] or
                    rows['no_curb_in_radius'] + rows['no_local_curb_tile'] != summary['no_reference_in_radius']):
                raise ValueError('Mismatch in review count for ' + kind)
        if summary['total'] != totals[kind]:
            raise ValueError('Missing distances for ' + kind)
        by_class[kind] = dict(summary, role=role(kind), review_rows=dict(queue.get(kind, {})))
    all_rows = sum(queue.values(), Counter())
    report = {
        'geography': 'City of Los Angeles, DPW Land only. Boundary and overlap points excluded.',
        'edition': inv.EDITION, 'inputs': manifest, 'source_checks': stats,
        'units': 'EPSG:2229 US survey feet', 'screen_ft': screen, 'search_radius_ft': radius,
        'reference': {'max_zoom': zoom, 'tiles': len(tiles), 'line_parts_including_buffers': len(refs),
                      'source': 'LA BOE 2014 imagery digitized 2017. CAD fitted and generalized for web display.',
                      'manifest': inv.REPO + 'basemap/2026-11-30/manifest.json'},
        'interpretation': [
            'Distance is the unsigned planar distance to the nearest mapped curb, regardless of street or level.',
            'Quantiles use only observations with a mapped curb inside the search radius.',
            'A missing reference can reflect mapping gaps or distance to a curb. Physical absence is unconfirmed.',
            'Check source imagery, date, grade separation, median placement, street side and mounting before editing.',
            'Signal heads and intersection sites are context only. An overhead head need not be at the curb.',
            'Some source points already have modeled offsets. Proximity does not independently verify field accuracy.'
        ],
        'la_point_observations': sum(totals.values()),
        'screened': sum(n for k, n in totals.items() if role(k) == 'screen'),
        'by_class': by_class, 'excluded': {k: n for k, n in totals.items() if role(k) == 'excluded'},
        'queue': {'file': output.name, 'sha256': sha256(output.read_bytes()).hexdigest(),
                  'rows': sum(all_rows.values()), 'reasons': dict(all_rows),
                  'point_ordinal': '1-based per archive in la_inventory.tile_points after tile-buffer removal.',
                  'curb_part': 'z/x/y:feature:part. Feature and part indices are zero-based in the curb_face tile.'}
    }
    (out / 'curb-audit.json').write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + '\n')
    print(report['screened'], report['queue'], flush=True)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('curb', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--screen-ft', type=float, default=15.)
    parser.add_argument('--radius-ft', type=float, default=100.)
    parser.add_argument('--inventory', type=Path, help='Check city totals against inventory.json')
    args = parser.parse_args()
    run(args.inputs, args.curb, args.output, args.screen_ft, args.radius_ft, args.inventory)
