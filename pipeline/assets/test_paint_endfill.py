"""Observed tail recovery tests in 0.4 ft source cells."""
import unittest
from copy import deepcopy
import numpy as np
import shapely as sh
from paint_endfill import refine
from placement import digest


def setup(kind='limit_line'):
    yy,xx=np.mgrid[100:-101:-1,-100:101]*.4
    road=sh.box(-24,-39,24,39)
    scene=dict(id='junction',valid=np.ones_like(xx,bool),pavement=abs(xx)<24,center=[0.,0.],
               step=.4,arms=[dict(id='N',outbound_deg=0.)],roads=dict(geometry=sh.geometry.mapping(road),
               arms={'N':dict(center_right_ft=0.)},flags=[]))
    paint=(xx>-20)&(xx<16)&(abs(yy-20)<1.)
    scene['intensity']=np.where(paint,.97,.24).astype('f')
    row=dict(id='before',family=kind,arm='N',width_ft=2,length_ft=12,
             geometry=dict(type='Polygon',coordinates=[[[-14.,19.],[-2.,19.],[-2.,21.],[-14.,21.],[-14.,19.]]]))
    return scene,row


class MeasuredExtent(unittest.TestCase):
    def test_stop_before_curb_and_preserve_interior(self):
        scene,row=setup()
        original=deepcopy(row)
        item=refine(scene,[row])['before']
        self.assertEqual(row,original)
        a,b,c,d=sh.geometry.shape(item['geometry']).bounds
        self.assertAlmostEqual(a,-20,delta=.65)
        self.assertEqual((b,c,d),(19,-2,21))
        self.assertIn('observed_endfill',item['flags'])
        self.assertFalse(item['release_authorized'])
        self.assertEqual(item['status'],'unresolved')
        self.assertEqual(item['id'],digest(['junction','limit_line','N',item['geometry']])[:24])
        self.assertEqual(item['endfill']['prior_geometry'],original['geometry'])
        h=item['endfill']['ends'][0]
        self.assertAlmostEqual(h['curb_before_ft'],10)
        self.assertAlmostEqual(h['curb_after_ft'],4,delta=.65)
        self.assertFalse(refine(scene,[item]))

    def test_crossing_spans_two_sides_and_reversed_ring(self):
        scene,row=setup('crosswalk_edge')
        row['geometry']['coordinates'][0].reverse()
        item=refine(scene,[row])['before']
        a,b,c,d=sh.geometry.shape(item['geometry']).bounds
        self.assertAlmostEqual(a,-20,delta=.65)
        self.assertAlmostEqual(c,16,delta=.65)
        self.assertEqual(len(item['endfill']['ends']),2)

    def test_no_gap_filling_or_bright_plateau(self):
        for key in ['intensity','valid','pavement']:
            scene,row=setup()
            scene[key][:,60:65]=0
            self.assertFalse(refine(scene,[row]))
        scene,row=setup()
        scene['intensity'][:,:65]=.97
        self.assertFalse(refine(scene,[row]))
        scene,row=setup()
        scene['intensity'][:,:65]=.26
        self.assertFalse(refine(scene,[row]))

    def test_crossing_other_paint_and_curb_forbidden(self):
        scene,row=setup()
        line=dict(family='longitudinal',geometry={'type':'LineString','coordinates':[[-15,12],[-15,28]]})
        self.assertFalse(refine(scene,[row,line]))
        scene['roads']['geometry']=sh.geometry.mapping(sh.box(-17,0,5,25))
        item=refine(scene,[row])['before']
        self.assertGreater(sh.geometry.shape(item['geometry']).bounds[0],-17)
        scene['roads']['flags']=['paired_cuts_only']
        h=refine(scene,[row])['before']['endfill']['ends'][0]
        self.assertIsNone(h['curb_after_ft'])

    def test_without_direction_or_road(self):
        scene,row=setup()
        scene['roads']['arms']={}
        self.assertFalse(refine(scene,[row]))
        scene,row=setup()
        scene['roads']['geometry']=None
        self.assertFalse(refine(scene,[row]))
