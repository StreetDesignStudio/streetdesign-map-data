"""Private LA midblock inspection queue. Never issues geometry or placement approval.

Run with the pinned intersections.json, a NEW private output file and --as-of.
An empty ledger holds every path. For actual inspections, provide an independent
reviewer's protected JSONL file and its digest from a separate trusted channel.
The digest checks integrity, not the reviewer's identity. Browser drafts are
never a ledger. One current decision per arm, bound to its exact source version.
See test_intersections.py for a synthetic example of the input structure.

Stationing follows the CAMS guide outward. Capture intervals refer to visible
sections of that guide, not camera coordinates. Record WGS84 endpoints to eight
decimals. Both views must cover the entire transition, including any taper.
Each view includes a separately observed lane count and lines in the same
outward convention as the target. An empty list records observed absence.
The reviewer checks imagery rights, registration, dates, connectivity, assets,
omissions and visibility. The CLI checks their records and images, not whether
the assertions are true. Tolerances must be supplied for each actual project.

--prior is only for reporting invalidation. Never reuse prior eligibility.
Always rebuild with the complete current ledger and inspect the midblock itself
before drawing. A missing or unsuccessful new run gives no usable result.
"""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import math
from pathlib import Path
import sys

from pyproj import Geod

import marking_review as paint
from placement import day, digest, encode, parse, require

PIN = Path(__file__).with_name('intersection-index.sha256')
PATTERNS = ('solid_white', 'broken_white', 'solid_yellow', 'broken_yellow',
            'double_yellow', 'edge_line', 'bike_buffer', 'bus_lane', 'other')
TARGET = {'type', 'id', 'leg', 'xy', 'category', 'version', 'path', 'station_ft', 'lanes', 'lines'}
GEOD = Geod(ellps='WGS84')
SCHEMA = 'sds.midblock-inspection.v1'


def pinned(path):
    raw = Path(path).read_bytes()
    require(sha256(raw).hexdigest() == PIN.read_text().split()[0], 'Changed intersection index')
    network = parse(raw)
    require(network['schema'] == 1 and network['releaseAuthorized'] is False and
            network['source'] == paint.SNAPSHOT, 'Unknown review edition')
    return network


def finite(x):
    # bool is an int subclass, and arbitrary JSON integers can overflow float().
    return type(x) in (int, float) and abs(x) <= sys.float_info.max


def point(xy):
    return (isinstance(xy, list) and len(xy) == 2 and all(map(finite, xy))
            and -180 <= xy[0] <= 180 and -90 <= xy[1] <= 90)


def validate_transition(t, network):
    """Validate a draft or ledger target. Incomplete drafts never resolve an arm."""
    require(isinstance(t, dict) and set(t) == TARGET and t['type'] == 'transition',
            'Unexpected transition fields')
    for field, table in [('id', 'nodes'), ('leg', 'arms'), ('path', 'paths')]:
        require(isinstance(t[field], str) and t[field] in network[table], 'Unknown transition owner')
    node, arm, path = (network['nodes'][t['id']], network['arms'][t['leg']], network['paths'][t['path']])
    require(point(t['xy']) and node['xy'] == t['xy'] and arm['node'] == t['id']
            and t['leg'] in node['legs'] and arm['paths'] == [t['path']]
            and path['ends'].count(t['leg']) == 1 and arm['version'] == t['version'],
            'Stale or mismatched approach')
    candidate = node['kind'] == 'candidate'
    require(node['kind'] in ('junction', 'candidate') and
            t['category'] == ('topology' if candidate else 'transition'), 'Wrong transition category')
    ft, lanes, lines = t['station_ft'], t['lanes'], t['lines']
    require(isinstance(lines, list), 'Missing line list')
    if ft is None:
        require(lanes is None and not lines, 'A profile needs a measured station')
        return
    require(not candidate and finite(ft) and 0 <= ft <= path['ft'], 'Outside approach or crossing held')
    require(lanes is None or (type(lanes) is int and lanes >= 0), 'Invalid lane count')
    validate_lines(lines)


def validate_lines(lines):
    offsets = set()
    for line in lines:
        require(isinstance(line, dict) and set(line) == {'pattern', 'offset_ft', 'heading_deg'}
                and line['pattern'] in PATTERNS and finite(line['heading_deg'])
                and 0 <= line['heading_deg'] < 360 and finite(line['offset_ft'])
                and line['offset_ft'] not in offsets, 'Invalid or coincident marking')
        offsets.add(line['offset_ft'])


def station(path, leg, ft):
    """Guide location and outward tangent in true degrees, including reversed arms."""
    pts = path['trace']
    if path['ends'][1] == leg:
        pts = [(x, y, path['ft']-s) for x, y, s in reversed(pts)]
    for (x, y, a), (u, v, b) in zip(pts, pts[1:]):
        if a <= ft <= b and b > a:
            d = (ft-a)/(b-a)
            return [x+d*(u-x), y+d*(v-y)], GEOD.inv(x, y, u, v)[0] % 360
    raise ValueError('Station has no source geometry')


def angle(a, b):
    return (a-b+180) % 360 - 180


def evidence(t, path, row, root, earliest, inspected, offset, heading):
    """Reject duplicate images, holes in coverage and views of a different arm."""
    used = set()
    for name in ('overhead', 'street'):
        view = row.get(name)
        if (not isinstance(view, dict) or view.get('full_transition_clear') is not True
                or not paint.filled(view.get('registration')) or not paint.filled(view.get('details'))
                or type(view.get('lanes')) is not int or view['lanes'] != t['lanes']
                or not isinstance(view.get('lines'), list) or len(view['lines']) != len(t['lines'])
                or not isinstance(view.get('captures'), list) or not view['captures']):
            return 'incomplete_'+name
        validate_lines(view['lines'])
        for claim, observed in zip(ordered(t), ordered(view)):
            if (claim['pattern'] != observed['pattern']
                    or abs(claim['offset_ft']-observed['offset_ft']) > offset
                    or abs(angle(claim['heading_deg'], observed['heading_deg'])) > heading):
                return 'view_conflict'
        spans = []
        for image in view['captures']:
            if (not isinstance(image, dict) or not paint.capture_ok(image, name, root, earliest, inspected)
                    or image['sha256'] in used or image['source'] in used):
                return 'invalid_'+name
            day(image['captured'])
            used.update([image['sha256'], image['source']])
            a, b = image.get('start_ft'), image.get('end_ft')
            if not (finite(a) and finite(b) and 0 <= a < b <= path['ft']):
                return 'invalid_span'
            for s, field in [(a, 'start_xy'), (b, 'end_xy')]:
                xy = image.get(field)
                if not point(xy) or math.dist(xy, station(path, t['leg'], s)[0]) > 1e-8:
                    return 'wrong_location'
            spans.append((a, b))
        covered = 0
        for a, b in sorted(spans):
            if a > covered:
                break
            covered = max(covered, b)
        if covered < t['station_ft']:
            return 'coverage_gap'
    return None


def ordered(t):
    return sorted(t['lines'], key=lambda m: m['offset_ft'])


def arm_hold(row, network, root, earliest, as_of, offset, heading):
    t = row['target']
    if row.get('decision') != 'resolved':
        return 'unresolved'
    if (t['category'] != 'transition' or t['station_ft'] is None or t['station_ft'] <= 0
            or not t['lanes'] or any(line['pattern'] == 'other' for line in t['lines'])):
        return 'incomplete_profile'
    if (row.get('uncertain') is not False or not all(row.get(k) is True for k in
            ('geometry_checked', 'omissions_checked', 'connections_checked', 'assets_checked',
             'transition_complete'))):
        return 'unresolved_checks'
    if (not all(paint.filled(row.get(k)) for k in ('inspector', 'reviewer', 'notes'))
            or row['inspector'].strip().casefold() == row['reviewer'].strip().casefold()):
        return 'independent_review_missing'
    inspected, reviewed = day(row.get('inspected')), day(row.get('reviewed'))
    if not earliest <= inspected <= reviewed <= as_of:
        return 'review_date'
    path = network['paths'][t['path']]
    tangent = station(path, t['leg'], t['station_ft'])[1]
    if any(abs(angle(m['heading_deg'], tangent)) > heading for m in t['lines']):
        return 'heading_conflict'
    return evidence(t, path, row, root, earliest, inspected, offset, heading)


def compatible(left, right, path, offset, heading):
    """Look outward from each end. Reverse order and right-positive offset at end B."""
    if left['lanes'] != right['lanes'] or len(left['lines']) != len(right['lines']):
        return False
    ta, tb = (station(path, t['leg'], t['station_ft'])[1] for t in (left, right))
    for a, b in zip(ordered(left), reversed(ordered(right))):
        if (a['pattern'] != b['pattern'] or abs(a['offset_ft']+b['offset_ft']) > offset
                or abs(angle(a['heading_deg']-ta, b['heading_deg']-tb)) > heading):
            return False
    return True


def queue(network, rows, *, as_of, root=None, earliest=None, offset=None, heading=None, prior=None):
    """No path can become eligible from a prior run, a draft or a single arm."""
    arms, paths, nodes = network['arms'], network['paths'], network['nodes']
    pin = PIN.read_text().split()[0]
    paint.checked_image.cache_clear()  # Recheck restored files, even if mtimes were preserved.
    records, holds = {}, {k: set() for k in nodes}
    for row in rows:
        require(root and root.is_dir() and earliest and earliest <= as_of and
                finite(offset) and offset >= 0 and finite(heading) and 0 <= heading < 90,
                'Require evidence, capture cutoff and explicit comparison tolerances')
        require(isinstance(row, dict) and row.get('decision') in ('resolved', 'hold')
                and row.get('index_sha256') == pin, 'Unknown decision or edition')
        t = row.get('target')
        validate_transition(t, network)
        require(t['leg'] not in records, 'Duplicate decision for approach')
        records[t['leg']] = row
        why = arm_hold(row, network, root, earliest, as_of, offset, heading)
        if why:
            holds[t['id']].add(why)
    for uid, node in nodes.items():
        if node['kind'] != 'junction' or node['issues'] or not node['legs']:
            holds[uid].add('topology')
        for leg in node['legs']:
            branches = arms[leg]['paths']
            if len(branches) != 1 or paths[branches[0]]['issues']:
                holds[uid].add('topology')
            if leg not in records:
                holds[uid].add('missing_arm')
    # Two intersection extents touching or overlapping leave no assignable
    # middle. Hold both junctions rather than truncate either observed taper.
    for path in paths.values():
        if all(leg in records for leg in path['ends']):
            ends = [records[k]['target'] for k in path['ends']]
            if sum(t['station_ft'] or 0 for t in ends) >= path['ft']:
                for t in ends:
                    holds[t['id']].add('overlap')
    revisions = {uid: digest([n, sorted(holds[uid]),
        [[arms[leg]['version'], records.get(leg)] for leg in n['legs']]]) for uid, n in nodes.items()}
    result = {}
    for key, path in paths.items():
        if not path['route']:
            continue  # side-road guides still participate in the all-arm check
        ends = [arms[k]['node'] for k in path['ends'] if k]
        block = set()
        if path['issues'] or len(set(ends)) != 2 or any(nodes[k]['corridor'] != path['route'] for k in ends):
            block.add('topology')
        for uid in ends:
            block.update(holds[uid])
        if not block:
            a, b = (records[k]['target'] for k in path['ends'])
            if not compatible(a, b, path, offset, heading):
                block.add('profile_conflict')
        version = digest([SCHEMA, pin, path, [revisions[k] for k in ends], str(earliest), offset, heading])
        item = dict(state='held' if block else 'inspect_midblock', holds=sorted(block), version=version)
        if not block:
            item.update(start_ft=a['station_ft'], end_ft=path['ft']-b['station_ft'])
        result[key] = item
    old = {}
    if prior is not None:
        require(prior.get('schema') == SCHEMA and prior.get('releaseAuthorized') is False, 'Invalid prior')
        old = prior['paths']
    changed = sorted(k for k in old if k not in result or old[k]['version'] != result[k]['version'])
    return dict(schema=SCHEMA, releaseAuthorized=False, as_of=str(as_of),
                index_sha256=pin, decisions=len(records),
                earliest_capture=str(earliest) if earliest else None,
                offset_ft=offset, heading_deg=heading,
                states=dict(Counter(v['state'] for v in result.values())), invalidated=changed,
                paths=result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--as-of', required=True, type=day)
    parser.add_argument('--ledger', type=Path)
    parser.add_argument('--ledger-sha256')
    parser.add_argument('--evidence-dir', type=Path)
    parser.add_argument('--earliest-capture', type=day)
    parser.add_argument('--offset-ft', type=float)
    parser.add_argument('--heading-deg', type=float)
    parser.add_argument('--prior', type=Path)
    args = parser.parse_args(argv)
    network, rows = pinned(args.index), []
    if args.ledger:
        raw = args.ledger.read_bytes()
        require(sha256(raw).hexdigest() == args.ledger_sha256, 'Untrusted ledger digest')
        rows = [parse(line) for line in raw.splitlines() if line.strip()]
        require(bool(rows), 'Empty decision ledger')
    elif args.ledger_sha256:
        raise ValueError('Missing ledger')
    prior = parse(args.prior.read_bytes()) if args.prior else None
    report = queue(network, rows, as_of=args.as_of, root=args.evidence_dir, earliest=args.earliest_capture,
                   offset=args.offset_ft, heading=args.heading_deg, prior=prior)
    report['ledger_sha256'] = args.ledger_sha256
    with args.output.open('xb') as fp:
        fp.write(encode(report)+b'\n')
    print(report['states'], len(report['invalidated']), 'invalidated. No approvals or geometry writes.')


if __name__ == '__main__':
    main()
