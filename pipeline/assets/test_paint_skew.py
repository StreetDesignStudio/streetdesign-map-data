import unittest
import numpy as np
import shapely as sh
from paint_pattern import identify
from paint_skew import refine
from paint_fullrow import _enhance,_bridge
from test_paint_fullrow import fixture
from test_paint_bar_recovery import stripe_row


def cut():
    scene,q,s,rows=stripe_row(0,.42)
    for e in rows:
        pts=np.array(e['geometry']['coordinates'][0])[:4]
        u=pts[3]-pts[0];u/=np.linalg.norm(u)
        pts[:2]+=3.2*u
        e['geometry']['coordinates']=[np.vstack([pts,pts[0]]).tolist()]
        e['length_ft']-=3.2
    identify(scene,rows)
    return scene,q,s,rows


class SkewedRows(unittest.TestCase):
    def test_skew_observed(self):
        sc,_,_,rows=cut()
        refined=refine(sc,rows)
        self.assertGreaterEqual(len(refined),7)
        for key,e in refined.items():
            a=e['skew_refit']
            self.assertAlmostEqual(e['length_ft']-a['prior_length_ft'],3.2,delta=.83)
            self.assertEqual(key,a['prior_id'])
            self.assertFalse(e['release_authorized'])
    def test_reject_incomplete(self):
        sc,q,s,rows=cut()
        sc['valid'][:]=False
        self.assertEqual(refine(sc,rows),{})
    def test_reject_isolated(self):
        sc,q,s,rows=cut()
        self.assertFalse(refine(sc,rows[:3]))
    def test_boundary_and_anchors(self):
        sc,q,s=fixture()
        trial=_enhance(dict(sc,pavement=sc['valid']))
        sc['mapped_curb']=sh.LineString([(6300045,1899900),(6300045,1900100)])
        sc['pavement']&=q>0
        options=_bridge(sc,trial,sc['arms'][0],[],sh.STRtree([]))
        self.assertTrue(options)
        self.assertTrue(any('curb_mask_conflict' in e['flags'] for e in options[0][2]))
        sc['pavement']&=q>21
        self.assertFalse(_bridge(sc,trial,sc['arms'][0],[],sh.STRtree([])))
    def test_barrier_across_row(self):
        sc,q,s=fixture()
        trial=_enhance(dict(sc,pavement=sc['valid']))
        sc['mapped_curb']=sh.LineString([(6300000,1900000),(6300040,1900069.282)])
        self.assertFalse(_bridge(sc,trial,sc['arms'][0],[],sh.STRtree([])))

    def test_terminal_corner_does_not_discard_row(self):
        sc,q,s=fixture()
        trial=_enhance(dict(sc,pavement=sc['valid']))
        from paint_fullrow import _fit
        rows=_fit(trial,sc['arms'][0],0,[],sh.STRtree([]))[0]
        corner=sh.Point(rows[0]['geometry']['coordinates'][0][0])
        sc['mapped_curb']=corner.buffer(.2)
        options=_bridge(sc,trial,sc['arms'][0],[],sh.STRtree([]))
        self.assertTrue(options)
        restored=options[0][2]
        self.assertEqual(len(restored),len(rows))
        self.assertTrue(all(sh.geometry.shape(e['geometry']).disjoint(sc['mapped_curb']) for e in restored))
        self.assertTrue(restored[0]['bounded_by_curb'])
