"""Private, offline search cues for checking the direction of signal equipment.

A mapped corner location may represent several heads. Even a corroborating
pair says nothing about face azimuth, phase, permission, or current operation.
No markings or image-derived observations enter this test.
"""
import argparse
from collections import Counter, defaultdict
import gzip
import math
from pathlib import Path

import mapbox_vector_tile
from pmtiles.reader import MmapSource, Reader

import engineering_controls as controls
from la_corridor_review import IN, unproject
from placement import digest, encode, file_digest, parse, require

METHOD = 'ladot-corner-pair-v1'
# Geometric abstention screens in US survey feet and degrees, not design rules.
RULES = dict(max_radius_ft=100, min_forward_ft=20, max_error_deg=40,
             min_separation_deg=10, min_side_ft=8, max_depth_difference_ft=25)


def locations(path, keys):
    """Recover exact pinned tile positions using the original zero-based locator."""
    grouped = defaultdict(list)
    for key in sorted(set(keys)):
        z,x,y,i = map(int,key.split('/'))
        require(z==16 and i>=0 and 0<=x<2**z and 0<=y<2**z, 'Invalid signal locator')
        grouped[z,x,y].append((i,key))
    result = {}
    with path.open('rb') as f:
        reader = Reader(MmapSource(f))
        require(reader.header()['max_zoom']==16, 'Changed physical zoom')
        for (z,x,y), items in sorted(grouped.items()):
            raw = reader.get(z,x,y)
            require(raw, 'Missing signal tile')
            if raw.startswith(b'\x1f\x8b'):
                raw = gzip.decompress(raw)
            tile = mapbox_vector_tile.decode(raw,default_options={'y_coord_down':True})['physical_assets']
            for i,key in items:
                require(i<len(tile['features']), 'Missing physical record')
                row = tile['features'][i]
                p,g = row['properties'],row['geometry']
                require(g['type']=='Point' and p['asset_type']=='traffic_signal_head',
                        'Expected traffic signal equipment point')
                ll = unproject(x,y,*g['coordinates'],tile['extent'],z)
                require(ll, 'Buffered copy of a signal point')
                # The pinned edition has no face azimuth. A new schema requires review.
                require(set(p)=={'asset_type','label','obs_heads','zoned'}
                        and p['zoned']=='corner_parkway'
                        and type(p['obs_heads']) is int and p['obs_heads']>0,
                        'Changed physical signal schema')
                result[key] = dict(xy=IN(*ll),obs_heads=p['obs_heads'])
    return result


def assign(arms, origin, heads):
    """Use all arms as competitors, including unsigned, split and mixed approaches."""
    eligible = defaultdict(list)
    excluded = Counter()
    for key,p in sorted(heads.items()):
        dx,dy = (x-y for x,y in zip(p['xy'],origin,strict=True))
        distance = math.hypot(dx,dy)
        bearing = math.degrees(math.atan2(dx,dy))%360
        errors = sorted((abs((bearing-arm['bearing'])%360-180),aid)
                        for aid,arm in arms.items())
        error,aid = errors[0]
        angle = math.radians((arms[aid]['bearing']+180)%360)
        forward = dx*math.sin(angle)+dy*math.cos(angle)
        side = dx*math.cos(angle)-dy*math.sin(angle)
        if distance>RULES['max_radius_ft'] or forward<RULES['min_forward_ft']:
            excluded['outside_depth']+=1
        elif error>=RULES['max_error_deg']:
            excluded['outside_sector']+=1
        elif len(errors)>1 and errors[1][0]-error<=RULES['min_separation_deg']:
            excluded['competing_arm']+=1
        elif abs(side)<RULES['min_side_ft']:
            excluded['near_axis']+=1
        else:
            eligible[aid].append(dict(head_id=key,obs_heads=p['obs_heads'],
                forward_ft=round(forward,3),right_ft=round(side,3),offset_deg=round(error,3)))
    return eligible,dict(excluded)


def evidence(node, record, arms, facts, heads, origin):
    """Only a unique agency signal and a spatially distinct pair can corroborate."""
    eligible,excluded = assign(arms,origin,heads)
    result = {}
    for aid,arm in sorted(arms.items()):
        f = facts[aid]
        require(f['node']==node and arm['node']==node and f['outward_deg']==arm['bearing'],
                'Control identity mismatch')
        rows = f['signal_rows']
        signals = [r for r in f['nearby'] if r['row'] in rows and r['kind']=='Signal'
                   and r['source_type']=='agency' and not r['flags']]
        reasons = ['head_azimuth_unavailable','movement_unresolved']
        if rows:
            reasons.append('shares_inventory_with_signal_context')
        local = [p for p in eligible[aid] if p['head_id'] in f['head_ids']]
        left = [p for p in local if p['right_ft']<0]
        right = [p for p in local if p['right_ft']>0]
        pairs = [[l['head_id'],r['head_id']] for l in left for r in right
                 if abs(l['forward_ft']-r['forward_ft'])<=RULES['max_depth_difference_ft']]
        if record['issues'] or 'topology_unresolved' in f['flags']:
            status = 'topology_hold'
            reasons.append('network_ambiguity')
        elif not rows:
            status = 'no_matched_signal'
            reasons.append('no_unique_agency_match')
        elif (len(rows)!=1 or len(signals)!=1 or f['sign_rows'] or f['control']!='signal_context'
              or f['shared_head_ids']):
            status = 'conflict'
            reasons.append('competing_or_shared_evidence')
        elif not any(controls.agrees(arm['street'],signals[0][k]) for k in ('primary','cross')):
            status = 'conflict'
            reasons.append('approach_not_named')
        elif not pairs:
            status = 'insufficient_geometry'
            reasons.append('unpaired_placements')
        else:
            status = 'far_side_support'
            reasons.append('provisional_geometry_only')
        row = dict(node=node,status=status,provisional=status=='far_side_support',complete=False,
                   signal_rows=rows,sign_rows=f['sign_rows'],head_ids=[p['head_id'] for p in local],
                   placements=local,pairs=pairs if status=='far_side_support' else [],
                   excluded_at_node=excluded,inbound_deg=f['inbound_deg'],flags=reasons)
        # Bind the entire competition set so stale spatial evidence cannot be reused.
        row['version']=digest([METHOD,RULES,aid,arm['version'],f['version'],arms,heads,row])
        result[aid]=row
    return result


def build(graph_path, controls_path, cache, run):
    graph=parse(graph_path.read_bytes())
    snapshot=parse(controls_path.read_bytes())
    require(snapshot['graph']==file_digest(graph_path),'Signal evidence graph mismatch')
    facts=controls.audit(cache,run,graph)
    require(snapshot['arms']==facts,'Control evidence differs from pinned sources')
    source=cache/'inputs'/controls.PHYSICAL
    keys={i for f in facts.values() for i in f['head_ids']+f['shared_head_ids']}
    points=locations(source,keys)
    lock=parse(Path(__file__).with_name('la-source-lock.json').read_bytes())
    require(file_digest(source)==lock[controls.PHYSICAL]['sha256'],'Physical source changed during read')
    rows={}
    for key,site in sorted(graph['nodes'].items()):
        if site['kind']!='junction':
            continue
        arms={aid:graph['arms'][aid] for aid in site['legs']}
        unique={i:points[i] for k in arms for i in facts[k]['head_ids']}
        rows.update(evidence(key,site,arms,facts,unique,IN(*site['xy'])))
    expected={a for a,v in graph['arms'].items() if graph['nodes'][v['node']]['kind']=='junction'}
    require(set(rows)==expected,'Incomplete signal coverage')
    used=[h for r in rows.values() for h in r['head_ids']]
    require(len(used)==len(set(used)), 'Reused head assignment')
    inputs=dict(graph=snapshot['graph'],controls=file_digest(controls_path),matches=controls.MATCHES,
                physical=lock[controls.PHYSICAL]['sha256'],agency=lock[controls.CONTROLS]['sha256'])
    summary=dict(junctions=len({v['node'] for v in rows.values()}),approaches=len(rows),
                 status=dict(Counter(v['status'] for v in rows.values())),
                 distinct_source_points=len(points),unique_assigned_points=len(used),known_azimuths=0,
                 supported_junctions=len({v['node'] for v in rows.values() if v['provisional']}))
    return dict(schema=1,method=METHOD,rules=RULES,inputs=inputs,summary=summary,arms=rows,
                limitations=['No signal-face azimuth, movement or phase is available.',
                             'Placement reuses the context inventory. Count each source once.',
                             'Positive forward and right distances refer to the incoming heading at the graph node.'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--graph',type=Path,required=True)
    parser.add_argument('--controls',type=Path,required=True)
    parser.add_argument('--cache',type=Path,required=True)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    data=build(args.graph,args.controls,args.cache,args.run)
    from delivery_history import safe_private
    safe_private(args.out,args.out.parent)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    raw=encode(data)+b'\n'
    if args.out.exists():
        require(args.out.read_bytes()==raw,'Use a new path for a changed signal evidence edition')
    else:
        with args.out.open('xb') as f:
            f.write(raw)
    print(data['summary'])
    print(file_digest(args.out))
