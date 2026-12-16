"""Synthetic row tests in local feet. No pilot site identifiers or images."""
import json
import unittest

import numpy as np
import shapely as sh
from shapely.geometry import mapping, shape

import paint_skew_rows as rows


def fixture(hidden=(),flat=False,m=.8):
    # The row and its stop bar are skewed. Seed bars are short, incomplete
    # footprints, with endpoints incorrectly normalized to the wrong chord.
    y,x=np.mgrid[40:-40.01:-.2,-40:40.01:.2]
    z=x*m-y
    paint=np.zeros(x.shape,bool)
    for q in range(-15,16,5):
        if q not in hidden:
            paint|=(abs(x-q)<1.2)&(z>=4)&(z<=20)
    luma=np.where(paint&~np.bool_(flat),195,80).astype('uint8')
    layers=dict(curb=sh.MultiLineString([[(v,-95),(v,95)] for v in (-23.,23.)]),
                parcel=sh.Polygon(),sidewalk=sh.Polygon())
    sc=dict(id='test',arms=[dict(id='a',outbound_deg=0.)],step=.2,
            center=np.zeros(2),valid=np.ones(x.shape,bool),
            raw=np.where(paint,55000,36000).astype('uint16'),
            pavement=abs(x)<23.,aerial=np.repeat(luma[:,:,None],3,axis=2),
            alignment={'uncertain':False},
            raw_road_context=(layers,sh.box(-23,-95,23,95)))
    def feature(key,g,family):
        return dict(id=key,arm='a',group='a',geometry=mapping(g),
                    family=family,status='unresolved',release_authorized=False)
    stop=sh.Polygon([(v,m*v+d) for v,d in [(-15,0),(15,0),(15,2.6),(-15,2.6)]])
    inputs=[feature('stop',stop,'limit_line')]
    for q in range(-10,11,5):
        inputs.append(feature(str(q),sh.box(q-1.2,q*.32-17,q+1.2,q*.32-7),'crosswalk_bar'))
    return sc,inputs


class SkewRows(unittest.TestCase):
    def test_rebuild_preserves_source_and_is_idempotent(self):
        sc,old=fixture()
        before=json.dumps(old)
        new,logs=rows.refine(sc,old)
        self.assertEqual(before,json.dumps(old))
        self.assertEqual(len(logs),1)
        log=logs[0]
        self.assertEqual((log['prior_count'],log['revised_count']),(5,7))
        self.assertAlmostEqual(log['pitch_ft'],5,delta=.12)
        self.assertEqual(log['superseded'],old[1:])
        self.assertEqual(new[0],old[0])
        json.dumps([new,logs],allow_nan=False)
        for e in new[1:]:
            self.assertFalse(e['release_authorized'])
            self.assertTrue(shape(e['geometry']).is_valid)
            self.assertAlmostEqual(e['length_ft'],16,delta=.8)
            self.assertAlmostEqual(e['width_ft'],2.4,delta=.5)
        self.assertEqual(rows.refine(sc,new),(new,[]))

    def test_no_return_or_no_independent_contrast(self):
        for sc,old in (fixture(hidden=(0,)),fixture(hidden=(-15,15)),fixture(flat=True)):
            self.assertEqual(rows.refine(sc,old),(old,[]))

    def test_constraints(self):
        sc,old=fixture()
        for issue in ('protected','uncertain','parcel','missing'):
            sc,old=fixture()
            if issue=='protected':old[1]['release_authorized']=True
            if issue=='uncertain':sc['alignment']['uncertain']=True
            if issue=='parcel':sc['raw_road_context'][0]['parcel']=sh.box(12,-40,21,40)
            if issue=='missing':del sc['aerial']
            self.assertEqual(rows.refine(sc,old),(old,[]))

    def test_preserve_dark_interior_when_curb_bar_is_bright(self):
        # One previous crossing has a genuine unobserved two-position gap.
        # Correct one curb end without making pattern-only additions.
        sc,old=fixture(hidden=(0,5),m=.1)
        sc["raw_road_context"][0]["curb"]=sh.LineString([(-16.8,-95),(-16.8,95)])
        seed=old[1]
        old=old[:1]
        for q in (-10,-5,10,15):
            polygon=sh.Polygon([(v,.1*v+z) for v,z in
                [(q-1.2,-20),(q+1.2,-20),(q+1.2,-4),(q-1.2,-4)]])
            row=dict(fit_id='test',pitch_ft=5.,width_ft=2.4,axis_xy=[0.,1.],
                     offset_ft=q,slope=.1,origin_xy=[0.,0.],cut_intercepts_ft=[-20,-4])
            old.append(dict(seed,id=str(q),geometry=mapping(polygon),row_fit=row))
        new,logs=rows.refine(sc,old)
        self.assertEqual(new[:-1],old)
        self.assertEqual(logs[0]['unsupported_indices'],[2,3])
        self.assertEqual(new[-1]['skew_row']['index'],-1)
        self.assertFalse(new[-1]['release_authorized'])

    def test_overlapping_terminal_trace(self):
        sc,old=fixture()
        trace=dict(old[1],id='trace',family='longitudinal',pattern='isolated',
                   geometry=mapping(sh.LineString([(15,3),(15,-23)])))
        old.append(trace)
        new,logs=rows.refine(sc,old)
        self.assertEqual(len(logs),1)
        self.assertIn(trace,logs[0]['superseded'])
        retained=[e for e in new if e.get('prior_stroke_id')=='trace']
        self.assertEqual(len(retained),1)
        self.assertAlmostEqual(retained[0]['length_ft'],15,delta=1)
        self.assertFalse(retained[0]['release_authorized'])
        trace['release_authorized']=True
        self.assertEqual(rows.refine(sc,old),(old,[]))


if __name__=='__main__':
    unittest.main()
