"""Constrained fit to a repeated crosswalk, in local US survey feet.

Preserve the observed slot sequence. Model a common direction, normal
width and pitch, and two parallel cut lines. Re-read the end transitions
along that direction. A gap, an obstruction or a visibly different stop
can veto a proposed change. Lidar intensity supplies the fit. Aerial data
remains reserved for verification.
"""
from collections import defaultdict
import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape
from scipy.ndimage import uniform_filter1d
from paint_pattern import model
from paint_transverse_evidence import axis
from paint_bar_recovery import _mask
from placement import digest


def _lattice(q, pitch):
    """Rounding identifies a skipped station, never a new paint polygon."""
    slots=np.r_[0,np.cumsum(np.maximum(1,np.rint(np.diff(q)/pitch).astype(int)))]
    a,b=np.triu_indices(len(q),1)
    rate=np.median((q[b]-q[a])/(slots[b]-slots[a]))
    offset=np.median(q-rate*slots)
    for _ in range(3):
        error=q-(offset+rate*slots)
        keep=abs(error)<min(.18*pitch,.8)
        if keep.sum()<max(3,.68*len(q)):return q.copy(),float(pitch),slots
        rate,offset=np.polyfit(slots[keep],q[keep],1,w=1/np.maximum(.35,abs(error[keep])))
    if not (.87*pitch<rate<1.13*pitch):return q.copy(),float(pitch),slots
    fitted=offset+rate*slots
    keep=abs(fitted-q)<min(.155*rate,.75)
    return np.where(keep,fitted,q),float(rate),slots


def _centers(sc,r,q,width,pitch):
    """Do both visible edges agree with the pitch grid across the stripe?

    Sample across each bar on 13 parallel transects. A local offset confirmed
    by the edges is stronger than equal spacing alone. Only remove lateral
    noise within part of a source cell. Keep wider departures when uncertain.
    """
    d=sc['step']
    dx=np.linspace(-.49*pitch,.49*pitch,33)
    across=r['q'][:,None,None]+dx
    y=r['b']+across*r['m']+np.linspace(-.29,.29,13)[None,:,None]*r['length']
    xy=across[...,None]*r['v']+y[...,None]*r['u']
    ij=(xy*[1/d,-1/d]+(np.array(sc['valid'].shape[::-1])-1)/2).astype('f')
    def sample(buf):
        return cv2.remap(buf,ij.reshape(-1,len(dx),2),None,cv2.INTER_LINEAR).reshape(ij.shape[:-1])
    z=sample(sc['_signal'])
    clear=(sample(sc['_clear'])>.999).all(axis=2)
    side=(z[:,:,:3].mean(axis=2)+z[:,:,-3:].mean(axis=2))/2
    core=z[:,:,abs(dx)<width*.21].mean(axis=2)
    # A half-height crossing on each side is insensitive to a bright middle.
    mask=z>(.5*(side+core))[:,:,None]
    lo=16-np.argmax(~mask[:,:,16::-1],axis=2)
    hi=16+np.argmax(~mask[:,:,16:],axis=2)
    good=clear&(core>side+.18)&(lo<15)&(hi>17)
    length=dx[hi]-dx[lo]-(dx[1]-dx[0])
    good&=(length>.62*width)&(length<1.44*width)
    offsets=(dx[lo]+dx[hi])/2
    result=r['q'].copy()
    for i,prior in enumerate(r['q']):
        centers=offsets[i,good[i]]
        # Noise below a quarter cell cannot establish a special offset.
        if len(centers)<7:
            if abs(q[i]-prior)<=.25*d:result[i]=q[i]
            continue
        shift=np.median(centers)
        if abs(shift)>.95*d or np.median(abs(centers-shift))>.55*d:continue
        center=prior+.5*shift
        if abs(q[i]-center)<=.35*d:result[i]=q[i]
        else:result[i]=center
    return result


def _profiles(sc,r,q,w,pitch):
    """Three inner samples and two adjacent pavement samples per station."""
    d=sc['step']
    h=np.arange(-np.ceil((r['length']/2+10)/d),np.ceil((r['length']/2+10)/d)+1)*d
    offsets=np.array([-.46*pitch,-.235*w,0,.235*w,.46*pitch])
    x=q[:,None,None]+offsets
    y=(r['b']+r['m']*x)+h[None,:,None]
    points=x[...,None]*r['v']+y[...,None]*r['u']
    ij=(points*[1/d,-1/d]+(np.array(sc['valid'].shape[::-1])-1)/2).astype('f')
    def sample(buf):
        return cv2.remap(buf,ij.reshape(-1,5,2),None,cv2.INTER_LINEAR).reshape(ij.shape[:-1])
    z=sample(sc['_signal'])
    good=sample(sc['_clear'])>.999
    fg=z[:,:,1:4].mean(axis=2)
    contrast=fg-.5*(z[:,:,0]+z[:,:,4])
    band=uniform_filter1d(contrast,3,axis=1)
    core=abs(h)<r['length']*.27
    strength=np.median(band[:,core],axis=1)
    cuts=np.clip(strength*.45,.095,.37)
    seen=(band>cuts[:,None])&(fg>.29)&good.all(axis=2)
    return h,band,fg,seen,strength,cuts


def _tips(profiles,r,q):
    """First sustained transition on each side of the center of the row."""
    h,c,fg,seen,strength,cuts=profiles
    loc=np.full((len(q),2),np.nan)
    zero=len(h)//2
    for i,s in enumerate(seen):
        if strength[i]<.125 or np.mean(s[zero-3:zero+4])<.57:continue
        for j,sign in enumerate((-1,1)):
            ix=np.arange(zero,zero+sign*(zero+1),sign)
            a=s[ix]
            dark=np.flatnonzero(~a[1:-2]&~a[2:-1]&~a[3:])+1
            if not len(dark):continue
            k=int(dark[0])
            if k<5 or np.mean(a[:k])<.72:continue
            end=ix[k];prev=ix[k-1]
            f=np.clip((c[i,prev]-cuts[i])/max(.01,c[i,prev]-c[i,end]),0,1)
            loc[i,j]=r['b']+r['m']*q[i]+h[prev]+f*(h[end]-h[prev])
    return loc


def _rails(q,tips,r):
    """Robust common slope from opposite ends, then shared intercepts."""
    i,j=np.triu_indices(len(q),1)
    far=(q[j]-q[i])>=max(5,.25*np.ptp(q))
    slopes=((tips[j]-tips[i])/(q[j]-q[i])[:,None])[far]
    slopes=slopes[np.isfinite(slopes)]
    if len(slopes)<4:return
    m=np.median(slopes)
    if abs(m)>1.3 or abs(m-r['m'])>.37:return
    # Fit both end lines together with one shared slope. The intercepts
    # may move independently, so a uniformly clipped row can grow.
    x=q-q.mean()
    ok=np.isfinite(tips)
    if min(ok.sum(axis=0))<max(3,.50*len(q)):return
    b=np.nanmedian(tips-x[:,None]*m,axis=0)
    a=np.column_stack([np.repeat(x,2),np.tile(np.eye(2),(len(q),1))])
    for _ in range(4):
        err=abs(tips-(x[:,None]*m+b))
        use=err<1.65
        if min(use.sum(axis=0))<max(3,.5*len(q)):return
        w=np.minimum(1.,.6/np.maximum(.01,err[use]))
        beta=np.linalg.lstsq(a[use.ravel()]*w[:,None],tips[use]*w,rcond=None)[0]
        m,b=beta[0],beta[1:]
    length=b[1]-b[0]
    if not (5.6<length<27 and .72*r['length']<length<1.8*r['length'] and abs(m)<1.3):return
    return m,b-q.mean()*m,int(use.sum())


def _bound(sc,group,entities,r,q,rails):
    """Keep the whole row inside visible ladder borders. Never move an edge."""
    m,b,n=rails
    edges={}
    for e in entities:
        if e['family']!='crosswalk_edge' or e['arm']!=group[0]['arm']:continue
        xy=np.array(e['geometry']['coordinates'][0][:-1])-sc['center']
        x,y=xy@r['v'],xy@r['u']
        overlap=min(q.max(),x.max())-max(q.min(),x.min())
        if overlap<.6*np.ptp(q):continue
        es=np.polyfit(x,y,1)[0]
        if abs(es-m)>.115:continue
        mid=np.mean(y-m*x)
        j=int(np.argmin(abs(mid-b)))
        if abs(b[j]-mid)>2.1:continue
        if j in edges:return None
        edges[j]=(es,x,y)
    if not edges:return m,b,n,[]
    slope=np.mean([v[0] for v in edges.values()])
    offset=b+(m-slope)*q.mean()
    for j,(_,x,y) in edges.items():
        inner=y-slope*x
        face=inner.min()-.002 if j else inner.max()+.002
        if abs(face-offset[j])>2.1:return None
        offset[j]=face
    if offset[1]-offset[0]<5.5:return None
    return slope,offset,n,sorted(edges)


def _polygon(sc,r,q,w,m,ends):
    return sh.Polygon([sc['center']+(q+dx)*r['v']+(h+dx*m)*r['u']
                       for h,dx in [(ends[0],-w/2),(ends[0],w/2),(ends[1],w/2),(ends[1],-w/2)]])


def _candidate(sc,r,e,q,width,m,ends,tips,profiles,i,bounds):
    h,band,fg,seen,strength,cuts=profiles
    pts=axis(e)[0]-sc['center']
    prior=np.sort(pts@r['u'])
    oldq=pts.mean(axis=0)@r['v']
    span=prior[1]-prior[0]
    if span<4 or np.ptp(pts@r['v'])>min(1.85,span*.16):return
    if abs(width-e['width_ft'])>1.05:return
    if strength[i]<.12:return
    reduced=[]
    # A strong isolated early exit or longer visible stroke is an exception.
    # Keep a measured deviation instead of forcing every end to a datum.
    y=h+r['b']+r['m']*q
    for j,sign in enumerate((-1,1)):
        gap=(ends[j]-prior[j])*sign
        if abs(gap)>min(10.,.8*span):
            ends[j]=prior[j]
            reduced.append(j)
            continue
        if j in bounds and -2.1<gap<.85:continue
        if np.isfinite(tips[j]) and abs(tips[j]-ends[j])>2.:
            early=sign*(tips[j]-ends[j])<0
            beyond=(y-tips[j])*sign
            quiet=(beyond>.35)&(beyond<1.8)
            inside=(beyond<-.35)&(beyond>-1.8)
            cutoff=fg[i,inside].mean()-fg[i,quiet].mean() if quiet.any() and inside.any() else 0
            if cutoff>.19 and (early or abs(tips[j]-prior[j])<1.35):
                ends[j]=tips[j]
                reduced.append(j)
        gap=(ends[j]-prior[j])*sign
        if gap>.85:
            added=((y-prior[j])*sign>=-.4)&((y-ends[j])*sign<=-.2)
            # A visible but faded continuation can fall below half height.
            weak=(band[i]>.09)&(fg[i]>.31)
            if not added.any() or np.mean(weak[added])<.62:
                ends[j]=prior[j]
                reduced.append(j)
        elif gap< -2.25:
            removed=((y-ends[j])*sign>.45)&((y-prior[j])*sign<0)
            if removed.any() and np.mean(seen[i,removed])>.63:
                ends[j]=prior[j]
                reduced.append(j)
    if ends[1]-ends[0]<5:return
    core=(y>ends[0]+.35)&(y<ends[1]-.35)
    support=float(np.mean(seen[i,core]))
    if support<.65:return
    poly=_polygon(sc,r,q,width,m,ends)
    surface=_mask(sc,poly)
    if surface is None or surface<.9:return
    curb=sc.get('mapped_curb')
    if curb is not None and not curb.is_empty and poly.intersects(curb):return
    return poly,dict(end_exceptions=sorted(set(reduced)),normal_shift_ft=round(float(q-oldq),4),
                     support_fraction=round(support,4),length_ft=float(ends[1]-ends[0]))


def refine(scene,entities):
    """Refit supported bars once. Return replacements keyed by input ID."""
    groups=defaultdict(list)
    for e in entities:
        if e['family']=='crosswalk_bar':groups[e['arm'],e['group']].append(e)
    if not groups:return {}
    signal=scene['intensity'].astype('f',copy=False)
    if 'raw' in scene:signal=np.maximum(signal,(scene['raw'].astype('f')-26000.)/21000.)
    sc=dict(scene,_signal=signal,_clear=scene['valid'].astype('f'))
    occupied=[shape(e['geometry']) for e in entities]
    index=sh.STRtree(occupied)
    results={};revised=[]
    for key,group in sorted(groups.items()):
        if len(group)<4 or any('row_fit' in e for e in group):continue
        group.sort(key=lambda e:e['id'])
        r=model(group,sc['center'])
        if r is None:continue
        curb=sc.get('mapped_curb')
        if curb is not None and not curb.is_empty:
            trace=sc['center']+np.outer(r['q'],r['v'])+np.outer(r['s'],r['u'])
            if sh.LineString(trace).intersects(curb):continue
        by_id={e['id']:e for e in group}
        q,pitch,slots=_lattice(r['q'],r['pitch'])
        width=r['width']
        # Keep the nominal lattice separate from each measured placement.
        origin=float(np.median(q-pitch*slots))
        q=_centers(sc,r,q,width,pitch)
        profiles=_profiles(sc,r,q,width,pitch)
        tips=_tips(profiles,r,q)
        rails=_rails(q,tips,r)
        if rails is None:continue
        bounded=_bound(sc,group,entities,r,q,rails)
        if bounded is None:continue
        m,intercepts,n,bounds=bounded
        datum=dict(axis_xy=r['u'].tolist(),slope=float(m),cut_intercepts_ft=intercepts.tolist(),
                   origin_xy=list(sc['center']),pitch_ft=float(pitch),width_ft=width,
                   measured_tips=n,bar_count=len(group),border_faces=bounds)
        fit_id=digest([key,datum])[:20]
        for i,uid in enumerate(r['ids']):
            e=by_id[uid]
            if 'curb_mask_conflict' in e.get('flags',[]):continue
            proposal=_candidate(sc,r,e,q[i],width,m,intercepts+m*q[i],tips[i],profiles,i,bounds)
            if proposal is None:continue
            poly,ev=proposal
            if any(entities[t]['id']!=uid and (occupied[t].geom_type=='LineString'
                    or poly.intersection(occupied[t]).area>1e-5)
                   for t in index.query(poly,predicate='intersects')):continue
            if any(g.intersects(poly) for g in revised):continue
            revised.append(poly)
            note=dict(**datum,**ev,fit_id=fit_id,slot=int(slots[i]),offset_ft=float(q[i]),
                      prior_id=uid,prior_geometry=e['geometry'],prior_width_ft=e['width_ft'],
                      prior_length_ft=e['length_ft'],release_authorized=False)
            note['grid_offset_ft']=origin+pitch*int(slots[i])
            note['local_offset_ft']=float(q[i]-note['grid_offset_ft'])
            if 'pitch_ft' in e:note['prior_pitch_ft']=e['pitch_ft']
            results[uid]=dict(e,geometry=sh.geometry.mapping(poly),row_fit=note,
                length_ft=round(ev['length_ft'],3),width_ft=round(width,3),pitch_ft=round(pitch,3),
                flags=[*e.get('flags',[]),'joint_crosswalk_fit'],status='unresolved',release_authorized=False)
    return results
