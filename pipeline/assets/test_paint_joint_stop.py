"""Synthetic US survey foot examples. No pilot site names, labels or hints."""
from copy import deepcopy
import json
import unittest
import numpy as np
import shapely as sh
from shapely.geometry import shape
from test_paint_curb_ties import road
from test_paint_stop_context import marking
import paint_joint_stop as joint
from paint_inbound import _signal,recover


def crossing():
    return [marking(str(x),'crosswalk_bar',sh.box(x-1,14,x+1,27),status='unresolved')
            for x in range(-20,21,5)]


def call(scene,ridge,marks,masked=False):
    a=scene['arms'][0]
    return joint._resolve(_signal(scene),a,np.array([1.,0.]),np.array([0.,1.]),
                         ridge,marks,[(e,shape(e['geometry'])) for e in marks],masked)


def stripe(x,length):
    return (np.array([x,32.]),np.array([1.,0.]),np.array([0.,1.]),length,1.95,.96,.48,.16)


class JointStop(unittest.TestCase):
    def test_transverse_geometry_needs_paint(self):
        sc,_=road()
        sc['intensity'].fill(.1)
        bars=crossing()
        objs,log=joint.reconcile(sc,bars,[dict(arm='A',outcome='no_ridge')])
        self.assertEqual(objs,bars)
        self.assertEqual(log,[])

    def test_no_permission_to_overwrite_an_existing_line_or_a_control(self):
        sc,marks=road()
        objs,log=joint.reconcile(sc,marks+crossing(),[dict(arm='A',outcome='no_ridge')])
        self.assertEqual(objs,marks+crossing())
        objs,log=joint.reconcile(sc,crossing(),[dict(arm='A',outcome='operation_conflict')])
        self.assertFalse(log)
        self.assertEqual(objs,crossing())

    def test_rounded_one_way_return_clips_both_sides(self):
        sc,_=road(outer=-24,inner=24)
        bars=crossing()
        self.assertIsNone(call(sc,stripe(0.,49.),bars))
        sc['arms'][0]['external']=dict(status='matched',inbound=True,outbound=False)
        fitted=call(sc,stripe(0.,49.),bars)
        self.assertEqual(fitted['line']['joint_stop']['basis'],'one_way_curb_pair')
        self.assertAlmostEqual(fitted['line']['length_ft'],47.86,places=2)
        self.assertTrue(fitted['poly'].disjoint(sc['mapped_curb']))
        self.assertIsNone(call(sc,stripe(0.,49.),[]))
        self.assertFalse(fitted['line']['release_authorized'])

    def test_land_conflict_stays_out(self):
        sc,_=road()
        sc['raw_road_context'][0]['parcel']=sh.box(-24,31,-19,34)
        self.assertIsNone(call(sc,stripe(-12.,23.),crossing()))
        self.assertEqual(call(sc,stripe(-12.,23.),crossing(),True)['held'],'land_conflict')

    def test_arrow_competes_and_is_preserved_as_alternative(self):
        sc,_=road()
        arrow=marking('old','arrow',sh.box(-12,29,-8,35),status='unresolved',
                      flags=['ambiguous_class','partial','arrow_recovery'],release_authorized=False)
        old=deepcopy(arrow)
        base,checks=recover(sc,[arrow])
        self.assertEqual(base,[])
        items,decisions=joint.reconcile(sc,[arrow],checks)
        self.assertEqual(arrow,old)
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['family'],'limit_line')
        self.assertEqual(items[0]['joint_stop']['superseded'],['old'])
        self.assertEqual(decisions[0]['superseded'],[arrow])
        self.assertFalse(items[0]['release_authorized'])
        self.assertEqual(items[0]['status'],'unresolved')
        json.dumps([items,decisions],allow_nan=False)
        for change in [dict(status='reconstructed'),dict(release_authorized=True),
                       dict(flags=['partial']),dict(arm='B')]:
            other=dict(arrow,**change)
            self.assertEqual(joint.reconcile(sc,[other],checks),([other],[]))
        sc['intensity'].fill(.1)
        self.assertEqual(joint.reconcile(sc,[arrow],checks),([arrow],[]))

    def test_split_retains_departing_geometry_only_at_a_bend(self):
        line=marking('old','longitudinal',sh.LineString([(4,0),(8,.1),(13,0),(16,5),(18,18)]),
                     flags=[],width_ft=2.,status='unresolved',pattern='solid')
        args=sh.box(-11,-1,11,1),np.zeros(2),np.array([1.,0.]),np.array([0.,1.]),22
        split=joint._split(line,*args)
        self.assertEqual(list(shape(split['geometry']).coords),[(13.,0.),(16.,5.),(18.,18.)])
        self.assertEqual(split['prior_stroke_id'],'old')
        for edit in [dict(pattern='double'),dict(release_authorized=True),
                     dict(geometry=sh.geometry.mapping(sh.LineString([(3,0),(8,0),(11,0),(18,0),(28,0)])))]:
            self.assertIsNone(joint._split(dict(line,**edit),*args))
