"""Private hypotheses from reflectance, constrained by road and approach geometry.

Match calibrated A24A silhouettes to the measured image, never to an inventory.
Keep missing paint, reverse headings, operational conflicts and class ties open.
The returned polygon models the fitted glyph, not an observed paint boundary.
"""
from functools import lru_cache
import math

import cv2
import numpy as np
import shapely as sh
from shapely.affinity import rotate, scale, translate
from shapely.geometry import mapping

import engineering_arrows as source


@lru_cache(maxsize=1)
def _library():
    entries = source.library()
    return {k: (source.contour(k, entries), entries[source.MIRROR.get(k, k)])
            for k in source.KINDS}


@lru_cache(maxsize=512)
def _kernel(kind, step, angle, size):
    """Cell-centred, subpixel sampled silhouettes, plus independent head and tail masks."""
    shape, _ = _library()[kind]
    radius = math.ceil(7.6 / step)
    rr, cc = np.mgrid[-radius:radius+1, -radius:radius+1]
    a = math.radians(angle)
    x = (cc * math.cos(a) + rr * math.sin(a)) * step / size
    y = (cc * math.sin(a) - rr * math.cos(a)) * step / size
    d = step / (4 * size)
    ink = sum(sh.contains_xy(shape, x+i, y+j).astype('f') for i in (-d,d) for j in (-d,d)) / 4
    target = cv2.GaussianBlur(ink, (5,5), .8)
    core = ink > .5
    # A lane stripe can explain the shaft. It cannot explain a turn or the flared head.
    if kind in ('left','right'):
        features = [core & (y < -1.2), core & ((x if kind=='left' else -x) < -.45)]
    else:
        shaft_x = float(np.mean(x[core & (y < -3)]))
        features = [core & (y < -3), core & (y > 0) & (np.abs(x-shaft_x) > .65)]
        if kind != 'through':
            features.append(core & ((x-shaft_x if kind=='through-left' else shaft_x-x) < -1.15))
    shoulders = None
    if kind == 'through':
        shoulders = (np.abs(x) >= .65) & (np.abs(x) <= 1.25) & (y < -.9) & (y > -3.6)
    return target, core, features, shoulders


def _approach(scene, arm):
    """Rectify to a corridor. Rows increase away from the node, columns to driver right."""
    step = scene['step']
    data = scene['intensity']
    mid = (data.shape[0]-1) / 2
    rad = math.radians(arm['outbound_deg'])
    u = np.array([math.sin(rad), math.cos(rad)])
    r = np.array([-u[1], u[0]])
    half = math.ceil(54/step)
    M = np.array([[r[0], u[0], mid-half*r[0]], [-r[1], -u[1], mid+half*r[1]]])
    size = (2*half+1, math.ceil(mid*math.sqrt(2))+1)
    valid = scene['valid'] & scene['pavement'] & np.isfinite(data)
    def warp(arr, interp):
        return cv2.warpAffine(arr, M, size, flags=interp | cv2.WARP_INVERSE_MAP)
    mask = warp(valid.astype('f'), cv2.INTER_LINEAR) > .999
    if not mask.any():
        return None, mask, u, r
    # Use a neutral value in the padded area. Missing coverage never counts as contrast.
    patch = warp(np.where(valid, data, .22).astype('f'), cv2.INTER_LINEAR)
    patch[~mask] = .22
    # Estimate continuous longitudinal paint separately from local glyphs.
    long = cv2.morphologyEx(cv2.GaussianBlur(patch, (3,3), .7),
                            cv2.MORPH_OPEN, np.ones((int(14/step)|1,1),np.uint8))
    local = cv2.blur(patch,(int(13/step)|1,1))
    patch = np.clip(patch - np.maximum(long-np.minimum(local,.35),0), 0., 1.)
    return patch, mask, u, r


def _peaks(patch, mask, step):
    """Initial correlation search. Keep the strongest local peak across all classes."""
    peak = None
    for kind in source.KINDS:
        for angle in (0,180):
            target = _kernel(kind,step,angle,1)[0]
            score = cv2.matchTemplate(patch,target,cv2.TM_CCOEFF_NORMED)
            score[score < (.765 if kind=='through' else .68 if '-' in kind else .487)] = 0
            peak = score if peak is None else np.maximum(peak, score)
    rad = target.shape[0] // 2
    high = cv2.dilate(peak, np.ones((2*int(3/step)+1,)*2, np.uint8))
    rr,cc = np.nonzero((peak >= .48) & (peak == high))
    for i,j in zip(rr,cc):
        station = (i+rad)*step
        lateral = (j+rad-patch.shape[1]//2)*step
        if station < 14 or abs(lateral) > min(44,station*.9):
            continue
        if not mask[i+rad,j+rad]:
            continue
        cut = patch[i:i+2*rad+1,j:j+2*rad+1]
        if cut.max() >= .54 and cut.std() > .085:
            yield i,j,rad


def _supported_turn(core_valid,support,parts):
    """Rescue only sampled glyphs with both a visible shaft and a visible turn head."""
    return bool(core_valid.size and core_valid.all() and support>=.8 and
                len(parts)==2 and min(parts)>=.75)


def _fit(patch, mask, step, pos):
    """Search translation then refine scale and heading. Preserve runner-up evidence."""
    i,j,rad = pos
    slack = max(1,round(.85/step))
    a,b = max(0,i-slack),max(0,j-slack)
    tile = patch[a:i+2*rad+1+slack,b:j+2*rad+1+slack]
    def best(kind, angles, sizes):
        scores = []
        for angle in angles:
            for size in sizes:
                kernel = _kernel(kind,step,angle,size)[0]
                _,value,_,(x,y) = cv2.minMaxLoc(cv2.matchTemplate(tile,kernel,cv2.TM_CCOEFF_NORMED))
                scores.append((value,kind,angle,size,a+y,b+x))
        return max(scores)
    first = [best(k,(0,180),(1,)) for k in source.KINDS]
    coarse = max(first)[0]
    fits = []
    for fit in first:
        v,k,angle,*_ = fit
        if v >= coarse-.11:
            fit = best(k,range(angle-10,angle+11,5),(.9,1,1.1))
        fits.append(fit)
    fits.sort(reverse=True)
    value,kind,angle,size,i,j = fits[0]
    margin = value-fits[1][0]
    # Two possible outcomes for a worn turn. A weak fit needs a strong
    # distinction from all competing classes and support at both ends.
    ambiguous = value < .73 and (margin < .14 or (value < .64 and margin < .21))
    # Keep a weaker turn match only if the entire glyph was sampled and
    # its separate shaft and turn head have strong physical support.
    if ambiguous and (kind not in ('left','right') or value < .58 or margin < .09):
        return
    target,core,features,shoulders = _kernel(kind,step,angle,size)
    cut = np.s_[i:i+2*rad+1,j:j+2*rad+1]
    data, good = patch[cut], mask[cut]
    fg,bg = core & good, (target < .08) & good
    if value < (.80 if kind=="through" else .72 if "-" in kind else .51) or fg.sum() < .66*core.sum() or bg.sum() < .5*good.size:
        return
    dark = float(np.median(data[bg]))
    contrast = float(data[fg].mean()) - dark
    threshold = max(.46, dark + .20)
    signal = good & (data >= threshold)
    support = float(signal[core].mean())
    parts = [float(signal[f].mean()) if f.any() else 0.0 for f in features]
    if shoulders is not None:
        # Reject uniform dash/stripe widths, including isolated lane dashes.
        wings = features[1] & good
        neck = shoulders & good
        if not wings.any() or not neck.any() or data[wings].mean()-data[neck].mean() < .11:
            return
    if contrast < .20 or support < .52 or min(parts) < (.65 if value < .64 else .37):
        return
    if ambiguous and not _supported_turn(good[core],support,parts):
        return
    return dict(kind=kind, weak_class=bool(ambiguous), angle=angle, size=size, row=int(i+rad), col=int(j+rad),
                score=round(float(value),4), margin=round(value-fits[1][0],4),
                scores={f[1]:round(float(f[0]),4) for f in fits},
                coverage=round(float(good[core].mean()),4), support=round(support,4),
                parts=[round(p,4) for p in parts], contrast=round(contrast,4))


def _context(arm, lines, ops, station, offset, polygon, f):
    """Tie a fit to a supported lane where possible. Never turn a cue into permission."""
    flags = []
    if f['score'] < .64 or f['coverage'] < .97 or f['support'] < .80 or min(f['parts']) < .65:
        flags.append('partial')
    if f['margin'] < .07 or f.get('weak_class'):
        flags.append('ambiguous_class')
    if f['angle'] > 90:
        flags.append('outbound_heading')
    if arm.get('control','unknown') in ('unknown','unresolved','mixed','signal_context',None):
        flags.append('unresolved_control')
    allowed = ops.get('allowed_movements')
    if allowed is not None and not set(f['kind'].split('-')).issubset(allowed):
        flags.append('movement_conflict')
    lanes = [lane['groups'] for lane in ops.get('lane_bands',())
             if lane['station_ft'][0] <= station <= lane['station_ft'][1]
             and abs(offset-lane['offset_ft']) < lane['width_ft']*.33]
    if len(lanes) != 1:
        flags.append('unresolved_lane')
    for line in lines:
        if line['arm']==arm['id'] and line['family'] in ('channelization','longitudinal'):
            if polygon.intersection(sh.geometry.shape(line['geometry'])).length > 1.:
                flags.append('line_overlap')
                break
    return flags, lanes


def detect(scene, lines, operations):
    """Detect separate glyphs from pixels. Report offsets to the right looking outward."""
    candidates = []
    step = float(scene['step'])
    for arm in sorted(scene['arms'], key=lambda x:x['id']):
        patch,mask,u,r = _approach(scene,arm)
        if patch is None:
            continue
        for pos in _peaks(patch,mask,step):
            f = _fit(patch,mask,step,pos)
            if not f:
                continue
            station = f['row']*step
            lateral = (f['col']-patch.shape[1]//2)*step
            center = np.array(scene['center']) + u*station + r*lateral
            heading = (arm['outbound_deg']+180+f['angle'])%360
            shape, meta = _library()[f['kind']]
            scale_ft = f['size']
            glyph = scale(shape,scale_ft,scale_ft,origin=(0,0))
            x0,y0,x1,y1 = glyph.bounds
            polygon = translate(rotate(glyph,-heading,origin=(0,0)), *center)
            flags,lanes = _context(arm,lines,operations.get(arm['id'],{}),station,-lateral,polygon,f)
            if f['weak_class']:
                # Opposing turn arrows may share the same lane. Keep heading
                # conflicts explicit. Never accept an intersecting line as a glyph.
                if 'line_overlap' in flags:
                    continue
            elif f['score'] < .70 and (('outbound_heading' in flags or 'line_overlap' in flags)
                                       or (not lanes and f['margin'] < .20)):
                continue
            candidates.append(dict(family='arrow',arm=arm['id'],geometry=mapping(polygon),
                confidence=min(f['score'],1.),group=f"{scene['id']}:{arm['id']}:arrow:{f['row']}:{f['col']}",
                width_ft=round(x1-x0,3),length_ft=round(y1-y0,3),arrow_kind=f['kind'],
                heading_deg=round(heading,3),station_ft=round(station,2),offset_ft=round(-lateral,2),lane_groups=lanes,
                control=arm.get('control','unknown'), flags=flags, fit=f, template=meta['id'],
                template_sha256=source.TEMPLATE_SHA, mirrored=f['kind'] in source.MIRROR,
                geometry_basis='fitted_template', center_ft=center.tolist(), release_authorized=False))
    keep=[]
    # A secondary, ambiguous hypothesis cannot displace a primary fit.
    for item in sorted(candidates,key=lambda x:(x['fit']['weak_class'],-x['confidence'])):
        if not any(math.dist(item['center_ft'],t['center_ft']) < 5 for t in keep):
            keep.append(item)
    return keep
