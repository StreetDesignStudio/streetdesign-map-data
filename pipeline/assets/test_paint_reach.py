"""Uncertain road extent can seed the search but cannot verify a drawing."""
from datetime import date
import unittest
import numpy as np
from paint_reach import _connected
from paint_verify import review
from paint_crossings import detect
from test_paint_crossings import scene


class Reach(unittest.TestCase):
    def test_surface_island_and_signal_gap(self):
        raw=np.full((160,260),32000,np.uint16)
        mask=np.ones(raw.shape,bool)
        valid=mask.copy()
        anchor=np.zeros_like(mask)
        anchor[40:120,25:85]=True
        mask[:,150:160]=False
        valid[90:110,110:129]=False
        out=_connected(raw,valid,anchor,mask,.4)
        self.assertFalse(out[100,115])
        self.assertFalse(out[:,150:].any())
        self.assertFalse(out[anchor].any())
        self.assertTrue(out[75,110])
        raw[:,95:]=52000
        self.assertFalse(_connected(raw,valid,anchor,mask,.4)[:,118:].any())

    def test_no_seed_no_reach(self):
        valid=np.ones((160,260),bool)
        self.assertFalse(_connected(np.ones(valid.shape),valid,~valid,valid,.4).any())

    def test_unconfirmed_extent_preserves_omission_cues(self):
        s,_,_=scene()
        s['arms'][0]['control']='unknown'
        s.update(aerial=np.repeat((90+120*s['intensity'])[:,:,None],3,axis=2).astype('uint8'),
                 source={n:dict(date='2023-01-01') for n in ('intensity','aerial')})
        events=detect(s)
        self.assertTrue(events)
        s['search_only']=s['pavement'].copy()
        _,blank=review(s,[],date(2026,1,1))
        _,used=review(s,events,date(2026,1,1))
        self.assertTrue(all('unresolved_road_extent' in e['issues'] and
                        e['status']!='reconstructed' and not e['release_authorized']
                        and e['support']['on_pavement']==0 for e in events))
        self.assertTrue(np.array_equal(blank['unexplained'],used['unexplained']))
