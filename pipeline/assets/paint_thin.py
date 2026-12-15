"""Aerial consistency of laser-derived stripe candidates.

The common image grid is oversampled. Work at the original aerial resolution
along the candidate, measuring a bright ridge between two matched shoulders.
Only the independent, scene-wide alignment may move sample locations.
This test cannot establish width, direction, legality, absence or currentness.
The thresholds below are screening parameters, not engineering tolerances.
"""
from math import floor,hypot
import cv2
import numpy as np

from placement import require


def _raster(scene,native):
    rgb=scene['aerial'].astype(np.float32)
    d=scene['step']
    gray=rgb.mean(axis=2)
    visible=(gray>54)&(gray<247)&(rgb[:,:,1]-rgb[:,:,0]<24)
    # Broad bright islands can be vehicles. Use a disk larger than a blurred
    # single stripe, then keep the original roof footprint out of the samples.
    radius=max(1,round(native/d))
    kernel=cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*radius+1,)*2)
    opened=cv2.morphologyEx(gray,cv2.MORPH_OPEN,kernel)
    base=cv2.GaussianBlur(gray,(0,0),4*native/d)
    roof=(opened>140)&(opened>base+18)
    road=scene['pavement'].astype(bool)&scene['valid'].astype(bool)
    return gray,visible,roof,road


def _points(scene,item,native):
    """Uniform arc-length stations. Curves use a separate normal at every sample."""
    p=np.asarray(item['geometry']['coordinates'],float)
    keep=np.r_[True,np.hypot(*np.diff(p,axis=0).T)>1.e-6]
    p=p[keep]
    require(len(p)>=2 and np.all(np.isfinite(p)),'Invalid thin-stroke coordinates')
    distances=np.r_[0.,np.cumsum(np.hypot(*np.diff(p,axis=0).T))]
    length=float(distances[-1])
    count=max(1,floor(length/native))
    s=(np.arange(count)+.5)*length/count
    def xy(q):
        return np.column_stack([np.interp(q,distances,v) for v in p.T])
    along=xy(s+.45*native)-xy(s-.45*native)
    norm=np.hypot(*along.T)
    normal=np.column_stack([along[:,1],-along[:,0]])/np.maximum(norm[:,None],1e-6)
    offsets=np.arange(-4,5)*native/2
    locations=xy(s)[:,None,:]-scene['center']+normal[:,None,:]*offsets[None,:,None]
    grid=locations*[1/scene['step'],-1/scene['step']]+(np.array(scene['valid'].shape[::-1])-1)/2
    return s,grid.astype(np.float32),norm>.5*native


def _sample(raster,xy,offset,d):
    gray,visible,roof,road=raster
    aligned=xy+(np.asarray(offset,dtype='f')*[1/d,-1/d]).astype('f')
    def read(src,pos):
        return cv2.remap(src,pos,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    values=read(gray,aligned)
    # Flank samples outside the roadway, image, or sensor support do not count
    # as evidence that the center is lighter.
    good=(read(visible,aligned)>.999)&(read(road,xy)>.999)
    broad=read(roof,aligned)>.001
    return values,good.all(axis=1),broad.any(axis=1)


def _evaluate(scene,item,native,raster,offset,uncertain):
    s,grid,tangent=_points(scene,item,native)
    values,clear,roof=_sample(raster,grid,offset,scene['step'])
    left=values[:,:2].mean(axis=1)
    right=values[:,-2:].mean(axis=1)
    peak=(values[:,3]+2*values[:,4]+values[:,5])*.25
    contrast=peak-np.maximum(left,right)
    # Broad bright plateaus and one-sided curb or shadow edges cannot pass.
    broad=(np.minimum(values[:,2]-left,values[:,6]-right)>.70*(peak-(left+right)/2))&(contrast>=6)
    visible=clear&~roof&~broad&tangent
    shoulders=(values[:,2]+values[:,6])/2
    # Lateral centroid is only a diagnostic. Never center the test on a
    # convenient nearby peak or change coordinates to match the second image.
    resid=np.maximum(0,values[:,2:7]-np.maximum(left,right)[:,None])
    offset_cells=resid@np.arange(-2,3)/2/np.maximum(resid.sum(axis=1),1.e-5)
    match=visible&(contrast>=6)&(peak-shoulders>=3)&(np.abs(offset_cells)<=.42)
    n=len(s);v=int(visible.sum());m=int(match.sum())
    flags=[]
    if uncertain:flags.append('registration_indeterminate')
    if n<4:flags.append('too_few_native_stations')
    if v<4 or v<.70*n:flags.append('insufficient_clear_pavement')
    if item.get('pattern') in ('double','combination') and (item.get('spacing_ft') or 0)<1.5*native:
        flags.append('paired_stripes_unresolved')
    if m<4 or m<.65*v or m<.55*n:flags.append('weak_or_intermittent_ridge')
    if n>=4 and not (match[:n//2].any() and match[(n+1)//2:].any()):
        flags.append('support_localized')
    # Keep samples by station rather than using a positive result to fill gaps.
    spans=[]
    for idx in np.flatnonzero(match):
        if idx and match[idx-1]:spans[-1][1]=round(float(s[idx]),3)
        else:spans.append([round(float(s[idx]),3)]*2)
    return dict(status='indeterminate' if flags else 'supported',flags=flags,
        native_pixel_ft=round(native,3),stations=n,visible=v,matched=m,
        visible_fraction=round(v/n,4),matched_fraction=round(m/n,4),
        obscured_stations=int((~clear).sum()),broad_stations=int((roof|broad).sum()),
        contrast_dn=round(float(np.median(contrast[visible])),2) if v else None,
        offset_ft=round(float(np.median(offset_cells[match]))*native,3) if m else None,
        sample_shift_ft=list(offset),ridge_spans_ft=spans,release_authorized=False)


def check(scene,entities,alignment=None):
    """Return JSON-ready diagnostics by stroke ID. Inputs are read-only.

    The independent scene alignment is in east/north feet. Match spans are
    along the feature from its first vertex. A masked or flat image is always
    indeterminate. No image omission is a direct contradiction.
    """
    strokes=[e for e in entities if e['family']=='longitudinal']
    if not strokes:return {}
    if alignment is None:
        from paint_verify import images
        alignment=images(scene)['alignment']
    require(len({e['id'] for e in strokes})==len(strokes),'Duplicate stripe ID')
    native=float(scene['source']['aerial']['pixel_m'])*(3937/1200)
    require(native>=scene['step'] and np.isfinite(native),'Invalid native pixel size')
    offset=tuple(float(alignment[k]) for k in ('suggested_dx_ft','suggested_dy_ft'))
    uncertain=bool(alignment['uncertain'] or hypot(*offset)>2*native)
    if uncertain:offset=(0.,0.)
    # Convert masks once per scene, not per feature.
    raster=tuple(x.astype('f',copy=False) for x in _raster(scene,native))
    return {e['id']:_evaluate(scene,e,native,raster,offset,uncertain) for e in strokes}


def shift_test(scene,entities,alignment=None,feet=6.):
    """Translate each stroke across its chord both ways for a specificity probe.

    The default displacement is beyond the nominal NAIP measurement flanks.
    Shifted strokes can hit real bordering paint. Their positive fraction is
    not a false-positive estimate. Never use these probes to place a stripe.
    """
    require(np.isfinite(feet) and feet>0,'Invalid lateral control offset')
    controls=[]
    for item in entities:
        if item['family']!='longitudinal':continue
        points=np.asarray(item['geometry']['coordinates'],float)
        dx,dy=points[-1]-points[0]
        require(hypot(dx,dy)>1.e-6,'A lateral control requires an open stroke')
        normal=np.array([dy,-dx])/hypot(dx,dy)
        for sign in (-1,1):
            coords=points+normal*sign*feet
            controls.append(dict(item,id=f"{item['id']}:{sign}",
                    geometry=dict(item['geometry'],coordinates=coords.tolist())))
    results=check(scene,controls,alignment)
    return dict(displacement_ft=float(feet),trials=len(results),
                supported=sum(r['status']=='supported' for r in results.values()),
                enough_visible=sum(r['visible']>=4 and r['visible']>=.7*r['stations']
                                   for r in results.values()),release_authorized=False)
