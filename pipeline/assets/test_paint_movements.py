"""Synthetic intersections only. Every result stays a hypothesis."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from paint_movements import arrow_context, interpret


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

    def test_infer_does_not_transfer_another_arrows_conflict_into_review(self):
        import paint_run as run
        self.ops['A']['lane_bands'].append(dict(self.band,groups=['c','d'],offset_ft=5))
        arrows=[arrow('bad','right'),arrow('good',offset_ft=5,lane_groups=[['c','d']],flags=['partial'])]
        with patch.object(run.paint_scene,'calibrate',return_value={}), \
             patch.object(run.paint_crossings,'detect',return_value=[]), \
             patch.object(run.paint_lines,'detect',return_value=([],self.ops)), \
             patch.object(run.paint_arrows,'detect',return_value=arrows), \
             patch.object(run.paint_verify,'review',return_value=({},{})) as review:
            result,_=run.infer(self.scene,None)
        bad,good=review.call_args.args[1]
        self.assertIn('right_receiver_missing',result['movement']['A']['conflicts'])
        self.assertIn('movement_conflict',bad['flags'])
        self.assertIn('right_receiver_missing',bad['flags'])
        self.assertEqual(good['flags'],['partial'])
        self.assertNotIn('glyph_class_error',good['alternatives'])

    def test_same_lane_disagreement_is_shared_only_by_that_lane(self):
        self.ops['A']['lane_bands'].append(dict(self.band,groups=['c','d'],offset_ft=5))
        a,b,c=arrow('a'),arrow('b','through-right'),arrow('c',offset_ft=5,lane_groups=[['c','d']])
        out=self.check(c,b,a)
        for row in (a,b):
            self.assertIn('same_lane_different_arrows',arrow_context(out,row)['flags'])
        self.assertNotIn('right_receiver_missing',arrow_context(out,a)['flags'])
        self.assertNotIn('movement_conflict',arrow_context(out,c)['flags'])

    def test_shared_control_conflict_stays_on_all_arrows(self):
        self.scene['arms'][0]['control']='yield'
        a,b=arrow('a'),arrow('b',flags=['line_overlap'])
        out=self.check(a,b,line('limit_line',45))
        for row in (a,b):
            self.assertIn('yield_and_limit_line',arrow_context(out,row)['flags'])
            self.assertIn('movement_conflict',arrow_context(out,row)['flags'])
        self.assertNotIn('glyph_crosses_delineation',arrow_context(out,a)['flags'])

    def test_ambiguous_missing_and_legacy_links_keep_hold(self):
        a,b=arrow('a'),arrow('a',flags=['line_overlap'])
        out=self.check(a,b)
        for report,row in [(out,a),(out,arrow('missing')),({k:v for k,v in self.check(a,arrow('b','right')).items()
                 if k!='shared_conflicts'},a)]:
            flags=arrow_context(report,row)['flags']
            self.assertIn('movement_scope_unresolved',flags)
            self.assertIn('unresolved_lane',flags)
            self.assertIn('movement_conflict',flags)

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
