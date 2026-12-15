"""Exercise the production join on actual synthetic pixels through both checks."""
import unittest
from datetime import date
import numpy as np

import paint_joint
import paint_verify
from test_paint_pattern import fixture
from test_paint_stop_context import fixture as stop_fixture


def prepare(sc,entities):
    sc['arms'][0]['control']='stop'
    sc.update(aerial=np.repeat((92+sc['intensity']*110).astype('uint8')[:,:,None],3,axis=2),
              source={n:dict(date='2023-01-01',pixel_m=.6096) for n in ('intensity','aerial')})
    for e in entities:e.setdefault('confidence',.6)
    as_of=date(2026,1,1)
    checks,_=paint_verify.review(sc,entities,as_of)
    return dict(entities=entities,checks=checks,flow={}),as_of


class Joint(unittest.TestCase):
    def test_evidence_on_insert_and_repeat_guard(self):
        sc,_,_,bars=fixture()
        rec,when=prepare(sc,bars[:4]+bars[5:])
        rec,masks=paint_joint.refine(sc,rec,when)
        self.assertEqual(len(rec['entities']),9)
        e=next(e for e in rec['entities'] if 'crossing_fit' in e)
        self.assertIn('transverse_ridge',e)
        self.assertIn('laser',e['support'])
        self.assertIn('aerial',e['support'])
        self.assertFalse(e['release_authorized'])
        self.assertIn('row_completion',e['issues'])
        self.assertEqual('unresolved',e['status'])
        self.assertFalse(paint_joint.inference({'x':rec})['features'])
        with self.assertRaises(ValueError):paint_joint.refine(sc,rec,when)

    def test_pattern_does_not_claim_or_obscure_aerial_residuals(self):
        sc,q,_,bars=fixture()
        sc['valid'][abs(q)<1.35]=False
        rec,when=prepare(sc,bars[:4]+bars[5:])
        prior=rec['checks']['aerial_residual_ft2']
        rec,_=paint_joint.refine(sc,rec,when)
        self.assertEqual(len(rec['entities']),8)
        self.assertEqual(rec['checks']['aerial_residual_ft2'],prior)
        self.assertEqual(len(paint_joint.inference({'x':rec})['features']),1)
        self.assertFalse(rec['pattern_hypotheses'][0]['release_authorized'])

    def test_stop_refit_preserves_original_and_is_rescreened(self):
        sc,entities=stop_fixture()
        rec,when=prepare(sc,entities)
        old_id=entities[0]['id']
        rec,_=paint_joint.refine(sc,rec,when)
        stop=rec['entities'][0]
        self.assertEqual(stop['stop_fit']['prior_id'],old_id)
        self.assertNotEqual(stop['id'],old_id)
        self.assertEqual(stop['status'],'unresolved')
        self.assertIn('transverse_ridge',stop)
        self.assertIn('stop_context_fit',stop['issues'])
        self.assertEqual(paint_joint.totals({'x':rec})['near_crossing'],1)
