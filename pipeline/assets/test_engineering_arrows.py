"""Offline arrow drawing checks. Fixtures are never observations."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

import shapely as sh
from shapely.affinity import rotate, scale, translate

import engineering_arrows as arrows
from placement import digest, encode, parse


class ArrowAudit(unittest.TestCase):
    def setUp(self):
        self.symbols = arrows.library()
        self.shapes = {k: arrows.contour(k, self.symbols) for k in arrows.KINDS}
        self.graph = {'source': arrows.paint.SNAPSHOT,
                      'arms': {'a': {'node': 'n'}, 'b': {'node': 'n'}}}
        self.zones = {'a': sh.box(-30, -30, 30, 30), 'b': sh.box(2, -30, 30, 30)}
        self.attrs = dict(id='draft', src_index=1, kind='mutcd_arrow', arrow_kind='right',
                          symbol='CT-A24A-TYPE-IV-L', standard='3B-21(CA)', photo_kind='right',
                          kind_changed=False, placement='paint', img_date='2020-02',
                          match_score=0.91, confidence='H')
        self.ref = dict(subject='arrow', archive='arrows', locators=['tile'], flags=['2020_aerial'],
                        attributes=self.attrs)

    def inspect(self, geometry):
        return arrows.inspect(geometry, self.ref, {'a'}, self.zones, self.graph,
                              self.symbols, self.shapes)

    def test_original_sizes_mirror_and_five_independent_classes(self):
        through = self.shapes['through']
        self.assertAlmostEqual(through.bounds[3]-through.bounds[1], 10)
        self.assertAlmostEqual(self.shapes['left'].area, 20062269.5 * (10/9200)**2)
        for left, right in [('left','right'), ('through-left','through-right')]:
            self.assertTrue(scale(self.shapes[left], -1, 1, origin=(0,0)).equals(self.shapes[right]))
        for kind, template in self.shapes.items():
            moved = translate(rotate(template, -95.25, origin=(0,0)), 6393852, 1838074)
            result = arrows.fit(moved, self.shapes)
            self.assertEqual((result['best_kind'], result['iou'], result['rotation_grid_deg']),
                             (kind, 1, 95.25))
            self.assertEqual(set(result['scores']), set(arrows.KINDS))
        # The fit cannot rescale a wrong-size symbol to earn perfect overlap.
        self.assertLessEqual(arrows.fit(scale(through, 2, 2), self.shapes)['scores']['through'], .25)

    def test_right_uses_left_id_without_false_conflict(self):
        row = self.inspect(self.shapes['right'])
        self.assertIs(row['mirrored'], True)
        self.assertEqual(row['symbol'], row['expected_symbol'])
        self.assertEqual(row['flags'], ['2020_aerial'])
        self.assertEqual(row['fit']['best_kind'], 'right')
        self.assertIs(row['complete'], False)
        self.assertEqual(parse(encode(row)), row)
        version = row.pop('version')
        self.assertEqual(version, digest([arrows.paint.SNAPSHOT, self.ref, row]))

    def test_class_direction_and_reference_mismatches_do_not_cancel(self):
        self.attrs.update(photo_kind='left', standard='stale', symbol='wrong')
        row = self.inspect(self.shapes['left'])
        self.assertEqual(row['flags'], sorted(['2020_aerial', 'arrow_direction_changed',
            'direction_flag_mismatch', 'template_id_mismatch', 'standard_reference_mismatch',
            'shape_class_conflict']))
        self.assertIs(row['complete'], False)
        self.attrs.update(kind_changed=True)
        revised = self.inspect(self.shapes['left'])
        self.assertNotEqual(row['version'], revised['version'])
        self.assertNotIn('direction_flag_mismatch', revised['flags'])
        self.assertIn('arrow_direction_changed', revised['flags'])

    def test_withheld_point_is_not_a_drawing(self):
        ref = dict(archive='withheld', locators=['src_index=42'], flags=['no_aerial'],
                   attributes=dict(photo_kind='through', src_index=42, reason='no_aerial'))
        item = arrows.inspect(sh.Point(0,0), ref, {'a'}, self.zones, self.graph,
                              self.symbols, self.shapes)
        self.assertEqual(item['flags'], ['no_aerial', 'withheld'])
        self.assertIsNone(item['fit'])
        self.assertIsNone(item['arrow_kind'])
        self.assertIsNone(item['score'])
        self.assertIs(item['complete'], False)
        with self.assertRaisesRegex(ValueError, 'geometry'):
            self.inspect(sh.Point(0,0))

    def test_recompute_membership_and_reject_identity_drift(self):
        records = [('arrows', self.shapes['right'], self.attrs, 'tile')]
        refs = {'arrow:1': deepcopy(self.ref)}
        owners = {'arrow:1': {'a','b'}}
        def run():
            with patch.object(arrows.paint,'city_land',return_value=None), \
                    patch.object(arrows,'windows',return_value=(self.zones, owners)), \
                    patch.object(arrows,'sources',return_value=records):
                return arrows.audit(Path('.'), Path('.'), self.graph, [], refs)
        row = run()['arrow:1']
        self.assertEqual(row['arms'], ['a','b'])
        self.assertEqual(row['junctions'], ['n'])
        self.assertIn('multiple_search_areas', row['flags'])
        self.assertIn('centroid_outside_search', row['flags'])
        self.assertEqual(row['overlap_fraction']['a'], 1)
        self.assertTrue(0 < row['overlap_fraction']['b'] < 1)
        refs['arrow:1']['locators'] = ['other']
        with self.assertRaisesRegex(ValueError, 'locator'):
            run()
        refs['arrow:1'] = self.ref
        owners['arrow:1'] = {'a'}
        with self.assertRaisesRegex(ValueError, 'misplaced'):
            run()
        owners['arrow:1'] = {'a','b'}
        records.append(records[0])
        with self.assertRaisesRegex(ValueError, 'Repeated'):
            run()
        records.clear()
        with self.assertRaisesRegex(ValueError, 'Unresolved'):
            run()

    def test_changed_source_or_template_fails_closed(self):
        with patch.object(arrows,'file_digest',return_value='0'*64):
            with self.assertRaisesRegex(ValueError, 'template'):
                arrows.library()
            with self.assertRaisesRegex(ValueError, 'archive'):
                list(arrows.sources(Path('.'), []))


if __name__ == '__main__':
    unittest.main()
