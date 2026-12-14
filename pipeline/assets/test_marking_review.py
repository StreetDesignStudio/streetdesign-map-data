"""Offline tests for the LA directed-leg inspection queue. No publication."""
from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
import shapely as sh

if __package__:
    from . import marking_review as mr
else:
    import marking_review as mr


DAY = date(2026, 12, 14)
START = date(2026, 1, 1)
X, Y = mr.TO_FT(-118.25, 34.05)
LAND = sh.box(X - 200, Y - 200, X + 200, Y + 200)


def leg(key='leg', dx=100, dy=0):
    line = sh.LineString([(X, Y), (X + dx, Y + dy)])
    f = dict(type='Feature', properties=dict(id=key, junction_id='site', kind='junction'),
             geometry=sh.geometry.mapping(sh.transform(line, mr.TO_LL, interleaved=False)))
    return f, line


class Queue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def file(self, name, features):
        path = self.root/name
        path.write_text(json.dumps(dict(type='FeatureCollection', features=features)))
        return path

    def test_legs_validate_geometry_city_and_identity(self):
        f, _ = leg()
        path = self.file('legs.json', [f])
        self.assertEqual(list(mr.read_legs(path, LAND)), ['leg'])
        for features in ([f, f], [f, leg('copy')[0]], [leg(dx=0)[0]], [leg(dx=210)[0]], []):
            with self.subTest(features=features), self.assertRaises(ValueError):
                mr.read_legs(self.file('legs.json', features), LAND)

    def test_superseded_lines_and_arrows_are_excluded(self):
        for kind in ('lane_line', 'double_yellow', 'mutcd_arrow', 'lane_dim', 'curb_dim_lbl'):
            self.assertIsNone(mr.category('other', dict(kind=kind)))
        for kind in ('double_yellow', 'solid_yellow', 'dashed_yellow'):
            self.assertEqual(mr.category('lines', dict(kind=kind)), 'centerline')
        self.assertEqual(mr.category('lines', dict(kind='lane_line')), 'lane_line')
        self.assertEqual(mr.category('withheld', {}), 'arrow')
        self.assertIn('route_only', mr.review_flags('other', dict(kind='bikeway')))
        self.assertIn('restricted_source', mr.review_flags('other', dict(provenance='google_maps_z20_satellite_cv')))
        self.assertIn('inferred', mr.review_flags('red_curb', dict(verification='rule_inferred')))
        self.assertIn('inferred', mr.review_flags('other', dict(provenance='reconstructed_from_signal_control')))
        self.assertIn('standardized', mr.review_flags('ramp', {}))

    def test_withheld_arrow_retrieval_and_empty_checks(self):
        def arrow(i, x, y):
            return dict(geometry=dict(type='Point', coordinates=mr.TO_LL(X+x, Y+y)),
                        properties=dict(reason='paint_not_found_2020_aerial', src_index=i))
        # Longitudinal exclusion, LA land clipping and the 80 foot cross section.
        held = self.file('arrows.json', [arrow(1, 20, 10), arrow(2, -5, 0), arrow(3, 20, 45),
                                         arrow(4, 30, -90)])
        flags = self.file('lines.json', [dict(properties=dict(qa_flags='lane_width'))])
        legs = {'leg': leg()}
        index, bags, audit = mr.collect(legs, dict(withheld=held, line_review=flags),
                                        sh.box(X-200, Y-200, X+200, Y+40))
        self.assertEqual(list(index), ['arrow:1'])
        self.assertIn('paint_not_found_2020_aerial', index['arrow:1']['flags'])
        self.assertEqual(audit['withheld']['matched'], 1)
        self.assertEqual(audit['line_review']['records'], 1)
        rows = list(mr.tasks(legs, index, bags))
        mr.assess(rows, index, {}, None, None, DAY)
        report, geo = mr.report(legs, rows, audit, DAY)
        self.assertEqual(report['tasks'], 15)
        self.assertEqual(report['reviewed'], 0)
        self.assertEqual(report['by_junction']['site']['held'], 15)
        self.assertEqual(report['without_records'], 14)
        self.assertEqual(geo['features'][0]['properties']['with_records'], 1)
        self.assertIs(report['release_authorized'], False)
        with self.assertRaisesRegex(ValueError, 'Repeated withheld'):
            mr.collect(legs, dict(withheld=self.file('dupes.json', [arrow(1, 3, 4)]*2)), LAND)

    def test_unknown_edition_fails_before_review(self):
        name = next(iter(mr.ARCHIVES.values()))[0]
        (self.root/name).parent.mkdir()
        (self.root/name).write_bytes(b'wrong edition')
        with self.assertRaisesRegex(ValueError, 'damaged edition'):
            list(mr.sources(self.root))

    def test_city_boundary_drift_blocks_generation(self):
        with self.assertRaisesRegex(ValueError, 'Different DPW'):
            mr.city_land(self.file('other.json', []))

    def test_max_zoom_tile_decode_preserves_north_and_source_address(self):
        from types import SimpleNamespace
        import gzip
        z = 16
        x, y = mr.tile_xy(-118.25, 34.05, z)
        data = mr.mapbox_vector_tile.encode({
            'name': 'a', 'features': [
                {'geometry': sh.Point(10, 20), 'properties': {}},
                {'geometry': sh.Point(10, 30), 'properties': {}},
                {'geometry': sh.Point(-1, 30), 'properties': {}},
            ]}, default_options={'y_coord_down': True})
        reader = SimpleNamespace(get=lambda *_: gzip.compress(data))
        rows = list(mr.decode_tile(reader, z, x, y))
        self.assertEqual(len(rows), 2)
        self.assertGreater(rows[0][0].y, rows[1][0].y)
        self.assertEqual(rows[0][2], f'{z}/{x}/{y}/a/0')
        self.assertEqual(mr.tile_xy(*mr.TO_LL(rows[0][0].x, rows[0][0].y), z), (x, y))

    def test_tile_replays_yield_one_record_with_both_locators(self):
        p = dict(kind='lane_line')
        g = sh.LineString([(X, Y), (X+20, Y)])
        with patch.object(mr, 'candidates', return_value=[(g, p, 'a'), (sh.reverse(g), p, 'b')]):
            index, bags, audit = mr.collect({'leg': leg()}, dict(lines=Path('tiles'),
                                            line_review=self.file('flags', [])), LAND)
        self.assertEqual(len(bags['leg', 'lane_line']), 1)
        self.assertEqual(next(iter(index.values()))['locators'], ['a', 'b'])
        self.assertEqual(audit['geometry_pairs'], {})

    def test_intersections_are_review_pairs_and_not_physical_counts(self):
        rows = {'a': ('lane_line', [(0, 0), (10, 0)]), 'b': ('curb', [(4, -2), (4, 2)]),
                'c': ('lane_line', [(5, 0), (20, 0)]), 'd': ('lane_line', [(20, 0), (24, 0)]),
                'e': ('driveway', [(23, 0), (23, 5)]), 'f': ('ramp', [(20, 4), (25, 4)])}
        index = {k: dict(subject=v[0], flags=[]) for k, v in rows.items()}
        parts = [(k, sh.LineString(v[1])) for k, v in rows.items()]
        counts = mr.screen(index, {0: parts, 1: parts}, [sh.box(-1, -1, 30, 10)]*2)
        self.assertEqual(counts, dict(crosses_curb_reference=1, overlapping_records=1, ramp_driveway_contact=1))
        self.assertEqual(index['a']['check_against']['overlapping_records'], ['c'])
        self.assertNotIn('check_against', index['d'])


class Evidence(unittest.TestCase):
    """Small test images exercise decode/hash paths only. No field assertion."""
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.index = {'a': dict(flags=['2020_aerial'])}
        self.task = dict(task_id='site/leg/arrow', fingerprint='fingerprint', records=['a'])
        self.record = dict(task_id=self.task['task_id'], fingerprint=self.task['fingerprint'],
                           inspected=str(DAY), reviewer='Fixture', omissions_checked=True,
                           geometry_checked=True, uncertain=False, notes='Fixture comparison',
                           decisions=dict(a='confirm'))
        for view, color in [('overhead', 'red'), ('street', 'blue')]:
            path = self.root/(view + '.png')
            image = Image.new('RGB', (32, 32), color)
            image.putpixel((2, 3), (0, 255, 0))
            image.save(path)
            capture = dict(license='Owned test fixture', licensed_for_inventory=True, file=path.name,
                           source=f'owned://{view}/sample', captured='2026-06-10',
                           sha256=sha256(path.read_bytes()).hexdigest())
            self.record[view] = dict(count=1, details='Fixture', full_leg_clear=True, captures=[capture])

    def check(self):
        return mr.blockers(self.task, self.index, self.record, self.root, START, DAY)

    def test_reviewer_observation_and_omission_must_both_be_explicit(self):
        self.assertEqual(self.check(), [])
        for k, v in [('reviewer', ' '), ('inspected', '2027-01-02'), ('fingerprint', 'old'),
                     ('notes', None), ('omissions_checked', False), ('uncertain', True),
                     ('geometry_checked', False), ('decisions', {}), ('overhead', None), ('street', {})]:
            with self.subTest(k=k), patch.dict(self.record, {k: v}):
                self.assertTrue(self.check())
        self.task['records'] = []
        self.record['decisions'] = {}
        self.assertIn('omission_or_count_conflict', self.check())
        self.record['street']['count'] = 0
        self.assertIn('views_disagree', self.check())
        self.record['overhead']['count'] = 0
        self.assertEqual(self.check(), [])
        self.record['overhead']['count'] = False
        self.assertIn('incomplete_overhead', self.check())

    def test_reject_missing_stale_unlicensed_or_substituted_images(self):
        capture = self.record['street']['captures'][0]
        for field, val in [('captured', '2020-02-01'), ('captured', '2030-01-01'),
                           ('license', 'unknown'), ('licensed_for_inventory', 'true'),
                           ('source', 'https://maps.google.com/data'),
                           ('source', 'https://graph.mapillary.com/1?access_token=x'),
                           ('source', 'https://image.gis.lacounty.gov/photo'),
                           ('source', 'https://graph.mapillary.com.example.org/x'),
                           ('file', 'missing.jpg'), ('sha256', '0'*64)]:
            with self.subTest(field=field, value=val), patch.dict(capture, {field: val}):
                self.assertIn('unusable_street', self.check())
        self.record['street']['full_leg_clear'] = False
        self.assertIn('incomplete_street', self.check())

    def test_city_location_point_does_not_establish_stripe_geometry(self):
        self.assertEqual(self.check(), [])
        self.index['a'] = dict(subject='crosswalk', flags=[],
                               attributes=dict(provenance='authoritative_ladot_161'))
        self.assertEqual(self.check(), ['independent_geometry_required'])
        self.record['decisions']['a'] = 'reject'
        self.record['street']['count'] = self.record['overhead']['count'] = 0
        self.assertEqual(self.check(), [])

    def test_bad_bytes_and_reused_pixels(self):
        capture = self.record['street']['captures'][0]
        for data in [b'not an image', (self.root/'overhead.png').read_bytes()]:
            (self.root/'street.png').write_bytes(data)
            capture['sha256'] = sha256(data).hexdigest()
            self.assertTrue(self.check())

    def test_inference_and_withheld_records_cannot_confirm_drawing(self):
        for flag in mr.NEEDS_CORRECTION:
            with self.subTest(flag=flag):
                self.index['a']['flags'] = [flag]
                self.assertIn('independent_geometry_required', self.check())

    def test_overlap_needs_resolution_and_no_double_confirmation(self):
        self.index['a']['check_against'] = dict(overlapping_records=['b'])
        self.index['b'] = dict(flags=[], check_against=dict(overlapping_records=['a']))
        self.assertIn('drawing_conflict_unresolved', self.check())
        self.record['conflict_resolution'] = 'Fixture'
        self.task['records'].append('b')
        self.record['decisions']['b'] = 'confirm'
        for view in ('overhead', 'street'):
            self.record[view]['count'] = 2
        mr.assess([self.task], self.index, {self.task['task_id']: self.record}, self.root, START, DAY)
        self.assertIn('overlapping_claims', self.task['holds'])
        self.record['decisions']['b'] = 'duplicate'
        for view in ('overhead', 'street'):
            self.record[view]['count'] = 1
        mr.assess([self.task], self.index, {self.task['task_id']: self.record}, self.root, START, DAY)
        self.assertEqual(self.task['holds'], [])

    def test_shared_arrows_require_one_leg_and_review_record(self):
        second = dict(self.task, task_id='second')
        claims = {self.task['task_id']: self.record, 'second': dict(deepcopy(self.record), task_id='second')}
        for actions, expected in [(['confirm', 'confirm'], 'claimed_on_multiple_legs'),
                                  (['other_leg', 'other_leg'], 'unresolved_other_leg')]:
            for r, action in zip(claims.values(), actions):
                r['decisions']['a'] = action
            mr.assess([self.task, second], self.index, claims, self.root, START, DAY)
            for row in [self.task, second]:
                self.assertIn(expected, row['holds'])
        with self.assertRaisesRegex(ValueError, 'Unknown review task'):
            mr.assess([self.task], self.index, claims, self.root, START, DAY)
        path = self.root/'records.jsonl'
        path.write_text((json.dumps(self.record) + '\n')*2)
        with self.assertRaisesRegex(ValueError, 'Repeated review'):
            mr.load_reviews(path)


if __name__ == '__main__':
    unittest.main()
