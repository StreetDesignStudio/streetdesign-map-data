"""Recover candidate crossing and transverse-stripe footprints from return intensity.

No agency marking records or plan drawings are inputs. Arm bearings define a
search frame only. Every polygon requires local support in the pavement mask.
Distances are US survey feet. Reflectance does not establish color or currency.
"""
import numpy as np
from scipy import ndimage as nd
from scipy.signal import find_peaks


class _Frame:
    """Station s increases out of junction. q is right looking outward."""
    def __init__(self, scene, arm, anchor=None):
        self.arm = arm['id']
        self.center = np.asarray(scene['center'], float)
        b = np.radians(arm['outbound_deg'])
        self.u = np.array([np.sin(b), np.cos(b)])
        self.v = np.array([np.cos(b), -np.sin(b)])
        self.d = float(scene['step'])
        self.local = anchor is not None
        self.minimum = 3 if self.local else 4
        self.mid = self.px(32 if self.local else 75)
        self.q = np.arange(-self.mid, self.mid+1) * self.d
        self.s = np.arange(self.px(70 if self.local else 115)) * self.d
        x = self.s[:,None]*self.u[0]+self.q*self.v[0]
        y = self.s[:,None]*self.u[1]+self.q*self.v[1]
        if self.local:
            # Translate only the sampling origin. The ground coordinates stay fixed.
            shift = np.asarray(anchor)-35*self.u
            self.center = self.center+shift
            x,y = x+shift[0],y+shift[1]
        r,c = (np.array(scene['intensity'].shape)-1)/2
        rc = [r-y/self.d, c+x/self.d]
        I = nd.map_coordinates(scene['intensity'], rc, order=1)
        self.ok = nd.map_coordinates(scene['valid'] & scene['pavement'], rc, order=0)
        self.ok &= np.isfinite(I)
        if self.local:
            self.ok &= abs(self.s[:,None]-35)<=20
        self.A = nd.gaussian_filter(np.where(self.ok, I, 0.), .30/self.d)

    def px(self,ft):
        return max(1,round(ft/self.d))

    def world(self,s,q):
        return (self.center+s*self.u+q*self.v).tolist()


def _bar_score(f):
    a = nd.uniform_filter1d(f.A, f.px(1.2), axis=1)
    m = f.px(2.4)
    left, right = np.roll(a, -m, axis=1), np.roll(a, m, axis=1)
    avg = (left+right)/2
    diff = a - (.5*avg+.5*np.maximum(left,right))
    diff *= np.clip((a-.38)/.24,0,1)
    # Invalid surroundings cannot serve as a dark reference.
    ok = nd.minimum_filter1d(f.ok, 2*m+1, axis=1)
    ok[:,:m] = ok[:,-m:] = False
    return np.where(ok, diff, 0.)


def _seed(f,score):
    a = nd.uniform_filter1d(score,f.px(6),axis=0)
    best = None
    margin = 12 if f.local else 4
    for y in range(f.px(10), f.px(52 if f.local else 90), f.px(.8)):
        xs = find_peaks(a[y], height=.125, distance=f.px(3), prominence=.17)[0]
        for xx in np.split(xs,np.flatnonzero(np.diff(xs)*f.d>14.)+1):
            if len(xx)<f.minimum or f.q[xx[0]]>margin or f.q[xx[-1]]< -margin:
                continue
            gaps = np.diff(xx)*f.d
            pitch = np.median(gaps)
            if not 3.1<=pitch<=8.5:
                continue
            regular = np.abs(gaps-pitch)<.24*pitch
            if regular.sum()<f.minimum-1 or regular.mean()<.60:
                continue
            weight = np.minimum(a[y,xx],.5).sum()*regular.mean()
            if best is None or weight>best[0]:
                best = weight,y,xx
    return best


def _runs(mask, maxgap):
    idx = np.flatnonzero(mask)
    if idx.size:
        yield from np.split(idx, np.flatnonzero(np.diff(idx)>maxgap+1)+1)


def _fit_bed(f, score, seed):
    """Fit a robust skew envelope to measured, spatially repeated ridges."""
    _, y0, xs = seed
    ridges = nd.maximum_filter1d(nd.uniform_filter1d(score, f.px(1.2), axis=0),
                                  2*f.px(.8)+1, axis=1)
    samples=[]
    for x in xs:
        runs = [j for j in _runs(ridges[:,x]>.11, f.px(1.2))
                if min(abs(j-y0))<=f.px(1.6) and 4.5<=(j[-1]-j[0]+1)*f.d<=25]
        if runs:
            rows = max(runs,key=len)
            samples.append([f.q[x],f.s[rows[0]],f.s[rows[-1]]])
    if len(samples)<f.minimum:
        return
    q,lo,hi = np.asarray(samples).T
    i,j = np.triu_indices(len(q),1)
    def gradient(y):
        return np.median((y[j]-y[i])/(q[j]-q[i]))
    slope = np.median([gradient(lo),gradient(hi)])
    if abs(slope)>(.82 if f.local else .55):
        return
    a,b = np.median(lo-slope*q),np.median(hi-slope*q)
    if not 5<=b-a<=23:
        return
    return slope,a,b


def _interval(profile, x, threshold):
    """Linearly interpolated crossings of a threshold on both sides of x."""
    if profile[x]<=threshold:
        return
    a,b=x,x
    while a>0 and profile[a-1]>=threshold:
        a-=1
    while b<len(profile)-1 and profile[b+1]>=threshold:
        b+=1
    if a==0 or b==len(profile)-1:
        return
    return (a-(profile[a]-threshold)/(profile[a]-profile[a-1]),
            b+(profile[b]-threshold)/(profile[b]-profile[b+1]))


def _bars(f):
    score = _bar_score(f)
    seed = _seed(f,score)
    bed = _fit_bed(f,score,seed) if seed else None
    if not bed:
        return [],None
    slope,a,b = bed
    # Re-sample along skew, including beyond the first row of peaks.
    # Missing slots are left blank, even for an otherwise periodic crossing.
    t = f.s[:,None]-slope*f.q
    inside = (t>a+1)&(t<b-1)
    profile = (inside*score).sum(axis=0)/inside.sum(axis=0).clip(min=1)
    peaks = find_peaks(profile,height=.09,distance=f.px(2.8),prominence=.13)[0]
    if len(peaks)<f.minimum:
        return [],None
    pitch = np.median(np.diff(seed[2])*f.d)
    # Estimate pitch and phase by consensus, mitigating pixel quantization
    # over many repeats. Fit across more than one gap when possible.
    xs = f.q[peaks]
    reference = f.q[seed[2]]
    periods = np.arange(.86*pitch,1.14*pitch,.03)
    delta = reference[None,None,:]-reference[None,:,None]
    steps = periods[:,None,None]
    error = abs(delta-np.round(delta/steps)*steps)
    consensus = np.maximum(0.,1.-(error/1.15)**2).sum(axis=2)
    i,j = np.unravel_index(np.argmax(consensus),consensus.shape)
    pitch = periods[i]
    ref = reference[j]
    err = abs((xs-ref+pitch/2)%pitch-pitch/2)
    peaks = peaks[err<min(.28*pitch,1.35)]
    bars = []
    for x in peaks:
        h = f.px(2.4)
        if x-h<0 or x+h>=len(f.q):
            continue
        rows = np.flatnonzero(inside[:,x])
        samples = f.A[rows,x-h:x+h+1]
        section = np.mean(samples,axis=0)
        baseline = .5*(section[0]+section[-1])
        threshold = .5*(baseline+section[h])
        ab = _interval(section,h,threshold)
        if not ab:
            continue
        width = (ab[1]-ab[0])*f.d
        q = f.q[x]+(.5*sum(ab)-h)*f.d
        if not .95<width<3.9 or abs(q-f.q[x])>1.:
            continue
        # Fit the direction independently, using observed cross sections.
        centers=[]
        for s,row in zip(f.s[rows],samples):
            sect = _interval(row,h,threshold)
            if sect and abs(sum(sect)/2-h)*f.d<1.2:
                centers.append((s,q+(sum(sect)-sum(ab))*.5*f.d))
        if len(centers)<.42*len(rows):
            continue
        mid = .5*(a+b)+q*slope
        s,c = np.array(centers).T
        tilt,center = np.polyfit(s-mid,c,1)
        if abs(tilt)>.26:
            continue
        # Bound each stroke by the actual longitudinal contrast run. The
        # group envelope caps spurious extensions into a lane line.
        z = nd.uniform_filter1d(score[:,x],f.px(1.2))
        supported = (z>.078)&(t[:,x]>a-1.6)&(t[:,x]<b+1.6)
        runs = list(_runs(supported,f.px(1.8)))
        if not runs:
            continue
        yy = max(runs,key=len)
        lo,hi = f.s[yy[0]]-f.d/2,f.s[yy[-1]]+f.d/2
        if hi-lo<max(4.4,.52*(b-a)) or len(yy)*f.d<.45*(b-a):
            continue
        bars.append(dict(q=center,mid=mid,lo=lo,hi=hi,tilt=tilt,width=width,
                         contrast=profile[x],coverage=len(yy)*f.d/(hi-lo)))
    if len(bars)<f.minimum:
        return [],None
    # A gap may span an island. Keep coherent rows either side without
    # manufacturing any stripe to span the obstruction.
    q = np.array([bar['q'] for bar in bars])
    parts = np.split(np.arange(len(q)),np.flatnonzero(np.diff(q)>2.5*pitch)+1)
    bars = [bars[k] for part in parts if len(part)>=3 for k in part]
    margin = 12 if f.local else 5
    if len(bars)<f.minimum or bars[0]['q']>margin or bars[-1]['q']< -margin:
        return [],None
    return bars,bed


def _transverse(f):
    # Short ridges, near-normal to the road. At a bar junction only one side
    # of a transverse stripe may see dark pavement.
    a = nd.uniform_filter1d(f.A,f.px(.8),axis=1)
    m = f.px(1.6)
    lo, hi = np.roll(a,-m,axis=0), np.roll(a,m,axis=0)
    diff = a - .5*(lo+hi)
    ok = nd.minimum_filter1d(f.ok,2*m+1,axis=0)
    score = np.where(ok & (a>.50) & (diff>.10),diff,0.)
    p = (nd.maximum_filter1d(score,f.px(1.6),axis=0)==score)&(score>0)
    r,c=np.where(p & (f.s[:,None]>7) & (f.s[:,None]<100))
    if len(r)<f.px(8):
        return []
    h,w = p.shape
    slopes = np.arange(-.48,.481,.02)
    support = np.minimum(score[r,c],.45)*f.d
    votes = np.array([np.bincount((r-sl*(c-f.mid)+w).round().astype(int),
                                weights=support, minlength=h+2*w)[w:h+w] for sl in slopes])
    votes = nd.gaussian_filter1d(votes, .52/f.d, axis=1)*3.2
    si,yi = np.where((votes==nd.maximum_filter(votes,(5,7)))&(votes>1.9))
    results = []
    for i,j in sorted(zip(si,yi),key=lambda ij:-votes[ij]):
        slope,intercept = slopes[i],f.s[j]
        x,y = f.q[c],f.s[r]
        near = abs(y-(intercept+slope*x))<.86
        visible = np.zeros(w,bool)
        visible[c[near]]=True
        for idx in _runs(visible, f.px(3.2)):
            left,right=f.q[idx[0]],f.q[idx[-1]]
            if right-left<8 or len(idx)*f.d<6 or left>1 or right< -18:
                continue
            on = near & (x>=left)&(x<=right)
            if support[on].sum()<1.8:
                continue
            slope,intercept=np.polyfit(x[on],y[on],1,w=support[on])
            if any(abs(ln['s']-intercept + (ln['m']-slope)*(left+right)*.5)<1.5 and
                min(right,ln['b'])>max(left,ln['a']) for ln in results):
                continue
            results.append(dict(s=intercept,m=slope,a=left,b=right,support=support[on].sum(),
                                mean=score[r[on],c[on]].mean(),coverage=len(idx)*f.d/(right-left+f.d)))
    return results


def _line_fit(f,line):
    """Measure two-sided bright ridges. A bar endpoint alone fails this test."""
    a,b,m,s = [line[k] for k in ('a','b','m','s')]
    q = f.q[(f.q>=a)&(f.q<=b)]
    h = f.px(2.)
    z = (s+m*q[None,:])/f.d + np.arange(-h,h+1)[:,None]
    x = np.broadcast_to(q/f.d+f.mid,z.shape)
    values = nd.map_coordinates(f.A,[z,x],order=1)
    dark = np.maximum(values[0],values[-1])
    contrast = values[h]-dark
    valid = nd.map_coordinates(f.ok,[z,x],order=0).all(axis=0)
    good = (contrast>.11)&valid
    if good.mean()<.31 or good.sum()<f.px(4.):
        return
    widths=[]
    shifts=[]
    for row in values[:,good].T:
        interval = _interval(row,h,.5*(row[h]+.5*(row[0]+row[-1])))
        if interval:
            widths.append((interval[1]-interval[0])*f.d)
            shifts.append((sum(interval)/2-h)*f.d)
    if len(widths)<f.px(3.):
        return
    width = np.median(widths)
    if not .5<width<3.1:
        return
    line.update(s=s+np.median(shifts),width=width,dual=good.mean())
    return line


def _stripes(f,bed):
    ridges=[]
    for ln in _transverse(f):
        if ln['coverage']>=.68 and ln['mean']>.155 and _line_fit(f,ln):
            ridges.append(ln)
    # A pair spanning the center of the road can enclose either transverse
    # stripes alone or a field of independently measured longitudinal bars.
    full = [r for r in ridges if r['a']< -4 and r['b']>4 and r['b']-r['a']>=13]
    pairs = []
    for a in full:
        for b in full:
            if not 6.8<b['s']-a['s']<24 or abs(b['m']-a['m'])>.105:
                continue
            if bed:
                m,lo,hi=bed
                if max(abs(a['s']-lo),abs(b['s']-hi))>2.7 or abs(m-a['m'])>.155:
                    continue
            pairs.append((a['support']+b['support'],a,b))
    pair = max(pairs,key=lambda p:p[0])[1:] if pairs else ()
    if pair:
        m,outer = pair[1]['m'],pair[1]['s']
    elif bed:
        m,_,outer = bed
    else:
        # A single unassociated stripe is too ambiguous to call a limit line.
        return (),None
    limits=[]
    for ln in ridges:
        if ln['a']>=-4 or ln['b']>abs(ln['a'])+2 or ln['dual']<.56:
            continue
        if ln['coverage']<.75 or abs(ln['m']-m)>.16:
            continue
        gap = ln['s']-outer+(ln['m']-m)*np.mean([ln['a'],ln['b']])
        if 1.65<gap<14:
            limits.append(ln)
    return pair,max(limits,key=lambda r:r['support']) if limits else None


def _entity(f, family, corners, width, length, evidence, pattern, **extras):
    coords = [f.world(s,q) for s,q in corners]
    coords.append(coords[0])
    # Confidence is a bounded support score, not a calibrated probability.
    score = .3+.35*min(1,evidence['contrast']/.45)+.25*evidence['coverage']
    return dict(family=family, arm=f.arm, group=f'{f.arm}/crossing',
                geometry=dict(type='Polygon',coordinates=[coords]),
                width_ft=round(float(width),3),length_ft=round(float(length),3),
                confidence=round(float(score),3),pattern=pattern,color='unknown',
                observed_contrast=round(float(evidence['contrast']),3),
                support_fraction=round(float(evidence['coverage']),3),**extras)


def _line_entity(f,ln,family,pattern):
    a,b,m,s,w = [ln[k] for k in ('a','b','m','s','width')]
    a,b = a-.5*f.d,b+.5*f.d
    scale = np.hypot(1,m)
    coords = [(s+m*q+sign*w/2,q) for q,sign in [(a,-1),(b,-1),(b,1),(a,1)]]
    evidence = dict(contrast=ln['mean'],coverage=ln['coverage'])
    return _entity(f,family,coords,w/scale,(b-a)*scale,evidence,pattern,
                   two_sided_fraction=round(float(ln['dual']),3))


def _arm(f,faces=None):
    bars,bed = _bars(f)
    edges,limit = (faces,None) if faces else (((),None) if f.local else _stripes(f,bed))
    pattern = ('bars_and_paired_edges' if edges else 'repeated_bars') if bars else 'paired_edges'
    result=[]
    if bars:
        # Pitch is perpendicular to the bar axes. Do not count a skipped
        # position or median break as a single unusually wide repeat.
        gaps = np.diff([bar['q'] for bar in bars])
        regular = gaps[np.abs(gaps-np.median(gaps))<.30*np.median(gaps)]
        if len(regular)<2:
            return []
        pitch = np.median(regular)/np.hypot(1,np.median([r['tilt'] for r in bars]))
        for bar in bars:
            q,mid,lo,hi,m,w = [bar[k] for k in ('q','mid','lo','hi','tilt','width')]
            # Clip the four corners against the measured inner faces of
            # any perimeter. Both sides of each skewed contact are solved
            # independently, without extending a short observed endpoint.
            coords=[]
            for outer,sign in [(False,-1),(False,1),(True,1),(True,-1)]:
                x = q-m*mid+sign*w/2
                s = hi if outer else lo
                if edges:
                    edge = edges[int(outer)]
                    face = edge['s']+(-.5 if outer else .5)*edge['width']
                    crossing = (face+edge['m']*x)/(1-edge['m']*m)
                    s = min(s,crossing) if outer else max(s,crossing)
                coords.append((s,x+m*s))
            spans=[coords[3][0]-coords[0][0],coords[2][0]-coords[1][0]]
            if min(spans)<4:
                continue
            scale = np.hypot(1,m)
            result.append(_entity(f,'crosswalk_bar',coords,w/scale,np.mean(spans)*scale,bar,pattern,
                        pitch_ft=round(float(pitch),3),pitch_samples=len(regular)))
    if faces:return result
    for edge in edges:
        result.append(_line_entity(f,edge,'crosswalk_edge',pattern))
    if limit:
        result.append(_line_entity(f,limit,'limit_line','inbound_transverse'))
    return result


def _edge_retry(scene,arm,items):
    """An edge pair alone cannot rule out interior bars. Keep original edges.

    Re-scan for repeated paint, clipping against *measured* inner faces in
    each rotated frame. A trial alone cannot create a stroke. Every retained
    bar needs a second, spatially coincident fit at another bearing.
    """
    edges=[e for e in items if e['family']=='crosswalk_edge']
    if len(edges)!=2 or any(e['family']=='crosswalk_bar' for e in items):return []
    trials=[]
    for delta in (-3,3,-6,6):
        f=_Frame(scene,dict(arm,outbound_deg=arm['outbound_deg']+delta))
        faces=[]
        for edge,index in zip(edges,(2,0)):
            points=np.array(edge['geometry']['coordinates'][0][index:index+2])-f.center
            q,s=points@f.v,points@f.u
            if abs(q[1]-q[0])<5:break
            m=(s[1]-s[0])/(q[1]-q[0])
            faces.append(dict(s=s[0]-m*q[0],m=m,width=0.,bounds=sorted(q)))
        if len(faces)!=2:continue
        bars=[]
        for bar in _arm(f,faces):
            ctr=np.mean(bar['geometry']['coordinates'][0][:-1],axis=0)-f.center
            q,s=ctr@f.v,ctr@f.u
            lo,hi=[face['s']+face['m']*q for face in faces]
            if any(q<e['bounds'][0]-1. or q>e['bounds'][1]+1. for e in faces):continue
            if abs(s-.5*(lo+hi))>2 or bar['length_ft']<.65*(hi-lo):continue
            bars.append(bar)
        if len(bars)>=5:trials.append((delta,bars))
    candidates=[]
    for delta,bars in trials:
        for other,rows in trials:
            if abs(delta-other)<3 or abs(bars[0]['pitch_ft']-rows[0]['pitch_ft'])>.7:continue
            dist=np.linalg.norm(_bar_centers(bars)[:,None,:]-_bar_centers(rows)[None,:,:],axis=2)
            stable=[bar for bar,row in zip(bars,dist) if min(row)<1.7]
            if len(stable)<5:continue
            candidates.append((len(stable),np.mean([b['confidence'] for b in stable]),delta,stable))
    if not candidates:return []
    _,_,delta,bars=max(candidates,key=lambda x:x[:2])
    for bar in bars:bar.update(search_rotation_deg=delta,flags=['paired_edge_retry'])
    return bars


def detect(scene):
    """Fit visible crossing strokes and separate supported island segments.

    Bearings supply the local axis, not the location, count, width, pitch,
    skew or existence of a crossing. A weak or occluded arm can yield zero
    results, which should be tracked as unresolved rather than absent.
    """

    result=[]
    accepted=[]
    unmatched=[]
    for arm in scene['arms']:
        items=_arm(_Frame(scene,arm))
        retry=_edge_retry(scene,arm,items)
        if retry and _distinct(retry,result):items.extend(retry)
        if items and not _distinct(items,result):
            continue
        result.extend(items)
        if not items:
            unmatched.append(arm)
        elif (center:=_group_center(items)) is not None:
            accepted.append(center)
    # An approach tangent can depart from the bar axis on a skewed or bending street.
    # Use agreement across trial bearings only to propose a repeat group. Never allow
    # the same crossing on an adjacent arm to supply the fallback observation.
    for arm in unmatched:
        fits=[]
        for delta in (-12,-6,6,12):
            trial=dict(arm,outbound_deg=arm['outbound_deg']+delta)
            rows=_arm(_Frame(scene,trial))
            bars=[r for r in rows if r['family']=='crosswalk_bar']
            if len(bars)<5 or not _distinct(bars,result): continue
            center=_group_center(bars)
            if any(np.linalg.norm(center-c)<15 for c in accepted): continue
            fits.append((rows,center,delta,float(np.median([r['confidence'] for r in bars])),
                         float(np.median([r['pitch_ft'] for r in bars]))))
        fits=[f for f in fits if any(other[2]!=f[2] and
              np.linalg.norm(other[1]-f[1])<=7 and abs(other[4]-f[4])<.65 for other in fits)]
        if fits:
            items,center,delta,_,_=max(fits,key=lambda f:f[3])
            accepted.append(center)
            for item in items:
                item.update(search_rotation_deg=delta,flags=['off_axis_fit'])
                result.append(item)
    _complex(scene,result)
    return result


def _group_center(rows):
    polygons=[r['geometry']['coordinates'][0][:-1] for r in rows if r['family']=='crosswalk_bar']
    return np.mean(polygons,axis=(0,1)) if polygons else None


def _delta(a,b):
    return (a-b+180)%360-180


def _bar_centers(items):
    return np.array([np.mean(e['geometry']['coordinates'][0][:-1],axis=0)
                     for e in items if e['family']=='crosswalk_bar'])


def _distinct(rows,existing):
    # Duplicate protection must survive a partial refit of a longer crossing.
    a,b = _bar_centers(rows),_bar_centers(existing)
    if not len(a) or not len(b):
        return True
    distances = np.linalg.norm(a[:,None,:]-b[None,:,:],axis=-1)
    return np.min(distances)>2.5 and np.mean(np.min(distances,axis=1)<5)<.25


def _bisector(scene,a,b,rows):
    """One continuous crossing can intercept two diverging graph arms."""
    bearing = a['outbound_deg']+.5*_delta(b['outbound_deg'],a['outbound_deg'])
    candidates=[]
    for delta in (0,-3,3):
        trial=dict(a,outbound_deg=bearing+delta)
        items=_arm(_Frame(scene,trial))
        bars=[e for e in items if e['family']=='crosswalk_bar']
        if len(bars)<6 or not _distinct(bars,rows):
            continue
        centers=_bar_centers(bars)-scene['center']
        bearings=np.degrees(np.arctan2(centers[:,0],centers[:,1]))
        left=np.abs(_delta(bearings,a['outbound_deg']))
        right=np.abs(_delta(bearings,b['outbound_deg']))
        if min(left.min(),right.min())>10 or max(left.min(),right.min())>12:
            continue
        if min((left<right).sum(),(left>=right).sum())<3:
            continue
        candidates.append((items,_group_center(bars),bars[0]['pitch_ft'],bearing+delta))
    candidates=[t for t in candidates if any(t[3]!=u[3] and np.linalg.norm(t[1]-u[1])<6
                 and abs(t[2]-u[2])<.5 for u in candidates)]
    if not candidates:
        return
    items,_,_,angle=max(candidates,key=lambda t:sum(e['confidence'] for e in t[0]))
    group='/'.join(sorted((a['id'],b['id'])))+'/crossing'
    for e in items:
        center=np.mean(e['geometry']['coordinates'][0][:-1],axis=0)-scene['center']
        az=np.degrees(np.arctan2(*center))
        arm=min((a,b),key=lambda arm:abs(_delta(az,arm['outbound_deg'])))
        e.update(arm=arm['id'],group=group,flags=['split_approach_fit'],
                 search_rotation_deg=round(float(_delta(angle,arm['outbound_deg'])),3))
        rows.append(e)


def _anchors(scene):
    """Propose local orientations from parallel bright components and merged patches."""
    d=scene['step']
    good=scene['valid']&scene['pavement']
    intensity=nd.gaussian_filter(np.where(good,scene['intensity'],0.),.30/d)
    labels,_=nd.label(good&(intensity>.90))
    samples=[]
    origin=(np.asarray(labels.shape)-1)/2
    for n,region in enumerate(nd.find_objects(labels),1):
        if max(r.stop-r.start for r in region)*d<6:
            continue
        y,x=np.where(labels[region]==n)
        points=np.column_stack((x+region[1].start-origin[1],origin[0]-y-region[0].start))*d
        _,axes=np.linalg.eigh(np.cov(points.T))
        width,length=np.ptp(points@axes,axis=0)
        if not (8<length<24 and 1.<width<15 and len(x)*d*d>.32*width*length):
            continue
        center=points.mean(axis=0)
        if 12<np.linalg.norm(center)<135:
            samples.append((center,float(np.degrees(np.arctan2(*axes[:,1]))%180),width))
    used=[]
    for center,angle,width in samples:
        if width<4.2:
            peers=[point for point,theta,w in samples if w<4.2 and np.linalg.norm(point-center)<13
                   and abs((theta-angle+90)%180-90)<10]
            if len(peers)<3:
                continue
            center=np.mean(peers,axis=0)
        elif width<8.:
            continue
        if not any(np.linalg.norm(center-c)<7 for c in used):
            used.append(center)
            yield center,angle


def _channel(scene,anchor,angle,existing):
    """Narrow island crossings need at least three ridges and two trial fits."""
    fits=[]
    for delta in (0,-4,4):
        items=_arm(_Frame(scene,dict(id='local',outbound_deg=angle+delta),anchor))
        if len(items)<3 or not _distinct(items,existing):
            continue
        center=_group_center(items)
        if np.linalg.norm(center-scene['center']-anchor)>13:
            continue
        if np.median([r['length_ft'] for r in items])<7:
            continue
        if np.median([r['observed_contrast'] for r in items])<.17:
            continue
        fits.append((items,center,items[0]['pitch_ft'],angle+delta))
    fits=[t for t in fits if any(t[3]!=u[3] and np.linalg.norm(t[1]-u[1])<4
          and abs(t[2]-u[2])<.5 for u in fits)]
    if fits:
        return max(fits,key=lambda t:sum(r['confidence'] for r in t[0]))


def _complex(scene,rows):
    """Search unresolved branches of complex nodes, without reusing a stripe."""
    arms=scene['arms']
    if len(arms)<5:
        return
    def pending():
        found={e['arm'] for e in rows if e['family']=='crosswalk_bar'}
        return [a for a in arms if a['id'] not in found]
    for i,a in enumerate(arms):
        for b in arms[i+1:]:
            if 15<=abs(_delta(a['outbound_deg'],b['outbound_deg']))<=55 and a in pending() and b in pending():
                _bisector(scene,a,b,rows)
    if not pending():
        return
    proposals=[]
    for anchor,angle in _anchors(scene):
        candidate=_channel(scene,anchor,angle,rows)
        if candidate:
            proposals.append(candidate)
    # Separate carriageways sometimes have narrow crossings either side of a
    # refuge. Associate their centers jointly only when their independently
    # measured axes and pitches agree. Retain the two physical groups.
    combinations=[]
    for i,t in enumerate(proposals):
        items,center,pitch,angle=t
        axis=np.array([np.sin(np.radians(angle)),np.cos(np.radians(angle))])
        for u in proposals[i+1:]:
            offset=u[1]-center
            if not 14<np.linalg.norm(offset)<48 or abs(axis@offset)>5:
                continue
            if abs((angle-u[3]+90)%180-90)>10 or abs(pitch-u[2])>.6:
                continue
            if _distinct(items,u[0]):
                combinations.append([t,u])
    combinations.extend([t] for t in proposals)
    def score(parts):
        return sum(e['confidence'] for t in parts for e in t[0])
    for parts in sorted(combinations,key=score,reverse=True):
        center=np.mean([part[1] for part in parts],axis=0)-scene['center']
        az=np.degrees(np.arctan2(*center))
        arm=min(arms,key=lambda a:abs(_delta(az,a['outbound_deg'])))
        if arm not in pending() or abs(_delta(az,arm['outbound_deg']))>32:
            continue
        if not all(_distinct(t[0],rows) for t in parts):
            continue
        # Repeated parallel strokes can also look like an unbarred pair
        # along the radial axis. Do not classify the same paint twice.
        centers=np.vstack([_bar_centers(t[0]) for t in parts])
        conflict={e['group'] for e in rows if e['arm']==arm['id']
                  and e['family']=='crosswalk_edge'
                  and np.min(np.linalg.norm(centers-np.mean(
                      e['geometry']['coordinates'][0][:-1],axis=0),axis=1))<2.}
        rows[:]=[e for e in rows if e['group'] not in conflict]
        for j,(items,_,_,angle) in enumerate(parts,1):
            for item in items:
                item.update(arm=arm['id'],group=f"{arm['id']}/channel-{j}",
                            search_rotation_deg=round(float((angle-arm['outbound_deg']+90)%180-90),3),
                            flags=['channel_fit','arm_assignment_needs_review'])
                rows.append(item)
