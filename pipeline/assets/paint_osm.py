"""Private directional road evidence for the pavement producer.

Optional extraction dependency: osmium==4.4.0. The ordinary replay needs only
the pinned, attribute-only output. All matches describe mapped context. They
do not authorize movements, settle control, or determine marking geometry.
See wiki.openstreetmap.org/wiki/Key:turn:lanes, Key:oneway and Key:lanes.
"""
import argparse
from collections import Counter, defaultdict
from math import atan2, degrees, sin, cos, radians, hypot
from pathlib import Path
import re

from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from delivery_history import safe_private
from engineering_controls import street
from placement import TO_FT, encode, file_digest, parse, require

MOTOR = ('primary','secondary','tertiary','residential','unclassified','living_street',
         'primary_link','secondary_link','tertiary_link','trunk','trunk_link')
CONTROLS = {'traffic_signals':'signal','stop':'stop','give_way':'yield'}
PROVENANCE = '© OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright)'


def name_parts(name):
    # Split out compass prefixes only when the street also has a base and type.
    parts = name.strip().upper().split()
    if len(parts)>=3 and parts[0] in ('NORTH','SOUTH','EAST','WEST'):
        parts[0]=parts[0][0]
    if parts:
        parts[-1]={'PLAZA':'PLZ','HIGHWAY':'HWY','PARKWAY':'PKWY'}.get(parts[-1],parts[-1])
    return street(' '.join(parts))


def extract(graph, filename):
    """Filter the regional PBF in a single pass. Never emit reference way coordinates."""
    import osmium
    nodes = [row['xy'] for row in graph['nodes'].values()]
    x,y=zip(*nodes)
    left,right,bot,top=min(x)-.003,max(x)+.003,min(y)-.003,max(y)+.003
    names={name_parts(a['street'])[1] for a in graph['arms'].values()}
    keep=osmium.filter.TagFilter(*(('highway',v) for v in (*MOTOR,*CONTROLS)))
    stream=osmium.FileProcessor(str(filename),osmium.osm.NODE|osmium.osm.WAY).with_locations().with_filter(keep)
    controls={}
    ways=[]
    for obj in stream:
        if obj.is_node():
            if bot<=obj.lat<=top and left<=obj.lon<=right:
                controls[obj.id]=dict(tags=dict(obj.tags),version=obj.version)
            continue
        street_name=obj.tags.get('name','')
        if not street_name or name_parts(street_name)[1] not in names:
            continue
        shape=[(n.ref,n.lon,n.lat) for n in obj.nodes if n.location.valid()]
        if len(shape)!=len(obj.nodes) or len(shape)<2 or not any(
            left<=a<=right and bot<=b<=top for _,a,b in shape):
            continue
        ways.append(dict(id=obj.id,tags=dict(obj.tags),version=obj.version,
                         edit=str(obj.timestamp),refs=[n for n,_,_ in shape],
                         points=[TO_FT(a,b) for _,a,b in shape]))
    return ways,controls


def lane_facts(tags, towards):
    """Read directional lane attributes in driver order, never split a road total."""
    flags=set()
    one=tags.get('oneway')
    direction={'yes':'forward','true':'forward','1':'forward','-1':'backward'}.get(one)
    unknown=one not in (None,'no','0','false') and direction is None
    if unknown or any('conditional' in k and ('oneway' in k or 'lanes' in k) for k in tags):
        flags.add('variable_or_unknown_operation')
    cols={}
    for d in ('forward','backward'):
        raw=tags.get('lanes:'+d)
        turns=tags.get('turn:lanes:'+d)
        if d==direction:
            for k,v in [('lanes',raw),('turn:lanes',turns)]:
                if v is not None and k in tags and v!=tags[k]:
                    flags.add('contradictory_directional_tags')
            raw=raw or tags.get('lanes')
            turns=turns or tags.get('turn:lanes')
        count=None
        if raw is not None:
            if re.fullmatch(r'[1-9]|1[0-9]',raw):
                count=int(raw)
            else:
                flags.add('ambiguous_lane_count')
        cells=turns.split('|') if turns else None
        if cells and count is not None and len(cells)!=count:
            flags.add('turn_count_conflict')
            cells=None
        travel=None
        if direction:
            travel=(direction==d)
            if not travel and (count or turns):
                flags.add('contradictory_directional_tags')
        elif one in ('no','0','false') or count or turns:
            travel=True
        cols[d]=(travel,count,cells)
    if not direction and any(k in tags for k in ('lanes','turn:lanes')):
        if 'turn:lanes' in tags:flags.add('undirected_turns')
        if tags.get('lanes','').isdigit():
            specified=sum(k[1] or 0 for k in cols.values())
            shared=tags.get('lanes:both_ways','0')
            if shared.isdigit():
                specified+=int(shared)
            if specified>int(tags['lanes']):
                flags.add('contradictory_directional_tags')
    if flags.intersection({'variable_or_unknown_operation','contradictory_directional_tags'}):
        cols={k:(None,None,None) for k in cols}
    other='backward' if towards=='forward' else 'forward'
    return dict(inbound=cols[towards][0],outbound=cols[other][0],
                lanes_in=cols[towards][1],lanes_out=cols[other][1],
                turns_in=cols[towards][2],flags=sorted(flags))


def _surface(t):
    return (t.get('highway') in MOTOR and t.get('layer','0')=='0' and
            all(t.get(k,'no')=='no' for k in ('bridge','tunnel','area','covered')) and
            t.get('junction') not in ('roundabout','circular') and
            not any(t.get(k) in ('no','private') for k in ('motor_vehicle','access','vehicle')))


def _compatible(a,b):
    return bool(a[1] and a[1]==b[1] and (not a[0] or not b[0] or a[0]==b[0]))


def _edge(way,index,step,origin,bearing):
    # The graph provides a local search direction, never an alignment to draw.
    if index+step<0 or index+step>=len(way['points']):return None
    pts=way['points'][index::step]
    curve=LineString(pts)
    if curve.length<12:return None
    probe=curve.interpolate(min(curve.length,55))
    x,y=pts[0]
    az=degrees(atan2(probe.x-x,probe.y-y))
    angle=abs((az-bearing+180)%360-180)
    a=radians(bearing)
    miss=abs((probe.x-origin[0])*cos(a)-(probe.y-origin[1])*sin(a))
    if angle>18 or miss>21:return None
    return dict(way=way,index=index,step=step,angle=round(angle,2),miss=round(miss,2))


def _control(edge,controls,junctions,direction):
    w,i,d=edge['way'],edge['index'],edge['step']
    rows=[]
    distance=0
    for j in range(i+d,len(w['points']) if d>0 else -1,d):
        last,here=w['points'][j-d],w['points'][j]
        distance+=hypot(here[0]-last[0],here[1]-last[1])
        ref=w['refs'][j]
        if distance>115 or ref in junctions:break
        if ref not in controls or distance<6:continue
        data=controls[ref]
        t=data['tags']
        kind=t['highway']
        directions={t[k] for k in ('direction',kind+':direction') if k in t}
        ok=directions=={direction} and t.get('traffic_signals') not in ('crossing','emergency','bus_priority')
        rows.append(dict(node_id=ref,version=data['version'],kind=CONTROLS[kind],
                         directions=sorted(directions),along_ft=round(distance,2),applicable=ok))
    return rows


def _empty(node,reason):
    return dict(node=node,status=reason,way_id=None,inbound=None,outbound=None,
                lanes_in=None,lanes_out=None,turns_in=None,control_in=None,junction_control=None,
                highway=None,cycleway={},parking={},transit={},flags=[],provisional=True,
                release_authorized=False)


def _match(node,anchor,dist,edge,controls,junctions):
    w=edge['way']
    tags=w['tags']
    direction='forward' if edge['step']==-1 else 'backward'
    row=_empty(node,'matched')
    row.update(lane_facts(tags,direction))
    if anchor in controls:
        # A shared signal node maps the intersection. It cannot name a leg.
        row['junction_control']=CONTROLS[controls[anchor]['tags']['highway']]
        row['junction_control_version']=controls[anchor]['version']
    rows=_control(edge,controls,junctions,direction)
    applicable={x['kind'] for x in rows if x['applicable']}
    if len(applicable)==1 and row['inbound'] is not False:
        row['control_in']=next(iter(applicable))
    elif applicable:
        row['flags'].append('contradictory_controls')
    if any(len(x['directions'])!=1 for x in rows):
        row['flags'].append('uncertain_control_orientation')
    # Keep directional and shared-lane tags separate, including empty lane slots.
    def group(names):
        return {k:v for k,v in tags.items() if set(k.split(':')).intersection(names)}
    row.update(way_id=w['id'],way_version=w['version'],edit_timestamp=w['edit'],name=tags['name'],
               anchor_id=anchor,anchor_distance_ft=round(dist,2),inbound_way_direction=direction,
               heading_error_deg=edge['angle'],probe_offset_ft=edge['miss'],highway=tags['highway'],
               tags=group({'lanes','turn','oneway'}),cycleway=group({'cycleway'}),
               parking=group({'parking'}),transit=group({'bus','psv','busway'}),
               access=group({'vehicle','access','motor_vehicle','motorcar'}),control_observations=rows)
    return row


def match(graph,ways,controls):
    """Require a shared OSM road junction and a unique matching named half-edge."""
    by_ref=defaultdict(list)
    points={}
    for w in ways:
        if not _surface(w['tags']):continue
        name=name_parts(w['tags']['name'])
        for i,ref in enumerate(w['refs']):
            points[ref]=w['points'][i]
            by_ref[ref].append((name,w,i))
    anchors=sorted(ref for ref,links in by_ref.items() if len({n[1] for n,_,_ in links})>=2)
    junctions=set(anchors)
    tree=STRtree([Point(points[r]) for r in anchors])
    result={}
    owners=defaultdict(list)
    for node,n in graph['nodes'].items():
        origin=TO_FT(*n['xy'])
        point=Point(origin)
        names={k:name_parts(graph['arms'][k]['street']) for k in n['legs']}
        hits=[]
        if n['kind']=='junction':
            for idx in tree.query(point,predicate='dwithin',distance=35):
                ref=anchors[int(idx)]
                links=by_ref[ref]
                aligned={}
                for k,a in names.items():
                    aligned[k]=[e for b,w,i in links if _compatible(a,b)
                              for d in (-1,1) if (e:=_edge(w,i,d,origin,graph['arms'][k]['bearing']))]
                if len({names[k][1] for k in names if aligned[k]})>=2:
                    hits.append((ref,point.distance(Point(points[ref])),aligned))
        if len(hits)!=1:
            status='ambiguous_junction' if hits else 'no_joint_anchor' if n['kind']=='junction' else 'topology_hold'
            result.update({k:_empty(node,status) for k in names})
            continue
        ref,dist,paths=hits[0]
        owners[ref].append(node)
        used=Counter((e['way']['id'],e['step']) for matches in paths.values() for e in matches)
        for k,opts in paths.items():
            if not opts:
                result[k]=_empty(node,'no_matching_approach')
            elif len(opts)>1 or used[opts[0]['way']['id'],opts[0]['step']]>1:
                result[k]=_empty(node,'ambiguous_approach')
            else:
                result[k]=_match(node,ref,dist,opts[0],controls,junctions)
    for ref,owners_here in owners.items():
        if len(owners_here)>1:
            for node in owners_here:
                for k in graph['nodes'][node]['legs']:
                    result[k]=_empty(node,'shared_anchor')
    require(set(result)==set(graph['arms']),'Incomplete directional context')
    return result


def build(graph_path,pbf,expected,source):
    require(file_digest(pbf)==expected,'Unpinned OSM source')
    graph=parse(graph_path.read_bytes())
    ways,nodes=extract(graph,pbf)
    arms=match(graph,ways,nodes)
    require(file_digest(pbf)==expected,'Changed OSM source')
    counts=Counter(v['status'] for v in arms.values())
    return dict(schema=1,graph_sha256=file_digest(graph_path),source=source,
                source_sha256=expected,attribution=PROVENANCE,release_authorized=False,
                use='Mapped context only. Edit timestamps are not observation dates. No right of way or marking is established.',
                summary=dict(by_status=dict(counts),
                    approach_controls=dict(Counter(v['control_in'] for v in arms.values() if v['control_in'])),
                    lane_counts=sum(v['lanes_in'] is not None for v in arms.values()),
                    turn_slots=sum(v['turns_in'] is not None for v in arms.values())),
                arms=arms)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('graph','pbf','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--source',required=True,help='Public, credential-free extract URL')
    args=parser.parse_args()
    from urllib.parse import urlsplit
    location=urlsplit(args.source)
    require(location.scheme=='https' and location.hostname and not location.username and
            not location.password and not location.query and not location.fragment,'Provide a public source URL')
    output=safe_private(args.output,args.graph.parent)
    require(not output.exists(),'Use a new path for a changed source')
    result=build(args.graph,args.pbf,args.sha256,args.source)
    with output.open('xb') as f:f.write(encode(result)+b'\n')
    print(result['summary'],file_digest(output))
