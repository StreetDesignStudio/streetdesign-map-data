"""Private curb tie-ins preserve the physical cue and the original drawing."""
from copy import deepcopy
import json
import unittest
import numpy as np
import shapely as sh
from shapely.geometry import shape, mapping

from test_paint_stop_context import fixture,marking
from paint_curb_ties import refine


def road(**kwargs):
    sc,es=fixture(**kwargs)
    layers=dict(curb=sc['mapped_curb'],parcel=sh.Polygon(),sidewalk=sh.Polygon())
    sc['raw_road_context']=(layers,sh.box(-60,-60,60,60))
    return sc,es


class CurbTies(unittest.TestCase):
    def test_paired_completion_and_stop_both_sides_not_assumed(self):
        sc,es=road(angle=0.)
        original=deepcopy(es)
        out,log=refine(sc,es)
        self.assertEqual(es,original)
        self.assertEqual(len(log),3)
        self.assertEqual(len(out),3)
        self.assertAlmostEqual(out['S']['length_ft'],22.,delta=.05)
        self.assertIn('curb_tie',out['S']['flags'])
        self.assertEqual(out['S']['curb_fit']['inferred_parts'],[])
        self.assertEqual(out['S']['curb_fit']['ends'][0]['basis'],'continuous_ridge')
        for k,e in out.items():
            self.assertEqual(e['curb_fit']['prior_id'],k)
            self.assertNotEqual(k,e['id'])
            self.assertFalse(e['release_authorized'])
            self.assertEqual(e['status'],'unresolved')
            seen=shape(e['curb_fit']['prior_geometry'])
            poly=shape(e['geometry'])
            self.assertLess(seen.difference(poly).area,.0001)
            self.assertTrue(poly.disjoint(sc['mapped_curb']))
            self.assertLess(poly.distance(sc['mapped_curb']),.01)
            if k!='S':
                self.assertEqual(len(e['curb_fit']['inferred_parts']),2)
                self.assertIn('inferred_curb_end',e['flags'])
                self.assertAlmostEqual(poly.area-seen.area,sum(
                    shape(g).area for g in e['curb_fit']['inferred_parts']),delta=.01)
        self.assertEqual(refine(sc,list(out.values())),({},[]))
        json.dumps([out,log],allow_nan=False)

    def test_weak_curb_end_retains_original_and_marks_inferred_only(self):
        sc,es=road(outer=-20.)
        item=refine(sc,es)[0]['S']
        self.assertEqual(item['curb_fit']['prior_geometry'],es[0]['geometry'])
        self.assertEqual(len(item['curb_fit']['inferred_parts']),1)
        self.assertAlmostEqual(item['curb_fit']['extension_ft'],4.,delta=.05)

    def test_missing_or_diverging_edges_are_not_a_pair(self):
        sc,es=road()
        self.assertFalse(refine(sc,es[1:2])[0])
        es[1]['geometry']=mapping(sh.box(-22,1,22,2))
        self.assertFalse(refine(sc,es[1:])[0])

    def test_first_curb_wins_over_far_curb(self):
        sc,es=road(angle=0.)
        inner=sh.LineString([(-22,27),(-22,36)])
        sc['mapped_curb']=sh.union_all([inner,sc['mapped_curb']])
        sc['raw_road_context'][0]['curb']=sc['mapped_curb']
        poly=shape(refine(sc,es)[0]['S']['geometry'])
        self.assertAlmostEqual(poly.bounds[0],-22.,delta=.01)

    def test_land_obstacles_and_missing_municipal_context(self):
        obstacle=sh.box(-23,31.7,-21,32.1)
        for family in ('sidewalk','parcel'):
            sc,es=road()
            sc['raw_road_context'][0][family]=obstacle
            self.assertNotIn('S',refine(sc,es)[0])
        sc,es=road()
        context=sc.pop('raw_road_context')
        self.assertFalse(refine(sc,es)[0])
        sc['raw_road_context']=(context[0],context[1].difference(obstacle))
        self.assertNotIn('S',refine(sc,es)[0])
        sc['raw_road_context']=context
        es.append(marking('O','longitudinal',obstacle))
        self.assertNotIn('S',refine(sc,es)[0])

    def test_operation_conflicts_and_opposing_side(self):
        for extra in ({'control':'yield'},{'advanced_stop_line':True},
                      {'external':{'status':'matched','inbound':False}}):
            sc,es=road()
            sc['arms'][0].update(extra)
            self.assertNotIn('S',refine(sc,es)[0])
        sc,es=road(detected=(2,20))
        self.assertNotIn('S',refine(sc,es)[0])

    def test_missing_signal_and_long_straight_gap(self):
        sc,es=road(outer=-10,detected=(-10,0))
        es[1]['geometry']=mapping(sh.box(-13,13.5,13,14.5))
        es[2]['geometry']=mapping(sh.box(-13,25.5,13,26.5))
        self.assertFalse(refine(sc,es)[0])

    def test_preserve_measured_stop_already_at_curb(self):
        sc,es=road(angle=0,detected=(-23.944,0))
        self.assertNotIn('S',refine(sc,es)[0])

    def test_flared_corner_requires_connected_curb_return(self):
        sc,es=road()
        layers,land=sc['raw_road_context']
        left=[(-24,-52),(-24,52)]
        flare=[(42,-52),(42,10),(36,16),(24,25),(24,52)]
        layers['curb']=sc['mapped_curb']=sh.MultiLineString([left,flare])
        update=refine(sc,es)[0]['e0']
        far=next(a for a in update['curb_fit']['ends'] if a['side']=='right')
        self.assertGreater(far['extension_ft'],14.)
        self.assertEqual(far['basis'],'inferred_to_mapped_curb')
        self.assertTrue(shape(update['geometry']).disjoint(sc['mapped_curb']))
        # Remove the curb on the path between border ends. The opposite
        # corner must not be reached across an intervening side street.
        layers['curb']=sc['mapped_curb']=sh.MultiLineString([left,flare[:3],flare[3:]])
        gated=refine(sc,es)[0]['e0']
        self.assertEqual([t['side'] for t in gated['curb_fit']['ends']],['left'])
