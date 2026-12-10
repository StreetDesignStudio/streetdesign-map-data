"""120 ft review cells covering every approach of a site model (to extent + 30 ft, 55 ft each side) and the junction (110 ft)."""
import sys, json, numpy as np, shapely, shapely.ops
from shapely.geometry import LineString, box, Point
site, out = sys.argv[1], sys.argv[2]
M = json.load(open(f'/home/user/prepilot/{site}_model.json')); J = np.array(M['junction_xy'])
segs = [shapely.ops.substring(LineString(l['axis']), 0, min(LineString(l['axis']).length, l['extent_ft'] + 30)).buffer(55) for l in M['legs']]
U = shapely.unary_union(segs + [Point(J).buffer(110)])
C = 120; x0, y0, x1, y1 = U.bounds; cells = []
for x in np.arange(x0, x1, C):
    for y in np.arange(y0, y1, C):
        if box(x, y, x + C, y + C).intersection(U).area > 0.08 * C * C: cells.append([x + C / 2, y + C / 2])
json.dump(cells, open(out, 'w')); print(site, len(cells))
