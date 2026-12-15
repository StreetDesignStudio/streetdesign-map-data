"""Trace candidate lane space from paired physical stripe samples in EPSG:2229.

Station and positive-right offset use the outward arm bearing only as a
coordinate frame. Offsets are never traffic directions. A track links
observations, not paint geometry. Missing stations carry no coverage credit.
All distances below are screening heuristics in survey feet.
"""
from collections import defaultdict
from itertools import pairwise
from math import ceil, cos, floor, radians, sin
from statistics import median


STEP=2


def _observed(scene,arm,entities):
    """Sample real segments only. A broken-line group may have many separate dashes."""
    x,y=scene['center']
    u,v=sin(radians(arm['outbound_deg'])),cos(radians(arm['outbound_deg']))
    cuts=defaultdict(lambda:defaultdict(list))
    for e in entities:
        if e['family']!='longitudinal' or e['arm']!=arm['id'] or e.get('status')=='contradicted':
            continue
        geom=e['geometry']
        if geom['type']!='LineString':
            continue
        points=[((a-x)*u+(b-y)*v,(a-x)*v-(b-y)*u) for a,b in geom['coordinates']]
        for (s,t),(p,q) in pairwise(points):
            if p<s:
                s,t,p,q=p,q,s,t
            if p-s<1e-6:
                continue
            lo=max(0,ceil((s-.001)/STEP))
            for i in range(lo,floor((p+.001)/STEP)+1):
                off=t+(q-t)*max(0,min(1,(i*STEP-s)/(p-s)))
                cuts[STEP*i][e['group']].append(off)
    for station,groups in sorted(cuts.items()):
        # Midpoint of the two visible components of a double line. A single
        # visible component contributes only its own offset.
        yield station,sorted(((max(v)+min(v))/2,k) for k,v in groups.items() if max(v)-min(v)<2.6)


def _open(sections,s,left,right):
    candidates=[k for k in sections if abs(k-s)<=2.5]
    if not candidates:
        return None
    key=min(candidates,key=lambda k:(abs(k-s),k))
    return any(lo<=left and right<=hi for lo,hi in sections[key])


def _pair_samples(scene,arm,entities,op,sections):
    bands=defaultdict(list)
    for b in op.get('lane_bands',[]):
        bands[tuple(b['groups'])].append(b['station_ft'])
    for s,cuts in _observed(scene,arm,entities):
        result=[]
        for (left,a),(right,b) in pairwise(cuts):
            width=right-left
            # Narrow pairs can support a taper tail but never create a lane on their own.
            if not 1.25<=width<=16 or _open(sections,s,left,right) is False:
                continue
            if any(h['station_ft'][0]<=s<=h['station_ft'][1] and left<h['offset_ft']<right
                   for h in op.get('channelization',[])):
                continue
            result.append((s,(left+right)/2,width,(a,b),
                           any(lo<=s<=hi for lo,hi in bands.get((a,b),[]))))
        yield s,result


def _cost(track,row,sections,op):
    """One-to-one continuity, using both sides, with a shorter reach if both IDs change."""
    s,q,w,groups,_=row
    start,offset,width,previous,_=track[-1]
    gap=s-start
    common=sum(x==y for x,y in zip(groups,previous))
    if gap>(18,32,46)[common] or previous[0]==groups[1] or previous[1]==groups[0]:
        return None
    dx=q-offset
    dw=w-width
    if abs(dx)+abs(dw)/2>.91+min(2.6,gap*.20) or abs(dw)>1.18+min(2,gap*.14):
        return None
    if gap>STEP:
        # A connection across a dash break is a hypothesis. Check the opening
        # between samples but do not add the missing positions to the track.
        for k in range(start+STEP,s,STEP):
            f=(k-start)/gap
            center=offset+dx*f
            half=(width+dw*f)/2
            if _open(sections,k,center-half,center+half) is False:
                return None
            if any(h['station_ft'][0]<=k<=h['station_ft'][1] and
                   abs(center-h['offset_ft'])<half for h in op.get('channelization',[])):
                return None
    return gap*.15+abs(dx)+.5*abs(dw)-.35*common


def _chains(samples,sections,op):
    chains=[]
    for s,rows in samples:
        options=[]
        for i,track in enumerate(chains):
            if s-track[-1][0]>46:
                continue
            for j,row in enumerate(rows):
                cost=_cost(track,row,sections,op)
                if cost is not None:
                    options.append((cost,i,j))
        assigned=set()
        for _,i,j in sorted(options):
            if j not in assigned and chains[i][-1][0]<s:
                chains[i].append(rows[j])
                assigned.add(j)
        chains.extend([row] for j,row in enumerate(rows) if j not in assigned)
    return chains


def _intervals(samples):
    spans=[]
    for s,_,_ in samples:
        if not spans or s-spans[-1][1]>STEP:
            spans.append([s,s])
        else:
            spans[-1][1]=s
    return spans


def _summarize(chain,key,sections):
    body=[row for row in chain if 7.5<=row[2]<=15]
    # Count observed span, not the gap between isolated glimpses.
    observed=sum(b[0]-a[0] for a,b in pairwise(body) if b[0]-a[0]==STEP)
    if observed<10 or (observed<14 and not any(r[4] for r in body)):
        return None
    samples=[[s,round(t,3),round(w,3)] for s,t,w,_,_ in chain]
    intervals=_intervals(samples)
    flags=[]
    if len(intervals)>1:
        flags.append('fragmented_support')
    if not any(r[4] for r in body):
        flags.append('no_prior_band_match')
    if any(_open(sections,s,t-w/2,t+w/2) is None for s,t,w,_,_ in chain):
        flags.append('incomplete_section_support')
    return dict(id=key,groups=list(dict.fromkeys(g for r in chain for g in r[3])),
        sample_groups=[list(r[3]) for r in chain],station_ft=[chain[0][0],chain[-1][0]],samples=samples,intervals_ft=intervals,
        offset_ft=round(median(r[1] for r in body),3),width_ft=round(median(r[2] for r in body),3),
        observed_band_ft=observed,flags=flags,status='candidate',release_authorized=False)


def _changes(track,out):
    samples=track['samples']
    first,last=samples[0][0],samples[-1][0]
    near=median(p[2] for p in samples[:3])
    far=median(p[2] for p in samples[-3:])
    delta=far-near
    dx=median(p[1] for p in samples[-3:])-median(p[1] for p in samples[:3])
    out['deltas'].append(dict(track_id=track['id'],station_ft=[first,last],
        offset_change_ft=round(dx,3),width_change_ft=round(delta,3)))
    if abs(delta)<3 or last-first<20:
        return
    # A parallel lateral shift is not a taper. A single jump across a
    # visibility break is also insufficient. Require observed intermediate widths.
    change=[p for p in samples if min(near,far)+.7<p[2]<max(near,far)-.7]
    if len(change)<3 or change[-1][0]-change[0][0]<4:
        return
    lo=max(first,change[0][0]-STEP)
    hi=min(last,change[-1][0]+STEP)
    if any(b[0]-a[0]>10 or (b[2]-a[2])*(1 if delta>0 else -1)<-1.1
           for a,b in pairwise(samples) if a[0]<hi and b[0]>lo):
        return
    taper=dict(track_id=track['id'],groups=list(track['groups']),station_ft=[lo,hi],
        near_ft=near,far_ft=far,change='narrows_outward' if delta<0 else 'widens_outward',
        status='candidate',release_authorized=False)
    out['tapers'].append(taper)
    storage=[p for p in samples if p[0]<=lo and 7.5<=p[2]<=15]
    supported=sum(b-a for a,b in _intervals(storage))
    if 7.5<=near<=15 and far<=4.5 and delta<=-4 and first<95 and supported>=12:
        out['pockets'].append(dict(taper,station_ft=[first,last],taper_ft=[lo,hi],
            observed_storage_ft=supported,movement=None,
            alternatives=['turn_storage','merge_or_drop','painted_buffer']))


def track(scene,operations,entities):
    """Use only simultaneous adjacent stroke cuts. A track is never an approved lane."""
    result={}
    for arm in sorted(scene['arms'],key=lambda a:a['id']):
        key=arm['id']
        op=operations.get(key,{})
        road=scene.get('roads',{}).get('arms',{}).get(key,{})
        sections={r['station_ft']:r['intervals_ft'] for r in road.get('sections',[]) if 'intervals_ft' in r}
        out=dict(tracks=[],deltas=[],tapers=[],pockets=[],flags=[],release_authorized=False)
        samples=_pair_samples(scene,arm,entities,op,sections)
        for chain in _chains(samples,sections,op):
            row=_summarize(chain,f"{key}:track:{len(out['tracks'])+1}",sections)
            if row:
                out['tracks'].append(row)
                _changes(row,out)
        if not out['tracks']:
            out['flags'].append('insufficient_paired_strokes')
        result[key]=out
    return result
