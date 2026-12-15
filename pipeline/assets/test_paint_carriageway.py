"""Synthetic regression cases for station-limited, non-authoritative direction."""
from copy import deepcopy
import unittest
import numpy as np
import paint_carriageway as pc


class TestCarriageway(unittest.TestCase):
    def setUp(self):
        self.parts = [dict(station_ft=s,intervals_ft=[[-30,30]]) for s in range(15,51,5)]
        self.net = dict(status='matched',inbound=True,outbound=True,way_id=3)
        self.rgb = np.full((241,241,3),90,dtype=np.uint8)
        arm = dict(id='A',external=self.net,outbound_deg=0)
        self.scene = dict(arms=[arm],roads=dict(arms={'A':dict(sections=self.parts)}),
                          center=[0,0],aerial=self.rgb,step=.5)
        self.entities = [dict(id='cue',arm='A',family='arrow',status='reconstructed',
                              station_ft=24,offset_ft=-5)]
        self.tracks = [
            dict(id='in',groups=['edge','stripe'],direction='inbound',
                 direction_evidence=[dict(direction='inbound',source='arrow',ref='cue')],
                 samples=[[s,-5,10] for s in range(20,45,2)]),
            dict(id='unknown',groups=['stripe','other'],direction='unknown',
                 samples=[[s,5,10] for s in range(20,45,2)])]
        self.flow = {'A':dict(tracks=self.tracks,tapers=[])}
        self.stripe()

    def stripe(self,offset=0,pattern='solid',component=0):
        self.entities.append(dict(arm='A',id=f'p{component}',family='longitudinal',
            group='stripe',pattern=pattern,component=component,status='reconstructed',
            color='yellow_candidate',
            geometry=dict(type='LineString',coordinates=[[offset,20],[offset,44]])))
        self.rgb[32:81,120+int(offset*2)] = [215,190,80]

    def result(self):
        return pc.analyze(self.scene,self.entities,self.flow)['A']

    def test_hypothesis_never_changes_permission(self):
        original = deepcopy(self.flow)
        row = self.result()
        self.assertEqual(row['separators'][0]['kind'],'yellow_trace')
        self.assertEqual(len(row['hypotheses']),1)
        h = row['hypotheses'][0]
        self.assertEqual(h['station_ft'],[20,44])
        self.assertFalse(h['verified'])
        self.assertIsNone(h['permission'])
        self.assertFalse(row['release_authorized'])
        self.assertEqual(self.flow,original)

    def test_no_heading_from_network_or_one_way(self):
        self.net['inbound'] = False
        self.assertFalse(self.result()['hypotheses'])
        self.net['inbound'] = True
        self.entities.pop(0)
        self.assertFalse(self.result()['hypotheses'])

    def test_pair_requires_both_components(self):
        self.entities[-1]['pattern']='double'
        self.assertFalse(self.result()['separators'])
        self.stripe(1,'double',1)
        self.assertEqual(self.result()['separators'][0]['kind'],'paired_yellow')
        self.rgb[:,122] = 240
        self.assertFalse(self.result()['separators'])

    def test_background_and_white(self):
        for color in ([240,240,240],[191,185,62]):
            self.rgb[:]=color
            self.assertFalse(self.result()['separators'])

    def test_nose_brackets_require_surrounding_opening(self):
        self.entities.pop()
        for p in self.parts[1:6]:
            p['intervals_ft']=[[-30,-1],[1,30]]
        row=self.result()
        self.assertEqual(row['separators'][0]['nose_brackets_ft'],[[15,20],[40,45]])
        self.parts[0]['intervals_ft']=[]
        self.assertEqual(self.result()['separators'][0]['nose_brackets_ft'],[[40,45]])
        self.parts[3]['intervals_ft']=[]
        self.assertFalse(self.result()['separators'])

    def test_conflict_and_auxiliary_veto(self):
        self.tracks[1]['direction']='inbound'
        self.assertTrue(self.result()['conflicts'])
        self.assertFalse(self.result()['hypotheses'])
        self.tracks[1]['direction']='unknown'
        self.flow['A']['tapers']=[dict(track_id='unknown')]
        self.assertFalse(self.result()['hypotheses'])
        self.flow['A']['tapers']=[]
        for p in self.parts:
            p['intervals_ft']=[[-30,14]]
        self.assertFalse(self.result()['hypotheses'])

    def test_inbound_cue_stops_at_missing_sample(self):
        self.tracks[0]['samples'].pop(6)
        self.assertEqual([h['station_ft'] for h in self.result()['hypotheses']],[[20,30]])

    def test_no_gap_interpolation(self):
        self.scene['valid']=np.ones(self.rgb.shape[:2],bool)
        self.scene['valid'][56,120]=False
        self.assertEqual([h['station_ft'] for h in self.result()['hypotheses']],[[20,30],[34,44]])


if __name__=='__main__':
    unittest.main()
