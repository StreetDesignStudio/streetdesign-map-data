"""No network. Exercise image selection, metadata, time separation and georeferencing."""
from contextlib import redirect_stdout
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import paint_imagery as pi


def site(lon, lat, legs=3, kind='junction', issues=()):
    return dict(xy=[lon, lat], legs=list(range(legs)), corridor='Example', cross='Test',
                kind=kind, issues=issues)


NODES = {'WES-2-2': site(-118.2, 34.1, 4, issues=('split',)),
         'SUN-1-1': site(-118.5, 34.0, 3),
         'SUN-3-3': site(-118.4, 34.1, kind='candidate')}


class InventoryTests(unittest.TestCase):
    def test_all_bbox_limit_and_order(self):
        self.assertEqual(pi.graph_ids(NODES), ['SUN-1-1', 'WES-2-2'])
        self.assertEqual(pi.graph_ids(NODES, bbox=(-118.5, 34, -118.45, 34.2)), ['SUN-1-1'])
        self.assertEqual(pi.graph_ids(NODES, bbox=(-118.25, 34, -118.2, 34.1)), ['WES-2-2'])
        self.assertEqual(pi.graph_ids(NODES, limit=1), ['SUN-1-1'])
        self.assertEqual(pi.graph_ids(NODES, ids=['WES-2-2', 'WES-2-2']), ['WES-2-2'])

    def test_rejects_swapped_bounds_candidates_and_bad_limits(self):
        for kw in (dict(bbox=(-118, 34, -119, 35)), dict(bbox=(34, -119, 35, -118)),
                   dict(ids=['SUN-3-3']), dict(ids=['missing']), dict(limit=0)):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                pi.graph_ids(NODES, **kw)

    def test_validation_selection_does_not_use_labels_or_file_order(self):
        nodes = {'SUN-%d-1' % i: site(-118.5+i*.01, 34, i % 2+3) for i in range(30)}
        original = pi.select(nodes)
        for node in nodes.values():
            node['observations'] = {'crosswalk': 888}
        self.assertEqual(original, pi.select(dict(reversed(list(nodes.items())))))
        self.assertEqual([len(nodes[k]['legs']) for k in original], [4, 3, 4, 4, 3, 4])

    def test_cli_without_optional_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            index = work/'index.json'
            index.write_text(json.dumps(dict(nodes=NODES)))
            selection = work/'selection.json'
            selection.write_text(json.dumps(['WES-2-2', 'SUN-1-1']))
            base = ['--index', str(index), '--out', str(work), '--cache', str(work/'cache')]
            for args, expected in [
                (['--selection', str(selection)], ['WES-2-2', 'SUN-1-1']),
                (['--all', '--limit', '1'], ['SUN-1-1']),
                (['--bbox', '-118.25', '34', '-118.2', '34.1'], ['WES-2-2']),
                (['--all'], ['SUN-1-1', 'WES-2-2'])]:
                with self.subTest(args=args), patch.object(pi, 'acquire_naip'), \
                        patch.object(pi, 'acquire_ept'), patch.object(pi, 'pack') as save, \
                        redirect_stdout(StringIO()):
                    pi.main(base+args)
                    self.assertEqual([c.args[1] for c in save.call_args_list], expected)


class SourceTests(unittest.TestCase):
    def test_disk_cache_reuse_and_offline_miss(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pi, 'urlopen') as get:
            get.return_value = BytesIO(b'{"hello":1}')
            first = pi.Cache(tmp).json(pi.EPT+'ept.json')
            self.assertEqual(pi.Cache(tmp, offline=True).json(pi.EPT+'ept.json'), first)
            get.assert_called_once()
            with self.assertRaises(FileNotFoundError):
                pi.Cache(tmp, offline=True).json(pi.EPT+'missing.json')
            with self.assertRaises(ValueError):
                pi.Cache(tmp).json('https://invalid.example/test')
            get.assert_called_once()

    def test_bad_provider_payload_never_cached(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pi, 'urlopen') as get:
            get.return_value = BytesIO(b'{"error":{"code":403}}')
            with self.assertRaises(ValueError):
                pi.Cache(tmp).json(pi.USDA+'/query')
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_native_crop_and_tile_edge(self):
        obj = {'id': 'sample', 'properties': {'proj:code': 'EPSG:26911',
               'proj:transform': [.6, 0, 1000., 0, -.6, 2000.], 'proj:shape': [500, 500]}}
        link = pi.catalog_crop(obj, (1150, 1850))
        self.assertIn('/1030.0,1730.0,1270.0,1970.0/400x400.tif?', link)
        self.assertIn('image%7C1%2C2%2C3', link)
        self.assertIsNone(pi.catalog_crop(obj, (1002, 1998)))
        obj['properties']['proj:code'] = 'EPSG:3857'
        with self.assertRaises(ValueError):
            pi.catalog_crop(obj, (1150, 1850))

    def test_rejects_inconsistent_usda_stac_date(self):
        class Fake:
            def json(self, url):
                if url.startswith(pi.USDA):
                    return dict(features=[dict(attributes=dict(
                        year_ts=2024, ST='CA', Category=1, QQDATE=1714953600000,
                        Name='m_3411861_sw_11_060_20240506'))])
                return dict(id=url.split('/')[-1], properties={'datetime': '2024-05-07'})
        with self.assertRaisesRegex(ValueError, 'date mismatch'):
            pi.acquire_naip(NODES['SUN-1-1'], Fake())

    def test_hierarchy_descent_keeps_only_intersecting_nodes(self):
        pages = {'0-0-0-0': {'0-0-0-0': 3, '5-3-3-3': -1, '5-7-7-7': -1},
                 '5-3-3-3': {'5-3-3-3': 20, '6-6-6-6': 10, '6-6-6-7': 18}}
        result = pi.ept_nodes([0, 0, 0, 64, 64, 64], 6.5, 6.5, .1, 6.1, 6.9, pages.get)
        self.assertEqual(result, {'5-3-3-3': 20, '6-6-6-6': 10})

    def test_date_filter_prefers_spatial_support_and_does_not_merge(self):
        earlier = 381389879
        later = earlier+86400
        pts = np.array([[0, 0, 8, earlier], [1, 1, 6, earlier],
                        [0, 0, 8, later], [.1, .1, 4, later], [.2, .1, 6, later]])
        kept, stats = pi.one_day(pts, 0, 0)
        self.assertEqual(len(stats), 2)
        self.assertEqual(list(kept[:, 3]), [earlier, earlier])
        self.assertEqual(pi.gps_utc(earlier).date().isoformat(), '2023-10-15')
        with self.assertRaises(ValueError):
            pi.gps_utc(8100)

    def test_idw_has_bounded_support(self):
        try:
            import scipy.spatial  # noqa: F401
        except ImportError:
            self.skipTest('acquisition requires scipy')
        pts = np.array([[.06, -.06, 26000.], [.06, -.06, 28000.]])
        raw = pi.surface(pts, 0, 0, 12)
        self.assertEqual(raw[6, 6], 27000)
        self.assertEqual(raw[0, 0], 0)

    def test_image_georeferencing_and_coverage_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'lidar.tif'
            x, y = 368000, 3769000
            a = np.tile(np.arange(800, dtype=np.uint16)+1, (800, 1))
            pi.write_intensity(path, a, x, y)
            meta = pi.geotiff(path, 26911, 800, .12, (x, y))
            self.assertEqual(meta['affine_gdal'], [367952., .12, 0., 3769048., 0., -.12])
            self.assertEqual(meta['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            with self.assertRaisesRegex(ValueError, 'CRS'):
                pi.geotiff(path, 6340, 800, .12, (x, y))
            with self.assertRaisesRegex(ValueError, 'away'):
                pi.geotiff(path, 26911, 800, .12, (x+20, y))
            a[260:540, 260:540] = 0
            pi.write_intensity(path, a, x, y)
            with self.assertRaisesRegex(ValueError, 'support'):
                pi.geotiff(path, 26911, 800, .12, (x, y))


if __name__ == '__main__':
    unittest.main()
