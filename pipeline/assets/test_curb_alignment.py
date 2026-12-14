"""Spatial checks for the LA City curb screening tool, without network access."""
from collections import Counter, defaultdict
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import shapely as sh

if __package__:
    from . import curb_alignment as audit
else:
    import curb_alignment as audit


class CurbChecks(unittest.TestCase):
    def test_distances_are_to_line_interiors_and_threshold_is_exclusive(self):
        curb = sh.LineString([(0, 0), (200, 0)])
        far = sh.LineString([(0, 90), (200, 90)])
        index = sh.STRtree([curb, curb, far])
        points = sh.points([100, 100, 110, 180, 180, 180], [0, -15, 18, -100, -101, 85])
        d, ref = audit.nearest(index, points, 100)
        np.testing.assert_allclose(d, [0, 15, 18, 100, np.nan, 5], equal_nan=True)
        np.testing.assert_array_equal(ref, [0, 0, 0, 0, -1, 2])
        s = audit.summarize(d, 15)
        self.assertEqual(s['within_screen_ft'], 3)
        self.assertEqual(s['over_screen_with_reference'], 2)
        self.assertEqual(s['no_reference_in_radius'], 1)
        self.assertEqual(s['matched_quantiles_ft']['p50'], 15)
        self.assertIsNone(audit.summarize([np.nan], 15)['matched_quantiles_ft'])

    def test_missing_and_changed_reference_stop_the_run(self):
        with self.assertRaisesRegex(ValueError, 'nonempty reference'):
            audit.nearest(sh.STRtree([]), sh.points([0], [0]), 100)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            curb = root / 'curb_face.pmtiles'
            with self.assertRaisesRegex(ValueError, 'Missing or empty'):
                audit.run(root, curb, root)
            for name in [curb.name, 'geom1.geojson', *audit.inv.TILES]:
                (root / name).write_bytes(b'wrong source')
            with self.assertRaisesRegex(ValueError, 'differs from'):
                audit.run(root, curb, root)
            with patch.object(audit, 'CURB_SHA', sha256(curb.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(ValueError, 'Source drift'):
                    audit.run(root, curb, root)
            for a, b in ((1, 1), (-2, 7), (15, float('inf')), (0, 0)):
                with self.assertRaisesRegex(ValueError, 'screening distance'):
                    audit.run(root, curb, root, a, b)

    def test_queue_positions_context_and_search_edge(self):
        x, y = audit.inv.TO_LOCAL(-118.25, 34.05)
        line = sh.LineString([(x-500, y), (x+500, y)])
        region = sh.box(x-500, y-500, x+500, y+500)
        # A second jurisdiction overlaps only the last point. It must be withheld.
        places = {audit.inv.LA: region, 'other': sh.box(x-20, y+289, x+20, y+310)}
        batch = []
        for i, (offset, kind) in enumerate([
                (7, 'streetlight'), (17, 'sign_review'), (101, 'fire_hydrant'),
                (28, 'traffic_signal_head'), (170, 'signal_site'), (27, 'sewer_manhole'),
                (300, 'utility_pole')], 1):
            lon, lat = audit.inv.TO_WORLD(x, y + offset)
            batch.append((i, lon, lat, kind))
        for has_tile in (True, False):
            totals, values, queue = Counter(), defaultdict(list), defaultdict(Counter)
            writer = io.BytesIO()
            tiles = {audit.tile_at(row[1], row[2], 17) for row in batch} if has_tile else set()
            reference = (sh.STRtree([line]), [('17/1/1:0:0', 'curb-a', 'inferred', 0)], tiles, 17)
            audit.check_batch(batch, 'test.pmtiles', places, reference, 15, 100, writer, totals, values, queue)
            self.assertEqual(sum(totals.values()), 6)
            self.assertNotIn('utility_pole', totals)
            self.assertNotIn('sewer_manhole', values)
            self.assertIn('traffic_signal_head', values)
            self.assertNotIn('traffic_signal_head', queue)
            self.assertNotIn('signal_site', queue)
            a, b = [json.loads(line) for line in writer.getvalue().splitlines()]
            self.assertEqual(a['properties']['point_ordinal'], 2)
            self.assertEqual(a['geometry']['coordinates'], list(batch[1][1:3]))
            self.assertEqual(a['properties']['curb_source_id'], 'curb-a')
            self.assertAlmostEqual(a['properties']['distance_ft'], 17, places=2)
            self.assertEqual(b['properties']['reason'], 'no_curb_in_radius' if has_tile else 'no_local_curb_tile')
            self.assertIsNone(b['properties']['distance_ft'])
            self.assertNotIn('curb_lon', b['properties'])


if __name__ == '__main__':
    unittest.main()
