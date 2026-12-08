#!/usr/bin/env python3
"""Duplicate asset check on published point layers.

Reads only published PMTiles. For sample windows (z14 tiles) it reports, per layer and asset type:
  within   share of features that have another feature of the same type (and, for signs, the same
           code) within WITHIN_FT feet
  stacked  share that sit on the same spot (0.5 ft) as another feature of the same type
and for each pair of layers that the map draws in one row:
  cross    share of features of the first layer that have a feature of the second layer within the
           pair tolerance (the same physical asset published by two sources)

usage: duplicates.py CONFIG.json --windows N --seed S --out OUT.json
CONFIG: {"layers": {name: {"path": ..., "type_field": "asset_type"|null, "code_field": ...}},
         "pairs": [[layerA, typeA|null, layerB, typeB|null, tolerance_ft], ...]}
"""
import argparse, collections, gzip, json, math, random, sys
from pmtiles.reader import Reader, MmapSource, all_tiles
import mapbox_vector_tile as mvt

WITHIN_FT, STACK_FT = 3.0, 0.5
FT_PER_DEG_LAT = 364000.0


def open_reader(path):
    return Reader(MmapSource(open(path, 'rb')))


def tile_features(reader, z, x, y):
    data = reader.get(z, x, y)
    if not data:
        return
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    for layer in mvt.decode(data).values():
        extent = layer.get('extent', 4096)
        for ft in layer['features']:
            g = ft['geometry']
            if g['type'] != 'Point':
                continue
            px, py = g['coordinates']
            if not (0 <= px < extent and 0 <= py < extent):
                continue  # tile buffer copy
            wx = (x + px / extent) / 2 ** z
            wy = (y + (extent - py) / extent) / 2 ** z
            lon = wx * 360 - 180
            lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * wy))))
            yield lon, lat, ft['properties']


def window_points(reader, zmax, wz, wx, wy):
    """All points of an archive inside one window tile (wz/wx/wy), read at the archive's top zoom."""
    if zmax >= wz:
        n = 2 ** (zmax - wz)
        for dx in range(n):
            for dy in range(n):
                yield from tile_features(reader, zmax, wx * n + dx, wy * n + dy)
    else:
        n = 2 ** (wz - zmax)
        west, east = wx / 2 ** wz * 360 - 180, (wx + 1) / 2 ** wz * 360 - 180
        lat = lambda t: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * t / 2 ** wz))))
        north, south = lat(wy), lat(wy + 1)
        for lon, la, p in tile_features(reader, zmax, wx // n, wy // n):
            if west <= lon < east and south <= la < north:
                yield lon, la, p


class Grid:
    def __init__(self, pts, cell):
        self.cell, self.pts, self.g = cell, pts, collections.defaultdict(list)
        for i, (x, y) in enumerate(pts):
            self.g[(int(x // cell), int(y // cell))].append(i)

    def near(self, x, y, r, skip=-1):
        cx, cy = int(x // self.cell), int(y // self.cell)
        best = None
        for i in range(cx - 1, cx + 2):
            for j in range(cy - 1, cy + 2):
                for k in self.g.get((i, j), ()):
                    if k == skip:
                        continue
                    d = math.hypot(self.pts[k][0] - x, self.pts[k][1] - y)
                    if d <= r and (best is None or d < best):
                        best = d
        return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('config'); ap.add_argument('--windows', type=int, default=60)
    ap.add_argument('--seed', type=int, default=7); ap.add_argument('--wz', type=int, default=14)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    cfg = json.load(open(a.config))
    readers = {}
    for name, spec in cfg['layers'].items():
        r = open_reader(spec['path']); h = r.header()
        readers[name] = (r, h['max_zoom'], spec)
    # windows: z14 tiles that hold data in the anchor layer
    anchor = cfg.get('anchor') or next(iter(cfg['layers']))
    r, zmax, _ = readers[anchor]
    wins = set()
    for (z, x, y), _d in all_tiles(MmapSource(open(cfg['layers'][anchor]['path'], 'rb'))):
        if z == zmax:
            s = 2 ** (zmax - a.wz) if zmax >= a.wz else 1
            wins.add((x // s, y // s) if zmax >= a.wz else (x, y))
    wins = sorted(wins); random.Random(a.seed).shuffle(wins); wins = wins[:a.windows]
    stats = collections.defaultdict(lambda: collections.Counter())
    cross = collections.defaultdict(lambda: collections.Counter())
    examples = collections.defaultdict(list)
    for wx, wy in wins:
        lon0 = (wx + .5) / 2 ** a.wz * 360 - 180
        lat0 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (wy + .5) / 2 ** a.wz))))
        kx = FT_PER_DEG_LAT * math.cos(math.radians(lat0))
        pts = {}
        for name, (rd, zm, spec) in readers.items():
            out = []
            for lon, lat, p in window_points(rd, zm, a.wz, wx, wy):
                t = str(p.get(spec.get('type_field'))) if spec.get('type_field') else name
                code = str(p.get(spec['code_field']) or '') if spec.get('code_field') else ''
                x, y = (lon - lon0) * kx, (lat - lat0) * FT_PER_DEG_LAT
                out.append((x, y, t, code, lon, lat))
            pts[name] = out
        for name, out in pts.items():
            by = collections.defaultdict(list)
            for i, q in enumerate(out):
                by[(q[2], q[3])].append(i)
            types = collections.defaultdict(list)
            for i, q in enumerate(out):
                types[q[2]].append(i)
            for (t, code), idx in by.items():
                g = Grid([(out[i][0], out[i][1]) for i in idx], 8.0)
                for n, i in enumerate(idx):
                    key = f'{name}|{t}'
                    stats[key]['n'] += 1
                    d = g.near(out[i][0], out[i][1], WITHIN_FT, skip=n)
                    if d is not None:
                        stats[key]['within'] += 1
                        if d <= STACK_FT:
                            stats[key]['stacked'] += 1
                        if len(examples[key]) < 5:
                            examples[key].append([round(out[i][4], 6), round(out[i][5], 6), round(d, 1), code])
        for la, ta, lb, tb, tol in cfg.get('pairs', []):
            A = [q for q in pts.get(la, []) if ta is None or q[2] == ta]
            B = [q for q in pts.get(lb, []) if tb is None or q[2] == tb]
            key = f'{la}|{ta or "*"} vs {lb}|{tb or "*"} within {tol} ft'
            cross[key]['a'] += len(A); cross[key]['b'] += len(B)
            if A and B:
                cross[key]['windows_with_both'] += 1
                cross[key]['a_where_both'] += len(A)
                g = Grid([(q[0], q[1]) for q in B], max(tol, 8.0))
                for q in A:
                    if g.near(q[0], q[1], tol) is not None:
                        cross[key]['a_matched'] += 1
                        if len(examples[key]) < 5:
                            examples[key].append([round(q[4], 6), round(q[5], 6)])
    res = {'windows': len(wins), 'window_zoom': a.wz, 'within_ft': WITHIN_FT, 'stack_ft': STACK_FT, 'layers': {}, 'pairs': {}, 'examples': examples}
    for k, c in sorted(stats.items()):
        if c['n'] >= 20:
            res['layers'][k] = {'n': c['n'], 'within_pct': round(100 * c['within'] / c['n'], 1), 'stacked_pct': round(100 * c['stacked'] / c['n'], 1)}
    for k, c in cross.items():
        res['pairs'][k] = {'a': c['a'], 'b': c['b'], 'windows_with_both': c['windows_with_both'], 'a_where_both': c['a_where_both'],
                           'a_matched': c['a_matched'], 'matched_pct_where_both': round(100 * c['a_matched'] / c['a_where_both'], 1) if c['a_where_both'] else None}
    json.dump(res, open(a.out, 'w'), indent=1)
    for k, v in res['layers'].items(): print(f"{k:60s} n={v['n']:7d} within {v['within_pct']:5.1f}%  stacked {v['stacked_pct']:5.1f}%")
    for k, v in res['pairs'].items(): print(k, v)


if __name__ == '__main__':
    main()
