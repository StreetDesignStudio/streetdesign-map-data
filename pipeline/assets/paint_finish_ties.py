"""Short removable stop-stripe end chords constrained by physical curb returns.

Require a unique inbound stripe, an unobstructed patch and a continuous
municipal curb. A raster boundary or the far side of an open arm is never
a terminal. An outbound-side return is eligible only at a mapped one-way
entry. Inference is kept separate even if a few bright pixels are present.
Distances are US survey feet and limits are screening parameters only.
"""
from collections import defaultdict
import numpy as np
import shapely as sh
from shapely.geometry import shape,mapping
from paint_flow import _control,_network
from paint_stop_context import _frame,_curb
from paint_curb_ties import _path,_evidence
from paint_transverse_evidence import axis
from paint_pattern import identify
from paint_row_consensus import _obstacle
from paint_verify import paint,ratio


def _axes(arm,e):
    frame=_frame(arm,e)
    if frame:return frame[:5]
    # The longitudinal bend must already have been independently
    # segmented. Do not relax the bearing rule for free-standing lines.
    if e.get('joint_stop',{}).get('basis')!='skewed_crossing_with_lane_bend':return
    measured=axis(e)
    if not measured:return
    pts,w=measured
    l=float(np.linalg.norm(pts[1]-pts[0]))
    x=(pts[1]-pts[0])/l
    t=np.radians(arm['outbound_deg'])
    dot=x@np.array([np.cos(t),-np.sin(t)])
    if abs(dot)<.5:return
    if dot<0:x=-x
    return pts.mean(axis=0),x,np.array([-x[1],x[0]]),l,w


def _permit(arm,e,items):
    ctl=_control(arm);net=_network(arm)
    return (ctl['basis']!='conflict' and ctl['kind']!='yield' and
            net.get('inbound') is not False and
            net.get('control_in') not in ('yield','uncontrolled') and
            not arm.get('advanced_stop_line') and
            e.get('pattern') not in ('advanced_stop_line','staggered') and
            not any(a['family'] in ('bike_box','advanced_stop_line') for a in items) and
            sum(a['family']=='limit_line' for a in items)==1 and
            not e.get('release_authorized') and not e.get('curb_fit') and
            'outside_pavement' not in e.get('issues',[]) and
            e.get('support',{}).get('on_pavement',1.)>=.88 and
            e.get('status') in ('unresolved','reconstructed') and
            not any(e.get(k,{}).get('mask_conflict') for k in ('joint_stop','independent_stop')))


def _proposal(sc,f,side,vertices,occupied):
    mid,x,y,l,w=f
    direction=side*x
    hit=_curb(sc,mid,direction)
    if hit is None:return 'open_section'
    gap=hit-l/2
    if gap<=.01:return 'at_curb'
    limit=min(4.,.25*l)
    if gap>limit:return 'remote_return'
    landing=_path(sc,f,side,vertices)
    if landing:
        order,tips,poly,_=landing
    elif gap<=.10:
        # Resolve sub-cell slivers only when both faces can safely move.
        order=np.argsort((vertices-mid)@direction)[-2:]
        a=vertices[order]
        dist=[_curb(sc,p,direction) for p in a]
        if None in dist or min(dist)<=.009:return 'unsafe_return'
        tips=a+np.outer(np.array(dist)-.006,direction)
        poly=sh.Polygon(np.vstack([a,tips[::-1]]))
    else:return 'unsafe_return'
    a=vertices[order]
    delta=(tips-a)@direction
    if min(delta)<.002 or max(delta)>limit:return 'unsafe_span'
    # Check interior rays too. Reject split curb geometries, island noses,
    # and long chords across the inside of a flared corner.
    reach=[_curb(sc,mid+z*y,direction) for z in np.linspace(-w/2,w/2,9)]
    if None in reach or np.ptp(reach)>max(1.8*w,2.):return 'split_return'
    if max(abs(reach-np.linspace(reach[0],reach[-1],9)))>.14:return 'nonlinear_return'
    layers,land=sc['raw_road_context']
    if (not poly.is_valid or poly.area<.015 or not land.covers(poly) or
            any(poly.intersects(layers[k]) for k in ('curb','sidewalk','parcel')) or
            poly.distance(sc['mapped_curb'])>.01):return 'land_conflict'
    if any(poly.intersects(g) for g in occupied):return 'occupied'
    distance=float(delta.mean())
    _,support,visible=_evidence(sc,f,side,distance)
    if visible<.5:return 'unknown_surface'
    note=dict(side='inbound_curb' if side==-1 else 'one_way_opposite_curb',
              basis='inferred_to_mapped_curb',extension_ft=round(distance,5),
              prior_gap_ft=round(gap,5),remaining_gap_ft=round(max(0.,gap-distance),5),
              curb_distance_ft=round(float(poly.distance(sc['mapped_curb'])),6),
              contrast_fraction=support,visible_fraction=visible,
              geometry=mapping(poly),release_authorized=False)
    return order,tips,note


def refine(scene,entities):
    layers,land=scene.get('raw_road_context',({},None))
    if (land is None or not {'curb','sidewalk','parcel'}<=layers.keys() or
            scene.get('mapped_curb') is None or scene['mapped_curb'].is_empty or
            'intensity' not in scene or 'valid' not in scene):return entities,[]
    signal=scene['intensity'].astype('f',copy=False)
    if 'raw' in scene:signal=np.maximum(signal,(scene['raw'].astype('f')-26000.)/21000.)
    sc=dict(scene,_signal=signal,_usable=scene['valid'].astype('f'))
    arms={a['id']:a for a in scene['arms']}
    by_arm=defaultdict(list)
    for e in entities:by_arm[e['arm']].append(e)
    obstacles=[_obstacle(e) for e in entities]
    out=list(entities);logs=[]
    for i in sorted(range(len(entities)),key=lambda j:entities[j].get('id','')):
        e=entities[i]
        if e['family']!='limit_line' or e.get('curb_fit'):continue
        arm=arms.get(e['arm'])
        if arm is None or not _permit(arm,e,by_arm[e['arm']]):continue
        f=_axes(arm,e)
        if not f:continue
        mid,x,y,l,w=f
        if l<9 or not .75<w<3.4:continue
        original=shape(e['geometry'])
        if original.intersects(sc['mapped_curb']):continue
        near,far=(_curb(sc,mid,d) for d in (-x,x))
        if near is None or far is None or near+far<13:continue
        net=_network(arm)
        one=net.get('inbound') is True and net.get('outbound') is False
        share=(l/2+near)/(near+far)
        if share<.22 or (not one and share>.78):continue
        sides=(-1,1) if one and l/(near+far)>.76 else (-1,)
        points=np.array(e['geometry']['coordinates'][0][:-1],float)
        tips=[];checks={}
        for side in sides:
            item=_proposal(sc,f,side,points,obstacles[:i]+obstacles[i+1:])
            checks[str(side)]=item if isinstance(item,str) else 'inferred'
            if isinstance(item,str):continue
            order,add,note=item
            points[order]=add;tips.append(note)
        log=dict(arm=e['arm'],prior_id=e['id'],decisions=checks,release_authorized=False)
        logs.append(log)
        if not tips:continue
        final=sh.Polygon(points)
        if not final.is_valid or final.intersects(sc['mapped_curb']):continue
        polys=[shape(z['geometry']) for z in tips]
        ref=sh.union_all([original,*polys])
        if (final.symmetric_difference(ref).area>.0001 or
                abs(original.area+sum(p.area for p in polys)-final.area)>.0001):continue
        extra=sum(t['extension_ft'] for t in tips)
        fit=dict(prior_id=e['id'],prior_geometry=e['geometry'],prior_length_ft=e['length_ft'],
                 prior_status=e['status'],extension_ft=round(extra,5),ends=tips,
                 inferred_parts=[t['geometry'] for t in tips],release_authorized=False)
        new=dict(e,geometry=mapping(final),length_ft=round(l+extra,5),curb_fit=fit,
                 status='unresolved',release_authorized=False,
                 flags=[*e.get('flags',[]),'curb_tie','inferred_curb_end'])
        for key in ('support','issues','transverse_ridge','screening_score'):new.pop(key,None)
        # Match the verification raster and exclude search-only cells.
        # Individual scene overrides for previously accepted footprints
        # must never authorize enlarging one across missing pavement.
        if 'pavement' not in sc:continue
        mask=np.zeros(sc['pavement'].shape,np.uint8)
        paint(mask,sc,new)
        pavement=sc['pavement'].astype(bool)&~np.asarray(sc.get('search_only',False),bool)
        if ratio(pavement,mask>0)<.88:
            log['held']='outside_pavement'
            continue
        identify(sc,[new])
        log.update(id=new['id'],extension_ft=fit['extension_ft'],inferred_ends=len(tips),
                   family='limit_line',curb_gap_ft=max(z['curb_distance_ft'] for z in tips))
        out[i]=new;obstacles[i]=final
    return out,logs
