"""Private point/footprint and edition comparisons, never geometry generation."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
from math import floor, ceil, isfinite, hypot, sin, radians

import shapely as sh

import marking_review as paint
from intersection_decisions import pinned
from intersection_network import DRAFT, R4
from placement import digest, encode, file_digest, parse, require

LAYER = 'https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/161'
FIELDS = 'ID,ObjectID,Date_,Primary_St,Cross_Stre,CrossType,Location,Ladder'
FIRST = ('WES-642818330-184235772', 'WES-642849640-184191782',
         'WES-642876435-184154072', 'WES-642786299-184281003',
         'WES-642770687-184312478', 'WES-642756005-184342057')


def windows(graph):
    """Bound retrieval to pilot areas. Exact leg masks are applied after download."""
    groups = defaultdict(list)
    for n in graph['nodes'].values():
        if n['kind'] == 'junction':
            x, y = paint.TO_FT(*n['xy'])
            groups[n['corridor'], int(x//10000)].append((x, y))
    result = []
    for key in sorted(groups):
        xs, ys = zip(*groups[key])
        # Enclose both 100 ft searches and the lateral bands. The extra
        # margin is only for transport and never used to assign a drawing.
        result.append([floor(min(xs))-220, floor(min(ys))-220,
                       ceil(max(xs))+220, ceil(max(ys))+220])
    return result


def request(endpoint, **params):
    with urlopen(endpoint+'?'+urlencode(dict(params, f='json')), timeout=60) as response:
        payload = parse(response.read())
    require('error' not in payload and not payload.get('exceededTransferLimit'),
            'Incomplete NavigateLA response')
    return payload


def read_page(page, expected, box):
    require(not page.get('exceededTransferLimit') and 'error' not in page and
            page.get('geometryType') == 'esriGeometryPoint' and
            page['spatialReference'].get('latestWkid', page['spatialReference'].get('wkid')) == 2229,
            'Expected agency points in US survey feet')
    require(len(expected) == len(set(expected)) and all(type(i) is int for i in expected),
            'Bad agency IDs')
    rows = {}
    for item in page['features']:
        p, g = item['attributes'], item['geometry']
        oid = p['ID']
        require(type(oid) is int and oid not in rows and all(k in p for k in FIELDS.split(',')),
                'Missing fields or repeated agency ID')
        xy = (g['x'], g['y'])
        require(all(type(t) in (float, int) and isfinite(t) and a-1 <= t <= b+1
                    for t,a,b in zip(xy,box[:2],box[2:])), 'Point outside requested extent')
        rows[oid] = item
    require(set(rows) == set(expected), 'Agency query lost or added IDs')
    return rows


def acquire(graph, output):
    require(not output.exists(), 'Keep each point snapshot immutable')
    meta = request(LAYER)
    require(meta['id'] == 161 and meta['name'] == 'Crosswalks' and
            meta['geometryType'] == 'esriGeometryPoint' and
            [f['name'] for f in meta['fields'] if f['type'] == 'esriFieldTypeOID'] == ['ID'],
            'Unexpected LADOT source schema')
    boxes = windows(graph)
    results = []
    for box in boxes:
        args = dict(where='1=1', geometry=','.join(map(str,box)), inSR=2229,
                    geometryType='esriGeometryEnvelope', spatialRel='esriSpatialRelIntersects')
        ids = request(LAYER+'/query', **args, returnIdsOnly='true')['objectIds']
        page = request(LAYER+'/query', **args, outFields=FIELDS, returnGeometry='true',
                       orderByFields='ID', outSR=2229)
        read_page(page, ids, box)
        results.append(dict(box=box, ids=ids, page=page))
        print('Checked point IDs against returned features in one pilot window.', flush=True)
    obj = dict(source=LAYER, retrieved=datetime.now(timezone.utc).isoformat(),
               queryFields=FIELDS, metadata=meta, pages=results, windows=boxes)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as out:
        out.write(encode(obj)+b'\n')
    print('Snapshot SHA-256', file_digest(output))


def read_points(graph, file, expected):
    raw = file.read_bytes()
    require(sha256(raw).hexdigest() == expected, 'Point snapshot changed')
    snap = parse(raw)
    require(snap['source'] == LAYER and snap['queryFields'] == FIELDS and
            snap['metadata']['geometryType'] == 'esriGeometryPoint' and snap['metadata']['id']==161 and
            [r['box'] for r in snap['pages']] == snap['windows'] == windows(graph), 'Incorrect point window set')
    points = {}
    for r in snap['pages']:
        for k, v in read_page(r['page'], r['ids'], r['box']).items():
            require(points.setdefault(k, v) == v, 'Inconsistent point in overlapping windows')
    require(points, 'Empty agency snapshot')
    return points, snap['retrieved']


def stroke_profile(geometry):
    """Screen the encoded polylines relative to the long axis of their envelope.

    This is a representation test for the archived point-derived drawings, not
    a template fitter. Ambiguous axes, nonlinear parts and mixed layouts abstain.
    """
    parts=list(sh.get_parts(geometry))
    result=dict(parts=len(parts),bars=None,edges=None,layout='unresolved')
    if not parts:
        return result
    for stroke in parts:
        if (stroke.geom_type!='LineString' or not stroke.is_simple or stroke.is_closed
                or stroke.length<=0 or not isfinite(stroke.length)):
            return result
        if len(stroke.coords)>2:
            # At latitude 34 the z16/4096 lattice is about 0.406 ft.
            # Allow small digitization kinks, never a long detour or a corner.
            chord=sh.LineString([stroke.coords[0],stroke.coords[-1]])
            if stroke.length>1.01*chord.length or stroke.hausdorff_distance(chord)>.25:
                return result
    box=geometry.minimum_rotated_rectangle
    if box.geom_type!='Polygon':
        return result
    vertices=list(box.exterior.coords)
    sides=[(hypot(x-u,y-v),x-u,y-v) for (x,y),(u,v) in zip(vertices,vertices[1:])]
    length,dx,dy=max(sides)
    if min(sides)[0]<=0 or length<1.25*min(sides)[0]:
        return result
    bars=edges=0
    for line in parts:
        (x,y),(u,v)=line.coords[0],line.coords[-1]
        denominator=length*hypot(x-u,y-v)
        # 15 degrees is a search tolerance only. Ignore stroke direction.
        bars+=abs(dx*(x-u)+dy*(y-v))/denominator<=sin(radians(15))
        edges+=abs(dx*(y-v)-dy*(x-u))/denominator<=sin(radians(15))
    result.update(bars=bars,edges=edges)
    if len(parts)>=3 and bars==len(parts):
        result['layout']='bars_only'
    elif edges==len(parts)==2:
        result['layout']='pair_only'
    return result


def geometry_ids(file, zones):
    result = {}
    for g, attrs, locator in paint.candidates(file, zones):
        if attrs.get('provenance') == paint.POINT_SOURCE:
            key = paint.record_key('other', g, attrs)
            if key in result:
                require(g.equals(result[key]), 'Contradictory drawing lookup')
            result[key] = g
    return result


def support(drawings, points):
    """Envelope containment only. Never snap a line or join by nearest ID."""
    ids = sorted(points)
    hits = defaultdict(list)
    owners = defaultdict(list)
    tree = sh.STRtree([points[k] for k in ids])
    for key, g in drawings.items():
        require(g.geom_type in ('MultiLineString', 'LineString') and g.is_valid and not g.is_empty,
                'Expected archived crosswalk lines')
        hull = g.convex_hull
        if hull.area == 0:
            continue
        for i in sorted(tree.query(hull, predicate='covers')):
            hits[key].append(ids[i])
            owners[ids[i]].append(key)
    return hits, owners


def footprint_state(key, hits, owners):
    if not hits.get(key):
        return 'no_point_in_hull'
    if len(hits[key]) != 1 or len(owners[hits[key][0]]) != 1:
        return 'ambiguous'
    return 'one_point_in_hull'


def geometry_audit(cache, run, graph, tasks, index, *, points=None, compare=None):
    """Find source links and changes by drawing key, retaining conflicting evidence."""
    land = paint.city_land(cache/'inputs'/'geom1.geojson')
    legs = {k:v for k,v in paint.read_legs(run/'pilot'/'legs.geojson', land).items()
            if v[0]['properties']['kind']=='junction'}
    zones = [line.buffer(paint.RADIUS_FT, cap_style='flat').intersection(land)
             for f,line in legs.values()]
    owners = defaultdict(set)
    for r in tasks:
        if r['kind'] in ('crosswalk','limit_line'):
            for rid in r['records']:
                owners[rid].add(r['junction_id'])
    require(set(owners) == {k for k,v in index.items() if v['subject'] in ('crosswalk','limit_line')},
            'Orphan crossing or line')
    catalog = {k:index[k] for k in owners}
    old = set(catalog)
    flags = ('crosses_curb_reference', 'overlapping_records', 'restricted_source')
    details = {}
    other = cache/'archive'/paint.ARCHIVES['other'][0]
    require(file_digest(other)==paint.ARCHIVES['other'][1], 'Wrong marking archive')
    if compare is not None:
        name, pin = DRAFT['other']
        require(file_digest(compare/name)==pin, 'Wrong draft drawing archive')
        files = {k:cache/'archive'/paint.ARCHIVES[k][0] for k in ('curb','line_review')}
        for k,path in files.items():
            require(file_digest(path)==paint.ARCHIVES[k][1], 'Wrong comparison inputs')
        incoming, bags, _ = paint.collect(legs, dict(files,other=compare/name), land)
        new = {k for k,v in incoming.items() if v['subject'] in ('crosswalk','limit_line')}
        for (leg,kind),items in bags.items():
            if kind in ('crosswalk','limit_line'):
                for rid in items:
                    owners[rid].add(graph['arms'][leg]['node'])
        for k in new:
            catalog.setdefault(k, incoming[k])
        details['draft_commit'] = R4
    records = {}
    for rid in sorted(owners):
        rec = catalog[rid]
        change = 'uncompared'
        if compare is not None:
            change = 'draft_only' if rid not in old else 'same' if rid in new else 'archive_only'
        records[rid] = dict(kind=rec['subject'], point_basis=paint.point_derived(rec),
                            flags=[f for f in flags if f in rec['flags']],
                            junctions=sorted(owners[rid]), comparison=change,
                            point_test='not_run', agency_ids=[])
    if points is not None:
        expected = {k for k in old if paint.point_derived(index[k])}
        drawn = {k:g for k,g in geometry_ids(other,zones).items() if k in expected}
        require(expected == set(drawn), 'Drawing lookup mismatch')
        tree = sh.STRtree(zones)
        areas = list(legs)
        matched_zones, scoped = {}, {}
        for oid, row in points.items():
            xy = row['geometry']
            g = sh.Point(xy['x'],xy['y'])
            found = tree.query(g,predicate='intersects')
            if len(found):
                scoped[oid]=g
                matched_zones[oid]=sorted({graph['arms'][areas[i]]['node'] for i in found})
        hits, reverse = support(drawn, scoped)
        for k in drawn:
            records[k]['stroke_profile']=stroke_profile(drawn[k])
            records[k].update(point_test=footprint_state(k,hits,reverse),agency_ids=hits.get(k,[]))
        details['points'] = {str(k):dict(junctions=matched_zones[k], drawings=sorted(reverse[k]),version=digest(points[k]),
                                           source_date=points[k]['attributes']['Date_'])
                             for k in sorted(scoped)}
    details['records'] = records
    return details


def counts(audit, nodes=None):
    def selected(row):
        return nodes is None or bool(set(row['junctions']).intersection(nodes))
    group = [v for v in audit['records'].values() if selected(v)]
    result = {}
    for kind in ('crosswalk', 'limit_line'):
        records = [v for v in group if v['kind'] == kind]
        original = [v for v in records if v['comparison'] != 'draft_only']
        info = dict(archive=len(original),
                    point_based=sum(v['point_basis'] for v in original),
                    curb_conflicts=sum('crosses_curb_reference' in v['flags'] for v in original))
        if audit.get('draft_commit'):
            info.update({key:sum(v['comparison']==key for v in records)
                         for key in ('same','archive_only','draft_only')})
        if kind=='crosswalk' and 'points' in audit:
            info['hull_tests'] = dict(Counter(v['point_test'] for v in original if v['point_basis']))
        result[kind]=info
    if 'points' in audit:
        points = [v for v in audit['points'].values() if selected(v)]
        result['agency'] = dict(points=len(points), without_hull=sum(not v['drawings'] for v in points),
                                date_unset=sum(v['source_date'] is None for v in points))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index', type=Path)
    parser.add_argument('new_snapshot', type=Path)
    args = parser.parse_args()
    acquire(pinned(args.index), args.new_snapshot)
