"""Supplemental transverse candidates away from recovered crosswalk groups.

A directional stop record or signal context opens a search only. Neither
proves a stop position, movement, marking class or installation. All local
contrast and dimensional thresholds are screening parameters in survey feet.
"""
import numpy as np
from scipy.ndimage import map_coordinates
from shapely.geometry import shape

from paint_crossings import _Frame, _line_entity, _line_fit, _transverse


def _cue(arm):
    control=arm.get('control')
    if control in ('mixed','yield'):
        return
    external=arm.get('external') or {}
    if external.get('matched') is True or external.get('status')=='matched':
        value=external.get('control_in')
        if (external.get('inbound') is False or 'contradictory_controls' in external.get('flags',[])
                or value in ('yield','uncontrolled')):
            return
        if value in ('stop','signal'):
            return 'external_'+value
    if control=='stop':
        return 'stop'
    if (arm.get('signal_support') or {}).get('status')=='far_side_support':
        return 'far_side_support'
    if control=='signal_context':
        return 'signal_context'


def _support(scene,f,line):
    """Check the footprint including end caps against both unwarped masks."""
    q=np.linspace(line['a']-.5*f.d,line['b']+.5*f.d,f.px(2*(line['b']-line['a']))+3)
    z=np.linspace(-.5,.5,f.px(2*line['width'])+2)[:,None]*line['width']
    s=line['s']+line['m']*q+z
    r,c=(np.array(scene['valid'].shape)-1)/2
    rc=[r-(s*f.u[1]+q*f.v[1])/f.d,c+(s*f.u[0]+q*f.v[0])/f.d]
    ok=np.ones(len(q),bool)
    for k in ('valid','pavement'):
        ok &= map_coordinates(scene[k],rc,order=0,mode='constant',cval=0).all(axis=0)
    return q,ok


def _footprint(scene,f,line):
    """Trim only clipped end pixels. Never bridge a masked interior or extend a fit."""
    q,ok=_support(scene,f,line)
    if ok.all():
        return line
    keep=np.flatnonzero(ok)
    if not len(keep) or np.any(np.diff(keep)>1):
        return
    start,end=q[keep[0]],q[keep[-1]]
    if max(start-q[0],q[-1]-end)>1.2 or end-start<8+f.d:
        return
    short=dict(line,a=start+.5*f.d,b=end-.5*f.d)
    if _support(scene,f,short)[1].all():
        return short


def _context(line,road,tracks):
    a,b=line['a'],line['b']
    mid=(a+b)/2
    station=line['s']+mid*line['m']
    if not 10<=station<=86:
        return
    # Only actual paired observations on the approach side can support a lane.
    lanes=[tr['id'] for tr in tracks if any(station-2<=s<=station+22 and
        min(q+w/2,b)-max(q-w/2,a)>=.70*w and 7.5<=w<=15 for s,q,w in tr['samples'])]
    nearest=min(road.get('sections',[]),key=lambda r:abs(r['station_ft']-station),default=None)
    if nearest and abs(nearest['station_ft']-station)<=8 and nearest.get('intervals_ft'):
        if not any(lo-1<=a and b<=hi+1 for lo,hi in nearest['intervals_ft']):
            return
        width=nearest.get('width_ft') or sum(hi-lo for lo,hi in nearest['intervals_ft'])
        center=nearest.get('center_right_ft',road.get('center_right_ft',0))
    else:
        width=road.get('width_ft')
        center=road.get('center_right_ft')
    # The incoming side is a search cue only. Displaced, full-width, skewed
    # or one-way layouts without corroborating lane space stay unresolved.
    center=center or 0.
    if width and (b-a>.70*width or mid<center-width/2 or mid>center+width/2):
        return
    if not lanes and (not width or mid>center-3 or b>center+3 or abs(line['m'])>.30):
        return
    return dict(road_width_ft=width,track_ids=lanes,station_ft=round(float(station),3))


def _paired(line,other):
    left=max(line['a'],other['a'])
    right=min(line['b'],other['b'])
    if right-left<.45*min(r['b']-r['a'] for r in (line,other)):
        return False
    gap=abs(line['s']-other['s']+(line['m']-other['m'])*(left+right)/2)
    return abs(line['m']-other['m'])<.17 and 1.5<gap<25


def detect(scene,existing,tracks):
    """Return only ambiguous, directly supported transverse footprints."""
    prior=[e for e in existing if e['family'] in ('crosswalk_bar','crosswalk_edge','limit_line')]
    taken={e['arm'] for e in prior}
    occupied=[shape(e['geometry']) for e in prior]
    possible=[]
    for arm in sorted(scene['arms'],key=lambda a:a['id']):
        key=arm['id']
        cue=_cue(arm)
        if not cue or key in taken:
            continue
        road=scene.get('roads',{}).get('arms',{}).get(key,{})
        lanes=tracks.get(key,{}).get('tracks',[])
        f=_Frame(scene,arm)
        ridges=[ln for ln in _transverse(f) if ln['coverage']>=.56 and ln['mean']>.145 and _line_fit(f,ln)]
        found=[]
        for ln in ridges:
            if (ln['dual']<.76 or ln['coverage']<.82 or ln['mean']<.20 or
                    not .68<ln['width']<2.7 or any(_paired(ln,p) for p in ridges if p is not ln)):
                continue
            endpoints=ln['a'],ln['b']
            ln=_footprint(scene,f,ln)
            if not ln:
                continue
            ctx=_context(ln,road,lanes)
            if not ctx:
                continue
            entity=_line_entity(f,ln,'limit_line','standalone_transverse')
            geom=shape(entity['geometry'])
            if any(geom.distance(g)<2 for g in occupied):
                continue
            trimmed=[round(float(abs(ln[k]-v)),3) for k,v in zip(('a','b'),endpoints)]
            entity.update(ctx,group=key+'/standalone_transverse',control_cue=cue,trimmed_ends_ft=trimmed,
                          flags=['ambiguous_class'],release_authorized=False)
            found.append((entity,geom))
        if len(found)==1:
            possible.extend(found)
    # Discard ambiguous ownership rather than assigning by iteration order.
    return [e for e,g in possible if not any(g.distance(h)<2 for _,h in possible if h is not g)]
