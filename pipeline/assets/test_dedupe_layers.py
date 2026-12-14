"""Offline regression checks for public asset observation handling.

To also replay the pinned pre-merge sources from a checkout with the
gh-pages objects, run from the repository root:
    SDS_VERIFY_SNAPSHOT=1 python3 -B pipeline/assets/test_dedupe_layers.py
"""
from collections import Counter
import copy
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import build_layers as build
    from . import dedupe_layers as dedup
else:
    import build_layers as build
    import dedupe_layers as dedup


SIGNS = 'socal_signs'
CONTROL = 'socal_intersection_control'
# Synthetic fixtures. Offsets are deliberately well away from the cutoffs.
def point(offset_ft=0):
    return {'type': 'Point', 'coordinates': [-118.25, 34.05 + offset_ft * 0.3048 / 110920]}


def feature(offset=0, **fields):
    p = {'agency': 'fixture', 'source_id': '1', 'source_url': 'https://example.org/0',
         'source_name': 'Inventory', 'city': 'Los Angeles', 'county': 'Los Angeles',
         'source_date': '2026-12-01', 'source_type': 'agency', 'year': 2026}
    p.update(fields)
    return {'type': 'Feature', 'properties': p, 'geometry': point(offset)}


def sign(offset=0, **fields):
    return feature(offset, **dict({'sgn_code': 'R30', 'sgn_dir': 'N'}, **fields))


class ObservationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def read(self, layer):
        return [json.loads(row) for row in (self.root / (layer + '.geojsonl')).read_text().splitlines()]

    def audit(self, info):
        path = self.root / info['file']
        self.assertEqual(info['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
        with gzip.open(path, 'rt') as lines:
            entries = [json.loads(item) for item in lines]
        self.assertEqual(info['count'], len(entries))
        return entries

    def process(self, rows, layer=SIGNS):
        (self.root / (layer + '.geojsonl')).write_text(''.join(json.dumps(r) + '\n' for r in rows))
        (self.root / (layer + '.json')).write_text(json.dumps({
            'id': layer, 'count': len(rows), 'by_city': {}, 'by_agency': {}, 'by_year': {},
            'geometry': {}, 'by_control': {}, 'sources': [{'agency': 'fixture', 'kept': len(rows)}]}))
        summary = dedup.run(self.root, layer)
        result = self.read(layer)
        self.assertEqual(summary['count'], len(result))
        self.assertEqual(summary['duplicates']['merged_away'], len(rows) - len(result))
        return result, summary

    def test_direct_pairs_no_chain_collapse(self):
        for offsets in ([0, 2, 4], [4, 0, 2]):
            rows = [sign(x) for x in offsets]
            result, summary = self.process(rows)
            self.assertEqual([f['geometry'] for f in result], [f['geometry'] for f in rows])
            for f, offset in zip(result, offsets):
                self.assertEqual(f['properties']['colocated'], 2 if offset == 2 else 1)
            pairs = self.audit(summary['duplicates']['nearby_pairs'])
            self.assertEqual(len(pairs), 2)
            for item in pairs:
                self.assertAlmostEqual(item['distance_ft'], 2, places=2)

    def test_identity_conflicts_survive(self):
        rows = [sign(), sign(source_id='2'), sign(assetnum='second'), sign(sgn_dir='S'),
                sign(sgn_code='R31'), sign(hours='Friday afternoon'), sign(hours='Thursday morning'),
                sign(source_date='2026-12-02'), sign(source_url='https://example.org/1'),
                sign(source_type='fill'), sign(facing=45), sign(city='Burbank')]
        result, summary = self.process(rows)
        self.assertEqual(len(rows), len(result))
        self.assertEqual([r['properties']['facing'] for r in result][3], 180)
        self.assertEqual(result[-2]['properties']['facing'], 45)
        self.assertEqual(summary['duplicates']['of_those_within_0.5ft'], len(rows))

    def test_blank_unknown_and_uncoded_are_never_identity(self):
        rows = []
        for field, value in [('source_id', None), ('source_id', 'None'), ('source_url', ''),
                             ('agency', 'unknown'), ('sgn_dir', ''), ('sgn_dir', '?'),
                             ('sgn_code', None), ('sgn_code', 'UNREAD'), ('sgn_code', '<null>')]:
            rows += [sign(**{field: value})] * 2
        result, _ = self.process(rows)
        self.assertEqual(len(result), len(rows))
        self.assertNotIn('facing', result[8]['properties'])

    def test_same_location_separate_heads_and_post_users(self):
        for layer, attr in [('socal_street_lights', 'head'), ('socal_parking_meters', 'space'),
                            ('socal_bus_shelters', 'shelter_id'), ('socal_transit_stops', 'operator'),
                            ('socal_street_trees', 'tree_id'), (CONTROL, 'arm')]:
            with self.subTest(layer=layer):
                rows = [feature(**{attr: name}, control='Signal') for name in ('A', 'B')]
                rows.append(feature(source_id='2', control='Signal'))
                result, _ = self.process(rows, layer)
                self.assertEqual(len(result), 3)
                self.assertTrue(all(r['properties']['colocated'] == 2 for r in result))

    def test_replay_is_reversible_and_rerun_is_idempotent(self):
        a = sign(sgn_dir='SE', license='fixture', schedule='M-F', source_id='0')
        rows = [a, sign(0.4, source_id='2'), copy.deepcopy(a), copy.deepcopy(a)]
        result, summary = self.process(rows)
        self.assertEqual(summary['count'], 2)
        self.assertEqual(summary['by_agency'], {'fixture': 2})
        self.assertEqual(summary['by_year'], {'2026': 2})
        self.assertEqual(summary['geometry'], {'Point': 2})
        self.assertEqual(summary['sources'][0]['kept'], 4)
        self.assertEqual(result[0]['properties']['facing'], 135)
        self.assertEqual(result[0]['properties']['merged_records'], 3)
        record, = self.audit(summary['duplicates']['replays'])
        self.assertEqual(record['input_rows'], [1, 3, 4])
        original = result[record['output_row'] - 1]
        for field in record['added_fields']:
            del original['properties'][field]
        self.assertEqual(hashlib.sha256(dedup.encode(original)).hexdigest(), record['observation_sha256'])
        for row in record['input_rows']:
            self.assertEqual(rows[row-1], original)
        self.assertEqual(dedup.run(self.root, SIGNS), summary)
        again, replayed = self.process(rows)
        self.assertEqual(summary, replayed)
        (self.root / summary['duplicates']['replays']['file']).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'review file changed'):
            dedup.run(self.root, SIGNS)

    def test_nonpoint_and_empty(self):
        line = feature()
        line['geometry'] = {'type': 'LineString', 'coordinates': [point()['coordinates'], point(3)['coordinates']]}
        result, _ = self.process([line, line], 'socal_street_lights')
        self.assertEqual(result, [line, line])
        self.assertEqual(self.process([])[1]['count'], 0)
        with self.assertRaises(ValueError):
            dedup.xyz(34.05, -118.25)

    def test_control_source_overlap_and_open_roundabouts(self):
        layer = {'id': CONTROL, 'title': 'Controls', 'sources': [
            {'agency': 'fixture', 'url': 'https://example.org/0', 'set': {'control': 'Signal'}},
            {'agency': 'fixture', 'url': 'https://example.org/1', 'set': {'control': 'Signal'}},
            {'agency': 'fixture', 'url': 'https://example.org/2', 'set': {'control': 'Stop'}},
            {'type': 'osm_control_fill'}]}
        outside = point(300)
        records = {
            '0': [(1, {}, point()), (2, {}, outside)],
            '1': [(3, {'private_photo': 'do-not-publish', 'crew_name': 'private'}, point(100)),
                  # No chaining through the held point at 100 ft or out-of-region point at 300 ft.
                  (4, {}, point(200))],
            '2': [(5, {}, point(20))],
        }
        def fetch(url, *args):
            features = records[url[-1]]
            return {}, features, '2026-11-03', len(features)

        class Places:
            def locate(self, x, y):
                return ('', '') if y == outside['coordinates'][1] else ('Los Angeles', 'Los Angeles')

        osm = [('node/6', {'control': 'Pedestrian signal', 'direction': 'forward'}, point(2)),
               ('node/7', {'control': 'Yield'}, point(21)),
               ('node/8', {'control': 'Stop'}, point(500)),
               ('way/9', {'control': 'Roundabout', 'closed_way': False}, point(900)),
               ('way/10', {'control': 'Roundabout', 'closed_way': True}, point(950)),
               ('way/11', {'control': 'Roundabout', 'closed_way': True}, point(975))]
        with patch.dict(os.environ, OSM_PBF=__file__), patch.object(build, 'arcgis_fetch', fetch), \
                patch.object(build, 'jget', return_value={'name': 'Control'}), \
                patch.object(build, 'osm_control', return_value=osm):
            summary = build.build(layer, self.root, Places(), self.root)
        self.assertEqual(summary['outside_region'], 1)
        review = self.audit(summary['control_review'])
        self.assertEqual([r['observation']['properties']['source_id'] for r in review],
                         ['3', 'node/6', 'node/7', 'way/9', 'way/11'])
        self.assertNotIn('do-not-publish', json.dumps(review))
        self.assertNotIn('crew_name', json.dumps(review))
        self.assertEqual(review[0]['candidates'][0]['source_id'], '1')
        self.assertAlmostEqual(review[0]['candidates'][0]['distance_m'], 30.48, places=1)
        self.assertEqual(review[2]['candidates'][0]['control'], 'Stop')
        self.assertEqual(review[2]['observation']['properties']['control'], 'Yield')
        self.assertEqual(review[3]['reason'], 'open_roundabout_way')
        self.assertEqual(review[4]['candidates'][0]['source_id'], 'way/10')
        after = dedup.run(self.root, CONTROL)
        self.assertEqual(after['control_review'], summary['control_review'])
        self.assertEqual([r['properties']['source_id'] for r in self.read(CONTROL)],
                         ['1', '4', '5', 'node/8', 'way/10'])
        self.assertEqual(after['count'] + len(review) + after['outside_region'], 11)
        self.assertEqual(len(list(self.root.glob('*.geojsonl'))), 1)
        (self.root / after['control_review']['file']).write_bytes(b'truncated')
        with self.assertRaisesRegex(ValueError, 'control review file changed'):
            dedup.run(self.root, CONTROL)


if os.environ.get('SDS_VERIFY_SNAPSHOT') == '1':
    class SnapshotTests(unittest.TestCase):
        def test_source_replay(self):
            # Source city labels are useful for comparing successive editions.
            # A polygon-based geographic tally is a separate measurement.
            base = '152d7d9b48a1587f18ccceaa65608c1c173f821a:data/downloads/socal-assets-2026-12-'
            cases = [('07-b', CONTROL, 210765, 62178), ('08-attributes', SIGNS, 159841, 1372),
                     ('08-folded', 'socal_parking_meters', 41642, 35035),
                     ('08-attributes', 'socal_street_lights', 132297, 287)]
            for edition, layer, expected, city_rows in cases:
                with self.subTest(layer=layer), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    source = base + edition + '/' + layer
                    metadata = subprocess.check_output(['git', 'show', source + '.json'])
                    (root / (layer + '.json')).write_bytes(metadata)
                    data = subprocess.check_output(['git', 'show', source + '.geojsonl.gz'])
                    path = root / (layer + '.geojsonl')
                    path.write_bytes(gzip.decompress(data))
                    summary = dedup.run(root, layer)
                    self.assertEqual(summary['count'], expected)
                    self.assertEqual(summary['duplicates']['records_in'], json.loads(metadata)['count'])
                    # Every (publisher, original ID, geometry) survives with
                    # its original multiplicity, including exact copies.
                    def key(f):
                        p = f['properties']
                        return p['source_url'], p['source_id'], dedup.encode(f['geometry'])
                    with gzip.open(io.BytesIO(data)) as rows:
                        remaining = Counter(key(json.loads(r)) for r in rows)
                    city = 0
                    with path.open() as rows:
                        for row in rows:
                            f = json.loads(row)
                            remaining[key(f)] -= f['properties'].get('merged_records', 1)
                            city += f['properties'].get('city') == 'Los Angeles'
                    self.assertFalse(any(remaining.values()))
                    self.assertEqual(city, city_rows)


if __name__ == '__main__':
    unittest.main()
