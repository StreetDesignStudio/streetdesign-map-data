"""Fit the straight part of solid approach strokes up to measured stop faces.

Native profile evidence constrains both alignment and contact. Dashes, lane
semantics, stroke widths, curb projections and confirmed curves stay fixed.
Coordinates are US survey feet. Retain the original trace on every change.
"""
import cv2
from scipy import ndimage as nd
import paint_thin
import paint_verify
import numpy as np
import shapely as sh
from shapely.geometry import mapping,shape
from paint_transverse_evidence import axis
from paint_pattern import identify


def _scan(sc,pts):
    d=sc['step']
    pix=((pts-sc['center'])*[1/d,-1/d]+(np.array(sc['valid'].shape[::-1])-1)/2).astype('f')
    def sample(key):return cv2.remap(sc[key],pix,None,cv2.INTER_LINEAR)
    return sample('_paint'),sample('_usable')>.999


def _frame(sc,arm,stop):
    # A provisional curb tie may not itself anchor a second line.
    base=stop.get('curb_fit',{}).get('prior_geometry',stop['geometry'])
    obs=axis(dict(stop,geometry=base))
    if not obs:return
    p,w=obs
    pos=p.mean(axis=0);t=p[1]-p[0]
    length=np.linalg.norm(t);t=t/length
    n=np.array([-t[1],t[0]])
    theta=np.radians(arm['outbound_deg'])
    if n@np.array([np.sin(theta),np.cos(theta)])<0:n=-n;t=-t
    ring=np.asarray(base['coordinates'][0][:-1])
    q=ring[(ring-pos)@n>0]
    if len(q)!=2 or not 1.1<w<3 or length<9:return
    # Use the actual upstream corners of the stop line.
    near,far=q[np.argsort(q@t)]
    if abs((far-near)@n)>.08:return
    return near,far,t,n


def _fit(sc,e,g,frame):
    near,far,t,n=frame
    span=(far-near)@t
    a=np.asarray(g.coords);reverse=(a[0]-a[-1])@n>0
    if reverse:a=a[::-1]
    x,y=(a-near)@t,(a-near)@n
    d=sc['step']
    if (not -1.<y[0]<3.2 or not .8<x[0]<span+1.35 or y[-1]<10
            or min(np.diff(y))<.06):return
    if y[0]<0 and x[0]<span:return
    # Preserve curvature beyond the first coherent tangent. Never regularize
    # the distant end of an approach from local evidence at the stop line.
    last=min(len(a)-1,np.searchsorted(y,44,side='right')-1)
    if last<1 or y[last]<10:return
    h=np.arange(.65,y[last]-.35,d);q=np.arange(-2.4,2.41,.2)
    pred=np.interp(h,y,x)
    probes=(near+np.outer(h,n)+np.outer(pred,t))[:,None,:]+np.outer(q,t)
    intensity,valid=_scan(sc,probes)
    # Find local peaks near the earlier path and use their dark flanks to
    # distinguish an image ridge from broad, bright pavement.
    k=7
    peak=intensity[:,k:-k];side=(intensity[:,:-2*k]+intensity[:,2*k:])/2
    ridge=peak-side
    i=np.arange(len(h));j=np.argmax(peak+.18*ridge-.065*abs(q[k:-k]),axis=1)
    bright=peak[i,j];delta=ridge[i,j]
    off=pred+q[j+k]
    good=(bright>.44)&(delta>.125)&valid[i,j+k]
    for m in range(last,1,-1):
        if y[m]<10:break
        use=h<y[m]-.3
        fit=use&good
        if fit.sum()<max(14,.7*use.sum()):continue
        end=a[m]
        slope,b=np.polyfit(h[fit],off[fit],1)
        ok=fit&(abs(off-b-slope*h)<.55)
        if ok.sum()<max(12,.64*use.sum()) or min(h[ok])>3.5 or max(h[ok])<.8*y[m]:continue
        # Fix the retained bend vertex, preserving the original taper exactly.
        weights=1-h[ok]/y[m]
        b=float((off[ok]-x[m]*(1-weights))@weights/(weights@weights))
        if not .8<b<span+1.05:continue
        corner=abs(span-b)<1.05
        retained=False
        if corner:
            retained=abs(b-span)>.44 and m>=3 and 3<y[1]<10
            b=float(span);start=far
        else:start=near+b*t
        # Preserve a measured approach bend where a long chord would
        # put a corner joint outside the observed longitudinal stripe.
        at=1 if retained else 0
        origin=a[1] if retained else start
        v=(origin-near)@n
        intercept=(origin-near)@t
        slope=(x[m]-intercept)/(y[m]-v)
        if abs(slope)>.55:continue
        initial=(x[1]-b)/y[1] if retained else slope
        if abs(initial-slope)>.16:continue
        def predicted(stations):
            return np.where(stations<v,b+initial*stations,intercept+slope*(stations-v))
        errors=abs(predicted(y[:m+1])-x[:m+1])
        if max(errors)>.98 or max(errors[1:])>.74:continue
        z=off[ok]-predicted(h[ok])
        if np.median(abs(z))>.32 or np.quantile(abs(z),.90)>.62:continue
        path=near+np.outer(h[use],n)+np.outer(predicted(h[use]),t)
        signal,visible=_scan(sc,path[:,None,:])
        before,_=_scan(sc,(near+np.outer(h[use],n)+np.outer(pred[use],t))[:,None,:])
        if (not visible.all() or signal.mean()<before.mean()-.02 or
            (signal<.39).mean()>.12 or (signal[:5]<.4).any()):continue
        # Fill only a bright, contiguous gap at a measured face.
        gap=np.linspace(0,max(.6,y[0]+.6),max(5,round((y[0]+.6)/d)+1))
        contact,seen=_scan(sc,(start+np.outer(gap,n+initial*t))[:,None,:])
        if not seen.all() or min(contact[:,0])<.36 or contact.mean()<.5:continue
        pts=np.vstack((start,a[1:1+at],a[m:]))
        out=sh.LineString(pts[::-1] if reverse else pts)
        if not out.is_simple:continue
        yield out,dict(moved_tip_ft=round(float(np.linalg.norm(a[0]-start)),3),
            before_gap_ft=round(float(y[0]),3),fit_length_ft=round(float(np.linalg.norm(end-start)),3),
            lateral_median_ft=round(float(np.median(abs(z))),3),profiles=int(ok.sum()),
            source_response=round(float(before.mean()),5),fitted_response=round(float(signal.mean()),5),
            corner_contact=bool(np.linalg.norm(start-far)<.01))


def _gates(sc):
    # Neither the image registration nor the control strip is adjusted.
    signals=paint_verify.images(sc)
    d=sc['step']
    laser=nd.maximum_filter(signals['high'],size=3)
    cue=nd.maximum_filter(signals['strong'],size=2*round(1.2/d)+1)
    visible=signals['mask']&signals['visible']&signals['quality']
    native=sc['source']['aerial']['pixel_m']*(3937/1200)
    align=signals['alignment']
    offset=(align['suggested_dx_ft'],align['suggested_dy_ft'])
    if align['uncertain'] or np.hypot(*offset)>2*native:return
    raster=tuple(x.astype('f') for x in paint_thin._raster(sc,native))
    layer=np.zeros_like(sc['valid'],np.uint8)
    def evaluate(e):
        layer.fill(0)
        paint_verify.paint(layer,sc,e)
        pixels=layer>0
        return (paint_verify.ratio(laser,pixels),paint_verify.ratio(cue,visible&pixels),
                paint_thin._evaluate(sc,e,native,raster,offset,False))
    return evaluate


def refine(sc,entities):
    stops={}
    for e in entities:
        if e['family']=='limit_line' and e.get('status') not in ('contradicted','inferred'):
            stops.setdefault(e['arm'],[]).append(e)
    result=list(entities);log=[]
    if not stops or 'intensity' not in sc or sc.get('mapped_curb') is None:return result,log
    layers,land=sc.get('raw_road_context',({},None))
    if land is None or 'sidewalk' not in layers or 'parcel' not in layers:return result,log
    arms={a['id']:a for a in sc['arms']}
    plans={k:_frame(sc,arms[k],v[0]) for k,v in stops.items() if k in arms and len(v)==1}
    clear=sc['valid']&sc['pavement']&~np.asarray(sc.get('search_only',False),dtype=bool)
    sc=dict(sc,_usable=clear.astype('f'),_paint=sc['intensity'].astype('f'))
    assess=None
    shapes=[shape(e['geometry']) for e in entities]
    for i,e in enumerate(entities):
        frame=plans.get(e['arm'])
        if (e['family']!='longitudinal' or frame is None or e.get('pattern')!='solid' or
            e.get('status') not in ('reconstructed','unresolved') or e.get('release_authorized') or
            e.get('prior_stroke') or e.get('prior_stroke_id') or e.get('fit',{}).get('bulge')
            or shapes[i].geom_type!='LineString'):continue
        stop=stops[e['arm']][0]
        prior=shapes[i]
        limit=shape(stop['geometry'])
        gap=prior.distance(limit)
        if gap<.6 or gap>3.25:continue
        proposals=list(_fit(sc,e,prior,frame))
        if not proposals:continue
        if assess is None:
            assess=_gates(sc)
            if assess is None:return result,log
        l0,a0,f0=assess(e)
        for g,metrics in proposals:
            if not land.covers(g) or any(g.intersects(o) for o in (layers['parcel'],layers['sidewalk'],sc['mapped_curb'])):continue
            if g.distance(limit)>.001 or g.intersection(limit).length>.005:continue
            if any(g.intersects(o) or g.distance(o)<min(prior.distance(o),.55)-.001
                   for j,o in enumerate(shapes) if j!=i and entities[j]['id']!=stop['id']):continue
            l1,a1,f1=assess(dict(e,geometry=mapping(g)))
            if l1<max(l0,.65) or a1<a0 or f1['matched_fraction']<f0['matched_fraction'] or f1['matched']<f0['matched']:continue
            if f1['status']!='supported' and f0['status']=='supported':continue
            metrics.update(gap_ft=round(gap,3),laser=[l0,l1],aerial=[a0,a1],
                           ridge_fraction=[f0['matched_fraction'],f1['matched_fraction']])
            break
        else:continue
        note=dict(id=e['id'],geometry=e['geometry'],length_ft=e['length_ft'],fit=e.get('fit'),
                  station_ft=e.get('station_ft'),thin=e.get('thin'),stop_id=stop['id'],
                  release_authorized=False,**metrics)
        updated=dict(e,geometry=mapping(g),length_ft=round(g.length,3),prior_stroke=note,
                     status='unresolved',release_authorized=False,
                     flags=[*e.get('flags',[]),'fit_to_stop','ambiguous_class'])
        for k in ('issues','support','thin','screening_score','station_ft'):updated.pop(k,None)
        updated['fit']=dict(kind='line' if len(g.coords)==2 else 'polyline',bulge=0.,
             trace_ft=e.get('fit',{}).get('trace_ft',e['geometry']['coordinates']),
             max_change_ft=round(float(g.hausdorff_distance(prior)),5),
             original_length_ft=e['length_ft'],source_response=metrics['source_response'],
             fitted_response=metrics['fitted_response'],release_authorized=False)
        updated["thin"]=f1
        identify(sc,[updated])
        shapes[i]=g;result[i]=updated
        log.append(dict(arm=e['arm'],id=updated['id'],prior_id=e['id'],stop_id=stop['id'],
                        release_authorized=False,**metrics))
    return result,log
