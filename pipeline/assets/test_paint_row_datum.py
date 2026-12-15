"""Known paint plus deliberately displaced stripe bearings, in survey feet."""
from copy import deepcopy
import json
import unittest

import numpy as np
import shapely as sh
from shapely.geometry import shape

import paint_row_datum as dr
from paint_transverse_evidence import axis
from paint_pattern import identify
from paint_row_fit import refine as fit
from test_paint_row_fit import fixture


def perturb(sc,group,turn):
    shifted=list(dr._proposal(group,turn,dict(mode='test')))
    for e in shifted:
        e.pop('datum_fit')
        e['flags'].remove('observed_datum_fit')
    identify(sc,shifted)
    return shifted


class Datum(unittest.TestCase):
    def test_skew_and_position(self):
        for angle,slope in [(0,0),(36,.25),(201,-.55)]:
            sc,q,s,es=fixture(angle,slope)
            clean=list(fit(sc,es).values())
            self.assertFalse(dr.refine(sc,clean))
            rows=perturb(sc,clean,.04)
            before=deepcopy(rows)
            out=dr.refine(sc,rows)
            self.assertEqual(rows,before)
            self.assertEqual(len(out),9)
            json.dumps(out,allow_nan=False)
            self.assertFalse(dr.refine(sc,list(out.values())))
            self.assertEqual(len({e['row_fit']['fit_id'] for e in out.values()}),1)
            b=np.radians(angle)
            u=np.array([np.sin(b),np.cos(b)])
            for orig in rows:
                e=out[orig['id']]
                self.assertAlmostEqual(e['row_fit']['slope'],slope,delta=.012)
                self.assertGreater(np.dot(e['row_fit']['axis_xy'],u),np.cos(np.radians(.55)))
                self.assertEqual(e['status'],'unresolved')
                self.assertFalse(e['release_authorized'])
                self.assertIn('observed_datum_fit',e['flags'])
                meta=e['datum_fit']
                self.assertEqual(meta['prior_row_fit'],orig['row_fit'])
                self.assertEqual(meta['prior_id'],orig['id'])
                self.assertEqual(meta['prior_geometry'],orig['geometry'])
                self.assertLess(meta['new_edge_drift_ft'],meta['old_edge_drift_ft'])
                p,g=[shape(x['geometry']) for x in [orig,e]]
                self.assertAlmostEqual(p.area,g.area,places=6)
                self.assertLess(p.centroid.distance(g.centroid),1e-6)

    def test_small_square_up_and_no_fill(self):
        sc,q,s,es=fixture()
        es.pop(4)
        rows=perturb(sc,list(fit(sc,es).values()),.010)
        out=dr.refine(sc,rows)
        self.assertEqual(set(out),{e['id'] for e in rows})
        self.assertTrue(all(e['row_fit']['slope']==0 for e in out.values()))
        self.assertNotIn(4,{e['row_fit']['slot'] for e in out.values()})

    def test_obstruction_conflict_and_no_signal(self):
        sc,q,s,es=fixture()
        rows=perturb(sc,list(fit(sc,es).values()),.04)
        self.assertTrue(dr.refine(sc,rows))
        line=sh.LineString(axis(rows[0])[0])
        self.assertFalse(dr.refine(dict(sc,mapped_curb=line),rows))
        crossing=dict(family='limit_line',id='collision',geometry=sh.geometry.mapping(line))
        self.assertFalse(dr.refine(sc,rows+[crossing]))
        self.assertFalse(dr.refine(dict(sc,valid=np.zeros_like(sc['valid'])),rows))
        self.assertFalse(dr.refine(dict(sc,intensity=np.ones_like(sc['intensity'])),rows))
        rows[3]['status']='contradicted'
        self.assertFalse(dr.refine(sc,rows))

    def test_short_outer_stripe(self):
        sc,q,s,es=fixture()
        rows=list(fit(sc,es).values())
        e=rows[-1]
        e.pop('row_fit')
        p=axis(e)[0].mean(axis=0)-sc['center']
        x=p[0]
        ring=np.array([[x-1.1,28.6],[x+.9,28.6],[x+1.1,37.],[x-.9,37.]])
        e.update(geometry=sh.geometry.mapping(sh.Polygon(ring+sc['center'])),length_ft=8.4)
        sc['intensity'][(abs(q-x)<1.6)&(s>37)]=.22
        identify(sc,rows)
        out=dr.refine(sc,rows)
        self.assertEqual(list(out),[e['id']])
        t=out[e['id']]
        self.assertEqual(t['datum_fit']['mode'],'terminal')
        ends=axis(t)[0]-sc['center']
        self.assertLess(np.ptp(ends[:,0]),.005)
        self.assertAlmostEqual(ends[:,1].max(),37.,delta=.01)
        self.assertAlmostEqual(ends[:,1].min(),29.,delta=.25)
        self.assertLess(t['length_ft'],8.4)
        sc['intensity'][abs(q-x)<3]=.90
        self.assertFalse(dr.refine(sc,rows))


if __name__=='__main__':
    unittest.main()
