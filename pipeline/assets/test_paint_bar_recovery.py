"""Suppressed predictions, missing paint and blind pixels are different tests."""
from copy import deepcopy
import json
import unittest

import numpy as np
from shapely.geometry import shape

from test_paint_crossings import scene
from paint_crossings import detect as initial
from paint_bar_recovery import detect


def stripe_row(bearing=36,slope=.32):
    sample,q,s=scene(bearing=bearing,slope=slope,edges=False,limit=False,noise=.02)
    axis=np.array([np.cos(np.radians(bearing)),-np.sin(np.radians(bearing))])
    def across(row):
        return np.mean(row['geometry']['coordinates'][0][:-1],axis=0)@axis
    return sample,q,s,sorted(initial(sample),key=across)


class Recovery(unittest.TestCase):
    def test_terminal_pair_multiple_rotations(self):
        for angle,slope in [(36,.32),(0,-.35),(195,.1)]:
            sample,_,_,rows=stripe_row(angle,slope)
            self.assertEqual(len(rows),9)
            prior=deepcopy(rows[:-2])
            events=detect(sample,prior)
            self.assertEqual(len(events),2)
            self.assertEqual(prior,rows[:-2])
            self.assertFalse(detect(sample,prior+events))
            json.dumps(events,allow_nan=False)
            for bar,ref in zip(events,rows[-2:]):
                self.assertIn('arm_assignment_needs_review',bar['flags'])
                self.assertFalse(bar['release_authorized'])
                self.assertAlmostEqual(bar['pitch_ft'],5.6,delta=.25)
                self.assertAlmostEqual(bar['length_ft'],12,delta=.7)
                self.assertAlmostEqual(bar['width_ft'],2,delta=.3)
                poly=shape(bar['geometry'])
                self.assertLess(poly.centroid.distance(shape(ref['geometry']).centroid),.4)
                self.assertTrue(poly.is_valid)
                self.assertAlmostEqual(poly.area,bar['width_ft']*bar['length_ft'],delta=.03)

    def test_occlusion_is_not_repetition(self):
        sample,q,s,rows=stripe_row()
        partial=rows[:4]+rows[5:]
        self.assertEqual(len(detect(sample,partial)),1)
        sample['valid'][(abs(q)<3)&(abs(s-35)<1)]=False
        self.assertFalse(detect(sample,partial))

    def test_missing_paint_and_single_terminal_are_not_reconstructed(self):
        sample,q,s,rows=stripe_row()
        self.assertFalse(detect(sample,rows[:-1]))
        sample['intensity'][(abs(q)<2)&(abs(s-35)<8)]=.23
        self.assertFalse(detect(sample,rows[:4]+rows[5:]))
        self.assertFalse(detect(sample,rows[:3]))

    def test_competing_footprint_veto(self):
        sample,_,_,rows=stripe_row()
        existing=deepcopy(rows)
        existing[4]['family']='limit_line'
        self.assertFalse(detect(sample,existing))

    def test_clip_does_not_override_sensor_or_reassign_road(self):
        sample,q,_,rows=stripe_row()
        sample['pavement'] &= q<14.
        mask=sample['pavement'].copy()
        recovered=detect(sample,rows[:-2])
        self.assertEqual(len(recovered),2)
        self.assertTrue(all('curb_mask_conflict' in bar['flags'] for bar in recovered))
        self.assertTrue(np.array_equal(mask,sample['pavement']))
        sample['valid'] &= mask
        self.assertFalse(detect(sample,rows[:-2]))


if __name__=='__main__':
    unittest.main()
