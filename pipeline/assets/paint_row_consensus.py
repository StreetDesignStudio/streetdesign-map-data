"""Retest short interior crosswalk bars on the already fitted skew lattice.

The two row faces provide a search limit. They are not evidence that an
occluded bar reaches that limit. Read new lidar profiles *after* the joint
fit and require a stripe throughout the proposed extension. Reserve the
aerial for the downstream check. Distances are US survey feet.
"""
from collections import defaultdict

import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape

from paint_pattern import identify


def _profile(sc,signal,f,start,end):
    """Use skew-aware transverse sections and require two distinct flanks."""
    d=sc['step']
    u=np.asarray(f['axis_xy'])
    v=np.array([u[1],-u[0]])
    pitch,width=f['pitch_ft'],f['width_ft']
    # At most one sample per native cell along the stripe. Include a short
    # tie into old paint and test the material beyond the expected end.
    n=max(2,int(np.ceil(abs(end-start)/d)))
    h=start+(end-start)*(np.arange(-2,n+5)+.5)/n
    x=f['offset_ft']+np.array([-.46*pitch,-.21*width,0,.21*width,.46*pitch])
    pts=np.outer(x,v+f['slope']*u)+h[:,None,None]*u+(np.asarray(f['origin_xy'])-sc['center'])
    ij=(pts*[1/d,-1/d]+(np.array(sc['valid'].shape[::-1])-1)/2).astype('f')
    def sample(img):
        return cv2.remap(img,ij,None,cv2.INTER_LINEAR)
    clear=sample(sc['_clear'])>.999
    z=sample(signal)
    core=z[:,1:4].mean(axis=1)
    flank=np.maximum(z[:,0],z[:,4])
    band=core-.5*(z[:,0]+z[:,4])
    inside=slice(2,n+2)
    ok=(core>.38)&(band>.09)&(core>flank+.035)
    vote=ok[inside]
    edge=slice(max(2,n-2),n+2)
    beyond=slice(n+3,n+7)
    drop=float(core[edge].mean()-core[beyond].mean())
    contrast=float(np.median(band[inside]))
    evidence=dict(samples=n,supported=int(vote.sum()),contrast=round(contrast,4),
                  exit_drop=round(drop,4),valid=bool(clear[:n+2].all()))
    if not evidence['valid'] or not ok[:2].any():return 'unclear_tie',evidence
    if (vote.mean()<.77 or not vote[-2:].any() or contrast<.125 or
            np.any(~vote[1:]&~vote[:-1])):return 'interrupted_or_weak',evidence
    if (clear[beyond].all() and drop>.095 and
            band[edge].mean()-band[beyond].mean()>.07):return 'observed_exit',evidence
    return 'supported_continuation',evidence


def _limits(e):
    f=e['row_fit']
    u=np.array(f['axis_xy']);v=np.array([u[1],-u[0]])
    xy=np.asarray(e['geometry']['coordinates'][0][:4])-f['origin_xy']
    heights=np.sort(xy@u-f['slope']*(xy@v))
    return heights.reshape(2,2).mean(axis=1)


def _ring(f,ends):
    u=np.array(f['axis_xy']);v=np.array([u[1],-u[0]])
    q=f['offset_ft']+.5*f['width_ft']*np.array([-1,1,1,-1])
    return sh.Polygon(f['origin_xy']+np.outer(q,v+f['slope']*u)+np.outer(np.repeat(ends,2),u))


def _obstacle(e):
    g=shape(e['geometry'])
    if g.geom_type=='LineString':
        return g.buffer(max(.12,.5*(e.get('width_ft') or .4)),cap_style='round')
    return g


def refine(sc,entities):
    """Keep old records by reference, rekey each change, and log unresolved ends."""
    groups=defaultdict(list)
    for i,e in enumerate(entities):
        f=e.get('row_fit')
        if (e['family']=='crosswalk_bar' and f and f.get('fit_id') and
                e.get('status') not in ('contradicted','inferred') and
                not e.get('release_authorized') and 'curb_mask_conflict' not in e.get('flags',[])):
            groups[e['arm'],e['group'],f['fit_id']].append(i)
    result=list(entities);logs=[]
    if not groups:return result,logs
    signal=sc['intensity'].astype('f',copy=False)
    if 'raw' in sc:signal=np.maximum(signal,(sc['raw'].astype('f')-26000.)/21000.)
    clear=sc['valid']&sc['pavement']&~np.asarray(sc.get('search_only',False),dtype=bool)
    sc=dict(sc,_clear=clear.astype('f'))
    occupied=[_obstacle(e) for e in entities]
    tree=sh.STRtree(occupied);adjusted=[]
    layers,land=sc.get('raw_road_context',({},None))
    curb=sc.get('mapped_curb')
    for key,ids in sorted(groups.items()):
        if len(ids)<5:continue
        ids.sort(key=lambda i:entities[i]['row_fit']['offset_ft'])
        lengths=np.array([_limits(entities[i]) for i in ids])
        offsets=np.array([entities[i]['row_fit']['offset_ft'] for i in ids])
        # Outer bars have a different relationship with the curb return.
        for k,i in enumerate(ids[1:-1],1):
            e=entities[i];f=e['row_fit'];pitch=f['pitch_ft']
            if e.get('row_consensus') or not f.get('end_exceptions'):continue
            if not 1.0<f['width_ft']<.72*pitch or not 3.<pitch<9.:continue
            if max(abs(np.diff(offsets[k-1:k+2])-pitch))>.24*pitch:continue
            target=np.array(f['cut_intercepts_ft'])
            ends=lengths[k].copy();changed=[]
            if _ring(f,ends).hausdorff_distance(occupied[i])>.002:continue
            for j,sign in enumerate((-1,1)):
                gap=sign*(target[j]-ends[j])
                if j not in f['end_exceptions'] or not .6<gap<.66*np.ptp(target):continue
                anchors=int(np.sum(abs(lengths[:,j]-target[j])<.42))
                if anchors<3:continue
                log=dict(prior_id=e['id'],arm=e['arm'],face=j,anchor_count=anchors,
                         deficit_ft=round(float(gap),3),release_authorized=False)
                logs.append(log)
                trial=ends.copy();trial[j]=target[j];poly=_ring(f,trial)
                if ((curb is not None and not curb.is_empty and poly.distance(curb)<1.) or
                    (land is not None and not land.covers(poly)) or
                    any(poly.intersects(layers[t]) for t in ('sidewalk','parcel') if t in layers)):
                    log['outcome']='physical_boundary';continue
                hit=[int(t) for t in tree.query(poly,predicate='intersects') if t!=i]
                if hit:
                    # A separately drawn longitudinal stroke can continue
                    # into the nominal tip. Stop short of its painted width.
                    if (len(hit)!=1 or entities[hit[0]]['family']!='longitudinal' or
                            occupied[hit[0]].intersects(occupied[i])):
                        log['outcome']='occupied';continue
                    overlap=sh.get_coordinates(poly.intersection(occupied[hit[0]]))-f['origin_xy']
                    u=np.asarray(f['axis_xy']);v=np.array([u[1],-u[0]])
                    retreat=max(sign*(target[j]-(overlap@u-f['slope']*(overlap@v))))+.05
                    if retreat>min(4.5,.45*gap):
                        log['outcome']='occupied';continue
                    trial[j]-=sign*retreat
                    poly=_ring(f,trial)
                    log.update(limited_by=entities[hit[0]]['id'],retained_gap_ft=round(float(retreat),3))
                if (not poly.is_valid or any(t!=i for t in tree.query(poly,predicate='intersects'))
                        or any(poly.intersects(p) for p in adjusted)):
                    log['outcome']='occupied';continue
                kind,ev=_profile(sc,signal,f,ends[j],trial[j])
                log.update(profile=kind,**ev)
                if kind not in ('observed_exit','supported_continuation'):
                    log['outcome']='insufficient_paint';continue
                if kind!='observed_exit' and (anchors<.60*len(ids) or
                        ev['supported']<.88*ev['samples'] or ev['contrast']<.18):
                    log['outcome']='uncertain_end';continue
                log.update(outcome='extended',extension_ft=round(float(abs(trial[j]-ends[j])),3))
                ends=trial;changed.append(log)
            if not changed:continue
            p=_ring(f,ends);adjusted.append(p)
            exceptions=[j for j in f['end_exceptions'] if abs(ends[j]-target[j])>.01]
            note=dict(prior_id=e['id'],prior_geometry=e['geometry'],prior_length_ft=e['length_ft'],
                      prior_row_fit=f,extensions=[dict(z) for z in changed],release_authorized=False)
            item=dict(e,geometry=sh.geometry.mapping(p),length_ft=round(float(np.ptp(ends)),3),
                      flags=[*e.get('flags',[]),'interior_bar_continuation','joint_crosswalk_fit'],
                      row_fit=dict(f,length_ft=float(np.ptp(ends)),end_exceptions=exceptions),
                      row_consensus=note,status='unresolved',release_authorized=False)
            item['flags']=list(dict.fromkeys(item['flags']))
            identify(sc,[item])
            for z in changed:z['id']=item['id']
            result[i]=item
    return result,logs
