"""Look for missed physical bars in the coordinate frame of neighboring paint.

A measured repeating bed only constrains a search. Each returned bar needs
a bright center, observed darker sides and a contiguous run of valid samples.
An isolated interior return requires support on both sides. Beyond a terminal
bar only an observed pair or longer sequence may continue the crossing.
Conflicts with the municipal mask remain explicit. Nothing modifies that mask.
All lengths in this module are US survey feet. Thresholds are screening
heuristics for these intensity products, not design requirements.
"""
from collections import defaultdict
import cv2
import numpy as np
from scipy.signal import find_peaks
from scipy.ndimage import gaussian_filter
from shapely.geometry import Polygon,shape
from paint_crossings import _interval,_runs

def _bed(rows,center):
    """Derive local station, skew and pitch from a physical row of stripe polygons."""
    if len(rows)<4:return
    if any(len(r['geometry']['coordinates'][0])!=5 for r in rows):return
    vertices=np.array([b['geometry']['coordinates'][0][:-1] for b in rows])-center
    if vertices.shape!=(len(rows),4,2):return
    mid=vertices.mean(axis=1)
    # Both producer paths start with the short end face.
    axis=vertices[:,2:].mean(axis=1)-vertices[:,:2].mean(axis=1)
    lengths=np.linalg.norm(axis,axis=1)
    length=np.median(lengths)
    if not 7<=length<=22:return
    if min(lengths)<4:return
    axes=axis/lengths[:,None]
    axes[(axes@axes[0])<0]*=-1
    u=np.median(axes,axis=0);u/=np.linalg.norm(u)
    if np.min(axes@u)<.965:return
    v=np.array([u[1],-u[0]])
    s=mid@u;q=mid@v
    i,j=np.triu_indices(len(rows),1)
    keep=abs(q[i]-q[j])>3
    if not keep.all():return
    slope=np.median((s[i]-s[j])/(q[i]-q[j]))
    base=np.median(s-q*slope)
    if abs(slope)>1.1 or np.max(abs(s-q*slope-base))>2.8:return
    gaps=np.diff(np.sort(q))
    pitch=np.median(gaps)
    observed=abs(gaps-pitch)<.22*pitch
    if not 3.5<pitch<7.75 or np.sum(observed)<3:return
    width=np.median([r['width_ft'] for r in rows])
    return u,v,slope,base,np.sort(q),pitch,width,length,int(observed.sum())

def _scan(scene,bed):
    u,v,m,b,marks,pitch,width,length,_=bed
    d=scene['step']
    reach=min(90,pitch*14)
    q=np.arange(marks.min()-reach,marks.max()+reach,d*.5)
    s=np.arange(-.65*length,.65*length,d)
    x=q[None,:,None]*v+(s[:,None,None]+b+q[None,:,None]*m)*u
    raw=scene['raw'] if 'raw' in scene else scene['intensity']
    grid=(x*[1/d,-1/d]+(np.array(raw.shape[::-1])-1)*.5).astype('f')
    def sample(im):
        return cv2.remap(im.astype('f',copy=False),grid,None,cv2.INTER_LINEAR)
    ok=sample(scene['valid'])>.999
    vals=sample(raw)
    if 'raw' in scene:
        vals=(vals-26000)/20000
    a=gaussian_filter(np.where(ok,vals,0),(.5,.9))
    # Search through the middle of the skewed band. Dark flanks on both sides.
    margin=round(pitch/d)
    flanks=np.maximum(np.roll(a,margin,axis=1),np.roll(a,-margin,axis=1))
    contrast=a-flanks
    core=abs(s)<.31*length
    score=np.median(contrast[core],axis=0)
    peaks=find_peaks(score,distance=round(1.35*pitch/d),height=.155,prominence=.2)[0]
    for k in peaks:
        if k<margin+2 or k+margin+2>=len(q) or np.min(abs(marks-q[k]))<.58*pitch:continue
        if abs(q[k])>145:continue
        section=np.s_[:,k-margin:k+margin+1]
        valid=ok[section].all(axis=1)
        z=a[section]
        peak=z[:,margin]
        good=valid & (peak>.44)&(contrast[:,k]>.11)
        runs=[r for r in _runs(good,1) if len(r)*d>=max(5.4,.55*length) and np.min(abs(s[r]))<1.]
        if not runs:continue
        r=max(runs,key=len)
        if not valid[r[0]:r[-1]+1].all():continue
        # Stop at the last contrast sample inside the observed crossing band.
        # A bright parking line meeting the zebra cannot extend a measured end.
        lo,hi=max(s[r[0]],-.5*length),min(s[r[-1]],.5*length)
        if hi-lo<max(5.,.54*length):continue
        if abs(.5*(lo+hi))>2.4:continue
        pts=[]
        for j in r:
            cut=.5*peak[j]+.25*(z[j,0]+z[j,-1])
            interval=_interval(z[j],margin,cut)
            if interval:
                l,h=interval
                pts.append([s[j],q[k]+(.5*(l+h)-margin)*d*.5,(h-l)*d*.5])
        if len(pts)<.7*len(r):continue
        ss,qq,ww=np.array(pts).T
        w=np.median(ww)
        if not 1.15<=w<=3.65 or abs(w-width)>1.23 or np.std(ww)>.68:continue
        tilt,offset=np.polyfit(ss,qq,1)
        if abs(tilt)>.13 or np.std(qq-offset-tilt*ss)>.42:continue
        poly=Polygon([scene['center']+(offset+tilt*y+dx)*v+(b+y+(offset+tilt*y+dx)*m)*u
                      for y,dx in [(lo,-w/2),(lo,w/2),(hi,w/2),(hi,-w/2)]])
        # Correct side lengths for the skewed local coordinate transform.
        scale=np.hypot(tilt,1+tilt*m)
        if not poly.is_valid or poly.area<=0:continue
        yield dict(polygon=poly,q=offset,width=w/scale,length=(hi-lo)*scale,
                   coverage=len(r)/(r[-1]-r[0]+1),contrast=min(1.,score[k]))


def _mask(scene,poly):
    """Credit only an actual visible connected footprint, never an extrapolation."""
    d=scene['step']
    dims=np.array(scene['valid'].shape[::-1])
    pixels=np.rint((np.asarray(poly.exterior.coords)-scene['center'])*[1/d,-1/d]+(dims-1)*.5).astype('i')
    low=pixels.min(axis=0);high=pixels.max(axis=0)
    if np.any(low<0) or np.any(high>=dims):return
    x,y=low
    w,h=(high-low)+1
    inside=np.zeros((h,w),dtype='uint8')
    cv2.fillPoly(inside,[pixels-low],1)
    fp=inside.astype(bool)
    if not scene['valid'][y:y+h,x:x+w][fp].all():return
    return float(scene['pavement'][y:y+h,x:x+w][fp].mean())


def _supported(candidates,marks,pitch):
    # New groups must visibly touch an observed run in pitch space. Outside
    # the two terminal bars require two NEW contiguous repetitions. A lone
    # gap bar needs separate observed neighbors on both sides.
    if not candidates:return
    positions=np.array([c['q'] for c in candidates])
    allq=np.r_[marks,positions]
    order=np.argsort(allq)
    delta=np.diff(allq[order])
    for run in np.split(order,np.flatnonzero(abs(delta-pitch)>.20*pitch)+1):
        old=run<len(marks)
        if not old.any():continue
        first,last=np.flatnonzero(old)[[0,-1]]
        for j,key in enumerate(run):
            if key<len(marks):continue
            if j<first and first<2:continue
            if j>last and len(run)-last-1<2:continue
            yield candidates[key-len(marks)]


def detect(scene,existing):
    if not any(e['family']=='crosswalk_bar' for e in existing):return []
    groups=defaultdict(list)
    occupied=[]
    for e in existing:
        if e['family']=='crosswalk_bar':
            groups[e['arm'],e['group']].append(e)
        if e['family'] in ('crosswalk_bar','crosswalk_edge','limit_line'):
            occupied.append(shape(e['geometry']))
    result=[]
    for (arm,group),rows in sorted(groups.items()):
        bed=_bed(rows,np.asarray(scene['center']))
        if bed is None:continue
        marks,pitch=bed[4:6]
        candidates=[]
        for bar in _scan(scene,bed):
            poly=bar['polygon']
            support=_mask(scene,poly)
            if support is None:continue
            if support<.88 and (bar['contrast']<.23 or bar['coverage']<.78):continue
            if any(poly.intersects(p) for p in occupied):continue
            bar['on_road']=support
            candidates.append(bar)
        for bar in _supported(candidates,marks,pitch):
            poly=bar['polygon']
            if any(poly.intersects(p) for p in occupied):continue
            occupied.append(poly)
            flags=['measured_bar_recovery','arm_assignment_needs_review']
            if bar['on_road']<.88:flags.append('curb_mask_conflict')
            result.append(dict(family='crosswalk_bar',arm=arm,group=group,pattern=rows[0]['pattern'],
                color='unknown',flags=flags,release_authorized=False,
                geometry=dict(type='Polygon',coordinates=[list(map(list,poly.exterior.coords))]),
                width_ft=round(float(bar['width']),3),length_ft=round(float(bar['length']),3),
                support_fraction=round(float(bar['coverage']),3),
                observed_contrast=round(float(bar['contrast']),3),
                pitch_ft=round(float(pitch),3),pitch_samples=bed[-1],
                confidence=round(float(min(.75,.5*bar['coverage']+.35*bar['contrast'])),3)))
    return result
