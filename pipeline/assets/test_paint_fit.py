"""Round-trip tests for bounded straight and arc replacements."""
import tempfile,unittest
from pathlib import Path
import numpy as np
import ezdxf
from paint_fit import regularize,arc_points,totals
from paint_export import write,verify,DXF,APP
from test_paint_export import feature,X,Y


def fixture(xy):
    scene=dict(center=[X,Y],step=.4,intensity=np.full((401,401),.9,'f'),
               valid=np.ones((401,401),bool),pavement=np.ones((401,401),bool))
    return scene,feature(family='longitudinal',geometry=dict(type='LineString',coordinates=xy),
                         width_ft=1.6,width_basis='apparent_raster_width')


class Fit(unittest.TestCase):
    def test_arc_signed_model_and_cad(self):
        for b in (-.061,.061):
            pts=arc_points([X-40,Y],[X+40,Y],b)
            scene,line=fixture(pts)
            regularize(scene,[line],[])
            self.assertEqual(line['fit']['kind'],'arc')
            self.assertAlmostEqual(line['fit']['bulge'],b,delta=.0003)
            self.assertEqual(line['fit']['trace_ft'],pts)
            with tempfile.TemporaryDirectory() as t:
                folder=Path(t)
                result=write([line],folder)
                self.assertEqual(result['vertices'],2)
                doc=ezdxf.readfile(folder/DXF)
                pl=next(iter(doc.modelspace()))
                self.assertFalse(pl.dxf.const_width)
                self.assertIn('width_unknown=true',[tag.value for tag in pl.get_xdata(APP)])
                self.assertEqual(next(pl.virtual_entities()).dxftype(),'ARC')
                pts=pl.get_points('xyb')
                pl.set_points([(x,y,-b) for x,y,b in pts],format='xyb')
                doc.saveas(folder/DXF)
                with self.assertRaises(ValueError):verify([line],folder)

    def test_endpoints_and_contradictory_pixels(self):
        pts=[[X-18,Y],[X-4,Y+.24],[X+7,Y-.16],[X+19,Y]]
        scene,line=fixture(pts)
        regularize(scene,[line],[])
        self.assertEqual(line['geometry']['coordinates'],[pts[0],pts[-1]])
        self.assertEqual(totals([line])['cad_vertices'],2)
        for mode in ('missing','weak','contact'):
            scene,line=fixture(pts)
            other=[]
            if mode=='missing':scene['valid'][200,170:205]=False
            if mode=='weak':scene['intensity'][200,:]=0.
            if mode=='contact':other=[feature(geometry={'type':'LineString','coordinates':[[X-4,Y],[X-4,Y-3]]})]
            regularize(scene,[line],other)
            self.assertNotIn('fit',line)

    def test_s_shape_cannot_be_an_arc(self):
        pts=[[X+x,Y+y] for x,y in zip([-42,-30,-20,-10,0,12,25,38],[0,1,2,1,-1,-2,-1,0])]
        scene,line=fixture(pts)
        regularize(scene,[line],[])
        self.assertNotIn(line.get('fit',{}).get('kind'),('line','arc'))


class ExportIntegrity(unittest.TestCase):
    def test_keep_source_identity(self):
        from paint_difference import changes
        from placement import digest
        row=feature('old',family='longitudinal')
        row['id']=digest(['scene',row['family'],row['arm'],row['geometry']])[:24]
        after=dict(row,id='new',fit=dict(trace_ft=row['geometry']['coordinates']))
        self.assertEqual(changes(dict(id='scene',entities=[row]),
                                 dict(id='scene',entities=[after])),(set(),set()))

    def test_cadence_in_model_space(self):
        from test_paint_cadence import chain
        from paint_export import _inputs,_tags
        items=[]
        for j,part in enumerate(chain()):
            x=X+24*j
            e=feature('u')
            e.update(part,width_basis='apparent_raster_width',geometry=dict(
                type='LineString',coordinates=[(x,Y),(x+7,Y)]))
            items.append(e)
        rows=_inputs(iter(items))
        for row,g in rows.values():
            tags=[s for k,s in _tags(row)]
            self.assertIn('cadence_hypothesis=ca_8_9_9A',tags)
            self.assertIsNone(row['physical_width_ft'])
            self.assertFalse(any(t.startswith('width_ft=') for t in tags))
        self.assertTrue(all('cadence' not in e for e in items))
