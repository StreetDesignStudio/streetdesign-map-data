"""Find a transverse stripe directly in the inbound pavement intensity raster.

No stop record, turning lane or crossing is necessary for a search. A
ridge first nominates an axis. The original samples on both sides then
determine span, thickness, continuity and orientation. All dimensions
are screening parameters in US survey feet, never authority to install.
"""
from collections import Counter
import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape, mapping
from scipy.ndimage import maximum_filter1d
import paint_stop_legend
from paint_flow import _control, _network
from paint_pattern import identify
from paint_stop_context import _curb, _divider, _crossing


def _sample(sc,p):
    d=sc['step']
    grid=((p-sc['center'])*[1/d,-1/d]+(np.array(sc['valid'].shape[::-1])-1)/2).astype('f')
    def remap(img):return cv2.remap(img,grid,None,cv2.INTER_LINEAR)
    return remap(sc['_light']),remap(sc['_ok'])>.99,remap(sc['_road'])>.5


def _seeds(sc,x,y):
    # The road bearing only defines a window. Let the scanned paint set
    # the angle, including sharply skewed crossings on either diagonal.
    d=sc['step']
    q=np.arange(-72,54,d)
    s=np.arange(4,108,d)
    p=sc['center']+np.outer(s,y)[:,None,:]+np.outer(q,x)
    a,ok,road=_sample(sc,p)
    a=cv2.GaussianBlur(a,(3,3),.67)
    k=round(3.1/d)
    core=a[k:-k]
    delta=core-np.maximum(a[:-2*k],a[2*k:])
    active=ok[k:-k]&ok[2*k:]&ok[:-2*k]&road[k:-k]&(delta>.095)&(core>.39)
    # Use a narrow ridge, not the two sides of one edge as two votes.
    peaks=core+.32*delta
    active &= peaks>=maximum_filter1d(peaks,5,axis=0)-.007
    lines=cv2.HoughLinesP(np.uint8(active)*255,1,np.pi/180,threshold=9,
                          minLineLength=round(5.1/d),maxLineGap=round(2.1/d))
    if lines is None:return
    spans=[]
    for u,v,w,z in lines[:,0]:
        if u>=w or abs(z-v)>1.16*(w-u):continue
        mid=np.array([(q[u]+q[w])/2,(s[k+v]+s[k+z])/2])
        if mid[0]>31 or mid[1]<10 or mid[1]>99:continue
        tangent=x*(w-u)+y*(z-v)
        spans.append((float(np.hypot(w-u,z-v)),sc['center']+mid[0]*x+mid[1]*y,
                      tangent/np.linalg.norm(tangent)))
    seen=[]
    for mag,pt,t in sorted(spans,key=lambda r:-r[0]):
        if any(t@a>.998 and abs((pt-c)@b)<.72 and abs((pt-c)@a)<9 for c,a,b in seen):continue
        n=np.array([-t[1],t[0]])
        seen.append((pt,t,n))
        yield pt,t,n



def _edge_seeds(sc,x,y):
    """Recover short, faded and offset stripes from opposing edge gradients.

    A Hough vote can split at a small rotation or saturated patch. A finite
    contrast edge nominates a second axis. Its dark/light orientation alone
    never determines a marking, width or traffic use.
    """
    d=sc['step']
    q=np.arange(-76.,76.,d)
    s=np.arange(5.,105.,d)
    p=sc['center']+np.outer(s,y)[:,None,:]+np.outer(q,x)
    a,valid,road=_sample(sc,p)
    # A slow spatial background removes changes in surface brightness.
    high=a-cv2.GaussianBlur(a,(0,0),3./d)
    image=np.uint8(np.clip(106+175*high,0,255))
    # Favor elongated weak transverse returns without averaging the
    # reconstruction itself. Always remeasure at native sample spacing.
    smooth=cv2.blur(high,(9,1))
    k=round(2.5/d)
    z=smooth[k:-k]
    profile=z-np.maximum(smooth[:-2*k],smooth[2*k:])
    active=(profile>.095)&(profile>=maximum_filter1d(profile,5,axis=0))&road[k:-k]&valid[k:-k]
    votes=cv2.HoughLinesP(np.uint8(active)*255,1,np.pi/180,threshold=15,minLineLength=round(12/d),maxLineGap=round(3/d))
    if votes is not None:
        for u,v,w,h in votes[:,0]:
            if w<=u or abs(v-h)>.24*(w-u):continue
            tx=(w-u)*x+(h-v)*y
            tx/=np.linalg.norm(tx)
            mid=sc['center']+x*.5*(q[u]+q[w])+y*.5*(s[k+v]+s[k+h])
            yield mid,tx,np.array([-tx[1],tx[0]])
    edges=cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD).detect(image)[0]
    if edges is None:return
    spans=[]
    for u,v,w,z in edges[:,0]:
        if abs(v-z)>1.18*abs(w-u):continue
        length=np.hypot(w-u,z-v)*d
        if length<5.6:continue
        i,j=round((v+z)/2),round((u+w)/2)
        if not (valid[i,j] and road[i,j]):continue
        tx=(w-u)*x+(z-v)*y
        tx=tx/np.linalg.norm(tx)*np.sign(w-u)
        ny=np.array([-tx[1],tx[0]])
        mid=sc['center']+x*(q[0]+d*.5*(u+w))+y*(s[0]+d*.5*(v+z))
        steps=np.linspace(-.38,.38,9)*length
        pair=mid+np.outer(steps,tx)[:,None,:]+np.outer([-1.,1.],ny)
        lum,ok,_=_sample(sc,pair)
        if ok.all(axis=1).sum()<6:continue
        contrast=float(np.median(lum[:,1]-lum[:,0]))
        if abs(contrast)<.12:continue
        spans.append((length*min(.6,abs(contrast)),mid+ny*np.sign(contrast),tx,ny))
    seen=[]
    for score,pt,t,n in sorted(spans,key=lambda e:-e[0]):
        if any(t@a>.998 and abs((pt-c)@b)<.55 and abs((pt-c)@a)<6 for c,a,b in seen):continue
        seen.append((pt,t,n))
        yield pt,t,n


def _extra_mask(sc,arm):
    """Permit a search beyond a clipped *derived* mask only at a signed
    approach with raw curb and land data. The original pavement and the
    independent verifier are unchanged, so any conflict remains explicit.
    """
    if _control(arm)['kind']!='stop':return sc
    if 'source' not in sc or 'raw_road_context' not in sc:return sc
    if not sc['_road'].any():return sc
    return dict(sc,_road=sc['_ok'],_expanded=True)


def _ridges(sc,pt,x,y):
    # Subcell profiles normal to a candidate axis. A sample only counts
    # with a distinct bright core and two visible darker flanks.
    d=sc['step'];h=d/2
    q=np.arange(-round(72/d),round(72/d)+1)*d
    t=np.arange(-22,23)*h
    a,ok,road=_sample(sc,pt+np.outer(q,x)[:,None,:]+np.outer(t,y))
    smooth=cv2.blur(a,(3,1))
    k=round(2.45/h)
    middle=smooth[:,k:-k]
    delta=middle-np.maximum(smooth[:,:-2*k],smooth[:,2*k:])
    i=np.arange(len(q))
    j=k+np.argmax(delta-.08*abs(t[k:-k]),axis=1)
    peak=smooth[i,j];contrast=delta[i,j-k]
    dark=(smooth[i,j-k]+smooth[i,j+k])/2
    threshold=.52*peak+.48*dark
    below=a<threshold[:,None]
    idx=np.arange(len(t))[None,:]
    u=np.max(np.where(below&(idx<j[:,None]),idx,-1),axis=1)
    v=np.min(np.where(below&(idx>j[:,None]),idx,len(t)),axis=1)
    good=(u>=0)&(v<len(t))&ok[i,j-k]&ok[i,j+k]&ok[i,j]&road[i,j]
    u=u.clip(0,len(t)-2);v=v.clip(1,len(t)-1)
    left=t[u]+h*np.clip((threshold-a[i,u])/np.maximum(a[i,u+1]-a[i,u],1e-5),0,1)
    right=t[v]-h*np.clip((threshold-a[i,v])/np.maximum(a[i,v-1]-a[i,v],1e-5),0,1)
    wid=right-left
    z=(left+right)/2
    valid=np.flatnonzero(good&(contrast>.104)&(peak>.425)&(wid>.69)&(wid<3.25)&(abs(z)<1.85))
    def contiguous(indices):
        # Contact with a longitudinal stripe can erase one shoulder.
        # Bridge only locally bright, valid pavement, never a sensor void.
        breaks=[]
        for k in np.where(np.diff(indices)>1)[0]:
            left,right=indices[k:k+2]
            r=np.arange(left+1,right)
            height=np.linspace(z[left],z[right],right-left+1)[1:-1]
            j=np.rint(height/h+len(t)//2).astype(int)
            if ((right-left)*d>5.25 or not np.all(ok[r,j]&road[r,j])
                or not np.all(a[r,j]>.38)):breaks.append(k+1)
        return np.split(indices,breaks)
    for row in contiguous(valid):
        if len(row)*d<6.2 or min(abs(q[row]))>2.4:continue
        for cutoff in (.64,.46):
            m,b=np.polyfit(q[row],z[row],1)
            residual=np.abs(z[row]-b-m*q[row])
            keep=row[residual<cutoff]
            if len(keep)*d<6.2:break
            row=keep
        if abs(m)>.16:continue
        for part in contiguous(row):
            # A single sample beyond an interruption cannot fix a tip.
            while len(part)>=3 and part[2]-part[0]>4:part=part[1:]
            while len(part)>=3 and part[-1]-part[-3]>4:part=part[:-1]
            if len(part)*d<6.2 or min(abs(q[part]))>2.4:continue
            m,b=np.polyfit(q[part],z[part],1)
            if abs(m)>.16:continue
            scale=np.hypot(1,m)
            lo,hi=q[part[0]]-.5*d,q[part[-1]]+.5*d
            span=(hi-lo)*scale
            width=np.median(wid[part])/scale
            rms=np.sqrt(np.mean((z[part]-m*q[part]-b)**2))
            coverage=len(part)*d/(hi-lo)
            power=np.median(contrast[part])
            if (span<9 or width<.94 or width>2.82 or coverage<.62 or
                rms>.32 or np.std(wid[part])>.59 or power<.135):continue
            axis=(x+m*y)/scale
            mid=pt+b*y+(x+m*y)*(lo+hi)/2
            yield mid,axis,np.array([-axis[1],axis[0]]),span,width,coverage,power,rms


def _signal(scene):
    a=scene['intensity']
    if 'raw' in scene:
        # Preserve highlight detail on a high-reflectance flight.
        a=np.maximum(a,(scene['raw'].astype('f')-26000.)/21000.)
    return dict(scene,_light=a.astype('f'),_ok=scene['valid'].astype('f'),
                _road=scene['pavement'].astype('f'))


def _pair(sc,mid,t,n,l):
    """A similar parallel stripe could make this a crossing border or bar."""
    q=np.linspace(-.42*l,.42*l,23)
    z=np.arange(-23.,23.1,.4)
    a,v,rd=_sample(sc,mid+np.outer(z,n)[:,None,:]+np.outer(q,t))
    a=cv2.blur(a,(1,3))
    k=6
    core=a[k:-k]
    hit=((core-np.maximum(a[:-2*k],a[2*k:])>.14)&(core>.49)
          &v[k:-k]&v[2*k:]&v[:-2*k]&rd[k:-k])
    idx=np.where((np.abs(z[k:-k])>3.3)&(hit.mean(axis=1)>.63))[0]
    return bool(len(idx))


def _collisions(poly,axis,obstacles):
    # A lane divider terminating at the stripe is a real junction, not
    # competing paint. Reject co-linear strokes and physical overlaps.
    joins=[]
    for e,g in obstacles:
        if not poly.intersects(g):continue
        if e['family']=='limit_line':return 'existing_stop',[]
        if e['family']!='longitudinal' or g.geom_type!='LineString':
            return 'occupied',[]
        a,b=np.asarray(g.coords)[[0,-1]]
        if abs((b-a)@axis)>.82*np.linalg.norm(b-a) or g.intersection(poly).length>3.8:
            return 'occupied',[]
        joins.append(e['id'])
    return None,joins


def _rank(sc,arm,right,up,ridge,items,obstacles,reasons):
    def reject(reason):reasons[reason]+=1
    mid,t,n,l,w,c,p,rms=ridge
    if t@right<.665:return reject('angle')
    control=_control(arm)
    net=_network(arm)
    one=net.get('inbound') is True and net.get('outbound') is False
    road=sc.get('roads',{}).get('arms',{}).get(arm['id'],{})
    dx=(mid-sc['center'])@right-(road.get('center_right_ft') or 0.)
    station=(mid-sc['center'])@up
    if station<12 or station>96:return reject('outside_inbound')
    near=_curb(sc,mid,-t)
    far=_curb(sc,mid,t)
    if near is None or near<l/2-min(2.,.13*l):return reject('missing_inbound_curb')
    rays=[_curb(sc,mid+n*h,-t) for h in (-w/2,w/2)]
    if None in rays:return reject('curb_uncertain')
    left=min(l/2,min(near,*rays)-.04)
    gap=near-left
    if left+l/2<9:return reject('short')
    bounds=sh.Polygon([mid+t*q+n*h for q,h in
            ((-left,-w/2),(l/2,-w/2),(l/2,w/2),(-left,w/2))])
    if bounds.intersects(sc['mapped_curb']):return reject('curb_collision')
    layers,land=sc.get('raw_road_context',({},None))
    if land is None or not land.covers(bounds) or any(bounds.intersects(layers[k])
            for k in ('parcel','sidewalk') if k in layers):return reject('off_road')
    # On a skew crossing the end of a fitted crosswalk bar can project
    # into the stop stripe. Preserve the crossing and trim only a small
    # corner conflict. Never trim to evade an overlapping stop.
    clipped=0.
    for feature,g in obstacles:
        if (feature['family']!='crosswalk_bar' or feature['arm']!=arm['id']
            or not bounds.intersects(g)):continue
        common=bounds.intersection(g)
        reach=min((sh.get_coordinates(common)-mid)@t)
        if common.area>.05*bounds.area or reach<l/2-min(4.,.13*l):
            return reject('crossing_overlap')
        clipped=max(clipped,l/2-reach+.05)
    if clipped:
        if left+l/2-clipped<9:return reject('short')
        bounds=sh.Polygon([mid+t*q+n*h for q,h in
                ((-left,-w/2),(l/2-clipped,-w/2),(l/2-clipped,w/2),(-left,w/2))])
    # A sloped hypothesis may end in the middle of a longer stripe.
    # Recheck the refitted axis beyond its inner tip before accepting the span.
    ends=mid+np.outer(l/2+np.arange(1.,5.1,.4),t)[:,None,:]+np.outer([-2.5,0.,2.5],n)
    lum,val,rd=_sample(sc,ends)
    continuation=(val.all(axis=1)&rd[:,1]&(lum[:,1]>.46)&
                  (lum[:,1]-np.maximum(lum[:,0],lum[:,2])>.16))
    if continuation.mean()>.78:return reject('continued_paint')
    fail,joins=_collisions(bounds,t,obstacles)
    if fail:return reject(fail)
    mid=mid+t*(l/2-left-clipped)/2
    l=left+l/2-clipped
    width=near+far if far is not None else road.get('width_ft')
    # A one-sided cut on a return cannot supply a road width. A signed,
    # offset side street can still supply two measured tips. Keep the
    # width and carriageway fraction unknown in this case.
    single=width is None
    if single:
        if not (control['kind']=='stop' and c>.91 and p>.40 and gap<1.5 and
                9<=l<=24 and w>1.2 and rms<.22):return reject('unknown_width')
    elif width<13:return reject('unknown_width')
    share=None if single else l/width
    direct=control['kind']=='stop'
    # Across a flaring return the next hit on the far side can be on a
    # different street. The paint span is still measured independently.
    flared=not single and direct and .15<=share<.22 and c>.89 and p>.27 and gap<=5 and rms<.24
    if not one and not single and not flared and not .22<=share<=.79:return reject('road_share')
    if not single and share>1.02:return reject('road_share')
    offset=bool(not one and dx>-.8)
    paired=not single and far is not None and near+l*.5<=width*.76
    if offset and not (direct and (single or paired) and gap<3.5 and
                       (c>=.81 and p>.24 or c>=.71 and p>.53 and rms<.25)
                       and abs(dx)<53):return reject('outside_inbound')
    beyond=False
    if sc.get('_expanded'):
        _,_,on=_sample(dict(sc,_road=sc['pavement'].astype('f')),mid+np.outer(np.linspace(-.48,.48,15)*l,t)[:,None,:])
        beyond=bool(on.mean()<.88)
        if beyond and (not direct or far is None or gap>3.2 or not .29<=share<=.62 or
                       c<.8 or p<.24 or abs(dx)>15 or t@right<.91):
            return reject('outside_road_envelope')
    face=_crossing(items,mid,t,n,l)
    if clipped and not face:return reject("crossing_unresolved")
    if face:
        gaps=[float(-face['b']+a*l*face['m']/2-w/2) for a in (-1,1)]
        if min(gaps)<.65 or max(gaps)>16 or abs(face['m'])>.27:return reject('crossing_conflict')
    else:
        gaps=None
        if any(e['family'].startswith('crosswalk') and e.get('status')!='contradicted'
               for e in items):return reject('crossing_unresolved')
        if _pair(sc,mid,t,n,l):return reject('parallel_stripe')
    ctl=control['kind'] in ('stop','signal')
    if gap>min(12.,.42*l+1.):return reject('remote_curb')
    # A high contrast core can lose one flank at a divider. Preserve
    # that disagreement explicitly rather than claiming continuous flanks.
    interrupted=c>=.71 and p>.53 and direct and gap<3.5 and rms<.25 and 1.3<w<2.45
    faded=(arm.get('control')=='signal_context' and l>=22 and gap<=3.5 and
           c>=.63 and p>.19 and 1.45<w<2.35 and rms<.26 and len(joins)>0)
    if not .97<=w<=2.78 or (c<.72 and not faded and not interrupted) or rms>.29:return reject('shape')
    strong=(p>.235 and c>.81 and rms<.26 and 1.25<=w<=2.65)
    legend=paint_stop_legend.examine(sc,mid,t,n,float(l))
    divider=_divider(items,mid,t,n,l)
    full_one_way=one and far is not None and gap<=3 and 0<=width-l-gap<=3 and share>.78
    context=bool(ctl or face or divider or legend['support'] or (strong and full_one_way))
    if not (strong or interrupted or faded or (context and c>.77 and p>.165)):return reject('weak_ridge')
    if ((not single and share<.28) or gap>6 or t@right<.83) and not (context or len(joins)>=1):
        return reject('weak_context')
    if not context and not faded and (gap>3.5 or not .28<share<.72 or l<11) and not joins:
        return reject('unexplained_ends')
    if not context and not one and far is None and dx+l/2*(t@right)<-max(9.,.24*width):
        return reject('short_of_lanes')
    # No inferred stop from a control or legend. They only rank stripes
    # already measured on native samples. Retain the evidence separately.
    priority=(c+.36*min(p,.7)-rms-.04*abs(w-2)+.07*ctl+.10*bool(legend['support'])
              +.07*bool(divider)+.06*bool(joins)+.10*bool(face)-.012*gap+.003*min(l,48.))
    if gaps:priority-=.014*min(abs(np.mean(gaps)-4.5),7.)
    fit=dict(offset_search=offset,mask_conflict=beyond,flared_width=bool(flared),coverage=round(float(c),4),contrast=round(float(p),4),fit_rms_ft=round(float(rms),4),
             crossing_clip_ft=round(float(clipped),3),station_ft=round(float(station),3),curb_gap_ft=round(float(gap),3),
             road_share=None if single else round(float(share),4),
             width_basis='unresolved' if single else ('curb_rays' if far is not None else 'approach'),
             control_basis=control['basis'],face_gaps_ft=gaps,legend=legend,divider=divider,
             longitudinal_contacts=joins,skew_deg=round(float(np.degrees(np.arctan2(t@up,t@right))),3),
             ranking_score=round(float(priority),5),release_authorized=False)
    return priority,bounds,l,w,fit


def recover(scene,entities):
    """Propose at most one stripe per previously unserved approach."""
    if scene.get('mapped_curb') is None or scene['mapped_curb'].is_empty:return [],[]
    if 'pavement' not in scene or 'valid' not in scene:return [],[]
    sc=_signal(scene)
    existing={e['arm'] for e in entities if e['family']=='limit_line'}
    obstacles=[(e,shape(e['geometry'])) for e in entities]
    results=[];logs=[];pending=[]
    for a in sorted(sc['arms'],key=lambda a:a['id']):
        key=a['id']
        if key in existing:continue
        log=dict(arm=key,outcome='no_ridge',release_authorized=False)
        logs.append(log)
        net=_network(a)
        if (_control(a)['basis']=='conflict' or a.get('control') in ('mixed','yield')
            or net.get('inbound') is False or net.get('control_in') in ('yield','uncontrolled')
            or net.get('highway') in ('footway','service','path','cycleway') or a.get('advanced_stop_line')):
            log.update(outcome='operation_conflict')
            continue
        theta=np.radians(a['outbound_deg'])
        right=np.array([np.cos(theta),-np.sin(theta)])
        up=np.array([-right[1],right[0]])
        items=[e for e in entities if e['arm']==key]
        reasons=Counter();rows=[]
        for seed in _seeds(sc,right,up):
            for ridge in _ridges(sc,*seed):
                item=_rank(sc,a,right,up,ridge,items,obstacles,reasons)
                if item:rows.append(item)
        if not rows:
            trial=_extra_mask(sc,a)
            for seed in _edge_seeds(trial,right,up):
                for ridge in _ridges(trial,*seed):
                    item=_rank(trial,a,right,up,ridge,items,obstacles,reasons)
                    if item:
                        item[-1]['proposal']='edge_gradient'
                        rows.append(item)
        log.update(rejected=dict(reasons))
        if not rows:continue
        rows.sort(key=lambda r:-r[0])
        score,poly,l,w,fit=rows[0]
        if any(score-s<.14 and poly.disjoint(g) for s,g,*_ in rows[1:]):
            log.update(outcome='competing_returns')
            continue
        fit.setdefault('proposal','ridge_vote')
        e=dict(arm=key,family='limit_line',pattern='independent_transverse',group=key+'/inbound',
               geometry=mapping(poly),width_ft=round(float(w),3),length_ft=round(float(l),3),
               confidence=round(.63*fit['coverage'],3),color='unknown',status='unresolved',
               flags=['independent_stop','ambiguous_class'],independent_stop=fit,release_authorized=False)
        identify(sc,[e])
        pending.append((score,poly,e,log))
    for score,g,e,log in sorted(pending,key=lambda r:-r[0]):
        if any(log is not other and abs(score-s)<.13 and g.intersects(poly) for s,poly,_,other in pending):
            log.update(outcome='ambiguous_approach')
        elif any(g.intersects(shape(q['geometry'])) for q in results):
            log.update(outcome='duplicate')
        else:
            results.append(e)
            log.update(outcome='measured',id=e['id'])
    return results,logs
