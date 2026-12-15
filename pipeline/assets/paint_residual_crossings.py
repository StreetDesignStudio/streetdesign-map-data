"""Private, evidence-only search for repeated paint missed by approach scans.

Fit to the observed image first. The road graph can veto or label a result,
but cannot generate bars or bridge missing pixels. The axis of a painted
stripe is undirected, and supplies no evidence about permitted movements.
"""
from hashlib import sha256

import numpy as np
from scipy import ndimage as nd
from shapely.geometry import Polygon, shape


def _angle(a, b):
    return (a-b+90) % 180-90


def _axis(angle):
    rad = np.radians(angle)
    return np.array([np.sin(rad), np.cos(rad)])


def _point(row):
    return np.asarray(row['geometry']['coordinates'][0][:-1]).mean(axis=0)


class _Raster:
    def __init__(self, scene):
        self.d = scene['step']
        self.center = np.asarray(scene['center'])
        raw = np.asarray(scene.get('raw',scene['intensity']),np.float32)
        self.origin = (np.array(raw.shape[::-1])-1)*.5
        self.mask = scene['valid'] & scene['pavement'] & np.isfinite(raw)
        if not self.mask.any():
            return
        # Raw returns retain detail that clips on a bright concrete road.
        low,high = np.percentile(raw[self.mask],[15,99.5])
        scale = max(high-low,12000. if 'raw' in scene else .55)
        signal = np.clip((raw-low)/scale,0,1.20)
        signal = np.where(self.mask,signal,0.)
        self.a = nd.gaussian_filter(signal,.25/self.d)
        self.diff = self.a-nd.gaussian_filter(self.a,2.4/self.d)

    def sample(self,xy):
        index = self.origin+xy*[1/self.d,-1/self.d]
        rc = [index[...,1],index[...,0]]
        values = nd.map_coordinates(self.a,rc,order=1)
        valid = nd.map_coordinates(self.mask,rc,order=0)
        return values,valid


def _components(grid):
    """Extract oriented compact bright components at multiple intensity levels."""
    d = grid.d
    for binary in (grid.a>.84, grid.a>.69, (grid.a>.48)&(grid.diff>.135)):
        labels,_ = nd.label(binary & grid.mask)
        for k,region in enumerate(nd.find_objects(labels),1):
            side = max(r.stop-r.start for r in region)*d
            if not 4.5<=side<=25:
                continue
            y,x = np.where(labels[region]==k)
            if not 5<len(y)*d*d<85:
                continue
            ij = np.column_stack((x+region[1].start,y+region[0].start))
            cloud = (ij-grid.origin)*[d,-d]
            center = cloud.mean(axis=0)
            if not 6<np.linalg.norm(center)<149:
                continue
            _,axes = np.linalg.eigh(np.cov(cloud.T))
            pq = (cloud-center)@axes
            low,high = np.percentile(pq,[1,99],axis=0)
            width,length = high-low+d
            if not .65<width<4.4 or not 6.<length<23 or length<2.9*width:
                continue
            if len(y)*d*d<.45*width*length:
                continue
            center = center+axes@((low+high)*.5)
            angle = np.degrees(np.arctan2(*axes[:,1]))%180
            yield center,angle,length,width


def _stroke(grid,center,angle,length,width):
    # Transverse half-response width from individually observed cross sections.
    axis = _axis(angle)
    lateral = _axis(angle+90)
    offsets = np.linspace(-2.4,2.4,25)
    stations = np.arange(-.40*length,.40*length,grid.d)
    xy = center+stations[:,None,None]*axis+offsets[None,:,None]*lateral
    z,ok = grid.sample(xy)
    # Curb boundaries and missing samples cannot provide dark pavement evidence.
    margin = next((m for m in (0,2,4) if ok[:,m:25-m].all(axis=1).mean()>=.7),0)
    dark = np.maximum(z[:,margin],z[:,24-margin])
    contrast = z[:,12]-dark
    active = ok[:,margin:25-margin].all(axis=1)&(contrast>.095)&(z[:,12]>.47)
    if active.mean()<.50 or np.sum(active)<8:
        return
    z = np.median(z[active],axis=0)
    cut = .5*(z[12]+.5*(z[margin]+z[24-margin]))
    above = np.flatnonzero(z>=cut)
    width = (above[-1]-above[0]+1)*.2
    if not 1.15<=width<=3.65:
        return
    center += np.mean(offsets[above])*lateral
    # Bound longitudinal support. Restrict the fitted endpoints to the
    # connected patch instead of extending a short stripe to the group mean.
    xy = center+np.linspace(-.46,.46,19)[:,None,None]*length*axis
    xy = xy+np.array([-.30,0.,.30])[None,:,None]*width*lateral
    interior,valid = grid.sample(xy)
    if valid.mean()<.98 or (interior>.43).mean()<.82:
        return
    corners = [center+grid.center+x*axis*length/2+y*lateral*width/2
               for x,y in ((-1,-1),(-1,1),(1,1),(1,-1))]
    contact = float(np.median(contrast[active]))
    support = float(active.mean())
    return dict(center=center,angle=angle,length=length,width=width,
                polygon=Polygon(corners),contrast=contact,support=support,
                weight=support*min(.50,contact)*np.sqrt(length))


def _strokes(grid):
    if not grid.mask.any():
        return []
    found = []
    for args in _components(grid):
        stroke = _stroke(grid,*args)
        if stroke:
            found.append(stroke)
    kept=[]
    for item in sorted(found,key=lambda e:-e['weight']):
        if not any(np.linalg.norm(e['center']-item['center'])<3 or
                   e['polygon'].intersects(item['polygon']) for e in kept):
            kept.append(item)
    return kept


def _candidates(strokes):
    """Generate hypotheses from two actual neighbors. Require a third return.

    A larger gap is permitted only between independently observed pairs.
    Use the measured inter-bar distances for pitch, not missing slots.
    """
    if len(strokes)<3:
        return
    points = np.stack([e['center'] for e in strokes])
    angles = np.array([e['angle'] for e in strokes])
    lengths = np.array([e['length'] for e in strokes])
    widths = np.array([e['width'] for e in strokes])
    seen=set()
    for i,origin in enumerate(points):
        axis=_axis(angles[i])
        q=(points-origin)@_axis(angles[i]+90)
        s=(points-origin)@axis
        compatible = (abs(_angle(angles,angles[i]))<=8)&(abs(q)<=58)
        compatible &= (abs(lengths-lengths[i])<.38*lengths[i])&(abs(widths-widths[i])<1.0)
        for j in np.flatnonzero(compatible&(q>=3.35)&(q<=7.6)&(abs(s)<1.15*q)):
            # An arm bearing is deliberately absent from the grouping step.
            pitch=q[j]
            slope=s[j]/pitch
            normal=np.abs(s-q*slope)
            possible=compatible&(normal<2.4+.13*abs(q))
            periodic=np.abs(q-np.rint(q/pitch)*pitch)<=np.minimum(1.5,.17*pitch+.04*abs(q))
            ids=np.flatnonzero(possible&periodic)
            order=ids[np.argsort(q[ids])]
            for group in np.split(order,np.flatnonzero(np.diff(q[order])>3.4*pitch)+1):
                if len(group)<3 or i not in group or j not in group:
                    continue
                key=tuple(sorted(group))
                if key in seen:
                    continue
                seen.add(key)
                axis_deg = angles[i]+np.median(_angle(angles[group],angles[i]))
                across = points[group]@_axis(axis_deg+90)
                along = points[group]@_axis(axis_deg)
                gaps = np.diff(across)
                near = abs(gaps-pitch)<.25*pitch
                if not (near[0] and near[-1] and near.sum()>=2):
                    continue
                if np.any((~near[1:])&(~near[:-1])):
                    continue
                repeat=np.median(gaps[near])
                if np.any(abs(gaps-repeat*np.rint(gaps/repeat))>.23*repeat):
                    continue
                fit=np.polyfit(across,along,1)
                if abs(fit[0])>1.15 or np.max(abs(np.polyval(fit,across)-along))>2.7:
                    continue
                if np.median(lengths[group])<8. or np.ptp(lengths[group])>.53*np.median(lengths[group]):
                    continue
                members=[strokes[g] for g in group]
                if np.median([e['contrast'] for e in members])<.21:
                    continue
                if len(members)==3 and (np.ptp(gaps)>.17*repeat or
                        np.median([e['support'] for e in members])<.72):
                    continue
                yield dict(strokes=members,angle=axis_deg,center=points[group].mean(axis=0),
                           pitch=repeat,samples=int(near.sum()),
                           weight=sum(e['weight'] for e in members))


def _associate(scene,candidate):
    center=candidate['center']
    radial=np.degrees(np.arctan2(*center))
    options=[]
    # Use a 100 ft approach window. A five-or-more-arm intersection may
    # have a second, more distant island crossing within a 140 ft
    # station. Both windows are search limits, not placement dimensions.
    for arm in scene['arms']:
        heading=arm['outbound_deg']
        station=center@_axis(heading)
        lateral=center@_axis(heading+90)
        difference=abs((radial-heading+180)%360-180)
        if not 10<=station<=(140 if len(scene['arms'])>=5 else 100):
            continue
        if abs(lateral)>28 or difference>31 or abs(_angle(candidate['angle'],heading))>32:
            continue
        options.append((difference,arm['id'],station,lateral,heading))
    if not options:
        return
    options.sort()
    if len(options)>1 and options[1][0]-options[0][0]<4.:
        return  # unresolved fork, no defensible unique association
    return options[0]


def _clear(group,old_shapes,old_centers):
    # A partial segment of the same crossing may not overlap any accepted
    # polygon. Reject continuations within two pitches of an existing bar.
    if old_centers:
        previous=np.asarray(old_centers)
        axis=_axis(group['angle'])
        lateral=_axis(group['angle']+90)
        for stroke in group['strokes']:
            delta=previous-stroke['center']
            if np.any((abs(delta@axis)<.50*stroke['length'])&
                      (abs(delta@lateral)<2.1*group['pitch'])):
                return False
    for stroke in group['strokes']:
        g=stroke['polygon']
        if any(g.intersects(o) and g.intersection(o).area>.08*g.area for o in old_shapes):
            return False
        if any(np.linalg.norm(stroke['center']-c)<3. for c in old_centers):
            return False
    return True


def detect(scene,existing):
    """Find additional provisional crossing bars. Existing entities are read-only."""
    if not scene['arms']:
        return []
    grid=_Raster(scene)
    strokes=_strokes(grid)
    used = [e for e in existing if e['family'] in ('crosswalk_bar','crosswalk_edge','limit_line')]
    old_shapes=[shape(e['geometry']) for e in used]
    old_centers=[_point(e)-grid.center for e in used if e['family']=='crosswalk_bar']
    groups=sorted(_candidates(strokes),key=lambda t:-t['weight'])
    result=[]
    for g in groups:
        association=_associate(scene,g)
        if not association or not _clear(g,old_shapes,old_centers):
            continue
        _,arm,station,lateral,heading=association
        # The identity is independent of discovery order.
        position = grid.center+g['center']
        token = sha256(f"{position[0]:.2f},{position[1]:.2f}".encode()).hexdigest()[:12]
        group=f"{arm}/residual-{token}"
        for st in g['strokes']:
            confidence=min(.78,.55*st['support']+.35*st['contrast'])
            result.append(dict(family='crosswalk_bar',arm=arm,group=group,
                pattern='repeated_bars',color='unknown',confidence=round(float(confidence),3),
                support_fraction=round(st['support'],3),observed_contrast=round(st['contrast'],3),
                width_ft=round(float(st['width']),3),length_ft=round(float(st['length']),3),
                pitch_ft=round(float(g['pitch']),3),pitch_samples=g['samples'],
                geometry=dict(type='Polygon',coordinates=[list(map(list,st['polygon'].exterior.coords))]),
                search_rotation_deg=round(float(_angle(g['angle'],heading)),3),
                station_ft=round(float(station),2),lateral_ft=round(float(lateral),2),
                flags=['residual_crossing_fit','arm_assignment_needs_review']))
            old_shapes.append(st['polygon'])
            old_centers.append(st['center'])
    return result


def competing(lines,bars):
    """Flag a single stroke tracking the interior of a bar.

    A transverse crossing through several bars does not qualify on summed
    intersection alone. Keep the individual earlier fits for private replay.
    """
    footprints=[(shape(b['geometry']),b['group']) for b in bars if b['family']=='crosswalk_bar']
    if not footprints:return []
    conflicts=[]
    for item in lines:
        if item['family']!='longitudinal':continue
        g=shape(item['geometry'])
        if g.length==0:continue
        lengths=[(g.intersection(b).length,key) for b,key in footprints if g.intersects(b)]
        if not lengths:continue
        length,group=max(lengths)
        if length>=5 and length/g.length>=.4:
            conflicts.append(dict(prior=item,bar_group=group,inside_ft=round(length,3),
                 fraction=round(length/g.length,4),status='competing_interpretation',release_authorized=False))
    return conflicts
