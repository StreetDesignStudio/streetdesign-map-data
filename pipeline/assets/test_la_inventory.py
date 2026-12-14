"""Offline LA inventory regression tests.

Run from the data repository root. Supply a directory with all 19 locked
inputs to also run the DPW/TIGER checks and rebuild all three scopes.

    python3 -B pipeline/assets/test_la_inventory.py
    SDS_LA_INPUTS=../inputs python3 -B pipeline/assets/test_la_inventory.py
"""
from collections import Counter, defaultdict
import gzip
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mapbox_vector_tile as mvt
import numpy as np
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write
import shapely as sh

if __package__:
    from . import la_inventory as inv
else:
    import la_inventory as inv


LOCK = Path(__file__).with_name('la-source-lock.json')
LA, SIMI, UNINC = 'Los Angeles', 'Simi Valley', 'Unincorporated'
DPW_NEIGHBORS = {
    'Alhambra', 'Beverly Hills', 'Burbank', 'Calabasas', 'Carson', 'Commerce',
    'Culver City', 'El Segundo', 'Gardena', 'Glendale', 'Hawthorne', 'Hidden Hills',
    'Huntington Park', 'Inglewood', 'Lomita', 'Long Beach', 'Lynwood', 'Monterey Park',
    'Pasadena', 'Rancho Palos Verdes', 'San Fernando', 'Santa Monica', 'South Gate',
    'South Pasadena', 'Torrance', 'Vernon', 'West Hollywood',
}


class GeographyTests(unittest.TestCase):
    def test_ambiguous_points_have_no_owner_in_either_iteration_order(self):
        places = {LA: sh.box(0, 0, 10, 10).difference(sh.box(2, 2, 4, 4)),
                  'Adjacent': sh.box(10, 0, 20, 10), 'Overlap': sh.box(6, 6, 9, 9)}
        x = np.array([1, 15, 10, 7, 6, 0, 3, 4, 30])
        y = np.array([1,  8,  8, 7, 7, 5, 3, 3,  8])
        for order in (places, dict(reversed(list(places.items())))):
            owners = inv.locate(order, x, y)
            self.assertEqual([list(order)[i] if i >= 0 else i for i in owners],
                             [LA, 'Adjacent', -2, -2, -2, -2, -1, -2, -1])

    def test_shared_land_segment_required(self):
        places = {LA: sh.box(0, 0, 100, 100), 'Adjacent': sh.box(100, 0, 200, 100),
                  'Corner': sh.box(100, 100, 200, 200), UNINC: sh.box(-100, 0, 0, 100),
                  'Offshore': sh.box(0, -100, 100, 0)}

        def line(i, a, b, kind='land city'):
            return {'properties': {'OBJECTID': i, 'BDRY_TYPE': kind},
                    'geometry': {'type': 'LineString', 'coordinates': [a, b]}}

        shared = line(1, (100, 100), (100, 0))
        lines = [shared, shared, line(2, (100, 100), (200, 100)),
                 line(3, (0, 0), (0, 100)), line(4, (0, 0), (100, 0), 'coast'),
                 line(5, (100, 50), (100, 150))]
        self.assertEqual(inv.borders(places, lines), {'Adjacent': [1]})

    def test_reject_wrong_crs_truncation_and_missing_roster(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = {'crs': {'properties': {'name': 'EPSG:2229'}}, 'features': []}
            for bad in ({'exceededTransferLimit': True}, {'crs': {'properties': {'name': 'EPSG:4326'}}}):
                for index in (0, 1):
                    for i in (0, 1):
                        inv.dump(root / f'geom{i}.geojson', base | bad if i == index else base)
                    with self.assertRaisesRegex(ValueError, 'DPW truncated or unexpected CRS'):
                        inv.geography(root)
            for i in (0, 1):
                inv.dump(root / f'geom{i}.geojson', base)
            with self.assertRaisesRegex(ValueError, 'roster'):
                inv.geography(root)


class SourceTests(unittest.TestCase):
    def test_source_lock_and_same_length_drift(self):
        lock = json.loads(LOCK.read_text())
        self.assertEqual({name: entry['url'] for name, entry in lock.items()}, inv.URLS)
        with tempfile.TemporaryDirectory() as directory, patch.object(inv, 'URLS', {'source': 'fixture'}):
            root = Path(directory)
            source = root / 'source'
            with self.assertRaisesRegex(ValueError, 'Missing or empty'):
                inv.inputs(root)
            source.write_bytes(b'first')
            inv.dump(root / 'lock', inv.inputs(root))
            source.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'Source drift'):
                inv.build(root, root / 'out', lock=root / 'lock')
            self.assertFalse((root / 'out').exists())

    def test_classification_keeps_review_and_signal_sites_separate(self):
        for kind in ('mutcd_sign', 'signpost'):
            sign = {'asset_type': kind, 'label': 'R1-1'}
            self.assertEqual(inv.classify(sign), 'sign_labeled')
            for field in ([{'v': v} for v in ('gsv_meta_only', 'gsv_unconfirmed', 'gsv_veh_occ')] +
                          [{'label': v} for v in (None, '', 'SIGN', 'GUIDE', 'D-SIGN', 'SIGN-OBS', 'SP')] +
                          [{'src': 'mly_3d_sign_back'}]):
                self.assertEqual(inv.classify(sign | field), 'sign_review')
        self.assertEqual(inv.classify({'asset_type': 'traffic_signal_head'}), 'traffic_signal_head')
        self.assertEqual(inv.classify({'asset': 'Signalized intersection'}), 'signal_site')
        self.assertEqual(inv.classify({'asset_type': 'fire_hydrant', 'v': 'gsv_unconfirmed'}),
                         'fire_hydrant_review')

    def test_regional_eligibility_and_source_count(self):
        sign = {'status': 'ACTIVE', 'sgn_status': 'OPERATING', 'sgn_code': 'R1-1'}
        examples = {
            'signs': (sign, sign | {'sgn_code': 'SIGN'}),
            'street_lights': ({'status': 'ACTIVE'}, {'status': 'INACTIVE'}),
            'intersection_control': ({'status': 'Existing'}, {'gisstatus': 'Future'}),
            'parking_meters': ({'status': 'Active'}, {'status': 'Bagged'}),
            'bus_shelters': ({'existing_amenities': 'Ad Shelter'}, {'add_shelter_status': 'Planned'}),
            'transit_stops': ({'status_code': 'Active'}, {'status_code': 'Inactive'}),
            'street_trees': ({'status_text': 'Active'}, {'status_text': 'Removed'}),
        }
        self.assertEqual(set(examples), set(inv.REGIONAL))
        for key, (accepted, held) in examples.items():
            self.assertTrue(inv.agency_eligible(key, accepted), key)
            self.assertFalse(inv.agency_eligible(key, held), key)
        self.assertFalse(inv.agency_eligible('signs', sign | {'sgn_status': 'REMOVED'}))
        with self.assertRaisesRegex(ValueError, 'Unregistered'):
            inv.agency_eligible('unregistered', {})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with gzip.open(root / 'socal_signs.geojsonl.gz', 'wt') as stream:
                for p in examples['signs']:
                    stream.write(json.dumps({'properties': p, 'geometry': {
                        'type': 'Point', 'coordinates': [-118.25, 34.05]}}) + '\n')
                stream.write('{"geometry":null}\n')
            inv.dump(root / 'socal_signs.json', {'count': 3})
            stats = Counter()
            rows = list(inv.agency_points(root, 'signs', stats))
            self.assertEqual([r[2] for r in rows], ['socal_signs', 'socal_signs_review'])
            self.assertEqual(stats, {'source_records': 3, 'nonpoint_parts': 1, 'eligible': 1, 'review': 1})
            inv.dump(root / 'socal_signs.json', {'count': 4})
            with self.assertRaisesRegex(ValueError, 'Source count mismatch'):
                list(inv.agency_points(root, 'signs', Counter()))

    def test_archive_max_zoom_and_half_open_edges(self):
        # Include a lower zoom copy, buffered points on three edges and a line.
        parts = [('Point', [0, 0]), ('MultiPoint', [[1, 1], [4095, 4095], [4096, 7], [0, 4096], [-1, 1]]),
                 ('LineString', [[0, 0], [1, 1]])]
        features = [{'properties': {'asset_type': 'bus_stop'}, 'geometry': {'type': kind, 'coordinates': xy}}
                    for kind, xy in parts]
        tile = mvt.encode({'name': 'test', 'features': features}, default_options={'y_coord_down': True})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'test.pmtiles'
            with write(path) as writer:
                for zoom in (1, 2):
                    writer.write_tile(zxy_to_tileid(zoom, 0, 0), gzip.compress(tile))
                writer.finalize({'tile_type': TileType.MVT, 'tile_compression': Compression.GZIP}, {})
            stats = Counter()
            rows = list(inv.tile_points(path, stats))
            self.assertEqual(stats, {'max_zoom': 2, 'nonpoint_parts': 1, 'decoded_points': 6,
                                     'tile_buffer_copies': 3})
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0][0], -180)
            self.assertAlmostEqual(rows[0][1], 85.05112878)

    def test_tally_across_batches_and_conservation(self):
        x, y = inv.TO_LOCAL(-118.25, 34.05)
        places = {LA: sh.box(x - 10, y - 10, x + 10, y + 10)}
        rows = [(-118.25, 34.05, 'sign_labeled')] * 50000
        rows += [(-118.25, 34.05, 'sign_review'), (-118.2, 34.05, 'sign_review')]
        totals, stats = defaultdict(Counter), Counter(source_records=50003, nonpoint_parts=1)
        inv.tally(iter(rows), places, totals, stats)
        self.assertEqual(totals[LA], {'sign_labeled': 50000, 'sign_review': 1})
        self.assertEqual((stats['counted'], stats['outside_land']), (50001, 1))
        with self.assertRaisesRegex(ValueError, 'Point conservation'):
            inv.tally([], places, defaultdict(Counter), Counter(decoded_points=3, tile_buffer_copies=2))
        with self.assertRaisesRegex(ValueError, 'Invalid coordinates'):
            inv.tally([(np.nan, 34., 'test')] * 2, places, defaultdict(Counter), Counter(source_records=2))


@unittest.skipUnless(os.environ.get('SDS_LA_INPUTS'), 'Set SDS_LA_INPUTS to the locked source directory')
class LockedInventoryTests(unittest.TestCase):
    def test_rebuild_from_dpw_tiger_and_both_point_source_families(self):
        inputs = Path(os.environ['SDS_LA_INPUTS'])
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            inv.build(inputs, out, lock=LOCK)
            self.assertEqual(json.loads((out / 'source-lock.json').read_text()), json.loads(LOCK.read_text()))
            report = json.loads((out / 'inventory.json').read_text())
            outlines = json.loads((out / 'focus.geojson').read_text())['features']
        self.assertEqual([f['properties']['reach'] for f in outlines], ['city', 'neighbors', 'county'])
        self.assertEqual(set(report['dpwLines']), DPW_NEIGHBORS)
        self.assertEqual(report['dpwLines']['Burbank'], [61893])
        areas, scopes = report['areas'], report['scopes']
        self.assertEqual(len(areas), 90)
        self.assertEqual(scopes['city']['ids'], ['0644000'])
        self.assertEqual(areas['0644000']['name'], LA)
        self.assertEqual(areas['0672016']['name'], SIMI)
        self.assertEqual(areas['0672016']['county'], '111')
        self.assertEqual({areas[i]['name'] for i in scopes['neighbors']['ids']}, DPW_NEIGHBORS | {LA, SIMI})
        self.assertEqual(set(scopes['county']['ids']), set(areas) - {'0672016'})
        self.assertIn('0645246', scopes['county']['ids'])  # Malibu touches LA only offshore in TIGER.
        self.assertEqual(areas['06037-unincorporated']['name'], UNINC)
        for scope in scopes.values():
            self.assertEqual(scope['ids'][0], '0644000')
            self.assertEqual(len(set(scope['ids'])), len(scope['ids']))
            counts = Counter()
            for geoid in scope['ids']:
                counts.update(areas[geoid]['counts'])
            self.assertEqual(scope['counts'], dict(counts))
        self.assertEqual(sum(sum(a['counts'].values()) for a in areas.values()),
                         sum(stat['counted'] for stat in report['checks'].values()))
        city = scopes['city']['counts']
        self.assertEqual(sum(n for k, n in city.items() if not k.startswith('socal_')), 1_013_992)
        self.assertEqual((city['sign_labeled'], city['sign_review']), (103937, 154166))
        self.assertEqual((city['socal_signs'], city['socal_signs_review']), (220, 826))
        self.assertEqual(areas['0608954']['counts']['sign_review'], 19)
        self.assertEqual(scopes['neighbors']['counts']['signal_site'], 351)
        self.assertEqual(scopes['county']['counts']['signal_site'], 359)

    def test_tiger_rejects_missing_dpw_border(self):
        # Remove Burbank's actual shared land segment without editing the supplied inputs.
        inputs = Path(os.environ['SDS_LA_INPUTS'])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('geom1.geojson', 'tl_2025_06_place.zip'):
                (root / name).symlink_to((inputs / name).resolve())
            lines = json.loads((inputs / 'geom0.geojson').read_text())
            lines['features'] = [f for f in lines['features'] if f['properties']['OBJECTID'] != 61893]
            inv.dump(root / 'geom0.geojson', lines)
            with self.assertRaisesRegex(ValueError, 'Changed land adjacency'):
                inv.geography(root)


if __name__ == '__main__':
    unittest.main()
