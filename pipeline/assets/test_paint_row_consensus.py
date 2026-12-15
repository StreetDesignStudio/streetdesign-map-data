"""Replay abbreviated bars over a known oblique stripe bed."""
from copy import deepcopy
import json
import unittest
import numpy as np
import shapely as sh
from shapely.geometry import shape

from paint_pattern import identify
from paint_row_consensus import refine
from test_paint_crossings import scene


def fixture(i=4,bearing=38,slope=.5):
    sc,q,s=scene(bearing=bearing,slope=slope,edges=False,limit=False,noise=.015)
    b=np.radians(bearing)
    u=np.array([np.sin(b),np.cos(b)])
    v=np.array([u[1],-u[0]])
    entities=[]
    for k in range(9):
        x=5.6*(k-4);hi=35 if i==k else 41
        p=sh.Polygon([sc['center']+(x+j)*(v+slope*u)+t*u
                      for j,t in [(-1,29),(1,29),(1,hi),(-1,hi)]])
        row=dict(fit_id='one',origin_xy=sc['center'],offset_ft=x,axis_xy=u.tolist(),
                 pitch_ft=5.6,width_ft=2.,slope=slope,cut_intercepts_ft=[29,41],
                 end_exceptions=[1] if hi<41 else [])
        entities.append(dict(family='crosswalk_bar',geometry=sh.geometry.mapping(p),
                        arm='A',group='A/street',length_ft=hi-29,row_fit=row))
    identify(sc,entities)
    return sc,q,s,entities


class TestConsensus(unittest.TestCase):
    def test_recovery_and_provenance(self):
        for bearing,slope in [(0,0),(38,.5),(230,-.78)]:
            sc,_,_,es=fixture(bearing=bearing,slope=slope)
            before=deepcopy(es)
            result,logs=refine(sc,es)
            self.assertEqual(before,es)
            self.assertEqual([k for k in range(9) if es[k] is not result[k]],[4])
            self.assertEqual(result[4]['length_ft'],12)
            self.assertEqual(result[4]['status'],'unresolved')
            self.assertFalse(result[4]['release_authorized'])
            self.assertNotEqual(result[4]['id'],es[4]['id'])
            self.assertEqual(result[4]['row_consensus']['prior_geometry'],es[4]['geometry'])
            self.assertEqual(logs[0]['outcome'],'extended')
            self.assertEqual(logs[0]['profile'],'observed_exit')
            self.assertEqual(refine(sc,result),(result,[]))
            json.dumps([result,logs],allow_nan=False)

    def test_measured_exception_invalid_and_blank(self):
        for key in ('intensity','valid','pavement'):
            sc,q,s,es=fixture()
            sc[key][(s>35)&(abs(q)<1.55)]=0
            result,logs=refine(sc,es)
            self.assertEqual(result,es)
            self.assertEqual(logs[0]['outcome'],'insufficient_paint')

    def test_terminal_and_missing_neighbor(self):
        sc,_,_,es=fixture(i=0)
        self.assertEqual(refine(sc,es),(es,[]))
        sc,_,_,es=fixture();es.pop(3)
        self.assertEqual(refine(sc,es),(es,[]))

    def test_curb_and_width_conflicts(self):
        sc,_,_,es=fixture(bearing=0,slope=0)
        block=sh.LineString(np.array([[0.,39.5],[0.,50.]])+sc['center'])
        sc['mapped_curb']=block
        self.assertEqual(refine(sc,es)[0],es)
        del sc['mapped_curb']
        es.append(dict(family='longitudinal',geometry=sh.geometry.mapping(block),
                       id='divider',width_ft=1.))
        result,log=refine(sc,es)
        self.assertEqual(log[0]['limited_by'],'divider')
        self.assertTrue(shape(result[4]['geometry']).disjoint(block.buffer(.5)))
        self.assertAlmostEqual(result[4]['length_ft'],9.95,places=2)
        es[-1]['family']='limit_line'
        self.assertEqual(refine(sc,es)[0],es)


if __name__=='__main__':unittest.main()
