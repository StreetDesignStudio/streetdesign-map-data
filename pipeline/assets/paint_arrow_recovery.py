"""Secondary A24A turn fits. No movement, track, width or signal can be inferred.

The primary proposal search is reused. A skewed or worn simple turn can
retain two distinct bright parts despite failure of a lane-context test or
absolute intensity cutoff. Require both parts against the local pavement,
compare alternate classes, and refuse already claimed paint. Diagnostic
thresholds are specific to normalized reflectance, not design tolerances.
"""
import math
import cv2
import numpy as np
from shapely.affinity import rotate, scale, translate
from shapely.geometry import shape, mapping
import paint_arrows as arrows


def _fit(patch,mask,step,pos):
    i,j,rad=pos
    slack=max(1,round(1./step))
    a,b=max(0,i-slack),max(0,j-slack)
    tile=patch[a:i+2*rad+1+slack,b:j+2*rad+1+slack]
    def score(k,angle,size):
        kernel=arrows._kernel(k,step,angle,size)[0]
        _,v,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(tile,kernel,cv2.TM_CCOEFF_NORMED))
        return v,k,angle,size,a+y,b+x
    turns=('left','right')
    coarse=max(score(k,h,1) for k in turns for h in (0,180))
    if coarse[0]<.52:return
    base=180 if coarse[2] else 0
    def best(k):
        return max(score(k,base+angle,size) for angle in range(-25,26,5) for size in (.9,1,1.1))
    fits=[best(k) for k in turns]
    if max(fits)[0]<.59:return
    fits.extend(best(k) for k in arrows.source.KINDS if k not in turns)
    # The opposite heading is a competing interpretation even if it is
    # the same nominal turn. Compare the full alternative silhouette.
    reverse=max(score(k,180-base+angle,1) for angle in (-20,-10,0,10,20) for k in arrows.source.KINDS)
    fits.sort(reverse=True)
    v,kind,angle,size,i,j=fits[0]
    gap=v-max(reverse[0],fits[1][0])
    if kind not in turns or gap<.05:return
    target,core,parts,_=arrows._kernel(kind,step,angle,size)
    cut=np.s_[i:i+2*rad+1,j:j+2*rad+1]
    data,good=patch[cut],mask[cut]
    bg=(target<.08)&good
    if not good[core].all() or bg.mean()<.60:return
    dark=float(np.median(data[bg]))
    contrast=float(data[core].mean())-dark
    # Near-black surroundings create spurious isolated peaks at shadow edges.
    if contrast<.16 or (contrast>.4 and dark<.08):return
    level=dark+max(.10,.45*contrast)
    signal=good & (data>=level)
    support=float(signal[core].mean())
    pieces=[float(signal[p].mean()) for p in parts]
    if support<.78 or min(pieces)<.68 or signal[bg].mean()>.24:return
    if min(float(data[p].mean())-dark for p in parts)<.12:return
    return dict(kind=kind,angle=angle,size=size,row=int(i+rad),col=int(j+rad),
                weak_class=True,score=round(float(v),4),margin=round(float(gap),4),
                scores={r[1]:round(float(r[0]),4) for r in fits},
                reverse=round(float(reverse[0]),4),coverage=1.,support=round(support,4),
                parts=[round(p,4) for p in pieces],contrast=round(contrast,4),
                threshold=round(level,4),method='local_turn_parts')


def _radiometry(raw,step,fit):
    """Check original USGS intensity. Local enhancement can magnify road texture.

    Use only a sampled road background within the template window. Require an absolute
    contrast spanning at least a quarter of the fixed 21000-DN stretch as
    well as 15 percent of local pavement return. Tied to this source scale.
    """
    if raw is None:return False
    target,core,parts,_=arrows._kernel(fit['kind'],step,fit['angle'],fit['size'])
    n=len(core)//2
    y,x=fit['row'],fit['col']
    cut=raw[y-n:y+n+1,x-n:x+n+1]
    bg=(target<.08)&(cut>0)
    if bg.mean()<.60:return False
    floor=float(np.median(cut[bg]))
    rise=float(np.mean(cut[core]))-floor
    required=max(.25*21000,.15*floor)
    if rise<required or min(float(np.mean(cut[p]))-floor for p in parts)<.65*required:return False
    fit.update(raw_background_dn=round(floor,2),raw_rise_dn=round(rise,2))
    return True


def recover(scene,entities,ops):
    """Return additional unresolved turns only, leaving the primary set untouched."""
    if 'raw' not in scene:return []
    occupied=[shape(e['geometry']) for e in entities]
    proposed=[]
    step=float(scene['step'])
    for arm in sorted(scene['arms'],key=lambda a:a['id']):
        patch,mask,u,r=arrows._approach(scene,arm)
        if patch is None:continue
        mid=(scene['raw'].shape[0]-1)/2
        half=patch.shape[1]//2
        matrix=np.array([[r[0],u[0],mid-half*r[0]],[-r[1],-u[1],mid+half*r[1]]])
        raw=cv2.warpAffine(scene['raw'].astype('f'),matrix,patch.shape[::-1],
                           flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP)
        raw[~mask]=0
        for pos in arrows._peaks(patch,mask,step):
            f=_fit(patch,mask,step,pos)
            if not f or not _radiometry(raw,step,f):continue
            station=f['row']*step
            lateral=(f['col']-patch.shape[1]//2)*step
            center=np.asarray(scene['center'])+u*station+r*lateral
            heading=(arm['outbound_deg']+180+f['angle'])%360
            contour,meta=arrows._library()[f['kind']]
            glyph=scale(contour,f['size'],f['size'],origin=(0,0))
            x0,y0,x1,y1=glyph.bounds
            poly=translate(rotate(glyph,-heading,origin=(0,0)),*center)
            if any(poly.intersects(other) for other in occupied):continue
            flags,lanes=arrows._context(arm,entities,ops.get(arm['id'],{}),station,-lateral,poly,f)
            proposed.append(dict(family='arrow',arm=arm['id'],geometry=mapping(poly),
                confidence=min(f['score'],1.),group=f"{scene['id']}:{arm['id']}:secondary:{f['row']}:{f['col']}",
                width_ft=round(x1-x0,3),length_ft=round(y1-y0,3),arrow_kind=f['kind'],
                heading_deg=round(heading,3),station_ft=round(station,2),offset_ft=round(-lateral,2),
                lane_groups=lanes,control=arm.get('control','unknown'),flags=['arrow_recovery',*flags],
                fit=f,template=meta['id'],template_sha256=arrows.source.TEMPLATE_SHA,
                mirrored=f['kind'] in arrows.source.MIRROR,geometry_basis='fitted_template',
                center_ft=center.tolist(),release_authorized=False))
    keep=[]
    for item in sorted(proposed,key=lambda e:-e['confidence']):
        if any(math.dist(item['center_ft'],e['center_ft'])<5 or
               shape(item['geometry']).intersects(shape(e['geometry'])) for e in keep):continue
        keep.append(item)
    return keep
