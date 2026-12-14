#!/usr/bin/env python3
"""Collapse repeated source observations, not nearby physical assets.

python3 pipeline/assets/dedupe_layers.py DIR [layer ids]

Input is fresh build_layers/fold_layers GeoJSON Lines and metadata. Only exact
replays of an identifiable point observation collapse. Two panels can share a
pole, two heads can share a signal and multiple stalls can share a meter.

For each collapsed set the surviving feature retains the complete input. The
review index records its original row numbers, SHA-256 and any fields added
here. Removing those fields reproduces the exact normalized input for each
occurrence. Nearby pairs are review leads, never a transitive merge rule.
"""
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import product
import gzip
import json
import math
from pathlib import Path
import re
import sys
import tempfile

FT = 0.3048
LAYERS = (
    'socal_parking_meters', 'socal_transit_stops', 'socal_signs',
    'socal_intersection_control', 'socal_street_trees', 'socal_street_lights',
    'socal_bus_shelters',
)
COMPASS = {'N': 0, 'NE': 45, 'E': 90, 'SE': 135, 'S': 180, 'SW': 225, 'W': 270, 'NW': 315}
MISSING = {'', 'N/A', 'NA', 'NULL', '<NULL>', 'NONE', 'UNK', 'UNKNOWN', 'UNREAD', 'UNSPECIFIED', '?'}
POLICY = 'exact-source-replay-v1'


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def text(value):
    return str(value).strip().upper()


def identifiable(layer, props):
    # An OBJECTID belongs to one source layer. Source names and proximity
    # alone cannot identify a panel or a record.
    if any(text(props.get(k)) in MISSING for k in ('agency', 'source_url', 'source_id')):
        return False
    if text(props['source_id']).split('/')[-1] in MISSING:
        return False
    if layer == 'socal_signs':
        code = text(props.get('sgn_code'))
        return (bool(re.fullmatch(r'[A-Z]{1,4}\d[A-Z0-9()./-]*', code))
                and text(props.get('sgn_dir')) in COMPASS)
    if layer == 'socal_intersection_control':
        return text(props.get('control')) not in MISSING
    return True


def xyz(lon, lat):
    """WGS84 surface point in metres. Chord distances at 45 m differ by <1 µm."""
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError('Expected WGS84 longitude and latitude')
    lon, lat = math.radians(lon), math.radians(lat)
    e2 = 6.6943799901413165e-3
    n = 6378137.0 / math.sqrt(1 - e2 * math.sin(lat)**2)
    return (n * math.cos(lat) * math.cos(lon), n * math.cos(lat) * math.sin(lon),
            n * (1 - e2) * math.sin(lat))


class Near:
    """Direct neighbours only, measured at the actual point latitude."""
    def __init__(self, metres):
        self.metres = metres
        self.cells = defaultdict(list)

    def key(self, pt):
        return tuple(math.floor(v / self.metres) for v in pt)

    def add(self, lon, lat, tag):
        pt = xyz(lon, lat)
        self.cells[self.key(pt)].append((pt, tag))

    def matches(self, lon, lat):
        pt = xyz(lon, lat)
        x, y, z = self.key(pt)
        for i, j, k in product((-1, 0, 1), repeat=3):
            for other, tag in self.cells.get((x+i, y+j, z+k), ()):
                distance = math.dist(pt, other)
                if distance <= self.metres:
                    yield distance, tag


class Review:
    """Separate deterministic, compressed audit trail. Never a tile input."""
    def __init__(self, directory, layer, kind):
        self.root = Path(directory)
        self.path = self.root / 'review' / f'{layer}.{kind}.jsonl.gz'
        self.stream = None
        self.count = 0

    def write(self, item):
        if self.stream is None:
            self.path.parent.mkdir(exist_ok=True)
            self.stream = gzip.GzipFile(self.path, mode='wb', mtime=0)
        self.stream.write(encode(item) + b'\n')
        self.count += 1

    def finish(self):
        if self.stream is None:
            self.path.unlink(missing_ok=True)  # stale output from a previous build
            return {'count': 0}
        self.stream.close()
        return {'count': self.count, 'file': self.path.relative_to(self.root).as_posix(),
                'sha256': checksum(self.path)}


def checksum(path):
    digest = sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def run(d, lid):
    root = Path(d)
    path = root / (lid + '.geojsonl')
    metadata = root / (lid + '.json')
    summary = json.loads(metadata.read_text(encoding='utf-8'))
    held = summary.get('control_review', {})
    if held.get('count') and checksum(root / held['file']) != held['sha256']:
        raise ValueError(f'{lid}: control review file changed, rebuild from source')
    previous = summary.get('duplicates')
    if previous:
        if previous.get('policy') != POLICY or previous.get('output_sha256') != checksum(path):
            raise ValueError(f'{lid}: rebuild from unmerged source observations before deduplication')
        for audit in ('replays', 'nearby_pairs'):
            item = previous[audit]
            if item['count'] and checksum(root / item['file']) != item['sha256']:
                raise ValueError(f'{lid}: review file changed, rebuild from source')
        return summary

    # Preserve stable source order. No distance test, arbitrary representative
    # or union-find operation participates in eliminating a row.
    seen, repeats, features = {}, {}, []
    records_in = 0
    with path.open(encoding='utf-8') as rows:
        for num, row in enumerate(rows, 1):
            feature = json.loads(row)
            props = feature['properties']
            records_in += 1
            if feature['geometry']['type'] == 'Point':
                xyz(*feature['geometry']['coordinates'][:2])
                if identifiable(lid, props):
                    digest = sha256(encode(feature)).digest()
                    if digest in seen:
                        idx, first = seen[digest]
                        repeats.setdefault(idx, [first]).append(num)
                        continue
                    seen[digest] = (len(features), num)
            features.append(feature)
    del seen
    replays = Review(d, lid, 'replays')
    pairs = Review(d, lid, 'nearby')
    grid = Near(3 * FT)
    neighbours, stacked = Counter(), set()
    for idx, feature in enumerate(features):
        if feature['geometry']['type'] != 'Point':
            continue
        x, y = feature['geometry']['coordinates'][:2]
        for metres, other in grid.matches(x, y):
            neighbours[idx] += 1
            neighbours[other] += 1
            if metres <= 0.5 * FT:
                stacked.update((idx, other))
            # Row numbers refer to the output before any tile simplification.
            pairs.write({'output_rows': [other + 1, idx + 1], 'distance_ft': round(metres / FT, 4)})
        grid.add(x, y, idx)
    del grid

    groups = {k: Counter() for k in ('county', 'city', 'control', 'agency', 'year', 'road_class')}
    geometries = Counter()
    facing = 0
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
        for idx, feature in enumerate(features):
            p = feature['properties']
            added = {}
            if idx in neighbours:
                added['colocated'] = neighbours[idx]
            if lid == 'socal_signs':
                direction = COMPASS.get(text(p.get('sgn_dir')))
                if direction is not None and 'facing' not in p:
                    added['facing'] = direction
                if 'facing' in p or 'facing' in added:
                    facing += 1
            if idx in repeats:
                added['merged_records'] = len(repeats[idx])
                added['merged_source_ids'] = str(p['source_id'])
                replays.write({'output_row': idx + 1, 'input_rows': repeats[idx],
                               'observation_sha256': sha256(encode(feature)).hexdigest(),
                               'added_fields': sorted(added)})
            if p.keys() & added.keys():
                raise ValueError(f'{lid}: input already contains reserved fields {p.keys() & added.keys()}')
            p.update(added)
            for key, counts in groups.items():
                if p.get(key) not in (None, ''):
                    counts[str(p[key])] += 1
            geometries[feature['geometry']['type']] += 1
            out.write(encode(feature) + b'\n')

    n_out = len(features)
    no_county = n_out - sum(groups['county'].values())
    if no_county:
        groups['county']['not placed in a county'] += no_county
    summary['count'] = n_out
    for key, counts in groups.items():
        if key == 'county' or 'by_' + key in summary:
            summary['by_' + key] = dict(counts.most_common())
    if 'geometry' in summary:
        summary['geometry'] = dict(geometries)
    if 'no_county' in summary:
        summary['no_county'] = no_county
    summary['duplicates'] = {
        'policy': POLICY, 'records_in': records_in, 'merged_away': records_in - n_out,
        'assets_with_merged_records': len(repeats),
        'merge_rule': 'Identical source-qualified point observation, including all attributes and geometry. '
                      'Sign code and compass direction required for signs. Proximity only flags review.',
        'kept_but_marked_colocated_within_3ft': len(neighbours), 'of_those_within_0.5ft': len(stacked),
        'share_within_3ft_after': round(len(neighbours) / max(n_out, 1), 4),
        'share_within_0.5ft_after': round(len(stacked) / max(n_out, 1), 4),
        'replays': replays.finish(), 'nearby_pairs': pairs.finish(),
        'row_reference': '1-based GeoJSON Lines. Source counts are before replay removal.',
        'output_sha256': checksum(Path(out.name)),
    }
    if lid == 'socal_signs':
        summary['facing'] = {'records_with_facing': facing,
                             'meaning': 'Existing facing preserved, otherwise degrees clockwise from north from sgn_dir'}
    Path(out.name).replace(path)
    metadata.write_text(json.dumps(summary, indent=1) + '\n', encoding='utf-8')
    print(f'{lid}: {records_in} input, {records_in - n_out} exact replays, {n_out} retained, '
          f'{len(neighbours)} with neighbours within 3 ft', flush=True)
    return summary


def main():
    root = Path(sys.argv[1])
    for lid in sys.argv[2:] or LAYERS:
        if lid in LAYERS and (root / (lid + '.geojsonl')).exists() and (root / (lid + '.json')).exists():
            run(root, lid)


if __name__ == '__main__':
    main()
