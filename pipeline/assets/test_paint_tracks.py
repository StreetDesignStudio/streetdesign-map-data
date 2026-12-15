"""Synthetic measured linework only. No assignment of direction or legal use."""
from copy import deepcopy
import json
import unittest

from paint_tracks import track


def stroke(group,*points,arm='A',**extra):
    # Outbound north, east is positive right.
    return dict(arm=arm,group=group,family='longitudinal',
        geometry=dict(type='LineString',coordinates=[[100+t,200+s] for s,t in points]),**extra)


class Tracks(unittest.TestCase):
    def setUp(self):
        self.sections=[dict(station_ft=s,intervals_ft=[[-32,32]]) for s in range(0,170,5)]
        self.scene=dict(center=[100,200],arms=[dict(id='A',outbound_deg=0),dict(id='B',outbound_deg=90)],
                        roads={'arms':{'A':dict(sections=self.sections)}})
        self.ops=dict(A=dict(lane_bands=[dict(groups=['a','b'],station_ft=[20,130])]))
        self.left=stroke('a',(20,-17),(130,-17))

    def run_tracks(self,*lines):
        args=self.scene,self.ops,lines
        before=deepcopy(args)
        output=track(*args)
        self.assertEqual(args,before)
        self.assertEqual(output,track(self.scene,self.ops,list(reversed(lines))))
        json.dumps(output,allow_nan=False)
        self.assertEqual(set(output),{'A','B'})
        self.assertFalse(output['B']['tracks'])
        for kind in ('tracks','tapers','pockets'):
            for row in output['A'][kind]:
                self.assertEqual(row['status'],'candidate')
                self.assertFalse(row['release_authorized'])
        return output['A']

    def test_direct_support_only_and_fragmented_boundary_identity(self):
        row=self.run_tracks(self.left,stroke('b',(40,-7),(20,-7)),stroke('c',(54,-7.5),(90,-7.5)),
                            stroke('c',(116,-7.5),(128,-7.5)))
        self.assertEqual(len(row['tracks']),1)
        tr=row['tracks'][0]
        self.assertEqual(tr['groups'],['a','b','c'])
        self.assertEqual(tr['intervals_ft'],[[20,40],[54,90],[116,128]])
        self.assertEqual(tr['samples'][0],[20,-12,10])
        self.assertEqual(tr['samples'][-1],[128,-12.25,9.5])
        self.assertEqual(tr['observed_band_ft'],68)
        self.assertTrue(all(s<=40 or 54<=s<=90 or 116<=s for s,t,w in tr['samples']))

    def test_dashes_are_not_their_guide(self):
        out=self.run_tracks(self.left,*[stroke('b',(s,-7),(s+10,-7)) for s in [20,60,100]])
        self.assertEqual(len(out['tracks']),1)
        self.assertEqual(out['tracks'][0]['observed_band_ft'],30)
        self.assertFalse(self.run_tracks(self.left)['tracks'])
        self.assertFalse(self.run_tracks(self.left,stroke('b',(20,-7),(120,-7),status='contradicted'))['tracks'])

    def test_double_components_and_duplicate_source_no_count_inflation(self):
        out=self.run_tracks(self.left,stroke('b',(20,-7.7),(130,-7.7)),
            stroke('b',(20,-6.3),(130,-6.3)),stroke('c',(20,3),(130,3)),deepcopy(self.left))
        self.assertEqual([x['width_ft'] for x in out['tracks']],[10,10])
        self.assertEqual([x['offset_ft'] for x in out['tracks']],[-12,-2])

    def test_taper_with_body_and_narrow_tail(self):
        out=self.run_tracks(self.left,stroke('b',(20,-7),(52,-7)),
            stroke('d',(58,-7),(76,-7),(124,-15)))
        self.assertEqual(len(out['tracks']),1)
        self.assertEqual(len(out['tapers']),1)
        self.assertEqual(len(out['pockets']),1)
        p=out['pockets'][0]
        self.assertEqual(p['track_id'],out['tracks'][0]['id'])
        self.assertIsNone(p['movement'])
        self.assertEqual(p['change'],'narrows_outward')
        self.assertGreaterEqual(p['observed_storage_ft'],12)

    def test_pure_shift_or_missing_transition_is_not_a_taper(self):
        out=self.run_tracks(stroke('a',(20,-17),(130,-10)),stroke('b',(20,-7),(130,0)))
        self.assertFalse(out['tapers'])
        self.assertEqual(out['deltas'][0]['width_change_ft'],0)
        self.assertGreater(out['deltas'][0]['offset_change_ft'],6)
        out=self.run_tracks(self.left,stroke('b',(20,-7),(60,-7)),stroke('b',(76,-14),(124,-14)))
        self.assertFalse(out['pockets'])
        self.assertFalse(out['tapers'])

    def test_divided_openings_prevent_stitching_across_island(self):
        for sec in self.sections:
            if 55<=sec['station_ft']<=70:
                sec['intervals_ft']=[[-32,-14],[-10,32]]
        out=self.run_tracks(self.left,stroke('b',(20,-7),(130,-7)))
        self.assertEqual(len(out['tracks']),2)
        self.assertTrue(all(not 55<=s<=70 for row in out['tracks'] for s,t,w in row['samples']))

    def test_channelization_blocks_lane_support(self):
        self.ops['A']['channelization']=[dict(station_ft=[20,130],offset_ft=-12)]
        out=self.run_tracks(self.left,stroke('b',(20,-7),(130,-7)))
        self.assertFalse(out['tracks'])

    def test_shifted_axis_does_not_change_width(self):
        self.scene['center'][0]+=4
        self.scene.pop('roads')
        out=self.run_tracks(self.left,stroke('b',(20,-7),(130,-7)))
        self.assertEqual(out['tracks'][0]['offset_ft'],-16)
        self.assertEqual(out['tracks'][0]['width_ft'],10)
        self.assertIn('incomplete_section_support',out['tracks'][0]['flags'])


if __name__=='__main__':
    unittest.main()
