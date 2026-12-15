"""Local evidence for a measured lane interval. No imputed samples or lane counts.

Use both *physical* strokes of a double stripe when present. At a dash end,
a pair of adjacent stations with different source IDs does not span paint.
Aerial support is tested only within the measured along-stroke ridge runs.
"""
from collections import defaultdict,Counter
from itertools import pairwise
from math import sin,cos,radians,hypot
from paint_tracks import STEP


def _index(scene,arm,entities):
    x,y=scene['center']
    b=radians(arm['outbound_deg']);u,v=sin(b),cos(b)
    groups=defaultdict(list)
    for e in entities:
        if e['family']!='longitudinal' or e['arm']!=arm['id']:continue
        pts=e['geometry']['coordinates']
        stations=[(a-x)*u+(b-y)*v for a,b in pts]
        if stations[-1]<=stations[0] or any(c<=a for a,c in pairwise(stations)):continue
        lengths=[0.]
        for (a,b),(c,d) in pairwise(pts):lengths.append(lengths[-1]+hypot(c-a,d-b))
        def station(distance):
            for i,(a,b) in enumerate(pairwise(lengths)):
                if a<=distance<=b:
                    return stations[i]+(distance-a)/(b-a)*(stations[i+1]-stations[i])
            return stations[-1] if distance>lengths[-1] else stations[0]
        thin=e.get('thin',{})
        spans=[]
        if thin.get('status')=='supported' and e['status']!='contradicted' and not set(
                e['issues']).intersection({'weak_laser_support','occlusion_or_gap','outside_pavement',
                     'registration_indeterminate','unresolved_road_extent','arm_assignment_needs_review','interrupted_support'}):
            spans=[[station(lo),station(hi)] for lo,hi in thin['ridge_spans_ft']]
        groups[e['group']].append((stations[0],stations[-1],e,spans))
    return groups


def _edge(rows,start,end):
    active=[(lo,hi,e,spans) for lo,hi,e,spans in rows if hi>=start-.001 and lo<=end+.001]
    if not active or any(lo>start+.001 or hi<end-.001 for lo,hi,_,_ in active):
        return None
    ids=sorted(e['id'] for _,_,e,_ in active)
    if any(e['status']=='contradicted' for _,_,e,_ in active):return None
    return dict(ids=ids,fit=all(e['status']=='reconstructed' for _,_,e,_ in active),
                ridge=all(any(lo<=start and hi>=end for lo,hi in spans) for _,_,_,spans in active))


def _ranges(track,groups):
    runs=[]
    cuts=track['sample_groups']
    for i,((s,_,w),(p,_,q)) in enumerate(pairwise(track['samples'])):
        if p-s!=STEP or not (7.5<=w<=15 and 7.5<=q<=15) or cuts[i]!=cuts[i+1]:continue
        a,b=(_edge(groups[g],s,p) for g in cuts[i])
        if not a or not b:continue
        cue=dict(left=a,right=b,paired_ridge=a['ridge'] and b['ridge'],
                 paired_fit=a['fit'] and b['fit'],groups=cuts[i])
        if runs and runs[-1]['end_ft']==s and runs[-1]['evidence']==cue:
            runs[-1]['end_ft']=p
        else:runs.append(dict(start_ft=s,end_ft=p,evidence=cue))
    return runs


def attach(scene,flow,entities):
    for arm in scene['arms']:
        groups=_index(scene,arm,entities)
        for t in flow[arm['id']]['tracks']:
            t['sides']=_ranges(t,groups)
            for name in ('continuous','paired_fit','paired_ridge'):
                t[name+'_ft']=sum(v['end_ft']-v['start_ft'] for v in t['sides']
                                     if name=='continuous' or v['evidence'][name])
            t['unsupported_transition_ft']=t['observed_band_ft']-t['continuous_ft']


def totals(runs):
    tracks=[t for r in runs.values() for arm in r['flow'].values() for t in arm['tracks']]
    strokes=[e for r in runs.values() for e in r['entities'] if e['family']=='longitudinal']
    supported=[e for e in strokes if e.get('thin',{}).get('status')=='supported']
    metrics={k:sum(t.get(k,0) for t in tracks) for k in ('observed_band_ft','continuous_ft',
             'paired_fit_ft','paired_ridge_ft','unsupported_transition_ft')}
    return dict(metrics,tracks=len(tracks),thin_by_state=dict(Counter(e['status'] for e in supported)),
        thin_supported=len(supported),thin_tested=len(strokes),
        tracks_with_some_ridge_pairs=sum(t.get('paired_ridge_ft',0)>0 for t in tracks),
        tracks_with_some_fit_pairs=sum(t.get('paired_fit_ft',0)>0 for t in tracks),
        partial_recovery=sum(t.get('paired_fit_ft',0)>0 and 'unresolved_boundary_evidence' in t['flags']
                             for t in tracks),release_authorized=False)
