"""Joint fit of an existing inbound limit-line detection and its surroundings.

Local axes point from the driver's right curb towards the divider (+x)
and upstream (+y). Units are US survey feet. The 4–5 ft setback, 9 ft
minimum length and 30–70% roadway share are local recognition priors.
They cannot create paint, establish a control type or prove yellow paint.
Use the nearer painted crossing face, including a border where observed.
"""
from collections import defaultdict

import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape

from paint_bar_recovery import _mask
from paint_carriageway import _yellow_samples
from paint_flow import _control, _network
from paint_transverse_evidence import axis
from placement import digest


def _round(x):
    return None if x is None else round(float(x),4)


def _frame(arm,e):
    observation=axis(e)
    if observation is None:return
    ends,_=observation
    angle=np.deg2rad(arm['outbound_deg'])
    right=np.array([np.cos(angle),-np.sin(angle)])
    normal=np.array([-right[1],right[0]])
    vector=ends[1]-ends[0]
    length=np.linalg.norm(vector)
    across=vector/length
    if across@right<0:across=-across
    if across@right<.72 or length<6:return
    mid=ends.mean(axis=0)
    upstream=np.array([-across[1],across[0]])
    width=np.ptp((np.array(e['geometry']['coordinates'][0])-mid)@upstream)
    if not .58<width<3.4:return
    return mid,across,upstream,float(length),float(width),right,normal


def _face(items,mid,x,y,length):
    """Fit the upstream face of one crossing in the stop stripe frame."""
    bars=[];edges=[]
    for e in items:
        a=axis(e)
        if a is None:continue
        points=a[0]-mid
        if e['family']=='crosswalk_edge':
            if np.ptp(points@x)<12:continue
            corners=np.asarray(e['geometry']['coordinates'][0][:-1])-mid
            slope=((points[1]-points[0])@y)/((points[1]-points[0])@x)
            if abs(slope)>.45:continue
            b=np.max(corners@y-slope*(corners@x))
            edges.append((b,slope,min(points@x),max(points@x),e['id']))
        elif e['family']=='crosswalk_bar' and np.ptp(points@y)>np.ptp(points@x):
            tip=points[np.argmax(points@y)]
            bars.append((tip@x,tip@y))
    if len(edges)>=2:
        intercept,slope,left,right,source=max(edges)
        basis='crosswalk_border'
    elif len(bars)>=4:
        q,z=np.asarray(bars).T
        if np.ptp(q)<12:return
        i,j=np.triu_indices(len(q),1)
        wide=abs(q[i]-q[j])>.27*np.ptp(q)
        slope=np.median((z[j]-z[i])[wide]/(q[j]-q[i])[wide])
        intercept=np.median(z-slope*q)
        on=np.abs(z-intercept-slope*q)<1.2
        if on.sum()<max(3,.63*len(q)) or np.ptp(q[on])<10:return
        slope,intercept=np.polyfit(q[on],z[on],1)
        left,right=q.min(),q.max()
        basis='measured_bar_tips';source=None
    else:return
    if not -22<intercept<-.8 or abs(slope)>.45:return
    overlap=min(length/2,right)-max(-length/2,left)
    if overlap<min(6,.4*length):return
    return dict(source=basis,edge_id=source,group=items[0]['group'],m=float(slope),b=float(intercept))


def _crossing(features,mid,x,y,length):
    batches=defaultdict(list)
    for e in features:
        if (e['family'] in ('crosswalk_bar','crosswalk_edge') and e.get('status') not in ('inferred','contradicted')
                and e.get('group') is not None):
            batches[e['group']].append(e)
    candidates=[face for g in batches.values() if (face:=_face(g,mid,x,y,length))]
    return candidates[0] if len(candidates)==1 else None


def _strip(sc,center,x,y,along,z):
    points=center-sc['center']+along[:,None,None]*x+np.outer(z,y)
    pix=(points*[1/sc['step'],-1/sc['step']]+(np.array(sc['valid'].shape[::-1])-1)*.5).astype('f')
    def sample(img):return cv2.remap(img,pix,None,cv2.INTER_LINEAR)
    return sample(sc['_signal']),sample(sc['_usable'])>.999


def _fit(sc,mid,x,y,length,width,face):
    """Compare a measured ridge with a shared slope and nearby parallel offsets."""
    d=sc['step']
    q=np.arange(-length/2+1,length/2-.9,d)
    z=np.linspace(-width/2-1.35,width/2+1.35,33)
    a,v=_strip(sc,mid,x,y,q,z)
    bg=.5*(a[:,:3].mean(axis=1)+a[:,-3:].mean(axis=1))
    core=a[:,14:19].mean(axis=1)
    ridge=a>(.5*(core+bg))[:,None]
    i=16-np.argmax(~ridge[:,16::-1],axis=1)
    j=16+np.argmax(~ridge[:,16:],axis=1)
    span=z[j]-z[i]-(z[1]-z[0])
    usable=(v.all(axis=1)&(core>.41)&(core-bg>.17)&(i<15)&(j>17)&
            (span>.53*width)&(span<1.62*width))
    if usable.sum()<max(8,.56*len(q)) or np.ptp(q[usable])<.55*length:return
    q=q[usable]
    heights=.5*(z[i[usable]]+z[j[usable]])
    tilt,b=np.polyfit(q,heights,1)
    ok=abs(heights-b-tilt*q)<.37
    if ok.sum()<max(7,.68*len(q)):return
    q,heights=q[ok],heights[ok]
    if np.ptp(q)<.54*length:return
    m,b=np.polyfit(q,heights,1)
    proposed=[('prior',0.,0.),('intensity',m,b)]
    if face:
        slope=face['m']
        normal=np.hypot(1.,slope)
        station=np.median(heights-slope*q)
        gap=(station-face['b'])/normal-width/2
        proposed.append(('parallel',slope,station))
        if 3.65<=gap<=5.35:
            near=face['b']+normal*(np.clip(gap,4.,5.)+width/2)
            proposed.append(('parallel_and_offset',slope,near))
    def loss(slope,station):
        difference=np.abs(heights-(station+slope*q))
        return np.sqrt(np.mean(difference**2))
    # Shared direction is a tie breaker within 1/20 of a grid cell. Preserve
    # a clearly skewed direct observation over a better-looking parallel.
    baseline=loss(0.,0.)
    scored=[]
    for label,slope,station in proposed:
        error=loss(slope,station)
        if abs(station)+abs(slope)*length/2>.73 or error>.34 or error>baseline+.05*d:continue
        score=error
        if label=='prior':score-=.04
        if face:
            delta=abs(slope-face['m'])*length/2
            gap=(station-face['b'])/np.hypot(1.,face['m'])-width/2
            score+=.15*min(1.,delta/.40)+.06*min(1.,abs(gap-np.clip(gap,4.,5.))/.18)
        scored.append((score,label,slope,station,error))
    if not scored:return
    _,label,m,b,err=min(scored)
    return dict(method=label,m=float(m),b=float(b),direct_samples=len(q),
                ridge_error_ft=_round(err),prior_ridge_error_ft=_round(loss(0,0)))


def _curb(sc,center,x):
    """Require municipal curb geometry, excluding arbitrary road-mask cuts."""
    curb=sc.get('mapped_curb')
    if curb is None or curb.is_empty:return
    ray=sh.LineString([center,center+95*x])
    hit=ray.intersection(curb)
    if hit.is_empty:return
    return float(sh.Point(center).distance(hit))


def _divider(items,center,x,y,length):
    """Extrapolate two independently measured paired stripes a short distance."""
    groups=defaultdict(dict)
    for e in items:
        if (e['family']!='longitudinal' or e.get('pattern') not in ('double','combination')
                or e.get('component') not in (0,1)):continue
        coords=np.array(e['geometry']['coordinates'])-center
        t=coords@y
        use=(t>=-1)&(t<35)
        if use.sum()<2:continue
        s=t[use];q=coords[use]@x
        if min(s)>8 or np.ptp(s)<4:continue
        slope,intercept=np.polyfit(s,q,1)
        if abs(slope)>.55 or abs(intercept-length/2)>15:continue
        groups[e['group']].setdefault(e['component'],[]).append((min(s),intercept,e['id']))
    choices=[]
    for group,pair in groups.items():
        if len(pair)!=2:continue
        lines=sorted(min(l) for l in pair.values())
        q=sorted(t[1] for t in lines)
        if not .45<q[1]-q[0]<2.6 or q[0]<length/2-1.:continue
        choices.append(dict(group=group,offset_ft=_round(q[0]),line_ids=[t[2] for t in lines],
                            paint_color='unresolved'))
    return choices[0] if len(choices)==1 else None


def _paired_response(sc,arm,c,x,y,length):
    """Seek two longitudinal ridges with a darker trough and outside shoulders.

    The sampled reflectance has finer resolution than the aerial image. Test
    yellow on the combined trace only. A pair alone cannot establish color.
    """
    d=sc['step']
    if d>.52:return
    stations=np.arange(2.8,20.,.8)
    q=np.arange(-9,42)*d
    a,v=_strip(sc,c+x*(length/2),y,x,stations,q)
    maxima=(a[:,1:-1]>.43)&(a[:,1:-1]>a[:,:-2])&(a[:,1:-1]>=a[:,2:])
    pairs=[]
    for i,row in enumerate(maxima):
        js=np.flatnonzero(row)+1
        for j,k in zip(js,js[1:]):
            if j<3 or k+3>=len(q) or not .79<q[k]-q[j]<2.31:continue
            if not v[i,j-3:k+4].all():continue
            low=min(a[i,j],a[i,k])
            if (low-min(a[i,j:k+1])>.105 and low-max(a[i,j-3],a[i,k+3])>.16):
                pairs.append((stations[i],q[j],q[k]))
    if len(pairs)<12:return
    s,left,right=np.array(pairs).T
    best=[]
    for tilt in np.arange(-.40,.405,.04):
        for u in np.unique(np.round((left-tilt*s)/d))*d:
            if u<-.8 or u>9:continue
            on=abs(left-tilt*s-u)<.52
            if len(np.unique(s[on]))<12:continue
            on&=abs((right-left)-np.median((right-left)[on]))<.52
            if len(np.unique(s[on]))<12 or min(s[on])>5 or np.ptp(s[on])<11:continue
            slope,b=np.polyfit(s[on],left[on],1)
            if abs(slope)>.42 or b<-.7 or b>9:continue
            error=np.std(left[on]-b-slope*s[on])
            if error>.30:continue
            width=np.median((right-left)[on])
            best.append((-len(np.unique(s[on])),error,b,slope,width))
    if not best or np.ptp([p[2] for p in best])>1.2:return
    n,err,b,m,w=min(best)
    yellow=[]
    if sc.get('aerial') is not None:
        points=[(c+x*(length/2+b+w/2+m*t)+y*t).tolist() for t in (2.,20.)]
        yellow=list(_yellow_samples(sc,arm,dict(geometry=dict(coordinates=points))))
    return dict(source='paired_ridges',offset_ft=_round(length/2+b),pitch_ft=_round(w),
                samples=int(-n),lateral_error_ft=_round(err),yellow_stations=len(yellow),
                paint_color='yellow_candidate' if len(yellow)>=6 else 'unresolved')


def _reach(sc,center,x,y,length,width,sign,bound):
    """Continue a two-sided, width-consistent ridge only from an observed end."""
    if bound is None or bound<.42:return 0.
    d=sc['step']
    t=(np.arange(-4,min(55,int(np.floor(bound/d+.5))))+.5)*d
    if len(t)<5:return 0.
    z=np.array([-width/2-1.1,-width*.24,0.,width*.24,width/2+1.1])
    a,v=_strip(sc,center,x,y,sign*(length/2+t),z)
    core=a[:,1:4].mean(axis=1)
    shoulder=a[:,[0,-1]]
    valid=v[:,1:4].all(axis=1)&(core>.44)&(core-shoulder.mean(axis=1)>.14)
    strong=valid&(core-shoulder.max(axis=1)>.11)&(a[:,1:4].min(axis=1)>.30)
    if not valid[2:5].all() or np.count_nonzero(strong[:4])<2:return 0.
    breaks=np.flatnonzero(~valid[4:])
    count=int(breaks[0]) if len(breaks) else len(t)-4
    if count<2 or np.mean(strong[4:4+count])<.65:return 0.
    return float(min(count*d,bound))


def _gap(face,m,b,width,span):
    if face is None:return None
    values=[(b-face['b']+(m-face['m'])*q)/np.hypot(1.,face['m'])-width/2 for q in span]
    return [_round(v) for v in values]


def _lane_support(sc,e,station,lo,hi):
    """Lane intervals near the line. Never count the line as its own witness."""
    tracks=(sc.get('flow') or {}).get(e['arm'],{}).get('tracks',[])
    rows=[]
    for track in tracks:
        local=[p for p in track.get('samples',[]) if -1<=p[0]-station<=15 and 7.5<=p[2]<=15]
        if not local:continue
        _,q,w=min(local)
        overlap=max(0.,min(hi,q+w/2)-max(lo,q-w/2))
        if overlap<.20*w:continue
        direction=track.get('direction','unknown')
        if any(d.get('ref')==e['id'] for d in track.get('direction_evidence',[])):
            direction='self_dependent'
        rows.append(dict(id=track['id'],direction=direction,coverage=_round(overlap/w)))
    return rows


def _one(sc,e,arm,items,obstacles):
    result=dict(prior_id=e['id'],arm=e['arm'],release_authorized=False)
    if arm is None:return result,'missing_arm',None
    if e.get('status') in ('inferred','contradicted'):return result,'unsupported_status',None
    mode=_control(arm)
    net=_network(arm)
    result.update(control=mode,lanes_in=net.get('lanes_in'))
    if (mode['basis']=='conflict' or mode['kind']=='yield' or net.get('inbound') is False
            or net.get('control_in') in ('yield','uncontrolled')
            or net.get('highway') in ('service','path','footway','cycleway')):
        return result,'operation_conflict',None
    frame=_frame(arm,e)
    if frame is None:return result,'unsupported_shape',None
    mid,x,y,length,width,right,normal=frame
    face=_crossing(items,mid,x,y,length)
    result.update(crossing=face,prior_gap_ft=_gap(face,0.,0.,width,[-length/2,length/2]),
                  prior_length_ft=_round(length),gap_definition='nearest_painted_faces',
                  prior_parallel_error_deg=_round(abs(np.degrees(np.arctan(face['m'])))) if face else None)
    if not face and mode['kind'] not in ('signal','stop') and mode['agency']!='signal_context':
        return result,'weak_context',None
    road=sc.get('roads',{}).get('arms',{}).get(arm['id'],{})
    station=(mid-sc['center'])@normal
    section=min(road.get('sections',[]),key=lambda t:abs(t['station_ft']-station),default=None)
    if section is None or abs(section['station_ft']-station)>6:section=road
    median=section.get('center_right_ft') or 0.
    offset=(mid-sc['center'])@right
    oneway=net.get('outbound') is False and net.get('inbound') is True
    separators=(sc.get('flow') or {}).get(e['arm'],{}).get('carriageway',{}).get('separators',[])
    medians=[p for s in separators if s['kind']=='municipal_gap' for p in s['samples']
             if abs(p[0]-station)<4]
    divided=bool(medians)
    if divided:median=min(medians,key=lambda p:abs(p[0]-station))[1]
    if not oneway and offset>median-2:return result,'opposing_side',None
    fit=_fit(sc,mid,x,y,length,width,face)
    if fit is None:return result,'insufficient_ridge',None
    m,b=fit['m'],fit['b']
    tangent=(x+y*m)/np.hypot(1.,m)
    across=np.array([-tangent[1],tangent[0]])
    c=mid+y*b
    # Distances from the reconstructed line midpoint. Two corner rays also
    # protect a turning curb where a single central ray would overrun pavement.
    outer=[_curb(sc,c+z*across,-tangent) for z in [0.,-.5*width,.5*width]]
    inside=_curb(sc,c,tangent)
    divider=None if oneway else _divider(items,c,tangent,across,length)
    raw_pair=None if oneway else _paired_response(sc,arm,c,tangent,across,length)
    result['pair_probe']=raw_pair
    if raw_pair and raw_pair['paint_color']=='yellow_candidate':
        if divider and abs(raw_pair['offset_ft']-divider['offset_ft'])>1.2:
            return result,'competing_dividers',None
        if divider is None:divider=raw_pair
    donor=section.get('width_ft')
    span=(outer[0]+inside) if outer[0] is not None and inside is not None else None
    if span is None and donor:span=donor/abs(tangent@right)
    ends=[v for v in outer if v is not None]
    curb=min(ends) if ends else None
    cap=divider['offset_ft'] if divider and not oneway else None
    basis='paired_longitudinal' if cap else None
    if inside is not None and (oneway or inside<length/2+10):
        if cap is None or inside<cap:cap=inside;basis='mapped_inner_curb'
    if divided and cap is not None and offset+cap*(tangent@right)>median+1.:
        cap=None;basis=None
    if not oneway and not divided and not divider and cap and offset+cap*(tangent@right)>median+4:
        cap=None;basis=None
    result.update(oneway=oneway,divided=divided)
    result.update(fit=fit,curb_before_ft=_round(curb-length/2 if curb is not None else None),
                  divider=divider,inside_basis=basis,inside_before_ft=_round(cap-length/2 if cap is not None else None),
                  width_ft=_round(span),prior_share=_round(length/span if span else None),
                  width_basis='mapped_curb_segment' if outer[0] is not None and inside is not None
                  else ('nearby_section' if donor else 'unresolved'))
    if face and min(result['prior_gap_ft'])<.25:return result,'crossing_conflict',None
    advanced=any(other['family']=='limit_line' and other['id']!=e['id'] and
                 sh.geometry.shape(other['geometry']).distance(sh.Point(mid))<25 for other in items)
    advanced=advanced or any(other['family'] in ('bike_box','advanced_stop_line') for other in items)
    if (advanced or e.get('pattern') in ('advanced_stop_line','staggered')
            or arm.get('advanced_stop_line')):
        return result,'staggered_or_advanced',None
    out=_reach(sc,c,tangent,across,length,width,-1,curb-length/2-.06 if curb else None)
    inner=_reach(sc,c,tangent,across,length,width,1,cap-length/2-.08 if cap else None)
    if length+out+inner<9:return result,'short_unresolved',None
    lo=(c-sc['center'])@right-(length/2+out)*(tangent@right)
    hi=(c-sc['center'])@right+(length/2+inner)*(tangent@right)
    if divided and hi>median+1.:return result,'median_conflict',None
    result['lane_overlap']=_lane_support(sc,e,station,lo,hi)
    if any(t['direction']=='outbound' for t in result['lane_overlap']):
        return result,'opposing_lane',None
    share=(length+out+inner)/span if span else None
    result['share_prior']='unknown' if not share else ('typical' if .30<=share<=.70 else 'exception')
    if share and ((share>.75 and not oneway and not divided and divider is None) or share>1.02):
        return result,'unusual_width',None
    if share and share<.30 and not face and not divider and not out:
        return result,'short_partial',None
    if out+inner<.1 and abs(b)+abs(m)*length/2<.06:return result,'unchanged',None
    start,end=-length/2-out,length/2+inner
    points=[c+tangent*q+across*h for q,h in [(start,-width/2),(end,-width/2),(end,width/2),(start,width/2)]]
    proposed=sh.Polygon(points)
    if not proposed.is_valid or (_mask(sc,proposed) or 0.)<.99:
        return result,'invalid_or_unpaved',None
    curbgeom=sc.get('mapped_curb')
    if curbgeom is not None and proposed.intersects(curbgeom):return result,'curb_conflict',None
    if any(proposed.intersects(g) for g in obstacles):return result,'competing_mark',None
    result['station_ft']=_round((np.array(proposed.centroid.coords[0])-sc['center'])@normal)
    result.update(curb_growth_ft=_round(out),inside_growth_ft=_round(inner),new_share=_round(share),
                  curb_after_ft=_round(curb-length/2-out if curb is not None else None),
                  inside_after_ft=_round(cap-length/2-inner if cap is not None else None),
                  parallel_error_deg=_round(np.degrees(abs(np.arctan(m)-np.arctan(face['m'])))) if face else None,
                  new_gap_ft=_gap(face,m,b,width,[start/np.hypot(1.,m),end/np.hypot(1.,m)]),
                  length_ft=_round(end-start))
    if face and min(result['new_gap_ft'])<.25:return result,'crossing_conflict',None
    return result,'revised',proposed


def refine(scene,entities):
    """Return held stop replacements and diagnostics for each existing detection."""
    stops=[(i,e) for i,e in enumerate(entities) if e['family']=='limit_line' and 'stop_fit' not in e]
    if not stops:return {},[]
    by_arm=defaultdict(list)
    for e in entities:by_arm[e['arm']].append(e)
    arms={a['id']:a for a in scene['arms']}
    occupied=[shape(e['geometry']) for e in entities]
    signal=scene['intensity'].astype('f',copy=False)
    if 'raw' in scene:signal=np.maximum(signal,(scene['raw'].astype('f')-26000.)/21000.)
    sc=dict(scene,_signal=signal,_usable=(scene['valid']&scene['pavement']).astype('f'))
    updates={};records=[]
    for i,e in sorted(stops,key=lambda x:x[1]['id']):
        diag,reason,poly=_one(sc,e,arms.get(e['arm']),by_arm[e['arm']],occupied[:i]+occupied[i+1:])
        diag['outcome']=reason
        records.append(diag)
        if poly is None:continue
        occupied[i]=poly
        obs=dict(e)
        for k in ('support','transverse_ridge','screening_score','issues','crossing_gaps_ft','station_ft','track_ids'):
            obs.pop(k,None)
        geometry=sh.geometry.mapping(poly)
        obs.update(geometry=geometry,id=digest([scene['id'],'limit_line',e['arm'],geometry])[:24],
                   length_ft=diag['length_ft'],station_ft=diag['station_ft'],track_ids=[],width_ft=_round(_frame(arms[e['arm']],e)[4]),
                   flags=[*e.get('flags',[]),'stop_context_fit'],status='unresolved',release_authorized=False,
                   stop_fit=dict(diag,prior_geometry=e['geometry']))
        updates[e['id']]=obs
    return updates,records
