"""Provisional operating interpretations, bound to measured lane intervals.

An arm points out of the intersection. A positive lateral coordinate is
driver-left when arriving. No routing tags, turn cues or standards authorize
painting across an unobserved gap or grant a permitted movement.
"""
from collections import Counter,defaultdict
from math import sin,cos,radians
from statistics import mean
from placement import require,parse,file_digest


def bind(graph_path,controls,context,expected,as_of):
    """Use a single hash-pinned, versioned pair of companion archives."""
    if not context and not expected:return {}
    require(context and expected and file_digest(context)==expected,'Unpinned operating context')
    data=parse(context.read_bytes())
    graph=parse(graph_path.read_bytes())
    h=file_digest(graph_path)
    require(data['schema']==1 and data['release_authorized'] is False,'Invalid operating context')
    signal,ways=data['signals'],data['network']
    require(signal['inputs']['graph']==ways['graph_sha256']==h,'Operating graph changed')
    require(controls and signal['inputs']['controls']==file_digest(controls),'Operating controls changed')
    require(signal['schema']==ways['schema']==1,'Invalid evidence version')
    eligible={k for k,v in graph['arms'].items() if graph['nodes'][v['node']]['kind']=='junction'}
    require(set(signal['arms'])==eligible and set(ways['arms'])==set(graph['arms']),
            'Incomplete directional evidence')
    require(ways['release_authorized'] is False,'Unheld network evidence')
    refs={}
    for k in sorted(eligible):
        arm=graph['arms'][k]
        s,w=signal['arms'][k],ways['arms'][k]
        require(arm['node']==s['node']==w['node'],'Wrong operating evidence owner')
        require(s['complete'] is False and (s['status']=='far_side_support')==s['provisional'],
                'Invalid provisional control')
        if w.get('edit_timestamp') and w['edit_timestamp'][:10]>str(as_of):
            w=dict(node=arm['node'],status='later_than_analysis')
        refs[k]=dict(signal_support=s,external=w)
    return refs


def _network(arm):
    tags=arm.get('external') or {}
    return tags if tags.get('status')=='matched' else {}


def _control(arm):
    a=arm.get('control','unknown')
    w=_network(arm)
    b=w.get('control_in')
    s=arm.get('signal_support',{})
    # The head locations and signal_context are correlated; never vote twice.
    far=s.get('status')=='far_side_support' and s.get('provisional') is True
    direct=a if a in ('stop','yield') else None
    if (a=='mixed' or (direct and b and b!=direct) or
            (a=='signal_context' and b in ('stop','yield')) or
            (w.get('inbound') is False and (direct or b))):
        mode,kind='conflict',None
    elif direct:
        mode,kind='agency_and_map' if direct==b else 'agency_sign',direct
    elif b in ('signal','stop','yield'):
        mode,kind='mapped_direction',b
    elif far and a=='signal_context':
        mode,kind='equipment_hypothesis','signal'
    else:
        mode,kind='context_only' if a=='signal_context' else 'unknown',None
    return dict(kind=kind,basis=mode,agency=a,mapped=b,far_side=far,verified=False)


def _line(scene,arm,e):
    b=radians(arm['outbound_deg']);x,y=scene['center']
    p=e['geometry']['coordinates']
    if e['geometry']['type']=='Polygon':p=p[0][:-1]
    st=[((i-x)*sin(b)+(j-y)*cos(b),(i-x)*cos(b)-(j-y)*sin(b)) for i,j in p]
    return mean(a for a,b in st),min(b for a,b in st),max(b for a,b in st)


def _attach(arm,scene,features,tracks,control):
    """Link evidence to an actual sampled width. No spanning an occluded interval."""
    evidence=defaultdict(list)
    net=_network(arm)
    for e in features:
        if e.get('status')!='reconstructed' or 'arm_assignment_needs_review' in e.get('flags',[]):continue
        fam=e['family']
        if fam=='limit_line':
            # A recorded incoming direction plus junction signal context can
            # corroborate an observed approach stripe. It never resolves the
            # signal face, movement, or stop control on the entire arm.
            known=control['kind'] in ('stop','signal')
            incoming=(net.get('inbound') is True and net.get('junction_control')=='signal'
                      and control['agency']=='signal_context')
            if (not known and not incoming) or control['basis']=='conflict':continue
            station,lo,hi=_line(scene,arm,e)
            for t in tracks:
                # Only the contiguous portion immediately upstream of this line.
                near=[p for p in t['samples'] if -1<=p[0]-station<=15 and 7.5<=p[2]<=15]
                if not near:continue
                s,q,w=min(near)
                overlap=max(0,min(hi,q+w/2)-max(lo,q-w/2))
                if overlap>=.7*w and lo<q<hi:
                    evidence[t['id']].append(('inbound','limit_line' if known else 'limit_and_network',e['id']))
        elif fam=='arrow':
            if any(f in e['flags'] for f in ('partial','ambiguous_class','line_overlap')):continue
            matches=[]
            for t in tracks:
                if any(abs(s-e['station_ft'])<=1.1 and abs(q-e['offset_ft'])<.33*w and
                       7.5<=w<=15 for s,q,w in t['samples']):matches.append(t)
            if len(matches)!=1:continue
            diff=abs((e['heading_deg']-arm['outbound_deg']+180)%360-180)
            if diff<=22 or diff>=158:
                evidence[matches[0]['id']].append(('inbound' if diff>=158 else 'outbound','arrow',e['id']))
    for t in tracks:
        key=t['id']
        # A mapped edge can describe only one carriageway of a divided
        # road. It can contradict a measured heading but cannot assign
        # direction to all the intervals within a municipal road outline.
        dirs={d for d,_,_ in evidence[key]}
        if len(dirs)==1 and net.get(next(iter(dirs))) is False:
            evidence[key].append(('veto','oneway_conflict',net['way_id']))
            dirs.add('veto')
        value=next(iter(dirs)) if len(dirs)==1 else 'conflict' if dirs else 'unknown'
        t.update(direction=value,direction_evidence=[dict(direction=d,source=k,ref=i)
                 for d,k,i in evidence[key]],turn_cue=None,permissions=None)


def _sections(tracks,net):
    # Simultaneous sections, never add counts from different station ranges.
    hits=defaultdict(list)
    for track in tracks:
        for s,q,w in track['samples']:
            if 7.5<=w<=15:hits[s].append((q,w,track))
    sections=[];tags=net.get('turns_in');expected=net.get('lanes_in')
    align=defaultdict(list)
    for s,items in sorted(hits.items()):
        items.sort(key=lambda item:-item[0])
        incoming=[r for r in items if r[2]['direction']=='inbound']
        ids=[r[2]['id'] for r in incoming]
        ordered=bool(incoming) and all(.0<=a[0]-b[0]-(a[1]+b[1])/2+.35<=1.85 for a,b in zip(incoming,incoming[1:]))
        agree=bool(tags and expected and expected==len(ids)==len(tags) and ordered)
        # A hidden interval or a different strip between known lanes breaks the match.
        if agree:
            for k,v in zip(ids,tags):align[k].append((s,v))
        sections.append(dict(station_ft=s,tracks=[i[2]['id'] for i in items],inbound=ids,
            outbound=[r[2]['id'] for r in items if r[2]['direction']=='outbound'],alignment_candidate=agree))
    for t in tracks:
        labels=align[t['id']]
        if len({tag for s,tag in labels})==1 and any(b[0]-a[0]==2 for a,b in zip(labels,labels[1:])):
            val=labels[0][1]
            if val and val not in ('none','unknown'):
                t['turn_cue']=dict(tag=val,way_id=net['way_id'],basis='directional_record_and_order',
                                  stations_ft=[s for s,_ in labels],verified=False)
    return sections


def resolve(scene,traces,movement,entities):
    result={}
    for a in scene['arms']:
        key=a['id'];net=_network(a);arm=traces[key]
        features=[e for e in entities if e.get('arm')==key]
        mode=_control(a);tracks=arm['tracks']
        _attach(a,scene,features,tracks,mode)
        samples=_sections(tracks,net)
        directions=Counter(t['direction'] for t in tracks)
        projected=max([len(s['inbound']) for s in samples],default=0)
        flags=[]
        if mode['basis']=='conflict':
            for t in tracks:t['turn_cue']=None
        by_id={e['id']:e for e in features if e.get('id')}
        unresolved={e['group'] for e in features if e['family']=='longitudinal' and e.get('status')!='reconstructed'}
        for t in tracks:
            if unresolved.intersection(t['groups']):t['flags'].append('unresolved_boundary_evidence')
            if not t['turn_cue']:continue
            claims=set(t['turn_cue']['tag'].split(';'))
            for obs in t['direction_evidence']:
                if obs['source']!='arrow':continue
                arrow=set(by_id[obs['ref']]['arrow_kind'].split('-'))
                if not arrow.issubset(claims):
                    t['flags'].append('arrow_and_turn_record_disagree')
                    flags.append('arrow_and_turn_record_disagree')
                    t['turn_cue']=None
                    break
        if net.get('lanes_in') and projected>net['lanes_in']:flags.append('more_inbound_tracks_than_record')
        if net.get('inbound') is False and projected:flags.append('opposing_oneway')
        if directions['conflict']:flags.append('contradictory_track_direction')
        if mode['basis']=='conflict':flags.append('control_conflict')
        for e in features:
            e['control_basis']=mode['basis']
            e['control_candidate']=mode['kind']
            if e['family']=='longitudinal':
                attached=[t['id'] for t in tracks if e['group'] in t['groups'] and any(
                    e['station_ft'][0]<=s<=e['station_ft'][1] for s,_,_ in t['samples'])]
                if attached:e['adjacent_tracks']=attached
        result[key]=dict(**arm,control=mode,sections=samples,record_in=net.get('lanes_in'),
            record_out=net.get('lanes_out'),possible_movements=[],conflicts=flags,
            observed_inbound_peak=projected,permission=None)
    byid={a['id']:a for a in scene['arms']}
    for key,row in result.items():
        for kind,options in movement[key]['receiving_legs'].items():
            for leg in options:
                k=leg['arm']
                net=_network(byid[k])
                facing=[t['id'] for t in result[k]['tracks'] if t['direction']=='outbound']
                if net.get('outbound') is False:
                    state='conflict' if facing else 'opposing_oneway'
                elif not leg.get('open_ft'):state='opening_unresolved'
                elif facing:state='outbound_track'
                elif net.get('outbound') is True:state='directional_record'
                else:state='geometry_only'
                row['possible_movements'].append(dict(kind=kind,to=k,deflection_deg=leg['deflection_deg'],
                    support=state,receiving_tracks=facing,ambiguous=len(options)>1,permitted=None))
        for t in row['tracks']:
            if not t['turn_cue']:continue
            claims=set(t['turn_cue']['tag'].split(';')).intersection(('left','through','right'))
            for target in sorted(claims):
                legs=[m for m in row['possible_movements'] if m['kind']==target]
                if legs and all(m['support']=='opposing_oneway' for m in legs):
                    row['conflicts'].append('recorded_turn_without_receiving_direction')
    return result


def totals(rows):
    rows=list(rows)
    tracks=[t for r in rows for t in r['tracks']]
    return dict(approaches=len(rows),with_tracks=sum(bool(r['tracks']) for r in rows),
        tracks=len(tracks),sampled_sections=sum(len(t['samples']) for t in tracks),
        directions=dict(Counter(t['direction'] for t in tracks)),
        turn_cues=sum(bool(t['turn_cue']) for t in tracks),tapers=sum(len(r['tapers']) for r in rows),
        pockets=sum(len(r['pockets']) for r in rows),controls=dict(Counter(r['control']['basis'] for r in rows)),
        receiving=dict(Counter(m['support'] for r in rows for m in r['possible_movements'])),
        network_lane_count_records=sum(r['record_in'] is not None for r in rows),
        conflicts=dict(Counter(f for r in rows for f in r['conflicts'])),verified_permissions=0)

if __name__=='__main__':
    import argparse
    from pathlib import Path
    from delivery_history import safe_private
    from placement import encode
    p=argparse.ArgumentParser(description='Package two pinned directional evidence sources')
    for key in ('signal','network','out'):p.add_argument(key,type=Path)
    args=p.parse_args()
    signals,network=(parse(src.read_bytes()) for src in (args.signal,args.network))
    require(signals['inputs']['graph']==network['graph_sha256'],'Graph mismatch at assembly')
    require(network['release_authorized'] is False,'Unexpected network role')
    data=dict(schema=1,signals=signals,network=network,release_authorized=False)
    out=safe_private(args.out,args.out.parent)
    with out.open('xb') as f:f.write(encode(data)+b'\n')
    print(file_digest(out))
