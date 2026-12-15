"""Orthogonal and skew synthetic roads. No surveyed or named locations."""
import json
import unittest

import numpy as np
from scipy import ndimage as ndi

from paint_lines import detect


def scene(degrees=0):
    y,x=np.indices((801,801))
    x,y=(x-400)*.4,(400-y)*.4
    a=np.radians(degrees)
    s,t=x*np.sin(a)+y*np.cos(a),x*np.cos(a)-y*np.sin(a)
    data=dict(intensity=np.full(x.shape,.2,np.float32),valid=np.ones_like(x,bool),
              pavement=abs(t)<28,center=[6400000.,1800000.],step=.4,
              id='J',arms=[dict(id='A',outbound_deg=degrees,control='unknown',street='a')],
              roads={'arms':{'A':dict(width_ft=56)}})
    def mark(offset,start=24,end=146,width=.67):
        data['intensity'][(s>=start)&(s<=end)&(abs(t-offset)<=width/2)]=.95
    return data,s,t,mark


class PaintLines(unittest.TestCase):
    def test_double_broken_and_no_paint_across_gaps(self):
        data,s,t,mark=scene()
        mark(-.8)
        mark(.8)
        for start in (28,68,108):
            mark(11,start,start+10)
        lines,ops=detect(data,[])
        self.assertEqual(len(lines),5)
        self.assertEqual([r['pattern'] for r in lines].count('double'),2)
        broken=[r for r in lines if r['pattern']=='broken']
        self.assertEqual(len({r['group'] for r in broken}),1)
        self.assertAlmostEqual(broken[0]['gap_to_next_ft'],30,delta=2)
        self.assertIsNone(broken[-1]['gap_to_next_ft'])
        for row in broken:
            self.assertAlmostEqual(row['length_ft'],10,delta=2)
            self.assertAlmostEqual(row['geometry']['coordinates'][0][0],6400011,delta=.3)
        self.assertEqual(len(ops['A']['lane_bands']),1)
        self.assertAlmostEqual(ops['A']['lane_bands'][0]['width_ft'],11,delta=.3)
        self.assertIsNone(ops['A']['lane_count'])
        json.dumps([lines,ops],allow_nan=False)

    def test_combination_and_component_direction(self):
        data,s,t,mark=scene(35)
        mark(-.8)
        for start in (28,68,108):
            mark(.8,start,start+10)
        lines,ops=detect(data,[])
        self.assertEqual({r['pattern'] for r in lines},{'combination'})
        self.assertEqual({(r['component'],r['component_pattern']) for r in lines},
                         {(0,'solid'),(1,'broken')})

    def test_gaps_in_sensor_are_not_dash_patterns(self):
        data,s,t,mark=scene()
        mark(0)
        data['valid'] &= ((s%40)<10)
        lines,ops=detect(data,[])
        self.assertFalse(lines)
        self.assertIn('no_supported_lane_band',ops['A']['flags'])

    def test_crossing_and_nonpavement_are_excluded(self):
        data,s,t,mark=scene()
        mark(0,27,50)
        mark(-29)
        cross=dict(geometry=dict(type='Polygon',coordinates=[[[6399996,1800020],[6400004,1800020],
                   [6400004,1800055],[6399996,1800055],[6399996,1800020]]]))
        self.assertFalse(detect(data,[cross])[0])

    def test_control_contributes_context_without_authorizing_turn(self):
        data,s,t,mark=scene(90)
        data['arms'][0]['control']='signal_context'
        mark(-12,26,126)
        mark(-1-np.maximum(0,s-66)*.14,26,126)
        lines,ops=detect(data,[])
        self.assertEqual(len(lines),2)
        self.assertEqual(len(ops['A']['pockets']),1)
        self.assertEqual(ops['A']['control'],'signal_context')
        self.assertIsNone(ops['A']['pockets'][0]['movement'])
        self.assertEqual(ops['A']['tapers'][0]['change'],'narrows_outward')

    def test_parallel_lateral_shift_is_not_turn_storage(self):
        data,s,t,mark=scene(21)
        for offset in (-11,0,11):
            mark(offset+.065*s)
        data['intensity']=ndi.gaussian_filter(data['intensity'],.7)
        data['intensity']+=np.random.default_rng(81).normal(0,.025,s.shape)
        lines,ops=detect(data,[])
        self.assertEqual(len(lines),3)
        self.assertEqual(len(ops['A']['lane_bands']),2)
        self.assertFalse(ops['A']['tapers'])
        self.assertFalse(ops['A']['pockets'])

    def test_hatching_suppresses_lane_band(self):
        data,s,t,mark=scene()
        mark(-6)
        mark(6)
        for start in (46,62,78,94):
            mark(s-start-4,start,start+8,.9)
        lines,ops=detect(data,[])
        self.assertEqual(sum(r['family']=='channelization' for r in lines),4)
        self.assertEqual(len(ops['A']['channelization']),1)
        self.assertFalse(any(b['station_ft'][0]<70<b['station_ft'][1] for b in ops['A']['lane_bands']))

    def test_median_and_line_cannot_form_a_pocket_or_lane(self):
        data,s,t,mark=scene()
        mark(-5)
        mark(5)
        data['pavement'] &= abs(t)>1
        lines,ops=detect(data,[])
        self.assertEqual(len(lines),2)
        self.assertFalse(ops['A']['lane_bands'])
        self.assertFalse(ops['A']['sections'])

    def test_signal_context_leaves_unseen_limit_line_open(self):
        data,s,t,mark=scene()
        data['arms'][0]['control']='signal_context'
        lines,ops=detect(data,[])
        self.assertFalse(lines)
        self.assertIn('controlled_movement_limit_line_search_open',ops['A']['flags'])

    def test_empty_pavement_and_ambiguous_bearings(self):
        data,s,t,mark=scene()
        mark(0)
        data['pavement'][:]=False
        self.assertFalse(detect(data,[])[0])
        data['pavement'][:]=True
        data['arms'].append(dict(data['arms'][0],id='B'))
        self.assertFalse(detect(data,[])[0])


class ObliqueDashes(unittest.TestCase):
    def test_bearing_from_paint(self):
        data,s,t,mark=scene(17)
        for start in (29,69,109):mark(-12+.123*s,start,start+10)
        lines,_=detect(data,[])
        self.assertEqual(len(lines),3)
        self.assertTrue(all(e['pattern']=='broken' and 'oblique_dash_chain' in e['flags']
                            and e['length_ft']<12 for e in lines))

    def test_no_links_across_missing_data_or_lateral_step(self):
        for step in [True,False]:
            data,s,t,mark=scene()
            for start in (29,69):
                mark((start-29)*.125 if step else -12+.125*s,start,start+10)
            if not step:data['valid'][(s>45)&(s<52)]=False
            self.assertFalse(detect(data,[])[0])


class IsolatedStroke(unittest.TestCase):
    def test_against_parallel_and_interrupted_alignment(self):
        data,s,t,mark=scene(23)
        mark(-11,20,150)
        mark(0,26,68)
        mark(0,88,98)
        lines,ops=detect(data,[])
        additions=[e for e in lines if e['pattern']=='isolated']
        self.assertEqual(len(additions),1)
        item=additions[0]
        self.assertIn('pattern_unresolved',item['flags'])
        self.assertIsNone(item['gap_to_next_ft'])
        self.assertAlmostEqual(item['station_ft'][0],88,delta=1.2)
        self.assertAlmostEqual(item['station_ft'][1],98,delta=1.2)
        self.assertLessEqual(item['confidence'],.58)
        self.assertFalse(any(a['station_ft'][0]<=80<=a['station_ft'][1] for a in ops['A']['lane_bands']))

    def test_no_support_no_stroke(self):
        for mode in ('alignment','neighbor','median','short','blocked','broad','between'):
            data,s,t,mark=scene()
            if mode!='neighbor':mark(-11,20,150)
            if mode!='alignment':mark(0,26,65)
            if mode=='median':data['pavement']&=abs(t+6)>1
            if mode=='blocked':data['valid']&=~((s>90)&(s<98)&(abs(t+7)<.6))
            if mode=='between':mark(-5.5,20,160)
            mark(0,88,93 if mode=='short' else 98,2.3 if mode=='broad' else .75)
            lines,_=detect(data,[])
            self.assertFalse([e for e in lines if e['pattern']=='isolated'],mode)


if __name__=='__main__':
    unittest.main()
