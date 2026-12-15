"""Visible recovery, occluded proposals, termination, skew and raised islands."""
from copy import deepcopy
import unittest
import json
import numpy as np
import shapely as sh
from shapely.geometry import shape
import paint_pattern as pat
from test_paint_bar_recovery import stripe_row


def fixture(bearing=0,slope=0):
    scene,q,s,rows=stripe_row(bearing,slope)
    pat.identify(scene,rows)
    return scene,q,s,rows


class PatternCompletion(unittest.TestCase):
    def test_holdout(self):
        for bearing,slope in [(0,0),(145,.32),(71,-.2)]:
            sc,_,_,rows=fixture(bearing,slope)
            for i in (0,4,8):
                old=deepcopy(rows)
                results,ledger=pat.search(sc,rows[:i]+rows[i+1:],sh.Polygon())
                self.assertEqual(rows,old)
                self.assertEqual(len(results),1)
                e=results[0]
                self.assertFalse(e['release_authorized'])
                self.assertEqual(e['fill']['position'],'interior' if i==4 else 'terminal')
                a,b=map(lambda row:shape(row['geometry']),(rows[i],e))
                self.assertLess(a.centroid.distance(b.centroid),.7)
                self.assertGreater(a.intersection(b).area/a.union(b).area,.7)
                json.dumps([results,ledger],allow_nan=False)
    def test_hole_cannot_be_painted(self):
        sc,q,s,rows=fixture()
        del rows[4]
        sc['valid'][abs(q)<1.5]=False
        added,log=pat.search(sc,rows,sh.Polygon())
        self.assertFalse(added)
        collection=pat.inference({'x':dict(patterns=log)})
        self.assertEqual(len(collection['features']),1)
        self.assertEqual(collection['features'][0]['properties']['status'],'inferred')
        self.assertFalse(collection['release_authorized'])
    def test_erase_and_median(self):
        for island in [True,False]:
            sc,q,s,rows=fixture()
            cut=rows.pop(4)
            if not island:sc['intensity'][abs(q)<2.5]=.2
            added,log=pat.search(sc,rows,shape(cut['geometry']) if island else sh.Polygon())
            self.assertFalse(added)
            self.assertFalse(pat.inference({'x':dict(patterns=log)})['features'])
    def test_short_rows_and_overlap(self):
        sc,_,_,rows=fixture()
        self.assertIsNone(pat.model(rows[:2],sc['center']))
        orig=deepcopy(rows)
        rows[4]=dict(rows[4],family='limit_line')
        added,log=pat.search(sc,rows,sh.Polygon())
        self.assertFalse(added)
        self.assertEqual(log[0]['slots'][0]['status'],'competing_paint')
        self.assertFalse(pat.search(sc,orig,sh.Polygon())[0])
    def test_actual_curb_gap_and_no_snap(self):
        sc,q,s,rows=fixture()
        x,y=sc['center']
        curb=sh.LineString([(x+29,y+10),(x+29,y+70)])
        added,log=pat.search(sc,rows[:-1],curb)
        self.assertEqual(len(added),1)
        end=log[0]['ends'][1]
        self.assertGreater(end['remaining_gap_ft'],3)
        self.assertLess(end['remaining_gap_ft'],end['prior_gap_ft'])
