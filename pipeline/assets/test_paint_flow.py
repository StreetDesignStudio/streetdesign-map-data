import json,unittest
from datetime import date
from tempfile import TemporaryDirectory
from pathlib import Path
from placement import encode,file_digest
import paint_flow as flow
from paint_intervals import strips,collection
from paint_compare import compare


def track(k,q,station=52):
    return dict(id=k,groups=['g1','g2'],samples=[[s,q,10] for s in range(station,station+18,2)],
                direction='unknown',direction_evidence=[],turn_cue=None)


def leg(agency='signal_context',**facts):
    return dict(id='A',outbound_deg=0,control=agency,external=dict(status='matched',way_id=1,**facts))


def stop():
    return dict(status='reconstructed',id='stripe',group='crossing',family='limit_line',arm='A',
       geometry=dict(type='Polygon',coordinates=[[[-20,49],[0,49],[0,51],[-20,51],[-20,49]]]))


class Flow(unittest.TestCase):
    def test_control_requires_direction(self):
        self.assertEqual(flow._control(leg(junction_control='signal'))['basis'],'context_only')
        self.assertEqual(flow._control(leg('stop',control_in='signal'))['basis'],'conflict')
        self.assertEqual(flow._control(leg('stop',control_in='stop'))['basis'],'agency_and_map')
        self.assertEqual(flow._control(leg('stop',inbound=False))['basis'],'conflict')
        self.assertEqual(flow._control(leg('mixed',control_in='signal'))['basis'],'conflict')
        a=leg(control_in='signal')
        a['external']['status']='ambiguous_junction'
        self.assertIsNone(flow._control(a)['kind'])

    def test_joint_context_does_not_turn_into_a_physical_lane(self):
        a=leg(inbound=True,outbound=True,junction_control='signal')
        tr=[track('a',-6),track('b',5),track('c',-14,80)]
        flow._attach(a,dict(center=[0,0]),[stop()],tr,flow._control(a))
        self.assertEqual([t['direction'] for t in tr],['inbound','unknown','unknown'])
        self.assertIsNone(flow._control(a)['kind'])
        for change in [dict(status='unresolved'),dict(flags=['arm_assignment_needs_review'])]:
            flow._attach(a,dict(center=[0,0]),[dict(stop(),**change)],tr,flow._control(a))
            self.assertEqual([t['direction'] for t in tr],['unknown']*3)

    def test_driver_order_and_discontinuity(self):
        tags=dict(way_id=4,turns_in=['left','through;right'],lanes_in=2)
        tr=[dict(track('a',-15),direction='inbound'),dict(track('b',-5),direction='inbound')]
        flow._sections(tr,tags)
        self.assertEqual([t['turn_cue']['tag'] for t in tr],['through;right','left'])
        tr=[dict(track('a',-22),direction='inbound'),dict(track('b',-5),direction='inbound')]
        self.assertFalse(any(s['alignment_candidate'] for s in flow._sections(tr,tags)))
        self.assertTrue(all(t['turn_cue'] is None for t in tr))

    def test_oneway_opposes_a_heading(self):
        a=leg('unknown',inbound=False,outbound=True)
        tr=[track('a',-5)]
        e=dict(family='arrow',status='reconstructed',station_ft=56,offset_ft=-5,flags=[],heading_deg=180,id='a')
        flow._attach(a,dict(center=[0,0]),[e],tr,flow._control(a))
        self.assertEqual(tr[0]['direction'],'conflict')
        self.assertIsNone(tr[0]['permissions'])

    def test_directional_context_binding(self):
        with TemporaryDirectory() as tmp:
            g,c,m=[Path(tmp)/k for k in ('graph','controls','flow')]
            g.write_bytes(encode(dict(nodes={'n':dict(kind='junction'),'b':dict(kind='possible')},
                       arms={'u':dict(node='n'),'x':dict(node='b')})))
            c.write_bytes(b'controls')
            signals=dict(schema=1,inputs=dict(graph=file_digest(g),controls=file_digest(c)),
                         arms={'u':dict(node='n',complete=False,status='no_matched_signal',provisional=False)})
            network=dict(schema=1,graph_sha256=file_digest(g),release_authorized=False,arms={
                'u':dict(node='n',edit_timestamp='2026-03-01T00:00:00Z',status='matched'),
                'x':dict(node='b',status='topology_hold')})
            m.write_bytes(encode(dict(schema=1,release_authorized=False,signals=signals,network=network)))
            k=file_digest(m)
            records=flow.bind(g,c,m,k,date(2025,3,1))
            self.assertEqual(set(records),{'u'})
            self.assertEqual(records['u']['external']['status'],'later_than_analysis')
            with self.assertRaises(ValueError):flow.bind(g,c,m,None,date.today())
            m.write_bytes(b'changed')
            with self.assertRaises(ValueError):flow.bind(g,c,m,k,date.today())

    def test_held_out_station_agreement(self):
        a=leg()
        ref={'s':dict(sha256='1',bearings={'A':0},arms={'A':[[True,True,275],[False,True,275]]})}
        record=dict(arms=[a],source=dict(intensity=dict(sha256='1')),entities=[stop()],center=[0,0])
        result=compare({'s':record},ref)
        self.assertEqual(result['bars']['counts']['unknown'],1)
        self.assertEqual(result['limit']['median_station_error_ft'],0)
        self.assertEqual(compare({},ref)['limit']['counts']['missing'],1)
        ref['s']['bearings']['A']=10
        with self.assertRaises(ValueError):compare({'s':record},ref)

    def test_interval_gap_stays_empty(self):
        t=track('tr',0)
        t['samples'].pop(4)
        splits=list(strips(t))
        self.assertEqual([len(x) for x in splits],[4,4])
        rec=dict(center=[6420000,1840000],arms=[leg()],flow={'A':dict(tracks=[t],control={'basis':'unknown'})})
        arr=collection({'s':rec})
        self.assertFalse(arr['release_authorized'])
        self.assertEqual(len(arr['features']),2)
        self.assertAlmostEqual(sum(x['properties']['area_ft2'] for x in arr['features']),120.)
        json.dumps(arr,allow_nan=False)

    def test_oneway_is_not_a_blanket_carriageway_assignment(self):
        a=leg('unknown',inbound=False,outbound=True,lanes_out=3)
        tr=[track(str(k),10*k) for k in range(-2,3)]
        flow._attach(a,dict(center=[0,0]),[],tr,flow._control(a))
        self.assertTrue(all(t['direction']=='unknown' for t in tr))

    def test_turn_label_stays_with_paired_stations(self):
        t=track('b',-5)
        t['turn_cue']=dict(stations_ft=[56,58,60,62],tag='left')
        record=dict(center=[6420000,1840000],arms=[leg()],flow={'A':dict(tracks=[t],control={'basis':'unknown'})})
        props=[f['properties'] for f in collection({'s':record})['features']]
        self.assertEqual([(p['start_ft'],p['end_ft'],p['turn_cue']) for p in props],
                         [(52,56,None),(56,62,'left'),(62,68,None)])
        self.assertEqual(sum(p['area_ft2'] for p in props),160.)

    def test_arrow_overrides_disagreeing_turn_slot(self):
        a=leg('stop',inbound=True,lanes_in=1,turns_in=['left'])
        tr=track('b',-5)
        tr['flags']=[]
        traces={'A':dict(tracks=[tr])}
        e=dict(arm='A',family='arrow',status='reconstructed',station_ft=56,offset_ft=-5,
               flags=[],heading_deg=180,id='a',arrow_kind='right')
        result=flow.resolve(dict(arms=[a]),traces,{'A':dict(receiving_legs={})},[e])
        self.assertIn('arrow_and_turn_record_disagree',result['A']['conflicts'])
        self.assertIsNone(tr['turn_cue'])
