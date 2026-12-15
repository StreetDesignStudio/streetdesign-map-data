"""The geometry screen describes an old drawing. It never decides what exists."""
from unittest import TestCase
from shapely import LineString, MultiLineString
from shapely.affinity import rotate

from crosswalk_audit import stroke_profile
from engineering import interpret, pattern_review

BARS=MultiLineString([[(x,10),(x,0)] for x in range(0,33,4)])
PAIR=MultiLineString([[(0,0),(32,0)],[(32,10),(0,10)]])


def crossing(shape=BARS):
    return dict(stroke_profile=stroke_profile(shape),point_test='one_point_in_hull',
                agency_ids=[3],comparison='same',point_basis=True)


class Screens(TestCase):
    def test_rotated_reversed_strokes(self):
        for angle in [0,45,126.3,180,270]:
            self.assertEqual(stroke_profile(rotate(BARS,angle)),dict(parts=9,bars=9,edges=0,layout='bars_only'))
            self.assertEqual(stroke_profile(rotate(PAIR,angle)),dict(parts=2,bars=0,edges=2,layout='pair_only'))

    def test_no_guess_on_square_curved_or_mixed(self):
        for g in [LineString([(0,0),(20,0)]),
                  MultiLineString([[(0,0),(0,10)],[(10,0),(10,10)],[(5,0),(5,10)]]),
                  MultiLineString([*BARS.geoms,*PAIR.geoms]),
                  MultiLineString([*BARS.geoms,[(0,1),(1,1),(2,1)]]),
                  MultiLineString([])]:
            self.assertEqual(stroke_profile(g)['layout'],'unresolved')

    def test_small_grid_kinks_do_not_hide_bar_orientation(self):
        def check(inset):
            return stroke_profile(MultiLineString([*BARS.geoms,[(36,0),(36+inset,5),(36,10)]]))['layout']
        self.assertEqual(check(.2),'bars_only')
        self.assertEqual(check(.3),'unresolved')

    def test_style_is_per_point(self):
        for label,expected in [('Standard','bars_vs_standard'),('Ladder','ladder_edges_unseen'),
                               ('Continental','compatible_layout_only'),('Scramble','crossing_pattern_unresolved')]:
            styles={'3':dict(pattern=label),'4':dict(pattern='Continental')}
            self.assertEqual(pattern_review(crossing(),styles),expected)
        self.assertEqual(pattern_review(crossing(PAIR),{'3':dict(pattern='Ladder')}),'crossing_bars_unseen')
        self.assertEqual(pattern_review(crossing(),{}),'crossing_pattern_unresolved')
        self.assertIsNone(pattern_review({},{}))

    def test_no_assignment_from_envelope_alone(self):
        for state,ids in [('ambiguous',[3]),('ambiguous',[3,4]),('no_point_in_hull',[])]:
            row=dict(crossing(),agency_ids=ids,point_test=state)
            self.assertEqual(pattern_review(row,{'3':dict(pattern='Standard')}),'crossing_link_unresolved')

    def test_criteria_follow_each_task_and_reopen_on_change(self):
        def result(pattern):
            row=crossing()
            row['pattern_review']=pattern_review(row,{'3':dict(pattern=pattern)})
            return interpret(dict(kind='crosswalk',flags=[],records=['drawing'],fingerprint='x'),
                             dict(control='signal_context',inbound_deg=235,version='a'),
                             dict(model=None,version='b'),{}, {},dict(records={'drawing':row}),
                             dict(types=[]),[],set(),{})
        conflict=result('Standard')
        self.assertIn('bars_vs_standard',conflict['flags'])
        self.assertEqual(conflict['priority'],'reconcile')
        compatible=result('Continental')
        self.assertNotEqual(conflict['version'],compatible['version'])
        self.assertIn('measure_footprint',compatible['flags'])
        self.assertNotIn('bars_vs_standard',compatible['flags'])
        self.assertNotIn('approved',compatible)
