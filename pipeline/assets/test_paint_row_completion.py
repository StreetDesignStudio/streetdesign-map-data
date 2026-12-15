"""Known omissions, non-markings and corner geometry on calibrated rasters."""
from copy import deepcopy
import json
import unittest
import numpy as np
import shapely as sh

from test_paint_pattern import fixture
from paint_row_completion import recover, totals
from paint_joint import inference


class Completion(unittest.TestCase):
    def test_rotated_and_skewed_rows(self):
        for bearing,slope in [(0.,0.),(149.,-.33),(71.,.25)]:
            sc,q,s,rows=fixture(bearing,slope)
            for index in (0,4,8):
                kept=rows[:index]+rows[index+1:]
                original=deepcopy(kept)
                new,h,log=recover(sc,kept)
                self.assertEqual(kept,original)
                self.assertEqual(len(new),1)
                self.assertFalse(h)
                e=new[0]
                self.assertLess(sh.geometry.shape(e['geometry']).centroid.distance(
                    sh.geometry.shape(rows[index]['geometry']).centroid),.5)
                self.assertEqual(e['crossing_fit']['single_gap'],index==4)
                self.assertFalse(e['release_authorized'])
                self.assertFalse(recover(sc,kept+new)[0])
                self.assertEqual(sum(totals({'x':dict(crossing_checks=log)})['added'].values()),1)
                json.dumps([new,h,log],allow_nan=False)

    def test_faded_paint_counts_more_between_two_regular_runs(self):
        sc,q,s,rows=fixture()
        sc['intensity'][(abs(q)<1.1)&(abs(s-35)<6)]=.395
        new,h,log=recover(sc,rows[:4]+rows[5:])
        self.assertEqual(len(new),1)
        self.assertLess(new[0]['crossing_fit']['strong'],.2)
        self.assertFalse(h)
        self.assertFalse(recover(sc,rows[:4])[0])

    def test_blank_or_obscured_or_interrupted(self):
        sc,q,s,rows=fixture()
        del rows[4]
        sc['intensity'][abs(q)<1.5]=.22
        new,h,log=recover(sc,rows)
        self.assertFalse(new or h)
        self.assertIn('clear_gap_no_signal',{e['status'] for e in log})
        sc['valid'][abs(q)<1.5]=False
        new,h,log=recover(sc,rows)
        self.assertFalse(new)
        self.assertEqual(len(h),1)
        self.assertEqual(h[0]['status'],'inferred')
        self.assertFalse(h[0]['release_authorized'])
        self.assertEqual(len(inference({'x':dict(pattern_hypotheses=h)})['features']),1)
        x,y=sc['center']
        for dx in [-3,0,3]:
            sc['mapped_curb']=sh.LineString([(x+dx,y+25),(x+dx,y+45)])
            new,h,_=recover(sc,rows)
            self.assertFalse(new or h)

    def test_turning_curb_cuts_only_tip_and_can_beat_center_ray(self):
        sc,q,s,rows=fixture()
        x,y=sc['center']
        curb=sh.LineString([(x+30,y+25),(x+20,y+35),(x+19,y+47)])
        sc['mapped_curb']=curb
        # At the first curb, less than three feet remain. With one
        # more foot we can recover a partial bar despite a blocked center.
        self.assertFalse(recover(sc,rows[:-1])[0])
        curb=sh.LineString([(x+31,y+25),(x+21,y+35),(x+19,y+47)])
        sc['mapped_curb']=curb
        new,h,_=recover(sc,rows[:-1])
        self.assertEqual(len(new),1)
        e=new[0]
        self.assertTrue(e['crossing_fit']['curb_clipped'])
        self.assertGreater(e['length_ft'],3)
        self.assertLess(e['length_ft'],6)
        poly=sh.geometry.shape(e['geometry'])
        self.assertTrue(poly.is_valid and poly.disjoint(curb))
        self.assertAlmostEqual(poly.bounds[1]-y,29,delta=.5)

    def test_do_not_follow_isolated_bright_marks_past_gap(self):
        sc,q,s,rows=fixture()
        sc['intensity'][abs(q-16.8)<1.5]=.22
        new,h,log=recover(sc,rows[:-2])
        self.assertFalse(new or h)
        self.assertIn('noncontiguous',{p['status'] for p in log})

    def test_conflict_does_not_create_overlaid_geometry(self):
        sc,q,s,rows=fixture()
        rows[4]['family']='limit_line'
        new,h,log=recover(sc,rows)
        self.assertFalse(new or h)
        self.assertIn('occupied',{p['status'] for p in log})

    def test_paired_raw_curbs_can_overrule_a_clipped_mask_only_in_review(self):
        sc,q,s,rows=fixture()
        x,y=sc['center']
        sc['pavement'] &= q<20
        sc['roads']=dict(flags=['paired_cuts_only'])
        sc['mapped_curb']=sh.MultiLineString([[(x+a,y-55),(x+a,y+55)] for a in (-27,27)])
        layers={'curb':sc['mapped_curb'],'sidewalk':sh.Polygon(),'parcel':sh.Polygon()}
        self.assertFalse(recover(sc,rows[:-1])[0])
        sc['raw_road_context']=(layers,sh.box(x-75,y-75,x+75,y+75))
        new,h,_=recover(sc,rows[:-1])
        self.assertEqual(len(new),1)
        self.assertIn('curb_mask_conflict',new[0]['flags'])
        self.assertFalse(new[0]['release_authorized'])
        self.assertTrue(new[0]['crossing_fit']['mask_conflict'])
        self.assertFalse(sc['pavement'][q>21].any())
        for feature in ['sidewalk','parcel']:
            layers[feature]=sh.box(x+21,y+30,x+24,y+33)
            self.assertFalse(recover(sc,rows[:-1])[0])
            layers[feature]=sh.Polygon()
        sc['roads']['flags']=[]
        self.assertFalse(recover(sc,rows[:-1])[0])

    def test_measured_paint_can_end_before_curb_cut(self):
        sc,q,s,rows=fixture()
        x,y=sc['center']
        sc['mapped_curb']=sh.LineString([(x+36,y+25),(x+24,y+37),(x+16,y+48)])
        # Limit visible paint in the terminal slot to the first five feet.
        sc['intensity'][(q>21)&(s>34)]=.22
        new,h,log=recover(sc,rows[:-1])
        self.assertEqual(len(new),1)
        self.assertIn('before_tip_fit_ft',new[0]['crossing_fit'])
        self.assertAlmostEqual(new[0]['length_ft'],5.,delta=.65)
        self.assertFalse(h)
        # A centered patch detached from the common face is insufficient.
        sc['intensity'][(q>21)&(s<30.5)]=.22
        self.assertFalse(recover(sc,rows[:-1])[0])
