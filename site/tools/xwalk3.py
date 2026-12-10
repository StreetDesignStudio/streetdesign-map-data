"""Crosswalk reader v3: straight frame per leg (direction from the verified curb), lateral periodicity of paint.
For each leg: patch s 0..160 ft from junction centre, off between curbs; paint mask; for each s (0.2 ft) the lateral
paint profile in each third of the roadway; continental bars give a 3.5-6.5 ft period. Runs of high period score
give crosswalk near/far edges per third -> skew line. Transverse lines give coverage peaks."""
import sys, json, numpy as np, shapely, shapely.affinity
from PIL import Image
from scipy import ndimage
from pyproj import Transformer
from shapely.geometry import LineString, shape
from shapely.ops import unary_union
Image.MAX_IMAGE_PIXELS = None
site = sys.argv[1]
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
M = json.load(open(f'/home/user/prepilot/{site}_model.json')); J = np.array(M['junction_xy'])
dx, dy = json.load(open(f'/home/user/prepilot/{site}_datum.json'))['shift_ft']
A = np.asarray(Image.open(f'{D}/{site}_aerial.jpg').convert('RGB'), dtype=np.float32)
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
L = json.load(open(f'/home/user/prepilot/{site}_local.json'))
curbs = unary_union([shapely.affinity.translate(shape(f['geometry']), dx, dy) for f in L['boe_curb']['features']])
FR = json.load(open(f'/home/user/prepilot/{site}_frames.json'))
R = 0.2; out = {'site': site, 'legs': []}
for li, leg in enumerate(M['legs']):
    F = FR[li]; t = np.array(F['t']); n = np.array(F['n']); J0 = np.array(F['origin']); lft = F['curb_left']; rgt = F['curb_right']
    ss = np.arange(0, 240, R); offs = np.arange(rgt + 0.5, lft - 0.5, R)
    P = J0[None, None, :] + ss[None, :, None] * t + offs[:, None, None] * n
    X, Y = px(P[..., 0].ravel(), P[..., 1].ravel())
    img = np.stack([ndimage.map_coordinates(A[..., c], [Y, X], order=1).reshape(P.shape[:2]) for c in range(3)], -1)
    v = img.max(-1); sat = (img.max(-1) - img.min(-1)) / np.maximum(v, 1)
    bg = ndimage.median_filter(v, size=(61, 61))
    paint = ((v > bg + 22) & (sat < 0.35)).astype(np.float32)
    np.save(f'/home/user/prepilot/xw/{site}_L{li}_img.npy', img.astype(np.uint8)); np.save(f'/home/user/prepilot/xw/{site}_L{li}_paint.npy', paint)
    # period score in thirds of the roadway
    thirds = np.array_split(np.arange(len(offs)), max(4, int((lft - rgt) // 7)))
    per = np.zeros((len(thirds), len(ss))); cov = np.zeros(len(ss))
    pf = ndimage.uniform_filter1d(paint, 5, axis=1)  # 1 ft along s
    cov = pf.mean(0)
    for k, idx in enumerate(thirds):
        prof = pf[idx] - pf[idx].mean(0)
        F = np.abs(np.fft.rfft(prof, axis=0)) ** 2; fr = np.fft.rfftfreq(len(idx), R)
        band = (fr > 1 / 6.5) & (fr < 1 / 3.5)
        per[k] = F[band].sum(0) / (F[1:].sum(0) + 1e-6) * (pf[idx].mean(0) > 0.2)
    rec = {'leg': li, 'name': leg['name'], 'bearing_fit': float((np.degrees(np.arctan2(t[0], t[1])) + 360) % 360), 'curb_left': lft, 'curb_right': rgt, 'thirds': []}
    for k, idx in enumerate(thirds):
        sc = ndimage.uniform_filter1d(per[k], 15)
        on = sc > 0.3; lab, nl = ndimage.label(on); runs = []
        for q in range(1, nl + 1):
            ii = np.where(lab == q)[0]
            if (ii[-1] - ii[0]) * R >= 5: runs.append((float(ss[ii[0]]), float(ss[ii[-1]]), float(sc[ii].mean())))
        rec['thirds'].append({'off_mid': float(offs[idx].mean()), 'runs': runs})
    # transverse candidates: coverage peaks
    cv = ndimage.uniform_filter1d(cov, 3); pk = []
    for i in range(5, len(ss) - 5):
        if cv[i] == cv[i - 5:i + 6].max() and cv[i] > 0.45: pk.append((float(ss[i]), float(cv[i])))
    rec['coverage_peaks'] = pk
    out['legs'].append(rec)
    print(li, leg['name'], round(rec['bearing_fit'], 1), 'curbs', round(rgt, 1), round(lft, 1))
    for th in rec['thirds']: print('   third', round(th['off_mid'], 1), [(round(a, 1), round(b_, 1), round(c, 2)) for a, b_, c in th['runs']])
    print('   peaks', [(round(a, 1), round(c, 2)) for a, c in pk][:12])
json.dump(out, open(f'/home/user/prepilot/{site}_xw3.json', 'w'))
