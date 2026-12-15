"""Independent stop search on known synthetic pavement in US survey feet."""
from copy import deepcopy
import json
import unittest

import numpy as np
import shapely as sh
from shapely.geometry import shape

from paint_inbound import recover
from test_paint_curb_ties import road
from test_paint_stop_context import marking


def grid(sc):
    i,j=np.indices(sc['valid'].shape)
    return (j-j.max()/2)*sc['step'],(i.max()/2-i)*sc['step']


def standalone(**kw):
    # Only paint and street geometry. Do not pass the fixture's entities
    # or its implicit control to the standalone detector.
    sc,_=road(**kw)
    sc['arms'][0]['control']='unknown'
    return sc


class InboundSearch(unittest.TestCase):
    def test_no_crosswalk_or_control_needed(self):
        sc=standalone()
        prior=sc['intensity'].copy()
        out,log=recover(sc,[])
        self.assertEqual(len(out),1)
        e=out[0]
        self.assertEqual(e['family'],'limit_line')
        self.assertEqual(e['arm'],'A')
        self.assertEqual(e['status'],'unresolved')
        self.assertFalse(e['release_authorized'])
        self.assertFalse(e['independent_stop']['release_authorized'])
        self.assertIsNone(e['independent_stop']['face_gaps_ft'])
        self.assertEqual(sc['arms'][0]['control'],'unknown')
        np.testing.assert_array_equal(prior,sc['intensity'])
        self.assertAlmostEqual(e['width_ft'],2.,delta=.35)
        self.assertAlmostEqual(e['length_ft'],24.,delta=.65)
        g=shape(e['geometry'])
        self.assertTrue(g.disjoint(sc['mapped_curb']))
        self.assertLess(g.distance(sc['mapped_curb']),.6)
        self.assertAlmostEqual(g.centroid.y,32.,delta=.25)
        self.assertTrue(g.is_valid and g.exterior.is_ring)
        json.dumps([out,log],allow_nan=False)
        self.assertEqual(recover(sc,[])[0][0]['id'],e['id'])
        self.assertFalse(recover(sc,out)[0])

    def test_native_angle_both_diagonals(self):
        for degrees in (-30.,27.):
            with self.subTest(degrees=degrees):
                sc=standalone()
                x,y=grid(sc)
                a=np.deg2rad(degrees)
                normal=(y-32)*np.cos(a)-(x+12)*np.sin(a)
                sc['intensity']=np.where((x>=-22)&(x<=0)&(abs(normal)<1),.85,.1)
                out,_=recover(sc,[])
                self.assertEqual(len(out),1)
                self.assertAlmostEqual(out[0]['independent_stop']['skew_deg'],degrees,delta=1.5)
                self.assertAlmostEqual(out[0]['length_ft'],22/np.cos(a),delta=1.)

    def test_contact_at_lane_divider_but_no_collinear_reuse(self):
        sc=standalone()
        e=marking('D','longitudinal',sh.LineString([(-12.,32.),(-12.,48.)]))
        prior=deepcopy(e)
        out,_=recover(sc,[e])
        self.assertEqual(e,prior)
        self.assertEqual(len(out),1)
        self.assertIn('D',out[0]['independent_stop']['longitudinal_contacts'])
        e=marking('L','longitudinal',sh.LineString([(-19.,32.),(-2.,32.)]))
        self.assertFalse(recover(sc,[e])[0])

    def test_other_leg_cannot_duplicate_existing_stripe(self):
        sc=standalone()
        e=marking('E','limit_line',sh.box(-23.,31.,0.,33.))
        e['arm']='B'
        self.assertFalse(recover(sc,[e])[0])
        sc['arms'].append(dict(sc['arms'][0],id='B'))
        self.assertFalse(recover(sc,[])[0])

    def test_one_curb_ray_missing(self):
        sc=standalone()
        # The center and upstream side hit the curb. The opposite corner
        # falls into an unmapped section.
        curb=sh.MultiLineString([[(-24.,31.6),(-24.,52.)],[(24.,-52.),(24.,52.)]])
        sc['mapped_curb']=sc['raw_road_context'][0]['curb']=curb
        self.assertFalse(recover(sc,[])[0])

    def test_paired_crossing_and_repeated_parallel_bars(self):
        for rows in [(20.,),(17.,22.,27.,37.)]:
            with self.subTest(rows=rows):
                sc,_=road()
                x,y=grid(sc)
                for station in rows:
                    sc['intensity'][(x>=-24)&(x<=0)&(abs(y-station)<1.)]=.9
                self.assertFalse(recover(sc,[])[0])

    def test_control_cannot_supply_missing_paint(self):
        for mode in ('blank','invalid','off_pavement','one_flank','dark_gap','occluded'):
            with self.subTest(mode=mode):
                sc,_=road()
                x,y=grid(sc)
                if mode=='blank':sc['intensity'][:]=.1
                if mode=='invalid':sc['valid'][abs(y-32)<1.2]=False
                if mode=='off_pavement':sc['pavement'][abs(y-32)<1.2]=False
                if mode=='one_flank':sc['valid'][y>33]=False
                if mode=='dark_gap':sc['intensity'][abs(x+12)<3.5]=.1
                if mode=='occluded':sc['valid'][abs(x+12)<3.5]=False
                self.assertFalse(recover(sc,[])[0])

    def test_single_edge_broad_patch_and_thin_line(self):
        for depth in (.3,5.,25.):
            with self.subTest(depth=depth):
                sc,_=road()
                x,y=grid(sc)
                sc['intensity']=np.where((x>=-24)&(x<=0)&(abs(y-32)<depth/2),.85,.1)
                self.assertFalse(recover(sc,[])[0])
        sc,_=road()
        _,y=grid(sc)
        sc['intensity'][y>32]=.9
        self.assertFalse(recover(sc,[])[0])

    def test_minimum_span_with_plausible_road_share(self):
        for length,expected in [(7.5,0),(10.,1)]:
            with self.subTest(length=length):
                sc,_=road(outer=-11.9,inner=-11.9+length)
                curb=sh.MultiLineString([[(q,-52.),(q,52.)] for q in (-12,12)])
                sc['mapped_curb']=sc['raw_road_context'][0]['curb']=curb
                sc['roads']['arms']['A']['width_ft']=24.
                sc['pavement']=abs(grid(sc)[0])<=12.
                out,_=recover(sc,[])
                self.assertEqual(len(out),expected)
                if out:self.assertGreaterEqual(out[0]['length_ft'],9.)

    def test_known_one_way_approach_can_span_both_lanes(self):
        sc=standalone(outer=-22.,inner=22.)
        self.assertFalse(recover(sc,[])[0])
        sc['arms'][0]['external']=dict(status='matched',inbound=True,outbound=False)
        for control in ('unknown','stop'):
            with self.subTest(control=control):
                sc['arms'][0]['control']=control
                out,_=recover(sc,[])
                self.assertEqual(len(out),1)
                self.assertAlmostEqual(out[0]['length_ft'],44.,delta=1.)

    def test_clip_only_an_end_conflict_with_a_fitted_crossing(self):
        sc=standalone()
        bars=[marking('B'+str(i),'crosswalk_bar',sh.box(i-1,14,i+1,26))
              for i in (-22,-17,-12,-7,5,10,15,20)]
        tip=marking('T','crosswalk_bar',sh.box(-1,14,1,31.65))
        original=deepcopy(bars+[tip])
        out,_=recover(sc,bars+[tip])
        self.assertEqual(bars+[tip],original)
        self.assertEqual(len(out),1)
        fit=out[0]['independent_stop']
        self.assertAlmostEqual(fit['crossing_clip_ft'],1.25,delta=.55)
        np.testing.assert_allclose(fit['face_gaps_ft'],[5.,5.],atol=.35)
        self.assertTrue(shape(out[0]['geometry']).disjoint(shape(tip['geometry'])))
        self.assertFalse(recover(sc,[tip])[0])
        interior=marking('I','crosswalk_bar',sh.box(-6,14,-4,31.65))
        self.assertFalse(recover(sc,bars+[interior])[0])

    def test_competing_separate_returns_with_no_resolution(self):
        sc=standalone(height=43.)
        x,y=grid(sc)
        sc['intensity'][(x>=-24)&(x<=0)&(abs(y-14.)<1)]=.9
        self.assertFalse(recover(sc,[])[0])

    def test_ineligible_or_opposing_approaches(self):
        self.assertFalse(recover(standalone(outer=1.,inner=23.),[])[0])
        for ext in (dict(inbound=False),dict(control_in='yield'),
                    dict(control_in='uncontrolled'),dict(highway='footway')):
            with self.subTest(ext=ext):
                sc=standalone()
                sc['arms'][0]['external']=dict(status='matched',**ext)
                self.assertFalse(recover(sc,[])[0])
        for control in ('yield','mixed'):
            sc=standalone()
            sc['arms'][0]['control']=control
            self.assertFalse(recover(sc,[])[0])

    def test_off_road_and_occupied_paint(self):
        for layer in ('sidewalk','parcel'):
            sc=standalone()
            sc['raw_road_context'][0][layer]=sh.box(-22,31,-14,35)
            self.assertFalse(recover(sc,[])[0])
        sc=standalone()
        e=marking('Z','crosswalk_bar',sh.box(-14,25,-12,35))
        e['arm']='B'
        self.assertFalse(recover(sc,[e])[0])


    def test_observed_return_can_be_much_wider_than_the_inbound_throat(self):
        sc,_=road(outer=-22.,inner=-9.)
        boundary=sh.MultiLineString([[(-24,-51),(-24,51)],[(50,-51),(50,51)]])
        sc['mapped_curb']=sc['raw_road_context'][0]['curb']=boundary
        sc['pavement']=(grid(sc)[0]>=-24)&(grid(sc)[0]<=50)
        found,_=recover(sc,[])
        self.assertEqual(len(found),1)
        self.assertTrue(found[0]['independent_stop']['flared_width'])
        self.assertLess(found[0]['independent_stop']['road_share'],.22)
        sc['arms'][0]['control']='unknown'
        self.assertFalse(recover(sc,[])[0])

    def test_shifted_inbound_leg_uses_measured_curb_and_stays_unresolved(self):
        sc,_=road(outer=9.,inner=24.)
        x,_=grid(sc)
        boundary=sh.MultiLineString([[(q,-52),(q,52)] for q in (8.,44.)])
        sc['mapped_curb']=sc['raw_road_context'][0]['curb']=boundary
        sc['pavement']=(x>=8)&(x<=44)
        sc['roads']['arms']['A']={'width_ft':None,'center_right_ft':None}
        found,_=recover(sc,[])
        self.assertEqual(len(found),1)
        self.assertTrue(found[0]['independent_stop']['offset_search'])
        self.assertEqual(found[0]['status'],'unresolved')
        sc['arms'][0]['control']='unknown'
        self.assertFalse(recover(sc,[])[0])

    def test_no_width_fabricated_when_opposite_curb_unknown(self):
        sc,_=road(outer=-23.5,inner=-9.)
        boundary=sh.LineString([(-24.,-52.),(-24.,52.)])
        sc['mapped_curb']=sc['raw_road_context'][0]['curb']=boundary
        sc['roads']['arms']['A']['width_ft']=None
        found,_=recover(sc,[])
        self.assertEqual(len(found),1)
        self.assertIsNone(found[0]['independent_stop']['road_share'])
        self.assertEqual(found[0]['independent_stop']['width_basis'],'unresolved')

    def test_signed_leg_cannot_override_a_pedestrian_or_parcel_conflict(self):
        sc,_=road()
        x,y=grid(sc)
        sc['source']={}
        sc['pavement']=y<21.
        sc['raw_road_context'][0]['sidewalk']=sh.box(-25,30,2,36)
        self.assertFalse(recover(sc,[])[0])


if __name__=='__main__':
    unittest.main()
