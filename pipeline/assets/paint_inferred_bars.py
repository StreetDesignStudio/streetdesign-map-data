"""Private exchange pair for unsupported row hypotheses only.

The outlines are editable, unverified pattern predictions. The DXF layer is
non-plotting and separate from every measured pavement layer. IDs and a digest
of the complete GeoJSON properties tie the drawings to the fitting evidence.
"""
from collections import Counter
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from delivery_history import safe_private
import paint_export as ex
from placement import NAD, digest, encode, file_digest, geometry, number, parse, require

DXF = 'inferred-bars.dxf'
GEOJSON = 'inferred-bars.geojson'
LAYER = 'SDS-PRIVATE-INFERRED-CROSSWALK_BARS-NO_RELEASE'
USE = 'PRIVATE INFERRED BARS - NO RELEASE'


def _rows(runs):
    rows = {}
    for site, record in runs.items():
        hypotheses = record.get('pattern_hypotheses', [])
        require(isinstance(hypotheses, list), 'Expected a list of hypotheses')
        for item in hypotheses:
            row = parse(encode(item))
            require(row.get('family') == 'crosswalk_bar' and row.get('status') == 'inferred'
                    and row.get('release_authorized') is False, 'Expected a private inferred bar')
            require(all(isinstance(v, str) and v.strip() for v in
                        (site, row.get('id'), row.get('arm'), row.get('group'))),
                    'Missing inferred bar identity')
            require(row['id'] not in rows, 'Duplicate inferred bar ID')
            require(isinstance(row.get('crossing_fit'), dict) and row['crossing_fit']
                    and isinstance(row.get('flags'), list), 'Missing pattern evidence')
            require(all(number(row.get(k)) and row[k] > 0 for k in ('width_ft', 'length_ft'))
                    and ('pitch_ft' not in row or number(row['pitch_ft']) and row['pitch_ft'] > 0),
                    'Invalid inferred dimensions')
            shape = geometry(row.pop('geometry', None), NAD)
            require(shape.geom_type == 'Polygon' and not shape.interiors, 'Expected a single bar outline')
            row.update(junction_id=site, dxf_layer=LAYER, use=USE)
            rows[row['id']] = row, shape
    return dict(sorted(rows.items()))


def _tags(row):
    keys = ('id', 'junction_id', 'arm', 'group', 'family', 'status', 'width_ft', 'length_ft', 'pitch_ft')
    tags = [f'{k}={row[k]}' for k in keys if k in row]
    tags.extend(['release_authorized=false', 'crs=' + NAD, 'properties_sha256=' + digest(row)])
    require(all(t.isprintable() and len(t.encode()) <= 255 for t in tags), 'Invalid bar XDATA')
    return [(1000, t) for t in tags]


def _cad(rows, path):
    import ezdxf
    from ezdxf.entities import GeoData
    doc = ezdxf.new('R2018', units=ex.UNITS)
    doc.header['$MEASUREMENT'] = 0
    doc.header.custom_vars.append('SDS_USE', USE)
    doc.header.custom_vars.append('SDS_CRS', NAD)
    doc.appids.add(ex.APP)
    doc.layers.add(LAYER, color=6, plot=False)
    model = doc.modelspace()
    geo = model.new_geodata(dict(block_record_handle=model.block_record_handle,
        coordinate_type=GeoData.PROJECTED_GRID, scale_estimation_method=GeoData.NONE,
        design_point=(0,0,0), reference_point=(0,0,0), north_direction=(0,1),
        up_direction=(0,0,1), horizontal_unit_scale=1, vertical_unit_scale=1,
        horizontal_units=ex.UNITS, vertical_units=ex.UNITS))
    geo.coordinate_system_definition = ex._crs_xml()
    for row, shape in rows.values():
        bar = model.add_lwpolyline(ex._paths(shape)[0], close=True, dxfattribs={'layer': LAYER})
        bar.set_xdata(ex.APP, _tags(row))
    bounds = [shape.bounds for _,shape in rows.values()]
    x0,y0,x1,y1 = [f(xs) for f,xs in zip((min,min,max,max), zip(*bounds))]
    model.dxf.extmin, model.dxf.extmax = (x0,y0,0), (x1,y1,0)
    doc.set_modelspace_vport(1.1 * max(x1-x0,y1-y0,1), center=((x0+x1)/2,(y0+y1)/2))
    doc.saveas(path)


def _read_cad(rows, path):
    import ezdxf
    from ezdxf.entities import GeoData
    doc = ezdxf.readfile(path)
    model = doc.modelspace()
    geo = model.get_geodata()
    require(doc.units == ex.UNITS and geo is not None and geo.get_crs() == (2229, True)
            and geo.coordinate_system_definition == ex._crs_xml(), 'Changed inferred CRS')
    d = geo.dxf
    require(d.coordinate_type == GeoData.PROJECTED_GRID and d.block_record_handle == model.block_record_handle
            and d.vertical_units == d.horizontal_units == ex.UNITS and d.scale_estimation_method == GeoData.NONE
            and d.horizontal_unit_scale == d.vertical_unit_scale == d.user_scale_factor == 1
            and tuple(d.design_point) == tuple(d.reference_point) == (0,0,0)
            and tuple(d.north_direction)[:2] == (0,1) and tuple(d.up_direction) == (0,0,1)
            and not geo.faces, 'Changed inferred coordinate transformation')
    require(LAYER in doc.layers and doc.header.custom_vars.get('SDS_USE') == USE
            and doc.header.custom_vars.get('SDS_CRS') == NAD, 'Changed inference label')
    layer = doc.layers.get(LAYER)
    require(not layer.dxf.plot and not layer.is_off() and not layer.is_frozen()
            and not layer.is_locked(), 'Inferred bars must remain editable and non-plotting')
    seen = set()
    worst = 0.
    for bar in model:
        require(bar.dxftype() == 'LWPOLYLINE' and bar.closed and bar.dxf.layer == LAYER
                and bar.has_xdata(ex.APP) and not bar.dxf.invisible and not bar.dxf.const_width
                and not bar.dxf.thickness and not bar.dxf.elevation
                and tuple(bar.dxf.extrusion) == (0,0,1)
                and all(s == e == b == 0 for s,e,b in bar.get_points('seb')),
                'Changed inferred bar type, layer or geometry')
        tags = [(t.code, t.value) for t in bar.get_xdata(ex.APP)]
        uid = tags[0][1].removeprefix('id=') if tags else ''
        require(uid in rows and uid not in seen and tags == _tags(rows[uid][0]),
                'Changed inferred bar ID or evidence')
        seen.add(uid)
        worst = max(worst, ex._error(ex._paths(rows[uid][1]), [bar.get_points('xy')]))
    require(seen == set(rows), 'Missing inferred bar')
    audit = doc.audit()
    require(not audit.errors and not audit.fixes, 'Inferred drawing required repair')
    return worst


def _verify(rows, root):
    report = dict(entities=len(rows), geojson_features=len(rows), inferred_bars=len(rows),
                  junctions=len({r['junction_id'] for r,g in rows.values()}),
                  by_position=dict(Counter(r['crossing_fit'].get('position','unknown')
                                           for r,g in rows.values())),
                  verified_placements=0, release_authorized=False, layer=LAYER,
                  files={}, roundtrip='EMPTY')
    if not rows:
        require(not any(os.path.lexists(root/n) for n in (DXF,GEOJSON)), 'Unexpected inferred files')
        return report
    files = {n:file_digest(root/n) for n in (DXF,GEOJSON)}
    report.update(max_coordinate_error_ft=_read_cad(rows, root/DXF),
                  max_geojson_error_ft=ex._read_map(rows, root/GEOJSON),
                  tolerance_ft=ex.EPS, crs=NAD, units='US survey feet', files=files, roundtrip='PASS')
    require(all(file_digest(root/n) == h for n,h in files.items()), 'Inferred export changed during readback')
    return report


def verify(runs, folder):
    """Reopen a private export against the hypotheses, including the empty case."""
    return _verify(_rows(runs), safe_private(folder, folder))


def write(runs, folder):
    """Write only inferred bars, without mutating runs or mixing observed entities."""
    rows = _rows(runs)
    root = safe_private(folder, folder)
    if not rows:
        return _verify(rows, root)
    if any(os.path.lexists(root/n) for n in (DXF, GEOJSON)):
        raise FileExistsError('Keep each inferred pair immutable')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        _cad(rows, stage/DXF)
        ex._map(rows, stage/GEOJSON)
        report = _verify(rows, stage)
        for name in (DXF, GEOJSON):
            (stage/name).chmod(0o600)
        os.link(stage/DXF, root/DXF)
        try:
            os.link(stage/GEOJSON, root/GEOJSON)
        except OSError:
            if (stage/DXF).samefile(root/DXF):
                (root/DXF).unlink()
            raise
    return report
