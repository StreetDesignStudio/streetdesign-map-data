"""Read back the Curb line reference export for two locked SDS test areas.

Compare original map archives directly with model space. No operator-authored
row report, map query from the exporter or inferred field approval is used.
See ENGINEERING_EXPORT.md for bounds and the exact scope of this check.
"""
import argparse
from collections import Counter, defaultdict, namedtuple
from hashlib import sha256
import gzip
import math
from pathlib import Path

import mapbox_vector_tile
from pmtiles.reader import Reader, MmapSource
import shapely as sh

from placement import TO_FT, encode, file_digest, parse, require

SITE = 'b0d4f3af2deda1e79f03e96025f662926a64f4be'
CATALOG = '3a48af6c38f8d7a6ba28fc2387470151fc26f82468c5f33840b50b2835710c7f'
ROOT = 'https://streetdesignstudio.github.io/streetdesign-map-data/data/basemap/'
SOURCES = ('curbs', 'burpas_curbs', 'osm_kerbs')
CASES = {
    'westwood-ohio': (-118.4421, 34.053, -118.4393, 34.0552),
    'la-burbank': (-118.33773983341175, 34.2135316138353, -118.33493983341174, 34.2157316138353)
}
# Serialization tolerances only. Angles in degrees, positions/radii in US survey feet.
FT_EPS = 0.00001
DEG_EPS = 0.000001
BULGE_EPS = 0.000000000001
Reference = namedtuple('Reference','tags kind coords trace ccw')


def tile_rows(path, source, bounds):
    """Own the intersection of the selection and each unbuffered native tile."""
    west, south, east, north = bounds
    with path.open('rb') as f:
        archive = Reader(MmapSource(f))
        z = archive.header()['max_zoom']
        require(z == source['maxzoom'], 'Unexpected native zoom')
        n = 2**z
        def col(lon):
            return math.floor((lon+180)/360*n)
        def row(lat):
            return math.floor((1-math.asinh(math.tan(math.radians(lat)))/math.pi)*n/2)
        def ll(x, y):
            return 360*x/n-180, math.degrees(math.atan(math.sinh(math.pi*(1-2*y/n))))
        for x in range(col(west), col(east)+1):
            for y in range(row(north), row(south)+1):
                raw = archive.get(z,x,y)
                if not raw:
                    continue
                layer = mapbox_vector_tile.decode(gzip.decompress(raw),
                    default_options={'y_coord_down': True}).get(source['sourceLayer'])
                if not layer:
                    continue
                extent = layer['extent']
                core = sh.box(*ll(x,y+1), *ll(x+1,y)).intersection(sh.box(*bounds))
                for feature in layer['features']:
                    geom = feature['geometry']
                    require(geom['type'] in ('LineString','MultiLineString'), 'Nonlinear archive')
                    lines = geom['coordinates']
                    if geom['type']=='LineString':
                        lines = [lines]
                    parts = []
                    for line in lines:
                        wgs = sh.LineString([ll(x+i/extent,y+j/extent) for i,j in line])
                        parts.extend(g for g in sh.get_parts(wgs.intersection(core))
                                     if g.geom_type=='LineString' and g.length>0)
                    if parts:
                        yield feature, parts


def expected_identity(name, feature):
    p = feature['properties']
    tags = dict(layer='asset-curbs', crs='EPSG:2229', input='reference-'+name)
    if name=='curbs':
        tags.update(feature=str(feature['id']), record_id=p['id'], source=p['dataset'],
                    confid=p['confid'])
    elif name=='burpas_curbs':
        tags.update(feature=p['id'], source=p['source_image'], jurisdiction=p['jurisdiction'],
                    grade=p['grade'], qc_status=p['qc_status'], verification=p['verification'])
    else:
        raise ValueError('Additional source requires an explicit identity mapping')
    return tags


def primitives(props, parts, bounds):
    """Prefer actual source CAD parameters on complete primitives.

    A clipped map path at the export edge must be checked against the clip.
    An LWPOLYLINE is compared vertex by vertex, never by its envelope.
    """
    near_edge = any(g.distance(sh.box(*bounds).boundary)<=1e-10 for g in parts)
    if props.get('primitive') and not near_edge:
        require(len(parts)==1, 'Multipart native primitive')
        if props['primitive']=='arc':
            yield 'ARC', tuple(props[k] for k in
                ('center_x_2229','center_y_2229','radius_ft','start_angle_deg','end_angle_deg'))
        else:
            require(props['primitive']=='line','Unknown primitive')
            yield 'LINE', tuple(props[k] for k in
                ('p0_x_2229','p0_y_2229','p1_x_2229','p1_y_2229'))
        return
    for g in parts:
        kind = 'LINE' if props.get('primitive')=='line' and len(g.coords)==2 else 'LWPOLYLINE'
        yield kind, tuple(v for p in g.coords for v in TO_FT(*p))


def map_reference(catalog, root, case):
    raw = catalog.read_bytes()
    require(sha256(raw).hexdigest()==CATALOG, 'Wrong reference catalog')
    layers = {layer['id']:layer for layer in parse(raw)['layers']}
    bounds = CASES[case]
    expected, archives = [], {}
    for name in SOURCES:
        for source in layers[name]['tiles']:
            if not sh.intersects(sh.box(*bounds),sh.box(*source['bounds'])):
                continue
            require(source['url'].startswith(ROOT),'Unexpected archive URL')
            key = source['url'][len(ROOT):]
            path = root/key
            pin = source['sha256']
            require(file_digest(path)==pin, 'Map archive changed')
            archives[key] = pin
            for feature, parts in tile_rows(path,source,bounds):
                tags = expected_identity(name,feature)
                props = feature['properties']
                for i,(typ,coords) in enumerate(primitives(props,parts,bounds)):
                    trace = tuple(v for p in parts[i].coords for v in TO_FT(*p))
                    expected.append(Reference(tags,typ,coords,trace,props.get('ccw')))
            require(file_digest(path)==pin, 'Map archive changed during read')
    require(expected, 'No reference geometry')
    return expected, archives


def read_model(path):
    """Optional DXF dependency stays isolated from the ordinary rebuild."""
    import ezdxf
    doc = ezdxf.readfile(path)
    require(doc.units==21, 'Expected US survey feet')
    layer = doc.layers.get('Curb line')
    require(not layer.is_off() and not layer.is_frozen() and layer.dxf.plot,
            'Hidden curb layer')
    drawing = []
    for e in doc.modelspace():
        require(e.dxf.layer=='Curb line' and not e.dxf.invisible and e.has_xdata('SDS_MAP'),
                'Missing or hidden Curb line reference or unrelated entity')
        tags = {}
        for attr in e.get_xdata('SDS_MAP'):
            require(attr.code==1000 and '=' in attr.value,'Malformed source field')
            k,v = attr.value.split('=',1)
            require(k not in tags, 'Ambiguous source field')
            tags[k]=v
        d = e.dxf
        require(tuple(d.extrusion)==(0,0,1) and not d.thickness, 'Unexpected entity plane')
        typ = e.dxftype()
        if typ=='LWPOLYLINE':
            require(not e.closed and not d.elevation and not d.const_width and not e.has_width,
                    'Polyline attributes changed')
            coords=tuple(float(v) for p in e.get_points('xy') for v in p)
            if e.has_arc:
                require(len(e)==2 and e[0][4]!=0 and e[1][4]==0, 'Unexpected bulge layout')
                typ='BULGE'
                coords=coords+(float(e[0][4]),)
        elif typ=='LINE':
            require(not d.start.z and not d.end.z,'3D line')
            coords=(d.start.x,d.start.y,d.end.x,d.end.y)
        elif typ=='ARC':
            require(not d.center.z and d.radius>0, 'Invalid arc')
            coords=(d.center.x,d.center.y,d.radius,d.start_angle,d.end_angle)
        else:
            raise ValueError('Unexpected CAD entity')
        drawing.append((tags,typ,coords))
    check = doc.audit()
    require(not check.errors and not check.fixes,'DXF requires repair')
    return drawing


def arc_trace(xy):
    """Sample the decoded directed arc for a separate map-versus-CAD discrepancy check."""
    x,y,r,a,b=xy
    sweep=(b-a)%360
    return sh.LineString([(x+r*math.cos(t),y+r*math.sin(t))
                          for t in (math.radians(a+sweep*i/1000) for i in range(1001))])


def polyline_arc(xy, ccw):
    """Translate the source CCW arc into the stored traversal direction."""
    x,y,r,a,b=xy
    require(isinstance(ccw,bool) and (b-a)%360>0, 'Unknown arc direction')
    p,q=[(x+r*math.cos(math.radians(t)), y+r*math.sin(math.radians(t))) for t in (a,b)]
    bulge=math.tan(math.radians((b-a)%360)/4)
    return (*p,*q,bulge) if ccw else (*q,*p,-bulge)


def drawn_trace(kind, values):
    if kind=='ARC':
        return arc_trace(values)
    if kind=='BULGE':
        from ezdxf.math import bulge_to_arc
        center,a,b,r=bulge_to_arc(values[:2],values[2:4],values[4])
        return arc_trace((center.x,center.y,r,math.degrees(a),math.degrees(b)))
    return sh.LineString(list(zip(values[::2],values[1::2],strict=True)))


def candidate(row,typ,values,mode):
    native=row.coords
    fallback=False
    if mode=='native':
        if row.kind!=typ:
            return None
    elif mode=='polyline':
        if row.kind=='ARC' and typ=='BULGE':
            native=polyline_arc(row.coords,row.ccw)
        elif typ=='LWPOLYLINE':
            if row.kind=='ARC' or (row.kind=='LINE' and row.coords!=row.trace and
                    len(values)==len(row.trace) and all(abs(x-y)<=FT_EPS for x,y in zip(values,row.trace))):
                native=row.trace
                fallback=True
        else:
            return None
    else:
        raise ValueError('Unknown export mode')
    if len(native)!=len(values) or not all(math.isfinite(x) for x in native+values):
        return None
    errors=[abs(x-y) for x,y in zip(native,values)]
    ft=max(errors[:3] if typ=='ARC' else errors[:4] if typ=='BULGE' else errors)
    deg=max(errors[3:]) if typ=='ARC' else 0.
    bulge=errors[4] if typ=='BULGE' else 0.
    if ft<=FT_EPS and deg<=DEG_EPS and bulge<=BULGE_EPS:
        return ft,deg,bulge,fallback
    return None


def compare(expected, actual, mode='native'):
    """Preserve multiplicity. A repeated ID can legitimately own multiple tile clips."""
    groups=defaultdict(list)
    require(expected and len(actual)==len(expected),'Missing or extra entities')
    for tags,kind,xy in actual:
        groups[encode(tags)].append((kind,xy))
    max_ft,max_deg,max_bulge=0.,0.,0.
    residuals=[]
    fallback_ids=[]
    for ref in expected:
        pool=groups[encode(ref.tags)]
        matches=[]
        for i,(typ,coords) in enumerate(pool):
            fit=candidate(ref,typ,coords,mode)
            if fit is not None:
                matches.append((i,fit))
        require(len(matches)==1,'Missing, changed or ambiguous '+ref.kind+' for '+ref.tags['feature'])
        i,(ft,deg,bulge,fallback)=matches[0]
        max_ft,max_deg,max_bulge=max(max_ft,ft),max(max_deg,deg),max(max_bulge,bulge)
        kind,values=pool.pop(i)
        if fallback:
            fallback_ids.append(ref.tags['feature'])
        cad=drawn_trace(kind,values)
        mapped=drawn_trace('LWPOLYLINE',ref.trace)
        dist=float(sh.hausdorff_distance(mapped,cad))
        require(math.isfinite(dist),'Invalid trace difference')
        residuals.append((dist,ref.tags['feature']))
    worst=max(residuals)
    return dict(reference_parameters='PASS', representation=mode, released_assets=0,
                verified_placements=0, release_authorized=False,
                source_identities=len({encode(x.tags) for x in expected}),
                entities=len(actual),
                types=dict(Counter('LWPOLYLINE' if typ=='BULGE' else typ for _,typ,_ in actual)),
                bulged_polylines=sum(typ=='BULGE' for _,typ,_ in actual),
                by_input=dict(Counter(t['input'] for t,_,_ in actual)),
                flagged=sum(t.get('qc_status')=='flagged' for t,_,_ in actual),
                inferred=sum(t.get('confid')=='inferred' for t,_,_ in actual),
                max_coordinate_error_ft=max_ft, max_angle_error_deg=max_deg,
                max_bulge_error=max_bulge, trace_fallbacks=sorted(fallback_ids),
                map_trace_status='DIFFERENCE' if worst[0]>FT_EPS else 'WITHIN_SERIALIZATION_TOLERANCE',
                max_sampled_map_difference_ft=worst[0], max_difference_feature=worst[1],
                traces_above_serialization_tolerance=sum(d>FT_EPS for d,k in residuals))


def audit(case, catalog, root, drawing, mode='native'):
    expected,archives = map_reference(catalog,root,case)
    pin = file_digest(drawing)
    receipt = compare(expected,read_model(drawing),mode)
    require(file_digest(drawing)==pin,'DXF changed during read')
    return dict(receipt, case=case, selection=CASES[case], reference_site_commit=SITE,
                catalog_sha256=CATALOG, archive_sha256=archives, dxf_sha256=pin,
                crs='EPSG:2229', map_layer='asset-curbs', cad_layer='Curb line')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case',choices=sorted(CASES))
    parser.add_argument('--mode',choices=('native','polyline'),default='native')
    for arg in ('catalog','root','drawing'):
        parser.add_argument(arg,type=Path)
    print(encode(audit(**vars(parser.parse_args()))).decode())
