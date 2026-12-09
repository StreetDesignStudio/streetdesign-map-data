"""Street model skeleton: one record per approach leg at a site.
python model.py SITE  -> SITE_model.json
Leg = OSM way(s) leaving the junction (ways ending within 250 ft of the site centre), merged by name and bearing.
Per leg: name, class, outbound bearing, extent (next OSM intersection or 300 ft, whichever is longer, capped 600 ft),
OSM lanes/turn lanes/cycleway, control at the junction (OSM signals/stops within 120 ft), marked crossings on the leg,
and curb-to-curb width every 25 ft measured between the shifted BOE curbs, perpendicular to the leg axis."""
import sys, json, math, collections, numpy as np
from pyproj import Transformer
from shapely.geometry import shape, LineString, Point
from shapely.ops import unary_union, linemerge
site = sys.argv[1]
T = Transformer.from_crs(4326, 2229, always_xy=True)
meta = json.load(open(f'/tmp/wf/site/out/{site}_aerial.json')); x0, y0 = meta['site'][1], meta['site'][2]
dx, dy = json.load(open(f'/home/user/prepilot/{site}_datum.json'))['shift_ft']
O = json.load(open(f'/tmp/wf/site/out/{site}_osm.json'))['elements']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
import shapely
curbs = unary_union([shapely.affinity.translate(shape(f['geometry']), dx, dy) for f in L['boe_curb']['features']])
ROAD = ('primary', 'secondary', 'tertiary', 'residential', 'unclassified', 'trunk', 'primary_link', 'secondary_link', 'tertiary_link')
ways = {e['id']: e for e in O if e['type'] == 'way' and e.get('tags', {}).get('highway') in ROAD}
xy = {}
for e in ways.values():
    for nid, p in zip(e['nodes'], e['geometry']): xy[nid] = T.transform(p['lon'], p['lat'])
deg = collections.Counter(n for e in ways.values() for n in set(e['nodes']))
junction = [n for n, c in deg.items() if c >= 2 and math.hypot(xy[n][0] - x0, xy[n][1] - y0) < 250]
J = np.mean([xy[n] for n in junction], axis=0) if junction else np.array([x0, y0])
nodes = {e['id']: e for e in O if e['type'] == 'node'}
legs = []
R0 = float(sys.argv[2]) if len(sys.argv) > 2 else 110.0
circ = Point(J).buffer(R0)
for e in ways.values():
    g = LineString([xy[n] for n in e['nodes']])
    if not g.intersects(circ): continue
    outside = g.difference(circ)
    for part in getattr(outside, 'geoms', [outside]):
        if part.is_empty or part.length < 3: continue
        a, b = np.array(part.coords[0]), np.array(part.coords[-1])
        if abs(np.hypot(*(a - J)) - R0) < 2: p0 = a
        elif abs(np.hypot(*(b - J)) - R0) < 2: p0 = b
        else: continue
        q = part if np.allclose(np.array(part.coords[0]), p0) else LineString(part.coords[::-1])
        p1 = np.array(q.interpolate(min(100, q.length)).coords[0])
        brg = (math.degrees(math.atan2(p1[0] - p0[0], p1[1] - p0[1])) + 360) % 360
        t = e['tags']
        geom = [list(map(float, J))] + [list(c) for c in q.coords]
        legs.append({'name': t.get('name'), 'class': t.get('highway'), 'bearing_out': round(brg), 'way': e['id'], 'geom': geom,
                     'osm': {k: v for k, v in t.items() if k.startswith(('lanes', 'turn', 'oneway', 'cycleway', 'parking', 'busway'))}})
print('raw legs', [(l['name'], l['bearing_out']) for l in legs])
merged = []
for lg in sorted(legs, key=lambda l: l['bearing_out']):
    for m in merged:
        if min(abs(m['bearing_out'] - lg['bearing_out']), 360 - abs(m['bearing_out'] - lg['bearing_out'])) < 15:
            m['ways'].append(lg['way']); m['osm_parts'].append(lg['osm']); break
    else:
        lg['ways'] = [lg['way']]; lg['osm_parts'] = [lg['osm']]; merged.append(lg)
sig = [n for n in nodes.values() if n.get('tags', {}).get('highway') == 'traffic_signals']
stops = [n for n in nodes.values() if n.get('tags', {}).get('highway') == 'stop']
xing = [n for n in nodes.values() if n.get('tags', {}).get('highway') == 'crossing' or 'crossing' in n.get('tags', {})]
from shapely.ops import substring
def chain(lg, need=620.0):
    # extend the leg axis along same-name OSM ways until it is need ft long
    same = [LineString([xy[n] for n in e['nodes']]) for e in ways.values() if e['tags'].get('name') == lg['name']]
    m = linemerge(unary_union(same)); parts = list(getattr(m, 'geoms', [m]))
    tip = Point(lg['geom'][-1]); best = min(parts, key=lambda p: p.distance(tip))
    t = best.project(tip); t0 = best.project(Point(lg['geom'][1]))
    fwd = t >= t0
    ext_part = substring(best, t, best.length) if fwd else substring(best, t, 0)
    g = lg['geom'] + [list(c) for c in ext_part.coords][1:]
    L_ = LineString(g)
    return [list(c) for c in substring(L_, 0, min(L_.length, need)).coords]
out = []
for lg in merged:
    try: lg['geom'] = chain(lg)
    except Exception as ex: print('chain fail', lg['name'], ex)
    u = np.array([math.sin(math.radians(lg['bearing_out'])), math.cos(math.radians(lg['bearing_out']))]); nrm = np.array([-u[1], u[0]])
    axis = LineString([J, J + u * 600])
    # extent: next OSM intersection along the leg beyond 120 ft
    ext = 300.0; nxt = None
    for nid, c in deg.items():
        if c < 2 or nid in junction: continue
        v = np.array(xy[nid]) - J; along = v @ u; lat = abs(v @ nrm)
        if 120 < along < 600 and lat < 60 and (nxt is None or along < nxt): nxt = along
    if nxt: ext = max(300.0, nxt)
    ext = min(ext, 600.0)
    widths = []
    for s in np.arange(25, ext + 1, 25):
        c = J + u * s; ray = LineString([c - nrm * 80, c + nrm * 80]); hit = ray.intersection(curbs)
        ps = [p for p in getattr(hit, 'geoms', [hit]) if p.geom_type == 'Point']
        L_ = [((np.array(p.coords[0]) - c) @ nrm) for p in ps]
        left = min([v for v in L_ if v > 0], default=None); right = max([v for v in L_ if v < 0], default=None)
        widths.append({'s': float(s), 'left_curb': None if left is None else round(left, 1), 'right_curb': None if right is None else round(right, 1),
                       'width': None if left is None or right is None else round(left - right, 1)})
    def near(ns, r):
        return [n['id'] for n in ns if (lambda v: 0 <= v @ u <= r and abs(v @ nrm) < 70)(np.array(T.transform(n['lon'], n['lat'])) - J)]
    sigJ = [n['id'] for n in sig if np.hypot(*(np.array(T.transform(n['lon'], n['lat'])) - J)) < 200]
    out.append({'junction_control': 'signal' if sigJ else ('stop' if near(stops, 150) else 'none'), 'leg': f"{lg['name']} ({lg['bearing_out']} deg)", 'name': lg['name'], 'class': lg['class'], 'bearing_out': lg['bearing_out'], 'extent_ft': ext,
                'next_intersection_ft': None if nxt is None else round(float(nxt)), 'osm_ways': lg['ways'], 'axis': [[round(a, 2), round(b, 2)] for a, b in lg['geom']], 'osm': lg['osm_parts'],
                'control_signal_nodes': near(sig, 150), 'control_stop_nodes': near(stops, 150),
                'crossings': [{'id': n['id'], 'crossing': n.get('tags', {}).get('crossing'), 'markings': n.get('tags', {}).get('crossing:markings')} for n in xing if n['id'] in near(xing, ext)],
                'widths': widths})
json.dump({'site': site, 'junction_xy': [round(float(J[0]), 1), round(float(J[1]), 1)], 'datum_shift': [dx, dy], 'legs': out}, open(f'/home/user/prepilot/{site}_model.json', 'w'), indent=1)
for o in out:
    w = [x['width'] for x in o['widths'] if x['width']]
    print(o['leg'], o['class'], 'ext', o['extent_ft'], 'next', o['next_intersection_ft'], 'width med', None if not w else round(float(np.median(w)), 1), 'signals', len(o['control_signal_nodes']), 'xings', [c['crossing'] for c in o['crossings']], o['osm'])
