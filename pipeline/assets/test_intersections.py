"""Synthetic, offline decision tests. No test row or pixel represents a real site."""
from copy import deepcopy
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

import intersection_decisions as gate
from placement import encode, parse

DAY = date(2026, 12, 14)
EARLIEST = date(2025, 1, 1)


def fixture():
    """Two synthetic T junctions with a bent path and one additional open path."""
    pts = {'A': [-118.30, 34.05], 'B': [-118.298, 34.051]}
    nodes = {k: dict(kind='junction', corridor='Pilot', xy=v, issues=[], legs=[])
             for k, v in pts.items()}
    paths = {'ab': dict(route='Pilot', ft=1000, issues=[], ends=['a', 'b'],
                        trace=[[*pts['A'], 0], [-118.299, 34.05, 300], [*pts['B'], 1000]])}
    arms = {}
    for key, xy in pts.items():
        for suffix in ('', '1', '2'):
            leg = key.lower()+suffix
            nodes[key]['legs'].append(leg)
            arms[leg] = dict(node=key, paths=[leg if suffix else 'ab'], version=leg+'-1')
            if suffix:
                dy = .001 if suffix == '1' else -.001
                paths[leg] = dict(route='Pilot' if leg == 'b2' else None, ft=300, issues=[], ends=[leg, None],
                                  trace=[[*xy, 0], [xy[0], xy[1]+dy, 300]])
    return dict(schema=1, source=gate.paint.SNAPSHOT, releaseAuthorized=False,
                nodes=nodes, paths=paths, arms=arms)


class Decisions(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.graph = fixture()
        self.index = self.root/'index.json'
        self.index.write_bytes(encode(self.graph))
        self.pin = sha256(self.index.read_bytes()).hexdigest()
        pin = self.root/'trusted.sha256'
        pin.write_text(self.pin+'  index.json\n')
        ctx = patch.object(gate, 'PIN', pin)
        ctx.start()
        self.addCleanup(ctx.stop)
        self.rows = {}
        for number, (leg, arm) in enumerate(self.graph['arms'].items()):
            node, key = arm['node'], arm['paths'][0]
            path = self.graph['paths'][key]
            ft = 250 if leg == 'b' else 130
            xy, heading = gate.station(path, leg, ft)
            pattern = [('solid_yellow', -6), ('broken_white', 10)]
            if leg == 'b':
                pattern = [('broken_white', -10), ('solid_yellow', 6)]
            target = dict(type='transition', category='transition', id=node, leg=leg, path=key,
                          version=arm['version'], xy=self.graph['nodes'][node]['xy'][:],
                          lanes=3, station_ft=ft, lines=[dict(pattern=k, offset_ft=d, heading_deg=heading)
                                                         for k, d in pattern])
            row = dict(index_sha256=self.pin, target=target, inspector='Field reviewer', reviewer='Checker',
                       decision='resolved', inspected='2026-12-11', reviewed='2026-12-12', uncertain=False,
                       notes='Synthetic check', geometry_checked=True, omissions_checked=True,
                       connections_checked=True, transition_complete=True, assets_checked=True)
            for i, role in enumerate(('overhead', 'street')):
                f = self.root/(role+leg+'.png')
                image = Image.new('L', (10, 10))
                image.putpixel((number, i), 255)
                image.save(f)
                capture = dict(source='owned://'+role+'/'+leg, file=f.name, captured='2026-12-10',
                               sha256=sha256(f.read_bytes()).hexdigest(), licensed_for_inventory=True,
                               license='Synthetic test fixture', start_xy=target['xy'], start_ft=0,
                               end_xy=xy, end_ft=ft)
                row[role] = dict(full_transition_clear=True, registration='Synthetic stations',
                                 details='Fixture', captures=[capture], lanes=3, lines=deepcopy(target['lines']))
            self.rows[leg] = row

    def evaluate(self, prior=None):
        return gate.queue(self.graph, self.rows.values(), as_of=DAY, root=self.root,
                          earliest=EARLIEST, offset=.3, heading=5, prior=prior)

    def held(self, why):
        result = self.evaluate()['paths']['ab']
        self.assertEqual(result['state'], 'held')
        self.assertIn(why, result['holds'])
        self.assertNotIn('start_ft', result)

    def test_valid_mirrored_profiles_on_bend_only_open_inspection(self):
        self.assertEqual(gate.pinned(self.index), self.graph)
        report = self.evaluate()
        self.assertIs(report['releaseAuthorized'], False)
        block = report['paths']['ab']
        self.assertEqual((block['state'], block['start_ft'], block['end_ft']),
                         ('inspect_midblock', 130, 750))
        self.assertEqual(report['paths']['b2']['state'], 'held')
        self.assertNotIn(b'owned://', encode(report))
        self.assertNotIn(b'Checker', encode(report))

    def test_invalid_and_cross_arm_targets(self):
        t = self.rows['a']['target']
        for bad in [dict(id='B'), dict(leg='b'), dict(leg=[]), dict(path='b1'),
                    dict(category='topology'), dict(xy=[0, 0]), dict(xy=[True, False]),
                    dict(version='stale'), dict(type='corridor'), dict(approved=True),
                    dict(station_ft=None), dict(station_ft=1000.01), dict(station_ft=True),
                    dict(station_ft=-.01), dict(station_ft=float('nan')), dict(station_ft=10**500),
                    dict(lanes=2.5), dict(lanes=-1), dict(lanes=True), dict(lines='')]:
            with self.assertRaises(ValueError, msg=str(bad)):
                gate.validate_transition(dict(t, **bad), self.graph)
        for bad in [dict(offset_ft=float('inf')), dict(heading_deg=360), dict(heading_deg=False),
                    dict(offset_ft=-6), dict(pattern='green'), dict(extra='x')]:
            with self.assertRaises(ValueError):
                gate.validate_transition(dict(t, lines=[t['lines'][0], dict(t['lines'][1], **bad)]), self.graph)
        self.graph['arms']['a']['paths'].append('b1')
        with self.assertRaises(ValueError):
            gate.validate_transition(t, self.graph)

    def test_blank_and_candidate_targets(self):
        t = dict(self.rows['a']['target'], lines=[], lanes=None, station_ft=None)
        gate.validate_transition(t, self.graph)
        with self.assertRaises(ValueError):
            gate.validate_transition(dict(t, lanes=1), self.graph)
        self.graph['nodes']['A']['kind'] = 'candidate'
        with self.assertRaises(ValueError):
            gate.validate_transition(t, self.graph)
        t['category'] = 'topology'
        gate.validate_transition(t, self.graph)
        with self.assertRaises(ValueError):
            gate.validate_transition(dict(t, station_ft=1), self.graph)

    def test_conflicts_and_registration_hold_both_ends(self):
        original = deepcopy(self.rows)
        for field, value in [('offset_ft', -7), ('pattern', 'double_yellow')]:
            self.rows = deepcopy(original)
            self.rows['b']['target']['lines'][0][field] = value
            for role in ('overhead', 'street'):
                self.rows['b'][role]['lines'][0][field] = value
            self.held('profile_conflict')
        self.rows = deepcopy(original)
        for part in ('target', 'street', 'overhead'):
            self.rows['b'][part]['lanes'] = 2
        self.held('profile_conflict')
        self.rows = deepcopy(original)
        self.rows['b']['target']['lines'][0]['heading_deg'] -= 100
        self.held('heading_conflict')
        self.rows = deepcopy(original)
        self.rows['b']['target']['station_ft'] = 870
        self.held('overlap')

    def test_conflicting_observations_and_partial_views(self):
        original = deepcopy(self.rows)
        for field, value in [('pattern', 'edge_line'), ('offset_ft', -20), ('heading_deg', 190)]:
            self.rows = deepcopy(original)
            self.rows['a']['street']['lines'][0][field] = value
            self.held('view_conflict')
        self.rows = deepcopy(original)
        self.rows['a']['overhead']['full_transition_clear'] = False
        self.held('incomplete_overhead')

    def test_segmented_coverage_and_hidden_hole(self):
        captures = self.rows['a']['street']['captures']
        path = self.graph['paths']['ab']
        xy = gate.station(path, 'a', 55)[0]
        second = dict(captures[0], start_ft=55, start_xy=xy)
        captures[0].update(end_ft=55, end_xy=xy)
        f = self.root/'another.png'
        image = Image.new('L', (12, 12))
        image.putpixel((5, 7), 255)
        image.save(f)
        second.update(source='owned://street/additional', file=f.name, sha256=sha256(f.read_bytes()).hexdigest())
        captures.append(second)
        self.assertEqual(self.evaluate()['paths']['ab']['state'], 'inspect_midblock')
        second.update(start_ft=56, start_xy=gate.station(path, 'a', 56)[0])
        self.held('coverage_gap')

    def test_every_branch_and_reviewer_required(self):
        original = deepcopy(self.rows)
        for k, value, issue in [('reviewer', 'FIELD REVIEWER ', 'independent_review_missing'),
                                 ('reviewed', '2026-12-15', 'review_date'),
                                 ('decision', 'hold', 'unresolved'), ('uncertain', True, 'unresolved_checks'),
                                 ('omissions_checked', False, 'unresolved_checks'),
                                 ('transition_complete', False, 'unresolved_checks')]:
            self.rows = deepcopy(original)
            self.rows['b1'][k] = value
            self.held(issue)
        self.rows = deepcopy(original)
        self.graph['paths']['b1']['issues'].append('level')
        self.held('topology')
        self.graph['paths']['b1']['issues'].clear()
        self.graph['nodes']['B']['issues'].append('crossing')
        self.held('topology')
        del self.rows['a1']
        self.held('missing_arm')

    def test_coverage_rights_integrity(self):
        original = deepcopy(self.rows)
        for fields, why in [({'end_xy': [-118, 34]}, 'wrong_location'),
                            ({'licensed_for_inventory': False}, 'invalid_street'),
                            ({'source': 'https://maps.googleapis.com/streetview'}, 'invalid_street'),
                            ({'captured': '2026-12-12'}, 'invalid_street'),
                            ({'captured': '2024-12-01'}, 'invalid_street'),
                            ({'file': '../missing.png'}, 'invalid_street'),
                            ({'end_ft': 50, 'end_xy': gate.station(self.graph['paths']['ab'], 'a', 50)[0]},
                             'coverage_gap')]:
            self.rows = deepcopy(original)
            self.rows['a']['street']['captures'][0].update(fields)
            self.held(why)
        self.rows = deepcopy(original)
        st = self.rows['a']['street']['captures'][0]
        aerial = self.rows['a']['overhead']['captures'][0]
        st.update(file=aerial['file'], sha256=aerial['sha256'])
        self.held('invalid_street')
        self.rows = deepcopy(original)
        (self.root/'overheada.png').write_bytes(b'changed')
        self.held('invalid_overhead')

    def test_changed_side_arm_invalidates_incident_routes_only(self):
        prior = self.evaluate()
        self.assertEqual(self.evaluate(prior)['invalidated'], [])
        self.rows['a1']['notes'] += ' rechecked'
        self.assertEqual(self.evaluate(prior)['invalidated'], ['ab'])
        self.rows['b1']['decision'] = 'hold'
        self.assertEqual(self.evaluate(prior)['invalidated'], ['ab', 'b2'])
        self.held('unresolved')

    def test_cli_requires_out_of_band_digest_and_fresh_output(self):
        output = self.root/'result.json'
        ledger = self.root/'private.jsonl'
        rows = b'\n'.join(encode(row) for row in self.rows.values())
        ledger.write_bytes(rows)
        args = [str(self.index), str(output), '--as-of', str(DAY), '--ledger', str(ledger),
                '--evidence-dir', str(self.root), '--earliest-capture', str(EARLIEST),
                '--offset-ft', '.25', '--heading-deg', '4', '--ledger-sha256']
        for data in (rows+b'\n'+rows, encode({'draft': self.rows['a']}), b'{"a":1,"a":2}'):
            ledger.write_bytes(data)
            with self.assertRaises(ValueError):
                gate.main(args+[sha256(data).hexdigest()])
        self.assertFalse(output.exists())
        ledger.write_bytes(rows)
        with self.assertRaises(ValueError):
            gate.main(args+['0'*64])
        gate.main(args+[sha256(rows).hexdigest()])
        self.assertEqual(parse(output.read_bytes())['states'], {'held': 1, 'inspect_midblock': 1})
        with self.assertRaises(FileExistsError):
            gate.main(args+[sha256(rows).hexdigest()])
        self.index.write_bytes(self.index.read_bytes()+b' ')
        with self.assertRaises(ValueError):
            gate.pinned(self.index)


if __name__ == '__main__':
    unittest.main()
