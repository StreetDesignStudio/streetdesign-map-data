"""Run the full physical cuts -> lane track -> flow -> storage join."""
from copy import deepcopy
import json
import unittest
from paint_tracks import track
from paint_flow import resolve
from paint_storage import analyze


def stroke(name,*points):
    return dict(id=name,group=name,arm='A',family='longitudinal',status='reconstructed',
                station_ft=[points[0][1],points[-1][1]],geometry=dict(type='LineString',coordinates=points))


class Storage(unittest.TestCase):
    def setUp(self):
        self.sections=[dict(station_ft=s,intervals_ft=[[-30,30]]) for s in range(0,170,5)]
        self.arm=dict(id='A',outbound_deg=0,control='stop')
        self.scene=dict(center=[0,0],arms=[self.arm],roads={'arms':{'A':dict(sections=self.sections)}})
        self.a=stroke('a',(-15,20),(-15,145))
        self.b=stroke('b',(-5,20),(-5,80),(-15,130))
        self.arrow=dict(id='arr',arm='A',family='arrow',arrow_kind='left',heading_deg=180,
                        station_ft=50,offset_ft=-10,flags=[],status='reconstructed')
        self.stop=dict(id='s',arm='A',family='limit_line',status='reconstructed',
                    geometry=dict(type='Polygon',coordinates=[[[-16,19],[-4,19],[-4,21],[-16,21],[-16,19]]]))

    def evaluate(self,*entities,end=None):
        traces=track(self.scene,{},entities)
        flow=resolve(self.scene,traces,{'A':dict(receiving_legs={})},entities)
        if end:
            t=flow['A']['tracks'][0]
            t['samples']=[x for x in t['samples'] if x[0]<=end]
        before=deepcopy((self.scene,entities,flow))
        r=analyze(self.scene,entities,flow)['A']
        self.assertEqual(before,(self.scene,entities,flow))
        self.assertEqual(r,analyze(self.scene,list(reversed(entities)),flow)['A'])
        json.dumps(r,allow_nan=False)
        for name in ('tapers','pockets','open_turn_bands'):
            for row in r[name]:
                self.assertFalse(row['release_authorized'])
                self.assertTrue(row['groups'] and row['alternatives'])
        return r

    def test_measured_width_break_and_physical_tip(self):
        r=self.evaluate(self.a,self.b,self.arrow,self.stop,end=88)
        t,=r['tapers']; p,=r['pockets']
        self.assertEqual(t['station_ft'],[80,130])
        self.assertTrue(t['tip_observed'])
        self.assertEqual(p['station_ft'],[20,80])
        self.assertEqual(p['storage_ft'],60)
        self.assertEqual((p['movement'],p['arrow_ids'],p['limit_id']),('left',['arr'],'s'))

    def test_separate_tail_without_filling_gap(self):
        b=stroke('b',(-5,20),(-5,80),(-7,90))
        c=stroke('c',(-9,100),(-15,130))
        r=self.evaluate(self.a,b,c,self.arrow,self.stop,end=90)
        t,=r['tapers']
        self.assertEqual(t['groups'],['a','b','c'])
        self.assertEqual(t['intervals_ft'],[[80,90],[100,130]])
        self.assertEqual(t['observed_taper_ft'],40)
        self.assertTrue(t['tip_observed'])
        self.assertIsNone(r['pockets'][0]['storage_ft'])

    def test_no_cue_or_mixed_cue_cannot_establish_turn(self):
        for arrows in ([],[dict(self.arrow,arrow_kind='through-left')],[dict(self.arrow,heading_deg=0)]):
            r=self.evaluate(self.a,self.b,self.stop,*arrows)
            self.assertTrue(r['tapers'])
            self.assertFalse(r['pockets'] or r['open_turn_bands'])

    def test_partial_and_conflicting_anchors(self):
        for stops in ([],[self.stop,dict(self.stop,id='s2')],[dict(self.stop,status='unresolved')]):
            p,=self.evaluate(self.a,self.b,self.arrow,*stops)['pockets']
            self.assertIsNone(p['storage_ft'])
            self.assertEqual(p['observed_band_ft'],60)
        self.arm['external']=dict(status='matched',way_id=5,turns_in=['left'],lanes_in=1)
        p,=self.evaluate(self.a,self.b,self.stop)['pockets']
        self.assertEqual(p['way_id'],5)
        self.assertIsNone(p['storage_ft'])

    def test_shift_jump_and_unbounded_turn_band(self):
        r=self.evaluate(stroke('a',(-15,20),(-20,130)),stroke('b',(-5,20),(-10,130)))
        self.assertFalse(r['tapers'])
        r=self.evaluate(self.a,stroke('b',(-5,20),(-5,80)),stroke('c',(-12,94),(-12,130)),self.arrow)
        self.assertFalse(r['tapers'] or r['pockets'])
        self.assertIsNone(r['open_turn_bands'][0]['storage_ft'])

    def test_opening_veto_and_missing_openings(self):
        for s in self.sections:
            if s['station_ft']==95:s['intervals_ft']=[[-30,-14],[-6,30]]
        r=self.evaluate(self.a,self.b,self.arrow,self.stop)
        self.assertFalse(r['pockets'])
        self.sections.clear()
        p,=self.evaluate(self.a,self.b,self.arrow,self.stop)['pockets']
        self.assertIn('opening_unresolved',p['flags'])
        self.assertIsNone(p['storage_ft'])

    def test_skew_limit_uses_lane_intercept_and_defers_unresolved_tip(self):
        stop=dict(self.stop,geometry=dict(type='LineString',coordinates=[[-18,18],[10,25]]))
        p,=self.evaluate(self.a,self.b,self.arrow,stop)['pockets']
        self.assertEqual(p['limit_station_ft'],20)
        self.assertEqual(p['storage_ft'],60)
        b=stroke('b',(-5,20),(-5,80),(-7,90))
        c=dict(stroke('c',(-7.4,92),(-15,130)),status='unresolved')
        p,=self.evaluate(self.a,b,c,self.arrow,stop,end=90)['pockets']
        self.assertIn('boundary_unresolved',p['flags'])
        self.assertIsNone(p['storage_ft'])

    def test_channelization_never_grounds_storage(self):
        hatch=dict(id='h',family='channelization',arm='A',status='reconstructed',
                   geometry=dict(type='LineString',coordinates=[[-14,94],[-9,96]]))
        r=self.evaluate(self.a,self.b,self.arrow,self.stop,hatch,end=86)
        self.assertFalse(r['pockets'])

    def test_offgrid_stroke_endpoint_and_crossing(self):
        b=stroke('b',(-5,20),(-5,80),(-15,129.25))
        r=self.evaluate(self.a,b,self.arrow,self.stop)
        self.assertEqual(r['tapers'][0]['station_ft'],[80,129.25])
        self.assertEqual(r['pockets'][0]['storage_ft'],60)
        crossing=stroke('b',(-5,20),(-5,80),(-16,135))
        r=self.evaluate(self.a,crossing,self.arrow,self.stop)
        self.assertFalse(r['tapers'][0]['tip_observed'])
        self.assertIsNone(r['pockets'][0]['storage_ft'])
