"""Synthetic supplemental transverse searches. No field fixtures."""
import json
import unittest

from shapely.geometry import shape

from paint_limits import detect
from test_paint_crossings import scene


def setup(control='stop',**options):
    sample,q,s=scene(edges=False,bars=[],**options)
    sample['arms'][0]['control']=control
    sample['roads']=dict(arms={'A':dict(width_ft=56,center_right_ft=0)})
    return sample,q,s


class Standalone(unittest.TestCase):
    def test_measured_polygon_ambiguous_and_repeat_safe(self):
        data,q,s=setup()
        rows=detect(data,[],{})
        self.assertEqual(len(rows),1)
        r=rows[0]
        json.dumps(r,allow_nan=False)
        self.assertEqual((r['family'],r['pattern']),('limit_line','standalone_transverse'))
        self.assertIn('ambiguous_class',r['flags'])
        self.assertFalse(r['release_authorized'])
        self.assertTrue(shape(r['geometry']).is_valid)
        self.assertAlmostEqual(r['length_ft'],20,delta=1.5)
        self.assertGreater(r['two_sided_fraction'],.8)
        self.assertFalse(detect(data,rows,{}))
        self.assertFalse(detect(data,[dict(r,arm='other',family='crosswalk_edge')],{}))

    def test_control_alone_and_paint_alone_are_insufficient(self):
        self.assertFalse(detect(setup(limit=False)[0],[],{}))
        for state in ('yield','mixed','unknown'):
            self.assertFalse(detect(setup(state)[0],[],{}))
        self.assertTrue(detect(setup('signal_context')[0],[],{}))

    def test_external_match_or_far_side_context(self):
        data,q,s=setup('unknown')
        arm=data['arms'][0]
        arm['external']=dict(status='unmatched',control_in='signal')
        self.assertFalse(detect(data,[],{}))
        arm['external']['status']='matched'
        self.assertTrue(detect(data,[],{}))
        arm['external']['inbound']=False
        self.assertFalse(detect(data,[],{}))
        arm.pop('external')
        arm['signal_support']=dict(status='far_side_support')
        self.assertTrue(detect(data,[],{}))

    def test_no_bright_step_or_occluded_pavement(self):
        data,q,s=setup()
        data['pavement'] &= ~((abs(s-47)<.6)&(abs(q+11)<.5))
        self.assertFalse(detect(data,[],{}))
        data,q,s=setup()
        data['intensity'][(s>=47)&(q> -21)&(q< -1)]=.95
        self.assertFalse(detect(data,[],{}))

    def test_parallel_transverse_lines_abstain(self):
        data,q,s=setup()
        data['intensity'][(abs(s-36)<.8)&(q> -21)&(q< -1)]=.95
        self.assertFalse(detect(data,[],{}))

    def test_outbound_only_and_duplicate_arm_are_not_unique_owners(self):
        data,q,s=setup()
        arm=data['arms'][0]
        arm['external']=dict(status='matched',inbound=False)
        self.assertFalse(detect(data,[],{}))
        arm.pop('external')
        data['arms'].append(dict(arm,id='B'))
        data['roads']['arms']['B']=dict(width_ft=56)
        self.assertFalse(detect(data,[],{}))

    def test_no_section_needs_direct_track_support(self):
        data,q,s=setup()
        data['roads']={}
        self.assertFalse(detect(data,[],{}))
        tr={'A':dict(tracks=[dict(id='lane',samples=[[54,-8,11]])])}
        self.assertEqual(detect(data,[],tr)[0]['track_ids'],['lane'])
        tr['A']['tracks'][0]['samples']=[[54,9,11]]
        self.assertFalse(detect(data,[],tr))

    def test_no_outbound_side_fit_without_lane_support(self):
        data,q,s=setup(limit=False)
        data['intensity'][(abs(s-47)<.8)&(q> -1)&(q<19)]=.95
        self.assertFalse(detect(data,[],{}))


if __name__=='__main__':
    unittest.main()
