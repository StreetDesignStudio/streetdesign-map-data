"""Re-examine abbreviated crosswalk bars along their own long axes.

Neighboring bars bound the search for physical paint. Their endpoint trend
does not extend a stroke. A visible, continuous stripe between dark pavement
flanks must end within the search. All dimensions are survey feet.
"""
from collections import defaultdict

import cv2
import numpy as np
from shapely.geometry import Polygon, shape
from shapely.strtree import STRtree


def _axes(rows):
    """Short faces and sign-aligned unit axes of near-parallelogram bars."""
    if len(rows)<5:return
    rings=[e['geometry']['coordinates'][0] for e in rows]
    if any(len(p)!=5 for p in rings):return
    pts=np.array(rings,float)[:,:4].copy()
    lengths=np.linalg.norm(np.roll(pts,-1,axis=1)-pts,axis=2)
    odd=lengths[:,0]+lengths[:,2]>lengths[:,1]+lengths[:,3]
    pts[odd]=np.roll(pts[odd],-1,axis=1)
    ends=pts.reshape(-1,2,2,2).mean(axis=2)
    dif=ends[:,1]-ends[:,0]
    spans=np.linalg.norm(dif,axis=1)
    if min(spans)<3.:return
    axes=dif/spans[:,None]
    flip=axes@axes[0]<0
    axes[flip]*=-1
    pts[flip]=np.roll(pts[flip],2,axis=1)
    ends[flip]=ends[flip,::-1]
    u=np.median(axes,axis=0)
    if np.linalg.norm(u)<.9:return
    u/=np.linalg.norm(u)
    v=np.array([u[1],-u[0]])
    p=ends-ends[0,0]
    across=p.mean(axis=1)@v
    gaps=np.diff(np.sort(across))
    pitch=np.median(gaps)
    if not 3.4<=pitch<=8. or np.sum(abs(gaps-pitch)<.19*pitch)<3:return
    return pts,ends,axes,spans,u,across,p@u,float(pitch)


def _trials(rows):
    data=_axes(rows)
    if data is None:return
    pts,ends,axes,spans,u,x,y,pitch=data
    for i,e in enumerate(rows):
        # Contiguous neighbors on this bed only. Never span a wide island.
        if axes[i]@u<.988 or 'curb_mask_conflict' in e.get('flags',[]):continue
        w=e['width_ft']
        if not 1.05<w<min(3.45,.72*pitch):continue
        dx=x-x[i]
        nbr=np.flatnonzero((abs(dx)>.56*pitch)&(abs(dx)<5.4*pitch)&(axes@u>.985))
        if len(nbr)<4 or min(abs(dx[nbr]))>1.35*pitch:continue
        if max(np.diff(np.sort(np.r_[0.,dx[nbr]])))>2.25*pitch:continue
        length=np.median(spans[nbr])
        if not 6<length<25 or length-spans[i]<.9:continue
        a,b=np.triu_indices(len(nbr),1)
        lhs,rhs=nbr[a],nbr[b]
        delta=dx[lhs]-dx[rhs]
        if min(abs(delta))<.4*pitch:continue
        for j,sign in enumerate((-1,1)):
            heights=y[:,j]
            slope=np.median((heights[lhs]-heights[rhs])/delta)
            if abs(slope)>1.1:continue
            projected=heights[nbr]-slope*dx[nbr]
            pred=np.median(projected)
            near=abs(projected-pred)<1.35
            if near.sum()<max(3,.6*len(nbr)):continue
            deficit=sign*(pred-heights[i])/(axes[i]@u)
            if not .95<deficit<min(10.,.66*length):continue
            yield i,j,pts[i],ends[i,j],axes[i]*sign,pitch,deficit,int(near.sum())


def _measure(scene,base,direction,pitch,deficit,width):
    """Locate a half-contrast exit at the first sustained run end."""
    d=scene['step']
    v=np.array([direction[1],-direction[0]])
    flank=.46*pitch
    # Sample on the proposed axis, including existing paint as a tie.
    r=np.arange(-3,int(np.ceil((deficit+2)/d))+1)*d
    offsets=[-flank,-width*.48,-width*.24,0,width*.24,width*.48,flank]
    pts=base-scene['center']+r[:,None,None]*direction+np.outer(offsets,v)
    origin=(np.array(scene['valid'].shape[::-1])-1)/2
    ij=(pts*[1/d,-1/d]+origin).astype('f')
    def sample(img):
        return cv2.remap(img,ij,None,cv2.INTER_LINEAR)
    z=sample(scene['_dynamic'])
    good=sample(scene['_clear'])>.999
    dark=np.maximum(z[:,0],z[:,-1])
    core=z[:,2:-2]
    mid=core.mean(axis=1)
    contrast=mid-dark
    # Check for a painted band rather than a narrow stripe touching a bar.
    seen=(mid>.39)&(contrast>.115)&(core.min(axis=1)>dark+.045)
    if not seen[2:5].all():return
    bad=np.flatnonzero(~seen[5:])
    if not len(bad):return
    stop=int(bad[0]+5)
    if stop<6 or stop+1>=len(r) or not good[1:stop+2].all():return
    if seen[stop+1]:return
    level=np.median(contrast[2:stop])
    interior=np.median(mid[2:stop])
    if level<.205 or interior<.5:return
    # Reject a change in flank brightness without an actual paint exit.
    if interior-mid[stop:stop+2].max()<.105:return
    cut=interior-.5*(interior-mid[stop:stop+2].mean())
    before=np.flatnonzero(mid[:stop]>=cut)
    if not len(before):return
    k=before[-1]
    if k<5 or mid[k+1]>=cut:return
    end=r[k]+d*(mid[k]-cut)/(mid[k]-mid[k+1])
    if end<.85 or end>deficit+1.:return
    return dict(added_ft=round(float(end),3),contrast=round(float(level),3),
                expected_extension_ft=round(float(deficit),3),supported_samples=int(k-3))


def refine(scene,entities):
    """Map source ID to a held candidate. The batch verifier rekeys geometry."""
    groups=defaultdict(list)
    for e in entities:
        if e['family']=='crosswalk_bar':
            groups[e['arm'],e['group']].append(e)
    if not groups:return {}
    # Saturated pavement in the calibrated raster can hide the stripe.
    # Preserve the raw contrast with the same USGS scaling before clipping.
    signal=scene['intensity'].astype('f',copy=False)
    if 'raw' in scene:
        signal=np.maximum(signal,(scene['raw'].astype('f')-26000.)/21000.)
    scene=dict(scene,_clear=(scene['valid']&scene['pavement']).astype('f'),_dynamic=signal)
    tree=STRtree([shape(e['geometry']) for e in entities])
    result={};revised=[]
    for key,rows in sorted(groups.items()):
        rows.sort(key=lambda e:e['id'])
        for i,j,vertices,base,axis,pitch,deficit,n in _trials(rows):
            e=rows[i];uid=e['id']
            if 'skew_refit' in e:continue
            ev=_measure(scene,base,axis,pitch,deficit,e['width_ft'])
            if not ev:continue
            ev.update(neighbor_count=n,face=j)
            old=result.get(uid,e)
            pts=vertices.copy() if uid not in result else np.array(old['geometry']['coordinates'][0][:4])
            pts[j*2:j*2+2]+=ev['added_ft']*axis
            p=Polygon(pts)
            if not p.is_valid or not p.area:continue
            if any(entities[int(t)]['id']!=uid for t in tree.query(p,predicate='intersects')):continue
            if any(g.intersects(p) for k,g in revised if k!=uid):continue
            revised.append((uid,p))
            added=old.get('bar_endfill',{}).get('ends',[])+[ev]
            geometry=dict(type='Polygon',coordinates=[np.vstack((pts,pts[0])).tolist()])
            result[uid]=dict(e,geometry=geometry,length_ft=round(e['length_ft']+sum(f['added_ft'] for f in added),3),
                flags=[*e.get('flags',[]),'observed_bar_endfill'],status='unresolved',release_authorized=False,
                bar_endfill=dict(prior_id=uid,prior_geometry=e['geometry'],prior_length_ft=e['length_ft'],ends=added))
    return result
