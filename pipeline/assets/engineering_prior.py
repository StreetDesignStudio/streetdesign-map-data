"""Reconcile the archived site lane model with present approaches. No new geometry."""
from collections import defaultdict
from math import dist
from pathlib import Path
from urllib.request import urlopen
from hashlib import sha256
from tempfile import NamedTemporaryFile

from engineering_controls import agrees, street
from placement import TO_FT, digest, parse, require

REVISION='b0d4f3af2deda1e79f03e96025f662926a64f4be'
ROOT='https://raw.githubusercontent.com/StreetDesignStudio/streetdesignstudio.github.io/'+REVISION
PINS={'Westwood Blvd':'40839d4dfc0df1083ce8b398f157e31475c50b64f5be0f449cd9ac849d612661',
      'Sunset Blvd':'0671a7c9c94838176e4686a6b4cd7f02eccbddfa41f3f1ab99f595e1ff0d7958'}
# Candidate search tolerances only. No survey or design criterion is encoded.
MAX_FT=40
MAX_DEG=15


def load(cache, fetch=False):
    folder=cache/'context'
    if not folder.exists() and not fetch:
        return {}
    result={}
    for name,pin in PINS.items():
        slug=name.split()[0].lower()
        path=folder/(slug+'.json')
        url=ROOT+'/public/poc/'+slug+'-blvd/qa-report.json'
        if not path.exists() and fetch:
            folder.mkdir(mode=0o700,parents=True,exist_ok=True)
            with urlopen(url,timeout=60) as source:
                raw=source.read()
            require(sha256(raw).hexdigest()==pin,'Unrecognized prior '+name)
            with NamedTemporaryFile(dir=folder,delete=False) as tmp:
                tmp.write(raw)
            Path(tmp.name).replace(path)
        raw=path.read_bytes()
        require(sha256(raw).hexdigest()==pin,'Prior drift '+name)
        data=parse(raw)
        require(data['corridor']==name,'Wrong model')
        result[name]=data
    return result


def cross_streets(entry,corridor):
    names=entry['name'].split(' / ')
    return [s for s in names if not agrees(s,corridor)] if any(agrees(s,corridor) for s in names) else []


def name_match(entry,node):
    other=cross_streets(entry,node['corridor'])
    return any(agrees(a,b) for a in other for b in node['cross'].split(' / '))


def bind(graph, reports):
    """No nearest-wins assignment. Retain both sides of ambiguous associations."""
    by_node=defaultdict(list)
    raw={}
    inverse=defaultdict(list)
    sites={n:TO_FT(*r['xy']) for n,r in graph['nodes'].items()}
    for corridor,report in reports.items():
        for node in report['intersections']:
            uid=corridor+'/'+node['id']
            require(uid not in raw,'Duplicate historical intersection')
            raw[uid]=node
            xy=TO_FT(node['lon'],node['lat'])
            for key,coord in sites.items():
                current=graph['nodes'][key]
                d=dist(xy,coord)
                if d<=MAX_FT and current['corridor']==corridor and name_match(node,current):
                    by_node[key].append((uid,d))
                    inverse[uid].append(key)
    linked={}
    origin={}
    for uid,v in raw.items():
        origin[uid]=dict(nodes=sorted(inverse[uid]),version=digest(v),
                         source_arms=len(v['lane_configurations']),matches={})
    for key,node in graph['nodes'].items():
        if len(by_node[key])!=1 or node['kind']!='junction':
            continue
        uid,d=by_node[key][0]
        if len(inverse[uid])!=1:
            continue
        old=raw[uid]
        configs=old['lane_configurations']
        pairs=defaultdict(list)
        counts=defaultdict(int)
        for a in node['legs']:
            arm=graph['arms'][a]
            for i,leg in enumerate(configs):
                error=abs((leg['leg_hdg_deg']-arm['bearing']+180)%360-180)
                if error>MAX_DEG:
                    continue
                label=leg['street_name']
                if not label:
                    # Retain unnamed branches as unresolved even where their heading fits.
                    continue
                if agrees(label,arm['street']):
                    pairs[a].append((i,error))
                    counts[i]+=1
        for a,choices in pairs.items():
            if len(choices)!=1 or counts[choices[0][0]]!=1:
                continue
            i,error=choices[0]
            leg=configs[i]
            origin[uid]['matches'][str(i)]=a
            fields=('street_class','approach_control','curb_to_curb_ft','one_way',
                    'divided_carriageway','expected_template','aerial_observed_lanes',
                    'fused_lanes','allocated_width_ft','has_dycl_observed',
                    'has_crosswalk_observed','has_stop_bar_observed','bike_lane_sides',
                    'parking_lane_sides','left_turn_pocket','occlusion_fraction',
                    'aerial_effective_weight','prior_vs_image_agreement')
            item={k:leg[k] for k in fields}
            # Keep raw components separately. Weighted historical values describe a
            # heuristic, not independent data or calibrated probabilities.
            item.update(key=uid,ordinal=i,distance_ft=round(d,3),angle_error_deg=round(error,3),
                control_model=old['control_type'],scores=old['source_scores'],
                model_confidence=old['fused_confidence'],
                width_residual_ft=round(leg['curb_to_curb_ft']-leg['allocated_width_ft'],4),
                version=digest([REVISION,uid,i,leg,old['source_scores']]))
            linked[a]=item
    entries={}
    for a,arm in graph['arms'].items():
        n=arm['node']
        options=sorted(k for k,d in by_node[n])
        if a in linked:
            status='matched'
        elif not reports:
            status='unavailable'
        elif not options:
            status='no_site_match'
        elif len(options)!=1 or len(inverse[options[0]])!=1:
            status='ambiguous_site'
        else:
            status='unresolved_arm'
        entries[a]=dict(status=status,sites=options,model=linked.get(a),
            version=digest([arm['version'],options,status,linked.get(a)]),complete=False)
    return entries,origin
