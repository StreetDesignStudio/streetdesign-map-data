"""Measured rows need parallel radiometric support and free pavement."""
import json
import unittest

import numpy as np
import shapely as sh
from shapely.geometry import shape
from test_paint_curb_ties import road
from test_paint_stop_context import marking
from paint_stop_crossing import recover


def scene():
    sc,es=road(angle=0.)
    y,x=np.mgrid[130:-131:-1,-130:131]*.4
    mask=(y>12)&(y<26)&(abs((x+2.5)%5.-2.5)<1.2)&(abs(x)<=17)
    sc['intensity'][mask]=.95
    return sc,es[:1]


class StopAnchor(unittest.TestCase):
    def test_measure_and_own_once(self):
        sc,es=scene()
        bars,log=recover(sc,es)
        self.assertEqual(len(bars),7)
        self.assertEqual(len(log),1)
        self.assertAlmostEqual(bars[0]['pitch_ft'],5.,delta=.1)
        self.assertTrue(all(b['stop_crossing']['stop_id']=='S' and
                            b['status']=='unresolved' and not b['release_authorized'] for b in bars))
        self.assertFalse(recover(sc,es+bars)[0])
        json.dumps([bars,log],allow_nan=False)

    def test_no_paint_no_row(self):
        sc,es=road(angle=0.)
        self.assertFalse(recover(sc,es[:1])[0])

    def test_other_arm_and_land_prohibit_overlay(self):
        sc,es=scene()
        e=marking('conflict','crosswalk_bar',sh.box(-1,14,1,24))
        e['arm']='B'
        self.assertFalse(recover(sc,es+[e])[0])
        sc['raw_road_context'][0]['sidewalk']=shape(e['geometry'])
        self.assertFalse(recover(sc,es)[0])

    def test_no_phantom_interior_slot(self):
        sc,es=scene()
        sc['intensity'][:,125:136]=.1
        self.assertFalse(recover(sc,es)[0])
