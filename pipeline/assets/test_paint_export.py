"""Synthetic geometry and pinned arrow contours for private candidate export."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import shapely as sh
from shapely.affinity import rotate, translate

import engineering_arrows as arrows
import paint_export as ex
from placement import encode, parse


X,Y = 6428183.30,1842357.72


def feature(uid='a', **values):
    return dict(dict(id=uid, arm='arm-1', group='pair-1', family='lane_line',
                     confidence=.9, length_ft=10., width_ft=.5, status='observed',
                     color='yellow_candidate', flags=['hold'], review={'detail':'private'},
                     geometry=dict(type='LineString',coordinates=[(X,Y),(X+6,Y+8)])), **values)


def arrow(kind='right', heading=95.25, delta=0):
    local = arrows.contour(kind,arrows.library())
    poly = translate(rotate(local,-heading,origin=(0,0)), X+delta,Y+20)
    return feature(f'z{kind}{delta}', family='arrow', arrow_kind=kind,
                   geometry=sh.geometry.mapping(poly), heading_deg=heading,
                   mirrored=kind in arrows.MIRROR, width_ft=local.bounds[2]-local.bounds[0],
                   color='white_candidate', status='reconstructed')


@unittest.skipUnless(importlib.util.find_spec('ezdxf'),'Optional DXF reader')
class CandidateExport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.dxf = self.folder/ex.DXF
        self.geo = self.folder/ex.GEOJSON

    def test_editable_all_states_colors_coordinate_system_and_identity(self):
        import ezdxf
        ring = [(X,Y),(X,Y+2),(X+4,Y+2),(X+4,Y),(X,Y)]
        rows = [feature(), arrow(),
                feature('b',family='crosswalk',geometry=dict(type='Polygon',coordinates=[ring]),
                        status='unresolved',color='unknown'),
                feature('c',status='contradicted',color='#44ff00'),
                feature('d',status='inferred',color=None)]
        before = encode(rows)
        report = ex.write(rows,self.folder)
        self.assertEqual(encode(rows),before)
        self.assertEqual(ex.verify(rows[::-1],self.folder),report)
        self.assertEqual(report['roundtrip'],'PASS')
        self.assertEqual(report['by_status'],dict.fromkeys(ex.STATES,1))
        self.assertEqual(report['types'],dict(INSERT=1,LWPOLYLINE=4))
        for k in ('ids_matched','geometries_matched','entities','geojson_features'):
            self.assertEqual(report[k],5)
        self.assertFalse(report['release_authorized'])
        self.assertEqual(report['verified_placements'],0)
        self.assertLess(report['max_coordinate_error_ft'],1e-6)
        self.assertLess(report['max_geojson_error_ft'],1e-6)
        doc = ezdxf.readfile(self.dxf)
        self.assertEqual(doc.units,21)
        model = doc.modelspace()
        self.assertEqual(model.get_geodata().get_crs(),(2229,True))
        a,b,c,d,z = model
        self.assertEqual(a.get_points('xy'),rows[0]['geometry']['coordinates'])
        self.assertEqual(a.dxf.const_width,.5)
        self.assertEqual([e.dxf.color for e in (a,b,d,z)],[2,256,256,7])
        self.assertEqual(c.dxf.true_color,0x44ff00)
        self.assertEqual(b.dxf.layer,'SDS-PRIVATE-CROSSWALK')
        self.assertTrue(b.closed)
        self.assertEqual(b.dxf.const_width,0)
        self.assertAlmostEqual(z.dxf.rotation,-95.25)
        self.assertIn('mirrored=True',[t.value for t in z.get_xdata(ex.APP)])
        self.assertTrue(next(z.virtual_entities()).closed)
        catalog = parse(self.geo.read_bytes())
        self.assertNotIn('crs',catalog)
        self.assertFalse(catalog['release_authorized'])
        first,second = catalog['features'][:2]
        self.assertEqual(first['properties']['review'],{'detail':'private'})
        lon,lat = first['geometry']['coordinates'][0]
        self.assertTrue(-119 < lon < -117 and 33 < lat < 35)
        self.assertTrue(sh.geometry.shape(second['geometry']).exterior.is_ccw)

    def test_pinned_arrow_classes_and_mirrors_reuse_rigid_shapes(self):
        rows = [arrow(kind,deg,dx) for kind in arrows.KINDS
                for dx,deg in [(0,0),(22,45.25),(43,193.75)]]
        report = ex.write(rows,self.folder)
        self.assertEqual(report['types'],dict(INSERT=15))
        self.assertEqual(report['blocks'],5)
        self.assertLess(report['max_coordinate_error_ft'],1e-6)

    def test_holes_preserved_under_one_id(self):
        area = sh.box(X,Y,X+10,Y+10).difference(sh.box(X+1,Y+1,X+4,Y+4))
        row = feature(family='hatching',geometry=sh.geometry.mapping(area))
        report = ex.write([row],self.folder)
        self.assertEqual((report['entities'],report['vertices'],report['blocks']),(1,8,1))
        self.assertEqual(len(parse(self.geo.read_bytes())['features'][0]['geometry']['coordinates']),2)

    def test_cad_tamper_rejected_even_at_constant_count(self):
        import ezdxf
        rows = [feature(),arrow()]
        ex.write(rows,self.folder)
        original = self.dxf.read_bytes()
        for case in ('units','scale','hide','width','id','shift','open','reverse','bulge'):
            with self.subTest(case=case):
                self.dxf.write_bytes(original)
                doc = ezdxf.readfile(self.dxf)
                model = doc.modelspace()
                line,symbol = model
                if case=='units':
                    doc.units = 2
                elif case=='scale':
                    model.get_geodata().dxf.horizontal_unit_scale = .5
                elif case=='hide':
                    doc.layers.get(line.dxf.layer).off()
                elif case=='width':
                    line.dxf.const_width = .4
                elif case=='id':
                    line.set_xdata(ex.APP,symbol.get_xdata(ex.APP))
                elif case=='shift':
                    symbol.dxf.insert += (1.,0.,0.)
                elif case=='open':
                    doc.blocks.get(symbol.dxf.name)[0].closed = False
                elif case=='reverse':
                    line.set_points(line.get_points()[::-1])
                else:
                    line[0] = (X,Y,0,0,.05)
                doc.saveas(self.dxf)
                with self.assertRaises(ValueError):
                    ex.verify(rows,self.folder)

    def test_geojson_tamper_rejected(self):
        rows = [feature(),arrow()]
        ex.write(rows,self.folder)
        original = self.geo.read_bytes()
        for case in ('drop','duplicate','property','shift'):
            with self.subTest(case=case):
                catalog = parse(original)
                ff = catalog['features']
                if case=='drop':
                    ff.pop()
                elif case=='duplicate':
                    ff[1] = ff[0]
                elif case=='property':
                    ff[0]['properties']['confidence'] = 1
                else:
                    ff[0]['geometry']['coordinates'][0][0] += .000001
                self.geo.write_bytes(encode(catalog))
                with self.assertRaises(ValueError):
                    ex.verify(rows,self.folder)

    def test_invalid_input_or_failed_verification_leaves_no_files(self):
        for rows in ([feature(),feature()], [feature(status='approved')],
                     [feature(confidence=True)], [feature(release_authorized=True)],
                     [feature(width_ft=-.25)], [feature(family='arrow')],
                     [feature(geometry=dict(type='LineString',coordinates=[[Y,X],[Y+1,X]]))],
                     [feature('bad\nID')]):
            with self.assertRaises(ValueError):
                ex.write(rows,self.folder)
            self.assertFalse(list(self.folder.iterdir()))
        with patch.object(ex,'_read_map',side_effect=ValueError('failed readback')):
            with self.assertRaises(ValueError):
                ex.write([feature()],self.folder)
        self.assertFalse(list(self.folder.iterdir()))

    def test_private_only_no_overwrite_and_no_partial_pair(self):
        with self.assertRaises(ValueError):
            ex.write([feature()], self.folder/'public')
        link = ex.os.link
        def collide(src,dst):
            if dst==self.geo:
                dst.write_bytes(b'prior')
            link(src,dst)
        with patch.object(ex.os,'link',side_effect=collide):
            with self.assertRaises(FileExistsError):
                ex.write([feature()],self.folder)
        with self.assertRaises(FileExistsError):
            ex.write([feature()],self.folder)
        self.assertFalse(self.dxf.exists())
        self.assertEqual(self.geo.read_bytes(),b'prior')


if __name__=='__main__':
    unittest.main()
