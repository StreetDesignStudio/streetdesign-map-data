"""The geometry is measured from polygons and compared to known painted masks."""
from copy import deepcopy
import unittest
import numpy as np
import shapely as sh
from shapely.geometry import shape
from paint_pattern import identify
from paint_row_fit import refine, _lattice
from paint_transverse_evidence import axis
from test_paint_crossings import scene, detect
from paint_export import _tags


def fixture(bearing=0,slope=0,edges=False):
    sc,q,s=scene(bearing=bearing,slope=slope,edges=edges,limit=False,noise=.015)
    es=detect(sc)
    identify(sc,es)
    return sc,q,s,es


class Alignment(unittest.TestCase):
    def test_known_paint_and_skew(self):
        for angle,slope in [(0,0),(36,.25),(201,-.55)]:
            sc,q,s,es=fixture(angle,slope)
            before=deepcopy(es)
            out=refine(sc,es)
            self.assertEqual(es,before)
            self.assertEqual(len(out),9)
            b=np.radians(angle)
            u,v=[np.sin(b),np.cos(b)],[np.cos(b),-np.sin(b)]
            ends=np.array([axis(e)[0] for e in out.values()])-sc['center']
            delta=ends[:,1]-ends[:,0]
            self.assertLess(np.ptp(delta,axis=0).max(),1e-7)
            self.assertLess(np.ptp(np.linalg.norm(delta,axis=1)),1e-7)
            self.assertTrue(np.allclose(np.diff(np.sort(ends.mean(axis=1)@v)),5.6,atol=.05))
            corners=np.array([sh.get_coordinates(shape(e['geometry']))[:4] for e in out.values()])-sc['center']
            self.assertTrue(np.allclose(np.sort(corners@u-slope*(corners@v)),[29,29,41,41],atol=.32))
            self.assertEqual(len({e['row_fit']['fit_id'] for e in out.values()}),1)
            self.assertFalse(refine(sc,list(out.values())))
            for prior,e in out.items():
                self.assertFalse(e['release_authorized'])
                self.assertEqual(e['status'],'unresolved')
                self.assertIn((1000,'row_fit_source='+prior),_tags(e))
                self.assertIn('joint_crosswalk_fit',e['flags'])

    def test_width_offset_length_and_heading_noise(self):
        sc,q,s,es=fixture()
        for i,e in enumerate(es):
            xy=sh.get_coordinates(shape(e['geometry']))[:4]-sc['center']
            mid=xy.mean(axis=0)
            delta=xy-mid
            delta[:,0]+=delta[:,1]*.04*(-1)**i
            delta[:,1]*=.85+.03*(i%3)
            p=sh.Polygon(mid+delta+sc['center']+[.26*(-1)**i,.34*(-1)**i])
            e.update(geometry=sh.geometry.mapping(p),length_ft=e['length_ft']*.88)
        identify(sc,es)
        out=refine(sc,es)
        self.assertEqual(len(out),9)
        self.assertEqual(len({e['length_ft'] for e in out.values()}),1)
        self.assertEqual(len({e['pitch_ft'] for e in out.values()}),1)
        self.assertAlmostEqual(next(iter(out.values()))['length_ft'],12,delta=.42)

    def test_visible_local_offset_beats_grid(self):
        # The original station is real paint slightly off the ideal spacing.
        # A rigid 5.6 ft grid would erase a 0.4 ft shift visible in both edges.
        sc,q,s,es=fixture()
        here=(abs(q)<2)&(abs(s-35)<=6)
        sc['intensity'][here]=.2
        sc['intensity'][here&(abs(q-.4)<1)]=.95
        ring=np.array(es[4]['geometry']['coordinates'][0])
        es[4]['geometry']['coordinates']=[(ring+[.4,0]).tolist()]
        identify(sc,es)
        out=refine(sc,es)
        self.assertEqual(len(out),9)
        bar=out[es[4]['id']]
        self.assertAlmostEqual(shape(bar['geometry']).centroid.x-sc['center'][0],.4,delta=.1)
        self.assertGreater(abs(bar['row_fit']['local_offset_ft']),.25)
        self.assertAlmostEqual(bar['pitch_ft'],5.6,delta=.025)

    def test_faint_pixel_noise_is_not_a_station_change(self):
        sc,q,s,es=fixture()
        ring=np.array(es[4]['geometry']['coordinates'][0])
        es[4]['geometry']['coordinates']=[(ring+[.08,0]).tolist()]
        identify(sc,es)
        out=refine(sc,es)
        bar=out[es[4]['id']]
        self.assertAlmostEqual(bar['row_fit']['local_offset_ft'],0,delta=.001)
        self.assertAlmostEqual(shape(bar['geometry']).centroid.x-sc['center'][0],0,delta=.025)

    def test_borders_remain_separate(self):
        sc,q,s,es=fixture(36,.25,True)
        out=refine(sc,es)
        self.assertEqual(len(out),9)
        for e in out.values():
            self.assertEqual(e['row_fit']['border_faces'],[0,1])
            self.assertAlmostEqual(e['length_ft'],10.8,delta=.45)
            for border in es:
                if border['family']=='crosswalk_edge':
                    self.assertTrue(shape(e['geometry']).disjoint(shape(border['geometry'])))

    def test_missing_slots_stay_empty(self):
        sc,q,s,es=fixture()
        es.pop(4)
        out=refine(sc,es)
        self.assertEqual(len(out),8)
        self.assertEqual(sorted(e['row_fit']['slot'] for e in out.values()),[0,1,2,3,5,6,7,8])
        points=np.array([0.,5.,10.,15.,20.,26.3,30.,35.,40.])
        fitted,_,_=_lattice(points,5.)
        self.assertEqual(fitted[5],points[5])

    def test_obstruction_and_contradiction(self):
        sc,q,s,es=fixture()
        sc['intensity'][(abs(q)<1.2)&(s>37.5)]=.18
        out=refine(sc,es)
        short=out[es[4]['id']]
        self.assertLess(short['length_ft'],9.2)
        self.assertTrue(short['row_fit']['end_exceptions'])
        sc['valid'][abs(q)<.8]=False
        self.assertNotIn(es[4]['id'],refine(sc,es))
        sc['valid'][:]=False
        self.assertFalse(refine(sc,es))

    def test_do_not_span_island_or_merge_arms(self):
        sc,q,s,es=fixture()
        x,y=sc['center']
        sc['mapped_curb']=sh.LineString([(x+3,y+10),(x+3,y+55)])
        self.assertFalse(refine(sc,es))
        del sc['mapped_curb']
        for i,e in enumerate(es):e['arm']=str(i//3)
        self.assertFalse(refine(sc,es))

    def test_competing_line_keeps_original(self):
        sc,q,s,es=fixture()
        x,y=sc['center']
        conflict=dict(id='lane',family='longitudinal',
                      geometry=sh.geometry.mapping(sh.LineString([(x,y+28),(x,y+43)])))
        out=refine(sc,es+[conflict])
        self.assertEqual(len(out),8)
        self.assertNotIn(es[4]['id'],out)


if __name__=='__main__':unittest.main()
