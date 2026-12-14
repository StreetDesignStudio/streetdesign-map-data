"""Private Curb line transfer check. No real coordinate is in the synthetic fixtures."""
import importlib.util
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import engineering_export as ex


class ReferenceTransfer(unittest.TestCase):
    def setUp(self):
        self.tags=dict(feature='a',input='reference-curbs',confid='inferred')
        self.xy=(0.,0.,1.,2.,3.,4.)
        self.row=ex.Reference(self.tags,'LWPOLYLINE',self.xy,self.xy,None)

    def test_same_id_multiple_fragments_must_all_survive(self):
        other=(5.,5.,6.,6.)
        fragment=self.row._replace(coords=other,trace=other)
        expected=[self.row,fragment]
        actual=[fragment[:3],self.row[:3]]
        result=ex.compare(expected,actual)
        self.assertEqual(result['entities'],2)
        self.assertEqual(result['source_identities'],1)
        self.assertFalse(result['release_authorized'])
        self.assertEqual(result['verified_placements'],0)
        for rows in ([],actual[:1],actual*2,[actual[0],actual[0]]):
            with self.assertRaises(ValueError):
                ex.compare(expected,rows)

    def test_shifted_hidden_or_reclassified_record_fails_even_if_count_matches(self):
        for obj in (self.row._replace(coords=(0.,0.,1.,2.01,3.,4.)),
                    self.row._replace(coords=(0.,0.,float('nan'),2.,3.,4.)),
                    self.row._replace(tags=dict(self.tags,input='different')),
                    self.row._replace(tags=dict(self.tags,confid='confirmed')),
                    self.row._replace(kind='LINE')):
            with self.assertRaises(ValueError):
                ex.compare([self.row],[obj[:3]])

    def test_trace_difference_survives_successful_parameter_readback(self):
        arc=self.row._replace(kind='ARC',coords=(0.,0.,10.,0.,90.),trace=(10.,0.,0.,10.),ccw=True)
        s=ex.compare([arc],[arc[:3]])
        self.assertEqual(s['max_coordinate_error_ft'],0.)
        self.assertAlmostEqual(s['max_sampled_map_difference_ft'],10.-math.sqrt(50.),places=6)
        self.assertFalse(s['release_authorized'])
        self.assertEqual(s['traces_above_serialization_tolerance'],1)

    def test_arc_order_bulge_and_trace_alternative(self):
        arc=self.row._replace(kind='ARC',coords=(0.,0.,10.,270.,0.),trace=(0.,-10.,10.,0.),ccw=True)
        xy=ex.polyline_arc(arc.coords,True)
        self.assertAlmostEqual(xy[-1],math.tan(math.pi/8))
        rev=ex.polyline_arc(arc.coords,False)
        self.assertEqual(rev,xy[2:4]+xy[:2]+(-xy[-1],))
        self.assertIsNotNone(ex.candidate(arc,'BULGE',xy,'polyline'))
        self.assertIsNone(ex.candidate(arc,'BULGE',rev,'polyline'))
        self.assertIsNone(ex.candidate(arc,'BULGE',xy[:4]+(-xy[-1],),'polyline'))
        self.assertIsNone(ex.candidate(arc,'ARC',arc.coords,'polyline'))
        out=ex.compare([arc],[(self.tags,'LWPOLYLINE',arc.trace)],'polyline')
        self.assertEqual(out['trace_fallbacks'],['a'])
        self.assertEqual(out['max_sampled_map_difference_ft'],0.)

    def test_changed_catalog_fails_before_reading_archives(self):
        with TemporaryDirectory() as tmp:
            catalog=Path(tmp)/'source.json'
            catalog.write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError,'catalog'):
                ex.map_reference(catalog,Path(tmp),'westwood-ohio')

    @unittest.skipUnless(importlib.util.find_spec('ezdxf'),'Optional DXF reader')
    def test_direct_dxf_readback_and_units(self):
        import ezdxf
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'curb.dxf'
            doc=ezdxf.new('R2000')
            doc.layers.add('Curb line')
            doc.appids.add('SDS_MAP')
            doc.units=21
            xy=(0.,0.,5.,0.,1.)
            e=doc.modelspace().add_lwpolyline([(0.,0.,1.),(5.,0.,0.)],format='xyb',
                                             dxfattribs={'layer':'Curb line'})
            e.set_xdata('SDS_MAP',[(1000,k+'='+v) for k,v in self.tags.items()])
            doc.saveas(path)
            self.assertEqual(ex.read_model(path),[(self.tags,'BULGE',xy)])
            self.assertAlmostEqual(ex.drawn_trace('BULGE',xy).length,math.pi*2.5,places=4)
            doc.units=2
            doc.saveas(path)
            with self.assertRaisesRegex(ValueError,'survey feet'):
                ex.read_model(path)


if __name__=='__main__':
    unittest.main()
