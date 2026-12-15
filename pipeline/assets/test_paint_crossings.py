"""Synthetic radiometric fixtures with known survey-foot geometry.

Frozen pre-channel baseline, calibrated development imagery
  Initial 12 scenes: 380 bars, 20 transverse edges and 34 limit-line candidates.
  Eight transfer scenes: 55 bars, four edges and four limit-line candidates.
These are detector counts. They do not establish field accuracy.
"""
import json
import unittest

import numpy as np
from shapely.geometry import shape

from paint_crossings import detect


def scene(bearing=36., slope=.1, edges=True, limit=True, bars=range(-4,5),
          pitch=5.6, width=2., noise=.055):
    d=.4
    y,x=np.mgrid[400:-401:-1,-400:401]*d
    b=np.radians(bearing)
    q=x*np.cos(b)-y*np.sin(b)
    s=x*np.sin(b)+y*np.cos(b)-q*slope
    paint=np.zeros_like(x,bool)
    for i in bars:
        paint |= (abs(s-35)<=6)&(abs(q-i*pitch)<=width/2)
    if edges:
        paint |= (abs(abs(s-35)-6)<.6)&(abs(q)<25)
    if limit:
        paint |= (abs(s-47)<.8)&(q> -21)&(q< -1)
    background=.22+np.random.default_rng(275).normal(0,noise,x.shape)
    intensity=np.clip(background+.73*paint,0.,1.).astype(np.float32)
    return dict(id='synthetic',arms=[dict(id='A',street='A',outbound_deg=bearing)],
                intensity=intensity,valid=np.ones_like(x,bool),pavement=abs(q)<30,
                center=[6300000.,1900000.],step=d),q,s


class CrossingTests(unittest.TestCase):
    def test_oblique(self):
        for azimuth in (0,37,221):
            with self.subTest(azimuth=azimuth):
                sample,_,_=scene(bearing=azimuth)
                entities = detect(sample)
                json.dumps(entities,allow_nan=False)
                bars=[e for e in entities if e['family']=='crosswalk_bar']
                edges=[e for e in entities if e['family']=='crosswalk_edge']
                stops=[e for e in entities if e['family']=='limit_line']
                self.assertEqual([len(bars),len(edges),len(stops)],[9,2,1])
                for e in entities:
                    g=shape(e['geometry'])
                    self.assertTrue(g.is_valid and g.exterior.is_closed)
                    self.assertAlmostEqual(g.area,e['length_ft']*e['width_ft'],delta=.1)
                    self.assertEqual(e['color'],'unknown')
                for bar in bars:
                    self.assertEqual(bar['pattern'],'bars_and_paired_edges')
                    self.assertAlmostEqual(bar['pitch_ft'],5.6,delta=.25)
                    self.assertAlmostEqual(bar['width_ft'],2.,delta=.52)
                    self.assertAlmostEqual(bar['length_ft'],10.8,delta=.95)
                c=shape(bars[4]['geometry']).centroid
                expected=np.array(sample['center'])+35*np.array([np.sin(np.radians(azimuth)),
                                                                 np.cos(np.radians(azimuth))])
                self.assertLess(np.linalg.norm([c.x,c.y]-expected),.6)
                self.assertAlmostEqual(stops[0]['length_ft'],20,delta=1.5)

    def test_irregular_gaps(self):
        sample,_,_=scene(bearing=274,slope=-.15,pitch=4.8,bars=[-4,-3,-2,-1,1,2,3,4],
                         edges=False,limit=False)
        result=detect(sample)
        self.assertEqual(len(result),8)
        for e in result:
            self.assertEqual(e['pattern'],'repeated_bars')
            self.assertAlmostEqual(e['pitch_ft'],4.8,delta=.28)

    def test_paired_without_bars(self):
        sample,_,_=scene(bars=[],bearing=22,slope=-.25)
        result=detect(sample)
        self.assertEqual([e['family'] for e in result],['crosswalk_edge']*2+['limit_line'])

    def test_no_associated_crossing(self):
        for bars in ([],[-1,0,1]):
            sample,_,_=scene(bars=bars,edges=False)
            self.assertEqual(detect(sample),[])

    def test_unsupported(self):
        for field in ('valid','pavement'):
            sample,_,_=scene()
            sample[field][:]=False
            self.assertEqual(detect(sample),[])

    def test_masked_slot_is_not_interpolated(self):
        for field in ('valid','pavement'):
            sample,q,_=scene(edges=False,limit=False)
            sample[field] &= abs(q)>2.5
            result=detect(sample)
            self.assertEqual(len(result),8)
            self.assertTrue(all(e['family']=='crosswalk_bar' for e in result))

    def test_sensitivity_to_size_and_skew(self):
        for pitch,width,slope in [(4.2,1.5,-.31),(5.7,2.,0),(7.2,2.8,.30)]:
            sample,_,_=scene(pitch=pitch,slope=slope,bearing=130,
                             bars=range(-3,4),width=width,noise=.08)
            result=detect(sample)
            bars=[e for e in result if e['family']=='crosswalk_bar']
            self.assertEqual(len(bars),7)
            for bar in bars:
                self.assertAlmostEqual(bar['pitch_ft'],pitch,delta=.3)
                self.assertAlmostEqual(bar['width_ft'],width,delta=.4)
                for edge in result:
                    if edge['family']=='crosswalk_edge':
                        self.assertLess(shape(bar['geometry']).intersection(
                            shape(edge['geometry'])).area,1e-5)

    def test_split_graph_preserves_one_group(self):
        sample,_,_=scene(bearing=0,edges=False,limit=False,bars=range(-5,6),
                         pitch=4.8,slope=-.25)
        sample['arms']=[dict(id=f'a{i}',outbound_deg=b,street='A')
                        for i,b in enumerate((338,22,90,180,270))]
        result=detect(sample)
        self.assertEqual(len(result),11)
        self.assertEqual(len({e['group'] for e in result}),1)
        self.assertEqual({e['arm'] for e in result},{'a0','a1'})
        self.assertEqual(len({shape(e['geometry']).wkb for e in result}),11)

    def test_duplicate_graph_arm_does_not_duplicate_bars(self):
        sample,_,_=scene(edges=False,limit=False)
        sample['arms'].append(dict(sample['arms'][0],id='B'))
        result=detect(sample)
        self.assertEqual(len(result),9)
        self.assertEqual({e['arm'] for e in result},{'A'})

    def test_perpendicular_channel_strokes_remain_unique(self):
        sample,q,s=scene(bearing=0,slope=0,edges=False,limit=False,bars=[])
        sample['pavement'][:]=True
        for offset in (-7.5,-2.5,2.5,7.5):
            sample['intensity'][(abs(q)<7)&(abs(s+68-offset)<1.2)]=.98
        sample['arms']=[dict(id=f'a{i}',outbound_deg=b,street='A')
                        for i,b in enumerate((0,75,180,240,290))]
        result=detect(sample)
        self.assertEqual(len(result),4)
        self.assertEqual({e['family'] for e in result},{'crosswalk_bar'})
        self.assertTrue(all('arm_assignment_needs_review' in e['flags'] for e in result))

    def test_blank_and_sparse_noise(self):
        sample,_,_=scene(edges=False,limit=False,bars=[],noise=.16)
        self.assertEqual(detect(sample),[])
        sample['intensity'][:]=.75
        self.assertEqual(detect(sample),[])


class RetryTests(unittest.TestCase):
    def test_clip_rotated_retry_to_measured_faces(self):
        from paint_crossings import _edge_retry, _arm, _Frame
        sample,_,_=scene(bearing=30,slope=-.32)
        arm=sample['arms'][0]
        rows=_arm(_Frame(sample,arm))
        edges=[e for e in rows if e['family']=='crosswalk_edge']
        self.assertEqual(len(edges),2)
        self.assertEqual(_edge_retry(sample,arm,rows),[])
        self.assertEqual(_edge_retry(sample,arm,edges[:1]),[])
        bars=_edge_retry(sample,arm,edges)
        self.assertEqual(len(bars),9)
        for bar in bars:
            for edge in edges:
                self.assertLess(shape(bar['geometry']).intersection(shape(edge['geometry'])).area,1.e-5)
        blank,_,_=scene(bearing=30,slope=-.32,bars=[])
        self.assertEqual(_edge_retry(blank,arm,edges),[])


if __name__=='__main__':
    unittest.main()
