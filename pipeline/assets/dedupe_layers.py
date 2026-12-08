#!/usr/bin/env python3
"""One record per physical asset in the SoCal point layers.

  python3 pipeline/assets/dedupe_layers.py DIR [layer ids]

DIR holds <id>.geojsonl and <id>.json (as written by build_layers.py or fold_layers.py). Files are
rewritten in place. For each layer in RULES:

  merge    records closer than the layer's merge distance that describe the same asset (same key, or any
           record where the layer has no key) become one record. The first record in file order is kept
           (agency sources are written before fill), and gains merged_records (count), merged_source_ids
           and, where more than one source is involved, merged_sources.
  mark     records that still have another record of the layer within 3 ft are kept and marked with
           colocated = number of such neighbours. They differ in the key (back to back signs, twin
           luminaires, two trees in one well), so the data does not say they are one asset.

Nothing is moved and no attribute is invented. socal_signs also gains `facing`: the compass bearing the
sign face points to, in degrees clockwise from north, from the agency's direction code (N, NE, E ...).
"""
import json, math, os, sys
from collections import Counter, defaultdict

FT = 0.3048
def k_fields(*names):
    return lambda p: tuple(str(p.get(n, '')) for n in names)

RULES = {   # id: (merge distance in feet, key or None = any record at that spot is the same asset)
    'socal_parking_meters': (3.0, None),        # spaces sharing one post
    'socal_transit_stops': (3.0, None),         # one stop pole listed by several operators or by a city inventory
    'socal_signs': (3.0, lambda p: (str(p.get('sgn_code', p.get('source_name'))), str(p.get('sgn_dir', '')))),
    'socal_intersection_control': (3.0, k_fields('control')),
    'socal_street_trees': (0.5, k_fields('genus', 'species', 'common_name')),
    'socal_street_lights': (0.5, k_fields('lgt_type', 'watts', 'lumen', 'pole_type', 'angle')),
    'socal_bus_shelters': (3.0, None),
}
COMPASS = {'N': 0, 'NE': 45, 'E': 90, 'SE': 135, 'S': 180, 'SW': 225, 'W': 270, 'NW': 315}

class Grid:
    def __init__(self, pts, r):
        self.r = r; self.pts = pts; self.g = defaultdict(list)
        for i, (x, y) in enumerate(pts): self.g[(int(x // r), int(y // r))].append(i)
    def near(self, i):
        x, y = self.pts[i]; cx, cy = int(x // self.r), int(y // self.r)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in self.g.get((cx + dx, cy + dy), ()):
                    if j != i and math.hypot(self.pts[j][0] - x, self.pts[j][1] - y) <= self.r: yield j

def run(d, lid):
    r_ft, key = RULES[lid]
    path = os.path.join(d, lid + '.geojsonl')
    feats = [json.loads(l) for l in open(path, encoding='utf-8')]
    idx = [i for i, f in enumerate(feats) if f['geometry']['type'] == 'Point']
    lat0 = math.radians(sum(feats[i]['geometry']['coordinates'][1] for i in idx) / max(len(idx), 1))
    pts = [(feats[i]['geometry']['coordinates'][0] * 111320 * math.cos(lat0), feats[i]['geometry']['coordinates'][1] * 110540) for i in idx]
    keys = [key(feats[i]['properties']) if key else None for i in idx]
    parent = list(range(len(idx)))
    def find(a):
        while parent[a] != a: parent[a] = parent[parent[a]]; a = parent[a]
        return a
    g = Grid(pts, r_ft * FT)
    for a in range(len(idx)):
        for b in g.near(a):
            if b > a and keys[a] == keys[b]:
                ra, rb = find(a), find(b)
                if ra != rb: parent[max(ra, rb)] = min(ra, rb)
    groups = defaultdict(list)
    for a in range(len(idx)): groups[find(a)].append(a)
    drop = set(); merged_groups = 0
    for root, members in groups.items():
        if len(members) < 2: continue
        merged_groups += 1
        keep = feats[idx[root]]['properties']
        ids = [str(feats[idx[m]]['properties'].get('source_id', '')) for m in members]
        srcs = []
        for m in members:
            p = feats[idx[m]]['properties']; s = '%s: %s' % (p.get('agency', ''), p.get('source_name', ''))
            if s not in srcs: srcs.append(s)
        keep['merged_records'] = len(members)
        keep['merged_source_ids'] = '; '.join(ids)[:400]
        if len(srcs) > 1: keep['merged_sources'] = '; '.join(srcs)[:400]
        for m in members:
            if m != root: drop.add(idx[m])
    # mark what is still within 3 ft
    live = [a for a in range(len(idx)) if idx[a] not in drop]
    g3 = Grid([pts[a] for a in live], 3.0 * FT); marked = 0; stacked = 0
    g05 = Grid([pts[a] for a in live], 0.5 * FT)
    for n, a in enumerate(live):
        c = sum(1 for _ in g3.near(n))
        if c:
            feats[idx[a]]['properties']['colocated'] = c; marked += 1
            if any(True for _ in g05.near(n)): stacked += 1
    by = Counter(); byc = Counter(); facing = 0
    with open(path, 'w', encoding='utf-8') as w:
        for i, f in enumerate(feats):
            if i in drop: continue
            p = f['properties']
            if lid == 'socal_signs':
                b = COMPASS.get(str(p.get('sgn_dir', '')).strip().upper())
                if b is not None: p['facing'] = b; facing += 1
            by[p.get('county') or 'not placed in a county'] += 1
            if p.get('city'): byc[p['city']] += 1
            w.write(json.dumps(f, separators=(',', ':')) + '\n')
    sp = os.path.join(d, lid + '.json'); s = json.load(open(sp))
    n_out = len(feats) - len(drop)
    s['count'] = n_out
    s['by_county'] = dict(by.most_common())
    if 'by_city' in s: s['by_city'] = dict(byc.most_common())
    s['duplicates'] = {'records_in': len(feats), 'merged_away': len(drop), 'assets_with_merged_records': merged_groups,
                       'merge_rule': 'within %.1f ft and %s' % (r_ft, 'same asset key' if key else 'any record of the layer'),
                       'kept_but_marked_colocated_within_3ft': marked, 'of_those_within_0.5ft': stacked,
                       'share_within_3ft_after': round(marked / max(n_out, 1), 4), 'share_within_0.5ft_after': round(stacked / max(n_out, 1), 4)}
    if lid == 'socal_signs': s['facing'] = {'records_with_facing': facing, 'meaning': 'compass bearing the sign face points to, degrees clockwise from north, from sgn_dir'}
    json.dump(s, open(sp, 'w'), indent=1)
    print('%-28s in %7d  merged away %6d  out %7d  still within 3 ft %5d (%.2f%%)  within 0.5 ft %5d (%.2f%%)' % (
        lid, len(feats), len(drop), n_out, marked, 100 * marked / max(n_out, 1), stacked, 100 * stacked / max(n_out, 1)), flush=True)

def main():
    d = sys.argv[1]; want = sys.argv[2:] or list(RULES)
    for lid in want:
        if lid in RULES and os.path.exists(os.path.join(d, lid + '.geojsonl')) and os.path.exists(os.path.join(d, lid + '.json')): run(d, lid)

if __name__ == '__main__':
    main()
