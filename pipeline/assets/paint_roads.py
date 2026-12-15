"""Private road-surface constraints from municipal polygons in California zone 5 feet.

Use --fetch once per source edition. Offline reconstruction never reads imagery,
an inferred marking, or a design width. Uncovered areas have no positive mask.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from functools import lru_cache
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
import shapely as sh
from pyproj import Transformer
from shapely.geometry import mapping, shape

BASE = 'https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/'
LAYERS = {324:'curb', 327:'sidewalk', 399:'parcel'}
TO_FT = Transformer.from_crs(4326, 2229, always_xy=True).transform
PAD = 310


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _write(file, data):
    file.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=file.parent, delete=False) as f:
        f.write(data)
    Path(f.name).replace(file)


def windows(graph):
    """Bounds include a context halo beyond each north-up raster."""
    groups = {}
    for node in graph['nodes'].values():
        if node.get('kind', 'junction') != 'junction':
            continue
        x,y = node['center'] if 'center' in node else TO_FT(*node['xy'])
        key = math.floor(x/4000), math.floor(y/4000)
        groups.setdefault(key, []).append((x,y))
    result = []
    for key in sorted(groups):
        xs,ys = zip(*groups[key])
        result.append([math.floor(min(xs))-PAD, math.floor(min(ys))-PAD,
                       math.ceil(max(xs))+PAD, math.ceil(max(ys))+PAD])
    return result


def _url(layer, box):
    _check(layer in LAYERS and len(box)==4 and all(type(i) is int for i in box),
           'Invalid public source query')
    fields = 'OBJECTID,CRTN_DT,LST_MODF_DT' if layer==324 else 'OBJECTID'
    params = dict(f='json', where='1=1', inSR=2229, outSR=2229, geometryType='esriGeometryEnvelope',
                  geometry=','.join(map(str,box)), outFields=fields, returnGeometry='true',
                  spatialRel='esriSpatialRelIntersects', orderByFields='OBJECTID')
    return BASE+str(layer)+'/query?'+urlencode(params)


def _read_page(data):
    page = json.loads(data)
    sr = page.get('spatialReference', {})
    _check('error' not in page and not page.get('exceededTransferLimit') and
           page.get('geometryType')=='esriGeometryPolygon' and
           sr.get('latestWkid', sr.get('wkid'))==2229, 'Incomplete or wrong municipal layer')
    features = page['features']
    ids = [r['attributes']['OBJECTID'] for r in features]
    _check(len(ids)==len(set(ids)) and all(type(i) is int for i in ids),
           'Invalid or repeated municipal feature ID')
    _check(all(r.get('geometry',{}).get('rings') for r in features), 'Missing municipal polygon')
    return features


def _page(cache, layer, box):
    url = _url(layer,box)
    key = sha256(url.encode()).hexdigest()
    ref = cache/'pages'/(key+'.json')
    if ref.exists():
        entry = json.loads(ref.read_bytes())
        _check(entry['url']==url, 'Wrong source envelope')
        _bytes(cache,entry)
        return entry
    for attempt in range(3):
        try:
            with urlopen(url, timeout=90) as incoming:
                data = incoming.read()
            rows = _read_page(data)
            break
        except (OSError, ValueError):
            if attempt==2:
                raise
            sleep(2**attempt)
    pin = sha256(data).hexdigest()
    entry = dict(url=url,layer=layer,box=box,count=len(rows),sha256=pin,
                 retrieved=datetime.now(timezone.utc).isoformat())
    _write(cache/'raw'/(pin+'.json.gz'),gzip.compress(data, compresslevel=3,mtime=0))
    _write(ref,_json(entry))
    return entry


def _bytes(cache, entry):
    pin = entry['sha256']
    _check(len(pin)==64 and all(i in '0123456789abcdef' for i in pin), 'Invalid page hash')
    data = gzip.decompress((cache/'raw'/(pin+'.json.gz')).read_bytes())
    _check(sha256(data).hexdigest()==pin, 'Changed municipal geometry')
    return data


def fetch(graph, cache, jobs=4):
    cache = Path(cache)
    boxes = windows(graph)
    _check(boxes and 1<=jobs<=8, 'Expected a junction graph and 1 to 8 workers')
    tasks = [(layer,box) for box in boxes for layer in LAYERS]
    complete = {}
    failures = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(_page,cache,l,b):i for i,(l,b) in enumerate(tasks)}
        for f in as_completed(futures):
            i = futures[f]
            try:
                entry = complete[i] = f.result()
                print(f'{len(complete)}/{len(tasks)} layer {entry["layer"]} {entry["count"]} records',flush=True)
            except Exception as e:
                print('Failed',tasks[i],str(e),flush=True)
                failures.append(i)
    _check(not failures, f'{len(failures)} incomplete queries. Resume --fetch to fill missing pages.')
    data = _json(dict(schema=1,crs='EPSG:2229',pages=[complete[i] for i in range(len(tasks))]))
    manifest = cache/'roads.json'
    if manifest.exists():
        _check(manifest.read_bytes()==data,'Different road snapshot. Use a new cache for the new edition.')
    else:
        _write(manifest,data)
    print('Road manifest SHA-256',sha256(data).hexdigest(),flush=True)
    return sha256(data).hexdigest()


def _land_source():
    return json.loads(Path(__file__).with_name('la-source-lock.json').read_bytes())['geom1.geojson']


def cache_land(cache, source):
    """Use the pinned DPW land edition, including enclaves and offshore exclusions."""
    data = Path(source).read_bytes()
    _check(sha256(data).hexdigest()==_land_source()['sha256'], 'Different DPW land edition')
    dest = Path(cache)/'geom1.geojson.gz'
    if dest.exists():
        _check(gzip.decompress(dest.read_bytes())==data, 'Changed DPW cache')
    else:
        _write(dest,gzip.compress(data,compresslevel=3,mtime=0))


@lru_cache(maxsize=2)
def _land(cache, stamp):
    data = gzip.decompress((cache/'geom1.geojson.gz').read_bytes())
    _check(sha256(data).hexdigest()==_land_source()['sha256'], 'DPW land digest mismatch')
    land = sh.union_all([shape(r['geometry']) for r in json.loads(data)['features']
                         if r['properties']['CITY_NAME']=='Los Angeles'
                         and r['properties']['FEAT_TYPE']=='Land'])
    _check(land.is_valid and not land.is_empty, 'Missing LA City land')
    sh.prepare(land)
    return land


def _surfaces(g):
    """Keep area components only. An island interior is never a positive seed."""
    if g.is_empty:
        return []
    if g.geom_type=='Polygon':
        return [g]
    if g.geom_type in ('GeometryCollection','MultiPolygon'):
        return [p for part in g.geoms for p in _surfaces(part)]
    return []


@lru_cache(maxsize=12)
def _index(cache, encoded, stamp):
    entry = json.loads(encoded)
    rows = _read_page(_bytes(cache,entry))
    _check(len(rows)==entry['count'], 'Municipal feature count mismatch')
    shapes, ids = [], []
    for row in rows:
        rings = row['geometry']['rings']
        # Esri can return several outer boundaries plus holes in one feature.
        if len(rings)==1:
            poly = sh.Polygon(rings[0])
        else:
            poly = sh.build_area(sh.MultiLineString(rings))
        if not poly.is_valid:
            poly = sh.make_valid(poly)
        for part in _surfaces(poly):
            shapes.append(part)
            ids.append(row['attributes']['OBJECTID'])
    return sh.STRtree(shapes),ids


def _load(cache, frame):
    cache = Path(cache)
    raw = (cache/'roads.json').read_bytes()
    manifest = json.loads(raw)
    _check(manifest['schema']==1 and manifest['crs']=='EPSG:2229', 'Unsupported road snapshot')
    options = {}
    for e in manifest['pages']:
        key = tuple(e['box'])
        _check(e['url']==_url(e['layer'],key), 'Unexpected municipal source')
        if key[0]<=frame.bounds[0] and key[1]<=frame.bounds[1] and key[2]>=frame.bounds[2] and key[3]>=frame.bounds[3]:
            matches = options.setdefault(key,{})
            _check(e['layer'] not in matches, 'Duplicate municipal page')
            matches[e['layer']]=e
    data = dict(manifest_sha256=sha256(raw).hexdigest(),land_sha256=_land_source()['sha256'])
    accepted = sorted(k for k,pages in options.items() if set(pages)==set(LAYERS))
    if not accepted:
        return {},None,data
    selected = options[accepted[0]]
    layers, sources = {}, {}
    for num,label in LAYERS.items():
        page = selected[num]
        pin = page['sha256']
        stamp = (cache/'raw'/(pin+'.json.gz')).stat().st_mtime_ns
        tree, ids = _index(cache,_json(page),stamp)
        hits = sorted(tree.query(frame,predicate='intersects'))
        layers[label] = sh.union_all(tree.geometries[hits]).intersection(frame)
        sources[label] = dict(sha256=pin,ids=sorted({ids[i] for i in hits}))
    data['layers'] = sources
    return layers,_land(cache,(cache/'geom1.geojson.gz').stat().st_mtime_ns),data


def _grid(scene):
    center = np.asarray(scene['center'],dtype=float)
    step = float(scene['step'])
    h,w = scene['intensity'].shape
    _check(center.shape==(2,) and np.isfinite(center).all() and math.isfinite(step) and step>0
           and h>0 and w>0 and (h,w)==scene['valid'].shape, 'Invalid scene grid')
    x = center[0]+(np.arange(w)-(w-1)/2)*step
    y = center[1]-(np.arange(h)-(h-1)/2)*step
    view = sh.box(x[0]-step/2,y[-1]-step/2,x[-1]+step/2,y[0]+step/2)
    return x,y,view


def _blank(arm):
    return dict(street=arm.get('street'), width_ft=None, left_ft=None, right_ft=None,
                center_right_ft=None, sections=[], width_changes=[], flags=['no_paired_edges'])


def _empty(scene, reason, sources):
    return dict(pavement=np.zeros(scene['intensity'].shape,dtype=bool),geometry=mapping(sh.Polygon()),
                arms={a['id']:_blank(a) for a in scene['arms']}, flags=[reason], area_sqft=0.,
                crs='EPSG:2229', source=sources, state='unresolved', islands=[], returns=[])


def _components(layers, frame):
    # Sidewalks and parcel interiors veto apparent road. This includes municipal
    # street ends, driveway throats and private frontage behind incomplete curb runs.
    occupied = sh.union_all(list(layers.values()))
    open_area = frame.difference(occupied)
    # Suppress sub-inch cracks between digitized polygons without expanding into
    # an occupied area. A through roadway must connect to the larger context.
    open_area = open_area.buffer(-.04,quad_segs=2).buffer(.04,quad_segs=2).intersection(open_area)
    return [p for p in _surfaces(open_area) if p.area>100 and p.distance(frame.boundary)<.1]


def _profiles(center, arm, surfaces, curb, land):
    """Cut opposing faces along outward station normals. Keep divided openings split."""
    theta = math.radians(arm['outbound_deg'])
    along = np.array((math.sin(theta),math.cos(theta)))
    right = np.array((math.cos(theta),-math.sin(theta)))
    stations = np.arange(20,181,5)
    anchors = center + stations[:,None]*along
    cuts = sh.linestrings(np.stack([anchors-95*right,anchors+95*right],axis=1))
    intervals = [[] for _ in stations]
    for component,p in enumerate(surfaces):
        pieces, owners = sh.get_parts(sh.intersection(cuts,p),return_index=True)
        for seg,j in zip(pieces,owners):
            if seg.geom_type!='LineString' or seg.length<5 or not land.covers(seg):
                continue
            offsets = (np.array([seg.coords[0],seg.coords[-1]])-anchors[j])@right
            lo,hi = float(offsets.min()),float(offsets.max())
            if lo<=-94.99 or hi>=94.99:
                continue
            if not (sh.dwithin(curb,sh.Point(seg.coords[0]),.12) and
                    sh.dwithin(curb,sh.Point(seg.coords[-1]),.12)):
                continue
            intervals[j].append((lo,hi,component))
    result = []
    for station,segments in zip(stations,intervals):
        if not segments:
            continue
        # One unambiguous carriageway at the guide or both flanks of an island.
        segments.sort()
        # A long median may run through the whole window, leaving an apparent
        # third surface between the two curb strips. Exclude that unsupported
        # middle when the strips are the only gaps to its flanking surfaces.
        if (len(segments)==3 and segments[1][2] not in (segments[0][2],segments[2][2])
                and segments[1][0]-segments[0][1]<1.5
                and segments[2][0]-segments[1][1]<1.5):
            segments = [segments[0],segments[2]]
        crossing = [r for r in segments if r[0]<=0<=r[1]]
        if crossing:
            primary = segments.index(crossing[0])
            first = last = primary
            # Include a separated carriageway only across a narrow internal void.
            if primary>0 and segments[primary][0]-segments[primary-1][1]<=20:
                first-=1
            if primary+1<len(segments) and segments[primary+1][0]-segments[primary][1]<=20:
                last+=1
            use = segments[first:last+1]
        else:
            left = [r for r in segments if r[1]<0]
            right_side = [r for r in segments if r[0]>0]
            if not left or not right_side or right_side[0][0]-left[-1][1]>36:
                continue
            use = [left[-1],right_side[0]]
        lo,hi = use[0][0],use[-1][1]
        if hi-lo<8 or hi-lo>165:
            continue
        result.append((dict(station_ft=int(station),left_ft=round(-lo,3),right_ft=round(hi,3),
                            width_ft=round(hi-lo,3),center_right_ft=round((hi+lo)/2,3),
                            intervals_ft=[[round(a,3),round(b,3)] for a,b,_ in use],
                            open_ft=round(sum(b-a for a,b,_ in use),3)),
                       {k for _,_,k in use}))
    return result


def _arm(arm, profiles, selected):
    out = _blank(arm)
    samples = [row for row,indices in profiles if indices<=selected]
    out['sections'] = samples
    nearby = [r for r in samples if 65<=r['station_ft']<=125]
    if len(nearby)<3:
        return out
    out['flags'] = []
    # Report an actual section near +90, without filling a missing measurement.
    focus = min(nearby,key=lambda row:(abs(row['station_ft']-90),row['station_ft']))
    out.update({k:v for k,v in focus.items() if k!='intervals_ft'})
    if focus['station_ft']!=90:
        out['flags'].append('alternate_station')
    if any(len(row['intervals_ft'])>1 for row in samples):
        out['flags'].append('divided_section')
    # Contiguous runs of widening or narrowing are location cues only.
    for side in ('left_ft','right_ft'):
        changes=[]
        for a,b in zip(samples,samples[1:]):
            if a['station_ft']<60 or b['station_ft']-a['station_ft']!=5:
                continue
            delta = b[side]-a[side]
            if abs(delta)<.1:
                continue
            if changes and changes[-1][1]==a['station_ft'] and changes[-1][2]*delta>0:
                changes[-1][1] = b['station_ft']
                changes[-1][2] += delta
            else:
                changes.append([a['station_ft'],b['station_ft'],delta])
        for start,end,delta in changes:
            if end-start>=10 and abs(delta)>=1:
                out['width_changes'].append(dict(side=side[:-3],from_ft=start,to_ft=end,
                                                   delta_ft=round(delta,3)))
    return out


def _edges(road,curb,view,center):
    """Report enclosed islands and observed turning curb runs without fitting radii."""
    islands, returns = [], []
    supported = curb.buffer(.12,quad_segs=2)
    search = sh.Point(center).buffer(95).intersection(view)
    for poly in _surfaces(road):
        for ring in poly.interiors:
            island = sh.Polygon(ring)
            if (island.area>=3 and view.contains(island)
                    and ring.intersection(supported).length>=.85*ring.length):
                islands.append(mapping(island))
        lines = sh.line_merge(poly.exterior.intersection(supported).intersection(search))
        for line in sh.get_parts(lines):
            if line.geom_type!='LineString' or line.length<12:
                continue
            coords=np.asarray(line.coords)
            a = np.array(line.interpolate(5).coords[0])-coords[0]
            b = coords[-1]-np.array(line.interpolate(-5).coords[0])
            if np.linalg.norm(a)*np.linalg.norm(b)<1:
                continue
            angle=math.degrees(math.acos(np.clip(a@b/(np.linalg.norm(a)*np.linalg.norm(b)),-1,1)))
            if 25<=angle<=155:
                returns.append(dict(geometry=mapping(line),turn_deg=round(angle,1)))
    return islands,returns


def _far_components(profiles):
    """A wide junction can hide the near cross-sections inside curb returns.

    Require five consecutive pairs of curb faces spanning at least 20 ft
    on one connected surface. Reject discontinuities and width steps.
    """
    found=set()
    for rows in profiles.values():
        for i in range(4,len(rows)):
            window=rows[i-4:i+1]
            if window[0][0]['station_ft']<65 or window[-1][0]['station_ft']>155:continue
            if window[0][0]['station_ft']>125:continue
            if any(b['station_ft']-a['station_ft']!=5 or
                max(abs(a[k]-b[k]) for k in ('left_ft','right_ft'))>4
                for (a,_),(b,_) in zip(window,window[1:])):continue
            found.update(set.intersection(*(ids for _,ids in window)))
    return found


def _paired_only(scene,profiles,selected,road):
    """Clip a leaky polygon to adjacent observed curb pairs. No end extensions."""
    pieces=[]
    for arm in scene['arms']:
        b=math.radians(arm['outbound_deg'])
        u,v=math.sin(b),math.cos(b)
        x,y=scene['center']
        def pt(s,t):return x+s*u+t*v,y+s*v-t*u
        rows=profiles[arm['id']]
        for (a,ia),(brow,ib) in zip(rows,rows[1:]):
            start,end=a['station_ft'],brow['station_ft']
            if end-start!=5 or ia!=ib or not ia<=selected:continue
            l,r=a['intervals_ft'],brow['intervals_ft']
            if len(l)!=len(r):continue
            for (i,j),(k,m) in zip(l,r):
                if max(abs(i-k),abs(j-m))>4:continue
                pieces.append(sh.Polygon([pt(start,i),pt(start,j),pt(end,m),pt(end,k)]))
    return sh.union_all(pieces).intersection(road)


def _solve(scene, layers, land, sources):
    x,y,view = _grid(scene)
    frame = view.buffer(105,join_style='mitre')
    center = np.asarray(scene['center'],dtype=float)
    if not layers:
        return _empty(scene,'outside_source_windows',sources)
    if land is None or not land.covers(sh.Point(center)):
        return _empty(scene,'outside_city_land',sources)
    curb = layers['curb']
    if curb.is_empty or not curb.intersects(view):
        return _empty(scene,'no_mapped_curbs',sources)
    surfaces = _components(layers,frame)
    profiles = {a['id']:_profiles(center,a,surfaces,curb,land) for a in scene['arms']}
    selected = set()
    for rows in profiles.values():
        for component in range(len(surfaces)):
            count = sum(65<=r['station_ft']<=125 and component in indices for r,indices in rows)
            if count>=3:
                selected.add(component)
    flags=[]
    if not selected:
        selected=_far_components(profiles)
        if not selected:return _empty(scene,'no_paired_edges',sources)
        flags.append('extended_curb_pair_search')
    surfaces_for_mask = [surfaces[i] for i in sorted(selected)]
    road = sh.union_all(surfaces_for_mask)
    # Open-ended fragments can bound several cuts while letting both shoulders
    # join the road outside those cuts. Abstain on a flooded neighborhood.
    if road.intersection(view).area>.75*view.area:
        return _empty(scene,'unbounded_road_surface',sources)
    # Do not allow a broken curb network to flood the scene or create a width
    # from parcel lines alone. Remove unsupported frontage from the search area.
    boundary = road.boundary.intersection(view)
    missing = boundary.difference(curb.buffer(.12,quad_segs=2))
    fraction = 1-missing.length/max(.001,boundary.length)
    if boundary.length<25:return _empty(scene,'insufficient_curb_coverage',sources)
    if fraction<.55:
        road=_paired_only(scene,profiles,selected,road)
        if road.intersection(view).area<200:return _empty(scene,'insufficient_curb_coverage',sources)
        flags.extend(['partial_curb_coverage','paired_cuts_only'])
    elif missing.length>1:
        flags.append('partial_curb_coverage')
        road = road.difference(missing.buffer(12))
    if not land.covers(view):
        flags.append('municipal_boundary')
        road = road.intersection(land)
    # Artificial clips at the last measured cut are never curb returns.
    islands,returns = ([],[]) if 'paired_cuts_only' in flags else _edges(road,curb,view,center)
    clipped = sh.union_all(_surfaces(road.intersection(view)))
    if clipped.is_empty:
        return _empty(scene,'no_supported_area',sources)
    arms = {a['id']:_arm(a,profiles[a['id']],selected) for a in scene['arms']}
    if any(a['width_ft'] is None for a in arms.values()):
        flags.append('unresolved_arm')
    sh.prepare(clipped)
    mask = sh.contains_xy(clipped,x[None,:],y[:,None])
    return dict(geometry=mapping(clipped),pavement=mask,area_sqft=round(clipped.area,2),
                state='boundary_candidate',crs='EPSG:2229',flags=flags,source=sources,
                arms=arms,islands=islands,returns=returns,curb_support=round(fraction,4))


def reconstruct(scene, cache=Path('production/roads')):
    """Return a municipal search mask. Sensor validity is a separate constraint."""
    _,_,view = _grid(scene)
    frame = view.buffer(105,join_style='mitre')
    if not (Path(cache)/'roads.json').exists():
        return _empty(scene,'road_snapshot_unavailable',{})
    if not (Path(cache)/'geom1.geojson.gz').exists():
        return _empty(scene,'municipal_boundary_unavailable',{})
    layers,land,sources = _load(cache,frame)
    return _solve(scene,layers,land,sources)


def graph_scene(graph,key):
    node=graph['nodes'][key]
    center=node['center'] if 'center' in node else TO_FT(*node['xy'])
    arms=[dict(id=k,outbound_deg=graph['arms'][k]['bearing'],street=graph['arms'][k]['street'])
          for k in node['legs']]
    return dict(id=key,center=center,step=.4,arms=arms,intensity=np.zeros((801,801),np.float32),
                valid=np.ones((801,801),bool))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('graph',type=Path)
    parser.add_argument('cache',type=Path)
    parser.add_argument('--land',type=Path,default=Path('replay/cache/inputs/geom1.geojson'))
    parser.add_argument('--fetch',action='store_true')
    parser.add_argument('--jobs',type=int,default=4)
    parser.add_argument('--audit',type=Path,help='Write private per-junction JSON lines, without sensor data')
    args=parser.parse_args()
    graph=json.loads(args.graph.read_bytes())
    if args.fetch:
        cache_land(args.cache,args.land)
        fetch(graph,args.cache,args.jobs)
    if args.audit:
        with args.audit.open('x',encoding='utf8') as out:
            for key,node in sorted(graph['nodes'].items()):
                if node['kind']=='junction':
                    result=reconstruct(graph_scene(graph,key),args.cache)
                    cells=int(result.pop('pavement').sum())
                    out.write(_json(dict(id=key,cells=cells,**result)).decode()+'\n')
