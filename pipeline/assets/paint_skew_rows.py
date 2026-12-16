"""Re-fit a sheared zebra crossing in measured stop and bar coordinates.
Dimensions in US survey feet. All proposals remain unverified."""
from collections import defaultdict
import numpy as np
import cv2
import shapely as sh
from shapely.geometry import shape,mapping
from paint_transverse_evidence import axis
from paint_pattern import identify


def _frame(arm,stop,bars):
    theta=np.radians(arm['outbound_deg'])
    u=np.array([np.sin(theta),np.cos(theta)])
    t=axis(stop)
    if t is None:return
    ends,w=t
    if not 1.<w<3.:return
    units=[]
    for e in bars:
        pair=axis(e)
        if not pair:return
        delta=pair[0][1]-pair[0][0]
        units.append(delta*np.sign(delta@u)/np.linalg.norm(delta))
    unit=np.median(units,axis=0)
    unit/=np.linalg.norm(unit)
    if unit@u<.965 or np.min(np.asarray(units)@unit)<.98:return
    u=unit;v=np.array([u[1],-u[0]])
    t=ends[1]-ends[0]
    if abs(t@v)<.53*np.linalg.norm(t):return
    m=(t@u)/(t@v)
    c=ends.mean(axis=0)-u*w/2*np.hypot(1,m)
    loc=np.array([np.array(shape(e['geometry']).centroid.coords[0])-c for e in bars])
    q=np.sort(loc@v);d=loc@(m*v-u)
    if not (5<np.median(d)<29 and np.min(d)>1.5 and np.max(d)<34):return
    g=np.diff(q)
    if min(g)<3 or min(g)>7.5:return
    approx=np.median(g[g<min(g)*1.4]);idx=np.r_[0,np.cumsum(np.rint(g/approx).astype(int))]
    p,b=np.polyfit(idx,q,1)
    if not 3.5<=p<=7.5 or max(abs(q-b-idx*p))>.55:return
    # Target heavily skewed or interrupted rows. The ordinary fit governs
    # fully occupied, regular small-angle rows.
    if abs(m)<.47 and idx[-1]==len(idx)-1:return
    if abs(m)>.47 and np.ptp(d)<4. and idx[-1]==len(idx)-1 and len(idx)>8:return
    return c,u,v,m,p,b,idx


def _sample(sc,fr,ix):
    c,u,v,m,p,b,idx=fr
    q=b+p*ix;z=np.arange(.4,37,.4);dx=np.arange(-20,21)*.2
    pts=c+np.outer(q[:,None]+dx,v+m*u).reshape(len(q),len(dx),2)[:,None,:,:]-np.outer(z,u)[:,None,:]
    ij=((pts-sc['center'])*[1/sc['step'],-1/sc['step']]+(np.array(sc['valid'].shape[::-1])-1)/2).astype('f')
    def sample(img,shift=0):
        return cv2.remap(img,(ij+shift).reshape(-1,len(dx),2).astype('f'),None,cv2.INTER_LINEAR).reshape(ij.shape[:-1])
    data=sample(sc['raw'].astype('f'))/1000
    rd=sample((sc['pavement']&sc['valid']).astype('f'))>.998
    shift=sc.get('_row_shift',[0.,0.])
    rgb=sc['aerial'].astype('f')
    av=sample(.5*(rgb[:,:,0]+rgb[:,:,1]),np.array(shift)*[1/sc['step'],-1/sc['step']])
    return z,dx,data,rd,av


def _peaks(sc,fr,ix):
    c,u,v,m,p,b,idx=fr
    z,x,data,rd,av=_sample(sc,fr,ix)
    k=int(round(p/.4))
    test=np.arange(20-min(6,19-k),21+min(6,19-k))
    def stats(a):
        core=(a[:,:,test-2]+a[:,:,test]+a[:,:,test+2])/3
        lf=a[:,:,test-k];rt=a[:,:,test+k]
        return core,core-.5*(lf+rt),core-np.maximum(lf,rt)
    lum,df,low=stats(data)
    bright,ca,ba=stats(av)
    ok=rd[:,:,test]&(z[None,:,None]>1.5)
    vote=ok&(lum>38)&(low>1.4)&(df>2.65)
    merits=(np.minimum(np.maximum(df,0),12)*vote).sum(axis=1)
    sel=np.argmax(merits-.08*np.max(merits,axis=1)[:,None]*abs(x[test]),axis=1)
    out=[]
    for i,j in enumerate(sel):
        idxs=np.flatnonzero(vote[i,:,j])
        groups=np.split(idxs,np.where(np.diff(idxs)>4)[0]+1)
        best=max(groups,key=len)
        if len(best)<7:continue
        lo,hi=best[0],best[-1]
        out.append(dict(index=int(ix[i]),shift=float(x[test[j]]),lo=float(z[lo]-.2),hi=float(z[hi]+.2),
            hits=len(best),laser=float(df[i,lo:hi+1,j].mean()),aerial=float(ca[i,lo:hi+1,j].mean()),
            density=len(best)/(hi-lo+1)))
    return out

def _measure(sc,fr,peaks):
    c,u,v,m,p,b,idx=fr
    ref=[e for e in peaks if e['index'] in idx and abs(e['shift'])<.85 and e['hits']>15 and e['density']>.65]
    if len(ref)<max(4,.70*len(idx)):return
    lo=float(np.median([e['lo'] for e in ref]))
    hi=float(np.median([e['hi'] for e in ref]))
    if not (1.6<=lo<=10. and 8.<hi-lo<31. and 6<(hi-lo)/np.hypot(1,m)<22):return
    # The old pitch is a proposal. Refit the sequence using only observed
    # positions with returns over most of the locally measured crossing.
    stable=[e for e in peaks if e['density']>.64 and e['laser']>3.6
            and abs(e['shift'])<=1.1 and e['lo']<lo+3 and abs(e['hi']-hi)<2.6]
    if len(stable)<4:return
    if max(e['index'] for e in stable)-min(e['index'] for e in stable)>len(stable)+3:return
    if abs(m)>.47:
        dm,db=np.polyfit([e['index'] for e in stable],[e['shift'] for e in stable],1)
        if abs(dm)>.18 or abs(db)>.54:return
        p+=dm;b+=db
    updated=(c,u,v,m,p,b,idx)
    slots=np.arange(-10,idx[-1]+11)
    z,x,data,rd,av=_sample(sc,updated,slots)
    # Obtain a robust paint width at independent transects, relative to
    # half-height cutoffs at the two adjacent gaps.
    radius=min(19,int(round(p/.4)))
    center=data[:,:,18:23].mean(2)
    left=data[:,:,20-radius];right=data[:,:,20+radius]
    d=center-.5*(left+right);low=center-np.maximum(left,right)
    region=(z>=lo)&(z<=hi)
    active=rd[:,:,20]&(low>1.4)&(d>2.65)&(center>38)
    limits=[]
    for profiles,base in [(data[:,:,20::-1],left),(data[:,:,20:],right)]:
        n=(profiles<.5*(center+base)[:,:,None]).argmax(2)
        limits.append((n-.5)*.2)
    diam=limits[0]+limits[1]
    train=active&region[None,:]&np.isin(slots,idx)[:,None]
    if train.sum()<30:return
    width=float(np.median(diam[train]))
    if not 1.45<width<min(3.55,.7*p):return
    scores={}
    for i,j in enumerate(slots):
        band=region&rd[i,:,20]
        if band.sum()<12:continue
        val=active[i,band].mean()
        ac=av[i,:,18:23].mean(1)-.5*(av[i,:,20-radius]+av[i,:,20+radius])
        clean=band&(av[i,:,20]>55)&(av[i,:,20]<247)
        cue=np.median(ac[clean]) if clean.sum()>=6 else 0.
        raw=float(np.median(d[i,band]))
        wt=float(np.mean((d[i,band]>2.4)&(center[i,band]>38)))
        # A return-side flank may be obscured by concrete. The independent
        # aerial image and an interior valley can support a single terminal.
        alt=float(np.mean((np.maximum(center[i]-left[i],center[i]-right[i])[band]>4)))
        scores[int(j)]=dict(lidar=round(float(val),4),contrast=round(raw,3),
            aerial=round(float(cue),3),weak=round(wt,4),one_side=round(alt,4),
            coverage=round(float(band.sum()/region.sum()),4))
    return updated,lo,hi,width,scores


def _poly(fr,q,w,lo,hi):
    c,u,v,m,*_=fr
    return sh.Polygon([c+x*(v+m*u)-z*u for x,z in
        ((q-w/2,lo),(q+w/2,lo),(q+w/2,hi),(q-w/2,hi))])


def _bounded(fr,q,w,lo,hi,layers,land):
    def valid(a,b):
        g=_poly(fr,q,w,a,b)
        return (land.covers(g) and all(g.disjoint(layers[k]) for k in ('curb','sidewalk','parcel')))
    if valid(lo,hi):return lo,hi
    # Clip the full width, keeping parallel, straight end cuts at a return.
    for side in (0,1):
        for delta in np.arange(.25,(hi-lo)-5.,.25):
            a,b=(lo+delta,hi) if side==0 else (lo,hi-delta)
            if valid(a,b):
                if _poly(fr,q,w,a,b).distance(layers['curb'])>.65:return
                return a,b

def _separate(e,fr,q,w,poly,arm):
    # Only a same-arm terminal trace within the bar width may be reassigned.
    if (e['arm']!=arm or e['family']!='longitudinal' or e.get('pattern') not in ('solid','broken','isolated')
        or e.get('status') not in ('unresolved','reconstructed') or e.get('release_authorized')):return None
    c,u,v,m,*_=fr
    g=shape(e['geometry'])
    if g.geom_type!='LineString' or not g.is_simple:return None
    inside=g.intersection(poly)
    if inside.length<3 or np.max(abs((sh.get_coordinates(inside)-c)@v-q))>.52*w:return None
    if abs((np.array(g.coords[-1])-g.coords[0])@u)<.84*g.length:return None
    ends=[sh.Point(g.coords[k]) for k in (0,-1)]
    if min(t.distance(poly) for t in ends)>1.5:return None
    rest=[h for h in sh.get_parts(g.difference(poly)) if h.length>1.5]
    if not rest:
        if e['status']!='unresolved' or inside.length<.7*g.length:return None
        return []
    if len(rest)>1 or rest[0].length<4.5 or rest[0].intersects(poly.buffer(-.01)):return None
    result=dict(e,geometry=mapping(rest[0]),length_ft=round(rest[0].length,3),
                flags=[*e.get('flags',[]),'ambiguous_class','split_at_crossing'],
                status='unresolved',prior_stroke_id=e['id'],release_authorized=False)
    for key in ('support','thin','issues','gap_to_next_ft','screening_score','station_ft'):result.pop(key,None)
    return [result]


def _fit(sc,arm,stop,bars,entities):
    fr=_frame(arm,stop,bars)
    if fr is None:return
    peaks=_peaks(sc,fr,np.arange(-10,fr[-1][-1]+11))
    meas=_measure(sc,fr,peaks)
    if not meas:return
    (c,u,v,m,p,b,idx),lo,hi,w,scores=meas
    fr=(c,u,v,m,p,b,idx)
    layers,land=sc['raw_road_context']
    ordered=sorted(bars,key=lambda e:shape(e['geometry']).centroid.coords[0]@v)
    prior={int(j):e for j,e in zip(idx,ordered)}
    # Intact low-angle bars retain their measured drawing. Extend only
    # the repeated positions. Recover discarded Q slots without flattening
    # a known intentional gap or relying on regularity alone.
    skew=abs(m)>.47
    if skew:
        if not all(scores.get(j,{}).get('lidar',0)>.6 for j in prior):return
    else:
        anchors=[e.get('row_fit',{}) for e in bars]
        if any(not a or a['fit_id']!=anchors[0]['fit_id'] for a in anchors):return
        row=anchors[0];p=float(row['pitch_ft']);w=float(row['width_ft'])
        u=np.array(row['axis_xy']);v=np.array([u[1],-u[0]])
        offset=ordered[0]['row_fit']['offset_ft'];m=float(row['slope'])
        origin=np.asarray(row['origin_xy'])
        chord=row['cut_intercepts_ft']
        def aligned(q):
            return sh.Polygon([origin+x*(v+m*u)+z*u for x,z in
                ((q-w/2,chord[0]),(q+w/2,chord[0]),(q+w/2,chord[1]),(q-w/2,chord[1]))])
    alias=set(e['id'] for e in bars)
    nearby=[(e,shape(e['geometry'])) for e in entities if e['id'] not in alias]
    changes={};retained={};missing=[];accepted={}
    seeds=[e['id'] for e in ordered]
    if sum(s.get('lidar',0)>.79 and s.get('aerial',0)>4 for j,s in scores.items() if j in prior)<2:return
    for j in sorted(scores):
        if not skew and j in prior:continue
        evidence=scores[j];q=b+p*j
        cue=evidence['aerial'];hit=evidence['lidar']
        strong=hit>.78 and evidence['contrast']>4. and cue>3.
        repeated=(evidence['weak']>.58 and hit>.48 and cue>8. and evidence['contrast']>2.75)
        edge=(not skew and j in (-1,idx[-1]+1) and evidence['weak']>.82 and
              evidence['one_side']>.87 and hit>.35 and cue>9.)
        if j not in prior and not (strong or repeated or edge):
            if 0<j<idx[-1]:missing.append(int(j))
            continue
        if skew:
            limits=_bounded(fr,q,w,lo,hi,layers,land)
            if not limits:continue
            a,d=limits;poly=_poly(fr,q,w,a,d)
            if (d-a)<hi-lo-.1 and j in prior:continue
            if evidence['coverage']<.34:continue
        else:
            a,d=row['cut_intercepts_ft'];poly=aligned(offset+j*p)
            if not land.covers(poly) or any(layers[k].intersects(poly) for k in ('curb','sidewalk','parcel')):continue
            if edge and poly.distance(layers['curb'])>1.2:continue
            if any(poly.intersects(shape(e['geometry'])) for e in bars):continue
        conflict=False;replaced={}
        for e,g in nearby:
            if not poly.intersects(g):continue
            new=_separate(e,fr,q,w,poly,arm['id']) if skew else None
            if new is None or e['id'] in changes:
                conflict=True;break
            replaced[e['id']]=(e,new)
        if conflict:continue
        meta=dict(index=int(j),pitch_ft=round(p,4),stop_id=stop['id'],seed_ids=seeds,
            cut_start_ft=round(float(a),4),cut_end_ft=round(float(d),4),
            mode='sheared_row' if skew else 'fitted_slot',observations=evidence,
            clipped=bool(skew and d-a<hi-lo-.1),release_authorized=False)
        if j in prior:
            meta.update(prior_id=prior[j]['id'],prior_geometry=prior[j]['geometry'])
            replaced[prior[j]['id']]=(prior[j],[])
        meta['reassigned_strokes']=[k for k in replaced if k not in alias]
        e=dict(arm=arm['id'],family='crosswalk_bar',group=arm['id']+'/skew-row' if skew else ordered[0]['group'],
            geometry=mapping(poly),width_ft=round(w,4),length_ft=round(float(d-a),4),
            pattern='repeated_bars',pitch_ft=round(p,4),confidence=round(.67*hit,3),color='unknown',
            status='unresolved',flags=['skew_row','ambiguous_class'],release_authorized=False,skew_row=meta)
        accepted[int(j)]=e
        changes.update(replaced)
    if skew and (not set(prior).issubset(accepted) or len(accepted)<len(prior)+2):return
    allpos=set(prior)|set(accepted)
    if not accepted:return
    # Every new terminal must be reached through consecutive measured slots.
    if not set(range(min(allpos),0)).issubset(allpos) or not set(range(idx[-1]+1,max(allpos)+1)).issubset(allpos):return
    if skew and len(allpos)!=max(allpos)-min(allpos)+1:return
    new=list(accepted.values())+[n for _,extra in changes.values() for n in extra]
    identify(sc,new)
    recorded=[row for row,_ in changes.values()]
    log=dict(arm=arm['id'],stop_id=stop['id'],prior_ids=seeds,superseded=recorded,
             new_ids=[e['id'] for e in new],prior_count=len(bars),revised_count=len(allpos),
             unsupported_indices=missing,pitch_ft=round(p,4),release_authorized=False)
    return new,log


def refine(sc,entities):
    """Return a complete new candidate list and a record of each replacement."""
    layers,land=sc.get('raw_road_context',({},None))
    if (land is None or not {'curb','parcel','sidewalk'}<=layers.keys() or
        not {'raw','aerial','pavement','valid'}<=sc.keys()):return entities,[]
    alignment=sc.get('alignment') or sc.get('checks',{}).get('alignment',{})
    if alignment.get('uncertain'):return entities,[]
    sc=dict(sc,_row_shift=[alignment.get('suggested_dx_ft',0.),alignment.get('suggested_dy_ft',0.)])
    rows=list(entities);logs=[]
    for arm in sc['arms']:
        own=[e for e in rows if e['arm']==arm['id']]
        stops=[e for e in own if e['family']=='limit_line' and e.get('status') not in ('contradicted','inferred')]
        bars=[e for e in own if e['family']=='crosswalk_bar']
        if (len(stops)!=1 or len(bars)<4 or any(e.get('skew_row') or e.get('release_authorized')
            or e.get('status') in ('contradicted','inferred') for e in bars)):continue
        fit=_fit(sc,arm,stops[0],bars,rows)
        if not fit:continue
        new,log=fit
        ids={e['id'] for e in log['superseded']}
        rows=[e for e in rows if e['id'] not in ids]+new
        logs.append(log)
    return rows,logs
