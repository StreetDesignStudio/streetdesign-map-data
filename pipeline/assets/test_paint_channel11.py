"""Synthetic positive and negative controls for paired island ridges."""
import unittest
import numpy as np
import shapely as sh
from shapely.geometry import mapping
import paint_channel11 as ch


class PairedDiagonal(unittest.TestCase):
    def setUp(self):
        y,x=np.mgrid[150:-151:-1,-150:151]*.4
        paint=lambda sigma:np.exp(-.5*((y-x+4)/sigma)**2)*((x>=-1.25)&(x<=7))
        visible=np.ones(x.shape,dtype=bool)
        color=paint(1.4)
        self.sc=dict(id='synthetic',step=.4,center=np.zeros(2),pavement=visible.copy(),valid=visible,
              raw_road_context=({k:sh.Polygon() for k in ('curb','sidewalk','parcel')},sh.box(-59,-59,59,59)),
              graph={'paths':{'p':{'ends':['A','B']}}}, intensity=.25+.65*paint(.78),
              aerial=np.stack([86+90*color,86+75*color,np.full_like(color,86)],2),
              alignment=dict(uncertain=False,suggested_dx_ft=0.,suggested_dy_ft=0.))
        self.es=[dict(id='a',arm='A',family='limit_line',geometry=mapping(sh.box(-20,-21,0,-19))),
                 dict(id='b',arm='B',family='limit_line',geometry=mapping(sh.box(0,19,20,21)),companion_stop={'connector':'p'}),
                 dict(id='c',arm='A',family='longitudinal',pattern='solid',geometry=mapping(sh.LineString([(-1,-20),(-1,17)])))]

    def test_paired(self):
        out,logs=ch.refine(self.sc,self.es)
        self.assertEqual(len(logs),1)
        self.assertEqual(out[-1]['status'],'unresolved')
        self.assertFalse(out[-1]['release_authorized'])
        self.assertEqual(len(ch.refine(self.sc,out)[0]),len(out))

    def test_no_lidar(self):
        self.sc['intensity'].fill(0)
        self.assertEqual(ch.refine(self.sc,self.es)[1],[])

    def test_no_chroma(self):
        self.sc['aerial'].fill(120)
        self.assertEqual(ch.refine(self.sc,self.es)[1],[])

    def test_wrong_topology(self):
        self.sc['graph']={}
        self.assertEqual(ch.refine(self.sc,self.es)[1],[])

    def test_curb_crossing(self):
        self.sc['raw_road_context'][0]['curb']=sh.LineString([(3,-5),(3,5)])
        self.assertEqual(ch.refine(self.sc,self.es)[1],[])

    def test_uncertain(self):
        self.sc['alignment']['uncertain']=True
        self.assertEqual(ch.refine(self.sc,self.es)[1],[])


if __name__ == '__main__':
    unittest.main()
