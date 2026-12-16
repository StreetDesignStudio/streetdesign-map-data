"""CAD coverage and refusal tests in local US survey feet."""
import json
from copy import deepcopy
import unittest
import numpy as np
import shapely as sh
from shapely.geometry import mapping,shape
from paint_finish_ties import refine
from paint_transverse_finish import pieces
from test_paint_curb_ties import road


def fixture(left=-22.,right=-2.):
    sc,features=road(angle=0.,detected=(left,right))
    e=dict(features[0],status='unresolved',width_ft=1.6,length_ft=right-left,
           confidence=.6,flags=['ambiguous_class'],release_authorized=False)
    return sc,e


class SupplementalTie(unittest.TestCase):
    def test_lost_pavement(self):
        sc,e=fixture()
        sc["pavement"].fill(False)
        self.assertEqual(refine(sc,[e])[0],[e])

    def test_separable_polygon_and_identity(self):
        sc,e=fixture()
        old=deepcopy(e)
        out,log=refine(sc,[e])
        self.assertEqual(e,old)
        self.assertEqual(log[0]['inferred_ends'],1)
        self.assertEqual(out[0]['status'],'unresolved')
        self.assertFalse(out[0]['release_authorized'])
        base,tip=pieces(out)
        self.assertEqual((base['id'],base['geometry']),(e['id'],e['geometry']))
        self.assertEqual(tip['family'],'inferred_limit_line_end')
        self.assertEqual(tip['status'],'inferred')
        self.assertFalse(tip['release_authorized'])
        self.assertLess(shape(tip['geometry']).distance(sc['mapped_curb']),.01)
        self.assertTrue(shape(tip['geometry']).disjoint(sc['mapped_curb']))
        self.assertTrue(shape(tip['geometry']).touches(shape(e['geometry'])))
        self.assertEqual(out,refine(sc,out)[0])
        json.dumps([out,log],allow_nan=False)

    def test_oneway_both_ends_and_no_two_way_continuation(self):
        sc,e=fixture(-22.,23.)
        self.assertEqual(refine(sc,[e])[0],[e])
        sc['arms'][0]['external']=dict(status='matched',inbound=True,outbound=False)
        out,_=refine(sc,[e])
        self.assertEqual(len(pieces(out)),3)
        self.assertAlmostEqual(out[0]['length_ft'],47.988,places=4)

    def test_reject_nearby_incompatible_pavement(self):
        sc,e=fixture()
        obstacle=dict(id='L',arm='B',family='longitudinal',width_ft=1.,
                      geometry=mapping(sh.LineString([(-23.25,33.2),(-23.25,38.)])))
        self.assertEqual(refine(sc,[e,obstacle])[0],[e,obstacle])
        sc['raw_road_context'][0]['parcel']=sh.box(-23.5,31,-23,33)
        self.assertEqual(refine(sc,[e])[0],[e])
        sc,e=fixture()
        sc['valid'][:]=False
        self.assertEqual(refine(sc,[e])[0],[e])

    def test_traffic_and_lateral_ambiguity(self):
        sc,e=fixture()
        for control in ['mixed','yield']:
            sc['arms'][0]['control']=control
            self.assertEqual(refine(sc,[e])[0],[e])
        sc,e=fixture()
        for kw in (dict(status='contradicted'),dict(release_authorized=True),
                   dict(pattern='advanced_stop_line'),dict(arm='other'),
                   dict(independent_stop={'mask_conflict':True})):
            held=dict(e,**kw)
            self.assertEqual(refine(sc,[held])[0],[held])
        sc,e=fixture(-15.,-2.)
        self.assertEqual(refine(sc,[e])[0],[e])
        sc,e=fixture()
        sc['mapped_curb']=sc['raw_road_context'][0]['curb']=sh.LineString([(-24.,-50.),(-24.,50.)])
        self.assertEqual(refine(sc,[e])[0],[e])

    def test_both_edges_follow_skewed_return(self):
        sc,e=fixture()
        curb=sh.MultiLineString([[(-24.9,30.),(-23.1,34.)],[(24.,-50.),(24.,50.)]])
        sc['mapped_curb']=sc['raw_road_context'][0]['curb']=curb
        out,_=refine(sc,[e])
        self.assertEqual(len(pieces(out)),2)
        tip=shape(pieces(out)[1]['geometry'])
        pts=np.asarray(tip.exterior.coords)[:4]
        self.assertAlmostEqual(abs(pts[3,0]-pts[2,0]),.72,places=3)
        self.assertLess(tip.distance(curb),.01)
        self.assertTrue(tip.disjoint(curb))

    def test_reject_interior_obstruction_between_rays(self):
        sc,e=fixture()
        curb=sh.MultiLineString([[(-24.,-50.),(-24.,50.)],[(24.,-50.),(24.,50.)],
                                 [(-23.,31.95),(-23.,32.1)]])
        sc['mapped_curb']=sc['raw_road_context'][0]['curb']=curb
        self.assertEqual(refine(sc,[e])[0],[e])
