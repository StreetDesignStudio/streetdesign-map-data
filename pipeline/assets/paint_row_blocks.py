"""Separate, inferred CAD templates for repeated, already detected bars.

Each accepted station is an INSERT of a single shared row definition. An
unmeasured slot has no insert. Keep measured exceptions in the private
candidate drawing. Never feed templates into the placement export.
"""
import argparse
from collections import Counter,defaultdict
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import shapely as sh
from shapely.geometry import shape
from paint_compare import records
from paint_export import APP,UNITS,EPS,_crs_xml
from placement import NAD,require,encode
from delivery_history import safe_private

LAYER='SDS-PRIVATE-XWALK-TEMPLATE'


def build(data):
    rows=defaultdict(list)
    excluded=Counter()
    for site,r in sorted(data.items()):
        road=r['roads'].get('geometry')
        road=shape(road) if road else sh.Polygon()
        sh.prepare(road)
        geom=[shape(e['geometry']) for e in r['entities']]
        tree=sh.STRtree(geom)
        for i,e in enumerate(r['entities']):
            if e['family']!='crosswalk_bar':continue
            f=e.get('row_fit')
            if not f or e['status']=='contradicted':
                excluded['no_usable_fit']+=1
                continue
            if f['end_exceptions']:
                excluded['individual_end']+=1
                continue
            if abs(f['local_offset_ft'])>.4:
                excluded['lateral_exception']+=1
                continue
            u=np.array(f['axis_xy'])
            v=np.array([u[1],-u[0]])
            a,b=f['cut_intercepts_ft']
            x=f['grid_offset_ft']
            m=f['slope']
            w,h=f['width_ft']/2,(b-a)/2
            at=np.asarray(f['origin_xy'])+x*v+((a+b)/2+m*x)*u
            local=np.array([[dx,dy+m*dx] for dx,dy in [(-w,-h),(w,-h),(w,h),(-w,h)]])
            footprint=sh.Polygon(at+local@np.stack([v,u]))
            if not road.covers(footprint):
                excluded['road_boundary']+=1
                continue
            if footprint.intersection(geom[i]).area<.8*footprint.area:
                excluded['insufficient_overlap']+=1
                continue
            if any(t!=i and (geom[t].geom_type=='LineString' or
                   footprint.intersection(geom[t]).area>1e-5)
                   for t in tree.query(footprint,predicate='intersects')):
                excluded['other_paint']+=1
                continue
            rows[f['fit_id']].append(dict(at=at,rotation=math.degrees(math.atan2(v[1],v[0])),
                local=local,geometry=footprint,slot=f['slot'],id=e['id'],pitch=f['pitch_ft'],
                site=site,arm=e['arm'],shift=f['local_offset_ft'],direction=v+m*u))
    result={}
    for key,row in sorted(rows.items()):
        if len(row)<3:
            excluded['short_run']+=len(row)
            continue
        row.sort(key=lambda item:item['slot'])
        require(len(set(a['slot'] for a in row))==len(row),'Duplicate template position')
        base=row[0]
        for e in row:
            delta=(e['slot']-base['slot'])*base['pitch']*base['direction']
            require(np.linalg.norm(e['at']-base['at']-delta)<EPS and
                    np.allclose(e['local'],base['local'],rtol=0,atol=EPS),
                    'Different pattern definitions in a row')
        result['SDS_XW_'+key.upper()]=row
    return result,dict(excluded)


def write(rows,path):
    import ezdxf
    from ezdxf.entities import GeoData
    doc=ezdxf.new('R2018',units=UNITS)
    doc.appids.add(APP)
    doc.header['$MEASUREMENT']=0
    doc.header.custom_vars.append('SDS_USE','PRIVATE INFERRED TEMPLATES ONLY')
    doc.header.custom_vars.append('SDS_CRS',NAD)
    doc.layers.add(LAYER,color=2)
    model=doc.modelspace()
    geo=model.new_geodata(dict(block_record_handle=model.block_record_handle,
        coordinate_type=GeoData.PROJECTED_GRID,scale_estimation_method=GeoData.NONE,
        design_point=(0,0,0),reference_point=(0,0,0),north_direction=(0,1),
        up_direction=(0,0,1),horizontal_unit_scale=1,vertical_unit_scale=1,
        horizontal_units=UNITS,vertical_units=UNITS))
    geo.coordinate_system_definition=_crs_xml()
    bounds=[]
    for name,group in rows.items():
        block=doc.blocks.new(name)
        block.units=UNITS
        block.add_lwpolyline(group[0]['local'],close=True,dxfattribs={'layer':'0'})
        for e in group:
            ins=model.add_blockref(name,e['at'],dxfattribs=dict(layer=LAYER,rotation=e['rotation']))
            ins.set_xdata(APP,[(1000,t) for t in ['status=inferred_template','release_authorized=false',
                'nominal_pitch_ft='+str(e['pitch']),'slot='+str(e['slot']),'source='+e['id'],
                'measured_offset_from_grid_ft='+str(e['shift']),'arm='+e['arm']]])
            bounds.append(e['geometry'].bounds)
    if bounds:
        x,y,c,d=[fn(vals) for fn,vals in zip((min,min,max,max),zip(*bounds))]
        model.dxf.extmin=(x,y,0)
        model.dxf.extmax=(c,d,0)
        doc.set_modelspace_vport(1.1*max(d-y,c-x,1),center=((x+c)/2,(y+d)/2))
    doc.saveas(path)


def verify(rows,path):
    import ezdxf
    doc=ezdxf.readfile(path)
    audit=doc.audit()
    require(not audit.errors and not audit.fixes and doc.units==UNITS,'Invalid block drawing')
    required={(k,e['id']):e for k,g in rows.items() for e in g}
    count=len(required)
    error=0.
    for ins in doc.modelspace():
        require(ins.dxftype()=='INSERT' and ins.dxf.layer==LAYER,'Expected template insert')
        tags=dict(tag.value.split('=',1) for tag in ins.get_xdata(APP))
        require(tags['release_authorized']=='false' and tags['status']=='inferred_template','Template status changed')
        item=required.pop((ins.dxf.name,tags['source']))
        require(int(tags['slot'])==item['slot'],'Station mismatch')
        line,=ins.virtual_entities()
        require(line.closed and line.dxf.layer=='0','Block must be one closed Layer 0 polyline')
        shape_read=sh.Polygon(line.get_points('xy'))
        error=max(error,float(shape_read.hausdorff_distance(item['geometry'])))
    require(not required and error<=EPS,'Template geometry changed')
    return dict(blocks=len(rows),inserts=count,maximum_roundtrip_ft=error,
                release_authorized=False,crs=NAD,status='inferred_template')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch',type=Path)
    parser.add_argument('dxf',type=Path)
    args=parser.parse_args()
    dest=safe_private(args.dxf,args.batch)
    require(dest.suffix.lower()=='.dxf' and not dest.exists(),'Use a fresh DXF path')
    rows,excluded=build(records(args.batch/'output'))
    require(rows,'No supported rows for template drawing')
    with TemporaryDirectory(dir=dest.parent) as tmp:
        path=Path(tmp)/dest.name
        write(rows,path)
        report=verify(rows,path)
        report['excluded']=excluded
        with dest.open('xb') as out:out.write(path.read_bytes())
    print(encode(report).decode())


if __name__=='__main__':main()
