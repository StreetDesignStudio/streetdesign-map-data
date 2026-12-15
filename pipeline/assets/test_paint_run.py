import unittest
from datetime import date
import numpy as np
from paint_scene import calibrate
from paint_crossings import detect
from paint_verify import review
from test_paint_crossings import scene
from paint_run import connection_checks, score


class Production(unittest.TestCase):
    def test_saturated_returns_recover_without_filling_blank(self):
        for positive in [True,False]:
            s,_,_=scene(edges=False,limit=False,noise=.03)
            s['raw']=(s['intensity']*17000+44400).astype(np.uint16) if positive else np.full((801,801),50000,np.uint16)
            self.assertEqual(calibrate(s)['mode'],'local_pavement')
            self.assertEqual(bool(detect(s)),positive)

    def test_normal_stretch_is_stable(self):
        s,_,_=scene()
        before=s['intensity'].copy()
        s['raw']=(before*21000+26000).astype(np.uint16)
        self.assertEqual(calibrate(s)['mode'],'fixed')
        self.assertTrue(np.array_equal(s['intensity'],before))

    def test_guide_tangent_can_differ_from_markings(self):
        s,_,_=scene(edges=False,limit=False)
        s['arms'][0]['outbound_deg']-=11
        self.assertGreaterEqual(len(detect(s)),5)

    def test_omission_no_conclusion_from_black_tile(self):
        s,_,_=scene()
        s['arms'][0]['control']='unknown'
        s.update(aerial=np.zeros((801,801,3),np.uint8),
                 source={n:dict(date='2023-01-01') for n in ('intensity','aerial')})
        a,_=review(s,[],date(2026,1,1))
        self.assertEqual(a['unknown_ft2'],a['pavement_ft2'])
        self.assertTrue(a['incomplete'])
        s['aerial'][:]=92
        s['aerial'][330:355,360:365]=205
        a,_=review(s,[],date(2026,1,1))
        self.assertTrue(a['unexplained_aerial'])
        self.assertFalse(a['release_authorized'])

    def test_unresolved_and_contradicted_cannot_cover_an_omission(self):
        s,_,_=scene()
        s['arms'][0]['control']='unknown'
        s.update(aerial=np.full((801,801,3),92,np.uint8),
                 source={n:dict(date='2023-01-01') for n in ('intensity','aerial')})
        s['aerial'][330:355,360:365]=205
        x,y=s['center']
        feature=dict(family='arrow',arm='A',width_ft=2,confidence=.92,
            geometry=dict(type='LineString',coordinates=[[x-15,y+19],[x-15,y+29]]))
        bare,original=review(s,[],date(2026,1,1))
        self.assertGreater(bare['aerial_residual_ft2'],0)
        for reason in ('ambiguous_class','movement_conflict'):
            measurements,masks=review(s,[dict(feature,flags=[reason])],date(2026,1,1))
            self.assertTrue(np.array_equal(original['unexplained'],masks['unexplained']))
            self.assertGreater(measurements['aerial_tentative_only_ft2'],0)
            self.assertFalse(np.any(masks['tentative_only']&~masks['unexplained']))

    def test_missing_not_negative_and_mismatched_evaluation_refused(self):
        r=dict(sources={'x':'1'},arms={'A':dict(visible_bands=True)})
        self.assertEqual(score({},r)['counts']['missing'],1)
        with self.assertRaises(ValueError):
            score({'x':dict(source={'intensity':dict(sha256='other')})},r)

    def test_missing_end_never_extends_line(self):
        g=dict(paths={'p':dict(route=True,ends=['a',None],ft=310)},arms={'a':dict(node='x')})
        runs={'x':dict(revision='v1',roads={'arms':{'a':{}}},
                       operations={'a':dict(sections=[],tapers=[])})}
        link=connection_checks(g,runs)['p']
        self.assertEqual(link['connections_drawn'],0)
        self.assertIn('missing_end',link['holds'])

    def test_production_selection_filters_before_any_retrieval(self):
        from paint_produce import select
        nodes={'a':dict(kind='junction',legs=[1,2,3],xy=[-118.2,34]),
               'b':dict(kind='candidate',legs=[4,5],xy=[-118.2,34]),
               'c':dict(kind='junction',legs=[6,7,8],xy=[-118.4,34.20])}
        self.assertEqual(select(nodes,bbox=[-118.25,33.9,-118.1,34.1]),['a'])
        self.assertEqual(select(nodes),['a','c'])
        with self.assertRaises(ValueError):
            select(nodes,['a','a'])
        with self.assertRaises(ValueError):
            select(nodes,['b'])
