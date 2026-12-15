"""Recover displaced transverse ridges while retaining their ambiguity.

A surviving crosswalk or explicit stop record can focus a second search.
Neither supplies an endpoint. Distances here are historical image screening
parameters in US survey feet, not specifications or control assignments.
"""
import re
import numpy as np
from scipy.ndimage import map_coordinates
from shapely.geometry import shape
from paint_crossings import _Frame, _line_entity, _line_fit, _transverse, _runs
from paint_limits import _cue, _footprint, _paired


def _stop_station(arm):
    ext = arm.get('external') or {}
    if _cue(arm) != 'external_stop':
        return
    st = [x['along_ft'] for x in (ext.get('control_observations') or [])
          if x.get('kind') == 'stop' and x.get('applicable') is True
          and isinstance(x.get('along_ft'), (int, float)) and 12 < x['along_ft'] < 95]
    if len(st) == 1:
        return st[0]


def _edge(f, items):
    """Fit the outward face of ONE coherent crossing, using its endpoints."""
    if not items or len({e['group'] for e in items}) != 1:
        return
    points = []
    for e in items:
        if {'channel_fit','arm_assignment_needs_review','split_approach_fit'}.intersection(e.get('flags', [])):
            return
        p = np.array(e['geometry']['coordinates'][0][:-1]) - f.center
        if e['family'] == 'crosswalk_edge':
            continue
        near = p[(p@f.u).argsort()[-2:]].mean(axis=0)
        points.append([near@f.v, near@f.u])
    edges = [e for e in items if e['family']=='crosswalk_edge']
    if len(edges)==2:
        polys = [np.array(e['geometry']['coordinates'][0][:-1])-f.center for e in edges]
        poly = max(polys, key=lambda p: np.mean(p@f.u))
        idx = (poly@f.v).argsort()
        points = [[np.mean(p@f.v), np.mean(p@f.u)] for p in (poly[idx[:2]], poly[idx[2:]])]
    elif len(points) < 4:
        return
    x,y = np.asarray(points).T
    if np.ptp(x)<15:
        return
    m,b = np.polyfit(x,y,1)
    if abs(m)>.52 or np.median(abs(y-b-m*x))>1.4:
        return
    return m,b,x.min(),x.max()


def _trim(f, ln):
    """Remove unsupported tails on ridges touching a divider or a bright patch.

    Require a continuous bright core. Two-sided contrast can be lost locally
    at lane stripe contacts, but a gap in the return cannot be interpolated.
    """
    q = f.q[(f.q>=ln['a']) & (f.q<=ln['b'])]
    z = (ln['s']+ln['m']*q)[None,:]+np.array([-2.,0.,2.])[:,None]
    rc = [z/f.d, np.broadcast_to(q/f.d+f.mid,z.shape)]
    left,core,right = map_coordinates(f.A,rc,order=1)
    good = (core>=.58) & (core-.5*(left+right)>.09)
    dual = core-np.maximum(left,right)>.11
    for inds in _runs(good, f.px(1.2)):
        a,b = inds[0],inds[-1]
        if q[b]-q[a]<7.6 or len(inds)<.79*(b-a+1) or dual[a:b+1].mean()<.53:
            continue
        if np.min(core[a:b+1])<.39:
            continue
        part = dict(ln, a=q[a], b=q[b], coverage=len(inds)/(b-a+1),
                    mean=np.mean((core-.5*(left+right))[a:b+1]))
        if _line_fit(f,part) and .95<part['width']<2.85 and part['mean']>.185:
            yield part


def _context(ln,road,edge,station,tracks):
    a,b,m = ln['a'],ln['b'],ln['m']
    s = ln['s']+m*(a+b)/2
    if not 15<=s<=96 or abs(m)>.58:
        return
    sec = min(road.get('sections', []), key=lambda r: abs(r['station_ft']-s), default=None)
    if not sec or abs(sec['station_ft']-s)>6:
        sec = road
    width = sec.get('width_ft')
    center = sec.get('center_right_ft') or 0.
    if width and (width<19 or b-a>.84*width or a>center-5 or b>center+3):
        return
    if b<center-(13 if edge is not None else 9) or (a+b)/2>center-3:
        return
    if sec.get('intervals_ft') and not any(lo-1<=a and b<=hi+1 for lo,hi in sec['intervals_ft']):
        return
    # Mapped sign/control points can be lateral to the ridge. Compare
    # against its actual station extent, with an additional centroid bound.
    delta = None
    if station is not None:
        if abs(s-station)>14:
            return
        delta = max(0.,abs(s-station)-abs(m)*(b-a)/2)
    gap = None
    if edge is not None:
        em,es,lo,hi = edge
        if not width or abs(em-m)>.28 or min(b,hi)-max(a,lo)<1.2:
            return
        gaps = [ln['s']-es+(m-em)*x for x in [a,b]]
        if min(gaps)<2.3 or max(gaps)>19:
            return
        gap = [round(float(v),3) for v in gaps]
    else:
        # An isolated line needs a matching, directional stop observation.
        # Without a measured section, allow only a tightly localized partial fit.
        if delta is None or delta>9 or ln['dual']<.7 or ln['coverage']<.72:
            return
        if not width and (abs(s-station)>4 or a< -17 or b>1 or ln['dual']<.8):
            return
    ids = [t['id'] for t in tracks if any(-1<=st-s<=16 and 7.5<=w<=15 and
           min(q+w/2,b)-max(q-w/2,a)>=.70*w for st,q,w in t['samples'])]
    return dict(station_ft=round(float(s),3), track_ids=ids, road_width_ft=width,
                crossing_gaps_ft=gap, stop_delta_ft=None if delta is None else round(float(delta),3))


def recover(scene, entities, traces):
    """Run after lane interpretation. These candidates cannot authorize a movement."""
    occupied = [shape(e['geometry']) for e in entities]
    out = []
    for arm in sorted(scene['arms'], key=lambda x:x['id']):
        key = arm['id']
        cue = _cue(arm)
        ext = arm.get('external') or {}
        if (not cue or ext.get('highway') in ('service','footway','cycleway','path')
                or re.search(r'\b(?:alley|aly|driveway|service road)\b',arm.get('street') or '',re.I)):
            continue
        items = [e for e in entities if e['arm']==key]
        if any(e['family']=='limit_line' for e in items):
            continue
        crossing = [e for e in items if e['family'] in ('crosswalk_bar','crosswalk_edge')]
        station = _stop_station(arm)
        if not crossing and station is None:
            continue
        f = _Frame(scene,arm)
        edge = _edge(f,crossing)
        if crossing and edge is None:
            continue
        road = scene.get('roads',{}).get('arms',{}).get(key,{})
        tracks = traces.get(key,{}).get('tracks',[])
        ridges = [ln for ln in _transverse(f) if ln['coverage']>=.56 and ln['mean']>.14 and _line_fit(f,ln)]
        candidates = []
        for ln in ridges:
            if ln['dual']<.49 or ln['mean']<.18 or ln['coverage']<.67:
                continue
            # At a crossing the underlying paired faces are already
            # accounted for. Reject a second pair beyond its outward face.
            if any(p is not ln and _paired(ln,p) and
                   (not crossing or p['s']-edge[1]+(p['m']-edge[0])*(p['a']+p['b'])/2>2.3)
                   for p in ridges):
                continue
            for part in _trim(f,ln):
                fit = _footprint(scene,f,part)
                if not fit:
                    continue
                ctx = _context(fit,road,edge,station,tracks)
                if not ctx:
                    continue
                row = _line_entity(f,fit,'limit_line','offset_transverse')
                geom = shape(row['geometry'])
                if any(geom.intersects(g) and (geom.intersection(g).area>0 or geom.crosses(g))
                       for g in occupied):
                    continue
                flags = ['limit_recovery','ambiguous_class']
                if ctx['road_width_ft'] is None:
                    flags.append('unresolved_road_extent')
                trimmed = [round(float(abs(fit[k]-ln[k])),3) for k in ('a','b')]
                if max(trimmed)>1.2:
                    flags.append('partial')
                row.update(ctx, group=key+'/offset_transverse',control_cue=cue,
                           trimmed_ends_ft=trimmed, flags=flags,status='unresolved',release_authorized=False)
                candidates.append((row,geom))
        if len(candidates)==1:
            out.extend(candidates)
    return [row for row,g in out if not any(g.distance(h)<2 for _,h in out if h is not g)]
