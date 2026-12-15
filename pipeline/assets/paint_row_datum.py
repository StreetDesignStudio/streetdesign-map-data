"""Small, jointly measured crosswalk bar bearing corrections in US survey feet.

Sample the two painted edges separately at multiple distances along each
stripe. Estimate drift with one vote per stripe. Rotate the bar axes about
their nominal midpoints, holding the two observed crossing boundaries fixed
in world coordinates. A supported skew remains skewed, even on an oblique
approach. Do not add bars or extend an abbreviated end.
"""
from collections import defaultdict
import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape

from paint_bar_recovery import _mask
from paint_transverse_evidence import axis
from placement import digest


def _measure(sc,group):
    """Return per-stripe slopes and observed side offsets at 19 transects."""
    row=group[0]['row_fit']
    u=np.array(row['axis_xy']);v=np.array([u[1],-u[0]])
    a,b=row['cut_intercepts_ft']
    pitch=row['pitch_ft'];width=row['width_ft'];m=row['slope']
    if not (6.<b-a<26 and 1.1<width<.72*pitch):return
    dx=np.linspace(-.49*pitch,.49*pitch,41)
    height=np.linspace(-.385,.385,19)*(b-a)
    q=np.array([e['row_fit']['offset_ft'] for e in group])
    x=q[:,None,None]+dx
    y=(a+b)/2+m*x+height[None,:,None]
    pos=x[...,None]*v+y[...,None]*u
    d=sc['step'];origin=(np.array(sc['valid'].shape[::-1])-1)/2
    ij=(pos*[1/d,-1/d]+origin).astype('f')
    def sample(img):
        return cv2.remap(img,ij.reshape(-1,len(dx),2),None,cv2.INTER_LINEAR).reshape(ij.shape[:-1])
    z=sample(sc['_signal'])
    clear=sample(sc['_clear']).min(axis=2)>.999
    core=z[:,:,abs(dx)<.165*width].mean(axis=2)
    sides=[];valid=clear.copy()
    for zz in [z[:,:,20::-1],z[:,:,20:]]:
        flank=np.median(zz[:,:,-3:],axis=2)
        cut=(core+flank)*.5
        end=np.argmax(zz<cut[:,:,None],axis=2)
        valid&=(core>flank+.145)&(end>=2)&(end<=19)
        inside=np.take_along_axis(zz,(end-1)[:,:,None],axis=2)[:,:,0]
        outside=np.take_along_axis(zz,end[:,:,None],axis=2)[:,:,0]
        cross=(end-1)+(inside-cut)/np.maximum(inside-outside,1.e-6)
        sides.append(cross*(dx[1]-dx[0]))
    thick=sides[0]+sides[1]
    valid&=(thick>.65*width)&(thick<1.4*width)
    # Deviations from the candidate side locations. One side brightening
    # without matching drift at the opposite side is not an angle estimate.
    sides=np.stack([width*.5-sides[0],sides[1]-width*.5],axis=2)
    slopes=[];samples=[]
    for i,ok in enumerate(valid):
        if ok.sum()<12 or min(ok[:6].sum(),ok[-6:].sum())<3:continue
        h=height[ok];edges=sides[i,ok]
        j,k=np.triu_indices(len(h),1)
        far=h[k]-h[j]>.30*(b-a)
        rise=np.median((edges[k[far]]-edges[j[far]])/(h[k[far]]-h[j[far]])[:,None],axis=0)
        residual=edges-rise*h[:,None]
        if np.median(abs(residual-np.median(residual,axis=0)))>.5*d:continue
        if abs(rise.mean())>.115 or np.ptp(rise)>.105:continue
        slopes.append(rise);samples.append((h,edges))
    if len(slopes)<max(4,.55*len(group)):return
    return np.array(slopes),samples


def _estimate(slopes,samples,row,d):
    """Compare an orthogonal and a free-skew fit against measured edges."""
    length=np.ptp(row['cut_intercepts_ft'])
    m=row['slope']
    k=np.median(slopes.mean(axis=1))
    k0=-m/(1+m*m)
    err=np.median(abs(slopes.mean(axis=1)-k))
    if err>.042:return
    if abs(k)*length*.5>min(.7,.32*row['width_ft']):return
    if abs(k)>.073:return
    # Compare at each end independently of center error. The paired
    # outer transects are less affected by occlusion in the middle.
    def loss(slope):
        res=[]
        for h,e in samples:
            low=h<-.17*length; high=h>.17*length
            delta=e-slope*h[:,None]
            res.append(np.median(delta[high],axis=0)-np.median(delta[low],axis=0))
        return float(np.median(abs(np.array(res))))
    old=loss(0)
    # A subtle square-up must reduce drift. Larger turns need paired
    # agreement from both edges and the free-skew fit below.
    square=(abs(m)<.035 and abs(k0)*length*.5<.20*d and
            abs(k0-k)*length*.5<.20*d and loss(k0)<old-.01*d)
    if square:
        turn=k0;mode='orthogonal'
    else:
        turn=k*.83;mode='measured_skew'
        if np.sum(slopes.mean(axis=1)*turn>0)<.60*len(slopes):return
        if np.any(np.median(slopes,axis=0)*turn<=0):return
    if abs(turn)*length*.5<.065*d:return
    new=loss(turn)
    # For a non-orthogonal adjustment the gain must exceed both the
    # grid noise floor and a material fraction of the existing drift.
    if not square and new>old-max(.03*d,.15*old):return
    return turn,dict(mode=mode,measured_bars=len(slopes),old_edge_drift_ft=round(old,4),
                     new_edge_drift_ft=round(new,4),slope_mad=round(float(err),5))


def _proposal(group,turn,notes):
    """Change basis without moving measured cut lines or nominal centers."""
    base=group[0]['row_fit']
    m=base['slope']
    a,b=base['cut_intercepts_ft']
    u=np.array(base['axis_xy'])
    v=np.array([u[1],-u[0]])
    t=turn/(1+turn*m)
    scale=(1-t*m)/np.hypot(1,t)
    direction=(u+t*v)/np.hypot(1,t)
    normal=np.array([direction[1],-direction[0]])
    slope=(m+t)/(1-m*t)
    if abs(slope)<1.e-10:slope=0.
    origin=np.array(base['origin_xy'])
    width=base['width_ft']*scale;pitch=base['pitch_ft']*scale
    geometry=dict(axis_xy=direction.tolist(),width_ft=float(width),pitch_ft=float(pitch),
                  cut_intercepts_ft=[float(a/scale),float(b/scale)],slope=float(slope))
    key=digest([base['fit_id'],geometry])[:20]
    for e in group:
        row=e['row_fit']
        prior=np.asarray(e['geometry']['coordinates'][0][:4])-origin
        h=(prior@u)-(prior@v)*m
        # A rigidly transformed cut remains in place even if it was
        # shorter than the nominal template, e.g. at a curb return.
        loc=row['offset_ft']
        q=scale*(loc-turn*(a+b)/2)
        if np.max(abs((prior@v)-loc))>base['width_ft']/2+1.e-4:return
        if np.max(abs(h-(a+b)/2))*abs(turn)>min(.78,.36*width):return
        corners=origin+np.outer(q+np.sign(prior@v-loc)*width/2,normal+slope*direction)+np.outer(h/scale,direction)
        poly=sh.Polygon(corners)
        if not poly.is_valid or poly.area<=0:return
        new=dict(row,**geometry,fit_id=key,offset_ft=float(q),length_ft=float(row['length_ft']/scale),
                 grid_offset_ft=float(scale*(row['grid_offset_ft']-turn*(a+b)/2)),
                 local_offset_ft=float(scale*row['local_offset_ft']))
        meta=dict(notes,prior_id=e['id'],prior_geometry=e['geometry'],prior_row_fit=row,
                  angle_change_deg=round(float(np.degrees(np.arctan(t))),5),
                  release_authorized=False)
        yield dict(e,geometry=sh.geometry.mapping(poly),row_fit=new,datum_fit=meta,
                   length_ft=round(new['length_ft'],3),width_ft=round(float(width),3),
                   pitch_ft=round(float(pitch),3),status='unresolved',release_authorized=False,
                   flags=[*e.get('flags',[]),'observed_datum_fit'])


def _terminal(sc,e,group):
    """Bring an existing short outer member onto the row bearing.

    Keep the measured truncated end. A near-common end may retreat to
    the shared line but cannot grow past its observation. No new slot.
    """
    dim=axis(e)
    if dim is None or e.get('status')=='contradicted' or e.get('datum_fit'):return
    if 'curb_mask_conflict' in e.get('flags',[]):return
    row=group[0]['row_fit'];m=row['slope'];d=sc['step']
    u=np.array(row['axis_xy']);v=np.array([u[1],-u[0]])
    pitch=row['pitch_ft'];w=row['width_ft']
    a,b=row['cut_intercepts_ft']
    if abs(m)>.8 or not .78*w<e['width_ft']<1.26*w:return
    ends=dim[0]-sc['center']
    ends=ends[np.argsort(ends@u)]
    q=float(np.mean(ends@v))
    delta=ends[1]-ends[0]
    angle=float(np.degrees(np.arctan2(delta@v,delta@u)))
    # A full stripe already carries its own usable bearing. A short end
    # has less leverage to constrain direction and can borrow the row's.
    angle_limit=1. if np.linalg.norm(delta)>.82*(b-a) else 3.
    if abs(angle)>angle_limit or abs(delta@v)>1.6*d:return
    stations=[x['row_fit']['offset_ft'] for x in group]
    gap=max(min(stations)-q,q-max(stations))
    if abs(gap-pitch)>min(1.,.19*pitch):return
    h=ends@u-m*(ends@v)
    if not .36*(b-a)<np.ptp(h)<1.1*(b-a):return
    if h[0]<a-2.5*d or h[1]>b+2.5*d:return
    if h[0]>a+1.7*d and h[1]<b-1.7*d:return
    h=np.clip(h,a,b)
    if np.ptp(h)<max(4.,2*w):return
    if abs(angle)<.12 and max(abs(h-[a,b]))<.2*d:return
    # Validate the actual shortened stripe at both ends. A bright apron,
    # flat patch or an occlusion cannot supply an edge on each flank.
    x=q+np.array([-.49*pitch,-.24*w,0.,.24*w,.49*pitch])
    along=np.linspace(*h,17)[1:-1,None]
    pos=x[:,None]*v+(along+m*x)[...,None]*u
    ij=(pos*[1/d,-1/d]+(np.array(sc['valid'].shape[::-1])-1)/2).astype('f')
    z=cv2.remap(sc['_signal'],ij,None,cv2.INTER_LINEAR)
    valid=cv2.remap(sc['valid'].astype('f'),ij,None,cv2.INTER_LINEAR)
    clear=(valid.min(axis=1)>.999)
    core=np.median(z[:,1:-1],axis=1)
    contrast=core-np.max(z[:,[0,4]],axis=1)
    supported=clear&(contrast>.07)&(core>.52)
    if supported.sum()<9 or min(supported[:5].sum(),supported[-5:].sum())<2:return
    x=q+w*np.array([-.5,.5,.5,-.5])
    ring=sc['center']+np.outer(x,v+m*u)+np.outer(np.repeat(h,2),u)
    poly=sh.Polygon(ring)
    if poly.hausdorff_distance(shape(e['geometry']))>min(1.15,3*d):return
    if (_mask(sc,poly) or 0)<.90:return
    curb=sc.get('mapped_curb')
    if curb is not None and not curb.is_empty and poly.intersects(curb):return
    meta=dict(mode='terminal',prior_id=e['id'],prior_geometry=e['geometry'],
              prior_length_ft=e['length_ft'],prior_width_ft=e['width_ft'],
              fit_id=row['fit_id'],angle_change_deg=round(-angle,5),
              supported_sections=int(supported.sum()),release_authorized=False)
    return dict(e,geometry=sh.geometry.mapping(poly),datum_fit=meta,
                length_ft=round(float(np.ptp(h)),3),width_ft=round(w,3),
                flags=[*e.get('flags',[]),'observed_datum_fit'],
                status='unresolved',release_authorized=False)


def refine(scene,entities):
    """Return a complete row correction or retain that row as it was."""
    groups=defaultdict(list);loose=defaultdict(list)
    for e in entities:
        if e['family']=='crosswalk_bar' and e.get('row_fit'):
            groups[e['arm'],e['group'],e['row_fit']['fit_id']].append(e)
        elif e['family']=='crosswalk_bar':
            loose[e['arm'],e['group']].append(e)
    if not groups:return {}
    signal=scene['intensity'].astype('f',copy=False)
    if 'raw' in scene:signal=np.maximum(signal,(scene['raw'].astype('f')-26000.)/21000.)
    sc=dict(scene,_signal=signal,_clear=(scene['valid']&scene['pavement']).astype('f'))
    occupied=[shape(e['geometry']) for e in entities]
    index=sh.STRtree(occupied)
    results={};prior=[];curb=sc.get('mapped_curb')
    supported=[]
    for key,group in sorted(groups.items()):
        group.sort(key=lambda e:e['row_fit']['slot'])
        if len(group)<4 or any('datum_fit' in e or e.get('status')=='contradicted' for e in group):continue
        observations=_measure(sc,group)
        if not observations:continue
        supported.append(key)
        proposal=_estimate(*observations,group[0]['row_fit'],sc['step'])
        if proposal is None:continue
        revised=list(_proposal(group,*proposal))
        if len(revised)!=len(group):continue
        placed=[]
        for e in revised:
            poly=shape(e['geometry'])
            if (_mask(sc,poly) or 0)<.90:break
            if curb is not None and not curb.is_empty and poly.intersects(curb):break
            if any(entities[j]['id']!=e['id'] and (occupied[j].geom_type=='LineString'
                    or poly.intersection(occupied[j]).area>1.e-5)
                    for j in index.query(poly,predicate='intersects')):break
            if any(g.intersects(poly) for g in prior+placed):break
            placed.append(poly)
        else:
            prior.extend(placed)
            results.update({e['id']:e for e in revised})
    for key in supported:
        group=[results.get(e['id'],e) for e in groups[key]]
        for e in loose[key[:2]]:
            if e['id'] in results:continue
            revised=_terminal(sc,e,group)
            if revised is None:continue
            poly=shape(revised['geometry'])
            if any(entities[j]['id']!=e['id'] for j in index.query(poly,predicate='intersects')):continue
            if any(g.intersects(poly) for g in prior):continue
            results[e['id']]=revised
            prior.append(poly)
    return results
