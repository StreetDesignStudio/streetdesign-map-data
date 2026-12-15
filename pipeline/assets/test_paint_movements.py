"""Synthetic intersections only. Every result stays a hypothesis."""
from copy import deepcopy
import json
import unittest

from paint_movements import interpret


def arrow(name='g',kind='left',**changes):
    return dict(dict(arm='A',family='arrow',group=name,arrow_kind=kind,station_ft=70,
                     offset_ft=-5,lane_groups=[['a','b']]),**changes)


def line(family,s):
    return dict(arm='A',family=family,geometry=dict(type='LineString',coordinates=[[-10,s],[0,s]]))


class Movements(unittest.TestCase):
    def setUp(self):
        roads={'A':dict(sections=[dict(station_ft=s,intervals_ft=[[-20,-2],[2,20]],
                                       width_ft=40,open_ft=36) for s in (45,70)]),
               'B':dict(width_ft=30,open_ft=25)}
        self.scene=dict(center=[0,0],arms=[dict(id='A',outbound_deg=0,control='stop'),
             dict(id='B',outbound_deg=90),dict(id='C',outbound_deg=180)],roads=dict(arms=roads))
        self.band=dict(groups=['a','b'],station_ft=[42,90],offset_ft=-5,width_ft=10)
        self.ops={'A':dict(lane_bands=[self.band])}

    def check(self,*entities):
        args=self.scene,self.ops,entities
        original=deepcopy(args)
        out=interpret(*args)
        self.assertEqual(args,original)
        json.dumps(out,allow_nan=False)
        self.assertEqual(len(out),len(self.scene['arms']))
        for row in out.values():
            self.assertIsNone(row['permissions'])
            self.assertFalse(row['release_authorized'])
        return out['A']

    def test_inbound_handedness_and_throat_width(self):
        out=self.check(arrow(),line('limit_line',46),line('crosswalk_bar',36))
        self.assertEqual(out['receiving_legs']['left'][0]['deflection_deg'],-90)
        self.assertEqual(out['receiving_legs']['left'][0]['open_ft'],25)
        self.assertEqual(out['receiving_legs']['through'][0]['arm'],'C')
        self.assertEqual(out['throat']['open_ft'],36)
        self.assertFalse(out['conflicts'])

    def test_missing_receiver_and_disagreeing_arrow_classes(self):
        out=self.check(arrow(),arrow('g2','through-right'))
        self.assertIn('right_receiver_missing',out['conflicts'])
        self.assertIn('same_lane_different_arrows',out['conflicts'])
        self.assertIn('offset_leg_or_driveway',out['alternatives'])
        self.assertIn('limit_line_search_open',out['flags'])

    def test_divided_opening_and_ambiguous_assignment(self):
        self.band['offset_ft']=0
        self.ops['A']['lane_bands'].append(dict(self.band,groups=['x','y']))
        out=self.check(arrow(offset_ft=0))
        self.assertIn('multiple_lane_assignments',out['conflicts'])
        self.assertIn('lane_assignment_disagrees',out['conflicts'])
        self.assertIn('arrow_outside_open_pavement',out['conflicts'])

    def test_oblique_receiver_and_possible_pocket(self):
        self.scene['arms'].append(dict(id='D',outbound_deg=226))
        self.ops['A']['pockets']=[dict(groups=['a','b'],station_ft=[40,100])]
        out=self.check(arrow(kind='through'))
        self.assertIn('through_receiver_ambiguous',out['arrows'][0]['flags'])
        self.assertIn('through_arrow_in_converging_band',out['conflicts'])
        self.assertIn('shared_turn_lane',out['alternatives'])

    def test_control_conflict_and_outbound_ambiguity(self):
        self.scene['arms'][0]['control']='yield'
        out=self.check(arrow(kind='right',flags=['outbound_heading']),
                       line('limit_line',32),line('crosswalk_edge',38))
        self.assertIn('yield_and_limit_line',out['conflicts'])
        self.assertIn('transverse_order_or_multiple_stops',out['conflicts'])
        self.assertIn('outbound_arrow_on_inbound_search',out['conflicts'])
        self.assertNotIn('right_receiver_missing',out['conflicts'])

    def test_unseen_pocket_is_not_proof_of_movement(self):
        self.ops['A']['pockets']=[dict(groups=['a','b'],station_ft=[40,100])]
        out=self.check()
        self.assertIn('arrow_search_unresolved',out['flags'])
        self.assertIn('pocket_without_linked_arrow',out['flags'])
        self.assertIn('painted_buffer',out['alternatives'])
        self.assertIsNone(out['throat']['open_ft'])


if __name__=='__main__':
    unittest.main()
