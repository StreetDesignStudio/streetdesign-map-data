"""Synthetic companion control with and without a continued upstream stripe."""
import unittest
from copy import deepcopy
from unittest.mock import patch
import numpy as np
from shapely.geometry import LineString,box,mapping,shape
from paint_stop_cutback import refine


def fixture(through=False,reverse=False):
    y,x=np.mgrid[80:-81:-1,-80:81]*.4
    paint=(np.abs(x)<.7)&((y>=5.9)|through)
    bar=(y>=4)&(y<=6)&(np.abs(x)<10)
    sc=dict(id='scene',step=.4,center=np.zeros(2),valid=x==x,pavement=x==x,alignment={},
            intensity=np.where(paint|bar,.94,.09),arms=[dict(id='B',outbound_deg=0)])
    e=LineString([(0,2),(0,8),(0,22)][::-1 if reverse else 1])
    line=dict(id='line',family='longitudinal',pattern='solid',arm='A',length_ft=20.,
              status='reconstructed',geometry=mapping(e))
    stop=dict(id='stop',family='limit_line',arm='B',companion_stop=dict(node='B'),
              status='unresolved',geometry=mapping(box(-10,4,10,6)))
    return sc,[line,stop]


def gate(e):
    return .9,.5,dict(status='supported',matched_fraction=.6)


@patch('paint_stop_cutback._gates',return_value=gate)
@patch('paint_stop_cutback.measure',return_value={'stop':dict(status='supported',nonunique_response=False)})
class Cutback(unittest.TestCase):
    def test_one_cut_both_vertex_orders_and_rerun(self,*_):
        for reverse in [False,True]:
            sc,es=fixture(reverse=reverse)
            old=deepcopy(es)
            after,logs=refine(sc,es)
            self.assertEqual(es,old)
            self.assertEqual(len(logs),1)
            self.assertIs(after[1],es[1])
            self.assertEqual(after[0]['prior_stroke']['geometry'],es[0]['geometry'])
            self.assertNotEqual(after[0]['id'],es[0]['id'])
            self.assertFalse(after[0]['release_authorized'])
            self.assertEqual(shape(after[0]['geometry']).length,16.)
            self.assertTrue(shape(after[0]['geometry']).touches(shape(es[1]['geometry'])))
            self.assertEqual(refine(sc,after),(after,[]))

    def test_through_ridge_and_unknown_coverage(self,*_):
        sc,es=fixture(through=True)
        self.assertEqual(refine(sc,es),(es,[]))
        sc,es=fixture()
        sc['valid'][-90:]=False
        self.assertEqual(refine(sc,es),(es,[]))

    def test_existing_controls_dashes_and_long_overruns(self,*_):
        for field,value in [('pattern','broken'),('status','contradicted'),('release_authorized',True),
                            ('geometry',mapping(LineString([(0,-13),(0,22)])))]:
            sc,es=fixture()
            es[0][field]=value
            self.assertEqual(refine(sc,es),(es,[]))
        sc,es=fixture()
        es[1].pop('companion_stop')
        self.assertEqual(refine(sc,es),(es,[]))

    def test_unconfirmed_stop(self,measure,_):
        sc,es=fixture()
        measure.return_value={'stop':dict(status='indeterminate')}
        self.assertEqual(refine(sc,es),(es,[]))


if __name__=='__main__':unittest.main()
