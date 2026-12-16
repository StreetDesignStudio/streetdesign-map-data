"""Resolve short solid-stripe overruns at newly detected companion controls.

Only remove a terminal piece when the measured control is corroborated,
the incoming laser ridge is distinct, and its continuation is observable
and unsupported. Preserve the old stroke and keep the revision private.
"""
import numpy as np
from shapely.geometry import shape,mapping,Point
from shapely.ops import substring
import paint_inbound as inbound
from paint_pattern import identify
from paint_transverse_evidence import axis,measure
from paint_stroke_joint import _gates


def _clip(line,stop,arm):
    frame=axis(stop)
    if frame is None:return
    p,w=frame
    t=p[1]-p[0];t/=np.linalg.norm(t)
    n=np.array([-t[1],t[0]])
    a=np.radians(arm['outbound_deg'])
    dot=n@[np.sin(a),np.cos(a)]
    if abs(dot)<.90:return
    n*=np.sign(dot)
    xy=np.array(line.coords)
    y=(xy-p[0])@n
    if y[0]>y[-1]:xy,y=xy[::-1],y[::-1]
    if (not .8<w<3 or not 0.<-y[0]-w*.5<=3.5 or y[-1]-w*.5<8.5
        or np.any(np.diff(y)<.8*np.linalg.norm(np.diff(xy,axis=0),axis=1))):return
    contact=line.intersection(shape(stop['geometry']))
    if contact.geom_type!='LineString' or not .99*w<contact.length<1.25*w:return
    measured=shape(stop.get('curb_fit',{}).get('prior_geometry',stop['geometry']))
    if not measured.buffer(-.25).covers(contact.centroid):return
    pts=np.array(contact.coords)
    hi=pts[np.argmax((pts-p[0])@n)]
    if abs((hi-p[0])@n-.5*w)>.01:return
    at=line.project(Point(hi))
    piece=substring(line,at,line.length) if np.array_equal(line.coords[-1],xy[-1]) else substring(line,0,at)
    if piece.length<8.5 or line.length-piece.length>6 or piece.intersection(shape(stop['geometry'])).length>.002:return
    # Test the measured path through the tail and the projection beyond it.
    # A true continuation, an obscured shoulder or an unavailable scan abstains.
    stations=(w*.5+np.arange(.8,5.,.35))[None,:]*np.array([[1],[-1]])
    trace=np.interp(stations,y,(xy-p[0])@t)
    q=p[0]+stations[...,None]*n+trace[...,None]*t
    return piece,q[:,:,None,:]+np.outer([-1.9,-.4,0,.4,1.9],t),contact.length


def _ridge(sc,points):
    a,ok,road=inbound._sample(sc,points.reshape(-1,5,2))
    if not ok.all() or not road[:,1:4].all():return
    peak=a[:,1:4].max(axis=1)
    diff=(peak-a[:,[0,-1]].max(axis=1)).reshape(2,-1)
    intensity=peak.reshape(2,-1)
    pre,post=np.median(diff,axis=1)
    if (pre<.18 or np.mean(diff[0]>.12)<.7 or post>.085 or np.mean(diff[1]>.13)>.25
        or np.median(intensity[0])<.55 or np.median(intensity[0])-np.median(intensity[1])<.12):return
    return dict(incoming_contrast=round(float(pre),4),continuation_contrast=round(float(post),4))


def refine(sc,entities):
    out=list(entities);logs=[]
    arms={a['id']:a for a in sc.get('arms',[])}
    stops=[e for e in entities if e['family']=='limit_line' and e.get('companion_stop')
           and e['arm'] in arms and not e.get('release_authorized') and e.get('status')=='unresolved']
    if not stops or 'intensity' not in sc or 'alignment' not in sc:return out,logs
    assess=None
    for i,e in enumerate(entities):
        if (e['family']!='longitudinal' or e.get('pattern')!='solid' or e.get('release_authorized')
            or e.get('status') not in ('reconstructed','unresolved') or e.get('prior_stroke')
            or e.get('fit',{}).get('bulge') or e['geometry']['type']!='LineString'):continue
        line=shape(e['geometry'])
        matches=[s for s in stops if line.intersects(shape(s['geometry']))]
        if len(matches)!=1:continue
        stop=matches[0]
        trial=_clip(line,stop,arms[stop['arm']])
        if trial is None:continue
        g,points,overlap=trial
        if assess is None:
            assess=_gates(sc)
            if assess is None:return out,logs
            raster=inbound._signal(sc)
        metrics=_ridge(raster,points)
        if metrics is None:continue
        control=dict(stop,geometry=stop.get('curb_fit',{}).get('prior_geometry',stop['geometry']))
        confirmation=measure(sc,[control],sc['alignment'])[stop['id']]
        if confirmation['status']!='supported' or confirmation.get('nonunique_response',True):continue
        if any(line.distance(shape(other['geometry']))<.55 and g.distance(shape(other['geometry']))>.55
               for other in entities if other is not stop and other is not e):continue
        l0,a0,f0=assess(e)
        l1,a1,f1=assess(dict(e,geometry=mapping(g)))
        if l1<max(.65,l0) or (f0['status']=='supported' and f1['status']!='supported'):continue
        metrics.update(removed_ft=round(line.length-g.length,4),overlap_ft=round(overlap,4),
                       laser=[l0,l1],aerial=[a0,a1],ridge_fraction=[f0['matched_fraction'],f1['matched_fraction']])
        prior=dict(id=e['id'],geometry=e['geometry'],length_ft=e['length_ft'],fit=e.get('fit'),
                   station_ft=e.get('station_ft'),thin=e.get('thin'),stop_id=stop['id'],
                   release_authorized=False,**metrics)
        item=dict(e,geometry=mapping(g),length_ft=round(g.length,3),prior_stroke=prior,
                  status='unresolved',release_authorized=False,thin=f1,
                  flags=[*e.get('flags',[]),'cutback_to_stop','ambiguous_class'])
        for k in ('issues','support','fit','station_ft','screening_score'):item.pop(k,None)
        identify(sc,[item])
        out[i]=item
        logs.append(dict(id=item['id'],prior_id=e['id'],arm=e['arm'],stop_id=stop['id'],
                         stop_arm=stop['arm'],release_authorized=False,**metrics))
    return out,logs
