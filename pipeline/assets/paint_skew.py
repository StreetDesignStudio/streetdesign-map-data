"""Reopen steeply skewed crossing rows clipped by an approach search window.

Independently recover the two ends of each stripe from local contrast. Require
agreement across measured ends, a substantial repeated truncation, and visible
uninterrupted support. The trend cannot create a bar in missing pixels.
"""
from collections import defaultdict
import cv2
import numpy as np
from scipy.ndimage import uniform_filter1d
import shapely as sh
from shapely.geometry import shape,mapping
from paint_pattern import model
from paint_crossings import _runs


def _profile(sc,row,frame,signal,valid):
    u=frame['u']
    p=np.asarray(row['geometry']['coordinates'][0][:4])
    if np.linalg.norm(p[1]-p[0])>np.linalg.norm(p[2]-p[1]):
        p=np.roll(p,-1,axis=0)
    ends=p.reshape(2,2,2).mean(axis=1)
    if (ends[1]-ends[0])@u<0:
        p=p[::-1]
        ends=ends[::-1]
    direct=ends[1]-ends[0]
    length=np.linalg.norm(direct)
    direct/=length
    if direct@u<.986:return
    center=p.mean(axis=0)
    pitch=frame['pitch']
    side=min(row['width_ft']*.245,.14*pitch)
    d=sc['step'];n=round((length/2+14)/d)
    t=np.arange(-n,n+1)*d
    lateral=np.outer([-.5*pitch,-side,0,side,.5*pitch],[direct[1],-direct[0]])
    xy=center-sc['center']+t[:,None,None]*direct+lateral
    idx=(xy*[1/d,-1/d]+(np.array(signal.shape[::-1])-1)/2).astype('f')
    raw=cv2.remap(signal,idx,None,cv2.INTER_LINEAR)
    ok=(cv2.remap(valid,idx,None,cv2.INTER_LINEAR)>.999).all(axis=1)
    shoulders=(raw[:,0]+raw[:,-1])/2
    fg=raw[:,1:4].mean(axis=1)
    c=uniform_filter1d(fg-shoulders,3)
    strong=(c>.14)&(fg>.31)&ok
    reach=[j for j in _runs(strong,2) if len(j)>9 and abs(t[j]).min()<1.1]
    if not reach:return
    run=max(reach,key=len)
    a,b=int(run[0]),int(run[-1])
    if a<=1 or b>=len(t)-2 or not ok[a:b+1].all():return
    if len(run)<.82*(b-a+1):return
    if not 5<(b-a+1)*d<29:return
    if min(length/2,t[b])-max(-length/2,t[a])<.65*length:return
    z=np.array([t[a]-.5*d,t[b]+.5*d])
    gains=z*np.array([-1,1])-length/2
    loc=(center-sc['center'])@u+z*(direct@u)
    solid=np.minimum(raw[:,1],raw[:,3])-np.maximum(raw[:,0],raw[:,-1])
    proofs=[]
    for sign,k in [(-1,a),(1,b)]:
        seg=(t*sign>=length/2-.8)&(t*sign<=sign*t[k]+.01)
        test=bool(seg.any() and np.mean(strong[seg])>=.78 and np.median(c[seg])>.18
                  and np.mean(solid[seg]>.045)>=.45 and ok[k+sign] and ok[k+2*sign]
                  and c[k+2*sign]<.15)
        proofs.append(test)
    return dict(p=p,delta=direct,gains=gains,ends=loc,visible=proofs,length=length,
                q=(center-sc['center'])@frame['v'],key=row['id'])


def _trend(q,ends):
    """Use separated pairs, so two adjacent points cannot set the slope."""
    i,j=np.triu_indices(len(q),1)
    keep=abs(q[i]-q[j])>max(6.,.30*np.ptp(q))
    i,j=i[keep],j[keep]
    if len(i)<3:return
    slopes=(ends[j]-ends[i])/(q[j]-q[i])[:,None]
    m=np.median(slopes)
    if not .24<=abs(m)<=1.55:return
    intercept=np.median(ends-m*q[:,None],axis=0)
    length=intercept[1]-intercept[0]
    if not 7<=length<=27:return
    residual=abs(ends-(intercept+m*q[:,None]))
    if np.sum(residual<1.95)<1.3*len(q):return
    return m,residual


def refine(scene,entities):
    groups=defaultdict(list)
    for e in entities:
        if e['family']=='crosswalk_bar':groups[e['arm'],e['group']].append(e)
    if not groups:return {}
    raw=(scene['raw'].astype('f')-26000.)/21000. if 'raw' in scene else scene['intensity']
    valid=(scene['pavement']&scene['valid']).astype('f')
    curb=scene.get('mapped_curb',sh.Polygon())
    shapes={e['id']:shape(e['geometry']) for e in entities}
    keys=list(shapes)
    tree=sh.STRtree(list(shapes.values()))
    revised={}
    for group in groups.values():
        if len(group)<5 or any('skew_refit' in e for e in group):continue
        frame=model(group,scene['center'])
        if not frame or abs(frame['m'])<.16:continue
        rows={e['id']:e for e in group}
        fits=[_profile(scene,e,frame,raw,valid) for e in group]
        fits=[f for f in fits if f]
        if len(fits)<max(4,.55*len(group)):continue
        trend=_trend(np.array([f['q'] for f in fits]),np.array([f['ends'] for f in fits]))
        if trend is None:continue
        slope,residual=trend
        candidates={}
        for fit,err in zip(fits,residual):
            key=fit['key'];e=rows[key];p=fit['p'].copy();added=[]
            for end,sign in enumerate((-1,1)):
                extra=float(fit['gains'][end])
                if not (fit['visible'][end] and .7<extra<12 and err[end]<=1.95):continue
                proposed=p.copy()
                proposed[2*end:2*end+2]+=sign*extra*fit['delta']
                poly=sh.Polygon(proposed)
                if not poly.is_valid or poly.intersects(curb):continue
                if any(keys[j]!=key for j in tree.query(poly,predicate='intersects')):continue
                if any(poly.intersects(shape(row['geometry'])) for row in candidates.values()):continue
                p=proposed
                added.append(dict(face=end,added_ft=round(extra,3),trend_error_ft=round(float(err[end]),3)))
            if not added:continue
            growth=sum(d['added_ft'] for d in added)
            candidates[key]=dict(e,geometry=mapping(sh.Polygon(p)),length_ft=round(float(fit['length']+growth),3),
                 flags=[*e.get('flags',[]),'measured_skew_extension'],status='unresolved',release_authorized=False,
                 skew_refit=dict(prior_geometry=e['geometry'],prior_id=key,prior_length_ft=e['length_ft'],
                    slope=round(float(slope),4),samples=len(fits),ends=added))
        # A single anomalous end cannot trigger geometric regularization.
        if len(candidates)>=max(3,.36*len(group)) and sum(
                e['length_ft']-rows[k]['length_ft']>=2. for k,e in candidates.items())>=3:
            revised.update(candidates)
    return revised
