"""Private hypothesis exchange, isolation, and readback tests."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import paint_inferred_bars as bars
from placement import digest, encode, parse


def sample(uid='a', x=6428183.3, y=1842357.72, **overrides):
    points = [(x,y),(x+6,y+8),(x+7.6,y+6.8),(x+1.6,y-1.2),(x,y)]
    result = dict(id=uid, arm='arm-1', group='row-1', family='crosswalk_bar',
                  geometry=dict(type='Polygon',coordinates=[points]), width_ft=2., length_ft=10.,
                  flags=['pattern_only'], crossing_fit=dict(position='interior',anchors=['l','r']),
                  release_authorized=False, status='inferred')
    result.update(overrides)
    return result


def runs(*items):
    return {'J01':dict(entities=[sample('observed', status='observed')], pattern_hypotheses=list(items))}


class InferredBars(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dxf, self.geo = self.root/bars.DXF, self.root/bars.GEOJSON

    def test_no_hypotheses_no_files_or_fabricated_success(self):
        for batch in ({}, runs(), {'J01':dict(entities=[sample()])}):
            result = bars.write(batch, self.root)
            self.assertEqual(result, bars.verify(batch, self.root))
            self.assertEqual(result['entities'], 0)
            self.assertEqual(result['roundtrip'], 'EMPTY')
            self.assertFalse(result['release_authorized'])
            self.assertFalse(list(self.root.iterdir()))
        self.geo.write_bytes(b'prior')
        with self.assertRaises(ValueError):
            bars.verify({}, self.root)

    def test_no_invalid_or_observed_bars(self):
        for batch in (runs(sample(),sample()), runs(sample(status='observed')),
                      runs(sample(family='limit_line')), runs(sample(width_ft=0)),
                      runs(sample(release_authorized=True)), runs(sample(crossing_fit={})),
                      runs(sample(geometry=dict(type='LineString',coordinates=[[0,1],[0,2]]))),
                      runs(sample(x=-118., y=34.))):
            with self.assertRaises(ValueError):
                bars.write(batch, self.root)
        with self.assertRaises(ValueError):
            bars.write(runs(sample()), self.root/'public')
        self.assertFalse(list(self.root.iterdir()))


@unittest.skipUnless(importlib.util.find_spec('ezdxf'), 'Optional DXF reader')
class InferredExchange(unittest.TestCase):
    setUp = InferredBars.setUp

    def test_editable_exact_separate_pair(self):
        import ezdxf
        batch = runs(sample())
        batch['J02'] = dict(pattern_hypotheses=[sample('b',x=6428199.,pitch_ft=5.0)])
        before = encode(batch)
        report = bars.write(batch, self.root)
        self.assertEqual(report, bars.verify(batch, self.root))
        self.assertEqual(encode(batch), before)
        self.assertEqual(set(report['files']), {bars.DXF, bars.GEOJSON})
        self.assertEqual(report['roundtrip'], 'PASS')
        self.assertEqual(report['entities'], 2)
        self.assertEqual(report['junctions'], 2)
        self.assertEqual(report['verified_placements'], 0)
        self.assertFalse(report['release_authorized'])
        self.assertLess(report['max_geojson_error_ft'], 1e-5)
        self.assertLess(report['max_coordinate_error_ft'], 1e-5)
        doc = ezdxf.readfile(self.dxf)
        self.assertEqual(doc.units, 21)
        self.assertEqual(doc.modelspace().get_geodata().get_crs(), (2229,True))
        self.assertFalse(doc.layers.get(bars.LAYER).dxf.plot)
        catalog = parse(self.geo.read_bytes())
        self.assertFalse(catalog['release_authorized'])
        self.assertEqual([f['id'] for f in catalog['features']], ['a','b'])
        for feature, bar in zip(catalog['features'], doc.modelspace(), strict=True):
            props = feature['properties']
            self.assertEqual(props['status'], 'inferred')
            self.assertFalse(props['release_authorized'])
            self.assertEqual(props['crossing_fit']['anchors'], ['l','r'])
            self.assertEqual(bar.dxf.layer, bars.LAYER)
            self.assertTrue(bar.closed)
            self.assertEqual(bar.dxftype(), 'LWPOLYLINE')
            self.assertEqual(bar.get_points('xy'), batch[props['junction_id']]['pattern_hypotheses'][0]
                             ['geometry']['coordinates'][0][:-1])
            tags = [t.value for t in bar.get_xdata(bars.ex.APP)]
            self.assertIn('release_authorized=false', tags)
            self.assertIn('properties_sha256='+digest(props), tags)
        with self.assertRaises(FileExistsError):
            bars.write(batch, self.root)

    def test_tamper_fails_readback(self):
        import ezdxf
        batch = runs(sample())
        bars.write(batch, self.root)
        original = self.dxf.read_bytes()
        for kind in ('plot','shift','closure'):
            self.dxf.write_bytes(original)
            doc = ezdxf.readfile(self.dxf)
            bar = doc.modelspace()[0]
            if kind == 'plot':
                doc.layers.get(bars.LAYER).dxf.plot = 1
            elif kind == 'shift':
                bar.translate(.1,0,0)
            else:
                bar.closed = False
            doc.saveas(self.dxf)
            with self.assertRaises(ValueError):
                bars.verify(batch, self.root)
        self.dxf.write_bytes(original)
        data = parse(self.geo.read_bytes())
        data['features'][0]['properties']['release_authorized'] = True
        self.geo.write_bytes(encode(data))
        with self.assertRaises(ValueError):
            bars.verify(batch, self.root)

    def test_no_partial_pair_on_failure(self):
        with patch.object(bars.ex,'_read_map',side_effect=ValueError):
            with self.assertRaises(ValueError):
                bars.write(runs(sample()), self.root)
        self.assertFalse(list(self.root.iterdir()))
        link = bars.os.link
        def collide(src,dst):
            if dst == self.geo:
                dst.write_bytes(b'other')
            link(src,dst)
        with patch.object(bars.os, 'link', side_effect=collide):
            with self.assertRaises(FileExistsError):
                bars.write(runs(sample()), self.root)
        self.assertFalse(self.dxf.exists())
        self.assertEqual(self.geo.read_bytes(), b'other')


if __name__ == '__main__':
    unittest.main()
