"""Generated imagery exercises shape and detector behavior only."""
import json
import math
import unittest

import cv2
import numpy as np
import shapely as sh
from shapely.affinity import rotate, scale, translate
from shapely.geometry import mapping, shape

import engineering_arrows as source
from paint_arrows import detect


STEP = .4


def fixture():
    return dict(id='generated',center=[10_000.,20_000.],step=STEP,
                intensity=np.full((801,801),.2,np.float32),
                valid=np.ones((801,801),bool),pavement=np.ones((801,801),bool),
                arms=[dict(id='approach',outbound_deg=180.,control='signal')])


def draw(scene,poly):
    x,y = np.mgrid[-400:401,-400:401][::-1] * STEP
    hit = sh.contains_xy(poly,x,-y)
    scene['intensity'][hit] = .95


def glyph(scene,kind='left',station=85,offset=0,angle=0,size=1):
    a = scene['arms'][0]['outbound_deg']
    shape = source.contour(kind,source.library())
    shape = scale(shape,size,size,origin=(0,0))
    shape = rotate(shape,-(a+180+angle),origin=(0,0))
    sin,cos = math.sin(math.radians(a)),math.cos(math.radians(a))
    shape = translate(shape,sin*station+cos*offset,cos*station-sin*offset)
    draw(scene,shape)
    return translate(shape,*scene['center'])


class Arrows(unittest.TestCase):
    def test_competing_turn_requires_two_parts_and_full_sampling(self):
        from paint_arrows import _supported_turn
        mask=np.ones(70,bool)
        self.assertTrue(_supported_turn(mask,.89,[.78,.93]))
        self.assertFalse(_supported_turn(mask,.91,[.42,.99]))
        self.assertFalse(_supported_turn(mask,.91,[.94,.57]))
        self.assertFalse(_supported_turn(mask,.65,[.79,.78]))
        self.assertFalse(_supported_turn(mask,.9,[.85]))
        mask[0]=False
        self.assertFalse(_supported_turn(mask,.99,[.96,.99]))

    def test_marginal_turn_stays_ambiguous(self):
        from paint_arrows import _context
        f=dict(score=.69,coverage=1,support=.9,parts=[.8,.9],margin=.11,angle=0,weak_class=True)
        flags,_=_context(fixture()['arms'][0],[],{},40,0,None,f)
        self.assertIn('ambiguous_class',flags)

    def test_all_hands_and_calibrated_fit(self):
        for kind in source.KINDS:
            with self.subTest(kind=kind):
                scene = fixture()
                scene['arms'][0]['outbound_deg'] = 312.
                target = glyph(scene,kind,offset=6,angle=5)
                scene['intensity'] = cv2.GaussianBlur(scene['intensity'],(3,3),.65)
                found = detect(scene,[],{})
                self.assertEqual(len(found),1)
                row = found[0]
                self.assertEqual(row['arrow_kind'],kind)
                self.assertEqual(row['mirrored'],kind in source.MIRROR)
                self.assertEqual(set(row['fit']['scores']),set(source.KINDS))
                self.assertAlmostEqual(row['heading_deg'],137,delta=5)
                self.assertAlmostEqual(row['offset_ft'],6,delta=.65)
                actual = shape(row['geometry'])
                self.assertTrue(actual.is_valid)
                self.assertGreater(target.intersection(actual).area/target.union(actual).area,.65)
                self.assertFalse(row['release_authorized'])
                json.dumps(found,allow_nan=False)

    def test_lines_crossing_bars_and_vehicles(self):
        scene=fixture()
        draw(scene,sh.box(-5,-145,-4,-40))
        for y in (-120,-90,-60):
            draw(scene,sh.box(5,y,6,y+10))
        for x in range(-25,26,4):
            draw(scene,sh.box(x,-36,x+2,-26))
        draw(scene,sh.box(10,-100,16,-85))
        self.assertEqual(detect(scene,[],{}),[])

    def test_worn_and_repeated_with_conflicting_context(self):
        scene = fixture()
        draw(scene,sh.box(-5.4,-146,-4.7,-32))
        draw(scene,sh.box(4.7,-146,5.4,-32))
        glyph(scene,station=67)
        glyph(scene,station=123)
        scene['intensity'][561:565,:]=.2
        scene['arms'][0]['control']='unknown'
        ops = {'approach':dict(allowed_movements=['through'],lane_bands=[
            dict(station_ft=[40,145],offset_ft=0,width_ft=10,groups=['a','b'])])}
        result = detect(scene,[],ops)
        self.assertEqual(len(result),2)
        self.assertEqual(len({r['group'] for r in result}),2)
        self.assertIn('partial',set().union(*(r['flags'] for r in result)))
        for row in result:
            self.assertEqual(row['arrow_kind'],'left')
            self.assertIn('movement_conflict',row['flags'])
            self.assertIn('unresolved_control',row['flags'])
            self.assertEqual(row['lane_groups'],[['a','b']])

    def test_masks_and_blank(self):
        scene = fixture()
        self.assertEqual(detect(scene,[],{}),[])
        glyph(scene)
        for key in ['pavement','valid']:
            scene[key][580:640] = False
            self.assertEqual(detect(scene,[],{}),[])
            scene[key][:]=True
        scene['intensity'][580:640]=np.nan
        self.assertEqual(detect(scene,[],{}),[])

    def test_reverse_and_line_conflict(self):
        scene=fixture()
        glyph(scene,'right',station=82,angle=180,size=1.1)
        line=dict(arm='approach',family='longitudinal',
                  geometry=mapping(sh.LineString([(10003.5,19908),(10003.5,19924)])))
        [row]=detect(scene,[line],{})
        self.assertIn('line_overlap',row['flags'])
        self.assertIn('outbound_heading',row['flags'])
        self.assertEqual(row['arrow_kind'],'right')
        self.assertAlmostEqual(row['length_ft'],11.,delta=.1)


if __name__=='__main__':
    unittest.main()
