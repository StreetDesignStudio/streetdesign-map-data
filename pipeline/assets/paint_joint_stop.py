"""Reconcile strong transverse returns left unexplained after the regular search.

Coordinates in US survey feet. Only measured lines compete. A disjoint,
unresolved or physically contradicted alternative cannot silently erase
observations or grant traffic priority. The stop approach, crossing and lane
share are hypotheses. A mapped curb ray may cross a side street.
"""
from collections import Counter
import numpy as np
import shapely as sh
from shapely.geometry import mapping,shape
import paint_inbound as inbound
from paint_stop_context import _curb, _crossing, _divider
from paint_flow import _control,_network
from paint_pattern import identify


def _span(sc,mid,t,n,length,width):
    """Use both long edges at BOTH returns, including a one-way exit."""
    ext=[]
    for d in (-t,t):
        dist=[_curb(sc,mid+z*n,d) for z in (-width*.5,0.,width*.5)]
        if None in dist:return
        ext.append((min(dist)-.07,dist[1]))
    left,right=[min(length/2,a) for a,b in ext]
    if min(left,right)<length/2-2 or left+right<9:return
    road=sum(b for a,b in ext)
    if road<13:return
    poly=sh.Polygon([mid+t*x+n*y for x,y in
         ((-left,-width*.5),(right,-width*.5),(right,width*.5),(-left,width*.5))])
    return poly,road,ext[0][1]-left,ext[1][1]-right


def _occupied(e,poly):
    """Only a tentative, partial arrow from residual paint can be challenged."""
    return (e['family']=='arrow' and e.get('status')=='unresolved'
            and {'arrow_recovery','partial','ambiguous_class'}.issubset(e.get('flags',[]))
            and not e.get('release_authorized',False) and not e.get('verified',False)
            and poly.intersection(shape(e['geometry'])).area>1.)


def _split(e,poly,mid,t,n,length):
    """Split a longitudinal stroke that turns onto the transverse stripe.

    Retain the departing stroke starting at its measured bend. No splitting
    at an arbitrary interior contact, no reclassifying paired lines.
    """
    if (e.get('pattern')!='solid' or e.get('release_authorized') or
        e.get('status') not in ('reconstructed','unresolved') or
        e.get('width_ft',0)<1.2 or e['geometry']['type']!='LineString'):return
    pt=np.asarray(e['geometry']['coordinates'],float)
    for a in (pt,pt[::-1]):
        q,z=(a-mid)@t,(a-mid)@n
        if len(q)<5 or abs(z[0])>.9 or q[0]<-.15*length or q[0]>.48*length:continue
        for j in range(2,len(q)-1):
            run=q[j]-q[0]
            if not (6<=run<=.55*length and np.min(np.diff(q[:j+1]))>0 and
                    np.max(abs(z[:j+1]))<.95 and -.3<q[j]-length*.5<6 and
                    z[j+1]-z[j]>2 and np.ptp(z[j:])>12):continue
            rest=sh.LineString(a[j:] if a is pt else a[j:][::-1])
            if rest.length<14 or not rest.is_simple or poly.intersection(rest).length>.5:continue
            out=dict(e,geometry=mapping(rest),length_ft=round(rest.length,3),
                     status='unresolved',flags=e['flags']+['ambiguous_class','split_at_transverse_bend'],
                     prior_stroke_id=e['id'],release_authorized=False)
            for k in ('thin','support','screening_score','issues','station_ft','gap_to_next_ft'):
                out.pop(k,None)
            return out


def _crossing_order(items,mid,t,n,length):
    # A fan can have a well-defined upstream limit even if a single parallel
    # face is a poor model. Count only upstream tips over the stripe span.
    tips=[]
    for e in items:
        if e['family']!='crosswalk_bar' or e.get('status') in ('contradicted','inferred'):continue
        p=np.array(e['geometry']['coordinates'][0][:-1])-mid
        gap=-max(p@n)
        if abs(p.mean(axis=0)@t)<length*.6 and 1.8<gap<18:tips.append(gap)
    return len(tips)>=4 and min(tips)<6 and max(tips)-min(tips)>5


def _resolve(sc,arm,right,up,ridge,items,obstacles,masked=False):
    mid,t,n,l,w,c,p,rms=ridge
    if not (1.25<=w<=2.62 and c>=.81 and p>=.235 and rms<=.265 and
            10<=l<=78 and .50<=t@right and 12<=(mid-sc['center'])@up<=96):return
    mode=_control(arm);net=_network(arm)
    one=net.get('inbound') is True and net.get('outbound') is False
    measured=_span(sc,mid,t,n,l,w)
    if not measured:return
    poly,road,gap,opposite=measured
    mid=np.array(poly.centroid.coords[0]); l=poly.area/w
    share=l/road
    face=_crossing(items,mid,t,n,l)
    gaps=None
    if face:
        gaps=[float(-face['b']+s*l*face['m']/2-w/2) for s in (-1,1)]
        if abs(face['m'])>.14 or min(gaps)<1.3 or max(gaps)>9:return
    divider=_divider(items,mid,t,n,l)
    angular=float(t@right)
    strong=(c>=.89 and p>.35 and rms<.23)
    full=(one and gap<3 and opposite<3 and share>.78)
    fan=(angular<.72 and mode['kind'] in ('signal','stop') and strong and
         _crossing_order(items,mid,t,n,l) and gap<3 and .25<=share<=.67)
    if not full and not .22<=share<=.76:return
    if angular<.72 and not fan and not face:return
    layers,land=sc['raw_road_context']
    if land is None or not land.covers(poly) or poly.intersects(sc['mapped_curb']):return
    if any(k not in layers or layers[k].intersects(poly) for k in ('parcel','sidewalk')):
        if masked and gap<3 and len([e for e in items if e['family']=='crosswalk_bar'])>=4:
            return dict(held='land_conflict',geometry=mapping(poly),release_authorized=False)
        return
    if masked:return
    # A divider should contact the measured inner end. A conflicting pair
    # remains unresolved, never extend across it solely to improve coverage.
    dx=(mid-sc['center'])@right-(sc['roads']['arms'][arm['id']].get('center_right_ft') or 0.)
    row=bool(face and strong and face['source']=='measured_bar_tips' and
             max(abs(v-4.5) for v in gaps)<2.6 and abs(face['m'])<.085 and
             (gap<5 or net.get('inbound') is True and .23<=share<=.62 and
              any(e['family']=='crosswalk_bar' and
                  abs((np.asarray(shape(e['geometry']).centroid.coords[0])-mid)@t+l/2)<6 for e in items)))
    conflicts=[];splits=[];joins=[]
    for e,g in obstacles:
        if not poly.intersects(g):continue
        if e['family']=='longitudinal':
            issue,contact=inbound._collisions(poly,t,[(e,g)])
            if not issue:
                joins+=contact
                continue
            split=_split(e,poly,mid,t,n,l) if fan and e['arm']==arm['id'] else None
            if split is None:return
            splits.append(split);conflicts.append(e)
        elif e['arm']==arm['id'] and _occupied(e,poly):
            conflicts.append(e)
        else:return
    if len(conflicts)>1:return
    if splits:
        # Re-examine the overlap on the measured axis up to the observed
        # bend. Do not turn unobserved space into a solid connector.
        v=np.asarray(splits[0]['geometry']['coordinates'])
        bend=min((v[0],v[-1]),key=lambda u:np.linalg.norm(u-mid))
        extension=float((bend-mid)@t-l/2)
        if extension>.3:
            station=l/2+np.arange(.18,extension,.4)
            pts=mid+np.outer(station,t)[:,None,:]+np.outer([-2.35,0.,2.35],n)
            a,val,on=inbound._sample(sc,pts)
            if not (on[:,1].all() and val.all() and (a[:,1]>.46).all() and
                    np.median(a[:,1]-np.minimum(a[:,0],a[:,2]))>.18):return
            trial=mid+t*(extension/2)
            span=_span(sc,trial,t,n,l+extension,w)
            if not span:return
            bound,road,gap,opposite=span
            if (not land.covers(bound) or any(bound.intersects(layers[k]) for k in ('parcel','sidewalk','curb'))
                    or any(e['id']!=conflicts[0]['id'] and bound.intersects(g) for e,g in obstacles)
                    or abs(bound.area/w-l-extension)>.01):return
            poly=bound;mid=trial;l=bound.area/w;share=l/road
            if not .22<=share<=.76:return
    if conflicts and not splits:
        if not strong or gap>4 or dx>0 or not .27<share<.71 or angular<.88:return
        without=[(e,g) for e,g in obstacles if e not in conflicts]
        regular=inbound._rank(sc,arm,right,up,ridge,items,without,Counter())
        if not regular:return
        basis='continuous_stripe_over_partial_arrow'
    elif fan and splits:
        basis='skewed_crossing_with_lane_bend'
    elif full and row and mode['kind'] in ('stop','signal'):
        basis='one_way_curb_pair'
    elif row and (dx<0 or gap>6 or mode['kind'] in ('stop','signal')):
        basis='parallel_crossing_face'
    else:return
    # Refuse an arbitrary truncated slice of continuing paint, except at
    # a confirmed return, paired divider or a measured bend.
    if opposite>3 and not divider and not splits:
        q=np.arange(1.,5.1,.4)+l/2
        sample=mid+np.outer(q,t)[:,None,:]+np.outer([-2.5,0.,2.5],n)
        a,v,rd=inbound._sample(sc,sample)
        if (v.all(axis=1)&rd[:,1]&(a[:,1]>.46)&(a[:,1]-np.maximum(a[:,0],a[:,2])>.16)).mean()>.78:return
    power=c+.38*min(p,.7)-rms-.04*abs(w-2)+.10*bool(face)+.07*bool(divider)
    if gaps:power-=.014*abs(np.mean(gaps)-4.5)
    fit=dict(basis=basis,coverage=round(float(c),4),contrast=round(float(p),4),
        fit_rms_ft=round(float(rms),4),curb_gap_ft=round(gap,3),opposite_gap_ft=round(opposite,3),
        width_ft=round(road,3),road_share=round(share,4),control_basis=mode['basis'],
        skew_deg=round(float(np.degrees(np.arctan2(t@up,t@right))),3),face_gaps_ft=gaps,
        divider=divider,longitudinal_contacts=joins,superseded=[e['id'] for e in conflicts],
        alignment_source=face and face['group'],release_authorized=False)
    flags=['joint_stop','ambiguous_class']
    if gap>6:flags.append('curb_ray_inconsistent')
    e=dict(arm=arm['id'],family='limit_line',pattern='joint_transverse',group=arm['id']+'/joint',
        geometry=mapping(poly),width_ft=round(float(w),3),length_ft=round(float(l),3),
        confidence=round(.63*float(c),3),color='unknown',status='unresolved',
        flags=flags,joint_stop=fit,release_authorized=False)
    identify(sc,[e,*splits])
    return dict(score=float(power),poly=poly,line=e,old=conflicts,revised=splits)


def reconcile(scene,entities,checks):
    """Revisit only empty eligible arms with the same calibrated intensity."""
    if not checks or 'raw_road_context' not in scene:return entities,[]
    sc=inbound._signal(scene)
    eligible={a['arm'] for a in checks if a['outcome']=='no_ridge'}
    obstacles=[(e,shape(e['geometry'])) for e in entities]
    pending=[];audit=[]
    for arm in sorted(sc['arms'],key=lambda a:a['id']):
        key=arm['id']
        items=[e for e in entities if e['arm']==key]
        if key not in eligible or any(e['family'] in ('limit_line','bike_box','advanced_stop_line') for e in items):continue
        bars=sum(e['family']=='crosswalk_bar' for e in items)
        if bars<4 and not any(e['family']=='arrow' for e in items):continue
        theta=np.radians(arm['outbound_deg'])
        x=np.array([np.cos(theta),-np.sin(theta)]);y=np.array([-x[1],x[0]])
        choices=[];held=[]
        for mask,generate,masked in ((sc,inbound._seeds,False),(inbound._extra_mask(sc,arm),inbound._edge_seeds,False),
                                     (dict(sc,_road=sc['_ok']),inbound._seeds,True)):
            if masked and (choices or bars<4 or not any(e.get('status')=='contradicted' for e in items)):continue
            for seed in generate(mask,x,y):
                for ridge in inbound._ridges(mask,*seed):
                    row=_resolve(sc,arm,x,y,ridge,items,obstacles,masked)
                    if not row:continue
                    if row.get('held'):held.append(row)
                    else:choices.append(row)
        if not choices:
            if held:audit.append(dict(arm=key,**held[0]))
            continue
        choices.sort(key=lambda row:-row['score'])
        best=choices[0]
        if any(best['score']-c['score']<.14 and best['poly'].disjoint(c['poly']) for c in choices[1:]):
            audit.append(dict(arm=key,held='multiple_stripes',release_authorized=False))
            continue
        pending.append(best)
    removed=set();adds=[]
    for row in sorted(pending,key=lambda r:-r['score']):
        line=row['line'];poly=row['poly'];key=line['arm']
        if (any(o is not row and abs(o['score']-row['score'])<.13 and poly.intersects(o['poly']) for o in pending)
            or any(poly.intersects(shape(e['geometry'])) for e in adds)
            or any(e['id'] in removed for e in row['old'])):
            audit.append(dict(arm=key,held='ownership_conflict',release_authorized=False))
            continue
        removed.update(e['id'] for e in row['old'])
        adds.extend([line,*row['revised']])
        audit.append(dict(arm=key,id=line['id'],basis=line['joint_stop']['basis'],
             superseded=row['old'],replacements=[e['id'] for e in row['revised']],release_authorized=False))
    return [e for e in entities if e['id'] not in removed]+adds,audit
