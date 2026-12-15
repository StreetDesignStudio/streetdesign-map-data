"""Synthetic independent fixtures for the residual crossing detector."""
import copy
import json
import unittest

import numpy as np
from shapely.geometry import shape

from paint_residual_crossings import detect


def fixture(slots=(-2,-1,0,1,2), station=53., offset=6., angle=24., heading=10.,
            pitch=5.25, length=13.,width=2.35):
    y,x=np.mgrid[400:-401:-1,-400:401]*.4
    b=np.radians(heading)
    x=x-station*np.sin(b)-offset*np.cos(b)
    y=y-station*np.cos(b)+offset*np.sin(b)
    a=np.radians(angle)
    q=x*np.cos(a)-y*np.sin(a)
    s=x*np.sin(a)+y*np.cos(a)
    paint=np.zeros_like(q,bool)
    for k in slots:
        paint|=(abs(q-k*pitch)<width*.5)&(abs(s-k*.9)<length*.5)
    intensity=.26+.7*paint+np.random.default_rng(921).normal(0,.04,q.shape)
    return dict(arms=[dict(id='approach',outbound_deg=heading)], center=[6450000.,1850000.],
                step=.4, intensity=np.clip(intensity,0.,1.).astype('f'),
                pavement=np.ones_like(q,bool),valid=np.ones_like(q,bool))


class ResidualTests(unittest.TestCase):
    def test_skewed(self):
        for a in (24.,-5.,195.):
            sample=fixture(angle=a)
            rows=detect(sample,[])
            self.assertEqual(len(rows),5)
            self.assertEqual(len({r['group'] for r in rows}),1)
            json.dumps(rows,allow_nan=False)
            for row in rows:
                self.assertTrue(shape(row['geometry']).is_valid)
                self.assertAlmostEqual(row['pitch_ft'],5.25,delta=.28)
                self.assertAlmostEqual(row['length_ft'],13.,delta=.7)
                self.assertAlmostEqual(row['width_ft'],2.35,delta=.5)
                self.assertEqual(row['arm'],'approach')
                self.assertIn('arm_assignment_needs_review',row['flags'])
                self.assertNotIn('direction',row)

    def test_saturated_raster(self):
        sample=fixture()
        sample['raw']=(45000+sample['intensity']*14500).astype('uint16')
        sample['intensity'][:]=1.
        self.assertEqual(len(detect(sample,[])),5)

    def test_no_unsupported_bridge(self):
        rows=detect(fixture(slots=[-2,-1,2,3]),[])
        self.assertEqual(len(rows),4)
        self.assertTrue(all(r['pitch_samples']==2 for r in rows))

    def test_isolated_pair_or_road_noise(self):
        for slots in ([],[0],[-1,0]):
            self.assertEqual(detect(fixture(slots=slots),[]),[])

    def test_duplicate_and_mutation(self):
        sample=fixture()
        rows=detect(sample,[])
        copy_rows=copy.deepcopy(rows)
        self.assertEqual(detect(sample,rows),[])
        self.assertEqual(rows,copy_rows)

    def test_partial_and_ambiguous(self):
        sample=fixture()
        row=detect(sample,[])[0]
        self.assertEqual(detect(sample,[row]),[])
        sample['arms'].append(dict(id='fork',outbound_deg=22.))
        self.assertEqual(detect(sample,[]),[])

    def test_reject_out_of_bounds(self):
        for scene in [fixture(offset=45),fixture(station=120),fixture(angle=84)]:
            self.assertEqual(detect(scene,[]),[])
        for field in ('valid','pavement'):
            scene=fixture()
            scene[field][:]=False
            self.assertEqual(detect(scene,[]),[])



class ExclusiveFits(unittest.TestCase):
    def test_bar_and_longitudinal_must_not_share_a_stroke(self):
        from paint_residual_crossings import competing
        bars=[dict(family='crosswalk_bar',group='one',
            geometry=dict(type='Polygon',coordinates=[[[x,0],[x+2,0],[x+2,15],[x,15],[x,0]]]))
              for x in (0,4,8,12)]
        def line(a,b):
            return dict(family='longitudinal',geometry=dict(type='LineString',coordinates=[a,b]))
        rows=[line([1,-4],[1,19]),line([0,8],[15,8]),line([12,14],[12,17])]
        conflicts=competing(rows,bars)
        self.assertEqual(len(conflicts),1)
        self.assertEqual(conflicts[0]['inside_ft'],15)
        self.assertEqual(conflicts[0]['prior'],rows[0])
        self.assertFalse(conflicts[0]['release_authorized'])

if __name__=='__main__':
    unittest.main()
