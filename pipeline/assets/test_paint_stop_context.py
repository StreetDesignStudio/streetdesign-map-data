"""R7 stop-line regressions in survey-foot coordinates."""
import copy
import json
import unittest

import numpy as np
import shapely as sh
from shapely.geometry import mapping,shape

from paint_stop_context import refine


def marking(k,family,poly,group='C',**kw):
    return dict(id=k,family=family,group=group,arm='A',geometry=mapping(poly),**kw)


def fixture(outer=-24.,inner=0.,height=32.,angle=.018,detected=(-20,-2),gap=4.7):
    y,x=np.mgrid[130:-131:-1,-130:131]*.4
    lit=(x>=outer)&(x<=inner)&(np.abs(y-height)<.81)
    scene=dict(center=np.zeros(2),id='site',step=.4,arms=[dict(id='A',outbound_deg=0.,control='stop')],
               mapped_curb=sh.MultiLineString([[(q,-52.),(q,52.)] for q in (-24,24)]),
               roads=dict(arms={'A':dict(center_right_ft=0.,width_ft=48.)}),
               intensity=np.where(lit,.85,.1),valid=x==x,pavement=np.abs(x)<=24.)
    edge=height-.8-gap
    cross=[marking('e'+str(i),'crosswalk_edge',sh.box(-23,q-1,23,q)) for i,q in enumerate([edge-12,edge])]
    a,b=detected
    prior=sh.Polygon([(q,height+.15+z+angle*(q-(a+b)/2)) for q,z in [(a,-.8),(b,-.8),(b,.8),(a,.8)]])
    return scene,[marking('S','limit_line',prior,'S')]+cross


class TestStopContext(unittest.TestCase):
    def test_parallel_placement_and_curb(self):
        sc,entities=fixture()
        original=copy.deepcopy(entities)
        updates,rows=refine(sc,entities)
        self.assertEqual(entities,original)
        self.assertEqual(list(updates),['S'])
        stop=updates['S']
        self.assertEqual(stop['stop_fit']['prior_geometry'],entities[0]['geometry'])
        self.assertEqual(stop['stop_fit']['prior_id'],'S')
        self.assertNotEqual(stop['id'],'S')
        self.assertFalse(stop['release_authorized'])
        self.assertEqual(stop['status'],'unresolved')
        self.assertIn('stop_context_fit',stop['flags'])
        self.assertLess(rows[0]['parallel_error_deg'],.05)
        self.assertAlmostEqual(rows[0]['new_gap_ft'][0],4.7,delta=.2)
        self.assertGreater(rows[0]['curb_growth_ft'],3)
        self.assertFalse(shape(stop['geometry']).intersects(sc['mapped_curb']))
        self.assertIsNone(rows[0]['divider'])
        self.assertEqual(rows[0]['inside_growth_ft'],0)
        self.assertEqual(refine(sc,[stop]+entities[1:]),({},[]))
        json.dumps([updates,rows],allow_nan=False)

    def test_nonstandard_setback_preserved(self):
        sc,es=fixture(gap=8.)
        row=refine(sc,es)[1][0]
        self.assertAlmostEqual(row['new_gap_ft'][0],8.,delta=.2)

    def test_tips_work_with_short_end(self):
        sc,es=fixture()
        bars=[marking(str(x),'crosswalk_bar',sh.box(x-1,14,x+1,26.5 if x>-20 else 24))
              for x in range(-20,21,5)]
        row=refine(sc,[es[0]]+bars)[1][0]
        self.assertEqual(row['crossing']['source'],'measured_bar_tips')
        self.assertAlmostEqual(row['new_gap_ft'][0],4.7,delta=.2)

    def test_no_continuation_without_connected_paint(self):
        sc,es=fixture(outer=-19.8)
        row=refine(sc,es)[1][0]
        self.assertEqual(row['curb_growth_ft'],0)
        sc['intensity'][:]=.2
        self.assertEqual(refine(sc,es)[0],{})
        self.assertEqual(refine(sc,es[1:]),({},[]))

    def test_inner_extension_only_to_paired_evidence(self):
        sc,es=fixture()
        pair=[marking('line'+str(i),'longitudinal',sh.LineString([(q,33),(q,52)]),
                      'L',component=i,pattern='double') for i,q in enumerate((-.5,.5))]
        self.assertIsNone(refine(sc,es+pair[:1])[1][0]['divider'])
        row=refine(sc,es+pair)[1][0]
        self.assertEqual(row['divider']['paint_color'],'unresolved')
        self.assertTrue(.8<=row['inside_growth_ft']<=1.5)
        self.assertGreater(row['inside_after_ft'],0.)

    def test_no_overlap(self):
        sc,es=fixture()
        overlap=marking('other','legend',sh.box(-23.,31.,-22.,32.))
        self.assertEqual(refine(sc,es+[overlap])[1][0]['outcome'],'competing_mark')
        sc['valid'][50,99]=False
        self.assertEqual(refine(sc,es)[0],{})

    def test_length_and_control_checks(self):
        sc,es=fixture(detected=(-12,-4),outer=-12.)
        self.assertEqual(refine(sc,es)[1][0]['outcome'],'short_unresolved')
        sc,es=fixture()
        sc['arms'][0]['external']=dict(status='matched',inbound=False)
        self.assertEqual(refine(sc,es)[1][0]['outcome'],'operation_conflict')
        sc['arms'][0]['external']=dict(status='matched',inbound=True,control_in='yield')
        self.assertEqual(refine(sc,es)[0],{})

    def test_direction_and_circular_support(self):
        sc,es=fixture()
        lane=dict(id='t',samples=[[34.,-12.,11.]],direction='outbound')
        sc['flow']={'A':dict(tracks=[lane])}
        self.assertEqual(refine(sc,es)[1][0]['outcome'],'opposing_lane')
        lane.update(direction='inbound',direction_evidence=[dict(ref='S')])
        self.assertEqual(refine(sc,es)[1][0]['lane_overlap'][0]['direction'],'self_dependent')

    def test_paired_ridges_need_aerial_color(self):
        sc,es=fixture()
        y,x=np.mgrid[130:-131:-1,-130:131]*.4
        for t in (-.8,.4):
            sc['intensity'][(abs(x-t)<.22)&(y>=33)]=.9
        sc['aerial']=np.zeros((*y.shape,3),dtype=np.uint8)
        sc['aerial'][(abs(x)<1.6)&(y>32)]=[190,190,190]
        row=refine(sc,es)[1][0]
        self.assertEqual(row['pair_probe']['paint_color'],'unresolved')
        self.assertIsNone(row['divider'])
        sc['aerial'][(abs(x)<1.6)&(y>32)]=[190,178,87]
        row=refine(sc,es)[1][0]
        self.assertEqual(row['divider']['paint_color'],'yellow_candidate')
        self.assertGreater(row['inside_growth_ft'],0)
        sc['intensity'][(x>.1)&(y>33)]=.1
        self.assertIsNone(refine(sc,es)[1][0]['divider'])

    def test_one_way_and_stagger(self):
        sc,es=fixture(detected=(-20,20),inner=24.)
        sc['arms'][0]['external']=dict(status='matched',inbound=True,outbound=False)
        row=refine(sc,es)[1][0]
        self.assertTrue(row['oneway'])
        self.assertEqual(row['share_prior'],'exception')
        self.assertGreater(row['inside_growth_ft'],3.)
        second=marking('S2','limit_line',sh.box(-21,36,0,38))
        self.assertEqual(refine(sc,es+[second])[0],{})

    def test_divided_inbound_carriageway(self):
        sc,es=fixture(detected=(-21,-3))
        sc['roads']['arms']['A']['center_right_ft']=-13
        sc['mapped_curb']=sh.MultiLineString([[(x,-52.),(x,52.)] for x in (-24,-1,1,24)])
        sep=dict(kind='municipal_gap',samples=[[31,-1,1]])
        sc['flow']={'A':dict(carriageway=dict(separators=[sep]))}
        row=refine(sc,es)[1][0]
        self.assertTrue(row['divided'])
        self.assertEqual(row['inside_basis'],'mapped_inner_curb')
        self.assertGreater(row['inside_growth_ft'],1.)
        self.assertTrue(row['inside_after_ft']>0.)
        sep['samples']=[[31,-6,1]]
        self.assertEqual(refine(sc,es)[1][0]['outcome'],'median_conflict')

    def test_observed_skew_wins(self):
        sc,es=fixture(angle=.055)
        y,x=np.mgrid[130:-131:-1,-130:131]*.4
        sc['intensity']=np.where((x>-24)&(x<0)&(abs(y-32-(x+11)*.055)<.8),.85,.1)
        row=refine(sc,es)[1][0]
        self.assertEqual(row['fit']['method'],'intensity')
        self.assertGreater(row['parallel_error_deg'],3.)
        self.assertLess(row['fit']['ridge_error_ft'],row['fit']['prior_ridge_error_ft'])

    def test_rotated_and_translated(self):
        from shapely.affinity import rotate,translate
        sc,es=fixture()
        def turn(poly):
            return translate(rotate(poly,-90,origin=(0,0)),6300000,1900000)
        sc['center']=[6300000.,1900000.]
        sc['arms'][0]['outbound_deg']=90.
        sc['mapped_curb']=turn(sc['mapped_curb'])
        for name in ('valid','pavement','intensity'):
            sc[name]=np.rot90(sc[name],k=-1)
        for e in es:e['geometry']=mapping(turn(shape(e['geometry'])))
        row=refine(sc,es)[1][0]
        self.assertGreater(row['curb_growth_ft'],3.)
        self.assertAlmostEqual(row['new_gap_ft'][0],4.7,delta=.2)

    def test_opposing_pavement(self):
        sc,es=fixture(detected=(2,20),outer=0.,inner=24.)
        self.assertEqual(refine(sc,es)[1][0]['outcome'],'opposing_side')


if __name__=='__main__':
    unittest.main()
