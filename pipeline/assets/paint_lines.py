"""Candidate longitudinal paint in rectified approach strips, EPSG:2229 feet.

Station is positive OUT from the junction. Offsets are positive to the
right looking out. Pattern tests are image screening heuristics, not a
standard, an assignment of color/direction or approval of a movement.
Each returned geometry covers one visible stroke. Interpolated guides for
spacing calculations and missing dash intervals are never output as paint.
"""
from itertools import combinations
from math import cos, radians, sin

import numpy as np
from scipy import ndimage as ndi
import shapely as sh


def _round(value):
    return round(float(value), 3)


def _strip(scene, arm, crossings):
    """Disjoint bearing sectors prevent opposite approaches claiming a stroke."""
    d=float(scene['step'])
    h,w=scene['intensity'].shape
    mid=(np.array([h,w])-1)/2
    angle=radians(arm['outbound_deg'])
    along=np.array([sin(angle),cos(angle)])
    right=np.array([cos(angle),-sin(angle)])
    info=scene.get('roads',{}).get('arms',{}).get(arm['id'],{})
    width=info.get('width_ft')
    span=max(info.get('left_ft') or 0,info.get('right_ft') or 0,float(width or 0)/2)
    half=int(np.ceil((span+3 if span else 52)/d))
    t=np.arange(-half,half+1)*d
    s=np.arange(int(np.linalg.norm(mid))+1)*d
    east=s[:,None]*along[0]+t*right[0]
    north=s[:,None]*along[1]+t*right[1]
    grid=[mid[0]-north/d,mid[1]+east/d]
    def sample(key,order):
        return ndi.map_coordinates(scene[key],grid,order=order,mode='constant',cval=0)
    signal=sample('intensity',1)
    usable=sample('valid',0).astype(bool)&sample('pavement',0).astype(bool)&np.isfinite(signal)
    usable &= s[:,None]>=10
    for a in scene['arms']:
        if a['id']==arm['id']:
            continue
        delta=radians(a['outbound_deg']-arm['outbound_deg'])
        usable &= s[:,None] > s[:,None]*cos(delta)+t*sin(delta)+1.e-6
    x,y=scene['center']
    for feature in crossings:
        geom=sh.geometry.shape(feature['geometry'])
        margin=.6+float(feature.get('width_ft') or 0)/2 if geom.geom_type=='LineString' else .6
        bx,by,ex,ey=geom.bounds
        inside=usable & (east>=bx-x-margin)&(east<=ex-x+margin)&(north>=by-y-margin)&(north<=ey-y+margin)
        if inside.any():
            usable[inside]=~sh.contains_xy(geom.buffer(margin),x+east[inside],y+north[inside])
    signal=np.where(usable,signal,0.)
    def world(st):
        return np.round(np.asarray(st)@np.array([along,right])+[x,y],3).tolist()
    return s,t,signal,usable,world


def _ridges(im,usable,d):
    """Measure bright local ridges above BOTH flanks, normalized near data voids."""
    def blur(a,sigma):
        return ndi.gaussian_filter(a.astype(np.float32),sigma)
    sigma=(.55/d,.14/d)
    den=blur(usable,sigma)
    sm=blur(im,sigma)/np.maximum(den,.05)
    radius=max(3,int(round(2.4/d)))
    padded=np.where(den>.75,sm,2.)
    left=ndi.minimum_filter1d(padded,radius,axis=1,origin=(radius-1)//2,mode='constant',cval=2.)
    right=ndi.minimum_filter1d(padded,radius,axis=1,origin=-(radius//2),mode='constant',cval=2.)
    flank=np.maximum(left,right)
    contrast=sm-flank
    peaks=(usable & (den>.7) & (sm>.27) & (contrast>.088) &
           (sm>np.roll(sm,1,axis=1)) & (sm>=np.roll(sm,-1,axis=1)))
    peaks[:,[0,-1]]=False
    rows,cols=np.nonzero(peaks)
    # Quadratic peak refinement, then full width at half local contrast.
    p=sm[rows,cols]
    a=sm[rows,cols-1]
    b=sm[rows,cols+1]
    offsets=.5*(b-a)/np.maximum(2*p-a-b,1.e-6)
    half=p-.5*contrast[rows,cols]
    widths=np.ones(len(rows))
    for sign in (-1,1):
        active=np.ones(len(rows),bool)
        for k in range(1,radius+1):
            j=cols+sign*k
            active &= (j>=0)&(j<sm.shape[1])&(sm[rows,np.clip(j,0,sm.shape[1]-1)]>=half)
            widths+=active
    keep=widths*d<=2.45
    return (rows[keep],(cols+offsets)[keep],widths[keep]*d,contrast[rows,cols][keep])


def _traces(s,t,im,usable,d):
    """Link local maxima with a bounded gap only on observed pavement."""
    ii,jj,widths,contrasts=_ridges(im,usable,d)
    offsets=t[0]+jj*d
    last=np.searchsorted(ii,np.arange(len(s)+1))
    traces=[]
    active=[]
    for i in range(len(s)):
        active=[r for r in active if (i-ii[r[-1]])*d<=1.6+1e-6]
        options=[]
        for track,r in enumerate(active):
            k=r[-1]
            lo=r[-min(12,len(r))]
            slope=np.clip((offsets[k]-offsets[lo])/max(d,s[ii[k]]-s[ii[lo]]),-.32,.32)
            dt=s[i]-s[ii[k]]
            for m in range(last[i],last[i+1]):
                error=abs(offsets[m]-offsets[k]-slope*dt)
                if error>.42+.12*dt:
                    continue
                if i>ii[k]+1:
                    col=int(round((jj[k]+jj[m])/2))
                    if not usable[ii[k]+1:i,col].all():
                        continue
                options.append((error+.08*dt,track,m))
        used=set()
        for _,track,m in sorted(options):
            if m not in used and ii[active[track][-1]]<i:
                active[track].append(m)
                used.add(m)
        for m in range(last[i],last[i+1]):
            if m not in used:
                active.append([m])
                traces.append(active[-1])
    result=[]
    for index in traces:
        length=s[ii[index[-1]]]-s[ii[index[0]]]
        if length<3.2 or len(index)*d<.69*length:
            continue
        stations=s[ii[index]]
        measured=offsets[index]
        # A short median suppresses pixel jitter, keeping real lateral changes.
        filtered=ndi.median_filter(measured,size=5,mode='nearest')
        line=sh.LineString(np.column_stack((stations,filtered))).simplify(.27)
        st=np.array(line.coords)
        if (np.ptp(filtered)>.30*length+.35 or line.length>1.078*length or
                np.median(contrasts[index])<.148):
            continue
        result.append(dict(st=st,width=float(np.median(widths[index])),
                           contrast=float(np.median(contrasts[index])),
                           support=len(index)/(1+length/d)))
    return result


def _guide(strokes):
    st=np.concatenate([r['st'] for r in strokes])
    return dict(st=st,strokes=strokes,pattern='broken' if len(strokes)>1 else 'solid')


def _repeat(traces,im,usable,d,t):
    """Require aligned dashes, observed intervening pavement and similar lengths."""
    used=set()
    for i,trace in enumerate(traces):
        if i in used:
            continue
        st=trace['st']
        length=st[-1,0]-st[0,0]
        chain=[trace]
        if 4<=length<=16:
            for j in range(i+1,len(traces)):
                p=traces[j]['st']
                gap=p[0,0]-st[-1,0]
                if gap>46:
                    break
                if j in used or gap<3.4:
                    continue
                span=p[-1,0]-p[0,0]
                if span>16 or abs(span-length)>max(2.4,.42*length):
                    continue
                if abs(st[-1,1]-p[0,1])>.48+.03*gap:
                    continue
                if abs((st[-1,1]-st[0,1])/(st[-1,0]-st[0,0])-(p[-1,1]-p[0,1])/span)>.105:
                    continue
                if len(chain)>1 and abs(gap-prev_gap)>max(2,.35*prev_gap):
                    continue
                # Never call a hole in coverage a gap in a broken line.
                stations=np.arange(st[-1,0]+d,p[0,0],d)
                lateral=np.interp(stations,[st[-1,0],p[0,0]],[st[-1,1],p[0,1]])
                rows=np.rint(stations/d).astype(int)
                cols=np.rint((lateral-t[0])/d).astype(int)
                if not usable[rows,cols].all():
                    continue
                floor=np.percentile(im[rows[:,None],np.clip(cols[:,None]+np.arange(-5,6),0,len(t)-1)],25,axis=1)
                if np.mean(im[rows,cols]-floor>.14)>.32:
                    continue
                chain.append(traces[j])
                used.add(j)
                st=p
                prev_gap=gap
        if len(chain)>1 or length>=14:
            yield _guide(chain)


def _skew(traces,guides,im,usable,d,t):
    """Rescue orphan dashes aligned to one another but skew to the network bearing.

    The two local headings must agree with the chord across the blank space.
    Reject an apparent jump by a step or diagonal across another marking. Use
    only unclaimed, high-contrast traces. Never draw the intervening chord.
    """
    taken={id(r) for g in guides for r in g['strokes']}
    pool=[]
    for tr in traces:
        st=tr['st'];span,delta=st[-1]-st[0]
        if id(tr) in taken or not 6<=span<14 or tr['support']<.86 or tr['contrast']<.24:
            continue
        slope=delta/span
        if abs(slope)>.29 or np.max(abs(st[:,1]-st[0,1]-slope*(st[:,0]-st[0,0])))>.48:
            continue
        pool.append((tr,span,slope))
    # Form chains only if each endpoint has one plausible continuation.
    edges=[];incoming={};outgoing={}
    for i,(a,l,sa) in enumerate(pool):
        for j in range(i+1,len(pool)):
            b,m,sb=pool[j]
            start,end=a['st'][-1],b['st'][0]
            gap,shift=end-start
            if gap>41:break
            if gap<7 or abs(m-l)>max(2,.3*l) or abs(a['width']-b['width'])>.55:continue
            if abs(shift)<=.48+.03*gap:continue
            bearing=shift/gap
            if max(abs(sa-bearing),abs(sb-bearing))>.059 or abs(sa-sb)>.079:continue
            rr=np.arange(int(round(start[0]/d))+1,int(round(end[0]/d)))
            cc=np.rint((start[1]+(rr*d-start[0])*bearing-t[0])/d).astype(int)
            if not usable[rr,cc].all():continue
            bg=np.percentile(im[rr[:,None],np.clip(cc[:,None]+np.arange(-5,6),0,len(t)-1)],25,axis=1)
            if np.mean(im[rr,cc]-bg>.14)>.25:continue
            edges.append((i,j,gap))
            incoming[j]=incoming.get(j,0)+1
            outgoing[i]=outgoing.get(i,0)+1
    links={i:(j,gap) for i,j,gap in edges if incoming[j]==outgoing[i]==1}
    consumed=set()
    for i in sorted(links):
        if i in consumed:continue
        chain=[pool[i][0]]
        prev_gap=None
        while i in links:
            j,gap=links[i]
            if prev_gap is not None and abs(gap-prev_gap)>.30*prev_gap:break
            chain.append(pool[j][0]);consumed.add(j)
            i=j;prev_gap=gap
        yield dict(_guide(chain),skew=True)


def _residual_strokes(traces,guides,im,usable,d,t):
    """Fit individual short strokes near sustained parallel paint.

    A single isolated run does not establish a dash pattern. Require actual
    coincident support from a neighboring stripe, unobstructed intervening
    pavement and contrast on both sides. Do not let a rescued stroke recruit
    its own neighbors. Pattern, function and color remain unresolved.
    """
    known=[r for g in guides for r in g['strokes']]
    used={id(r) for r in known}
    if not known:return
    for r in traces:
        if id(r) in used:continue
        st=r['st']
        length,shift=st[-1]-st[0]
        if (st[0,0]<55 or not 7<=length<14 or r['support']<.87 or
                r['contrast']<.22 or r['width']>1.85):continue
        slope=shift/length
        if abs(slope)>.2 or np.max(abs(st[:,1]-st[0,1]-slope*(st[:,0]-st[0,0])))>.8:continue
        ii=np.arange(round(st[0,0]/d),round(st[-1,0]/d)+1)
        lateral=np.interp(ii*d,*st.T)
        jj=np.rint((lateral-t[0])/d).astype(int)
        delta=np.arange(-round(4/d),round(4/d)+1)
        cols=jj[:,None]+delta
        if cols.min()<0 or cols.max()>=len(t):continue
        patch=im[ii[:,None],cols]
        clean=usable[ii[:,None],cols].all(axis=1)
        left=patch[:,delta*d<=-2.4].mean(axis=1)
        right=patch[:,delta*d>=2.4].mean(axis=1)
        peak=patch[:,abs(delta*d)<=.45].max(axis=1)
        if np.mean(clean & (peak-np.maximum(left,right)>.18))<.68:continue
        # Look for a separate, measured piece on the same alignment. This
        # cue supplies orientation only, not an extrapolated stripe or gap.
        end_support=False
        for other in traces:
            p=other['st']
            if p[-1,0]-p[0,0]<7 or other['contrast']<.20 or other['width']>2.05:continue
            if abs((p[-1,1]-p[0,1])/(p[-1,0]-p[0,0])-slope)>.15:continue
            for end,tip in [(st[0],p[-1]),(p[0],st[-1])]:
                gap=end[0]-tip[0]
                if 0<gap<=35 and abs(end[1]-tip[1])<=.85+.04*gap:
                    end_support=True
        if not end_support:continue
        neighbors=False
        for other in known:
            p=other['st']
            shared=(ii*d>=p[0,0]) & (ii*d<=p[-1,0])
            if shared.sum()<.60*len(ii):continue
            other_offset=np.interp(ii[shared]*d,*p.T)
            width=other_offset-lateral[shared]
            spacing=abs(np.median(width))
            if spacing<7.5:
                neighbors=False
                break
            if not 8<=spacing<=14 or np.ptp(width)>1:continue
            cuts=np.linspace(lateral[shared],other_offset,round(15/d)+1,axis=1)
            grid=np.rint((cuts-t[0])/d).astype(int)
            if usable[ii[shared,None],grid].all():neighbors=True
        if neighbors:yield dict(_guide([r]),pattern='isolated')


def _overlap(a,b):
    lower=max(a[0,0],b[0,0])
    upper=min(a[-1,0],b[-1,0])
    if upper-lower<8:
        return None
    s=np.linspace(lower,upper,int(upper-lower)+1)
    return s,np.interp(s,*a.T),np.interp(s,*b.T)


def _boundary(guides):
    """Only pair independently resolved stripes with consistent spacing."""
    pairs=[]
    for i,j in combinations(range(len(guides)),2):
        a,b=guides[i]['st'],guides[j]['st']
        overlap=_overlap(a,b)
        if overlap is None:
            continue
        s,x,y=overlap
        delta=np.abs(x-y)
        if (np.ptp(s)>=.65*min(np.ptp(a[:,0]),np.ptp(b[:,0])) and
                .74<=np.median(delta)<=2.15 and np.min(delta)>.52 and np.ptp(delta)<.75):
            pairs.append((-np.ptp(s),i,j))
    used=set()
    for _,i,j in sorted(pairs):
        if i in used or j in used:
            continue
        used.update([i,j])
        a,b=guides[i],guides[j]
        s,x,y=_overlap(a['st'],b['st'])
        pattern='double' if a['pattern']==b['pattern'] else 'combination'
        yield dict(st=np.column_stack((s,(x+y)/2)),parts=[a,b] if x[0]<y[0] else [b,a],
                   spacing=_round(np.median(abs(x-y))),pattern=pattern)
    for i,g in enumerate(guides):
        if i not in used:
            yield dict(st=g['st'],parts=[g],spacing=None,pattern=g['pattern'])


def _hatches(s,t,im,usable,d,guides):
    """Look for repeated, narrow, similarly inclined bars, never a single diagonal."""
    bg=ndi.uniform_filter(im,size=max(3,round(4/d)))
    bright=usable & (im>.48) & (im-bg>.165)
    # Endpoints can touch the painted outline. Separate only the measured
    # outline pixels before looking for repeated disconnected diagonals.
    for g in guides:
        for r in g['strokes']:
            p=r['st']
            idx=(s>=p[0,0])&(s<=p[-1,0])
            centers=np.interp(s[idx],*p.T)
            bright[idx] &= abs(t-centers[:,None])>(r['width']/2+.2)
    labels,_=ndi.label(bright,structure=np.ones((3,3)))
    spans=[]
    for n,box in enumerate(ndi.find_objects(labels),1):
        if min(k.stop-k.start for k in box)*d<1.5:
            continue
        ii,jj=np.nonzero(labels[box]==n)
        pts=np.column_stack((s[box[0]][ii],t[box[1]][jj]))
        center=pts.mean(axis=0)
        _,_,axes=np.linalg.svd(pts-center,full_matrices=False)
        axis=axes[0]*np.sign(axes[0,0])
        if not .35<axis[0]<.92:
            continue
        proj=(pts-center)@axis
        length=np.ptp(proj)
        width=len(pts)*d*d/length
        if (not 4<length<27 or not .28<width<2.7 or length<3*width or
                np.std((pts-center)@axes[1])>.85):
            continue
        st=np.array([center+axis*proj.min(),center+axis*proj.max()])
        spans.append((center,axis,st,width))
    used=set()
    for i,(c,a,p,width) in enumerate(spans):
        if i in used:
            continue
        seq=[i]
        for j,(q,b,r,w) in enumerate(spans[i+1:],i+1):
            gap=q[0]-spans[seq[-1]][0][0]
            if (j not in used and 3<=gap<=32 and a@b>.985 and abs(q[1]-c[1])<3.5 and
                    abs(w-width)<1 and abs(np.ptp(r[:,1])-np.ptp(p[:,1]))<3.5):
                seq.append(j)
        if len(seq)>=3:
            used.update(seq)
            yield [spans[j][2:] for j in seq]


def _configuration(boundaries,hatches,control,t,usable,d):
    """Compare adjacent guides over a shared length. No lane count from curb width alone."""
    flags=['direction_and_turn_permissions_unverified','color_unresolved']
    if control in (None,'unknown','mixed'):
        flags.append('movement_control_unresolved')
    ops=dict(control=control,lane_bands=[],pockets=[],tapers=[],channelization=hatches,
             flags=flags,lane_count=None)
    for a,b in combinations(boundaries,2):
        overlap=_overlap(a['st'],b['st'])
        if overlap is None:
            continue
        s,left,right=overlap
        if np.median(left)>np.median(right):
            left,right=right,left
            a,b=b,a
        width=right-left
        if np.ptp(s)<15 or np.min(width)<0 or np.min(width)>15:
            continue
        # Do not form a band across a third boundary or a stretch of hatching.
        # A median, island or invalid strip interrupts a candidate lane even
        # when the two stripe guides happen to be a lane width apart.
        cols=np.rint((left[:,None]+width[:,None]*np.linspace(0,1,17)-t[0])/d).astype(int)
        rows=np.rint(s/d).astype(int)
        blocked=~usable[rows[:,None],cols].all(axis=1)
        for other in boundaries:
            if other is a or other is b:
                continue
            line=other['st']
            q=np.interp(s,*line.T,left=np.nan,right=np.nan)
            blocked |= (q>left+.5)&(q<right-.5)
        for hatch in hatches:
            q=hatch['offset_ft']
            lo,hi=hatch['station_ft']
            blocked |= (s>=lo)&(s<=hi)&(q>left)&(q<right)
        near,far=np.median(width[:6]),np.median(width[-6:])
        groups=[a['group'],b['group']]
        extent=[_round(s[0]),_round(s[-1])]
        lane=(width>=7.5)&(width<=15)&~blocked
        runs=[k[0] for k in ndi.find_objects(ndi.label(lane)[0]) if s[k[0].stop-1]-s[k[0].start]>=14]
        for seg in runs:
            ops['lane_bands'].append(dict(groups=groups,station_ft=[_round(s[seg.start]),_round(s[seg.stop-1])],
                width_ft=_round(np.median(width[seg])),offset_ft=_round(np.median((left+right)[seg]/2))))
        if np.any(blocked) or abs(near-far)<3 or np.ptp(s)<20:
            continue
        # Require a sustained *relative* width change. Parallel curves are not tapers.
        if abs(np.corrcoef(s,width)[0,1])<.69:
            continue
        taper=dict(groups=groups,station_ft=extent,near_ft=_round(near),far_ft=_round(far),
                   change='narrows_outward' if near>far else 'widens_outward')
        ops['tapers'].append(taper)
        if runs and 7.5<=near<=15 and far<=4.5 and near-far>=4 and s[0]<95:
            ops['pockets'].append(dict(**taper,status='possible_pocket',movement=None,
                check='Resolve inbound direction, arrow, control and storage limits before assigning a turn.'))
    # Sample simultaneously bounded bands. Multiple fragments of the same
    # interrupted band must not be added together into a lane count.
    ops['sections']=[]
    for station in range(20,int(usable.shape[0]*d),10):
        at=[band for band in ops['lane_bands'] if band['station_ft'][0]<=station<=band['station_ft'][1]]
        if at:
            ops['sections'].append(dict(station_ft=station,bounded_bands=len(at),
                groups=[band['groups'] for band in sorted(at,key=lambda b:b['offset_ft'])]))
    if not ops['lane_bands']:
        flags.append('no_supported_lane_band')
    return ops


def detect(scene,crossings):
    """Return measured stroke candidates and per-arm operational hypotheses."""
    entities=[]
    operations={}
    d=float(scene['step'])
    for arm in sorted(scene['arms'],key=lambda a:a['id']):
        key=arm['id']
        s,t,im,usable,world=_strip(scene,arm,crossings)
        traces=_traces(s,t,im,usable,d)
        guides=list(_repeat(traces,im,usable,d,t))
        guides+=list(_skew(traces,guides,im,usable,d,t))
        boundaries=list(_boundary(guides))
        # Keep these separate from paired and repeated markings. An isolated
        # stroke cannot establish a patterned separator or authorize a lane.
        for g in _residual_strokes(traces,guides,im,usable,d,t):
            boundaries.append(dict(st=g['st'],parts=[g],spacing=None,pattern='isolated'))
        hatchsets=[]
        def stroke(family,group,st,width,score,**kwargs):
            coords=world(st)
            entities.append(dict(family=family,arm=key,group=group,geometry=dict(type='LineString',coordinates=coords),
                width_ft=_round(width),width_basis='apparent_raster_width',length_ft=_round(sh.LineString(coords).length),
                confidence=_round(score),**kwargs))
        for i,b in enumerate(boundaries):
            b['group']=f'{key}:line:{i+1}'
        for i,bars in enumerate(_hatches(s,t,im,usable,d,guides)):
            group=f'{key}:hatch:{i+1}'
            xy=np.concatenate([st for st,_ in bars])
            hatchsets.append(dict(group=group,strokes=len(bars),offset_ft=_round(np.mean(xy[:,1])),
                station_ft=[_round(min(xy[:,0])),_round(max(xy[:,0]))]))
            for st,width in bars:
                stroke('channelization',group,st,width,.58,pattern='hatching',role='channelization_candidate')
        control=arm.get('control','unknown')
        ops=_configuration(boundaries,hatchsets,control,t,usable,d)
        has_limit=any(e.get('arm')==key and e.get('family')=='limit_line' for e in crossings)
        if not has_limit and control in ('stop','signal_context'):
            ops['flags'].append('controlled_movement_limit_line_search_open')
        if has_limit and control in (None,'yield','mixed','unknown'):
            ops['flags'].append('limit_line_control_requires_reconciliation')
        operations[key]=ops
        for b in boundaries:
            group=b['group']
            role='divider_candidate' if len(b['parts'])==2 else 'undetermined'
            if role=='undetermined' and any(group in lane['groups'] for lane in ops['lane_bands']):
                role='lane_boundary_candidate'
            for component,g in enumerate(b['parts']):
                strokes=g['strokes']
                for ix,r in enumerate(strokes):
                    flags=['sensor_width_only']
                    if g['pattern']=='isolated':
                        flags.extend(['isolated_stroke','pattern_unresolved'])
                    if g.get('skew'):flags.append('oblique_dash_chain')
                    if g['pattern']=='broken' and len(strokes)==2:
                        flags.append('single_gap_only')
                    if r['support']<.85:
                        flags.append('interrupted_support')
                    following=strokes[ix+1]['st'] if ix+1<len(strokes) else None
                    gap=np.linalg.norm(following[0]-r['st'][-1]) if following is not None else None
                    score=.27+.21*r['support']+.23*min(r['contrast']/.42,1)+.14*min(np.ptp(r['st'][:,0])/38,1)
                    if g['pattern']=='isolated':score=min(.58,score)
                    stroke('longitudinal',group,r['st'],r['width'],score,pattern=b['pattern'],role=role,
                        component=component,component_pattern=g['pattern'],spacing_ft=b['spacing'],
                        support=_round(r['support']),contrast=_round(r['contrast']),flags=flags,
                        station_ft=[_round(r['st'][0,0]),_round(r['st'][-1,0])],
                        offset_ft=_round(np.median(r['st'][:,1])),stroke_index=ix,
                        gap_to_next_ft=_round(gap) if gap is not None else None)
    return entities,operations
