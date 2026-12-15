"""Remeasure missing ladder rows in the local frame of a visible limit line.

A stop stripe supplies an anchor only. The existing intensity detector must
see each transverse row member and both common cut edges. No empty slots
are synthesized. Units are US survey feet.
"""
import numpy as np
import shapely as sh
from paint_bar_recovery import _mask
from paint_crossings import _Frame, _bars, _entity
from paint_pattern import identify
from paint_row_consensus import _obstacle
from paint_stop_context import _frame


def _fit(scene,arm,stop,tree):
    measured=dict(stop,geometry=stop.get('curb_fit',{}).get('prior_geometry',stop['geometry']))
    base=_frame(arm,measured)
    if not base:return []
    mid,x,n,span,width,*_=base
    # Search locally, relative to the observed paint, even on offset side roads.
    heading=float(np.degrees(np.arctan2(n[0],n[1])))
    f=_Frame(scene,dict(arm,outbound_deg=heading),mid-scene['center']-12*n)
    bars,_=_bars(f)
    if len(bars)<5:return []
    q,lo,hi,w,tilt=np.asarray([[b[k] for b in bars] for k in
                               ('q','lo','hi','width','tilt')])
    idx=np.arange(len(q))
    pitch,phase=np.polyfit(idx,q,1)
    axes=phase+pitch*idx
    common_width=float(np.median(w))
    if not (3.5<=pitch<=7.5 and 1.25<=common_width<=min(3.5,.72*pitch)
            and max(abs(axes-q))<.42 and max(abs(w-common_width))<.5
            and max(abs(tilt))<.11 and abs(np.median(tilt))<.035):return []
    if min(b['coverage'] for b in bars)<.8 or min(b['contrast'] for b in bars)<.19:return []
    if min(span/2,max(q))-max(-span/2,min(q))<min(.55*span,9):return []
    # Reject weak shared faces and pronounced skew. Keep shortened terminal
    # bars rather than extending the projected row through a return.
    a,b=float(np.median(lo)),float(np.median(hi))
    gap=float((mid-n*(width/2)-np.asarray(f.world(b,0)))@n)
    if not (1.5<gap<9 and 7<b-a<22 and
            np.sum((abs(lo-a)<.95)&(abs(hi-b)<.95))>=max(4,.65*len(bars))):return []
    layers,land=scene['raw_road_context']
    out=[]
    for j,(pos,sample) in enumerate(zip(axes,bars)):
        u,v=a,b
        if abs(lo[j]-a)>.95 or abs(hi[j]-b)>.95:
            if j not in (0,len(bars)-1):return []
            u=max(a,float(lo[j]));v=min(b,float(hi[j]))
        if v-u<5:return []
        left,right=pos-common_width/2,pos+common_width/2
        evidence=dict(stop_id=stop['id'],pitch_ft=round(float(pitch),4),
            common_length_ft=round(b-a,3),clear_gap_ft=round(gap,3),
            measured_count=len(bars),observed_span_ft=round(float(hi[j]-lo[j]),3),
            center_adjustment_ft=round(float(pos-q[j]),4),release_authorized=False)
        e=_entity(f,'crosswalk_bar',[(u,left),(u,right),(v,right),(v,left)],
            common_width,v-u,sample,'repeated_bars',pitch_ft=evidence['pitch_ft'],
            pitch_samples=len(bars)-1,stop_crossing=evidence,release_authorized=False,
            flags=['stop_anchored_crossing','ambiguous_class'],status='unresolved')
        g=sh.geometry.shape(e['geometry'])
        if (not land.covers(g) or any(g.intersects(layers[k]) for k in ('curb','parcel','sidewalk'))
                or tree.query(g,predicate='intersects').size or (_mask(scene,g) or 0.)<.999):return []
        if v-u<b-a-.95 and g.distance(layers['curb'])>2.5:return []
        out.append(e)
    if sh.LineString([f.world((a+b)/2,z) for z in axes]).intersects(layers['curb']):return []
    identify(scene,out)
    return out


def recover(scene,entities):
    """Return new, unresolved measurements and their stop-to-row association."""
    layers,land=scene.get('raw_road_context',({},None))
    if land is None or not {'curb','parcel','sidewalk'}<=layers.keys():return [],[]
    if layers['curb'].is_empty or 'intensity' not in scene:return [],[]
    arms={a['id']:a for a in scene['arms']}
    covered={e['arm'] for e in entities if e['family'].startswith('crosswalk')}
    out=[];checks=[]
    for stop in entities:
        arm=stop['arm']
        if (stop['family']!='limit_line' or arm in covered or arm not in arms or
            stop.get('status') in ('inferred','contradicted') or not stop.get('id')):continue
        tree=sh.STRtree([_obstacle(e) for e in entities+out])
        bars=_fit(scene,arms[arm],stop,tree)
        checks.append(dict(arm=arm,stop_id=stop['id'],ids=[e['id'] for e in bars],
                          outcome='measured' if bars else 'unresolved',release_authorized=False))
        if bars:
            covered.add(arm)
            out.extend(bars)
    return out,checks
