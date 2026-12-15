"""Crosswalk completion by measured spacing and termination, in US survey feet.

The row sets a search window, never the paint extent. A curb is a limit on
the search, not an endpoint target. A contrary or interrupted observation
keeps the slot open. Each returned polygon has its own two-sided profile.
"""
from collections import defaultdict,Counter
import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape
from scipy.ndimage import gaussian_filter
from paint_crossings import _interval,_runs
from paint_bar_recovery import _mask
from paint_transverse_evidence import axis
from placement import digest


def model(group,center):
    """Estimate a skewed band robustly, allowing skipped interior bars."""
    if len(group)<3:return
    dims=[axis(e) for e in group]
    if any(x is None for x in dims):return
    pts=np.array([x[0] for x in dims])-center
    vec=pts[:,1]-pts[:,0]
    sizes=np.linalg.norm(vec,axis=1)
    axes=vec/sizes[:,None]
    axes[(axes@axes[0])<0]*=-1
    u=np.median(axes,axis=0);u=u/np.linalg.norm(u)
    if np.min(axes@u)<.94:return
    v=np.array([u[1],-u[0]])
    mid=pts.mean(axis=1)
    order=np.argsort(mid@v)
    q=(mid@v)[order];s=(mid@u)[order]
    gaps=np.diff(q)
    if min(gaps)<2.75:return
    direct=gaps[(gaps>=3.2)&(gaps<=7.8)]
    if len(direct)<2:return
    pitch=np.median(direct)
    good=gaps[abs(gaps-pitch)<min(.23*pitch,1.1)]
    if len(good)<max(2,.46*len(gaps)):return
    pitch=np.median(good)
    width=float(np.median([r['width_ft'] for r in group]))
    length=np.median(sizes)
    if not 1.15<width<.79*pitch or not 5.5<length<24:return
    i,j=np.triu_indices(len(q),1)
    slope=np.median((s[j]-s[i])/(q[j]-q[i]))
    b=np.median(s-slope*q)
    if abs(slope)>1.25 or np.median(abs(s-slope*q-b))>1.2:return
    return dict(u=u,v=v,q=q,s=s,m=slope,b=b,pitch=float(pitch),width=width,
                length=float(length),samples=len(good),ids=[group[i]['id'] for i in order])


def _place(center,r,q,t=0):
    return center+q*r['v']+(r['b']+r['m']*q+t)*r['u']


def _curb(r,center,edge,sign,curb):
    """First mapped curb in the direction of the crossing on three parallel rays."""
    scale=np.hypot(1,r['m'])
    reaches=[]
    for h in [0,-.32,.32]:
        x=_place(center,r,edge,h*r['length'])
        y=_place(center,r,edge+sign*95,h*r['length'])
        hit=sh.LineString([x,y]).intersection(curb)
        reaches.append(None if hit.is_empty else sh.Point(x).distance(hit)/scale)
    return reaches


def opportunities(center,r,curb):
    """Pair interior gaps with neighbors. Preserve a terminal side on each row."""
    pitch=r['pitch'];q=r['q'];w=r['width'];scale=np.hypot(1,r['m'])
    slots=[];ends=[]
    for i,gap in enumerate(np.diff(q)):
        count=round(gap/pitch)
        if not 2<=count<=7 or abs(gap/count-pitch)>.165*pitch:continue
        for j in range(1,count):
            slots.append((q[i]+j*gap/count,dict(location='interior',sequence=j,
                span=count-1,anchors=r['ids'][i:i+2])))
    for sign,i in [(-1,0),(1,-1)]:
        edge=q[i];reaches=_curb(r,center,edge,sign,curb)
        reach=reaches[0]
        d=dict(side=sign,anchor=r['ids'][i],
               curb_offsets_ft=[None if a is None else round(float((a-w/2)*scale),2) for a in reaches],
               prior_gap_ft=None if reach is None else round(float((reach-w/2)*scale),2))
        ends.append(d)
        # Do not traverse a raised island or a corner curb. On a missing
        # center ray still inspect the immediate neighbor, never infer a curb.
        ceiling=(reach-w*.25) if reach is not None else pitch*1.1
        for j in range(1,1+min(16,int(ceiling/pitch))):
            slots.append((edge+sign*j*pitch,dict(location='terminal',side=sign,
                sequence=j,anchors=[r['ids'][i]],curb_distance_ft=d['prior_gap_ft'])))
    return slots,ends


def _sample(scene,r,q):
    # Search a fraction of the measured period. Sub-grid samples aid edge
    # interpolation but do not count as independent native pixels.
    d=scene['step'];h=d/2;pitch=r['pitch'];length=r['length']
    offsets=np.arange(-int(.84*pitch/h),int(.84*pitch/h)+1)*h
    t=np.arange(-int(.68*length/d),int(.68*length/d)+1)*d
    pos=_place(scene['center'],r,(q+offsets)[None,:,None],t[:,None,None])
    grid=((pos-scene['center'])*[1/d,-1/d]+(np.array(scene['valid'].shape[::-1])-1)/2).astype('f')
    def read(buf):return cv2.remap(buf,grid,None,cv2.INTER_LINEAR)
    valid=read(scene['valid'].astype('f'))>.999
    image=read(scene['intensity'])
    if 'raw' in scene:
        # Recover structure lost to saturation in the working image.
        image=np.maximum(image,(read(scene['raw']).astype('f')-26000.)/21000.)
    a=gaussian_filter(image,(.55,1.))
    half=round(pitch/(2*h));core=np.abs(t)<.32*length
    # A stripe should be brighter than both neighboring gaps, not a curb edge.
    options=[]
    for k in np.flatnonzero(abs(offsets)<=min(1.32,.245*pitch)):
        sides=np.maximum(a[:,k-half],a[:,k+half])
        contrast=a[:,k]-sides
        clear=valid[:,k-half:k+half+1].all(axis=1)
        z=np.where(clear[core],contrast[core],0.)
        options.append((np.median(z)-.04*abs(offsets[k]),k,contrast,clear))
    _,k,contrast,clear=max(options,key=lambda x:x[0])
    core_contrast=float(np.median(contrast[core]))
    usable=clear&(a[:,k]>.40)&(contrast>.12)
    diag=dict(valid_fraction=round(float(clear[core].mean()),3),
              center_contrast=round(core_contrast,3),visible_ft=round(float(usable[core].sum()*d),2))
    spans=[v for v in _runs(usable,0) if len(v)*d>=max(4.,length*.46) and min(abs(t[v]))<length*.2]
    if not spans or core_contrast<.15:return diag,None
    seg=max(spans,key=len)
    span=[]
    for j in seg:
        cut=.5*a[j,k]+.25*(a[j,k-half]+a[j,k+half])
        ab=_interval(a[j],k,cut)
        if ab is None:continue
        x,y=ab
        w=(y-x)*h
        if .95<w<min(.81*pitch,3.95):
            span.append([t[j],q+offsets[k]+((x+y)/2-k)*h,w])
    if len(span)<max(9,.73*len(seg)):return diag,None
    z,xx,ww=np.asarray(span).T
    m,b=np.polyfit(z,xx,1);width=np.median(ww)
    if abs(width-r['width'])>1.0 or np.std(ww)>.64 or np.std(xx-b-m*z)>.36:return diag,None
    if abs(m)>.18 or abs(b-q)>.245*pitch:return diag,None
    lo=max(t[seg[0]]-.5*d,-.56*length);hi=min(t[seg[-1]]+.5*d,.56*length)
    if hi-lo<max(4.3,.5*length) or abs(lo+hi)>.51*length:return diag,None
    poly=sh.Polygon([_place(scene['center'],r,b+m*y+dx,y) for y,dx in
                [(lo,-width/2),(lo,width/2),(hi,width/2),(hi,-width/2)]])
    scl=np.hypot(m,1+r['m']*m)
    if not poly.is_valid or poly.area<=0:return diag,None
    return diag,dict(poly=poly,q=b,width_ft=round(float(width/scl),3),length_ft=round(float((hi-lo)*scl),3),
                     fraction=round(float(min(1,(hi-lo)/length)),3))


def _trim(pts,edges):
    diff=pts[[3,2]]-pts[:2]
    length=np.linalg.norm(diff[0])
    for total in np.arange(.2,min(2.5,.26*length),.2):
        for start in np.arange(0,total+.05,.2):
            first=pts[:2]+diff*start/length
            last=pts[[3,2]]-diff*(total-start)/length
            candidate=sh.Polygon(np.vstack((first,last[::-1])))
            if all(candidate.distance(g)>.04 for g in edges):return candidate


def search(scene,existing,curb):
    """Return measured additions plus a ledger of every inspected missing position."""
    groups=defaultdict(list)
    occupied=[]
    for e in existing:
        if e['family']=='crosswalk_bar':groups[e['arm'],e['group']].append(e)
        occupied.append(shape(e['geometry']))
    idx=sh.STRtree(occupied)
    found=[];log=[];used=[]
    for (arm,group),row in sorted(groups.items()):
        r=model(row,scene['center'])
        rec=dict(arm=arm,group=group,input_bars=len(row),slots=[],ends=[],release_authorized=False)
        log.append(rec)
        if r is None:
            rec['status']='unresolved_pattern'
            continue
        slots,ends=opportunities(scene['center'],r,curb)
        rec.update(status='measured_pattern',pitch_ft=round(r['pitch'],3),samples=r['samples'],
                   width_ft=round(r['width'],3),length_ft=round(r['length'],3),ends=ends)
        scale=np.hypot(1.,r['m'])
        for end in ends:end['remaining_gap_ft']=end['prior_gap_ft']
        ok=[]
        for q,p in slots:
            x=_place(scene['center'],r,q)
            p['center_ft']=x.tolist()
            rec['slots'].append(p)
            # Reject spans through raised medians, through the side of a curb
            # return and through a local road hole, even when pitch is perfect.
            near=r['q'][np.argmin(abs(r['q']-q))]
            ray=sh.LineString([_place(scene['center'],r,near),x])
            if not curb.is_empty and ray.intersects(curb):
                p['status']='curb_interrupts'
                continue
            diag,cand=_sample(scene,r,q)
            p.update(diag)
            w,ln=r['width']/2,r['length']/2
            proposal=sh.Polygon([_place(scene['center'],r,q+z,t) for t,z in
                                 [(-ln,-w),(-ln,w),(ln,w),(ln,-w)]])
            if cand is None:
                p['status']='obscured' if diag['valid_fraction']<.8 else 'insufficient_contrast_or_shape'
                if (p['location']=='interior' and p['span']==1 and len(row)>=5 and
                    (p['status']=='obscured' or diag['visible_ft']>=1.6) and
                    not idx.query(proposal,predicate='intersects').size and proposal.disjoint(curb) and
                    (sh.Point(x).within(shape(scene['roads']['geometry'])) if scene.get('roads') else True)):
                    p.update(inferred_footprint=sh.geometry.mapping(proposal),release_authorized=False)
                continue
            poly=cand['poly']
            on=_mask(scene,poly)
            if on is not None and on>=.62 and (on<.9 or poly.intersects(curb)) and not curb.is_empty:
                # At a real curb return one corner of a stripe may be clipped.
                # Keep only the road-side rectangle. Never draw into a curb.
                trimmed=_trim(np.array(poly.exterior.coords)[:4],[curb])
                if trimmed is not None and trimmed.area<poly.area:
                    cand['length_ft']=round(cand['length_ft']*trimmed.area/poly.area,3)
                    cand['fraction']=round(cand['length_ft']/r['length'],3)
                    poly=cand['poly']=trimmed
                    on=_mask(scene,poly)
                    p['bounded_by_curb']=True
            if on is None or on<.9 or not poly.disjoint(curb):
                p['status']='outside_or_obstructed'
                continue
            hits=idx.query(poly,predicate='intersects')
            if len(hits) and all(existing[i]['family']=='crosswalk_edge' for i in hits):
                # Trim only the two ends. A border through the body is a conflict.
                pts=np.array(poly.exterior.coords)[:4]
                trimmed=_trim(pts,[occupied[i] for i in hits])
                if trimmed is not None:
                    poly=trimmed
                    cand['poly']=poly
                    cand['length_ft']=round(cand['length_ft']*poly.area/sh.Polygon(pts).area,3)
                    cand['fraction']=round(cand['length_ft']/r['length'],3)
                    p['bounded_by_edge']=True
            if idx.query(poly,predicate='intersects').size:
                p['status']='competing_paint'
                p['conflicts']=sorted(existing[i]['id'] for i in idx.query(poly,predicate='intersects'))
                continue
            if p['location']=='terminal' and (cand['fraction']<(.52 if diag['center_contrast']>.35 else .62) or diag['center_contrast']<.205):
                p['status']='weak_terminal'
                continue
            ok.append((p,cand,on))
        for p,c,on in ok:
            if p['location']=='terminal':
                # Beyond the immediate neighbor require a second physical
                # return and reject a large unconnected run of parking bays.
                chain=sorted(x['sequence'] for x,_,_ in ok if x.get('side')==p['side'])
                j=chain.index(p['sequence'])
                if max(np.diff([0]+chain[:j+1]))>2 or (chain[0]>1 and
                        (len(chain)<2 or chain[1]-chain[0]!=1)):
                    p['status']='unsupported_terminal_sequence'
                    continue
            poly=c['poly']
            if any(poly.intersects(y) for y in used):
                p['status']='competing_paint'
                continue
            used.append(poly)
            geo=sh.geometry.mapping(poly)
            uid=digest([scene['id'],'crosswalk_bar',arm,geo])[:24]
            p.update(status='measured',id=uid)
            if p['location']=='terminal':
                end=next(a for a in ends if a['side']==p['side'])
                if end['prior_gap_ft'] is not None:
                    reach=abs(c['q']-r['q'][0 if p['side']==-1 else -1])
                    end['remaining_gap_ft']=round(float(end['prior_gap_ft']-scale*(reach+(c['width_ft']-r['width'])/2)),2)
            found.append(dict(id=uid,arm=arm,group=group,family='crosswalk_bar',
                geometry=geo,width_ft=c['width_ft'],length_ft=c['length_ft'],color='unknown',
                confidence=round(float(min(.73,.5*c['fraction']+.35*p['center_contrast'])),3),
                pattern=row[0]['pattern'],support_fraction=c['fraction'],status='unresolved',
                observed_contrast=p['center_contrast'],pitch_ft=rec['pitch_ft'],pitch_samples=r['samples'],
                fill=dict(position=p['location'],anchors=p['anchors'],surface_fraction=round(on,3),
                          predicted_center_ft=p['center_ft'],sequence=p['sequence']),
                flags=['measured_pattern_fill','arm_assignment_needs_review'],release_authorized=False))
    return found,log


def identify(scene,entities):
    for e in entities:
        e['id']=digest([scene['id'],e['family'],e['arm'],e['geometry']])[:24]


def totals(runs):
    groups=[g for r in runs.values() for g in r.get('patterns',[])]
    slots=[a for g in groups for a in g.get('slots',[])]
    sides=[e for g in groups for e in g.get('ends',[]) if e.get('prior_gap_ft') is not None]
    changed=[e for e in sides if e['remaining_gap_ft']<e['prior_gap_ft']]
    return dict(groups=len(groups),fitted=sum(g['status']=='measured_pattern' for g in groups),
        tested=len(slots),outcomes=dict(Counter(p['status'] for p in slots)),
        measured=dict(Counter(p['location'] for p in slots if p['status']=='measured')),
        inferred_only=sum('inferred_footprint' in p for p in slots),
        mapped_ends=len(sides),extended_ends=len(changed),
        prior_gap_ft=round(sum(a['prior_gap_ft'] for a in changed),3),
        remaining_gap_ft=round(sum(a['remaining_gap_ft'] for a in changed),3),
        release_authorized=False)


def inference(runs):
    """Store plausible but obscured interior slots separately from the CAD."""
    from placement import TO_LL
    features=[]
    for k,r in sorted(runs.items()):
        for g in r.get('patterns',[]):
            for p in g['slots']:
                if 'inferred_footprint' not in p:continue
                poly=shape(p['inferred_footprint'])
                geom=sh.transform(sh.orient_polygons(poly),TO_LL,interleaved=False)
                props=dict(site=k,arm=g['arm'],group=g['group'],anchors=p['anchors'],
                    basis='interior_spacing_only',status='inferred',family='crosswalk_bar',
                    conflict=p['status'],pitch_ft=g['pitch_ft'],release_authorized=False)
                features.append(dict(type='Feature',geometry=sh.geometry.mapping(geom),
                                     id=digest([k,props,p['center_ft']])[:24],properties=props))
    return dict(type='FeatureCollection',features=features,release_authorized=False)
