"""Station-local directional hypotheses, independent of CAD and movement permissions.

Stations increase away from the junction. Offsets increase to the right
looking out. A municipal void may be an island and yellow may be a left
edge. Neither is by itself evidence for opposing traffic. All dimensions
are feet. Thresholds are conservative development filters, not standards.
"""
from collections import defaultdict
import math
import numpy as np


def _runs(points, step, shift):
    run = []
    for p in points:
        if run and (p[0]-run[-1][0] != step or
                    max(abs(p[i]-run[-1][i]) for i in (1,2)) > shift):
            yield run
            run = []
        run.append(p)
    if run:
        yield run


def _gaps(sections):
    gaps = []
    for s, parts in sorted(sections.items()):
        if len(parts) != 2:
            continue
        (a,b),(c,d) = sorted(parts)
        if min(b-a,d-c) >= 9 and 1.5 <= c-b <= 36:
            gaps.append([s,b,c])
    for run in _runs(gaps,5,4):
        if len(run) < 3:
            continue
        noses = []
        for (s,b,c),step in ((run[0],-5),(run[-1],5)):
            adjacent = sections.get(s+step,[])
            if len(adjacent)==1 and adjacent[0][0] <= b-1 and adjacent[0][1] >= c+1:
                noses.append(sorted([s,s+step]))
        yield dict(kind='municipal_gap',samples=run,nose_brackets_ft=noses,
                   source_ids=[f'section:{s}' for s,b,c in run],
                   flags=['median_or_island_unresolved'])


def _yellow_samples(scene,arm,e):
    """Retest actual stripe pixels against both local backgrounds."""
    rgb = scene['aerial']
    h,w = rgb.shape[:2]
    step = scene['step']
    angle = math.radians(arm['outbound_deg'])
    u,v = math.sin(angle),math.cos(angle)
    x,y = (np.asarray(e['geometry']['coordinates'])-scene['center']).T
    s,q = x*u+y*v,x*v-y*u
    if s[-1] < s[0]:
        s,q = s[::-1],q[::-1]
    if not np.all(np.diff(s)>0):
        return
    stations = np.arange(math.ceil(s[0]/2)*2,math.floor(s[-1]/2)*2+1,2)
    offset = np.interp(stations,s,q)
    valid = np.ones(len(stations),bool)
    scores = []
    for d in (0,-4,4):
        i = np.rint((h-1)/2-(stations*v-(offset+d)*u)/step).astype(int)
        j = np.rint((w-1)/2+(stations*u+(offset+d)*v)/step).astype(int)
        valid &= (i>=0)&(i<h)&(j>=0)&(j<w)
        i,j = i.clip(0,h-1),j.clip(0,w-1)
        for key in ('valid','pavement'):
            if key in scene:
                valid &= scene[key][i,j].astype(bool)
        r,g,b = rgb[i,j,:3].astype(float).T
        if not d:
            valid &= (r>=g)
        scores.append(np.minimum(r-b,2*(g-b)))
    valid &= (scores[0]>=20)&(scores[0]>=np.maximum(scores[1],scores[2])+10)
    for s,q in zip(stations[valid],offset[valid]):
        yield int(s),round(float(q),3)


def _paint(scene,arm,features):
    groups = defaultdict(list)
    if scene.get('aerial') is None:
        return
    for e in features:
        if (e['family']=='longitudinal' and e.get('group')
                and e['geometry']['type']=='LineString'):
            groups[e['group']].append(e)
    for group,lines in sorted(groups.items()):
        pairs = any(e.get('pattern') in ('double','combination') for e in lines)
        samples = defaultdict(list)
        for e in lines:
            if (e['status']!='reconstructed' or e.get('color')!='yellow_candidate'
                    or 'arm_assignment_needs_review' in e.get('flags',())
                    or 'registration_indeterminate' in e.get('issues',())):
                continue
            for s,q in _yellow_samples(scene,arm,e):
                samples[s].append((q,e['id'],e.get('component')))
        matched = []
        for s,obs in sorted(samples.items()):
            if len(obs)==1 and not pairs:
                matched.append([s,obs[0][0],obs[0][0]])
            elif (pairs and len(obs)==2 and obs[0][2]!=obs[1][2] and
                  .6<=abs(obs[0][0]-obs[1][0])<=2.3):
                matched.append([s,*sorted(x[0] for x in obs)])
        for run in _runs(matched,2,1.5):
            if len(run) >= 6:
                yield dict(kind='paired_yellow' if pairs else 'yellow_trace',
                           samples=run,group=group,nose_brackets_ft=[],
                           source_ids=sorted({o[1] for p in run for o in samples[p[0]]}),
                           flags=['marking_function_unresolved'])


def _anchors(scene,arm,tracks,features):
    """Limit each observed cue to a contiguous run of measured lane widths."""
    from paint_flow import _line
    refs = {e['id']:e for e in features if e.get('status')=='reconstructed'
            and e['family'] in ('limit_line','arrow')}
    anchors = defaultdict(set)
    for k,t in tracks.items():
        if t['direction']!='inbound':
            continue
        for cue in t.get('direction_evidence',()):
            e = refs.get(cue['ref'])
            if not e or cue['direction']!='inbound':
                continue
            if e['family']=='arrow':
                station = e['station_ft']
                near = [p for p in t['samples'] if abs(p[0]-station)<=1.1
                        and abs(p[1]-e['offset_ft'])<.33*p[2]]
            else:
                station,lo,hi = _line(scene,arm,e)
                near = [p for p in t['samples'] if -1<=p[0]-station<=15 and lo<p[1]<hi]
            if not near:
                continue
            contact = min(near,key=lambda p:abs(p[0]-station))[0]
            for run in _runs([p for p in t['samples'] if 7.5<=p[2]<=15],2,2):
                if run[0][0]<=contact<=run[-1][0]:
                    for s,q,w in run:
                        anchors[k,s].add(e['id'])
    return anchors


def _direction(scene,arm,sections,features,flow,row):
    net = arm.get('external') or {}
    if (net.get('status')!='matched' or net.get('inbound') is not True
            or net.get('outbound') is not True or net.get('lanes_out')==0):
        row['flags'].append('two_way_unconfirmed')
        return
    if net.get('lanes:both_ways') or net.get('reversible') or flow.get('conflicts'):
        row['flags'].append('network_or_flow_ambiguity')
        return
    exclude = {t['track_id'] for k in ('pockets','tapers') for t in flow.get(k,())}
    tracks = {t['id']:t for t in flow['tracks'] if t['id'] not in exclude}
    anchors = _anchors(scene,arm,tracks,features)
    # Ties at odd municipal stations use only one nearest track cross section.
    special = any(net.get(k) for k in ('parking','cycleway','transit'))
    for sep in row['separators']:
        hits = defaultdict(list)
        physical = sep['kind']=='municipal_gap'
        for s,lo,hi in sep['samples']:
            if not sections:
                continue
            st = min(sections,key=lambda x:abs(x-s))
            parts = sorted(sections[st])
            if abs(st-s)>2.5 or len(parts)!=(2 if physical else 1):
                continue
            lower,upper = [],[]
            for key,t in tracks.items():
                if not physical and sep['group'] not in t['groups']:
                    continue
                match = min(t['samples'],key=lambda p:abs(s-p[0]),default=None)
                if not match or abs(match[0]-s)>(1 if physical else 0):
                    continue
                station,q,width = match
                if not 9<=width<=13.5:
                    continue
                a,b = q-width/2,q+width/2
                margin = 11 if special else 5
                if q<lo and abs(b-lo)<=1.5 and a-parts[0][0]>=margin:
                    lower.append((key,station))
                if q>hi and abs(a-hi)<=1.5 and parts[-1][1]-b>=margin:
                    upper.append((key,station))
            if len(lower)!=1 or len(upper)!=1 or lower[0][1]!=upper[0][1]:
                continue
            left,right = lower[0][0],upper[0][0]
            refs = tuple(sorted(anchors.get(lower[0],())))
            if not refs:
                continue
            if tracks[right]['direction'] in ('inbound','conflict'):
                row['conflicts'].append(dict(separator_id=sep['id'],station_ft=s,
                      track_id=right,reason='opposing_side_direction_conflict'))
            elif tracks[right]['direction']=='unknown':
                hits[left,right,refs].append([s,lo,hi])
        for (anchor,target,refs),points in sorted(hits.items()):
            for run in _runs(points,5 if physical else 2,4 if physical else 1.5):
                if len(run)<(3 if physical else 6):
                    continue
                flags = set(sep['flags']+['use_unconfirmed'])
                for key in (anchor,target):
                    flags.update(tracks[key].get('flags',()))
                row['hypotheses'].append(dict(track_id=target,direction='outbound',
                    station_ft=[run[0][0],run[-1][0]],separator_id=sep['id'],
                    support=dict(anchor_track=anchor,inbound_refs=list(refs),
                                 way_id=net.get('way_id'),simultaneous_samples=len(run)),
                    flags=sorted(flags),verified=False,permission=None))


def analyze(scene,entities,flow):
    """Return an independent arm-keyed layer without altering observed tracks."""
    rows = {}
    for arm in scene['arms']:
        key = arm['id']
        road = scene.get('roads',{}).get('arms',{}).get(key,{})
        sections = {p['station_ft']:p['intervals_ft'] for p in road.get('sections',())}
        features = [e for e in entities if e.get('arm')==key]
        separators = list(_gaps(sections))+list(_paint(scene,arm,features))
        for i,sep in enumerate(separators):
            sep.update(id=f'{key}:separator:{i+1}',
                       station_ft=[sep['samples'][0][0],sep['samples'][-1][0]])
            if sep['kind']=='municipal_gap':
                sep['source_ids'] = [f'{key}:{ref}' for ref in sep['source_ids']]
        row = dict(separators=separators,hypotheses=[],flags=[],conflicts=[],
                   release_authorized=False)
        if separators and key in flow:
            _direction(scene,arm,sections,features,flow[key],row)
        rows[key] = row
    return rows


def totals(rows):
    rows = list(rows)
    separators = [sep for row in rows for sep in row['separators']]
    return dict(arms_with_separators=sum(bool(r['separators']) for r in rows),
                municipal_gaps=sum(s['kind']=='municipal_gap' for s in separators),
                nose_brackets=sum(len(s['nose_brackets_ft']) for s in separators),
                paired_yellow=sum(s['kind']=='paired_yellow' for s in separators),
                yellow_traces=sum(s['kind']=='yellow_trace' for s in separators),
                outbound_hypotheses=sum(len(r['hypotheses']) for r in rows),
                outbound_tracks=sum(len({h['track_id'] for h in r['hypotheses']}) for r in rows),
                conflict_samples=sum(len(r['conflicts']) for r in rows))
