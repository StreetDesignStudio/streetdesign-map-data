"""Private comparison of R1 drawing contours with the SDS arrow source library.

The adjacent engineering_arrow_templates.json is a byte-for-byte copy of
data/illustrations/source-assets/mutcd-arrows.json at StreetDesignStudio/
streetdesignstudio.github.io b0d4f3af2deda1e79f03e96025f662926a64f4be.
Use the fixed scale and handedness of pipeline/lane_arrows/arrow_apply.py
(blob 19e5baadf25b9bd5166b5ba6c5a2b0bc7bc55394). A close fit only checks
the shape of a generated, quantized drawing. It gives no evidence of current
paint, lane assignment, control, required movement or standards compliance.
"""
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely as sh
from shapely.affinity import translate

import marking_review as paint
from placement import digest, file_digest, parse, require


TEMPLATE_SHA = '02559974500d3e8e23dceebc659d968e8a574c427b8e78d596da5f7378c8ea45'
MIRROR = {'right': 'left', 'through-right': 'through-left'}
KINDS = ('left', 'right', 'through', 'through-left', 'through-right')
SCALE_FT = 10 / 9200


def library():
    path = Path(__file__).with_name('engineering_arrow_templates.json')
    require(file_digest(path) == TEMPLATE_SHA, 'Changed A24A template file')
    return parse(path.read_bytes())['symbols']


def contour(kind, symbols):
    """North-facing R1 shape in survey feet, including the mirrored right variants."""
    require(kind in KINDS, 'Unknown arrow class')
    entry = symbols[MIRROR.get(kind, kind)]
    x1, y1, x2, y2 = entry['source_bounds']
    sign = -1 if kind in MIRROR else 1
    points = [(sign * (x - (x1+x2)/2) * SCALE_FT, ((y1+y2)/2 - y) * SCALE_FT)
              for x, y in entry['points']]
    return sh.Polygon(points).buffer(0)


def centered(polygon):
    center = polygon.centroid
    return translate(polygon, -center.x, -center.y)


def fit(drawing, templates):
    """Area IoU after centering each original-size contour on the drawing centroid.

    Scan clockwise grid angles every 5 degrees, then at quarter degrees
    around the strongest sample of each class. No stretching, free scaling,
    or placement correction. Preserve the scores even for an ambiguous shape.
    """
    require(drawing.geom_type == 'Polygon' and drawing.is_valid and drawing.area > 0,
            'Expected an intact R1 polygon')
    target = centered(drawing)
    scores, angles = {}, {}
    for kind, polygon in templates.items():
        points = sh.get_coordinates(centered(polygon))
        def best(grid):
            radians = np.deg2rad(grid)
            c, s = np.cos(radians), np.sin(radians)
            matrices = np.array([[c, -s], [s, c]]).transpose(2, 0, 1)
            candidates = sh.polygons(points @ matrices)
            shared = sh.area(sh.intersection(candidates, target))
            pos = int(np.argmax(shared))
            return float(grid[pos] % 360), float(shared[pos])

        coarse, _ = best(np.arange(0, 360, 5))
        angles[kind], shared = best(coarse + np.arange(-20, 21)/4)
        scores[kind] = round(shared / (target.area + polygon.area - shared), 6)
    high = max(scores.values())
    winners = [k for k in scores if scores[k] == high]
    winner = winners[0] if len(winners) == 1 else None
    return dict(best_kind=winner, iou=high, scores=scores,
                rotation_grid_deg=angles.get(winner), template_sha256=TEMPLATE_SHA)


def windows(run, land, graph, tasks):
    legs = paint.read_legs(run/'pilot/legs.geojson', land)
    zones, owners = {}, defaultdict(set)
    for task in tasks:
        if task['kind'] != 'arrow':
            continue
        leg = task['leg_id']
        feature, line = legs[leg]
        props = feature['properties']
        require(leg not in zones and props['kind'] == 'junction' and
                props['junction_id'] == task['junction_id'] == graph['arms'][leg]['node']
                and task['task_id'] == leg + '/arrow', 'Repeated or mismatched arrow approach')
        zones[leg] = line.buffer(paint.RADIUS_FT, cap_style='flat').intersection(land)
        for rid in task['records']:
            require(leg not in owners[rid], 'Repeated arrow membership')
            owners[rid].add(leg)
    require(set(zones) == {k for k, (f, _) in legs.items() if f['properties']['kind']=='junction'},
            'Incomplete arrow search areas')
    return zones, owners


def sources(cache, zones):
    """Read actual pinned drawings and withheld points, independent of their task counts."""
    for layer in ('arrows', 'withheld'):
        name, pin = paint.ARCHIVES[layer]
        path = cache/'archive'/name
        require(file_digest(path) == pin, 'Wrong R1 arrow archive')
        if layer == 'arrows':
            yield from ((layer, g, p, loc) for g, p, loc in paint.candidates(path, zones))
        else:
            for f in parse(path.read_bytes())['features']:
                p = f['properties']
                point = sh.transform(sh.geometry.shape(f['geometry']), paint.TO_FT, interleaved=False)
                yield layer, point, p, 'src_index=' + str(p['src_index'])


def inspect(geom, ref, owners, zones, graph, symbols, templates):
    """One immutable source identity, including all overlapping approach memberships."""
    p = ref['attributes']
    flags = set(ref['flags'])
    drawn = ref['archive'] == 'arrows'
    require(geom.geom_type == ('Polygon' if drawn else 'Point') and geom.is_valid and not geom.is_empty,
            'Unexpected arrow geometry')
    if len(owners) > 1:
        flags.add('multiple_search_areas')
    row = dict(archive=ref['archive'], source_sha256=paint.ARCHIVES[ref['archive']][1],
               locators=ref['locators'], src_index=p['src_index'], photo_kind=p['photo_kind'],
               geometry_type=geom.geom_type, geometry_sha256=digest(sh.normalize(geom).wkb_hex),
               arms=sorted(owners), junctions=sorted({graph['arms'][leg]['node'] for leg in owners}),
               arrow_kind=None, fit=None, complete=False)
    if not drawn:
        flags.add('withheld')
        row.update(reason=p['reason'], score=p.get('score'))
    else:
        kind = p['arrow_kind']
        require(p['kind']=='mutcd_arrow' and kind in KINDS, 'Unexpected R1 arrow type')
        entry = symbols[MIRROR.get(kind, kind)]
        if kind != p['photo_kind']:
            flags.add('arrow_direction_changed')
        if p['kind_changed'] != (kind != p['photo_kind']):
            flags.add('direction_flag_mismatch')
        if p['symbol'] != entry['id']:
            flags.add('template_id_mismatch')
        if p['standard'] != entry['figure'].split(',')[0]:
            flags.add('standard_reference_mismatch')
        result = fit(geom, templates)
        if result['best_kind'] is None:
            flags.add('ambiguous_shape')
        elif result['best_kind'] != kind:
            flags.add('shape_class_conflict')
        overlap = {}
        for leg in sorted(owners):
            zone = zones[leg]
            overlap[leg] = round(geom.intersection(zone).area / geom.area, 6)
            if not zone.covers(geom.centroid):
                flags.add('centroid_outside_search')
        row.update(id=p['id'], arrow_kind=kind, symbol=p['symbol'], standard=p['standard'],
                   expected_symbol=entry['id'], figure=entry['figure'], sheet=entry['sheet'],
                   mirrored=kind in MIRROR, fit=result, area_sqft=round(geom.area, 6),
                   overlap_fraction=overlap, placement=p['placement'], img_date=p['img_date'],
                   match_score=p['match_score'], confidence=p['confidence'])
    row['flags'] = sorted(flags)
    row['version'] = digest([paint.SNAPSHOT, ref, row])
    return row


def audit(cache: Path, run: Path, graph: dict, tasks: list, refs: dict) -> dict:
    """For delivery_inputs.baseline inputs. No approval, inference or drawing output."""
    require(graph['source'] == paint.SNAPSHOT, 'Wrong arrow source edition')
    symbols = library()
    templates = {kind: contour(kind, symbols) for kind in KINDS}
    land = paint.city_land(cache/'inputs/geom1.geojson')
    zones, owners = windows(run, land, graph, tasks)
    catalog = {k: ref for k, ref in refs.items() if ref['subject'] == 'arrow'}
    require(set(owners) == set(catalog), 'Arrow index and task identities differ')
    keys = list(zones)
    polygons = [zones[k] for k in keys]
    tree = sh.STRtree(polygons)
    rows = {}
    for layer, geom, p, locator in sources(cache, polygons):
        hits = {keys[i] for i in tree.query(geom, predicate='intersects')}
        if not hits:
            continue
        rid = paint.record_key(layer, geom, p)
        require(rid not in rows and rid in catalog and hits == owners[rid],
                'Repeated, missing or misplaced arrow source')
        ref = catalog[rid]
        require(ref['archive']==layer and ref['locators']==[locator] and ref['attributes']==p,
                'Arrow locator or attributes changed')
        rows[rid] = inspect(geom, ref, hits, zones, graph, symbols, templates)
    require(set(rows) == set(catalog), 'Unresolved R1 identities')
    return dict(sorted(rows.items()))
