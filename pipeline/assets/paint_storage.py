"""Private measurements of converging paint and possible turn storage.

The approach bearing defines a coordinate frame, never a lane edge. Station s
increases away from the intersection. A missing sample may separate two
pieces of a hypothesis but contributes no measured length. Screening
tolerances in survey feet do not prescribe a design or grant a movement.
"""
from itertools import pairwise
from math import cos, radians, sin
from statistics import median

from paint_flow import _line
from paint_tracks import STEP, _intervals as _spans, _observed, _open


def _intervals(rows):
    return _spans(row[:3] for row in rows)


def _cuts(scene,arm,features,sections):
    # Keep narrow samples, including the physical meeting of two lines. The
    # lane tracker deliberately stops where a lane becomes too narrow.
    hatches=[_line(scene,arm,e) for e in features if e['family']=='channelization'
             and e.get('status')!='contradicted']
    rows={}
    for s,edges in _observed(scene,arm,features):
        rows[s]=[]
        for (a,g),(b,h) in pairwise(edges):
            if b-a>16 or _open(sections,s,a,b) is False:
                continue
            if any(abs(x-s)<=6 and hi>a and lo<b for x,lo,hi in hatches):
                continue
            rows[s].append((s,(a+b)/2,b-a,(g,h)))
    return rows,hatches


def _clear(a,b,sections,hatches):
    # Check exclusions through a gap. Never manufacture samples there.
    gap=b[0]-a[0]
    if gap>18:return False
    for s in range(a[0]+STEP,b[0],STEP):
        f=(s-a[0])/gap
        q=a[1]+f*(b[1]-a[1]);w=a[2]+f*(b[2]-a[2])
        if _open(sections,s,q-w/2,q+w/2) is False:return False
        if any(abs(x-s)<=6 and hi>q-w/2 and lo<q+w/2 for x,lo,hi in hatches):
            return False
    return True


def _profile(track,rows,sections,hatches):
    pts=[]
    for s,q,w in track['samples']:
        match=[p for p in rows.get(s,()) if abs(p[1]-q)<.01 and abs(p[2]-w)<.01
               and set(p[3]).issubset(track['groups'])]
        if len(match)!=1:break
        if pts and not _clear(pts[-1],match[0],sections,hatches):break
        pts.append(match[0])
    if not pts or len(pts)!=len(track['samples']):return pts
    # Recover a tail lost to fragmentation. Require a shared physical boundary,
    # a unique successor and no gain in width. The two edges must not swap.
    for s in range(pts[-1][0]+STEP,max(rows,default=0)+1,STEP):
        prev=pts[-1]
        gap=s-prev[0]
        if gap>18 or prev[2]<=.001:break
        candidates=[]
        for p in rows.get(s,()):
            common=any(x==y for x,y in zip(p[3],prev[3]))
            if not common and not (p[2]<.05 and set(p[3])==set(prev[3])):continue
            if not -.35<=prev[2]-p[2]<=.4*gap+.5:continue
            if abs(p[1]-prev[1])+abs(p[2]-prev[2])/2>.45*gap+.5:continue
            if _clear(prev,p,sections,hatches):candidates.append(p)
        if len(candidates)>1:break
        if candidates:pts.append(candidates[0])
    return pts


def _terminal(scene,arm,features,pts,sections,hatches):
    # A common tip rarely sits exactly on the 2-foot sampling grid. Demand
    # that a measured endpoint touches the other physical edge. Intersecting
    # extrapolations or crossing strokes alone cannot establish a tip.
    start,q,width,groups=pts[-1]
    if width>1 or len(pts)<3:return False
    x,y=scene['center']
    u,v=sin(radians(arm['outbound_deg'])),cos(radians(arm['outbound_deg']))
    lines={g:[] for g in groups}
    for e in features:
        if (e['family']!='longitudinal' or e['group'] not in lines
                or e.get('status')=='contradicted' or e['geometry']['type']!='LineString'):continue
        lines[e['group']].append([((a-x)*u+(b-y)*v,(a-x)*v-(b-y)*u)
                                  for a,b in e['geometry']['coordinates']])
    tips=set()
    for g,h in (groups,groups[::-1]):
        for edge in lines[g]:
            if len(edge)<2 or min(a for a,b in edge)>start+.001:continue
            for (s,t),(s0,_) in ((edge[0],edge[1]),(edge[-1],edge[-2])):
                if s0>=s or s<start-.001 or s>start+STEP+.001 or abs(t-q)>1:continue
                for other in lines[h]:
                    if len(other)<2 or min(a for a,b in other)>start+.001:continue
                    for (a,b),(c,d) in pairwise(other):
                        if abs(a-c)<1e-5 or s<min(a,c)-.001 or s>max(a,c)+.001:continue
                        if abs(t-(b+(s-a)*(d-b)/(c-a)))<=.05:
                            tips.add((round(s,3),round(t,3)))
    if len(tips)!=1:return False
    s,t=tips.pop()
    if _open(sections,s,t,t) is False:return False
    if any(abs(x-s)<=6 and lo<t<hi for x,lo,hi in hatches):return False
    if s>start+.001:pts.append((s,t,0,groups))
    return True


def _knee(pts):
    """Estimate a plateau-to-slope break at a measured station, without extrapolation."""
    if len(pts)<7:return
    last=pts[-1]
    body=median(p[2] for p in pts[:3])
    if not 7.5<=body<=15 or body-last[2]<3:return
    # Fit a constant followed by a descending ramp. Reject a lateral shift,
    # one abrupt jump, or a width change confined to an unobserved break.
    best=None
    for i,p in enumerate(pts[:-5]):
        if last[0]-p[0]<10:break
        if abs(p[2]-body)>.7 or max(abs(x[2]-body) for x in pts[:i+1])>.95:continue
        slope=(last[2]-body)/(last[0]-p[0])
        if not -.36<=slope<=-.018:continue
        err=[v[2]-body-max(0,v[0]-p[0])*slope for v in pts]
        if max(map(abs,err))>1.2:continue
        score=sum(r*r for r in err)/len(err)
        if score>.55**2:continue
        if best is None or score<best[0]:best=(score,i)
    if best is None:return
    i=best[1];tail=pts[i:]
    direct=[(a,b) for a,b in pairwise(tail) if b[0]-a[0]==STEP]
    if len(direct)<4 or sum(a[2]-b[2] for a,b in direct)<.55*(body-last[2]):return
    if any(b[2]-a[2]>.7 for a,b in pairwise(tail)):return
    if sum(last[2]+.4<p[2]<body-.4 for p in tail)<3:return
    return i


def _refs(pts):
    return dict(groups=sorted({g for p in pts for g in p[3]}),
                intervals_ft=_intervals(pts),
                samples=[[s,round(q,3),round(w,3)] for s,q,w,_ in pts])


def _observed_length(pts):
    return sum(b-a for a,b in _intervals(pts))


def _turn(track,body,features):
    # The upstream arrow join has already required a unique supported lane.
    # A shared through/turn designation is not evidence of a dedicated bay.
    refs={x['ref'] for x in track.get('direction_evidence',[]) if x['source']=='arrow'}
    arrows=[e for e in features if e['family']=='arrow' and e.get('id') in refs
            and e.get('status')=='reconstructed' and any(
               abs(e['station_ft']-s)<=STEP/2 and abs(e['offset_ft']-q)<=.33*w for s,q,w,_ in body)]
    kinds={e['arrow_kind'] for e in arrows}
    mapped=track.get('turn_cue')
    if mapped and any(s in mapped['stations_ft'] for s,_,_,_ in body):kinds.add(mapped['tag'])
    else:mapped=None
    if len(kinds)!=1 or not kinds<={'left','right'}:return
    return dict(movement=next(iter(kinds)),arrow_ids=sorted(e['id'] for e in arrows),
                way_id=mapped['way_id'] if mapped else None)


def _limit(scene,arm,features,body):
    matches=[]
    for e in features:
        if e['family']!='limit_line' or e.get('status')!='reconstructed':continue
        if 'arm_assignment_needs_review' in e.get('flags',[]):continue
        # A skewed stripe can meet different lanes at different stations.
        # Intersect it at this lane's measured offset, not its centroid.
        _,lo,hi=_line(scene,arm,e)
        start,q,w,_=body[0]
        if min(hi,q+w/2)-max(lo,q-w/2)<.7*w:continue
        geom=e['geometry']
        xy=geom['coordinates']
        if geom['type']=='Polygon':xy=xy[0]
        x,y=scene['center']
        u,v=sin(radians(arm['outbound_deg'])),cos(radians(arm['outbound_deg']))
        local=[((a-x)*u+(b-y)*v,(a-x)*v-(b-y)*u) for a,b in xy]
        hits={round(s+(q-t)*(r-s)/(d-t),6) for (s,t),(r,d) in pairwise(local)
              if abs(d-t)>1e-6 and min(t,d)<=q<=max(t,d)}
        if len(hits)!=(2 if geom['type']=='Polygon' else 1):continue
        station=sum(hits)/len(hits)
        if abs(station-start)<=STEP/2:matches.append((e['id'],station))
    return matches[0] if len(matches)==1 else (None,None)


def analyze(scene,entities,flow):
    """Separate narrowing candidates, possible pockets and open turn bands."""
    output={}
    for arm in scene['arms']:
        k=arm['id']
        out=dict(tapers=[],pockets=[],open_turn_bands=[],flags=[],release_authorized=False)
        output[k]=out
        context=flow.get(k,{})
        if not context.get('tracks'):
            out['flags'].append('no_paired_track')
            continue
        road=scene.get('roads',{}).get('arms',{}).get(k,{})
        sections={r['station_ft']:r['intervals_ft'] for r in road.get('sections',[]) if 'intervals_ft' in r}
        features=[e for e in entities if e.get("arm")==k]
        rows,hatches=_cuts(scene,arm,features,sections)
        uncertain={e['group'] for e in features if e['family']=='longitudinal'
                   and e.get('status')!='reconstructed'}
        for track in context['tracks']:
            pts=_profile(track,rows,sections,hatches)
            if not pts:continue
            tip=_terminal(scene,arm,features,pts,sections,hatches)
            knee=_knee(pts)
            flags=[]
            if len(_intervals(pts))>1:flags.append('interrupted_support')
            if any(_open(sections,s,q-w/2,q+w/2) is None for s,q,w,_ in pts):
                flags.append('opening_unresolved')
            if ('unresolved_boundary_evidence' in track.get('flags',[])
                    or any(uncertain.intersection(p[3]) for p in pts)):
                flags.append('boundary_unresolved')
            if knee is not None:
                tail=pts[knee:]
                if not tip:flags.append('tip_unresolved')
                out['tapers'].append(dict(track_id=track['id'],station_ft=[tail[0][0],tail[-1][0]],
                    **_refs(tail),observed_taper_ft=_observed_length(tail),
                    tip_observed=tip,flags=list(flags),storage_ft=None,
                    alternatives=['turn_storage','lane_transition','painted_channel'],
                    status='candidate',release_authorized=False))
            if track.get('direction')!='inbound' or context.get('conflicts'):continue
            body=pts[:knee+1] if knee is not None else pts
            body=[p for p in body if 7.5<=p[2]<=15]
            if _observed_length(body)<10:continue
            turn=_turn(track,body,features)
            if not turn:continue
            legs=[m for m in context.get('possible_movements',[]) if m['kind']==turn['movement']]
            if legs and all(m['support'] in ('opposing_oneway','conflict') for m in legs):
                flags.append('receiving_direction_conflict')
            line,s=_limit(scene,arm,features,body)
            if not line:flags.append('stop_position_unresolved')
            if not turn['arrow_ids']:flags.append('turn_from_record_only')
            pocket=(knee is not None and pts[-1][2]<=4.5 and body[-1][0]==pts[knee][0])
            if not pocket:flags.append('taper_start_or_end_unresolved')
            if len(_intervals(body))>1 and 'interrupted_support' not in flags:
                flags.append('interrupted_support')
            # A fully observed length is a station difference, still not a
            # legal storage entitlement. Never add dashed gaps to the subtotal.
            storage=round(body[-1][0]-s,3) if pocket and not flags else None
            out['pockets' if pocket else 'open_turn_bands'].append(dict(
                track_id=track['id'],station_ft=[body[0][0],body[-1][0]],**_refs(body),**turn,
                limit_id=line,limit_station_ft=round(s,3) if line else None,
                storage_ft=storage,observed_band_ft=_observed_length(body),flags=flags,
                alternatives=['turn_bay','continuous_turn_lane','lane_transition'],
                status='candidate',release_authorized=False))
    return output
