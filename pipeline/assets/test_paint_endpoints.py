from paint_endpoints import edge
import unittest

class Endpoints(unittest.TestCase):
    def test_unique_exit(self):
        for n in [3,5,7]:
            r=edge([30]*n+[0]*(10-n),[True]*10,.5,10)
            self.assertEqual(r['offset_ft'],(n-5)*.5)
    def test_unobservable(self):
        self.assertEqual(edge([24]*5+[0]*5,[True]*9+[False],1,8)['reason'],'obscured')
        self.assertEqual(edge([22]*10,[True]*10,1,8)['reason'],'weak_or_continuing')
        self.assertEqual(edge([22]*4+[0,22]+[0]*4,[True]*10,1,8)['reason'],'competing_edges')
