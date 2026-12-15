"""Test gaps and curb returns on the footprint of a whole skewed row (US ft).

A missing period between reliable anchors earns a much lower radiometric
threshold than a speculative extension. Spacing alone is exported separately.
Keep clipping perpendicular to the existing long sides in row coordinates,
so the two ends of a radiused crossing need not have the same bar lengths.
"""
from collections import defaultdict, Counter
import cv2
import numpy as np
import shapely as sh
from paint_pattern import model, _place, _curb, identify
from paint_bar_recovery import _mask


def _foot(center,r,q,lo,hi):
    w=r['width']/2
    return sh.Polygon([_place(center,r,q+x,z) for x,z in
                       ((-w,lo),(w,lo),(w,hi),(-w,hi))])


def _windows(center,r,q,anchor,curb,edges):
    # The entire strip between anchor and slot must remain on this side
    # of the curb. A center ray alone misses returns and narrow islands.
    half=r['length']/2
    intervals=[(-half,half)]
    if curb.is_empty and not edges:return intervals
    full=_foot(center,r,q,-half,half)
    a=_place(center,r,anchor,-half)
    b=_place(center,r,anchor,half)
    corridor=sh.union_all([full,sh.LineString([a,b])]).convex_hull
    cuts=[]
    for hit in [corridor.intersection(curb)]+[full.intersection(e) for e in edges]:
        for piece in sh.get_parts(hit):
            xy=sh.get_coordinates(piece)-center
            if not len(xy):continue
            t=xy@r['u']-r['m']*(xy@r['v'])-r['b']
            cuts.append((min(t)-.08,max(t)+.08))
    for p,x in sorted(cuts):
        intervals=[span for lo,hi in intervals for span in
                   ((lo,min(p,hi)),(max(x,lo),hi)) if span[1]-span[0]>=3.]
    return intervals


def _stripe(scene,r,q,lo,hi):
    # Three interior samples and independent flanks. Omit invalid samples
    # even if interpolation across them yields a bright response.
    d=scene['step'];w=r['width'];p=r['pitch']
    t=np.linspace(lo+.5*d,hi-.5*d,max(2,round((hi-lo)/d)))
    shifts=np.array([0.,-.2,.2,-.4,.4,-.6,.6])
    x=(shifts[:,None]+np.array([-.48*p,-.27*w,0,.27*w,.48*p])).ravel()
    pos=_place(scene['center'],r,q+x[None,:,None],t[:,None,None])
    grid=((pos-scene['center'])*[1/d,-1/d]+(np.array(scene['valid'].shape[::-1])-1)/2).astype('f')
    def sample(img):
        return cv2.remap(img,grid,None,cv2.INTER_LINEAR).reshape(len(t),-1,5)
    a=sample(scene['intensity'])
    if 'raw' in scene:a=np.maximum(a,(sample(scene['raw']).astype('f')-26000)/21000)
    valid=(sample(scene['valid'].astype('uint8')*255)==255).all(axis=2)
    bar=np.median(a[:,:,1:4],axis=2)
    delta=bar-np.maximum(a[:,:,0],a[:,:,4])
    on=valid&(bar>.32)&(delta>.085)
    score=np.where(on,np.minimum(delta,.42),0).mean(axis=0)-.065*abs(shifts)
    j=int(np.argmax(score))
    support=np.flatnonzero(on[:,j])
    strong=valid[:,j]&(bar[:,j]>.405)&(delta[:,j]>.135)
    bounds=[] if not len(support) else [float(t[support[0]]-.5*d),float(t[support[-1]]+.5*d)]
    return dict(signal_ends_ft=bounds,shift_ft=float(shifts[j]),visible=round(float(valid[:,j].mean()),3),
        weak=round(float(on[:,j].mean()),3),strong=round(float(strong.mean()),3),
        spread=round(float((support[-1]-support[0]+1)/len(t)),3) if len(support) else 0.,
        contrast=round(float(np.where(on[:,j],np.minimum(delta[:,j],.6),0).mean()),4))


def _slots(r,center,curb):
    q=r['q'];p=r['pitch'];gaps=np.diff(q)
    for i,gap in enumerate(gaps):
        n=round(gap/p)
        if not 2<=n<=4 or abs(gap/n-p)>.15*p:continue
        near=[d for d in (gaps[max(0,i-2):i].tolist()+gaps[i+1:i+3].tolist()) if abs(d-p)<.13*p]
        locked=n==2 and abs(gap-2*p)<.21*p and len(near)>=2 and r['samples']>=3
        for j in range(1,n):
            yield q[i]+gap*j/n,q[i],dict(position='interior',sequence=j,side=0,
                anchors=r['ids'][i:i+2],single_gap=bool(locked),adjacent_periods=len(near))
    for sign,i in ((-1,0),(1,-1)):
        edge=q[i]
        reach=[v for v in _curb(r,center,edge,sign,curb) if v is not None]
        # Probe the last partial period even if the middle ray is already
        # on the sidewalk. Without a known far boundary limit extrapolation.
        count=min(10,1+int(max(reach)/p)) if reach else 2
        for j in range(1,count+1):
            yield edge+sign*p*j,edge,dict(position='terminal',sequence=j,side=sign,
                anchors=[r['ids'][i]],single_gap=False,
                curb_reach_ft=[round(float(x),2) for x in reach])


def _clipped_mask(scene,r,anchor,q,lo,hi,rec):
    """Only a cropped search envelope can lose to repeated physical evidence.

    Require raw land, paired mapped curbs and a clear strip back to the
    existing outer bar. Never enlarge pavement or count the result verified.
    """
    if ('paired_cuts_only' not in scene.get('roads',{}).get('flags',[]) or
        rec['position']!='terminal' or len(rec['curb_reach_ft'])!=3 or
        rec['visible']<.95 or rec['strong']<.64 or rec['spread']<.85 or
        rec['contrast']<.18 or rec['weak']<.8 or abs(rec['shift_ft'])>.4):
        return False
    layers,land=scene.get('raw_road_context',({},None))
    if land is None or not {'sidewalk','curb','parcel'}<=layers.keys():return False
    center=np.asarray(scene['center'])
    strip=sh.union_all([_foot(center,r,q,lo,hi),sh.LineString([
         _place(center,r,anchor,t) for t in (lo,hi)])]).convex_hull
    if not land.covers(strip) or any(strip.intersects(layers[k]) for k in ('curb','sidewalk','parcel')):
        return False
    v=r['v']+r['u']*r['m']
    for t in np.linspace(lo+.2,hi-.2,3):
        a=_place(center,r,q,t)
        for sign in (-1,1):
            if sh.LineString([a,a+sign*140*v]).disjoint(layers['curb']):return False
    return True


def recover(scene,entities):
    center=np.asarray(scene['center']);curb=scene.get('mapped_curb',sh.Polygon())
    groups=defaultdict(list)
    surfaces=[];observed=[];guesses=[];log=[];taken=[]
    for e in entities:
        if e['family']=='crosswalk_bar':groups[e['arm'],e['group']].append(e)
        surfaces.append(sh.geometry.shape(e['geometry']))
    index=sh.STRtree(surfaces)
    pavement={**scene,'valid':np.ones_like(scene['valid'],bool)}
    for (arm,group),row in sorted(groups.items()):
        r=model(row,center)
        if r is None:continue
        chain={-1:0,1:0}
        for q,anchor,rec in _slots(r,center,curb):
            term=rec['position']=='terminal';locked=rec['single_gap']
            half=r['length']/2;side=rec['side']
            rec.update(arm=arm,group=group,pitch_ft=round(r['pitch'],3),
                       predicted_center_ft=_place(center,r,q).tolist(),release_authorized=False)
            log.append(rec)
            full=_foot(center,r,q,-half,half)
            edges=[surfaces[i] for i in index.query(full,predicate='intersects')
                   if entities[i]['family']=='crosswalk_edge']
            intervals=_windows(center,r,q,anchor,curb,edges)
            if not intervals:
                rec.update(status='obstructed')
                continue
            lo,hi=max(intervals,key=lambda t:t[1]-t[0])
            trimmed=bool(hi-lo<2*half-.01)
            if (not term and full.intersects(curb)) or hi-lo<max(3.,.25*r['length']):
                rec.update(status='curb_conflict')
                continue
            if not term:
                far=next(e for e in row if e['id']==rec['anchors'][1])
                q2=(np.array(sh.geometry.shape(far['geometry']).centroid.coords[0])-center)@r['v']
                if _windows(center,r,q,q2,curb,[])!=[(-half,half)]:
                    rec.update(status='interrupted_span')
                    continue
            diag=_stripe(scene,r,q,lo,hi)
            # Where a curb cuts through the band, the paint itself may
            # stop even sooner. Keep the shared uncut face. Accept a
            # shorter visible run only if it touches that same face
            # and has two strong flanks throughout the retained length.
            if (term and trimmed and full.intersects(curb) and diag['visible']>=.95 and
                    diag['strong']>=.35 and diag['spread']<.74 and diag['contrast']>=.14):
                a,b=diag['signal_ends_ft']
                d=scene['step']
                if abs(lo+half)<.01 and abs(a-lo)<=d:
                    a=lo
                elif abs(hi-half)<.01 and abs(hi-b)<=d:
                    b=hi
                else:
                    a=b=0.
                if b-a>=max(3.,r['length']*.24):
                    short=_stripe(scene,r,q,a,b)
                    if short['strong']>=.76 and short['spread']>=.87 and short['contrast']>=.23:
                        rec.update(before_tip_fit_ft=[float(lo),float(hi)])
                        lo,hi,diag=a,b,short
            rec.update(diag,clipped=trimmed,curb_clipped=bool(trimmed and full.intersects(curb)),
                       cut_ft=[round(float(lo),3),round(float(hi),3)])
            # Preserve pitch on ambiguous evidence. A short new terminal
            # must be visible over most of the pavement that remains.
            shift=diag['shift_ft'] if term and not trimmed and abs(diag['shift_ft'])>.25 else 0.
            mid=q+shift
            if shift and _windows(center,r,mid,anchor,curb,[])!=[(-half,half)]:
                rec.update(status='shift_crosses_curb')
                continue
            poly=_foot(center,r,mid,lo,hi)
            on=_mask(pavement,poly)
            conflict=on is not None and on<.90
            if (on is None or poly.intersects(curb) or
                    (conflict and not _clipped_mask(scene,r,anchor,mid,lo,hi,rec))):
                rec.update(status='off_road')
                continue
            if index.query(poly,predicate='intersects').size or any(poly.intersects(g) for g in taken):
                rec.update(status='occupied')
                continue
            if term and rec['sequence']>chain[side]+1:
                rec.update(status='noncontiguous')
                continue
            if term:
                direct=(diag['strong']>=(.57 if trimmed else .46) and diag['spread']>=.69 and
                        diag['contrast']>=.115 and abs(diag['shift_ft']-shift)<=.4)
            elif locked:
                direct=(diag['weak']>=.30 and diag['contrast']>=.056 and diag['spread']>=.43)
            else:
                direct=diag['strong']>=.48 and diag['contrast']>=.115 and diag['spread']>=.67
            if not direct and not locked:
                rec.update(status='no_support')
                continue
            if not direct and diag['visible']>.95 and diag['weak']==0:
                rec.update(status='clear_gap_no_signal')
                continue
            if direct and term:chain[side]=rec['sequence']
            taken.append(poly)
            rec.update(status='recovered' if direct else 'inferred',applied_shift_ft=shift,
                       on_pavement=round(on,3),mask_conflict=bool(conflict))
            new=dict(family='crosswalk_bar',arm=arm,group=group,geometry=sh.geometry.mapping(poly),
                     length_ft=round(float(hi-lo),3),width_ft=round(r['width'],3),
                     pitch_ft=rec['pitch_ft'],pitch_samples=r['samples'],pattern=row[0]['pattern'],
                     confidence=round(min(.72,.25+.35*diag['strong']+.12*locked),3),
                     support_fraction=diag['weak'],color='unknown',observed_contrast=diag['contrast'],
                     status='unresolved' if direct else 'inferred',release_authorized=False,
                     flags=['row_completion','arm_assignment_needs_review'] if direct else ['pattern_only'])
            if conflict:new['flags'].append('curb_mask_conflict')
            identify(scene,[new])
            rec['id']=new['id']
            new['crossing_fit']=dict(rec)
            (observed if direct else guesses).append(new)
    return observed,guesses,log


def totals(runs):
    logs=[a for r in runs.values() for a in r.get('crossing_checks',[])]
    return dict(tested=len(logs),outcomes=dict(Counter(a['status'] for a in logs)),
                added=dict(Counter(a['position'] for a in logs if a['status']=='recovered')),
                mask_conflicts=sum(a.get('mask_conflict',False) for a in logs),
                curb_clipped=sum(a.get('curb_clipped',False) and a['status']=='recovered' for a in logs),
                release_authorized=False)
