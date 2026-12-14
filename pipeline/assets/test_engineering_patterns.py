"""Synthetic drawing geometry in survey feet. No observations or release credit."""
from pathlib import Path
import unittest
from unittest.mock import patch

import shapely as sh

import engineering_patterns as patterns
from placement import encode, parse


class SectionTests(unittest.TestCase):
    def profile(self, items, leg=None):
        if leg is None:
            leg = sh.LineString([(0,0),(100,0)])
        refs = {k:dict(attributes=dict(pattern=p), locators=[k], flags=[],
                       subject='centerline' if 'yellow' in p else 'lane_line')
                for k,(p,g) in items.items()}
        geometries = {k:g for k,(p,g) in items.items()}
        row = patterns.profile('node',leg,leg.buffer(80,cap_style='flat'),set(items),refs,geometries)
        self.assertFalse(row['complete'])
        self.assertEqual(row,parse(encode(row)))
        return row

    def test_outward_right_reverses_and_pattern_labels_are_preserved(self):
        items = {'x':('double_yellow',sh.LineString([(0,4),(100,4)])),
                 'y':('broken_white',sh.LineString([(-10,-7),(110,-7)]))}
        row = self.profile(items)
        self.assertEqual(row['continuous_ids'],['x','y'])
        self.assertEqual(row['records']['x']['pattern'],'double_yellow')
        self.assertEqual(row['records']['y']['pattern'],'broken_white')
        self.assertTrue(row['records']['y']['clipped'])
        self.assertEqual([s['station_ft'] for s in row['sections']],[25,50,75])
        for section in row['sections']:
            self.assertEqual([h['offset_ft'] for h in section['hits']],[-4,7])
            self.assertEqual(section['gaps'],[dict(left='x',right='y',gap_ft=11)])
        rev = self.profile(items,sh.LineString([(100,0),(0,0)]))
        self.assertEqual([h['offset_ft'] for h in rev['sections'][1]['hits']],[-7,4])
        self.assertNotEqual(row['version'],rev['version'])

    def test_bend_and_vertex_are_sampled_locally(self):
        leg = sh.LineString([(0,0),(50,0),(50,50)])
        items = {'b':('solid_white',sh.LineString([(0,-4),(25,-4),(54,-4),(54,50)]))}
        row = self.profile(items,leg)
        self.assertEqual([s['hits'][0]['offset_ft'] for s in row['sections']],[4,5.66,4])
        self.assertTrue(all(len(s['hits'])==1 for s in row['sections']))

    def test_distinct_sources_and_separated_parts_are_not_connected(self):
        row = self.profile({'a':('solid_white',sh.LineString([(0,0),(30,0)])),
                            'b':('broken_white',sh.LineString([(30,0),(100,0)])),
                            'c':('solid_yellow',sh.MultiLineString([[(0,8),(60,8)],[(65,8),(100,8)]]))})
        self.assertFalse(row['continuous_ids'])
        self.assertIn('section_membership_change',row['flags'])
        self.assertIn('multipart_in_search',row['flags'])

    def test_transverse_and_multiple_hits_cannot_define_spacing(self):
        row = self.profile({'a':('solid_white',sh.LineString([(0,2),(80,2),(80,5),(0,5)])),
                            'b':('broken_yellow',sh.LineString([(30,-30),(70,30)])),
                            'c':('solid_yellow',sh.LineString([(50,-24),(50,-7)]))})
        self.assertIn('multiple_section_hits',row['flags'])
        self.assertIn('nonlongitudinal_hit',row['flags'])
        self.assertEqual(row['continuous_ids'],[])
        mid = row['sections'][1]
        self.assertEqual({h['orientation'] for h in mid['hits']},{'coincident','along','transverse'})
        self.assertEqual(mid['gaps'],[])

    def test_no_records_short_segment_and_duplicate_offsets(self):
        empty = self.profile({})
        self.assertIn('no_records',empty['flags'])
        short = self.profile({'s':('broken_white',sh.LineString([(0,1),(10,1)]))})
        self.assertIn('unsampled_record',short['flags'])
        self.assertNotIn('no_records',short['flags'])
        pair = self.profile({k:('broken_white',sh.LineString([(0,1),(80,1)])) for k in ('i','j')})
        self.assertIn('coincident_offsets',pair['flags'])
        self.assertTrue(all(len(s['hits'])==2 and not s['gaps'] for s in pair['sections']))

    def test_archive_pin_and_locator_are_required(self):
        with patch.object(patterns,'file_digest',return_value='bad'):
            with self.assertRaisesRegex(ValueError,'archive'):
                patterns.drawings(Path('.'),[],{})
        with patch.object(patterns,'file_digest',return_value=patterns.paint.ARCHIVES['lines'][1]), \
                patch.object(patterns.paint,'candidates',return_value=[]):
            with self.assertRaisesRegex(ValueError,'locator'):
                patterns.drawings(Path('.'),[],{'i':{'locators':['missing']}})


if __name__ == '__main__':
    unittest.main()
