import unittest
from copy import deepcopy
from test_paint_thin import fixture,ALIGN
from paint_transverse_evidence import measure,axis

def scenario(angle=0,offset=0,width=2):
    scene,_,_,stroke=fixture(angle,width=width)
    a,b=stroke(offset-width/2)['geometry']['coordinates']
    d,c=stroke(offset+width/2)['geometry']['coordinates']
    return scene,dict(family='limit_line',id='one',geometry=dict(type='Polygon',coordinates=[[a,b,c,d,a]]))

class TransverseEvidence(unittest.TestCase):
    def test_no_peak_search(self):
        for heading in (0,50,90):
            s,e=scenario(heading)
            original=deepcopy(e)
            result=measure(s,[e],ALIGN)['one']
            self.assertEqual(result['status'],'supported')
            self.assertFalse(result['nonunique_response'])
            self.assertFalse(result['release_authorized'])
            self.assertEqual(e,original)
            s,e=scenario(heading,6)
            result=measure(s,[e],ALIGN)['one']
            self.assertEqual(result['status'],'indeterminate')
            self.assertTrue(result['nonunique_response'])
    def test_no_visibility_or_registration(self):
        s,e=scenario()
        self.assertEqual(measure(s,[e],dict(ALIGN,uncertain=True))['one']['status'],'indeterminate')
        s['pavement'][:]=False
        self.assertEqual(measure(s,[e],ALIGN)['one']['visible'],0)
    def test_shape(self):
        s,e=scenario(width=6)
        self.assertEqual(measure(s,[e],ALIGN)['one']['status'],'indeterminate')
        e['geometry']['coordinates'][0].pop(2)
        self.assertIsNone(axis(e))
