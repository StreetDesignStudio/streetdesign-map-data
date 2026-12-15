"""Exercise secondary A24A fits on generated reflectance only."""
import copy
import unittest
import numpy as np
from shapely.geometry import box, mapping
from test_paint_arrows import fixture, glyph, draw
from paint_arrow_recovery import recover


def make(kind='left', angle=0):
    scene=fixture()
    glyph(scene,kind,angle=angle)
    scene['raw']=26000+scene['intensity']*30000
    return scene


class SecondaryTurn(unittest.TestCase):
    def test_skew_mirror_and_reverse_remain_ambiguous(self):
        for kind,angle in [('left',15),('right',10),('left',180)]:
            with self.subTest(kind=kind,angle=angle):
                scene=make(kind,angle)
                raw=scene['raw'].copy()
                ops={'approach':{'allowed_movements':['through']}}
                before=copy.deepcopy(ops)
                row,=recover(scene,[],ops)
                self.assertEqual(ops,before)
                np.testing.assert_array_equal(scene['raw'],raw)
                self.assertEqual(row['arrow_kind'],kind)
                self.assertAlmostEqual(row['heading_deg'],angle,delta=5.)
                self.assertIn('arrow_recovery',row['flags'])
                self.assertIn('ambiguous_class',row['flags'])
                self.assertIn('movement_conflict',row['flags'])
                self.assertEqual('outbound_heading' in row['flags'],angle==180)
                self.assertFalse(row['release_authorized'])
                self.assertGreater(row['fit']['raw_rise_dn'],5250.)
                self.assertEqual(len(row['fit']['parts']),2)

    def test_existing_claim_wins(self):
        scene=make()
        rows=recover(scene,[],{})
        self.assertTrue(rows)
        original=copy.deepcopy(rows)
        self.assertEqual(recover(scene,rows,{}),[])
        self.assertEqual(original,rows)
        occupied=dict(geometry=mapping(box(9995,19912,10005,19918)),
                      family='longitudinal',arm='approach')
        self.assertEqual(recover(scene,[occupied],{}),[])

    def test_enhanced_texture_without_raw_contrast(self):
        scene=make()
        scene['raw']=34000+scene['intensity']*4000
        self.assertEqual(recover(scene,[],{}),[])
        scene.pop('raw')
        self.assertEqual(recover(scene,[],{}),[])

    def test_other_signatures_and_dashes(self):
        for kind in ('through','through-right'):
            self.assertEqual(recover(make(kind),[],{}),[])
        scene=fixture()
        draw(scene,box(-.6,-90,.6,-80))
        scene['raw']=26000+scene['intensity']*30000
        self.assertEqual(recover(scene,[],{}),[])

    def test_unseen_paint(self):
        scene=make()
        scene['pavement'][:]=False
        self.assertEqual(recover(scene,[],{}),[])
        scene=make()
        scene['valid'][595:646,380:421]=False
        self.assertEqual(recover(scene,[],{}),[])
