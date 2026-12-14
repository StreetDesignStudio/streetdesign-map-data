"""No network. Set SDS_CONTROL_CACHE and SDS_CONTROL_RUN to replay the pinned pilots."""
from copy import deepcopy
from collections import Counter
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from shapely.geometry import LineString

import engineering_controls as controls
from la_corridor_review import OUT


class ControlCues(unittest.TestCase):
    def setUp(self):
        x, y = 6428400, 1841800
        self.origin = x, y
        self.graph = dict(nodes={}, arms={})
        self.legs = {}
        self.node('A')
        self.rows = []
        self.features = {}
        self.sign()

    def node(self, name):
        x, y = self.origin
        arms = [('Holman Ave', 90, 100, 0), ('Westwood Blvd', 180, 0, -100),
                ('Westwood Blvd', 0, 0, 100), ('Holman Ave', 270, -100, 0)]
        keys = []
        for i, (street, bearing, dx, dy) in enumerate(arms):
            key = name+str(i)
            self.graph['arms'][key] = dict(street=street, bearing=bearing, version='v', node=name)
            keys.append(key)
            self.legs[key] = LineString([(x, y), (x+dx, y+dy)])
        self.graph['nodes'][name] = dict(legs=keys, kind='junction', issues=[])

    def add(self, i, kind, x, y, **fields):
        p = dict(control=kind, source_name='Signal Locations' if kind == 'Signal' else 'Stop and Yield Signs',
                 agency='LADOT', city='Los Angeles', source_type='agency', source_id=str(i), **fields)
        xy = OUT(self.origin[0]+x, self.origin[1]+y)
        self.features[i] = dict(properties=p, geometry=dict(type='Point', coordinates=list(xy)))
        self.rows.append(['A', None, 'controls', str(i), kind, 'agency', 50])

    def sign(self, i=1, kind='Stop', x=45, y=15):
        self.add(i, kind, x, y, sign_type=1 if kind == 'Stop' else 2, face_direc=90,
                 tooltip=kind+' Sign\\nFaces Traffic Going: West\\nPrimary Street: HOLMAN AVE'
                              '\\nCross Street: WESTWOOD BLVD')

    def evaluate(self):
        result = controls.reconcile(self.graph, self.legs, self.rows, self.features)
        self.assertEqual(set(result), set(self.graph['arms']))
        for fact in result.values():
            self.assertIs(fact['complete'], False)
            self.assertEqual(fact['flags'], sorted(set(fact['flags'])))
        return result

    def test_outward_versus_travel_direction(self):
        result = self.evaluate()
        self.assertEqual(result['A0']['control'], 'stop')
        self.assertEqual(result['A0']['sign_rows'], [1])
        self.assertEqual(result['A0']['inbound_deg'], 270)
        self.assertEqual(result['A0']['nearby'][0]['travel'], 'West')
        for k in ['A1','A2','A3']:
            self.assertEqual(result[k]['control'], 'unknown')
            self.assertEqual(result[k]['sign_rows'], [])
        self.features[1]['properties']['face_direc'] = 270
        self.assertIn('direction_unresolved', self.evaluate()['A0']['flags'])

    def test_yield_and_stop_same_arm(self):
        self.rows.clear()
        self.sign(2, 'Yield')
        first = self.evaluate()['A0']
        self.assertEqual(first['control'], 'yield')
        self.sign()
        both = self.evaluate()['A0']
        self.assertEqual(both['control'], 'mixed')
        self.assertEqual(both['sign_rows'], [1,2])
        self.assertNotEqual(first['version'], both['version'])
        self.rows.reverse()
        self.assertEqual(self.evaluate()['A0'], both)

    def test_wrong_names_direction_and_road_type(self):
        self.assertTrue(controls.agrees('SUNSET BL.', 'W Sunset Blvd'))
        self.assertFalse(controls.agrees('E Sunset Blvd', 'W Sunset Blvd'))
        p = self.features[1]['properties']
        original = p['tooltip']
        for before, after in [('West', 'East'), ('HOLMAN AVE', 'HOLMAN ST'),
                              ('WESTWOOD BLVD', 'OHIO AVE'), ('West', ''), ('Stop Sign', 'Yield Sign')]:
            with self.subTest(before=before, after=after):
                p['tooltip'] = original.replace(before, after)
                self.assertTrue(all(f['control']=='unknown' for f in self.evaluate().values()))

    def test_field_geometry_not_just_name_and_bearing(self):
        for x,y in [(3,0), (-40,10), (45,48), (120,5)]:
            with self.subTest(x=x, y=y):
                self.rows.clear()
                self.sign(x=x, y=y)
                self.assertIn('no_matching_approach', self.evaluate()['A0']['flags'])

    def test_ambiguous_legs_and_unresolved_topology(self):
        self.graph['arms']['A3']['bearing'] = 88
        self.legs['A3'] = self.legs['A0']
        self.assertIn('ambiguous_approach', self.evaluate()['A0']['flags'])
        self.graph['arms']['A3']['bearing'] = 270
        self.graph['nodes']['A']['issues'] = ['split']
        self.assertEqual(self.evaluate()['A0']['control'], 'unknown')
        self.graph['nodes']['A'].update(issues=[], kind='candidate')
        self.assertEqual(self.evaluate()['A0']['sign_rows'], [])

    def test_shared_rows_are_not_counted_on_two_nodes(self):
        self.node('B')
        self.rows.append(['B',*self.rows[0][1:]])
        for fact in self.evaluate().values():
            self.assertEqual(fact['control'], 'unknown')
            self.assertIn('shared_control_row', fact['flags'])
            self.assertEqual(fact['nearby'][0]['row'], 1)

    def test_signal_requires_unshared_head_and_street_identity(self):
        self.add(2, 'Signal', 0, 0, st1='WESTWOOD BL', st2='HOLMAN AV')
        self.rows.append(['A', None, 'signals', 'cab', 'traffic_signal_cabinet', '', 12])
        self.assertEqual(self.evaluate()['A1']['control'], 'unknown')
        self.rows.append(['A', None, 'signals', 'h', 'traffic_signal_head', '', 30])
        result = self.evaluate()
        self.assertEqual(result['A0']['control'], 'mixed')
        self.assertEqual(result['A1']['control'], 'signal_context')
        self.assertIn('indication_unknown', result['A1']['flags'])
        self.features[2]['properties']['st1'] = 'SUNSET BL'
        self.assertEqual(self.evaluate()['A1']['control'], 'unknown')
        self.features[2]['properties']['st1'] = 'WESTWOOD BL'
        self.node('B')
        self.rows.append(['B', *self.rows[-1][1:]])
        self.assertEqual(self.evaluate()['A1']['control'], 'unknown')

    def test_fill_and_mismatched_row(self):
        self.features[1]['properties']['source_type'] = 'fill'
        with self.assertRaisesRegex(ValueError,'Mismatched'):
            self.evaluate()
        self.rows[0][5] = 'fill'
        self.assertEqual(self.evaluate()['A0']['control'], 'unknown')


@unittest.skipUnless(os.getenv('SDS_CONTROL_RUN') and os.getenv('SDS_CONTROL_CACHE'),
                     'Set SDS_CONTROL_CACHE and SDS_CONTROL_RUN for the pinned pilot')
class Pilot(unittest.TestCase):
    def test_pinned_pilots(self):
        run, cache = Path(os.environ['SDS_CONTROL_RUN']), Path(os.environ['SDS_CONTROL_CACHE'])
        graph = controls.pinned(run/'intersections/intersections.json')
        original = deepcopy(graph)
        facts = controls.audit(cache, run, graph)
        self.assertEqual(graph, original)
        self.assertEqual(len(facts), 1064)
        self.assertEqual(facts, json.loads(json.dumps(facts, allow_nan=False)))
        self.assertFalse(any(v['complete'] for v in facts.values()))
        self.assertEqual(len({x['row'] for v in facts.values() for x in v['nearby']}), 319)
        rows = Counter(k for v in facts.values() for k in v['sign_rows'])
        self.assertEqual(set(rows.values()), {1})
        holman = 'WES-642849640-184191782-'
        self.assertEqual(facts[holman+'01']['sign_rows'], [44781])
        self.assertEqual(facts[holman+'01']['nearby'][0]['source_id'], '39274')
        self.assertEqual([facts[holman+k]['control'] for k in ('01','02','03')],
                         ['stop', 'unknown', 'unknown'])
        self.assertEqual(facts['WES-642818330-184235772-01']['signal_rows'], [187])
        self.assertEqual(facts['SUN-641930033-184640185-03']['control'], 'mixed')
        with patch.object(controls, 'MATCHES', '0'*64), self.assertRaisesRegex(ValueError, 'Changed pilot'):
            controls.audit(cache, run, graph)
        graph['arms'][holman+'01']['bearing'] = 270
        with self.assertRaisesRegex(ValueError, 'Changed graph'):
            controls.audit(cache, run, graph)


if __name__ == '__main__':
    unittest.main()
