"""Do fixed crosswalk and stop-bar footprints also carry an aerial ridge?

Screen at native resolution, with both flanks and two displaced comparisons.
An adjacent bar can validly support a displaced probe. Neither an unmatched
control nor a plausible response proves the traffic use, width or presence.
"""
import numpy as np
import paint_thin
from placement import require

FAMILIES=('limit_line','crosswalk_bar','crosswalk_edge')


def axis(feature):
    """Midpoints of opposite short ends. Never rotate to a nearby bright edge."""
    g=feature['geometry']
    if g['type']!='Polygon' or len(g['coordinates'])!=1:return None
    p=np.asarray(g['coordinates'][0],float)
    if p.shape!=(5,2) or not np.isfinite(p).all() or not np.array_equal(p[0],p[-1]):return None
    lengths=np.linalg.norm(np.diff(p,axis=0),axis=1)
    if min(lengths)<=0:return None
    side=0 if sum(lengths[::2])<sum(lengths[1::2]) else 1
    ends=(p[:-1]+p[1:])[side::2]/2
    width=max(lengths[side::2])
    return (ends,width) if np.linalg.norm(ends[0]-ends[1])>1.5*width else None


def measure(scene,entities,alignment):
    rows=[e for e in entities if e['family'] in FAMILIES]
    if not rows:return {}
    require(len({e['id'] for e in rows})==len(rows),'Repeated transverse ID')
    native=scene['source']['aerial']['pixel_m']*3937/1200
    probes=[];results={}
    for e in rows:
        k=e['id']
        results[k]=dict(status='indeterminate',release_authorized=False)
        a=axis(e)
        if a is None or a[1]>2*native:
            results[k]['flags']=['outside_narrow_rectangle_model']
            continue
        pts,width=a
        dx,dy=pts[1]-pts[0]
        v=np.array([dy,-dx])/np.hypot(dx,dy)
        shift=max(3*native,2*width)
        for label,offset in (('center',0),('minus',-shift),('plus',shift)):
            probes.append(dict(id=(k,label),family='longitudinal',
                               geometry=dict(type='LineString',coordinates=(pts+offset*v).tolist())))
        results[k].update(control_displacement_ft=round(shift,3))
    measured=paint_thin.check(scene,probes,alignment)
    for k,row in results.items():
        if (k,'center') not in measured:continue
        row.update(measured[k,'center'])
        row['controls']=[{j:measured[k,label][j] for j in ('status','visible','stations','matched')}
                         for label in ('minus','plus')]
        row['nonunique_response']=any(c['status']=='supported' for c in row['controls'])
    return results
