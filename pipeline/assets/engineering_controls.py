"""Private LA approach search cues from the pinned pilot and LADOT point inventory.

All controls are hypotheses for inspection. A line number refers to the one-based
row of the locked intersection_control gzip. Head IDs are pilot tile locators,
not signal indications. The source date for LADOT is its download date. Never
use a cue as evidence of paint, a sign's current status, or a right of way.
"""
from collections import defaultdict
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re

from shapely.geometry import LineString, Point

from intersection_decisions import pinned
from la_corridor_review import IN, SIDE_FT
from placement import digest, file_digest, parse, require


MATCHES = '73f92185af69cd303333742d70d419de8a96ba8dfdd007ddd1c54cab5d62c121'
CONTROLS = 'socal_intersection_control.geojsonl.gz'
PHYSICAL = 'citywide_physical_assets.pmtiles'
SUFFIX = {'BL': 'BLVD', 'BOULEVARD': 'BLVD', 'AV': 'AVE', 'AVENUE': 'AVE',
          'STREET': 'ST', 'DRIVE': 'DR', 'ROAD': 'RD', 'WAY': 'WY', 'LANE': 'LN',
          'PLACE': 'PL', 'COURT': 'CT', 'TERRACE': 'TER', 'CIRCLE': 'CIR'}
TRAVEL = ('North', 'Northeast', 'East', 'Southeast', 'South', 'Southwest', 'West', 'Northwest')
SEARCH = {
    'stop': 'Verify the stop sign and controlled lanes. Check for a limit line and STOP legend, '
            'including possible absence. Measure any line relative to the crossing and curb.',
    'yield': 'Verify the yield movement and check for yield markings. Investigate any stop line separately.',
    'signal_context': 'Check which movements the signal serves. Inspect for a limit line only after '
                      'checking the approaching lanes and any separately controlled turn.',
    'mixed': 'Reconcile the controls by movement, including slip lanes. Inspect stop and yield markings separately.',
    'unknown': 'Establish approach control in the field or dated views. Check for unrecorded markings.',
}


def street(name):
    # Keep the street type and any explicit prefix. Do not truncate qualifiers
    # such as "E/O", frontage roads or an offset signal description.
    parts = name.upper().replace('.', '').split()
    prefix = parts.pop(0) if len(parts) > 2 and parts[0] in ('N', 'S', 'E', 'W') else ''
    if parts:
        parts[-1] = SUFFIX.get(parts[-1], parts[-1])
    return prefix, tuple(parts)


def agrees(left, right):
    a, x = street(left)
    b, y = street(right)
    return bool(x and x == y and not (a and b and a != b))


def pair_matches(names, primary, cross):
    return (not agrees(primary, cross) and any(agrees(primary, v) for v in names)
            and any(agrees(cross, v) for v in names))


def sign_candidates(p, pt, arms, legs, detail, reasons):
    """Face points outwards, opposite the movement in LADOT's tooltip."""
    label = p.get('tooltip', '').replace('\\n', '\n')
    m = re.fullmatch(r'(Stop|Yield) Sign\nFaces Traffic Going: ([A-Za-z]*)\n'
                     r'Primary Street: ([^\n]+)\nCross Street: ([^\n]+)', label)
    if not m or m[1] != p['control'] or p.get('sign_type') != {'Stop': 1, 'Yield': 2}.get(m[1]):
        reasons.add('sign_fields_conflict')
        return []
    direction, primary, cross = m[2], m[3].strip(), m[4].strip()
    face = p.get('face_direc')
    detail.update(primary=primary, cross=cross, travel=direction, face_deg=face)
    if not pair_matches([a['street'] for a in arms.values()], primary, cross):
        reasons.add('street_pair_unresolved')
    if (type(face) is not int or direction not in TRAVEL or
            face != (TRAVEL.index(direction)*45 + 180) % 360):
        reasons.add('direction_unresolved')
    if reasons:
        return []
    positions = {}
    for key, arm in arms.items():
        if not agrees(arm['street'], primary):
            continue
        # Half of an eight-direction bin. A boundary tie needs manual review.
        delta = abs((arm['bearing']-face+180) % 360-180)
        if delta >= 22.5:
            continue
        line = legs[key]
        at, off = line.project(pt), line.distance(pt)
        # Same search band and start/end exclusions as the pilot. No snapping.
        if 5 <= at < line.length and off <= SIDE_FT:
            positions[key] = dict(along_ft=round(at, 2), offset_ft=round(off, 2),
                                  bearing_error_deg=round(delta, 2))
    if len(positions) != 1:
        reasons.add('ambiguous_approach' if positions else 'no_matching_approach')
    detail['candidates'] = positions
    return list(positions)


def reconcile(graph, legs, rows, features):
    """Only a unique sign row with consistent street, direction and geometry can link."""
    owners = defaultdict(set)
    by_node = defaultdict(list)
    for node, _, group, key, kind, tag, distance in rows:
        if group == 'controls' or (group == 'signals' and kind == 'traffic_signal_head'):
            owners[group, key].add(node)
            by_node[node].append((group, key, kind, tag, distance))
    results = {}
    for node, record in graph['nodes'].items():
        arms = {k: graph['arms'][k] for k in record['legs']}
        flags = set()
        if record['kind'] != 'junction' or record['issues']:
            flags.add('topology_unresolved')
        heads, shared = [], []
        for group, key, _, _, _ in by_node[node]:
            if group == 'signals':
                (shared if len(owners[group,key]) > 1 else heads).append(key)
        if shared:
            flags.add('shared_signal_head')
        signals, nearby = [], []
        direct = defaultdict(list)
        for group, key, kind, tag, distance in by_node[node]:
            if group != 'controls':
                continue
            row = int(key)
            f = features[row]
            p = f['properties']
            require(f['geometry']['type'] == 'Point' and p['control'] == kind and
                    p['source_type'] == tag, 'Mismatched control row')
            detail = dict(row=row, source_id=p['source_id'], source_type=tag, kind=kind,
                          distance_ft=distance, source_date=p.get('source_date'), digest=digest(f))
            reasons = set()
            candidates = []
            if tag != 'agency' or p.get('agency') != 'LADOT' or p.get('city') != 'Los Angeles':
                reasons.add('unconfirmed_source')
            elif kind in ('Stop', 'Yield') and p['source_name'] == 'Stop and Yield Signs':
                pt = Point(*IN(*f['geometry']['coordinates']))
                candidates = sign_candidates(p, pt, arms, legs, detail, reasons)
            elif kind == 'Signal' and p['source_name'] == 'Signal Locations':
                primary, cross = p.get('st1') or '', p.get('st2') or ''
                detail.update(primary=primary, cross=cross)
                if not pair_matches([a['street'] for a in arms.values()], primary, cross):
                    reasons.add('street_pair_unresolved')
                if not heads:
                    reasons.add('no_unique_head')
            else:
                reasons.add('unconfirmed_source')
            if len(owners[group,key]) > 1:
                reasons.add('shared_control_row')
            if 'topology_unresolved' in flags:
                reasons.add('topology_unresolved')
            if not reasons:
                if kind == 'Signal':
                    signals.append(row)
                else:
                    direct[candidates[0]].append((row, kind.lower()))
            detail['flags'] = sorted(reasons)
            flags.update(reasons)
            nearby.append(detail)
        if heads and not signals:
            flags.add('heads_without_matched_signal')
        for key, arm in arms.items():
            cues = {kind for _, kind in direct[key]}
            notes = flags.copy()
            if signals:
                cues.add('signal_context')
                notes.add('indication_unknown')
            if len(cues) > 1:
                control = 'mixed'
                notes.add('reconcile_movements')
            else:
                control = next(iter(cues), 'unknown')
            if len(direct[key]) > 1:
                notes.add('multiple_sign_records')
            if control == 'unknown':
                notes.add('no_unique_control')
            fact = dict(node=node, control=control, flags=sorted(notes), complete=False,
                        outward_deg=arm['bearing'], inbound_deg=round((arm['bearing']+180) % 360, 2),
                        search=SEARCH[control], sign_rows=sorted(i for i,_ in direct[key]),
                        signal_rows=sorted(signals), head_ids=sorted(heads), shared_head_ids=sorted(shared),
                        nearby=sorted(nearby, key=lambda item:item['row']))
            fact['version'] = digest([MATCHES, arm['version'], key, fact])
            results[key] = fact
    require(set(results) == set(graph['arms']), 'Incomplete control coverage')
    return results


def audit(cache: Path, run: Path, graph: dict) -> dict:
    """Reconcile the pinned public guide and private pilot against locked source bytes."""
    require(digest(graph) == digest(pinned(run/'intersections/intersections.json')), 'Changed graph')
    pilot = run/'pilot'
    raw = (pilot/'matches.json').read_bytes()
    require(sha256(raw).hexdigest() == MATCHES, 'Changed pilot matches')
    rows = parse(raw)['rows']
    raw = (run/'public/corridors.json').read_bytes()
    require(sha256(raw).hexdigest() == graph['corridors'], 'Changed corridors')
    shape = (pilot/'legs.geojson').read_bytes()
    require(sha256(shape).hexdigest() == parse(raw)['legs_sha256'], 'Changed legs')
    legs = {f['properties']['id']: LineString([IN(*xy) for xy in f['geometry']['coordinates']])
            for f in parse(shape)['features']}
    require(set(legs) == set(graph['arms']), 'Changed approach set')
    lock = parse(Path(__file__).with_name('la-source-lock.json').read_bytes())
    raw = (cache/'inputs'/CONTROLS).read_bytes()
    require(sha256(raw).hexdigest() == lock[CONTROLS]['sha256'] and
            file_digest(cache/'inputs'/PHYSICAL) == lock[PHYSICAL]['sha256'], 'Changed control sources')
    needed = {int(row[3]) for row in rows if row[2] == 'controls'}
    with gzip.GzipFile(fileobj=BytesIO(raw), mode='rb') as f:
        features = {i:parse(line) for i,line in enumerate(f, 1) if i in needed}
    require(set(features) == needed, 'Missing control row')
    return reconcile(graph, legs, rows, features)
