"""Orientation, shape and occlusion checks for contextual upstream legends."""
import json
import unittest
import cv2
import numpy as np
import paint_stop_legend as legend


def raster(patch,angle=0.,offset=0.,upstream=15.):
    center=np.array([6420330.,1840220.])
    y,x=np.mgrid[130:-131:-1,-130:131]*.4
    a=np.radians(angle)
    across=np.array([np.cos(a),np.sin(a)])
    up=np.array([-np.sin(a),np.cos(a)])
    q=x*across[0]+y*across[1]-offset
    z=x*up[0]+y*up[1]-upstream
    pixels=np.stack([(0.5-q/7.2)*patch.shape[1]-.5,(.5+z/8.8)*patch.shape[0]-.5],axis=-1)
    paint=cv2.remap(patch.astype('f'),pixels.astype('f'),None,cv2.INTER_LINEAR)
    scene=dict(center=center,intensity=.13+.87*paint,valid=(x==x),step=.4)
    return scene,center,across,up,19.5


class TestUpstreamLegend(unittest.TestCase):
    def test_driver_reading_orientation(self):
        for angle in (0.,41.,180.):
            info=legend.examine(*raster(legend._glyphs(),angle=angle))
            self.assertEqual(info['kind'],'stop_letter_pattern')
            self.assertTrue(info['support'])
            self.assertAlmostEqual(info['upstream_ft'],15.,delta=.7)
            self.assertGreater(info['score'],.65)
            self.assertFalse(info['release_authorized'])
            json.dumps(info,allow_nan=False)
        reversed_word=legend._glyphs()[::-1,::-1]
        self.assertNotEqual(legend.examine(*raster(reversed_word))['kind'],'stop_letter_pattern')

    def test_merged_strokes_are_weak_spatial_context(self):
        y,x=np.mgrid[-1:1:40j,-1:1:32j]
        patch=np.clip((1-x*x-y*y)*2,0,1)*(0.85+.15*np.sin(8*x))
        result=legend.examine(*raster(patch))
        self.assertEqual(result['kind'],'legend_sized_return')
        self.assertLess(result['score'],.6)

    def test_not_a_control(self):
        plain=np.ones((40,18))
        for patch in (plain,np.zeros_like(plain),plain*(np.indices(plain.shape)[1]<4)):
            self.assertFalse(legend.examine(*raster(patch))['support'])
        word=legend._glyphs()
        self.assertFalse(legend.examine(*raster(word,offset=13.))['support'])
        self.assertFalse(legend.examine(*raster(word,upstream=-10.))['support'])
        args=raster(word)
        args[0]['valid'][:]=False
        self.assertFalse(legend.examine(*args)['support'])
