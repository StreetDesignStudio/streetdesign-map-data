import unittest
from types import SimpleNamespace
import numpy as np
from shapely.geometry import LineString, mapping, box
import paint_linked_rows as model

class JointCrossingTests(unittest.TestCase):
    def samples(self):
        return [dict(q=i*5+.10*(-1)**i,lo=20+i,hi=31+i,width=2.1,
                 tilt=.03,contrast=.48,coverage=.92) for i in range(10) if i!=5]

    def test_missing_is_not_filled(self):
        positions,pitch,width,slope,a,b=model._fit(self.samples())
        self.assertEqual(len(positions),9)
        self.assertAlmostEqual(pitch,5,delta=.05)
        self.assertAlmostEqual(positions[5]-positions[4],10,delta=.1)
        self.assertAlmostEqual(b-a,11,delta=.1)
        self.assertAlmostEqual(slope,.2,delta=.01)

    def test_coverage_and_contrast(self):
        for k,value in [('contrast',.06),('width',5.),('coverage',.45),('q',21.2)]:
            s=self.samples()
            s[3][k]=value
            self.assertIsNone(model._fit(s))
        self.assertIsNone(model._fit(self.samples()[:4]))

    def test_displacement_requires_short_matching_fragment(self):
        poly=box(0,-1,14,1)
        f=SimpleNamespace(u=np.array([1,0]))
        def allowed(end=(14,0),**options):
            e=dict(family='longitudinal',status='unresolved',pattern='solid',
                   geometry=mapping(LineString([(0,0),end])))
            return model._fragment({**e,**options},f,poly)
        self.assertTrue(allowed())
        self.assertFalse(allowed((32,0)))
        self.assertFalse(allowed((0,12)))
        self.assertFalse(allowed(status='verified'))
        self.assertFalse(allowed(release_authorized=True))
        self.assertFalse(allowed(pattern='broken'))
        self.assertFalse(allowed(family='limit_line'))
