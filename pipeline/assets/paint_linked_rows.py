"""Rescan visible adjoining legs in the same map frame, in US survey feet.

Use a single observation of an offset junction even where the through road
has been represented as a pair of graph nodes. No image stretching, row
extrapolation or non-pavement allowance. Bar axes are fitted to separate
profiles before the row is normalized. Keep every superseded interpretation.
"""
import numpy as np
import shapely as sh
from shapely.geometry import shape
from paint_pattern import identify
from paint_crossings import _Frame, _bars, _entity
from paint_bar_recovery import _mask
from paint_row_consensus import _obstacle
from paint_companion import context,local


def _fit(bars):
    if len(bars)<5:return
    q,lo,hi,w,tilt,c,coverage=np.asarray([[b[k] for b in bars]
        for k in ('q','lo','hi','width','tilt','contrast','coverage')])
    if (np.median(c)<.21 or np.min(c)<.115 or np.min(coverage)<.72 or
           abs(np.median(tilt))>.072 or np.percentile(abs(tilt),80)>.135):return
    pitch=np.median(np.diff(q))
    if not 3.55<=pitch<=7.45:return
    # Missing stations are permitted. Do not fill a dark interval.
    i=np.r_[0,np.cumsum(np.rint(np.diff(q)/pitch))]
    if np.max(np.diff(i))>2 or min(np.diff(i))<1 or i[-1]>1.3*len(bars):return
    pitch,phase=np.polyfit(i,q,1)
    axes=pitch*i+phase
    width=float(np.median(w))
    if (not 3.55<=pitch<=7.45 or not 1.25<=width<=min(.71*pitch,3.55)
            or np.max(np.abs(q-axes))>min(.17*pitch,.92) or
            max(abs(w-width))>.98):return
    x,y=np.triu_indices(len(q),1)
    wide=(y-x)>=max(2,.3*len(q))
    slope=np.median(np.r_[(lo[y]-lo[x])[wide]/(q[y]-q[x])[wide],
                           (hi[y]-hi[x])[wide]/(q[y]-q[x])[wide]])
    a,b=np.median(lo-q*slope),np.median(hi-q*slope)
    if abs(slope)>.78 or not 7<=b-a<=22:return
    if np.mean((abs(lo-q*slope-a)<1.8)&(abs(hi-q*slope-b)<1.8))<.70:return
    return axes,pitch,width,slope,a,b


def _frame(sc,peer,arm):
    # Paint near a flaring return can lie almost at the graph node.
    # Offset the *sampling* window only. Preserve the native cell spacing.
    b=np.deg2rad(arm['outbound_deg'])
    d=np.array([np.sin(b),np.cos(b)])
    return _Frame(local(sc,dict(peer,center=peer['center']-15*d)),arm)


def _row(sc,f,bars,peer):
    model=_fit(bars)
    if not model:return []
    axes,pitch,w,m,a,b=model
    layers,land=sc['raw_road_context']
    if land is None or any(k not in layers for k in ('curb','sidewalk','parcel')):return []
    out=[]
    for j,(q,sample) in enumerate(zip(axes,bars)):
        lo,hi=a+m*q,b+m*q
        if max(abs(lo-sample['lo']),abs(hi-sample['hi']))>2.05:
            if j not in (0,len(bars)-1):return []
            lo=max(lo,sample['lo']);hi=min(hi,sample['hi'])
        if hi-lo<5:return []
        corners=[(z+x*m,q+x) for z,x in ((lo,-w/2),(lo,w/2),(hi,w/2),(hi,-w/2))]
        e=_entity(f,'crosswalk_bar',corners,w,hi-lo,sample,'repeated_bars',
            pitch_ft=round(float(pitch),4),pitch_samples=len(bars)-1,
            flags=['adjacent_junction','ambiguous_class'],status='unresolved',
            release_authorized=False,linked_row=dict(node=peer['id'],source_node=sc['id'],
            connector=peer['connector'],raw_width_ft=round(float(sample['width']),3),
            raw_length_ft=round(float(sample['hi']-sample['lo']),3),
            raw_offset_ft=round(float(sample['q']-q),3),slope=round(float(m),5),
            short_terminal=bool(hi-lo<b-a-.5),release_authorized=False))
        poly=shape(e['geometry'])
        if (not poly.is_valid or not land.covers(poly) or
                any(poly.intersects(layers[k]) for k in ('curb','parcel','sidewalk')) or
                (_mask(sc,poly) or 0)<.94):return []
        if hi-lo<b-a-2 and poly.distance(layers['curb'])>3.5:return []
        out.append(e)
    if sh.LineString([shape(e['geometry']).centroid for e in out]).intersects(layers['curb']):return []
    identify(sc,out)
    return out


def _fragment(e,f,poly):
    """Reject actual lane stripes continuing through the proposed footprint."""
    if e['family']!='longitudinal' or e.get('release_authorized') or e.get('status') in ('verified','observed'):return False
    if e.get('pattern') not in ('solid','isolated'):return False
    geom=shape(e['geometry'])
    if geom.geom_type!='LineString' or geom.length>27:return False
    p=np.asarray(geom.coords)
    vector=p[-1]-p[0]
    if abs(vector@f.u)<.96*np.linalg.norm(vector):return False
    inside=geom.intersection(poly.buffer(.18)).length
    return inside>=max(7,.56*geom.length) and geom.length-inside<9.3


def refine(sc,entities):
    """Return the revised whole-scene drawing and a reversible change record."""
    results=list(entities);logs=[]
    for peer in context(sc):
        for arm in peer['arms']:
            key=arm['id']
            if key==peer['back_arm'] or any(e['arm']==key and e['family'].startswith('crosswalk') for e in results):continue
            f=_frame(sc,peer,arm)
            bars,_=_bars(f)
            if not bars:continue
            row=_row(sc,f,bars,peer)
            if not row:continue
            removed={}
            blocked=False
            obstacles=[_obstacle(e) for e in results]
            tree=sh.STRtree(obstacles)
            for e in row:
                poly=shape(e['geometry'])
                for k in tree.query(poly,predicate='intersects'):
                    earlier=results[k]
                    if earlier['arm']==peer['parent_arm'] and _fragment(earlier,f,poly):
                        removed[earlier['id']]=earlier
                    else:
                        blocked=True
            if blocked:continue
            results=[e for e in results if e['id'] not in removed]+row
            logs.append(dict(arm=key,ids=[e['id'] for e in row],superseded=list(removed.values()),
                pitch_ft=row[0]['pitch_ft'],release_authorized=False))
    return results,logs
