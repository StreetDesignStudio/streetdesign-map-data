"""Known physical ridges, negatives, control ambiguity and CAD segregation."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import numpy as np
import shapely as sh
from shapely.geometry import shape,mapping

import paint_export
import paint_stop_search as search
import paint_transverse_finish as finish
import paint_curb_ties
from test_paint_curb_ties import road
from test_paint_pattern import fixture as row_fixture


def transverse(**kw):
    sc,es=road(**kw)
    sc['arms'][0]['control']='unknown'
    for e in es:e.update(status='unresolved',confidence=.6,color='unknown',
                        release_authorized=False,flags=[],width_ft=1.,length_ft=46.)
    return sc,es[1:]


class Search(unittest.TestCase):
    def test_control_missing_ridge_present(self):
        for gap in [3.2,4.5,7.5]:
            sc,es=transverse(gap=gap)
            prior=deepcopy(es)
            out,log=search.recover(sc,es)
            self.assertEqual(es,prior)
            self.assertEqual(len(out),1)
            e=out[0]
            self.assertAlmostEqual(e['length_ft'],24.,delta=.7)
            self.assertAlmostEqual(e['stop_search']['face_gaps_ft'][0],gap,delta=.3)
            self.assertFalse(e['release_authorized'])
            self.assertEqual(e['status'],'unresolved')
            self.assertFalse(search.recover(sc,es+out)[0])
            json.dumps([out,log],allow_nan=False)

    def test_no_invention_from_context(self):
        for mode in ('stop','signal_context','unknown'):
            sc,es=transverse()
            sc['arms'][0]['control']=mode
            sc['intensity'][:]=.15
            self.assertFalse(search.recover(sc,es)[0])
        sc,es=transverse()
        sc['valid'][:]=False
        self.assertFalse(search.recover(sc,es)[0])

    def test_wrong_direction_and_conflicts(self):
        for net in [dict(inbound=False),dict(control_in='yield'),dict(highway='path'),
                    dict(control_in='uncontrolled')]:
            sc,es=transverse()
            sc['arms'][0]['external']=dict(net,status='matched')
            self.assertEqual(search.recover(sc,es)[1][0]['outcome'],'operation_conflict')
        sc,es=transverse()
        sc['raw_road_context'][0]['parcel']=sh.box(-22,29,-12,40)
        self.assertFalse(search.recover(sc,es)[0])
        sc,es=transverse()
        es.append(dict(es[0],family='arrow',geometry=mapping(sh.box(-18,29,-15,37))))
        self.assertFalse(search.recover(sc,es)[0])
        for outer,inner in [(-21.,-15.),(2.,24.),(-22.,22.)]:
            sc,es=transverse(outer=outer,inner=inner)
            self.assertFalse(search.recover(sc,es)[0])

    def test_oblique_complete_row_independent_of_centerline(self):
        for degrees in [0,83,153,210]:
            sc,q,s,rows=row_fixture(degrees,0.)
            v=np.array([np.cos(np.radians(degrees)),-np.sin(np.radians(degrees))])
            u=np.array([-v[1],v[0]])
            c=np.array(sc['center'])
            sc['arms'][0].update(outbound_deg=(degrees+36)%360,control='unknown')
            sc['mapped_curb']=sh.MultiLineString([[c+j*v-100*u,c+j*v+100*u] for j in (-25.,25.)])
            sc['intensity'][(q>=-25.)&(q<=-2.)&(abs(s-45)<.87)]=.93
            for e in rows:e['status']='unresolved'
            out,log=search.recover(sc,rows)
            self.assertEqual(len(out),1)
            mid=np.asarray(shape(out[0]['geometry']).centroid.coords[0])-c
            self.assertAlmostEqual(mid@u,45.,delta=.35)
            self.assertLess(out[0]['stop_search']['parallel_error_deg'],1.)
            self.assertAlmostEqual(out[0]['length_ft'],23.,delta=.7)

    def test_obscured_ends_separate_and_reversible(self):
        sc,es=transverse()
        for e in es:
            p=shape(e['geometry'])
            e['geometry']=mapping(sh.affinity.translate(p,xoff=6420000,yoff=1850000))
        offset=np.array([6420000.,1850000.])
        sc['center']=offset
        sc['mapped_curb']=sh.affinity.translate(sc['mapped_curb'],*offset)
        layers,land=sc['raw_road_context']
        layers['curb']=sc['mapped_curb']
        sc['raw_road_context']=(layers,sh.affinity.translate(land,*offset))
        updates,_=paint_curb_ties.refine(sc,es)
        items=finish.pieces(list(updates.values()))
        self.assertEqual(len(items),6)
        self.assertEqual(sum(e['status']=='inferred' for e in items),4)
        for prior,full in updates.items():
            pieces=[e for e in items if e['completed_id']==full['id']]
            self.assertEqual(len(pieces),3)
            self.assertEqual(pieces[0]['id'],prior)
            self.assertEqual(pieces[0]['geometry'],full['curb_fit']['prior_geometry'])
            self.assertTrue(all(not e['release_authorized'] for e in pieces))
            self.assertLess(sh.union_all([shape(e['geometry']) for e in pieces]).symmetric_difference(
                shape(full['geometry'])).area,.001)
        with TemporaryDirectory() as tmp:
            a=paint_export.write(items,Path(tmp))
            self.assertEqual(a,paint_export.verify(items,tmp))
            self.assertEqual(a['by_family']['inferred_crosswalk_edge_end'],4)

    def test_recovers_rescreens_and_does_not_assign_control(self):
        sc,es=transverse()
        sc.update(source={k:dict(date='2024-10-15',pixel_m=.6) for k in ('aerial','intensity')},
                  aerial=np.repeat((96+118*sc['intensity']).astype('uint8')[:,:,None],3,axis=2))
        record=dict(entities=es,flow={})
        post,_=finish.refine(sc,record,date(2026,12,14),{})
        stop=next(e for e in post['entities'] if e['family']=='limit_line')
        self.assertIn('transverse_ridge',stop)
        self.assertIn('laser',stop['support'])
        self.assertIn('stop_search',stop['issues'])
        self.assertEqual(sc['arms'][0]['control'],'unknown')
        self.assertFalse(stop['release_authorized'])
        with self.assertRaises(ValueError):finish.refine(sc,post,date(2026,12,14),{})
