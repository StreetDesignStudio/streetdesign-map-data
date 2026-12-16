"""Measured approach contact must not fill a blank or degrade aerial support."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
import numpy as np
import shapely as sh
from shapely.geometry import shape,mapping
from paint_stroke_joint import refine


def fixture():
    y,x=np.mgrid[120:-121:-1,-120:121]*.4
    bar=(np.abs(y-5)<1.05)&(x>=-18)&(x<=9)
    stroke=(y>=6)&(y<37)&(abs(x-2)<.79)
    valid=x==x
    curb=sh.MultiLineString([[(-22,-45),(-22,45)],[(22,-45),(22,45)]])
    layers=dict(curb=curb,sidewalk=sh.Polygon(),parcel=sh.Polygon())
    sc=dict(id='test',step=.4,center=np.zeros(2),valid=valid,pavement=abs(x)<22,
            intensity=np.where(bar|stroke,.92,.12),mapped_curb=curb,
            raw_road_context=(layers,sh.box(-45,-45,45,45)),
            arms=[dict(id='A',outbound_deg=0.)])
    stop=dict(id='stop',arm='A',family='limit_line',status='unresolved',
              geometry=mapping(sh.box(-18,4,9,6)))
    line=sh.LineString([(2.,7.3),(2.35,11.),(1.8,15.6),(2.15,26.),(2.,36.)])
    stroke=dict(id='prior',arm='A',family='longitudinal',pattern='solid',flags=[],
                status='unresolved',geometry=mapping(line),length_ft=line.length)
    return sc,[stroke,stop]


def assess(e):
    return .9,.7,dict(status='supported',matched_fraction=.8,matched=6)


class StrokeJoint(unittest.TestCase):
    @patch('paint_stroke_joint._gates',return_value=assess)
    def test_contact_and_preserved_prior(self,_):
        sc,items=fixture()
        prev=deepcopy(items)
        after,log=refine(sc,items)
        self.assertEqual(len(log),1)
        self.assertEqual(prev,items)
        self.assertIs(items[1],after[1])
        self.assertEqual(after[0]['prior_stroke']['id'],'prior')
        self.assertEqual(after[0]['prior_stroke']['geometry'],items[0]['geometry'])
        self.assertFalse(after[0]['release_authorized'])
        self.assertNotEqual(after[0]['id'],'prior')
        self.assertEqual(after[0]['status'],'unresolved')
        geo=shape(after[0]['geometry'])
        self.assertEqual(len(geo.coords),2)
        self.assertAlmostEqual(geo.coords[0][1],6.)
        self.assertEqual(geo.coords[1],(2.,36.))
        self.assertAlmostEqual(geo.distance(shape(items[1]['geometry'])),0.)
        self.assertAlmostEqual(geo.intersection(shape(items[1]['geometry'])).length,0.)
        json.dumps([after,log],allow_nan=False)
        self.assertEqual(refine(sc,after),(after,[]))

    @patch('paint_stroke_joint._gates',return_value=assess)
    def test_no_dashes_curves_released_or_missing_support(self,_):
        sc,items=fixture()
        for edit in [dict(pattern='broken'),dict(pattern='double'),dict(release_authorized=True),
                     dict(status='contradicted'),dict(fit=dict(bulge=.03))]:
            test=[dict(items[0],**edit),items[1]]
            self.assertEqual(refine(sc,test),(test,[]))
        self.assertFalse(refine(sc,items+[dict(items[1],id='other')])[1])
        pavement=sc['pavement'].copy()
        sc['pavement'][102:106,:]=False
        self.assertFalse(refine(sc,items)[1])
        sc['pavement']=pavement
        sc['intensity'][102:106,:]=.1
        self.assertFalse(refine(sc,items)[1])

    @patch('paint_stroke_joint._gates',return_value=assess)
    def test_avoid_obstacles(self,_):
        sc,items=fixture()
        obstacle=dict(id='object',arm='A',family='crosswalk_bar',
                      geometry=mapping(sh.box(1,6.1,3,6.9)))
        self.assertFalse(refine(sc,items+[obstacle])[1])
        sc['raw_road_context'][0]['parcel']=shape(obstacle['geometry'])
        self.assertFalse(refine(sc,items)[1])

    def test_stop_on_any_lost_support(self):
        sc,items=fixture()
        with patch('paint_stroke_joint._gates',return_value=None):
            self.assertFalse(refine(sc,items)[1])
        for loss in ['laser','aerial','status','matched','matched_fraction']:
            def worse(e):
                before=assess(e)
                if e['geometry']==items[0]['geometry']:return before
                left,right,thin=before
                if loss=='laser':left=.8
                elif loss=='aerial':right=.65
                else:thin[loss]={'status':'indeterminate','matched':5,'matched_fraction':.75}[loss]
                return left,right,thin
            with patch('paint_stroke_joint._gates',return_value=worse):
                self.assertFalse(refine(sc,items)[1])
