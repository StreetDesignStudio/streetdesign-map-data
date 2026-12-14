"""Offline, synthetic geometry and evidence. None of these are asset observations."""
from copy import deepcopy
import gzip
import hashlib
import io
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image
import shapely as sh

if __package__:
    from . import placement as p
else:
    import placement as p

WHEN = '2026-12-14'
X, Y = p.TO_FT(-118.25, 34.05)


def xy(x=0, y=0):
    return list(p.TO_LL(X+x, Y+y))


def point(x=0, y=0):
    return {'type': 'Point', 'coordinates': xy(x, y)}


def feature(g=None, **extra):
    props = {'agency': 'Trial agency', 'source_id': '1', 'asset_type': 'utility_pole',
             'source_url': 'https://data.fixture.org/0', 'source_date': '2026-12-01',
             'license': 'CC0', 'city': p.CITY}
    props.update(extra)
    return {'type': 'Feature', 'properties': props, 'geometry': g or point()}


def read(path):
    with gzip.open(path, 'rb') as stream:
        return [p.parse(line) for line in stream]


class PlacementTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'observed.geojsonl'
        self.boundaries = self.root / 'land.geojson'
        self.neighbors = self.root / 'inventory.json'
        self.adjacent = self.root / 'simi.geojson'
        self.ledger = self.root / 'ledger.json'
        self.n = 0
        names = [p.CITY] + [f'Area {i}' for i in range(1, 88)] + [p.UNINC]
        def land(name, i):
            g = sh.box(X+200*i-100, Y-100, X+200*i+100, Y+100)
            return {'type': 'Feature', 'properties': {'CITY_NAME': name, 'FEAT_TYPE': 'Land'},
                    'geometry': p.parse(sh.to_geojson(g))}
        def geo(features):
            return p.encode({'type': 'FeatureCollection',
                             'crs': {'type': 'name', 'properties': {'name': p.NAD}},
                             'features': features})
        self.boundaries.write_bytes(geo([land(name, i) for i, name in enumerate(names)]))
        self.neighbors.write_bytes(p.encode({'dpwLines': {n: [i] for i, n in enumerate(names[1:28])}}))
        self.adjacent.write_bytes(geo([land(p.EXCEPTION, -1)]))

    def evidence(self, payload):
        key = hashlib.sha256(payload).hexdigest()
        (self.root / key).write_bytes(payload)
        return key

    def approval(self, f, g=None, asset_id='asset-1'):
        g = g or f['geometry']
        ev = {'kind': 'survey', 'target': 'asset', 'geometry': g, 'visibility': 'clear',
              'observed_on': '2026-12-02', 'reference': 'survey record 1', 'license': 'CC0',
              'error_ft': 1}
        record = {'type': 'Feature', 'geometry': g, 'id': asset_id,
                  'properties': {k: ev[k] for k in ('observed_on', 'reference', 'error_ft')}}
        ev['sha256'] = self.evidence(p.encode(record))
        return {'decision': 'accept', 'asset_id': asset_id, 'reviewer': 'QA-1',
                'reviewed_on': '2026-12-06', 'valid_through': '2027-01-01',
                'publishable': True, 'publication_basis': 'CC0', 'identity_checked': True,
                'jurisdiction': f['properties']['city'], 'error_ft': 2, 'final_geometry': g,
                'method': 'survey', 'placement': 'independent',
                'rationale': 'Surveyed center', 'evidence': [ev]}

    def paired(self, f):
        r = self.approval(f)
        ev = r['evidence'].pop()
        r['method'] = 'paired_imagery'
        for i, kind in enumerate(('aerial', 'street')):
            buf = io.BytesIO()
            Image.new('RGB', (4, 4), (i*255, 50, 30)).save(buf, 'PNG')
            r['evidence'].append(dict(ev, kind=kind, registration='Control points A and B',
                                      reference=kind+'-edition-A', sha256=self.evidence(buf.getvalue())))
        return r

    def build(self, rows, ledger=None, **opts):
        self.n += 1
        self.out = self.root / str(self.n)
        self.source.write_bytes(b''.join((r if isinstance(r, bytes) else p.encode(r)) + b'\n'
                                         for r in rows))
        if ledger is not None:
            self.ledger.write_bytes(p.encode(ledger))
            opts['reviews'] = self.ledger
        opts.setdefault('max_error_ft', 2)
        return p.run(self.source, self.out, boundaries=self.boundaries, as_of=WHEN, **opts,
                     evidence_root=self.root, neighbors=self.neighbors, adjacent_land=self.adjacent)

    def held(self, f, r, reason, **opts):
        m = self.build([f], {p.digest(f): r}, **opts)
        self.assertFalse(m['release_ready'])
        self.assertIn(reason, m['reasons'])
        self.assertEqual(read(self.out / 'verified.geojsonl.gz'), [])

    def test_observations_unchanged_reproducible_and_public_fields_limited(self):
        f = feature(maintainer='Other City', address='fictional address', camera_id='private')
        r = self.approval(f, dict(point(x=5), private='do not publish'))
        a = self.build([f], {p.digest(f): r})
        self.assertTrue(a['release_ready'])
        self.assertEqual(a, self.build([f], {p.digest(f): r}))
        out = read(self.out / 'verified.geojsonl.gz')[0]
        self.assertEqual(out['geometry'], point(x=5))
        result = out['properties']
        self.assertEqual(result['jurisdiction'], p.CITY)
        self.assertEqual(result['maintainer'], 'Other City')
        self.assertAlmostEqual(result['position_shift_ft'], 5, places=3)
        self.assertFalse({'address', 'camera_id', 'reviewer', 'evidence'} & result.keys())
        self.assertEqual(read(self.out / 'history.jsonl.gz')[0]['source'], f)
        with self.assertRaisesRegex(ValueError, 'output_exists'):
            p.run(self.source, self.out, boundaries=self.boundaries, as_of=WHEN)

    def test_jurisdiction_conflicts_and_crossing_full_line(self):
        m = self.build([feature(point(200)), feature(city='Area 1'),
                        feature({'type': 'LineString', 'coordinates': [xy(), xy(200)]},
                                asset_type='curb')])
        self.assertEqual(m['counts']['review'], 3)
        self.assertEqual(m['reasons']['claimed_inside'], 1)
        self.assertEqual(m['reasons']['jurisdiction_conflict'], 1)
        self.assertEqual(m['reasons']['boundary_overlap_or_crossing'], 1)
        f = feature()
        self.held(f, self.approval(f, point(99)), 'boundary_overlap_or_crossing')
        self.held(f, self.approval(f, point(200)), 'corrected_jurisdiction')

    def test_lines_polygons_and_state_plane(self):
        ring = [xy(), xy(10), xy(10, 10), xy(0, 10), xy()]
        for kind, coords in [('LineString', ring[:2]), ('MultiLineString', [ring[:2]]),
                             ('Polygon', [ring]), ('MultiPolygon', [[ring]]),
                             ('MultiPoint', ring[:2])]:
            f = feature({'type': kind, 'coordinates': coords}, asset_type='base_geometry')
            self.assertTrue(self.build([f], {p.digest(f): self.approval(f)})['release_ready'])
        f = feature({'type': 'Point', 'coordinates': [X, Y]}, crs=p.NAD, units='us_survey_feet')
        self.assertTrue(self.build([f], {p.digest(f): self.approval(f, point())})['release_ready'])

    def test_invalid_coordinates_crs_units_duplicate_keys_and_nonfinite(self):
        rows = [feature({'type': 'Point', 'coordinates': [34, -118]}),
                feature({'type': 'Polygon', 'coordinates': [[xy(), xy(10), xy(0, 10)]]}),
                feature({'type': 'Point', 'coordinates': [X, Y]}),
                feature(crs='EPSG:3857'), feature(units='meters'),
                feature({'type': 'Point', 'coordinates': xy()+[7]}),
                b'{"x":1,"x":2}', b'{"x":NaN}', b'<error/>', b'{}']
        m = self.build(rows)
        self.assertEqual(m['counts']['review'], len(rows))
        self.assertTrue({'invalid_coordinate', 'invalid_feature', 'lon_lat', 'open_ring',
                         'wrong_units', 'crs'} <= m['reasons'].keys())

    def test_no_inherited_verification_or_geocoding(self):
        rows = [feature(verification='field_verified', evidence=['bad'], v='gsv_meta_only'),
                feature(geometry_role='camera_pose'), feature(location_method='address-geocoded'),
                feature(source_url='https://example.org/1'), feature(source_url='https://[invalid'),
                feature(source_url='123 Fake St'), feature(merged_records=2), feature(conflict=True),
                feature(asset='Signalized intersection', asset_type='traffic_signal_pole')]
        m = self.build(rows)
        self.assertEqual(m['reasons']['unreviewed'], len(rows))
        self.assertEqual(m['reasons']['non_asset_position'], 2)
        self.assertEqual(m['reasons']['missing_source_identity'], 3)
        self.assertEqual(m['reasons']['unresolved_identity'], 2)
        self.assertEqual(m['reasons']['site_not_equipment'], 1)
        self.assertEqual(m['counts']['verified'], 0)

    def test_panel_lifecycle_and_service_connections(self):
        f = feature(asset_type='mutcd_sign', status='ACTIVE', sgn_status='OPERATING', sgn_code='R1-1')
        self.assertTrue(self.build([f], {p.digest(f): self.approval(f)})['release_ready'])
        for changes, reason in [({'sgn_code': 'SIGN'}, 'unread_panel'),
                                ({'sgn_status': 'NOT OPERATING'}, 'lifecycle_conflict'),
                                ({'sgn_status': 'INACTIVE'}, 'retired_or_inactive'),
                                ({'status': 'PROPOSED'}, 'future_or_proposed'),
                                ({'gisstatus': 'Future'}, 'future_or_proposed'),
                                ({'status': 'PENDING'}, 'future_or_proposed'),
                                ({'asset_type': 'hydrant_service_connection'}, 'service_connection'),
                                ({'source_name': 'Water Service Lines'}, 'service_connection')]:
            with self.subTest(changes):
                g = deepcopy(f)
                g['properties'].update(changes)
                self.held(g, self.approval(g), reason)

    def test_expiry_rights_and_uncertainty(self):
        f = feature()
        for changes, reason in [({'decision': 'defer'}, 'not_approved'),
                                ({'reviewed_on': '2026-12-15'}, 'stale_or_future_review'),
                                ({'valid_through': '2026-12-10'}, 'stale_or_future_review'),
                                ({'error_ft': 3}, 'position_budget'),
                                ({'error_ft': True}, 'position_budget'),
                                ({'publishable': False}, 'no_publication_rights'),
                                ({'evidence': []}, 'survey_required')]:
            self.held(f, dict(self.approval(f), **changes), reason)
        self.held(f, self.approval(f), 'position_budget', max_error_ft=None)
        r = self.approval(f)
        r['evidence'][0]['geometry'] = point(4)
        self.held(f, r, 'survey_mismatch')

    def test_imagery_requires_independent_clear_registered_views(self):
        f = feature(asset_type='crosswalk')
        self.held(f, self.approval(f), 'paint_views_required')
        r = self.paired(f)
        self.assertTrue(self.build([f], {p.digest(f): r})['release_ready'])
        self.held(f, dict(r, evidence=r['evidence'][:1]), 'two_views_required')
        for patch, reason in [
            ({'sha256': r['evidence'][0]['sha256']}, 'reused_observation'),
            ({'sha256': self.evidence(b'not an image')}, 'invalid_image'),
            ({'target': 'camera'}, 'unusable_observation'),
            ({'visibility': 'occluded'}, 'unusable_observation'),
            ({'sensor_geometry': point()}, 'sensor_position'),
            ({'geometry': point(10)}, 'conflicting_positions'),
            ({'registration': ''}, 'missing_image_registration'),
            ({'observed_on': '2027-02-02'}, 'observation_metadata')]:
            row = deepcopy(r)
            row['evidence'][1].update(patch)
            self.held(f, row, reason)
        (self.root / r['evidence'][0]['sha256']).write_bytes(b'modified')
        self.held(f, r, 'missing_or_changed_evidence')

    def test_directed_curb_reference_and_uncertainty(self):
        f = feature(snapped=True)
        r = self.approval(f)
        self.held(f, r, 'curb_reference')
        line = {'type': 'LineString', 'coordinates': [xy(-10, -5), xy(10, -5)]}
        sha = self.evidence(p.encode({'type': 'Feature', 'id': 'A', 'geometry': line}))
        r['placement'] = 'curbside'
        r['curb'] = {'id': 'A', 'edition_sha256': sha, 'segment': line, 'side': 'left', 'offset_ft': 5}
        self.assertTrue(self.build([f], {p.digest(f): r})['release_ready'])
        for patch, reason in [({'side': 'right'}, 'wrong_curb_side'), ({'id': 'B'}, 'curb_mismatch'),
                              ({'offset_ft': 10}, 'curb_offset')]:
            self.held(f, dict(r, curb=dict(r['curb'], **patch)), reason)
        r['curb']['segment']['coordinates'] = [xy(-10, -1), xy(10, -1)]
        self.held(f, r, 'ambiguous_curb_side')

    def test_duplicate_ids_and_review_replay(self):
        a, b = feature(), feature(point(2))
        approval = self.approval(a)
        for rows in ([a, a], [b, a], [a, b]):
            result = self.build(rows, {p.digest(a): approval})
            self.assertFalse(result['release_ready'])
            self.assertEqual(result['counts']['verified'], 0)
            self.assertIn('duplicate_identity', result['reasons'])
        self.assertIn('unmatched_reviews', self.build([b], {p.digest(a): approval})['reasons'])
        c = feature(source_id='2')
        m = self.build([a, c], {p.digest(a): approval, p.digest(c): self.approval(c)})
        self.assertEqual(m['reasons']['duplicate_identity'], 2)

    def test_superseded_requires_newer_same_identity_and_verified_successor(self):
        a, b = feature(source_date='2026-11-29'), feature(point(2))
        def records(old, new):
            return {p.digest(old): {'decision': 'superseded', 'asset_id': 'asset-1', 'reviewer': 'QA-1',
                                    'replaced_by': p.digest(new), 'reviewed_on': '2026-12-07'},
                    p.digest(new): self.approval(new)}
        m = self.build([a, b], records(a, b))
        self.assertTrue(m['release_ready'])
        self.assertEqual(m['counts']['superseded'], 1)
        self.assertEqual(len(read(self.out / 'history.jsonl.gz')), 2)
        for old in (feature(source_id='other', source_date='2026-11-28'), feature()):
            self.assertIn('invalid_replacement', self.build([old, b], records(old, b))['reasons'])
        stale = records(a, b)
        stale[p.digest(b)]['valid_through'] = '2026-12-08'
        self.assertIn('missing_replacements', self.build([a, b], stale)['reasons'])

    def test_geographic_order_and_county_excludes_simi(self):
        rows = [feature(), feature(point(200), city='Area 1', source_id='2'),
                feature(point(-200), city=p.EXCEPTION, source_id='3'),
                feature(point(200*88), city=p.UNINC, source_id='4')]
        reviews = {p.digest(f): self.approval(f, asset_id=f'site-{i}') for i, f in enumerate(rows)}
        self.assertFalse(self.build(rows, reviews, scope='neighbors')['release_ready'])
        self.assertEqual(self.build(rows, reviews)['counts']['verified'], 1)
        city = self.out / 'manifest.json'
        self.assertFalse(self.build(rows, reviews, scope='county', prior=city)['release_ready'])
        self.assertEqual(self.build(rows, reviews, scope='neighbors', prior=city)['counts']['verified'], 3)
        neighbors = self.out / 'manifest.json'
        self.assertTrue(self.build(rows, reviews, scope='county', prior=neighbors)['release_ready'])
        towns = {f['properties']['jurisdiction'] for f in read(self.out / 'verified.geojsonl.gz')}
        self.assertEqual(towns, {p.CITY, p.UNINC, 'Area 1'})
        altered = deepcopy(reviews)
        altered[p.digest(rows[0])]['reviewer'] = 'QA-2'
        self.assertIn('prior_scope_required',
                      self.build(rows, altered, scope='neighbors', prior=city)['reasons'])
        (city.parent / 'verified.geojsonl.gz').write_bytes(b'edited')
        self.assertFalse(self.build(rows, reviews, scope='neighbors', prior=city)['release_ready'])

    def test_county_claims_outside_and_inconsistent_county(self):
        rows = [feature(point(-500), city='Unincorporated Los Angeles County'),
                feature(point(-500), city=None, county='Los Angeles County'),
                feature(county='Orange')]
        m = self.build(rows, scope='county')
        self.assertEqual(m['reasons']['claimed_inside'], 2)
        self.assertEqual(m['reasons']['jurisdiction_conflict'], 1)
        self.assertEqual(m['counts']['review'], 3)

    def test_strict_cli_quarantine_and_invalid_boundary(self):
        with gzip.open(self.root / 'in.gz', 'wb') as raw:
            raw.write(p.encode(feature()) + b'\n')
        result = subprocess.run([sys.executable, p.__file__, str(self.root / 'in.gz'),
                                 str(self.root / 'run'), '--boundaries', str(self.boundaries),
                                 '--as-of', WHEN, '--release'], capture_output=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(p.parse(result.stdout)['release_ready'])
        self.boundaries.write_bytes(p.encode({'exceededTransferLimit': True,
                                              'crs': {'properties': {'name': p.NAD}}}))
        with self.assertRaisesRegex(ValueError, 'truncated_boundaries'):
            self.build([feature()])


if __name__ == '__main__':
    unittest.main()
