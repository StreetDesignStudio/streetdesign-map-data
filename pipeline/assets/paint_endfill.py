"""Remeasure continuous transverse paint that extends past a fitted end.

Use the raw intensity sampling frame independently of flight clipping. Curb
geometry limits the search but never sets the end of a stripe. For a limit
line, look only toward the driver's right on an inbound approach. Never
project its other end into a receiving lane. This is a private measurement
heuristic for these USGS intensity windows, not an engineering tolerance.
"""
from copy import deepcopy
import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape
from paint_crossings import _interval
from placement import digest


def _faces(e):
    raw=e['geometry']
    if raw['type']!='Polygon' or len(raw['coordinates'])!=1:return
    p=np.asarray(raw['coordinates'][0],float)
    if p.shape!=(5,2) or not np.array_equal(p[0],p[-1]):return
    lengths=np.linalg.norm(np.diff(p,axis=0),axis=1)
    if min(lengths)<=0 or max(lengths)<7:return
    # Rotate indexing only. Preserve the original winding and skew.
    side=int(np.argmin(lengths[:2]))
    if min(lengths[1-side::2])<2.5*max(lengths[side::2]):return
    indices=(np.arange(4)+side)%4
    faces=indices.reshape(2,2)
    mid=p[faces].mean(axis=1)
    v=mid[1]-mid[0]
    if np.linalg.norm(v)<7:return
    v/=np.linalg.norm(v)
    n=np.array([-v[1],v[0]])
    width=abs((p[faces[:,1]]-p[faces[:,0]])@n)
    if not .5<=width.min() or width.max()>3.15 or np.ptp(width)>.2:return
    return p[:-1].copy(),faces,mid,v,float(width.mean())


def _contrast(scene,origin,u,w):
    """One cross-section per source cell. Stop on the first intervening gap."""
    d=scene['step']
    if not .2<=d<=.5:return
    s=(np.arange(-5,int(20/d))+0.5)*d
    t=np.linspace(-w/2-.95,w/2+.95,25)
    q=np.array([u[1],-u[0]])
    xy=origin-scene['center']+s[:,None,None]*u+np.outer(t,q)
    xy=xy*[1/d,-1/d]+(np.array(scene['valid'].shape[::-1])-1)*.5
    grid=xy.astype('f')
    def get(layer):
        return cv2.remap(layer.astype('f',copy=False),grid,None,cv2.INTER_LINEAR)
    known=(get(scene['valid'])>.999)&(get(scene['pavement'])>.999)
    # Weight normalized raw returns rather than a saturated display image.
    z=(get(scene['raw'])-26000)/20000 if 'raw' in scene else get(scene['intensity'])
    shoulder=z[:,[0,-1]]
    core=z[:,10:15].mean(axis=1)
    diff=core-shoulder.max(axis=1)
    supported=known.all(axis=1)&(core>.39)&(diff>.09)
    width=np.zeros(len(s))
    for j in np.flatnonzero(supported):
        cut=.5*(z[j,12]+shoulder[j].mean())
        interval=_interval(z[j],12,cut)
        if not interval:continue
        lo,hi=interval
        shift=(.5*(lo+hi)-12)*(t[1]-t[0])
        if abs(shift)<min(.45,.33*w):width[j]=(hi-lo)*(t[1]-t[0])
    good=supported & (width>.50*w) & (width<1.45*w)
    # Require an actual ridge across the old end. No interpolation over
    # vehicles, blank paint or gaps where another stripe may start.
    if not good[3:5].all() or good[:5].sum()<3:return
    bad=np.flatnonzero(~good[5:])
    count=int(bad[0]) if len(bad) else len(good)-5
    for j in range(count,max(3,int(np.ceil(1.0/d)))-1,-1):
        used=slice(5,5+j)
        if np.median(diff[used])<.15 or abs(np.median(width[used])-w)>.48:continue
        if np.median(core[used])<.50:continue
        yield float(s[4+j]),dict(samples=j,contrast=round(float(np.median(diff[used])),4),
            min_contrast=round(float(np.min(diff[used])),4),width_ft=round(float(np.median(width[used])),3),
            clipped=j<count or not len(bad))


def _curb(scene,road,origin,u):
    """Station on a mapped curb face, excluding scene clips and missing cuts."""
    roads=scene['roads']
    if 'paired_cuts_only' in roads.get('flags',[]):return
    ray=sh.LineString([origin,origin+80*u])
    hit=ray.intersection(road.boundary)
    if hit.is_empty:return
    dist=hit.distance(sh.Point(origin))
    pt=origin+dist*u
    if np.max(abs(pt-scene['center']))>=.5*(min(scene['valid'].shape)-1)*scene['step']-1.:return
    if 'partial_curb_coverage' in roads.get('flags',[]):
        geom=[shape(x['geometry']) for x in roads.get('returns',[])]
        geom.extend(shape(x).boundary for x in roads.get('islands',[]))
        if not any(g.distance(sh.Point(pt))<.15 for g in geom):return
    return dist


def refine(scene,entities):
    """Map previous IDs to revised, held measurements without altering inputs.

    Run paint_verify on replacement hypotheses before use. The endfill object
    preserves old coordinates and records the extension toward each curb.
    """
    entities=list(entities)
    roads=scene['roads']
    if not roads.get('geometry'):return {}
    road=shape(roads['geometry'])
    if road.is_empty or not road.is_valid:return {}
    arms={a['id']:a for a in scene['arms']}
    occupied=[shape(e['geometry']) for e in entities]
    found={}
    for i,e in enumerate(entities):
        if e['family'] not in ('limit_line','crosswalk_edge'):continue
        if e.get('status')=='contradicted' or 'endfill' in e:continue
        arm=arms.get(e['arm'])
        if arm is None:continue
        parts=_faces(e)
        if not parts:continue
        p,faces,mid,v,w=parts
        theta=np.deg2rad(arm['outbound_deg'])
        right=np.array([np.cos(theta),-np.sin(theta)])
        if abs(v@right)<.81:continue
        section=roads.get('arms',{}).get(e['arm'],{})
        median=section.get('center_right_ft')
        changes=[]
        for j,u in ((0,-v),(1,v)):
            if e['family']=='limit_line':
                if u@right>=0 or median is None:continue
                if (mid[j]-scene['center'])@right>median-3:continue
            origin=mid[j]
            if not road.contains(sh.Point(origin)):continue
            distance=_curb(scene,road,origin,u)
            for extra,measure in _contrast(scene,origin,u,w):
                if distance is not None and distance<=extra:continue
                q=p.copy()
                q[faces[j]]+=extra*u
                a,b=faces[j]
                extension=sh.Polygon([p[a],p[b],q[b],q[a]])
                if not road.contains_properly(extension):continue
                if any(g.distance(extension)<.15 for k,g in enumerate(occupied) if k!=i):continue
                poly=sh.Polygon(q)
                if not poly.is_valid:continue
                p=q
                occupied[i]=poly
                changes.append(dict(end=j,side='approach_right' if u@right<0 else 'approach_left',
                    delta_ft=round(extra,3),curb_before_ft=None if distance is None else round(distance,3),
                    curb_after_ft=None if distance is None else round(distance-extra,3),**measure))
                break
        if not changes:continue
        delta=sum(r['delta_ft'] for r in changes)
        geometry=dict(type='Polygon',coordinates=[list(map(list,occupied[i].exterior.coords))])
        row=deepcopy(e)
        for key in ('support','transverse_ridge','screening_score','issues'):row.pop(key,None)
        row.update(geometry=geometry,length_ft=round(float(np.linalg.norm(mid[0]-mid[1]))+delta,3),
                   id=digest([scene['id'],e['family'],e['arm'],geometry])[:24],
                   endfill=dict(prior_id=e['id'],prior_geometry=deepcopy(e['geometry']),
                                prior_length_ft=e['length_ft'],delta_ft=round(delta,3),ends=changes),
                   status='unresolved',release_authorized=False,
                   flags=[*e.get('flags',[]),'observed_endfill','ambiguous_class'])
        found[e['id']]=row
    return found
