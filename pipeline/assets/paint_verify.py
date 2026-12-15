"""Image-space cross-checks. A positive cue never verifies a present-day installation."""
from datetime import date
import math
import cv2
import numpy as np
from scipy import ndimage as ndi
from shapely.geometry import shape
from placement import digest,require
from engineering import SHEETS

# Candidate references for QA. Verify owner, construction era and applicable edition.
# https://dot.ca.gov/programs/design/2025-ccs-standard-plans-and-standard-specifications/2025-standard-plans-toc
DETAILS={'crosswalk':['Caltrans 2025 A24F'],'limit_line':['Caltrans 2025 A24G'],
         'arrow':['Caltrans 2025 A24A','Caltrans 2025 A24B','Caltrans 2025 A24H'],
         'longitudinal':['CA MUTCD 2026 Chapter 3B'],
         'channelization':['CA MUTCD 2026 Chapter 3B']}

def pixels(scene,pts):
    points=np.asarray(pts,dtype=float)
    return np.rint((points-scene['center'])*[1,-1]/scene['step']+
                   (np.array(scene['valid'].shape[::-1])-1)/2).astype(np.int32)


def paint(mask,scene,entity,value=1):
    g=entity['geometry']
    if g['type']=='LineString':
        width=max(1,round((entity.get('width_ft') or .4)/scene['step']))
        cv2.polylines(mask,[pixels(scene,g['coordinates'])],False,value,width)
    else:
        require(g['type']=='Polygon','Expected simple planar entity')
        cv2.fillPoly(mask,[pixels(scene,r) for r in g['coordinates']],value)


def images(scene):
    rgb=scene['aerial'].astype(np.float32)
    gray=rgb.mean(axis=2)
    laser=scene['intensity']
    mask=scene['pavement'].astype(bool)
    d=scene['step']
    # A low-reflectance shadow or green canopy is indeterminate. No credit for black tiles.
    visible=(gray>54)&(gray<247)&(rgb[:,:,1]-rgb[:,:,0]<24)
    quality=ndi.binary_erosion(scene['valid'],iterations=2)
    # Estimate local light paint against the surrounding material separately for each sensor.
    hi=gray-cv2.GaussianBlur(gray,(0,0),2.4/d)
    bright=laser-cv2.GaussianBlur(laser,(0,0),2.4/d)
    # Do not optimize image shifts against the submitted geometry. Sample the sensor
    # residual independently and withhold absolute registration when ambiguous.
    stable=ndi.binary_erosion(visible&mask&quality,iterations=round(4/d))
    y,x=np.where(stable)
    y,x=y[::12],x[::12]
    results=[]
    if len(y)>=180:
        q=cv2.GaussianBlur(bright,(0,0),.85/d)[y,x].astype(float)
        q-=q.mean()
        for j in range(-7,8):
            for i in range(-7,8):
                a=hi[y+j,x+i].astype(float)
                a-=a.mean()
                results.append((float((a@q)/(np.linalg.norm(a)*np.linalg.norm(q)+1e-7)),i,j))
    score,u,v=max(results,default=(0.,0,0))
    base=next((a for a,i,j in results if not i and not j),0.)
    alignment=dict(best_correlation=round(score,3),zero_correlation=round(base,3),
                   suggested_dx_ft=round(u*d,2),suggested_dy_ft=round(-v*d,2),
                   samples=len(y),adjustment_applied=False,
                   uncertain=score<.25 or max(abs(u),abs(v))>=7)
    strong=(hi>=14)&(gray>=112)&visible
    high=(bright>.19)&(laser>.63)&quality
    return dict(mask=mask,visible=visible,quality=quality,strong=strong,high=high,
                hi=hi,bright=bright,alignment=alignment)


def ratio(array,mask):
    return round(float(np.count_nonzero(array&mask)/max(1,mask.sum())),4)


def components(scene,unexplained):
    """Report positive residuals, never infer an asset count from connected pixels."""
    d=scene['step']
    num,labels,stats,centroids=cv2.connectedComponentsWithStats(unexplained.astype(np.uint8))
    out=[]
    for i,(x,y,w,h,n) in enumerate(stats[1:],1):
        if n*d*d<3 or max(w,h)*d<3:
            continue
        center=(centroids[i]-(np.array(labels.shape[::-1])-1)/2)*[d,-d]+scene['center']
        out.append(dict(center_ft=center.round(2).tolist(),area_ft2=round(n*d*d,2),
                        bounds_px=[int(x),int(y),int(w),int(h)]))
    return sorted(out,key=lambda r:-r['area_ft2'])


def review(scene,entities,as_of):
    signals=images(scene)
    pavement=signals['mask']
    aerial=signals['visible']
    visible=pavement&aerial&signals['quality']
    total=int(pavement.sum())
    d=scene['step']
    drawn=np.zeros(pavement.shape,np.uint8)
    supported=np.zeros_like(drawn)
    layer=np.zeros_like(drawn)
    aerial_cue=ndi.maximum_filter(signals['strong'],size=2*round(1.2/d)+1)
    direct=ndi.maximum_filter(signals['high'],size=3)
    sources=scene['source']
    dates=[date.fromisoformat(sources[x]['date'][:10]) for x in ('aerial','intensity')]
    require(max(dates)<=as_of,'Future source')
    # Recency affects triage only, never a time-based assertion that a marking disappeared.
    ages=[(as_of-t).days for t in dates]
    controls={a['id']:a['control'] for a in scene['arms']}
    seen=set()
    for e in entities:
        geom=shape(e['geometry'])
        require(geom.is_valid and not geom.is_empty and geom.length>0,'Invalid candidate geometry')
        e['id']=digest([scene['id'],e['family'],e['arm'],e['geometry']])[:24]
        require(e['id'] not in seen,'Repeated geometric identity')
        seen.add(e['id'])
        layer.fill(0)
        paint(layer,scene,e)
        cv2.bitwise_or(drawn,layer,dst=drawn)
        x,y,w,h=cv2.boundingRect(layer)
        require(w>0 and h>0,'Geometry outside analysis window')
        box=np.s_[y:y+h,x:x+w]
        fg=layer[box]>0
        paired=fg&visible[box]
        cover=ratio(visible[box],fg)
        overlap=ratio(pavement[box],fg)
        laser=ratio(direct[box],fg)
        image=ratio(aerial_cue[box],paired)
        broad=e['family'] in {'crosswalk_bar','limit_line','arrow'}
        # A low-resolution pixel may include pavement and line. Use no color where
        # support is weak. In particular, laser reflectance alone has no paint color.
        samples=scene['aerial'][box][paired&signals['strong'][box]].astype(float)
        color='unknown'
        if len(samples)*d*d>=4:
            r,g,b=np.median(samples,axis=0)
            if r-b>=35 and g-b>=14:color='yellow_candidate'
            elif max(r,g,b)-min(r,g,b)<24 and min(r,g,b)>120:color='white_candidate'
        issues=['historical_only','unverified_street_view',*e.get('flags',[])]
        if 'search_only' in scene and (fg & scene['search_only'][box]).any():
            issues.append('unresolved_road_extent')
        if cover<.8:issues.append('occlusion_or_gap')
        if overlap<.88:issues.append('outside_pavement')
        if laser<.45:issues.append('weak_laser_support')
        if image<(.32 if broad else .18):issues.append('aerial_indeterminate')
        if signals['alignment']['uncertain']:issues.append('registration_indeterminate')
        if not broad:issues.append('subpixel_width')
        if color=='unknown':issues.append('unresolved_color')
        if controls[e['arm']] in {'unknown','mixed','signal_context'}:
            issues.append('approach_control_unresolved')
        shape_score=float(e['confidence'])
        require(math.isfinite(shape_score) and 0<=shape_score<=1,'Invalid detector score')
        # Template, grouping, control and intensity are correlated. Keep them together.
        # A second physical source contributes only on its visible portion.
        weight_image=(.32 if broad else .15)*cover*(.5 if signals['alignment']['uncertain'] else 1)
        priority=(1-weight_image)*min(laser,shape_score)*2**(-ages[1]/1095)+weight_image*image*2**(-ages[0]/1095)
        status='reconstructed'
        if overlap<.88 or 'movement_conflict' in issues:status='contradicted'
        elif {'partial','ambiguous_class','outbound_heading','line_overlap','unresolved_lane'}.intersection(issues):status='unresolved'
        elif cover<.8 or laser<.45 or image<(.32 if broad else .18):status='unresolved'
        family='crosswalk' if e['family'].startswith('crosswalk') else e['family']
        if {'arm_assignment_needs_review','unresolved_road_extent','joint_crosswalk_fit','measured_skew_extension','observed_bar_endfill','observed_endfill','measured_pattern_fill','whole_row_recovery',
            'observed_datum_fit','stop_context_fit','row_completion','curb_tie','stop_search',
            'isolated_stroke','arrow_recovery','limit_recovery','paired_edge_retry'}.intersection(issues) and status!='contradicted':
            status='unresolved'
        e.update(status=status,color=color,release_authorized=False,issues=issues,
                 criteria=SHEETS.get(family,[])+DETAILS.get(family,[]),
                 screening_score=round(priority,3),support=dict(laser=laser,aerial=image,
                 paired_visibility=cover,on_pavement=overlap,sensor_age_days=ages))
        if 'search_only' in scene:
            e['support']['inside_search_envelope']=overlap
            e['support']['on_pavement']=ratio(pavement[box] & ~scene['search_only'][box],fg)
        if status=='reconstructed':
            cv2.bitwise_or(supported,layer,supported)
    # Unresolved paint hypotheses cannot close the search for omissions.
    # Account separately for cues around tentative strokes and outside all strokes.
    size=2*round(1.4/d)+1
    residual_zone=visible&~ndi.maximum_filter(supported.astype(bool),size=size)
    tentative=residual_zone&ndi.maximum_filter(drawn.astype(bool),size=size)&signals['strong']
    omitted=residual_zone&signals['strong']
    unexplained=components(scene,omitted)
    extra=components(scene,residual_zone&signals['high'])
    checks=dict(pavement_ft2=round(total*d*d,2),paired_examined_ft2=round(visible.sum()*d*d,2),
                unknown_ft2=round((total-visible.sum())*d*d,2),
                aerial_examined_ft2=round((pavement&aerial).sum()*d*d,2),
                aerial_tentative_only_ft2=round(tentative.sum()*d*d,2),
                aerial_residual_ft2=round(omitted.sum()*d*d,2),unexplained_aerial=unexplained,
                unexplained_laser=extra,alignment=signals['alignment'],verified=0,
                incomplete=True,release_authorized=False)
    return checks,dict(unexplained=omitted,tentative_only=tentative,unexamined=pavement&~visible,paint=drawn>0)
