"""Private measured stripe-to-stripe sections. Never include these in pavement paint layers."""
from math import sin,cos,radians
import shapely as sh
from placement import TO_LL,TO_FT,require,digest


def strips(track):
    """Clip to paired measurements only, with no polygon across a missing dash."""
    supported=[]
    turn=set((track.get('turn_cue') or {}).get('stations_ft',[]))
    for s,q,w in track['samples']:
        if supported and (s-supported[-1][0]!=2 or not 7.5<=w<=15):
            if len(supported)>1:yield supported
            supported=[]
        if 7.5<=w<=15:
            # Segments between measured stations carry a turn tag only
            # when BOTH endpoints support it. Share the boundary vertex.
            if len(supported)>=2:
                old=(supported[-2][0] in turn and supported[-1][0] in turn)
                new=(supported[-1][0] in turn and s in turn)
                if old!=new:
                    yield supported
                    supported=[supported[-1]]
            supported.append((s,q,w))
    if len(supported)>1:yield supported


def polygons(record):
    x,y=record['center']
    for a in record['arms']:
        key=a['id'];flow=record['flow'][key]
        theta=radians(a['outbound_deg']);u,v=sin(theta),cos(theta)
        def world(s,t):
            return (x+s*u+t*v,y+s*v-t*u)
        for t in flow['tracks']:
            for index,section in enumerate(strips(t)):
                left=[world(s,q-w/2) for s,q,w in section]
                right=[world(s,q+w/2) for s,q,w in section]
                geom=sh.Polygon(left+right[::-1])
                require(geom.is_valid and geom.area>0,'Invalid lane interval')
                tag=t.get('turn_cue')
                covered=tag and all(s in tag['stations_ft'] for s,_,_ in section)
                props=dict(track=t['id'],arm=key,group_ids=t['groups'],kind='candidate_stripe_spacing',
                    flags=t.get('flags',[]),
                    status='unverified_lane_hypothesis',direction=t['direction'],
                    direction_evidence=t['direction_evidence'],turn_cue=tag['tag'] if covered else None,
                    control_basis=flow['control']['basis'],start_ft=section[0][0],end_ft=section[-1][0],
                    area_ft2=round(geom.area,3),width_min_ft=min(w for _,_,w in section),
                    width_max_ft=max(w for _,_,w in section),release_authorized=False)
                ll=sh.transform(sh.orient_polygons(geom),TO_LL,interleaved=False)
                restored=sh.transform(ll,TO_FT,interleaved=False)
                require(restored.hausdorff_distance(geom)<.0001,'Lane coordinate mismatch')
                yield dict(id=digest([t['id'],section])[:24],type='Feature',properties=props,
                           geometry=sh.geometry.mapping(ll))


def collection(runs):
    rows=[f for k in sorted(runs) for f in polygons(runs[k])]
    require(len({r['id'] for r in rows})==len(rows),'Repeated section identity')
    return dict(type='FeatureCollection',name='Private observed lane intervals',release_authorized=False,
        attribution='Operating context © OpenStreetMap contributors, ODbL 1.0. https://www.openstreetmap.org/copyright',
        features=rows)
