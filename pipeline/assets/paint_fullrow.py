"""Second pass for entire missing crosswalk rows on bright or skewed pavement.

A moving pavement background restores dynamic range before the local bar
fitter runs. A changed bearing is a search direction, never a rotation of
finished geometry. Only physically measured, non-overlapping bars survive.
"""
import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape

from paint_crossings import _Frame,_arm,_distinct,_group_center
from paint_bar_recovery import _mask


def _enhance(scene):
    raw=scene['raw'].astype('f')
    valid=(scene['valid']&scene['pavement']).astype('f')
    n=int(round(5/scene['step']))*2+1
    def smooth(a):
        return cv2.boxFilter(a,-1,(n,n),borderType=cv2.BORDER_CONSTANT)
    background=smooth(raw*valid)/np.maximum(.001,smooth(valid))
    # Same minimum raw return range as the pavement calibration. A fixed
    # gain avoids inventing stripes by stretching a nearly flat surface.
    return dict(scene,intensity=np.clip(.425+(raw-background)/12000,0,1))


def _fit(scene,arm,angle,known,tree):
    f=_Frame(scene,dict(arm,outbound_deg=arm['outbound_deg']+angle))
    bars=[e for e in _arm(f) if e['family']=='crosswalk_bar']
    if len(bars)<4 or not _distinct(bars,known):return
    accepted=[]
    for e in bars:
        if e['observed_contrast']<.135 or e['support_fraction']<.72:continue
        poly=shape(e['geometry'])
        if not poly.is_valid or tree.query(poly,predicate='intersects').size:continue
        support=_mask(scene,poly)
        if support is None or support<.999:continue
        accepted.append(e)
    if len(accepted)<4:return
    pitch=np.median([e['pitch_ft'] for e in accepted])
    widths=np.array([e['width_ft'] for e in accepted])
    lengths=np.array([e['length_ft'] for e in accepted])
    if not 3.5<=pitch<=7.5 or not 1.25<=np.median(widths)<=3.5:return
    if not 6.4<=np.median(lengths)<=21:return
    if np.std(widths)>.62 or np.std(lengths)>.25*np.mean(lengths):return
    ordered=[np.asarray(e['geometry']['coordinates'][0])[:4].mean(axis=0)@f.v for e in accepted]
    good=np.abs(np.diff(ordered)-pitch)<.18*pitch
    if sum(good)<max(3,.58*len(good)):return
    center=_group_center(accepted)
    theta=np.radians(arm['outbound_deg'])
    station,lateral=np.array([[np.sin(theta),np.cos(theta)],[np.cos(theta),-np.sin(theta)]])@(center-scene['center'])
    if station<10 or abs(lateral)>min(23,.52*station):return
    for e in accepted:
        e.update(group=arm['id']+'/whole-row',confidence=min(.74,e['confidence']),
                 search_rotation_deg=angle,flags=['whole_row_recovery','arm_assignment_needs_review'],
                 station_ft=round(float(station),3),lateral_ft=round(float(lateral),3),
                 release_authorized=False,status='unresolved')
    return accepted,center,pitch,float(np.median([e['observed_contrast'] for e in accepted]))


def _bridge(scene,trial,arm,known,tree):
    # A municipal coverage gap can cut an actual row in half. Require a
    # sequence anchored by independent paint on mapped pavement. Never
    # extrapolate the footprint or expand the accepted pavement mask.
    curb=scene.get('mapped_curb')
    if curb is None or curb.is_empty:return []
    valid=[]
    for angle in (0,-9,9,-18,18):
        fit=_fit(trial,arm,angle,known,tree)
        if not fit:continue
        rows,center,pitch,z=fit
        if len(rows)<6 or z<.25:continue
        geom=[shape(e['geometry']) for e in rows]
        # A tapered return may touch the tip of the outer stripe. Keep
        # the observed row on its own side of the curb, never bridge an
        # obstruction. Trim only end faces, otherwise leave that bar out.
        if sh.LineString([g.centroid for g in geom]).intersects(curb):continue
        if any(g.intersects(curb) for g in geom[1:-1]):continue
        from paint_pattern import _trim
        for j in (len(rows)-1,0):
            poly=geom[j]
            if poly.disjoint(curb):continue
            pts=np.asarray(poly.exterior.coords)[:4]
            if np.linalg.norm(pts[1]-pts[0])>np.linalg.norm(pts[2]-pts[1]):
                pts=np.roll(pts,-1,axis=0)
            clipped=_trim(pts,[curb])
            if clipped is None or clipped.area<.82*poly.area:
                del rows[j],geom[j]
            else:
                geom[j]=clipped
                rows[j].update(geometry=sh.geometry.mapping(clipped),bounded_by_curb=True,
                               length_ft=round(rows[j]['length_ft']*clipped.area/poly.area,3))
        if len(rows)<6:continue
        support=np.array([_mask(scene,g) or 0. for g in geom])
        if (support>.9).sum()<3 or support.mean()<.34:continue
        if any(g.intersects(curb) for g in geom):continue
        if sh.LineString([g.centroid for g in geom]).intersects(curb):continue
        if any(e['support_fraction']<.80 for e in rows):continue
        for i,e in enumerate(rows):
            e['flags'].append('partial_road_search')
            if support[i]<.9:e['flags'].append('curb_mask_conflict')
            e['whole_row']=dict(contrast_basis='local_raw_pavement',measured_bars=len(rows),
                    on_road_fraction=round(float(support[i]),4),road_anchors=int((support>.9).sum()))
        valid.append((len(rows),z,rows))
    return valid


def detect(scene,existing):
    if 'raw' not in scene or not scene.get('arms'):return []
    known=list(existing)
    covered={e['arm'] for e in known if e['family']=='crosswalk_bar'}
    arms=[a for a in scene['arms'] if a['id'] not in covered]
    if not arms:return []
    trial=_enhance(scene)
    result=[]
    interrupted='partial_curb_coverage' in scene.get('roads',{}).get('flags',[])
    bridge=None
    for arm in arms:
        tree=sh.STRtree([shape(e['geometry']) for e in known])
        fits=[]
        for angle in (0,-9,9,-18,18,-27,27,-36,36):
            fit=_fit(trial,arm,angle,known,tree)
            if fit:fits.append(fit)
        valid=[]
        for rows,center,pitch,z in fits:
            repeats=sum(np.linalg.norm(c-center)<7 and abs(p-pitch)<.75
                        for _,c,p,_ in fits)
            # Single-angle cases must have a long, high-contrast train.
            if repeats<2 and (len(rows)<7 or z<.24):continue
            for e in rows:e['whole_row']=dict(agreeing_bearings=int(repeats),
                contrast_basis='local_raw_pavement',measured_bars=len(rows))
            valid.append((len(rows),z,rows))
        if not valid and interrupted:
            if bridge is None:bridge=_enhance(dict(scene,pavement=scene['valid']))
            valid=_bridge(scene,bridge,arm,known,tree)
        if valid:
            rows=max(valid,key=lambda v:v[:2])[2]
            result.extend(rows)
            known.extend(rows)
    return result
