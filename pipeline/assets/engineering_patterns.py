"""Private sections through archived R3 line drawings, in EPSG:2229 survey feet.

Pattern is the producer's classification. One double-yellow record need not
contain two strokes. A continuous guide for broken paint is not a solid stripe.
Offsets are positive to the right looking OUT from the CAMS junction. The
samples are retrieval diagnostics, never lane widths, legal limits or approval.
"""
from collections import Counter, defaultdict
from math import hypot

import shapely as sh

import marking_review as paint
from placement import digest, file_digest, require


SUBJECTS = ('lane_line', 'centerline')
FRACTIONS = (.25, .5, .75)
EPS = 1e-6  # numerical comparison in survey feet, not a placement tolerance


def frame(leg, station):
    """Take the local tangent. The short symmetric chord bisects ordinary bends."""
    p = leg.interpolate(station)
    step = min(.5, station, leg.length-station)
    a, b = leg.interpolate(station-step), leg.interpolate(station+step)
    dx, dy = b.x-a.x, b.y-a.y
    length = hypot(dx, dy)
    require(length > EPS, 'Degenerate approach tangent')
    return p.x, p.y, dx/length, dy/length


def cuts(part, axes):
    """Cross each segment once. Keep folds, transverse cuts and coincident lines."""
    x, y, ux, uy = axes
    local = [((a-x)*ux + (b-y)*uy, (a-x)*uy - (b-y)*ux) for a,b in part.coords]
    found = defaultdict(set)
    for (s,t), (u,v) in zip(local, local[1:]):
        if min(s,u) > EPS or max(s,u) < -EPS:
            continue
        if abs(s) <= EPS and abs(u) <= EPS:
            lo, hi = sorted((round(t,6), round(v,6)))
            if hi >= -paint.RADIUS_FT and lo <= paint.RADIUS_FT:
                yield dict(orientation='coincident', span_ft=[round(max(-paint.RADIUS_FT,lo),2),
                                                             round(min(paint.RADIUS_FT,hi),2)])
            continue
        off = t if abs(s)<=EPS else v if abs(u)<=EPS else t-s*(v-t)/(u-s)
        if abs(off) > paint.RADIUS_FT + EPS:
            continue
        # Compare local axis components, without a presumption that a
        # nearby line follows this street. Ties cannot support a spacing.
        diff = abs(u-s)-abs(v-t)
        kind = 'along' if diff > EPS else 'transverse' if diff < -EPS else 'ambiguous'
        found[round(off,6)].add(kind)
    for offset, kinds in sorted(found.items()):
        yield dict(offset_ft=round(offset,2), orientation=next(iter(kinds)) if len(kinds)==1 else 'ambiguous')


def section(leg, fraction, parts, flags):
    station = leg.length*fraction
    axes = frame(leg, station)
    hits = [dict(id=rid, part=i, **cut) for rid, i, part in parts for cut in cuts(part, axes)]
    hits.sort(key=lambda h:(h.get('offset_ft',paint.RADIUS_FT+1), h['id'], h['part']))
    duplicates = {k for k,n in Counter(h['id'] for h in hits).items() if n>1}
    if duplicates:
        flags.add('multiple_section_hits')
    if any(h['orientation']!='along' for h in hits):
        flags.add('nonlongitudinal_hit')
    if not hits:
        flags.add('empty_section')
    along = [h for h in hits if h['orientation']=='along']
    counts = Counter(h['offset_ft'] for h in along)
    if any(n > 1 for n in counts.values()):
        flags.add('coincident_offsets')
    gaps = []
    for a,b in zip(along,along[1:]):
        gap = round(b['offset_ft']-a['offset_ft'],2)
        if all(h['id'] not in duplicates and counts[h['offset_ft']]==1 for h in (a,b)):
            gaps.append(dict(left=a['id'], right=b['id'], gap_ft=gap))
    return dict(station_ft=round(station,2), hits=hits, gaps=gaps)


def line_parts(geometry):
    if geometry.geom_type == 'LineString':
        yield geometry
    elif hasattr(geometry, 'geoms'):
        for part in geometry.geoms:
            yield from line_parts(part)


def profile(junction, leg, zone, ids, refs, geometries):
    """Do not join fragments or connect offsets between separate record IDs."""
    records, flags, parts = {}, set(), []
    for rid in sorted(ids):
        ref, geom = refs[rid], geometries[rid]
        clipped = geom.intersection(zone)
        require(not clipped.is_empty, 'Line outside assigned approach')
        segments = list(line_parts(clipped))
        if not segments:
            flags.add('boundary_contact_only')
        if len(segments)>1:
            flags.add('multipart_in_search')
        partial = not zone.covers(geom)
        if partial:
            flags.add('clipped_to_search')
        parts.extend((rid,i,g) for i,g in enumerate(segments))
        records[rid] = dict(pattern=ref['attributes']['pattern'], subject=ref['subject'],
                            flags=sorted(ref['flags']), locators=sorted(ref['locators']),
                            clipped=partial, parts=len(segments))
        if 'overlapping_records' in ref['flags']:
            flags.add('overlapping_records')
    sections = [section(leg, f, parts, flags) for f in FRACTIONS]
    sets = [{(h['id'],h['part']) for h in sec['hits'] if h['orientation']=='along'}
            for sec in sections]
    shared = set.intersection(*sets)
    # A hairpin can cut one section twice. Keep both offsets but do not
    # count the source as an unambiguous continuation across the samples.
    for sec in sections:
        counts = Counter(h['id'] for h in sec['hits'])
        shared = {(k,i) for k,i in shared if counts[k]==1}
    if not records:
        flags.add('no_records')
    elif not any(sets):
        flags.add('no_along_hits')
    if any(s != sets[0] for s in sets[1:]):
        flags.add('section_membership_change')
    if set(records) - {h['id'] for sec in sections for h in sec['hits']}:
        flags.add('unsampled_record')
    row = dict(junction=junction, length_ft=round(leg.length,2), records=records,
               sections=sections, continuous_ids=sorted({k for k,i in shared}),
               flags=sorted(flags), complete=False, source_sha256=paint.ARCHIVES['lines'][1])
    row['version'] = digest([paint.SNAPSHOT, paint.RADIUS_FT, leg.wkb_hex, row])
    return row


def drawings(cache, zones, refs):
    name, pin = paint.ARCHIVES['lines']
    path = cache/'archive'/name
    require(file_digest(path)==pin, 'Wrong R3 archive')
    found, locations = {}, defaultdict(set)
    for geom, props, loc in paint.candidates(path, zones):
        rid = paint.record_key('lines',geom,props)
        if rid not in refs:
            continue
        ref = refs[rid]
        require(ref['archive']=='lines' and ref['attributes']==props and
                ref['subject']==paint.category('lines',props) and
                geom.geom_type in ('LineString','MultiLineString') and geom.is_valid and geom.length>0,
                'Line attributes or geometry changed')
        require(found.setdefault(rid,geom).equals(geom), 'Contradictory tile copies')
        locations[rid].add(loc)
    require(set(found)==set(refs) and all(sorted(locations[k])==sorted(v['locators'])
            for k,v in refs.items()), 'Missing line or tile locator')
    return found


def audit(cache, run, graph, tasks, refs):
    """One profile per eligible source arm from delivery_inputs.baseline inputs."""
    require(graph['source']==paint.SNAPSHOT, 'Wrong pattern edition')
    land = paint.city_land(cache/'inputs/geom1.geojson')
    legs = {k:l for k,(f,l) in paint.read_legs(run/'pilot/legs.geojson',land).items()
            if f['properties']['kind']=='junction'}
    zones = {k:leg.buffer(paint.RADIUS_FT,cap_style='flat').intersection(land)
             for k,leg in legs.items()}
    catalog = {k:v for k,v in refs.items() if v['subject'] in SUBJECTS}
    by_arm, seen = defaultdict(set), set()
    for task in tasks:
        k, kind = task['leg_id'], task['kind']
        if kind not in SUBJECTS:
            continue
        require(k in legs and (k,kind) not in seen and task['junction_id']==graph['arms'][k]['node']
                and all(i in catalog and catalog[i]['subject']==kind for i in task['records']),
                'Invalid line task')
        seen.add((k,kind))
        by_arm[k].update(task['records'])
    require(legs and len(seen)==len(legs)*len(SUBJECTS) and set(catalog)==set().union(*by_arm.values()),
            'Incomplete line tasks')
    geometries = drawings(cache, list(zones.values()), catalog)
    ids = sorted(geometries)
    index = sh.STRtree([geometries[k] for k in ids])
    result = {}
    for k in sorted(legs):
        hits = {ids[i] for i in index.query(zones[k],predicate='intersects')}
        require(hits==by_arm[k], 'Search and line tasks disagree')
        result[k] = profile(graph['arms'][k]['node'], legs[k], zones[k], hits, catalog, geometries)
    return result
