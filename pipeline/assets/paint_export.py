"""Private editable paint candidates and an independent model-space read-back.

DXF uses NAD83 California zone 5 WCS coordinates, in US survey feet. The
companion RFC 7946 GeoJSON uses longitude, latitude. One input identity owns
one model-space entity and one GeoJSON feature, including unresolved cases.
No source is snapped, extended, connected to another stroke or approved here.
"""
from collections import Counter
import math
import paint_cadence
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from pyproj import CRS
import shapely as sh

from delivery_history import safe_private
from placement import NAD, TO_FT, TO_LL, digest, encode, file_digest, geometry, number, parse, require


DXF = 'pavement-candidates.dxf'
GEOJSON = 'pavement-candidates.geojson'
APP = 'SDS_MAP'
UNITS = 21  # DXF $INSUNITS code for US survey feet, distinct from international feet
EPS = 1e-5  # only for numerical round-trip error, never a survey tolerance
STATES = {'observed', 'reconstructed', 'inferred', 'contradicted', 'unresolved'}
COLORS = {'white': 7, 'yellow': 2, 'red': 1, 'green': 3, 'blue': 5, 'orange': 30}


def _crs_xml():
    """MapGuide coordinate system for the DXF GEODATA object, sourced from PROJ."""
    crs = CRS.from_epsg(2229)
    op = crs.coordinate_operation
    params = ''.join(
        f'<ParameterValue><OperationParameterId>{p.name}</OperationParameterId>'
        f'<Value uom="{p.unit_name}">{p.value}</Value></ParameterValue>'
        for p in op.params)
    axes = ''.join(
        f'<CoordinateSystemAxis><AxisOrder>{i}</AxisOrder><AxisName>{a.name}</AxisName>'
        f'<AxisAbbreviation>{a.name[0]}</AxisAbbreviation>'
        f'<AxisDirection>{a.direction.title()}</AxisDirection></CoordinateSystemAxis>'
        for i,a in enumerate(crs.axis_info, 1))
    e = crs.ellipsoid
    return (f'<Dictionary version="1.0" xmlns="http://www.osgeo.org/mapguide/coordinatesystem">'
            f'<ProjectedCoordinateSystem id="{NAD}"><Name>{crs.name}</Name><DatumId>NAD83</DatumId>'
            f'<Axis uom="{crs.axis_info[0].unit_name}">{axes}</Axis>'
            f'<Conversion><Projection><OperationMethodId>{op.method_name}</OperationMethodId>'
            f'{params}</Projection></Conversion></ProjectedCoordinateSystem>'
            f'<Alias id="2229" type="CoordinateSystem"><ObjectId>{NAD}</ObjectId>'
            '<Namespace>EPSG Code</Namespace></Alias>'
            '<GeodeticDatum id="NAD83"><Name>NAD83</Name><PrimeMeridianId>Greenwich</PrimeMeridianId>'
            '<EllipsoidId>GRS80</EllipsoidId></GeodeticDatum>'
            f'<Ellipsoid id="GRS80"><Name>{e.name}</Name>'
            f'<SemiMajorAxis uom="meter">{e.semi_major_metre}</SemiMajorAxis>'
            '<SecondDefiningParameter>'
            f'<SemiMinorAxis uom="meter">{e.semi_minor_metre}</SemiMinorAxis>'
            '</SecondDefiningParameter></Ellipsoid></Dictionary>')


def _inputs(entities):
    rows = {}
    entities = list(entities)
    cadence = paint_cadence.classify(entities)
    for item in entities:
        row = parse(encode(item))  # normalize tuple coordinates without mutating input
        require(all(isinstance(row.get(k),str) and row[k].strip()
                    for k in ('id','arm','family','group')), 'Missing candidate identity')
        require(row['id'] not in rows, 'Duplicate candidate ID')
        require(row.get('release_authorized',False) is False and
                row.get('status') in STATES and number(row.get('confidence'))
                and 0 <= row['confidence'] <= 1, 'Unknown candidate status or confidence')
        require(all(number(row.get(k)) and row[k]>=0 for k in ('width_ft','length_ft')),
                'Invalid candidate dimensions')
        require(row['family']!='arrow' or
                (isinstance(row.get('arrow_kind'),str) and row['arrow_kind'].strip()),
                'Missing arrow class')
        if row['id'] in cadence:
            row['cadence'] = cadence[row['id']]
        if row.get('width_basis') == 'apparent_raster_width':
            row.update(sensor_band_ft=row['width_ft'], physical_width_ft=None, cad_width_ft=0)
        raw = row.pop('geometry')
        require(raw.get('type') in ('LineString','Polygon'), 'Unsupported paint geometry')
        rows[row['id']] = (row, geometry(raw, NAD))
    return dict(sorted(rows.items()))


def _name(text):
    clean = re.sub('[^A-Z0-9_-]+','_',text.upper()).strip('_')
    return clean[:80] if clean else digest(text)[:16]


def _layer(row):
    # One layer per marking family. Status and identity remain attached as XDATA.
    return 'SDS-PRIVATE-' + _name(row['family'])


def _color(row):
    value = str(row.get('color') or '').lower()
    if re.fullmatch('#[0-9a-f]{6}',value):
        return {'true_color':int(value[1:],16)}
    return {'color':COLORS.get(value.removesuffix('_candidate'),256)}


def _width(row,closed):
    # An intensity footprint is a search radius, never an installed dimension.
    return 0 if closed or row.get('width_basis')=='apparent_raster_width' else row['width_ft']


def _tags(row):
    fields = ('id','family','arm','group','status','confidence','width_ft','length_ft',
              'color','arrow_kind','heading_deg','template','mirrored','pattern','role',
              'control_basis','control_candidate')
    tags = [f'{k}={row[k]}' for k in fields if k in row and row[k] is not None]
    if 'row_fit' in row:
        fit=row['row_fit']
        tags.extend(['row_fit_id='+fit['fit_id'],'row_fit_source='+fit['prior_id'],
                     'row_slot='+str(fit['slot']),'normal_pitch_ft='+str(row['pitch_ft']),
                     'row_end_exceptions='+str(len(fit['end_exceptions']))])
    if 'fill' in row:tags.append('crosswalk_fill='+row['fill']['position'])
    if 'whole_row_recovery' in row.get('flags',[]):tags.append('crosswalk_fill=whole_row')
    for measure in ('endfill','bar_endfill','skew_refit'):
        if measure in row:tags.append(measure+'_source='+row[measure]['prior_id'])
    if 'transverse_ridge' in row:tags.append('transverse_ridge='+row['transverse_ridge']['status'])
    if 'thin' in row:tags.append('aerial_ridge='+row['thin']['status'])
    if row.get('width_basis')=='apparent_raster_width':
        tags=[tag for tag in tags if not tag.startswith('width_ft=')]
        tags+=['width_unknown=true','sensor_band_ft='+str(row['width_ft'])]
    if 'cadence' in row:
        c = row['cadence']
        tags += ['cadence_status='+c['status'], 'cadence_hypothesis='+str(c['pattern_hypothesis'])]
    if row.get('fit'):tags.append('fit='+row['fit']['kind'])
    tags.extend(['crs='+NAD, 'release_authorized=false', 'properties_sha256='+digest(row)])
    require(all(len(s.encode('utf-8'))<=255 and all(c.isprintable() for c in s) for s in tags),
            'Invalid DXF identity or excessively long data field')
    return [(1000,s) for s in tags]


def _paths(g):
    if g.geom_type == 'LineString':
        return [list(g.coords)]
    return [list(r.coords)[:-1] for r in (g.exterior,*g.interiors)]


def _block(row, paths, width):
    """Reuse only matching rigid shapes. A reflected or altered outline gets its own block."""
    x, y = paths[0][0]
    if row['family']=='arrow' and number(row.get('heading_deg')):
        # Arrow fitting uses clockwise degrees from north. Center the insert
        # in the fitted glyph's own bounding box, preserving the actual shape.
        angle = -math.radians(row['heading_deg'])
        c,s = math.cos(angle),math.sin(angle)
        us,vs = zip(*[(a*c+b*s,b*c-a*s) for a,b in paths[0]])
        u,v = (min(us)+max(us))/2,(min(vs)+max(vs))/2
        x,y = u*c-v*s,u*s+v*c
    else:
        a,b = next(pt for pt in paths[0] if pt != (x,y))
        angle = math.atan2(b-y, a-x)
    c,s = math.cos(angle),math.sin(angle)
    local = [[((u-x)*c+(v-y)*s, (v-y)*c-(u-x)*s) for u,v in pts] for pts in paths]
    key = [[(round(u,7)+0.,round(v,7)+0.) for u,v in pts] for pts in local]
    label = _name(row.get('arrow_kind') or row['family'])
    name = 'SDS_' + label + '_' + digest([key,width])[:20]
    return name, (x,y), math.degrees(angle), local


def _cad(rows, path):
    import ezdxf
    from ezdxf.entities import GeoData
    doc = ezdxf.new('R2018',units=UNITS)
    doc.header['$MEASUREMENT'] = 0
    doc.header.custom_vars.append('SDS_USE','PRIVATE CANDIDATES - NO RELEASE')
    doc.header.custom_vars.append('SDS_CRS',NAD)
    doc.appids.add(APP)
    model = doc.modelspace()
    # All coordinates are already projected feet. No origin shift or metre conversion.
    geo = model.new_geodata(dict(block_record_handle=model.block_record_handle,
        coordinate_type=GeoData.PROJECTED_GRID, scale_estimation_method=GeoData.NONE,
        design_point=(0,0,0), reference_point=(0,0,0), north_direction=(0,1),
        up_direction=(0,0,1), horizontal_unit_scale=1, vertical_unit_scale=1,
        horizontal_units=UNITS, vertical_units=UNITS))
    geo.coordinate_system_definition = _crs_xml()
    bounds = []
    for row,g in rows.values():
        paths = _paths(g)
        closed = g.geom_type == 'Polygon'
        # The outline already represents the entire painted area of a polygon.
        width = _width(row,closed)
        layer = _layer(row)
        if layer not in doc.layers:
            doc.layers.add(layer,color=9)  # gray BYLAYER when color is unresolved
        attrs = dict(layer=layer,**_color(row))
        if row['family']=='arrow' or len(paths)>1:
            name, insert, angle, local = _block(row,paths,width)
            if name not in doc.blocks:
                block = doc.blocks.new(name)
                block.units = UNITS
                for coords in local:
                    block.add_lwpolyline(coords,close=closed,
                        dxfattribs=dict(layer='0',color=0,const_width=width))
            entity = model.add_blockref(name,insert,dxfattribs=dict(attrs,rotation=angle))
        elif row.get('fit',{}).get('bulge'):
            require(not closed and row['family']=='longitudinal','Only open linework can have an arc')
            entity=model.add_lwpolyline([(*paths[0][0],row['fit']['bulge']),(*paths[0][-1],0)],
                              format='xyb',dxfattribs=dict(attrs,const_width=width))
        else:
            entity = model.add_lwpolyline(paths[0],close=closed,
                                          dxfattribs=dict(attrs,const_width=width))
        entity.set_xdata(APP,_tags(row))
        a,b,c,d = g.bounds
        bounds.append((a-width/2,b-width/2,c+width/2,d+width/2))
    if bounds:
        west,south,east,north = [fn(v) for fn,v in zip((min,min,max,max),zip(*bounds))]
        model.dxf.extmin = (west,south,0)
        model.dxf.extmax = (east,north,0)
        doc.set_modelspace_vport(1.1*max(north-south,east-west,1),
                                 center=((west+east)/2,(south+north)/2))
    doc.saveas(path)


def _map(rows, path):
    features = []
    for uid,(row,g) in rows.items():
        # RFC 7946 exterior rings are counter-clockwise. Keep the source CAD order.
        ll = sh.transform(sh.orient_polygons(g), TO_LL, interleaved=False)
        features.append(dict(type='Feature',id=uid,geometry=sh.geometry.mapping(ll),properties=row))
    path.write_bytes(encode(dict(type='FeatureCollection', release_authorized=False,
        source_crs=NAD, source_units='US survey feet', features=features))+b'\n')


def _error(expected, actual):
    require(len(expected)==len(actual) and all(len(a)==len(b) for a,b in zip(expected,actual)),
            'Changed path or vertex count')
    distances = [math.dist(a,b) for p,q in zip(expected,actual) for a,b in zip(p,q)]
    require(all(d<=EPS for d in distances),'Displaced candidate vertex')
    return max(distances)


def _read_map(rows, path):
    catalog = parse(path.read_bytes())
    require(catalog['type']=='FeatureCollection' and catalog.get('release_authorized') is False
            and catalog['source_crs']==NAD and catalog['source_units']=='US survey feet'
            and 'crs' not in catalog, 'Changed GeoJSON reference')
    seen = set()
    worst = 0.
    for feature in catalog['features']:
        uid = feature['id']
        require(feature['type']=='Feature' and uid in rows and uid not in seen, 'Changed GeoJSON ID')
        seen.add(uid)
        row,g = rows[uid]
        require(encode(feature['properties'])==encode(row)
                and feature['geometry']['type']==g.geom_type, 'Changed GeoJSON properties or type')
        projected = geometry(feature['geometry'])
        worst = max(worst, _error(_paths(sh.orient_polygons(g)), _paths(projected)))
    require(seen==set(rows),'Missing GeoJSON candidates')
    return worst


def _read_cad(rows, path):
    import ezdxf
    from ezdxf.entities import GeoData
    doc = ezdxf.readfile(path)
    model = doc.modelspace()
    geo = model.get_geodata()
    require(doc.units==UNITS and geo is not None and geo.get_crs()==(2229,True)
            and geo.coordinate_system_definition==_crs_xml(), 'Wrong DXF units or CRS')
    d = geo.dxf
    require(d.block_record_handle==model.block_record_handle and d.coordinate_type==GeoData.PROJECTED_GRID
            and d.vertical_units==d.horizontal_units==UNITS and d.scale_estimation_method==GeoData.NONE
            and d.horizontal_unit_scale==d.vertical_unit_scale==d.user_scale_factor==1
            and tuple(d.design_point)==tuple(d.reference_point)==(0,0,0)
            and tuple(d.up_direction)==(0,0,1) and tuple(d.north_direction)[:2]==(0,1)
            and not geo.faces, 'Unexpected drawing coordinate transformation')
    seen, blocks = set(), set()
    kinds = Counter()
    worst = 0.
    vertices = 0
    for e in model:
        require(e.has_xdata(APP), 'Missing DXF candidate identity')
        tags = [(t.code,t.value) for t in e.get_xdata(APP)]
        uid = tags[0][1].removeprefix('id=') if tags else ''
        require(uid in rows and uid not in seen, 'Missing, repeated or unknown DXF ID')
        seen.add(uid)
        row,g = rows[uid]
        layer = doc.layers.get(_layer(row))
        require(tags==_tags(row) and e.dxf.layer==layer.dxf.name and not e.dxf.invisible
                and not layer.is_off() and not layer.is_frozen() and not layer.is_locked()
                and layer.dxf.plot and layer.dxf.color==9
                and e.dxf.color==_color(row).get('color',256)
                and e.dxf.get('true_color')==_color(row).get('true_color'),
                'Changed DXF candidate metadata, visibility or layer')
        expected = _paths(g)
        closed = g.geom_type=='Polygon'
        width = _width(row,closed)
        kinds[e.dxftype()] += 1
        if row['family']=='arrow' or len(expected)>1:
            require(e.dxftype()=='INSERT' and e.dxf.name==_block(row,expected,width)[0]
                    and e.dxf.xscale==e.dxf.yscale==e.dxf.zscale==1 and e.mcount==1
                    and e.dxf.insert.z==0 and tuple(e.dxf.extrusion)==(0,0,1),
                    'Changed candidate block')
            block = doc.blocks.get(e.dxf.name)
            blocks.add(e.dxf.name)
            require(block.units==UNITS and len(block)==len(expected)
                    and all(p.dxftype()=='LWPOLYLINE' and p.dxf.layer=='0' and p.dxf.color==0
                            for p in block), 'Unexpected block geometry')
            paths = list(e.virtual_entities())
        else:
            paths = [e]
        actual = []
        for line in paths:
            require(line.dxftype()=='LWPOLYLINE' and line.closed==closed
                    and not line.dxf.invisible and not line.dxf.thickness and not line.dxf.elevation
                    and tuple(line.dxf.extrusion)==(0,0,1)
                    and abs(line.dxf.const_width-width)<=EPS
                    and all(a==b==0 for a,b in line.get_points('se')),
                    'Changed polyline width, plane, curvature or closure')
            bulge=row.get('fit',{}).get('bulge',0.)
            require(all(abs(c-(bulge if i==0 else 0.))<1.e-12
                    for i,(c,) in enumerate(line.get_points('b'))),'Changed arc orientation or sweep')
            if bulge:
                from paint_fit import arc_points
                pts=line.get_points('xy')
                require(len(pts)==2,'Arc must have two endpoints')
                true_arc=list(line.virtual_entities())
                require(len(true_arc)==1 and true_arc[0].dxftype()=='ARC','Not an editable circular arc')
                center=true_arc[0].dxf.center;radius=true_arc[0].dxf.radius
                require(all(abs(math.hypot(x-center.x,y-center.y)-radius)<EPS for x,y in expected[0]),
                        'Spatial export departed from CAD circle')
                actual.append(arc_points(pts[0],pts[1],bulge))
            else:actual.append(line.get_points('xy'))
            vertices += len(line)
        worst = max(worst, _error(expected,actual))
    require(seen==set(rows), 'Missing DXF candidates')
    check = doc.audit()
    require(not check.errors and not check.fixes, 'DXF required repair')
    return dict(entities=len(seen), ids_matched=len(seen), geometries_matched=len(seen),
                max_coordinate_error_ft=worst, vertices=vertices, blocks=len(blocks),
                types=dict(kinds), audit_errors=0, audit_fixes=0)


def _verify(rows, folder):
    cad, geo = folder/DXF, folder/GEOJSON
    files = {p.name:file_digest(p) for p in (cad,geo)}
    result = _read_cad(rows,cad)
    geo_error = _read_map(rows,geo)
    require(all(file_digest(folder/name)==pin for name,pin in files.items()), 'Export changed during verification')
    return dict(result, files=files, roundtrip='PASS', crs=NAD, units='US survey feet',
                geojson_features=len(rows), max_geojson_error_ft=geo_error, tolerance_ft=EPS,
                cadence=paint_cadence.totals(r['cadence'] for r,g in rows.values() if 'cadence' in r),
                by_status=dict(Counter(r['status'] for r,g in rows.values())),
                by_family=dict(Counter(r['family'] for r,g in rows.values())),
                release_authorized=False, verified_placements=0)


def verify(entities, folder):
    """Reopen and compare both private files to their original source records."""
    return _verify(_inputs(entities), Path(folder))


def write(entities, folder):
    """Stage and verify the complete pair, then link exclusively into a private run."""
    root = safe_private(Path(folder), Path(folder))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(os.path.lexists(root/n) for n in (DXF,GEOJSON)):
        raise FileExistsError('Keep each candidate export immutable')
    rows = _inputs(entities)
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        _cad(rows,stage/DXF)
        _map(rows,stage/GEOJSON)
        report = _verify(rows,stage)
        for name in (DXF,GEOJSON):
            (stage/name).chmod(0o600)
        os.link(stage/DXF,root/DXF)
        try:
            os.link(stage/GEOJSON,root/GEOJSON)
        except OSError:
            if (stage/DXF).samefile(root/DXF):
                (root/DXF).unlink()
            raise
    return report
