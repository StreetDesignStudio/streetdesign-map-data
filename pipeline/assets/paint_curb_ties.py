"""Tie transverse paint to the nearest physical curb in its own skew frame.

A crossing's two parallel borders can meet different parts of a curb return.
The inbound stop line may extend toward its driver's right curb only. An
inferred extension remains a separately identified, non-releasable polygon.
Screening distances are in US survey feet and describe this imagery only.
"""
from collections import defaultdict
import numpy as np
import shapely as sh
from shapely.geometry import shape, mapping
from paint_stop_context import _frame, _curb, _strip, _crossing
from paint_flow import _control, _network
from placement import digest


def _pair(frames):
    if len(frames)!=2 or any(f is None for f in frames):return False
    (a,x,y,l,w,*_),(b,u,v,n,h,*_)=frames
    if x@u<.997 or min(l,n)<14 or abs(w-h)>.75:return False
    separation=abs((b-a)@y)
    overlap=min(l/2,(b-a)@x+n/2)-max(-l/2,(b-a)@x-n/2)
    return 6<=separation<=23 and overlap>=.62*min(l,n)


def _permitted(sc,arm,e,f,items):
    mid,x,y,length,width,right,normal=f
    net=_network(arm);mode=_control(arm)
    if (length<9 or mode['basis']=='conflict' or mode['kind']=='yield'
            or net.get('inbound') is False or net.get('control_in') in ('yield','uncontrolled')
            or arm.get('advanced_stop_line') or e.get('pattern') in ('advanced_stop_line','staggered')
            or any(a['family'] in ('bike_box','advanced_stop_line') for a in items)
            or sum(a['family']=='limit_line' for a in items)>1):
        return False
    oneway=net.get('inbound') is True and net.get('outbound') is False
    road=sc.get('roads',{}).get('arms',{}).get(arm['id'],{})
    if not oneway and (mid-sc['center'])@right>(road.get('center_right_ft') or 0)-1.:return False
    return bool(_crossing(items,mid,x,y,length) or mode['kind'] in ('stop','signal') or
                mode['agency']=='signal_context' or e.get('stop_fit',{}).get('crossing'))


def _path(sc,f,sgn,vertices):
    """Intersect both long edges with the first curb. Limit the end chord
    to the pavement side of the actual return, including curved curb faces.
    """
    mid,x,y,length,w,*_=f
    towards=sgn*x
    contact=_curb(sc,mid,towards)
    if contact is None or contact-length/2<=.10:return None
    order=np.argsort((vertices-mid)@towards)[-2:]
    points=vertices[order]
    across=(points-mid)@y
    depths=[_curb(sc,mid+offset*y,towards) for offset in across]
    if None in depths:return None
    gap=np.asarray(depths)-(points-mid)@towards
    if min(gap)<-.005 or np.ptp(gap)>max(6.,3.4*w):return None
    curb=sc['mapped_curb']
    delta=np.maximum(0,gap-.006)
    def head(z):return points+np.outer(z*delta,towards)
    def extension(z):return sh.Polygon(np.vstack((points,head(z)[::-1])))
    scale=1.
    if extension(scale).intersects(curb):
        lo,hi=0.,1.
        for _ in range(15):
            t=(lo+hi)/2
            if extension(t).intersects(curb):hi=t
            else:lo=t
        scale=lo
    if scale < (.52 if min(gap)<.25 else .68):return None
    poly=extension(scale)
    if not poly.is_valid or poly.area<.08 or poly.distance(curb)>.12:return None
    return order,head(scale),poly,float(contact-length/2)


def _evidence(sc,f,side,extra):
    mid,x,y,l,w,*_=f
    d=sc['step']
    t=np.linspace(0,extra,max(3,1+int(np.ceil(extra/d))))
    a,visible=_strip(sc,mid,side*x,y,l/2+t,np.array([-w/2-.95,-w*.22,0,w*.22,w/2+.95]))
    signal=a[:,1:4].mean(axis=1)
    both=(signal>.41)&(signal-a[:,[0,-1]].max(axis=1)>.105)&visible.all(axis=1)
    # The cap can intersect an equally bright curb. Do not call a tiny
    # interpolated sample or a broken sequence direct paint.
    ratio=float(both.mean())
    direct=extra>=2*d and ratio>=.76 and both[0] and bool(both[-2:].any())
    return direct,round(ratio,4),round(float(visible[:,2].mean()),4)


def _fit(sc,e,f,items,occupied,paired):
    mid,x,y,length,width,*_=f
    layers,land=sc['raw_road_context']
    vertices=np.asarray(e['geometry']['coordinates'][0][:-1]).copy().astype(float)
    ends=[];inferred=[]
    stop=e['family']=='limit_line'
    limit=min(13.,.73*length) if stop else min(22.,.44*length)
    for side in ((-1,) if stop else (-1,1)):
        proposal=_path(sc,f,side,vertices)
        if proposal is None:continue
        order,tips,poly,gap=proposal
        if gap>limit or not land.covers(poly):continue
        if any(poly.intersects(layers[k]) for k in ('sidewalk','parcel','curb')):continue
        if any(poly.intersects(obj) for obj in occupied):continue
        direct,support,visible=_evidence(sc,f,side,gap)
        if stop:
            far=_curb(sc,mid,x)
            if not direct and gap>min(8.,.48*length):continue
            if far is not None and far+length/2+gap>0:
                share=(length+gap)/(far+length/2+gap)
                if not direct and not .27<=share<=.74:continue
        else:
            if not paired:continue
            # Long completions need a real, flaring corner. A straight
            # distant curb is not support for traversing a side road.
            if not direct and gap>7.:
                mate=next(a for a in items if a['family']=='crosswalk_edge'
                          and a['id']!=e['id'] and a['group']==e['group'])
                a,u,v,n,h,*_=_frame(sc['_arm'],mate)
                end=_curb(sc,a,side*u)
                if end is None or end>n/2+6:continue
                if abs((a+side*end*u-mid)@x-side*(length/2+gap))>1.9*abs((a-mid)@y):continue
                # Verify each intermediate section actually ends at a curb
                # along a continuous return between the two measured borders.
                hits=[]
                for t in np.linspace(0.,1.,11):
                    p=(1-t)*mid+t*a
                    bound=_curb(sc,p,side*x)
                    if bound is None:break
                    hits.append(p+side*x*bound)
                if len(hits)<11 or max(np.linalg.norm(np.diff(hits,axis=0),axis=1))>7.:continue
        distance=float(np.mean((tips-vertices[order])@(side*x)))
        vertices[order]=tips
        if not direct:inferred.append(mapping(poly))
        ends.append(dict(side='inbound_curb' if stop else ('left' if side<0 else 'right'),
                         basis='continuous_ridge' if direct else 'inferred_to_mapped_curb',
                         extension_ft=round(distance,4),prior_gap_ft=round(gap,4),
                         remaining_gap_ft=round(max(0.,gap-distance),4),
                         contrast_fraction=support,visible_fraction=visible,
                         geometry=mapping(poly),release_authorized=False))
    if not ends:return
    poly=sh.Polygon(vertices)
    if not poly.is_valid or poly.intersects(sc['mapped_curb']):return
    geometry=mapping(poly)
    extra=sum(t['extension_ft'] for t in ends)
    fit=dict(prior_id=e['id'],prior_geometry=e['geometry'],prior_length_ft=round(length,4),
             extension_ft=round(extra,4),ends=ends,inferred_parts=inferred,
             release_authorized=False)
    new=dict(e,geometry=geometry,curb_fit=fit,length_ft=round(length+extra,4),
             flags=[*e.get('flags',[]),'curb_tie']+(['inferred_curb_end'] if inferred else []),
             status='unresolved',release_authorized=False)
    for name in ['issues','transverse_ridge','support','screening_score']:new.pop(name,None)
    new['id']=digest([sc['id'],e['family'],e['arm'],geometry])[:24]
    return new


def refine(scene,entities):
    """Return prior-ID replacements and an auditable private extension record."""
    layers,land=scene.get('raw_road_context',({},None))
    if land is None or not {'curb','parcel','sidewalk'}<=layers.keys():return {},[]
    if scene.get('mapped_curb') is None or scene['mapped_curb'].is_empty:return {},[]
    signal=scene['intensity']
    if 'raw' in scene:signal=np.maximum(signal,(scene['raw'].astype('f')-26000.)/21000.)
    sc=dict(scene,_signal=signal,_usable=scene['valid'].astype('f'))
    arms={a['id']:a for a in scene['arms']}
    updates={};log=[];by_arm=defaultdict(list)
    shapes=[shape(e['geometry']) for e in entities]
    for e in entities:by_arm[e['arm']].append(e)
    for i,e in enumerate(entities):
        if e['family'] not in ('crosswalk_edge','limit_line') or e.get('curb_fit'):continue
        if e.get('status') in ('inferred','contradicted') or shapes[i].intersects(sc['mapped_curb']):continue
        arm=arms.get(e['arm'])
        if arm is None:continue
        items=by_arm[e['arm']]
        f=_frame(arm,e)
        if f is None:continue
        paired=False
        if e['family']=='crosswalk_edge':
            pair=[q for q in items if q['family']=='crosswalk_edge' and q['group']==e['group']
                  and q.get('status') not in ('inferred','contradicted')]
            paired=_pair([_frame(arm,q) for q in pair])
            if not paired:continue
        elif not _permitted(sc,arm,e,f,items):continue
        new=_fit(dict(sc,_arm=arm),e,f,items,shapes[:i]+shapes[i+1:],paired)
        if new:
            updates[e['id']]=new
            shapes[i]=shape(new['geometry'])
            log.append(dict(prior_id=e['id'],id=new['id'],family=e['family'],arm=e['arm'],
                            extension_ft=new['curb_fit']['extension_ft'],
                            inferred_ends=len(new['curb_fit']['inferred_parts']),release_authorized=False))
    return updates,log
