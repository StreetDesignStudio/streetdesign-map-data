"""Joint analysis windows at staggered T intersections, in EPSG 2229.

Require unique linked opposing side streets, a common through road and a
mapped junction, and keep original imagery coordinates intact. The second
node may be partly outside the scene. Never infer absence outside the data.
"""
from functools import lru_cache
import numpy as np
import pyproj
import paint_inbound
import paint_transverse_evidence


@lru_cache(maxsize=1)
def _project():
    return pyproj.Transformer.from_crs(4326,2229,always_xy=True)


def _axis(deg):
    b=np.radians(deg)
    return np.array([np.sin(b),np.cos(b)])


def context(sc):
    """Return eligible neighboring junctions with independently owned arms."""
    g=sc.get('graph')
    if not g or 'processed' not in sc:return []
    me=sc['id'];node=g['nodes'][me]
    if node['kind']!='junction' or len(node['legs'])!=3 or 'split' not in node.get('issues',[]):return []
    found=[]
    for aid in node['legs']:
        conn=g['arms'][aid]
        for pid in conn['paths']:
            path=g['paths'][pid]
            if ('split' not in path['issues'] or path['route']!=node['corridor'] or
                None in path['ends'] or aid not in path['ends'] or len(set(path['ends']))!=2):continue
            back=next(k for k in path['ends'] if k!=aid)
            peer=g['arms'][back];key=peer['node']
            if key==me or key in sc['processed'] or peer['street']!=conn['street']:continue
            nb=g['nodes'][key]
            if (nb['kind']!='junction' or nb['corridor']!=node['corridor'] or
                nb['cross']!=node['cross'] or not node['cross'] or not 'split' in nb.get('issues',[]) or
                len(nb['legs'])!=3 or back not in nb['legs']):continue
            def side(n,leg):
                through=[g['arms'][k] for k in n['legs'] if g['arms'][k]['street']==leg['street']]
                other=[g['arms'][k] for k in n['legs'] if g['arms'][k]['street']==n['cross']]
                if (len(through)==2 and len(other)==1 and
                    _axis(through[0]['bearing'])@_axis(through[1]['bearing'])<-.75):
                    return _axis(other[0]['bearing'])
            first=side(node,conn);other=side(nb,peer)
            if first is None or other is None or first@other>-.55:continue
            center=np.array(_project().transform(*nb['xy']))
            delta=center-np.asarray(sc['center'])
            length=np.linalg.norm(delta)
            if not 25<length<=path['ft']+1 or length<.85*path['ft']:continue
            if min(delta@_axis(conn['bearing']),-delta@_axis(peer['bearing']))<.83*length:continue
            half=(np.array(sc['valid'].shape[::-1])-1)*sc['step']*.5
            if min(half-abs(delta))<8:continue
            arms=[]
            for k in nb['legs']:
                h=g['arms'][k];control=sc.get('companion_controls',{}).get(k,{})
                arm=dict(id=k,outbound_deg=h['bearing'],street=h['street'],
                        control=control.get('control','unknown'),context=control)
                arm.update(sc.get('companion_hints',{}).get(k,{}))
                arms.append(arm)
            found.append(dict(id=key,center=center,arms=arms,connector=pid,
                              back_arm=back,parent_arm=aid))
    return found if len(found)==1 else []


def local(sc,peer):
    """Recenter indexing on the nearest intact sample, no image resampling."""
    d=sc['step']
    u=np.rint((peer['center']-sc['center'])*[1/d,-1/d]).astype(int)
    center=np.asarray(sc['center'])+u*[d,-d]
    out=dict(sc,center=center,arms=peer['arms'],roads={'arms':{}})
    for key in ('valid','intensity','pavement','raw','aerial','search_only'):
        if key not in sc:continue
        src=sc[key]
        dst=np.zeros_like(src)
        dx,dy=u
        h,w=src.shape[:2]
        dst[max(-dy,0):min(h,h-dy),max(-dx,0):min(w,w-dx)]=src[max(dy,0):min(h,h+dy),max(dx,0):min(w,w+dx)]
        out[key]=dst
    return out


def _setback(sc,e):
    """Admit a measured set-back stripe only with separate aerial support.

    Curb distance is not itself a reason to extend the stripe across a
    parking space, bulb-out or unclassified pavement.
    """
    f=e['independent_stop']
    if ('alignment' not in sc or 'aerial' not in sc or
            f.get('mask_conflict') or f.get('offset_search') or
            f['coverage']<.90 or f['contrast']<.36 or f['fit_rms_ft']>.30 or
            not 5.<f['curb_gap_ft']<.5*e['length_ft'] or
            not .28<=(f.get('road_share') or 0)<=.74 or
            not f.get('longitudinal_contacts')):return False
    ridge=paint_transverse_evidence.measure(sc,[e],sc['alignment'])[e['id']]
    return (ridge['status']=='supported' and not ridge.get('nonunique_response',True)
            and ridge.get('visible_fraction',0)>=.75 and ridge.get('matched_fraction',0)>=.7
            and len(ridge.get('controls',[]))==2 and
            all(v['visible']>=.7*v['stations'] and v['matched']<=.15*v['stations'] for v in ridge['controls']))


def refine(sc,entities):
    """Use a graph-linked offset junction as a second search origin.

    All physical checks in paint_inbound run at the observed positions.
    Never grant a movement, move the first stop or discard a prior feature.
    """
    result=list(entities)
    checks=[]
    if sc.get('raw_road_context') is None:return result,checks
    for peer in context(sc):
        trial=local(sc,peer)
        candidates,logs=paint_inbound.recover(trial,result)
        by_arm={x['arm']:x for x in logs}
        for e in candidates:
            fit=e['independent_stop']
            # A strong straight stripe can continue beyond the frame. Require
            # room to examine termination at both ends on the ORIGINAL raster.
            half=(np.array(sc['valid'].shape[::-1])-1)*sc['step']*.5
            pts=np.array(e['geometry']['coordinates'][0])
            clearance=float(np.min(half-np.abs(pts-sc['center'])))
            by_arm[e['arm']]['raster_margin_ft']=round(clearance,3)
            if clearance<4 or fit['coverage']<.77 or fit['contrast']<.23 or (fit['curb_gap_ft']>5. and not _setback(sc,e)):
                by_arm[e['arm']].update(outcome='partial_extent' if clearance<4 else 'incomplete_companion_evidence')
                by_arm[e['arm']].pop('id',None)
                by_arm[e['arm']]['held_observation']=dict(geometry=e['geometry'],fit=fit,release_authorized=False)
                continue
            if fit['curb_gap_ft']>5.:
                e['flags'].append('open_curb_gap')
            e['companion_stop']=dict(node=peer['id'],origin=peer['center'].tolist(),
                    sample_origin=trial['center'].tolist(),parent=sc['id'],
                    connector=peer['connector'],release_authorized=False)
            e['flags']=list(dict.fromkeys(e['flags']+['split_junction','partial_window']))
            result.append(e)
        for item in logs:
            item.update(node=peer['id'],connector=peer['connector'],parent=sc['id'])
            checks.append(item)
    return result,checks
