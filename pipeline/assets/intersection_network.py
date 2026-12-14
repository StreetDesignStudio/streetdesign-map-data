"""Build an LA inspection graph. Never write a map feature, drawing or approval.

Inputs are the unmodified la_rebuild cache and run. Public output contains only
CAMS review paths, topology diagnostics, IDs and aggregates. Source references
for internal work, including draft marking comparisons, stay in the private run.
"""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import json
import math

import shapely as sh
from shapely.geometry import shape
from shapely.ops import substring

import la_corridor_review as cams
from la_bundle import digest, read, check
import marking_review as paint

ORDER = ('Westwood Blvd', 'Sunset Blvd')
SUBJECTS = paint.SUBJECTS[4:]
BASE = 'd6a97815d57390461f194e734341c63a66967c2f291d860681231d63c2685daa'
R4 = 'dc13b1bc957a5b301466426df684e3a40001c786'
DRAFT = {
    'lines': ('lane_lines_la.pmtiles', 'af1707e12480c85836f67fcaee2d1af5100d519afa797e7ab0bf3900ee67b170'),
    'arrows': ('lane_arrows_la.pmtiles', 'bf0cdc96cb9f60d63ff7f16827beab38ea1e90cb4af2f279ad290d4100b89826'),
    'other': ('stop_crosswalk_la.pmtiles', 'ef09c40651e17a1d425e95ca3b02b9fe88714e5e0903a23262a761e191346596'),
}


def save(path, doc):
    path.write_text(paint.packed(doc)+'\n', encoding='utf8')


def oriented(line, end):
    return line.reverse() if end else line


def split_line(line, cuts, land):
    """Split only at actual intersections and city limits, never extend past land."""
    marks = sorted({0., line.length, *(line.project(p) for p in cuts if line.distance(p) < 1e-6)})
    for start, end in zip(marks, marks[1:]):
        if end-start <= 0.0001:
            continue
        part = substring(line, start, end)
        for piece in sh.get_parts(part if land.covers(part) else part.intersection(land)):
            if piece.geom_type == 'LineString' and piece.length > 0.0001:
                yield piece


def end_id(line, end, refs):
    """Match a directed arm to its original source ID and path, never nearest street."""
    seg = oriented(line, end)
    found = set()
    for pt, original, key in refs:
        if pt.distance(sh.Point(seg.coords[0])) > 1e-6:
            continue
        length = min(seg.length, original.length)
        if substring(seg, 0, length).hausdorff_distance(substring(original, 0, length)) < 1e-5:
            found.add(key)
    check(len(found) <= 1, 'Ambiguous directed source arm')
    return next(iter(found), None)


def station_path(g):
    steps, last, ft = [], None, 0.
    for coord in g.coords:
        if last is not None:
            ft += math.dist(last, coord)
        steps.append([*cams.as_xy(coord), round(ft, 4)])
        last = coord
    return steps


def network(roads, land, events, extra):
    by_source = defaultdict(list)
    legs, nodes = {}, {}
    for pt, meta, arms in events:
        uid = meta['id']
        nodes[uid] = dict(corridor=meta['corridor'], kind=meta['kind'], cross=meta['cross'],
                          xy=cams.as_xy(pt.coords[0]), legs=[], issues=[])
        for g, p in arms:
            key = p['id']
            nodes[uid]['legs'].append(key)
            check(key not in legs, 'Duplicate arm')
            legs[key] = dict(node=uid, sources=p['source_id'], paths=[], street=p['street'])
            for source in p['source_id'].split(','):
                by_source[int(source)].append((pt, g, key))
    # Split CAMS references, keeping each observed vertex. No splicing of
    # parallel facilities, different streets, forks or disconnected endpoints.
    pieces = []
    baseline = Counter()
    for oid, f in sorted(roads.items()):
        p = f['properties']
        route = cams.corridor(p)
        refs = by_source.get(oid, [])
        if not route and not refs:
            continue
        for line in sh.get_parts(shape(f['geometry'])):
            if route:
                baseline[route] += line.intersection(land).length
            for g in split_line(line, [r[0] for r in refs], land):
                ends = [end_id(g, side, refs) for side in (0, 1)]
                if route or any(ends):
                    pieces.append((g, ends, [oid], route, p.get('Elevation')))
    # CAMS aliases may share an exact chain. Only fold when directed arms,
    # level and full coordinates match. Keep every underlying OBJECTID.
    unique = {}
    for g, ends, ids, route, level in pieces:
        if g.coords[-1] < g.coords[0]:
            g, ends = g.reverse(), ends[::-1]
        key = (g.wkb, tuple(ends), route, level)
        if key in unique:
            unique[key][2].extend(ids)
            if route:
                baseline[route] -= g.length
        else:
            unique[key] = (g,ends,ids,route,level)
    pieces = list(unique.values())
    # Degree-two seams in the same corridor may split a block into several
    # source records. Merge only exact, unambiguous endpoint continuations.
    seams = defaultdict(list)
    for i, (g, ends, ids, route, level) in enumerate(pieces):
        if route:
            for side in (0, 1):
                seams[route, g.coords[-side]].append((i, side))
    visited, paths, geometry = set(), {}, {}
    for i, (g, ends, ids, route, level) in enumerate(pieces):
        if i in visited:
            continue
        visited.add(i)
        coords, ends, ids = list(g.coords), list(ends), list(ids)
        if route and level == 'Surface':
            for side in (0, 1):
                while ends[side] is None:
                    at = seams[route, coords[-side]]
                    rest = [(k, j) for k, j in at if k not in visited]
                    if len(at) != 2 or len(rest) != 1:
                        break
                    k, join = rest[0]
                    seg, targets, src, _, other_level = pieces[k]
                    if targets[join] or other_level != level:
                        break
                    visited.add(k)
                    more = list(oriented(seg, join).coords)[1:]
                    coords = coords + more if side else more[::-1] + coords
                    ends[side] = targets[1-join]
                    ids.extend(src)
        line = sh.LineString(coords)
        # Stop at a source limit, candidate or ambiguity. An apparent paired
        # segment cannot be treated as an approved tie even when it is short.
        src = sorted(set(ids))
        uid = 'path-' + paint.digest([src, ends, coords[0], coords[-1]])[:20]
        check(uid not in paths, 'Repeated path')
        issues = []
        if any(k and nodes[legs[k]['node']]['kind']=='candidate' for k in ends):
            issues.append('crossing')
        if route and not all(ends):
            issues.append('open_end')
        if level != 'Surface':
            issues.append('level')
        if not line.is_simple or line.is_closed:
            issues.append('loop')
        if all(ends) and legs[ends[0]]['node'] == legs[ends[1]]['node']:
            issues.append('same_node')
        for k in ends:
            if k:
                legs[k]['paths'].append(uid)
        geometry[uid] = line
        paths[uid] = dict(sources=src, route=route, ends=ends, ft=round(line.length, 4),
                          trace=station_path(line), issues=issues)
    for route, total in baseline.items():
        actual = sum(geometry[k].length for k, v in paths.items() if v['route']==route)
        check(abs(actual-total) < .001, 'Lost corridor length '+route)
    for key, leg in legs.items():
        if len(leg['paths']) != 1:
            nodes[leg['node']]['issues'].append('ambiguous_arm' if leg['paths'] else 'missing_arm')
            for uid in leg['paths']:
                paths[uid]['issues'].append('ambiguous_arm')
    # Explicitly retain near gaps and forks as dependencies. A same-name
    # source fork without an intersection ID still blocks through assignment.
    warnings = []
    for f in extra['features']:
        msg = f['properties']
        owners = set(map(int, msg['source_id'].split(',')))
        affected = [uid for uid, path in paths.items() if owners.intersection(path['sources'])]
        for uid in affected:
            paths[uid]['issues'].append(msg['reason'])
        warnings.append(dict(xy=f['geometry']['coordinates'], reason=msg['reason'],
                             sources=sorted(owners), paths=sorted(affected)))
    for uid, path in paths.items():
        incident = [nodes[legs[k]['node']] for k in path['ends'] if k]
        if len(incident)==2 and incident[0]['corridor']==incident[1]['corridor'] and incident[0]['cross']==incident[1]['cross']:
            path['issues'].append('split')
        for node in incident:
            path['issues'].extend(node['issues'])
        path['issues'] = sorted(set(path['issues']))
    for node in nodes.values():
        node['issues']=sorted({issue for leg in node['legs'] for key in legs[leg]['paths']
                               for issue in paths[key]['issues']})
    return nodes, legs, paths, geometry, warnings


def coverage(paths, lines, events, land):
    """Union legacy search areas once, including overlapping cross street approaches."""
    zones = [g.buffer(paint.RADIUS_FT, cap_style='flat') for _, m, arms in events
             if m['kind']=='junction' for g, _ in arms]
    tree = sh.STRtree(zones)
    for uid, path in paths.items():
        line = lines[uid]
        matches = tree.query(line, predicate='intersects')
        remain = line.difference(sh.union_all([zones[i] for i in matches]))
        path['outsideFt'] = round(remain.length, 2)


def counts(nodes, legs, paths):
    summary = {}
    for route in ORDER:
        group = [n for n in nodes.values() if n['corridor']==route]
        tracks = [p for p in paths.values() if p['route']==route]
        summary[route] = dict(junctions=sum(n['kind']=='junction' for n in group),
            crossings=sum(n['kind']=='candidate' for n in group),
            arms=sum(len(n['legs']) for n in group), paths=len(tracks),
            pairs=sum(all(p['ends']) and not p['issues'] for p in tracks),
            totalFt=round(sum(p['ft'] for p in tracks), 2),
            outsideFt=round(sum(p['outsideFt'] for p in tracks), 2))
    return summary


def load(cache, run):
    pilot = run/'pilot'
    corridor = run/'public'/'corridors.json'
    check(digest(corridor)==BASE, 'Unknown corridor edition')
    check(digest(pilot/'matches.json')=='73f92185af69cd303333742d70d419de8a96ba8dfdd007ddd1c54cab5d62c121',
          'Changed nearby record matches')
    check(digest(run/'approaches'/'review-queue.jsonl')=='5a07c29a67ea7cca011b40cd5a8e655fd9b8eada93180f07b55dc3c6de45f45e',
          'Changed source checks')
    release = read(corridor)
    check(digest(pilot/'legs.geojson')==release['legs_sha256'],'Changed source arms')
    land = paint.city_land(cache/'inputs'/'geom1.geojson')
    roads, files, _ = cams.get_roads(land, cache/'cams', False)
    cams.verify_content(files, cache/'cams', release['cams_content_sha256'])
    events = cams.make_nodes(roads, land)
    extra = cams.topology_checks(roads, land, events)
    nodes, legs, paths, lines, warnings = network(roads, land, events, extra)
    coverage(paths, lines, events, land)
    check(set(nodes)=={s['id'] for s in release['sites']}, 'Changed nodes')
    check(set(legs)=={l[0] for s in release['sites'] for l in s['legs']}, 'Changed arms')
    return dict(schema=1, source=paint.SNAPSHOT, corridors=BASE, releaseAuthorized=False,
                order=list(ORDER), summary=counts(nodes,legs,paths), nodes=nodes, arms=legs,
                paths=paths, warnings=warnings), lines, land


def screening(doc, lines, land, archive, draft=None):
    """Retain full-path candidates privately, including ambiguous or restricted records.

    Each path is screened once, independently of the order of the two ends.
    This does not change the scope or fingerprints of the original shorter tasks.
    """
    keys = sorted(lines)
    zones = [lines[k].buffer(paint.RADIUS_FT, cap_style='flat').intersection(land) for k in keys]
    tree = sh.STRtree(zones)
    assignments, sources = defaultdict(set), {}
    for edition, files in [('archive', dict(paint.sources(archive))), ('draft', draft)]:
        if not files:
            continue
        for layer, path in files.items():
            if layer not in ('other', 'arrows', 'lines'):
                continue
            for g, p, loc in paint.candidates(path, zones):
                if edition == 'draft' and layer == 'arrows':
                    kind = 'arrow'
                else:
                    kind = paint.category(layer, p)
                if kind not in SUBJECTS:
                    continue
                hits = tree.query(g, predicate='intersects')
                if not len(hits):
                    continue
                # Fragment references cannot be counted as independent assets.
                ref = edition+'/'+layer+'/'+loc
                flags = set(paint.review_flags(layer,p))
                if edition=='draft':
                    flags.add('unissued_r4')
                sources[ref] = dict(kind=kind, flags=sorted(flags), source=layer)
                for i in hits:
                    assignments[keys[i],kind,edition].add(ref)
    # Rejected R1 arrows are omission leads. Index them separately so a
    # historical rejection cannot count as drawn geometry in either edition.
    leads = defaultdict(set)
    rows = read(archive/paint.ARCHIVES['withheld'][0])['features']
    for f in rows:
        g = sh.transform(shape(f['geometry']), paint.TO_FT, interleaved=False)
        for i in tree.query(g, predicate='intersects'):
            leads[keys[i]].add(f['properties']['src_index'])
    by_kind = {}
    for uid in keys:
        path = doc['paths'][uid]
        # Publish only presence by class. Draft comparisons are never live hints.
        path['heldArrows'] = len(leads[uid])
        path['near'] = [i for i,k in enumerate(SUBJECTS) if assignments[uid,k,'archive']]
    for kind in SUBJECTS:
        def present(edition):
            return {k for k in keys if assignments[k,kind,edition]}
        prior = present('archive')
        info = dict(paths=len(keys), withNearby=len(prior), withoutNearby=len(keys)-len(prior))
        if draft and kind in ('crosswalk','limit_line','arrow','lane_line','centerline'):
            other = present('draft')
            info.update(draftOnly=sorted(other-prior), archiveOnly=sorted(prior-other), both=len(prior & other))
        by_kind[kind] = info
    rows = []
    for key in keys:
        for kind in SUBJECTS:
            rows.append(dict(path=key, kind=kind, archive=sorted(assignments[key,kind,'archive']),
                             withheld=sorted(leads[key]) if kind=='arrow' else [],
                             draft=sorted(assignments[key,kind,'draft']), state='unreviewed'))
    return dict(checks=rows, references=sources, summary=by_kind, draftCommit=R4 if draft else None)


def build(cache, run, out, compare=None):
    doc, lines, land = load(cache, run)
    draft = {}
    for name,(file,h) in DRAFT.items() if compare else []:
        check(digest(compare/file)==h,'Unexpected r4 source '+name)
        draft[name]=compare/file
    screening_result = screening(doc,lines,land,cache/'archive',draft)
    doc['subjects'] = list(SUBJECTS)
    # Keep evidence, feature attributes, coordinates of private observations
    # and R4 comparison results OUT of the published index.
    tasks = defaultdict(dict)
    for t in map(json.loads,(run/'approaches'/'review-queue.jsonl').read_text().splitlines()):
        k=t['leg_id']
        check(k in doc['arms'] and t['kind'] not in tasks[k] and t['task_id']==k+'/'+t['kind'],
              'Orphan or duplicate task')
        tasks[k][t['kind']] = t
    nearby = defaultdict(Counter)
    for row in read(run/'pilot'/'matches.json')['rows']:
        nearby[row[0]][row[2]] += 1
    source_file=run/'approaches'/'review-sources.json'
    check(digest(source_file)=='0071d2e633628bbb0306c00eae4d6878bf23582b8db8a60c47d37ba996875c23','Changed source index')
    sources=read(source_file)
    read_kinds=read(run/'public'/'corridors.json')['kinds']
    for node in read(run/'public'/'corridors.json')['sites']:
        x=doc['nodes'][node['id']]
        x['observations']={k:nearby[node['id']][k] for k in ('signals','controls','signs','hydrants')}
        for leg in node['legs']:
            arm = doc['arms'][leg[0]]
            check(arm['node']==node['id'], 'Mismatched leg')
            batch=tasks[leg[0]]
            expected=set(paint.SUBJECTS) if node['kind']=='junction' else set()
            check(set(batch)==expected, 'Missing or unexpected task')
            short=[i for i,k in enumerate(SUBJECTS) if batch.get(k,{}).get('records')]
            known=[k for k in SUBJECTS if k in batch and batch[k]['records']]
            check(known==[k for k in SUBJECTS if read_kinds.index(k) in leg[5]], 'Mismatched task set')
            arrow_refs = batch.get('arrow',{}).get('records',[])
            arm.update(short=short, oldFt=leg[3], bearing=leg[2],
                       heldOnly=bool(arrow_refs) and all(k.startswith('arrow:') and
                           sources[k]['archive']=='withheld' for k in arrow_refs))
            arm['version']=paint.digest([node['id'],node['kind'],arm,
                [doc['paths'][p] for p in arm['paths']],{k:t['fingerprint'] for k,t in batch.items()}])
    out.mkdir(parents=True,exist_ok=True)
    save(out/'inspection-private.json',screening_result)
    save(out/'intersections.json',doc)
    print(paint.packed(doc['summary']))
    print(len(doc['arms']),'arms',len(doc['paths']),'paths',len(screening_result['checks']),'private screens')
    print(digest(out/'intersections.json'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('cache','run','out'):
        parser.add_argument(key,type=Path)
    parser.add_argument('--compare',type=Path)
    build(**vars(parser.parse_args()))
