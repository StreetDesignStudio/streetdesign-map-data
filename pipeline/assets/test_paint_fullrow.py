"""Exercise missing rows under saturated pavement and displaced arm bearing."""
import json
import unittest
import numpy as np
from shapely.geometry import shape

from paint_fullrow import detect
from test_paint_crossings import scene


def fixture(angle=0,bars=range(-4,5)):
    sc,q,s=scene(bearing=30,slope=-.3,edges=False,limit=False,bars=bars,noise=.02)
    sc['raw']=46000+sc['intensity']*10000
    sc['intensity']=np.clip((sc['raw']-26000)/21000,0,1)
    sc['arms'][0]['outbound_deg']+=angle
    return sc,q,s


class MissingRow(unittest.TestCase):
    def test_skew_and_clipping(self):
        sc,q,s=fixture(27)
        self.assertEqual(float(sc['intensity'].min()),1.)
        out=detect(sc,[])
        self.assertEqual(len(out),9)
        for bar in out:
            self.assertFalse(bar['release_authorized'])
            self.assertIn('whole_row_recovery',bar['flags'])
            self.assertEqual(bar['status'],'unresolved')
            self.assertAlmostEqual(bar['pitch_ft'],5.6,delta=.35)
        json.dumps(out,allow_nan=False)
        self.assertEqual(detect(sc,out),[])
    def test_existing_across_arms(self):
        sc,q,s=fixture()
        initial=detect(sc,[])
        self.assertEqual(len(initial),9)
        aliased=[dict(e,arm='neighbor') for e in initial]
        self.assertEqual(detect(sc,aliased),[])
        # An existing limit stripe may conflict with a portion of the row.
        obstacle=dict(initial[4],family='limit_line')
        out=detect(sc,[obstacle])
        for e in out:self.assertTrue(shape(e['geometry']).disjoint(shape(obstacle['geometry'])))
    def test_blank_and_missing_return(self):
        sc,q,s=fixture()
        sc['raw'][:]=46000
        self.assertFalse(detect(sc,[]))
        sc,q,s=fixture()
        sc['valid'][:]=False
        self.assertFalse(detect(sc,[]))
        sc,q,s=fixture()
        sc['pavement'][:]=False
        self.assertFalse(detect(sc,[]))
    def test_no_imputation(self):
        sc,q,s=fixture(bars=[-4,-3,-2,-1,1,2,3,4])
        out=detect(sc,[])
        self.assertEqual(len(out),8)
        lateral=np.array([np.cos(np.radians(30)),-np.sin(np.radians(30))])
        for e in out:
            center=np.mean(e['geometry']['coordinates'][0][:4],axis=0)
            self.assertGreater(abs((center-sc['center'])@lateral),4)
