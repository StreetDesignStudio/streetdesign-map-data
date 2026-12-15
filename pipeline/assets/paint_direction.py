"""Direction hypotheses on contiguous measured spacing intervals only.

Positive station is outward. Positive offset is to the right looking out.
Use a shared physical stripe, inboard stop position, available pavement and
directional evidence together. Never propagate an inferred direction or
convert it into a lane count or permission. Distances are screening filters
in US survey feet, not standards or estimates of positional accuracy.
"""
from collections import Counter,defaultdict
from paint_flow import _line,_network
from paint_tracks import STEP


def _veto(net,flow):
    tags=net.get('tags',{})
    if flow.get('conflicts') or flow.get('control',{}).get('basis')=='conflict':
        return 'control_or_operation_conflict'
    if flow.get('carriageway',{}).get('conflicts'):
        return 'separator_conflict'
    if not net or not net.get('way_id'):
        return 'missing_directional_record'
    if net.get('flags') or any('conditional' in k or 'reversible' in k for k in tags):
        return 'variable_or_conflicting_record'
    if net.get('reversible') or any(d.get('lanes:both_ways') not in (None,0,'0') for d in (net,tags)):
        return 'shared_or_reversible'
    if not (net.get('inbound') is True or net.get('outbound') is True):
        return 'undirected_record'


def _segments(track,features,sections):
    """One edge per two-foot span, with the real pair at both endpoints."""
    cuts={s:(q,w) for s,q,w in track['samples']}
    for row in track.get('sides',()):
        ev=row['evidence']
        ids=tuple(tuple(ev[k]['ids']) for k in ('left','right'))
        if not all(ids):continue
        if any(i not in features or features[i]['status']=='contradicted' or
               'unresolved_road_extent' in features[i].get('issues',()) for part in ids for i in part):
            continue
        for s in range(row['start_ft'],row['end_ft'],STEP):
            if s not in cuts or s+STEP not in cuts:continue
            q,w=cuts[s];r,v=cuts[s+STEP]
            if min(w,v)<8.5 or max(w,v)>14 or abs(w-v)>.9 or abs(q-r)>1:continue
            lo,hi=q-w/2,q+w/2
            left,right=r-v/2,r+v/2
            parts=[]
            for st,a,b in ((s,lo,hi),(s+STEP,left,right)):
                pos=min(sections,key=lambda k:(abs(st-k),k),default=None)
                if pos is None or abs(pos-st)>2.5:break
                cells=sections[pos]
                match=[(x,y) for x,y in cells if x<=a and b<=y]
                if len(match)!=1:break
                parts.append((len(cells),*match[0]))
            if len(parts)!=2 or parts[0][0]!=parts[1][0]:continue
            yield s,dict(lo=lo,hi=hi,last=[left,right],ids=ids,groups=tuple(ev['groups']),part=parts[0],
                         unknown=not ev['paired_fit'])


def _anchors(scene,arm,track,spans,features):
    """An arrow or stop position anchors one uninterrupted portion of a track."""
    directed=track['direction']
    if directed not in ('inbound','outbound'):return
    for cue in track['direction_evidence']:
        ref=cue['ref']
        e=features.get(ref)
        if not e or e['status']!='reconstructed' or cue['direction']!=directed:continue
        stop=None
        if e['family']=='limit_line':
            stop=_line(scene,arm,e)
            pos,lo,hi=stop
            contact=[s for s,p in spans.items() if -2<=s-pos<=15 and
                     min(p['hi'],hi)-max(p['lo'],lo)>=.7*(p['hi']-p['lo'])]
        elif e['family']=='arrow':
            pos=e['station_ft']
            contact=[s for s,p in spans.items() if s-1<=pos<=s+STEP+1 and
                     abs((p['hi']+p['lo'])/2-e['offset_ft'])<.33*(p['hi']-p['lo'])]
        else:continue
        if not contact:continue
        origin=min(contact,key=lambda s:abs(pos-s))
        lo=hi=origin
        while lo-STEP in spans:lo-=STEP
        while hi+STEP in spans:hi+=STEP
        for s in range(lo,hi+STEP,STEP):yield s,ref,stop


def _adjacent(anchor,target):
    for sign,i,j,contact in ((1,1,0,'hi'),(-1,0,1,'lo')):
        if anchor['groups'][i]!=target['groups'][j] or anchor['ids'][i]!=target['ids'][j]:continue
        edge=target['lo' if sign==1 else 'hi']
        if abs(anchor[contact]-edge)>.01 or abs(anchor['last'][i]-target['last'][j])>.01:continue
        return sign,edge,anchor['ids'][i]


def _resolve(net,source,a,t,s,stop,features):
    """Require directional record, traffic-side order and positive local evidence."""
    joint=_adjacent(a,t)
    if not joint or a['part']!=t['part']:return
    sign,edge,ids=joint
    n,lo,hi=t['part']
    if n!=1:return  # median cases require the independent gap matcher
    stripes=[features[k] for k in ids]
    yellow=any(e.get('color')=='yellow_candidate' for e in stripes)
    white=all(e.get('color')=='white_candidate' and e['status']=='reconstructed' for e in stripes)
    if any(e.get('pattern') in ('combination','double') for e in stripes):return
    if any(e.get('contrast',0)<.20 for e in stripes):return
    incoming=source=='inbound'
    if net.get(source) is not True:return
    if net.get('lanes_in' if incoming else 'lanes_out')==0:return
    # A curbside band could be parking, a buffer, or a bicycle treatment.
    def facility(tags):
        return (any(v not in ('no','none') for v in tags.values())
                if isinstance(tags,dict) else bool(tags))
    special=any(facility(net.get(k)) for k in ('parking','cycleway','transit'))
    if min(t['lo']-lo,hi-t['hi'])<(9 if special else 4):return
    if stop:
        pos,start,end=stop
        if not incoming or not -2<=s-pos<=58:return
        covered=min(end,t['hi'])-max(start,t['lo'])
        if not yellow and covered>=.78*(t['hi']-t['lo']) and s-pos<=30:
            return 'inbound','same_stop_face'
        # A sufficiently wide stop line ending at a sustained shared divider
        # can differentiate opposing use even when color is indeterminate.
        # Staggered stops and left-turn bays remain competing explanations.
        if (sign==1 and not white and net.get('outbound') is True
                and net.get('lanes_in') and net.get('lanes_out')
                and end-start>=max(18,7.5*net['lanes_in'])
                and abs(edge-end)<=2.25 and hi-edge>=8*net['lanes_out']
                and edge-lo>=8*net['lanes_in'] and start-lo<=14
                and all(e.get('pattern')=='solid' and e['length_ft']>=18 for e in stripes)):
            return 'outbound','stop_termination_and_two_way_section'
    # A light divider outside a directed track is only a same-direction cue
    # if the section has room and a corresponding directional lane record.
    count=net.get('lanes_in' if incoming else 'lanes_out')
    other='outbound' if incoming else 'inbound'
    if (not white or yellow or not count or count<2 or net.get(other) is None
            or (stop and sign==1)):return
    if net.get(other) is False:
        return source,'shared_white_oneway'
    if sign==(-1 if incoming else 1):
        return source,'shared_white_outer_band'


def _infer(scene,arm,features,flow):
    result=dict(hypotheses=[],conflicts=[],flags=[],release_authorized=False)
    net=_network(arm)
    reason=_veto(net,flow)
    if reason:
        result['flags'].append(reason)
        return result
    road=scene.get('roads',{}).get('arms',{}).get(arm['id'],{})
    sections={p['station_ft']:p['intervals_ft'] for p in road.get('sections',())}
    blocked={item['track_id'] for src in (flow,flow.get('storage',{})) for family in ('tapers','pockets')
             for item in src.get(family,())}
    tracks={t['id']:t for t in flow['tracks'] if t['id'] not in blocked}
    cuts={k:dict(_segments(t,features,sections)) for k,t in tracks.items()}
    votes=defaultdict(list)
    stop_ids={i for i,e in features.items() if e['family']=='limit_line' and e['status']!='contradicted'}
    for key,t in tracks.items():
        for s,ref,stop in _anchors(scene,arm,t,cuts[key],features):
            if stop and len(stop_ids)!=1:continue
            for target,tr in tracks.items():
                if target==key or s not in cuts[target] or tr['direction']!='unknown':continue
                a,p=cuts[key][s],cuts[target][s]
                claim=_resolve(net,t['direction'],a,p,s,stop,features)
                if claim:
                    direction,basis=claim
                    votes[target,direction,basis,key,(ref,),p['groups']].append(s)
    # Municipal openings and chromatic separators require a distinct opposing
    # anchor. Clip their extents to simultaneous observed lane intervals.
    for h in flow.get('carriageway',{}).get('hypotheses',()):
        k=h['track_id'];anchor=h['support']['anchor_track']
        if k not in tracks or anchor not in tracks or tracks[k]['direction']!='unknown':continue
        refs=tuple(h['support']['inbound_refs'])
        if not refs or any(i not in features for i in refs) or net.get('outbound') is not True:continue
        start,end=h['station_ft']
        for s,p in cuts[k].items():
            if start<=s and s+STEP<=end and s in cuts[anchor]:
                votes[k,'outbound','opposing_separator',anchor,refs,p['groups']].append(s)
    support=defaultdict(list)
    for (k,direction,basis,anchor,refs,groups),stations in sorted(votes.items()):
        spans=[]
        for s in sorted(set(stations)):
            if spans and spans[-1][1]==s:spans[-1][1]=s+STEP
            else:spans.append([s,s+STEP])
        for lo,hi in spans:
            if hi-lo<8:continue
            if basis=='stop_termination_and_two_way_section':
                if lo-_line(scene,arm,features[refs[0]])[0]>24:continue
            sample=range(lo,hi,STEP)
            flags=['use_unconfirmed']
            if any(cuts[t][s]['unknown'] for s in sample for t in (anchor,k)):
                flags.append('unresolved_boundary_evidence')
            if basis=='stop_termination_and_two_way_section':
                flags.append('staggered_stop_or_turn_bay_possible')
            evidence=dict(anchor_track=anchor,refs=list(refs),way_id=net['way_id'],groups=list(groups),
                stripe_ids=sorted({i for s in sample for side in cuts[k][s]['ids'] for i in side}))
            support[k].append(dict(track_id=k,direction=direction,station_ft=[lo,hi],
                intervals_ft=[[lo,hi]],reason=basis,evidence=evidence,flags=flags,verified=False,
                permission=None,release_authorized=False))
    for k,claims in sorted(support.items()):
        if len({h['direction'] for h in claims})>1:
            result['conflicts'].append(dict(track_id=k,reason='inconsistent_direction_evidence'))
            continue
        result['hypotheses'].extend(claims)
    # Reject every claim competing for the same recorded slot. Never
    # choose the first track just because detection order happened to vary.
    cells=defaultdict(set)
    for k,t in tracks.items():
        for s in cuts[k]:cells[t['direction'],s].add(k)
    for h in result['hypotheses']:
        for s in range(*h['station_ft'],STEP):cells[h['direction'],s].add(h['track_id'])
    veto=set()
    for (d,s),names in cells.items():
        if d=='unknown':continue
        slots=net.get('lanes_in' if d=='inbound' else 'lanes_out')
        if slots is not None and len(names)>slots:
            veto.update(k for k in names if tracks[k]['direction']=='unknown')
    if veto:
        result['hypotheses']=[h for h in result['hypotheses'] if h['track_id'] not in veto]
        result['conflicts'].extend(dict(track_id=k,reason='direction_exceeds_record') for k in sorted(veto))
    return result


def analyze(scene,entities,flow):
    return {a['id']:_infer(scene,a,{e['id']:e for e in entities if e.get('arm')==a['id']},flow[a['id']])
            for a in scene['arms']}


def totals(rows):
    rows=list(rows)
    items=[h for r in rows for h in r['hypotheses']]
    pairs={(h['track_id'],h['direction']) for h in items}
    area={(h['track_id'],s) for h in items for s in range(*h['station_ft'],STEP)}
    return dict(inferred_tracks=len({k for k,d in pairs}),inferred_ft=STEP*len(area),
                inbound_tracks=sum(d=='inbound' for k,d in pairs),
                outbound_tracks=sum(d=='outbound' for k,d in pairs),
                reasons=dict(Counter(h['reason'] for h in items)),
                conflicts=sum(len(r['conflicts']) for r in rows),verified_permissions=0)


def withheld_cues(records):
    """Internal agreement only. Remove one entire cue family on each arm.

    Freeze measured band geometry. Remove all same-family siblings, derived
    controls on tracks, and precomputed separator/turn hypotheses. Rebuild
    directional links from the remaining family and test at the original
    measured contact. No unaided direction claims or field truth.
    """
    from paint_flow import _control,_attach
    counts=defaultdict(Counter)
    for rec in records.values():
        for arm in rec['arms']:
            key=arm['id'];source=rec['flow'][key]
            if source['control'].get('basis')=='conflict':continue
            rows={e['id']:e for e in rec['entities'] if e['arm']==key}
            for family in ('arrow','limit_line'):
                targets=[]
                for t in source['tracks']:
                    for cue in t['direction_evidence']:
                        mark=rows.get(cue['ref'])
                        if not mark or mark['family']!=family or t['direction'] not in ('inbound','outbound'):continue
                        pos=mark['station_ft'] if family=='arrow' else _line(rec,arm,mark)[0]
                        contact=min(t['samples'],key=lambda p:abs(p[0]-pos))[0]
                        targets.append((t['id'],t['direction'],contact))
                if not targets:continue
                retained={k:e for k,e in rows.items() if e['family']!=family}
                tracks=[dict(t) for t in source['tracks']]
                control=_control(arm)
                _attach(arm,rec,retained.values(),tracks,control)
                flow=dict(tracks=tracks,control=control,tapers=source.get('tapers',[]),
                          pockets=source.get('pockets',[]))
                other=_infer(rec,arm,retained,flow)
                for k,expected,at in targets:
                    labels=set()
                    # Another source on the same track can only corroborate
                    # the target when its measured coverage reaches that cut.
                    sections={p['station_ft']:p['intervals_ft'] for p in
                              rec['roads']['arms'][key].get('sections',())}
                    for t in tracks:
                        if t['id']!=k or t['direction'] not in ('inbound','outbound'):continue
                        spans=dict(_segments(t,retained,sections))
                        if any(s<=at<=s+STEP for s,_,_ in _anchors(rec,arm,t,spans,retained)):
                            labels.add(t['direction'])
                    labels.update(h['direction'] for h in other['hypotheses'] if h['track_id']==k
                                  and h['station_ft'][0]<=at<=h['station_ft'][1])
                    c=counts[family];c['tested']+=1;c['target_'+expected]+=1
                    if not labels:c['abstained']+=1
                    elif labels=={expected}:c['supported']+=1
                    else:c['opposed']+=1
    return {family:{name:c[name] for name in ('tested','target_inbound','target_outbound',
            'supported','opposed','abstained')} for family,c in counts.items()}
