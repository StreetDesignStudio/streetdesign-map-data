"""Counterfactual directional tests using physical shared stripe IDs."""
from copy import deepcopy
import json
import unittest
import paint_direction as direction


def sample():
    arm=dict(id='A',outbound_deg=0,control='stop',
             external=dict(way_id=11,status='matched',inbound=True,outbound=True,
                           lanes_in=3,lanes_out=2,tags={}))
    cuts=[dict(station_ft=s,intervals_ft=[[-36,32]]) for s in range(45,101,5)]
    scene=dict(arms=[arm],center=[0.,0.],roads=dict(arms=dict(A=dict(sections=cuts))))
    lines=[dict(arm='A',id=k,family='longitudinal',pattern='solid',color='unknown',
                contrast=.54,length_ft=42,status='reconstructed') for k in ('a','b','c','d')]
    stop=dict(arm='A',id='s',family='limit_line',status='reconstructed',
              geometry=dict(type='LineString',coordinates=[[-32,50],[0,50]]))
    def track(k,q,ids):
        side=dict(start_ft=54,end_ft=86,evidence=dict(left=dict(ids=[ids[0]]),
                  right=dict(ids=[ids[1]]),groups=list(ids),paired_fit=True))
        return dict(id=k,direction='unknown',direction_evidence=[],sides=[side],
                    samples=[[s,q,10] for s in range(54,87,2)])
    inward=track('in',-5,'ab')
    inward.update(direction='inbound',
                  direction_evidence=[dict(direction='inbound',source='limit_line',ref='s')])
    return scene,lines+[stop],dict(A=dict(control={'basis':'agency_sign'},
                      tracks=[inward,track('x',5,'bc'),track('y',15,'cd')]))


def proof(data):
    return direction.analyze(*data)['A']['hypotheses']


class DirectionTests(unittest.TestCase):
    def test_endpoint_and_record_need_shared_real_paint(self):
        data=sample()
        stable=deepcopy(data)
        items=proof(data)
        self.assertEqual(len(items),1)
        h=items[0]
        self.assertEqual(h['direction'],'outbound')
        self.assertEqual(h['track_id'],'x')
        self.assertEqual(h['evidence']['refs'],['s'])
        self.assertEqual(h['evidence']['stripe_ids'],['b','c'])
        self.assertFalse(h['release_authorized'])
        self.assertIsNone(h['permission'])
        self.assertFalse(h['verified'])
        self.assertEqual(data,stable)
        json.dumps(items,allow_nan=False)
        data[2]['A']['tracks'][1]['sides'][0]['evidence']['left']['ids']=['d']
        self.assertFalse(proof(data))

    def test_no_coverage_in_a_missing_dash_or_short_glimpse(self):
        data=sample()
        x=data[2]['A']['tracks'][1]
        side=x['sides'][0]
        x['sides']=[dict(side,end_ft=64),dict(side,start_ft=72)]
        findings=proof(data)
        self.assertEqual([r['station_ft'] for r in findings],[[54,64],[72,86]])
        self.assertEqual(direction.totals(direction.analyze(*data).values())['inferred_ft'],24)
        x['sides']=[dict(side,end_ft=60)]
        self.assertFalse(proof(data))

    def test_no_inference_beyond_a_gap_in_the_anchor(self):
        d=sample();a=d[2]['A']['tracks'][0];side=a['sides'][0]
        a['sides']=[dict(side,end_ft=64),dict(side,start_ft=72)]
        self.assertEqual([r['station_ft'] for r in proof(d)],[[54,64]])

    def test_respect_road_and_direction_ambiguity(self):
        for change in (dict(outbound=False),dict(status='ambiguous_junction'),
                dict(lanes_out=5),dict(tags={'lanes:both_ways':'1'}),
                dict(flags=['turn_count_conflict']),dict(tags={'oneway:conditional':'yes'})):
            data=sample();data[0]['arms'][0]['external'].update(change)
            self.assertFalse(proof(data))
        data=sample();data[2]['A']['control']['basis']='conflict'
        self.assertFalse(proof(data))
        data=sample();data[1][1]['issues']=['unresolved_road_extent']
        self.assertFalse(proof(data))
        data=sample();data[2]['A']['storage']={'tapers':[{'track_id':'x'}]}
        self.assertFalse(proof(data))
        data=sample();data[1][1]['color']='white_candidate'
        self.assertFalse(proof(data))

    def test_arrow_same_direction_excludes_yellow_divider(self):
        data=sample()
        anchor=data[2]['A']['tracks'][0]
        data[2]['A']['tracks'].pop()
        anchor['direction_evidence']=[dict(direction='inbound',source='arrow',ref='a1')]
        data[1][-1]=dict(id='a1',arm='A',family='arrow',status='reconstructed',
                        station_ft=70,offset_ft=-5)
        data[1][1]['color']='white_candidate'
        self.assertFalse(proof(data))
        data[0]['arms'][0]['external']['outbound']=False
        self.assertEqual(proof(data)[0]['direction'],'inbound')
        data[1][1]['color']='yellow_candidate'
        self.assertFalse(proof(data))

    def test_same_face_and_missing_median(self):
        d=sample()
        d[1][-1]['geometry']['coordinates'][1][0]=12
        self.assertEqual(proof(d)[0]['reason'],'same_stop_face')
        for x in d[0]['roads']['arms']['A']['sections']:x['intervals_ft']=[[-36,-1],[1,32]]
        self.assertFalse(proof(d))

    def test_cue_family_withheld_for_entire_arm(self):
        s,e,f=sample()
        r=dict(s,entities=e,flow=f)
        before=deepcopy(r)
        result=direction.withheld_cues({'x':r})['limit_line']
        self.assertEqual((result['tested'],result['abstained']),(1,1))
        self.assertEqual(before,r)

    def test_duplicate_intervals_count_once(self):
        d=sample()
        row=direction.analyze(*d)['A']
        x=direction.totals([row,row])
        self.assertEqual((x['inferred_tracks'],x['inferred_ft']),(1,32))

    def test_simultaneous_network_slot_conflict(self):
        d=sample()
        d[1][-1]['geometry']['coordinates'][1][0]=12
        d[0]['arms'][0]['external']['lanes_in']=1
        row=direction.analyze(*d)['A']
        self.assertFalse(row['hypotheses'])
        self.assertEqual(row['conflicts'][0]['reason'],'direction_exceeds_record')

    def test_opposing_separator_must_not_extend_across_unmeasured_sections(self):
        d=sample();f=d[2]['A']
        f['carriageway']=dict(hypotheses=[dict(track_id='x',station_ft=[55,85],
            support=dict(anchor_track='in',inbound_refs=['s']))])
        d[1][1]['color']='white_candidate'
        x=f['tracks'][1]
        x['sides']=[dict(x['sides'][0],end_ft=68),dict(x['sides'][0],start_ft=74)]
        self.assertEqual([h['station_ft'] for h in proof(d)],[[56,68],[74,84]])
        f['carriageway']['conflicts']=[{'reason':'opposing_side_direction_conflict'}]
        self.assertFalse(proof(d))

    def test_ambiguity_when_one_track_would_have_two_directions(self):
        d=sample()
        d[1][-1]['geometry']['coordinates'][1][0]=12
        d[2]['A']['carriageway']=dict(hypotheses=[dict(track_id='x',station_ft=[55,85],
            support=dict(anchor_track='in',inbound_refs=['s']))])
        row=direction.analyze(*d)['A']
        self.assertFalse(row['hypotheses'])
        self.assertEqual(row['conflicts'][0]['reason'],'inconsistent_direction_evidence')
