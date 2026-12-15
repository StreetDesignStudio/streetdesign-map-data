"""Fit measured strokes without moving a dash endpoint or filling a gap.

Coordinates are US survey feet. The screen is tied to the 0.4 ft image grid,
not an assertion of installed width or field accuracy. The original trace
remains in the record. Curvature requires coherent intermediate offsets.
"""
from collections import Counter
from math import atan,ceil,hypot,sin,cos,acos
import numpy as np
from scipy import ndimage as nd
import shapely as sh
from placement import require


def arc_points(start,end,bulge):
    """Tessellate the signed DXF circular arc for spatial products only."""
    a,b=np.asarray(start,float),np.asarray(end,float)
    mid=(a+b)/2
    chord=b-a
    length=hypot(*chord)
    require(length>0 and 0<abs(bulge)<.5,'Invalid longitudinal curve')
    center=mid+np.array([-chord[1],chord[0]])*(1-bulge**2)/(4*bulge)
    radius=length*(1+bulge**2)/(4*abs(bulge))
    sweep=4*atan(bulge)
    n=max(4,ceil(abs(sweep)/(2*acos(1-min(.002/radius,.5)))))
    x,y=a-center
    return [list(start)]+[[float(center[0]+x*cos(t)-y*sin(t)),float(center[1]+x*sin(t)+y*cos(t))]
                         for t in np.linspace(0,sweep,n+1)[1:-1]]+[list(end)]


def _fit(pts,d):
    if len(pts)<=2:return
    raw=sh.LineString(pts)
    ab=pts[-1]-pts[0];chord=hypot(*ab)
    if chord<4:return
    along=ab/chord;left=np.array([-along[1],along[0]])
    z=pts-pts[0];x=z@along;y=z@left
    if np.any(np.diff(x)<=0):return
    # Prefer the chord if even the largest lateral deviation is subpixel.
    if np.max(abs(y))<=.78*d:
        return [pts[0].tolist(),pts[-1].tolist()],'line',0.
    if len(x)>=5 and chord>=22:
        # Endpoint constrained circle. Fit signed midpoint displacement
        # from the measured offsets and reject an S-curve or an isolated kink.
        w=4*x/chord*(1-x/chord)
        sag=float(w@y/(w@w));bulge=-2*sag/chord
        coherent=np.sign(sag)*y
        if (.018<abs(bulge)<.19 and abs(sag)>1.35*d and
            all(np.any((x>=lo*chord)&(x<hi*chord)&(coherent>.28*abs(sag)))
                for lo,hi in ((.08,.40),(.40,.60),(.60,.92)))):
            curve=arc_points(pts[0],pts[-1],bulge)
            if raw.hausdorff_distance(sh.LineString(curve))<=.88*d:
                return curve,'arc',bulge
    # Keep real transitions and bends. Only remove jitter below one cell.
    simple=raw.simplify(.81*d,preserve_topology=True)
    if len(simple.coords)<len(pts):
        return [list(p) for p in simple.coords],'polyline',0.


def _samples(line,d):
    positions=np.linspace(0,line.length,int(ceil(line.length/d))+1)
    return sh.get_coordinates(sh.line_interpolate_point(line,positions))


def _signal(scene,path):
    d=scene['step']
    points=_samples(path,d*.75)
    delta=points-scene['center']
    y,x=(np.array(scene['valid'].shape)-1)*.5
    rc=[y-delta[:,1]/d,x+delta[:,0]/d]
    if not nd.map_coordinates(scene['pavement']&scene['valid'],rc,order=0).all():return
    values=nd.map_coordinates(scene['intensity'],rc,order=1)
    if not np.isfinite(values).all():return
    return float(np.mean(values)),float(np.mean(values>=.40))


def regularize(scene,events,crossings):
    geometries=[sh.geometry.shape(e['geometry']) for e in events+crossings]
    if not geometries:return
    idx=sh.STRtree(geometries)
    d=float(scene['step'])
    for i,e in enumerate(events):
        if e['family']!='longitudinal':continue
        original=e['geometry']['coordinates'];path=geometries[i]
        chosen=_fit(np.asarray(original,float),d)
        if chosen is None:continue
        coords,kind,bulge=chosen
        proposed=sh.LineString(coords)
        delta=proposed.hausdorff_distance(path)
        if delta>.9*d or not proposed.is_simple:continue
        # Do not create a new contact or silently collapse a neighboring pair.
        others=[int(k) for k in idx.query(proposed.buffer(2*d)) if k!=i]
        if any(proposed.distance(geometries[k])<min(.55,path.distance(geometries[k]))-1e-5
               or proposed.intersects(geometries[k]) for k in others):continue
        before=_signal(scene,path);after=_signal(scene,proposed)
        if not before or not after or after[0]+.035<before[0] or after[1]+.04<before[1]:continue
        # Check both directions at subcell spacing. No local detour across a gap.
        a=_samples(path,d*.5);b=_samples(proposed,d*.5)
        if max(np.max(sh.distance(sh.points(a),proposed)),np.max(sh.distance(sh.points(b),path)))>.9*d:
            continue
        e['fit']=dict(kind=kind,bulge=bulge,trace_ft=original,max_change_ft=round(delta,5),
                      original_length_ft=e['length_ft'],source_response=round(before[0],5),
                      fitted_response=round(after[0],5),release_authorized=False)
        e['geometry']=dict(type='LineString',coordinates=coords)
        e['length_ft']=round(proposed.length,3)
        geometries[i]=proposed


def totals(entities):
    lines=[e for e in entities if e['family']=='longitudinal']
    fits=[x['fit'] for x in lines if x.get('fit')]
    return dict(forms=dict(Counter(f['kind'] for f in fits)),longitudinal=len(lines),
        source_vertices=sum(len(e.get('fit',{}).get('trace_ft',e['geometry']['coordinates'])) for e in lines),
        cad_vertices=sum(2 if e.get('fit',{}).get('bulge') else len(e['geometry']['coordinates']) for e in lines),
        greatest_fit_change_ft=max((f['max_change_ft'] for f in fits),default=0.),
        width_unconfirmed=sum(e.get('width_basis')=='apparent_raster_width' for e in lines))
