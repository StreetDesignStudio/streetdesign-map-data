"""Regularized crosswalk geometry from SITE_xw4.json (EPSG:2229) and a proof render over the aerial.
Edges: two parallel lines (skew from the paint), whole-ft perpendicular width, ended on the verified curb.
Continental bars: 2 ft wide at 5 ft centres, phase from the painted bars, parallel to traffic, ending on the edges,
dropped where less than 1 ft from a curb end."""
import sys, json, numpy as np, shapely, shapely.affinity
from shapely.geometry import LineString, Polygon, shape, mapping
from shapely.ops import unary_union
from PIL import Image, ImageDraw
from pyproj import Transformer
Image.MAX_IMAGE_PIXELS = None
site, outimg = sys.argv[1], sys.argv[2]
FR = {f['leg']: f for f in json.load(open(f'/home/user/prepilot/{site}_frames.json'))}
XW = json.load(open(f'/home/user/prepilot/{site}_xw4.json'))
dx, dy = json.load(open(f'/home/user/prepilot/{site}_datum.json'))['shift_ft']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
curbs = unary_union([shapely.affinity.translate(shape(f['geometry']), dx, dy) for f in L['boe_curb']['features']])
feats = []
for leg in XW:
    F = FR[leg['leg']]; t = np.array(F['t']); n = np.array(F['n']); O = np.array(F['origin'])
    P = lambda s, o: O + s * t + o * n
    for x in leg['crosswalks']:
        b = x['skew_b']; omid = (x['off_min'] + x['off_max']) / 2
        def clip(s0):
            # edge line s = s0 + b*o ; walk from omid outward to the first curb hit each way
            ends = []
            for sg in (-1, 1):
                os_ = np.array([omid, omid + sg * 95]); seg = LineString([P(s0 + b * o, o) for o in os_])
                h = seg.intersection(curbs); pts = [np.array(q.coords[0]) for q in getattr(h, 'geoms', [h]) if q.geom_type == 'Point']
                if pts:
                    p0 = P(s0 + b * omid, omid); q = min(pts, key=lambda q: np.linalg.norm(q - p0)); ends.append(float((q - O) @ n))
                else: ends.append(float(F['curb_right'] if sg < 0 else F['curb_left']))
            return ends
        en = clip(x['near_r']); ef = clip(x['far_r'])
        edge_n = LineString([P(x['near_r'] + b * o, o) for o in en]); edge_f = LineString([P(x['far_r'] + b * o, o) for o in ef])
        feats.append({'geometry': mapping(edge_n), 'properties': {'kind': 'crosswalk_edge', 'leg': leg['name'], 'side': 'near', 'width_ft': x['width']}})
        feats.append({'geometry': mapping(edge_f), 'properties': {'kind': 'crosswalk_edge', 'leg': leg['name'], 'side': 'far', 'width_ft': x['width']}})
        # lateral paint profile inside the band, from the straightened paint mask
        pm = np.load(f'/home/user/prepilot/xw/{site}_L{leg["leg"]}_paint.npy') > 0.5
        offs = np.arange(F['curb_right'] + 0.5, F['curb_left'] - 0.5, 0.2)[:pm.shape[0]]
        prof = np.zeros(len(offs))
        for i, o in enumerate(offs):
            a0 = int((x['near_r'] + b * o + 1.0) / 0.2); a1 = int((x['far_r'] + b * o - 1.0) / 0.2)
            if 0 <= a0 < a1 <= pm.shape[1]: prof[i] = pm[i, a0:a1].mean()
        best = None
        for pitch in np.arange(4.0, 9.01, 0.05):
            for bw in (1.5, 2.0, 2.5, 3.0):
                if bw > pitch - 1: continue
                for ph in np.arange(0, pitch, 0.1):
                    m = ((offs - ph) % pitch) < bw
                    sc_ = prof[m].mean() - prof[~m].mean()
                    if best is None or sc_ > best[0]: best = (sc_, pitch, bw, ph)
        _, pitch, bw, ph = best; pitch_r = round(pitch * 2) / 2
        # bars: every comb position between the curb ends (crosswalk runs curb to curb), 1 ft clear of each end
        lo_, hi_ = min(en[0], ef[0]) + 1.0, max(en[1], ef[1]) - 1.0
        quad = Polygon([P(x['near_r'] + b * en[0], en[0]), P(x['near_r'] + b * en[1], en[1]), P(x['far_r'] + b * ef[1], ef[1]), P(x['far_r'] + b * ef[0], ef[0])])
        cells = []; seen = 0
        for k in range(int(np.floor((lo_ - ph) / pitch)) - 1, int(np.ceil((hi_ - ph) / pitch)) + 2):
            o0 = ph + k * pitch
            if o0 >= lo_ and o0 + bw <= hi_:
                cells.append(o0 + bw / 2); m = (offs >= o0) & (offs < o0 + bw)
                seen += int(m.sum() > 3 and prof[m].mean() > 0.25)
        x['pitch_read'] = float(pitch); x['bar_w_read'] = bw; x['bars_drawn'] = len(cells); x['bars_seen'] = seen
        edge_n = LineString([P(x['near_r'] + b * o, o) for o in en]); edge_f = LineString([P(x['far_r'] + b * o, o) for o in ef])
        feats[-2]['geometry'] = mapping(edge_n); feats[-1]['geometry'] = mapping(edge_f)
        for oc in cells:
            full = Polygon([P(x['near_r'] + b * o, o) for o in (oc - bw / 2, oc + bw / 2)] + [P(x['far_r'] + b * o, o) for o in (oc + bw / 2, oc - bw / 2)])
            if not full.within(quad.buffer(0.05)) or full.distance(curbs) < 1.0: continue
            poly = full
            feats.append({'geometry': mapping(poly), 'properties': {'kind': 'crosswalk_bar', 'leg': leg['name']}})
        print(leg['name'], 'width', x['width'], 'skew deg %.1f' % np.degrees(np.arctan(b)), 'pitch %.2f bar %.1f bars drawn %d seen %d' % (pitch, bw, len(cells), seen), 'ends near', np.round(en, 1), 'far', np.round(ef, 1))
json.dump({'type': 'FeatureCollection', 'features': feats}, open(f'/home/user/prepilot/{site}_crosswalks_r0.geojson', 'w'))
# render
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
TO = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
J = np.array(json.load(open(f'/home/user/prepilot/{site}_model.json'))['junction_xy']); half = float(sys.argv[3]) if len(sys.argv) > 3 else 200
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
X0, Y0 = px(J[0] - half, J[1] + half); X1, Y1 = px(J[0] + half, J[1] - half); X0, Y0 = int(X0), int(Y0)
c = im.crop((X0, Y0, int(X1), int(Y1))); sc = 2; c = c.resize((c.width * sc, c.height * sc), Image.LANCZOS); d = ImageDraw.Draw(c)
def pl(g):
    xs, ys = np.array(g.coords).T; X, Y = px(xs, ys); return [((a - X0) * sc, (b_ - Y0) * sc) for a, b_ in zip(X, Y)]
for f in feats:
    g = shape(f['geometry'])
    if f['properties']['kind'] == 'crosswalk_bar': d.line(pl(g.exterior), fill=(255, 0, 255), width=2)
    else: d.line(pl(g), fill=(0, 255, 255), width=3)
c.save(outimg, quality=90); print(c.size)
