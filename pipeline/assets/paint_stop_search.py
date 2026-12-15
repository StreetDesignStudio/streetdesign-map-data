"""Find missing transverse lines in the local frame of the crossing itself.

The control inventory does not decide whether pixels will be examined.
Units are US survey feet. Never derive a right of way rule from a stop
candidate. Preserve the measured line even before a curb tie is tried.
"""
from collections import defaultdict
import cv2
import numpy as np
import shapely as sh
from scipy.ndimage import uniform_filter1d
from paint_pattern import model,identify
from paint_crossings import _runs
from paint_flow import _control,_network
from paint_transverse_evidence import axis
from paint_stop_context import _curb
import paint_stop_legend


def _basis(sc,arm,marks):
    center=np.array(sc['center'])
    ang=np.radians(arm['outbound_deg'])
    right=np.array([np.cos(ang),-np.sin(ang)])
    edges=[e for e in marks if e['family']=='crosswalk_edge' and axis(e)]
    bars=[e for e in marks if e['family']=='crosswalk_bar' and not e.get('crossing_fit',{}).get('mask_conflict')]
    # Estimate the actual near face independently from the road axis.
    if len(edges)==2:
        u=np.array([-right[1],right[0]])
        edge=max(edges,key=lambda e:np.mean((axis(e)[0]-center)@u))
        a,b=axis(edge)[0]
        x=b-a
        x/=np.linalg.norm(x)
        x*=np.sign(x@right)
        y=np.array([-x[1],x[0]])
        pts=sh.get_coordinates(sh.geometry.shape(edge['geometry']))-center
        z=(pts@y).max()
        if np.ptp(pts@x)<14:return
    elif len(bars)>=4:
        r=model(bars,center)
        if r is None:return
        x=r['v']+r['m']*r['u']
        x=x/np.linalg.norm(x)*np.sign(x@right)
        y=np.array([-x[1],x[0]])
        pts=np.vstack([sh.get_coordinates(sh.geometry.shape(e['geometry'])) for e in bars])-center
        z=np.median([max((axis(e)[0]-center)@y) for e in bars])
    else:return
    if x@right<.52:return
    lo,hi=min(pts@x),max(pts@x)
    if hi-lo<14 or hi-lo>190:return
    return center+y*z+x*lo,x,y,float(hi-lo)


def _profiles(sc,origin,x,y,span):
    # Sample perpendicular to paint, not the mapped centerline. Fit many
    # competing positions before applying any setback preference.
    d=sc['step'];h=d/2
    q=np.arange(-9.,span+6,d)
    t=np.arange(-1.,18.,h)
    ij=origin-sc['center']+x*q[None,:,None]+y*t[:,None,None]
    grid=(ij*[1/d,-1/d]+(np.array(sc['valid'].shape[::-1])-1)/2).astype('f')
    def sample(a):return cv2.remap(a,grid,None,cv2.INTER_LINEAR)
    a=sample(sc['intensity'])
    if 'raw' in sc:a=np.maximum(a,(sample(sc['raw']).astype('f')-26000.)/21000.)
    valid=sample(sc['valid'].astype('uint8')*255)==255
    smooth=uniform_filter1d(a,3,axis=0)
    k=round(2.1/h)
    # Each station must see both pavement shoulders. Pick the best
    # contiguous stripe, ignoring isolated longitudinal strokes.
    center=smooth[k:-k]
    outer=np.maximum(smooth[:-2*k],smooth[2*k:])
    delta=center-outer
    ok=(valid[k:-k]&valid[:-2*k]&valid[2*k:]&(delta>.14)&(center>.45))
    allowed=t[k:-k]
    weight=delta-.014*abs(allowed[:,None]-5.)
    peaks=np.argmax(np.where(ok,weight,-2),axis=0)
    qs=[];zs=[];widths=[];strength=[]
    for i in np.flatnonzero(ok.any(axis=0)):
        j=peaks[i]+k
        levels=a[:,i];cut=.48*levels[j]+.26*(levels[j-k]+levels[j+k])
        left=np.flatnonzero(levels[:j]<cut)
        right=np.flatnonzero(levels[j+1:]<cut)
        if not len(left) or not len(right):continue
        m=left[-1];n=j+1+right[0]
        lo=t[m]+h*(cut-levels[m])/max(levels[m+1]-levels[m],1.e-6)
        hi=t[n]-h*(cut-levels[n])/max(levels[n-1]-levels[n],1.e-6)
        if .68<=hi-lo<=3.2 and lo>=1.3 and hi<16:
            qs.append(q[i]);zs.append((lo+hi)/2);widths.append(hi-lo)
            strength.append(delta[peaks[i],i])
    if len(qs)<18:return
    coords=np.array(qs);z=np.array(zs);w=np.array(widths);power=np.array(strength)
    # Vote for long ridges even when a few native pixels are lost between
    # the two endpoints. The final station fit uses the native profiles.
    out=[]
    for m in (0.,-.055,.055,-.115,.115):
        intercept=z-m*coords
        modes=np.unique(np.rint(intercept/.45).astype(int))
        for mode in modes:
            good=np.flatnonzero(abs(intercept-mode*.45)<.65)
            if len(good)<18:continue
            for seg in np.split(good,np.flatnonzero(np.diff(coords[good])>1.61)+1):
                if len(seg)<18:continue
                slope,b=np.polyfit(coords[seg],z[seg],1)
                if abs(slope)>.18:continue
                seg=seg[abs(z[seg]-slope*coords[seg]-b)<.52]
                if len(seg)<18:continue
                slope,b=np.polyfit(coords[seg],z[seg],1)
                # Tie a nearly parallel ridge to the crosswalk only when
                # this displaces the measured ends by less than half a cell.
                if abs(slope)*np.ptp(coords[seg])<d*.8:slope=0.;b=np.median(z[seg])
                lo,hi=coords[seg[0]]-d/2,coords[seg[-1]]+d/2
                width=np.median(w[seg]);coverage=d*len(seg)/(hi-lo)
                rms=np.sqrt(np.mean((z[seg]-b-slope*coords[seg])**2))
                gaps=np.array([lo,hi])*slope+b-width/2
                if (hi-lo<8.95 or coverage<.76 or rms>.32 or not .85<=width<=2.75
                    or np.std(w[seg])>.56 or min(gaps)<1.35 or max(gaps)>14 or
                    np.max(np.diff(coords[seg]))>1.61):continue
                contrast=np.median(power[seg])
                score=(hi-lo)*coverage*(.55+min(.65,contrast))-.8*rms
                out.append((float(score),lo,hi,slope,b,width,coverage,rms,contrast))
    if out:
        for row in sorted(out,reverse=True):
            yield row


def _proposal(sc,arm,frame,obstacles,log):
    origin,x,y,span=frame
    control=_control(arm);network=_network(arm)
    one=network.get('outbound') is False and network.get('inbound') is True
    seen=[];options=[]
    for _,lo,hi,m,b,w,covered,rms,contrast in _profiles(sc,*frame):
        if any(abs(b-v)<.9 and abs(m-u)<.06 and hi>p+2 and lo<t-2 for p,t,u,v in seen):continue
        seen.append((lo,hi,m,b))
        if len(seen)>12:break
        length=(hi-lo)*np.hypot(1,m)
        if length<9 or (not one and ((lo+hi)/2>.57*span or lo>.4*span)):continue
        tangent=(x+m*y)/np.hypot(1,m)
        normal=(-m*x+y)/np.hypot(1,m)
        mid=origin+y*b+(x+y*m)*(lo+hi)/2
        curb=_curb(sc,mid,-tangent)
        other=_curb(sc,mid,tangent)
        if curb is None or curb-length/2>max(10.,.39*length):continue
        road_width=curb+other if other is not None else span
        if road_width<14 or length>road_width+1.:continue
        limit=min(length/2,curb-.05)
        width=w/np.hypot(1,m)
        pts=[mid+tangent*q+normal*t for q,t in
             [(-limit,-width/2),(length/2,-width/2),(length/2,width/2),(-limit,width/2)]]
        poly=sh.Polygon(pts)
        if poly.intersects(sc['mapped_curb']):
            # The center ray can miss a curved corner. Use the nearest
            # corner ray for the outer face, never a guessed curb.
            reach=[_curb(sc,mid+normal*j*width/2,-tangent) for j in (-1,1)]
            if None in reach:continue
            limit=min(limit,min(reach)-.05)
            pts[0]=mid-limit*tangent-width/2*normal
            pts[3]=mid-limit*tangent+width/2*normal
            poly=sh.Polygon(pts)
        if limit+length/2<9 or poly.intersects(sc['mapped_curb']):continue
        if any(poly.intersects(z) for z in obstacles):continue
        layers,land=sc.get('raw_road_context',({},None))
        if land is not None and (not land.covers(poly) or
             any(poly.intersects(layers[k]) for k in ('sidewalk','parcel') if k in layers)):continue
        gap=[float(b+m*t-w/2) for t in (lo,hi)]
        share=length/road_width
        if not one and share>.79:continue
        legend=paint_stop_legend.examine(sc,mid,tangent,normal,float(length))
        operations=control['kind'] in ('signal','stop') or arm.get('control')=='signal_context'
        physical=contrast>.30 and covered>.86 and rms<.24
        supported=bool(legend['support'])
        if not (operations or supported or physical):continue
        if not one and share<.27 and not supported and not (physical and curb-length/2<3.):continue
        if max(gap)>9 and not supported and not operations:continue
        # A partial-span stripe needs more than a control prior.
        if curb-length/2>6 and not (physical or supported):continue
        near=abs(np.mean(gap)-4.5)
        score=covered+.4*min(.8,contrast)+.15*supported+.08*operations-.03*min(7,near)-rms
        fit=dict(legend=legend,control_basis=control['basis'],face_gaps_ft=np.round(gap,3).tolist(),
                 coverage=round(float(covered),4),contrast=round(float(contrast),4),
                 fit_rms_ft=round(float(rms),3),parallel_error_deg=round(float(abs(np.degrees(np.arctan(m)))),3),
                 curb_gap_ft=round(float(curb-limit),3),road_share=round(float(share),3),
                 release_authorized=False)
        length=float(limit+length/2)
        options.append((score,poly,length,float(width),fit))
    if not options:return
    options.sort(key=lambda a:-a[0])
    best=options[0]
    if any(best[0]-o[0]<.12 and best[1].disjoint(o[1]) for o in options[1:]):
        log.update(outcome='ambiguous_ridges')
        return
    return best[1:]


def recover(sc,entities):
    marks=defaultdict(list);occupied=[];logs=[];out=[]
    existing={e['arm'] for e in entities if e['family']=='limit_line'}
    for e in entities:
        occupied.append(sh.geometry.shape(e['geometry']))
        if e['family'] in ('crosswalk_bar','crosswalk_edge') and e['status'] not in ('inferred','contradicted'):
            marks[e['arm'],e['group']].append(e)
    arms={a['id']:a for a in sc['arms']}
    for (arm_id,group),items in sorted(marks.items()):
        if arm_id in existing or arm_id not in arms:continue
        arm=arms[arm_id];control=_control(arm);network=_network(arm)
        log=dict(arm=arm_id,group=group,outcome='no_unique_return',release_authorized=False)
        logs.append(log)
        if (control['basis']=='conflict' or arm.get('control') in ('mixed','yield') or
            network.get('inbound') is False or network.get('control_in') in ('yield','uncontrolled')
            or network.get('highway') in ('footway','service','path','cycleway')):
            log.update(outcome='operation_conflict')
            continue
        frame=_basis(sc,arm,items)
        if frame is None:
            log.update(outcome='no_face')
            continue
        candidate=_proposal(sc,arm,frame,occupied,log)
        if candidate is None:continue
        g,length,width,fit=candidate
        fit.update(source_group=group)
        e=dict(arm=arm_id,family='limit_line',pattern='crossing_transverse',
               group=arm_id+'/crossing_transverse',geometry=sh.geometry.mapping(g),
               width_ft=round(width,3),length_ft=round(length,3),confidence=round(.65*fit['coverage'],3),
               color='unknown',status='unresolved',flags=['stop_search','ambiguous_class'],
               stop_search=fit,release_authorized=False)
        identify(sc,[e])
        occupied.append(g);out.append(e);existing.add(arm_id)
        log.update(outcome='measured',id=e['id'])
    return out,logs
