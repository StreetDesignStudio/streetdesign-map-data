"""Synthetic checks independent of the private paired panel readings."""
import unittest

from paint_bar_score import assign, consensus, evaluate, GATE, project


def bar(uid,x,arm='n',y=40):
    ring=[[1000+x+i,2000+y+j] for i,j in [(-1,-5),(1,-5),(1,5),(-1,5),(-1,-5)]]
    return dict(id=uid,arm=arm,family='crosswalk_bar',
                geometry=dict(type='Polygon',coordinates=[ring]))


def batch(items):
    return dict(site=dict(source=dict(intensity=dict(sha256='source')),center=[1000,2000],
                          arms=[dict(id='n',outbound_deg=0),dict(id='e',outbound_deg=90)],
                          entities=items))


META=dict(ids={'1':['n','e']},keys={'site':dict(panel='1',bearings=[0,90],sha256='source')})


def observations(xs):
    return {'1A':[[x,300,'clear'] for x in xs],'1B':[]}


class BlindBars(unittest.TestCase):
    def test_cardinality_before_distance_and_gate(self):
        obs=lambda *xs:[dict(px=[x,100]) for x in xs]
        self.assertEqual(assign(obs(2,6),obs(6,7),GATE),[(0,0),(1,1)])
        self.assertEqual(assign(obs(2),obs(6.1),GATE),[])
        self.assertEqual(project([40,-4],90),[170.,300.])
        self.assertEqual(project([0,-40],180),[160.,300.])

    def test_no_implicit_match(self):
        refs,uncertain=consensus([[150,298,'clear'],[162,299,'possible']],
                                 [[150,300,'clear'],[162,300,'clear']])
        self.assertEqual(len(uncertain),2)
        self.assertEqual(len(refs),1)
        self.assertEqual(refs[0]['px'],[150.,299.])
        a=observations([150,162])
        b=observations([150])
        b['1B']=None
        r=evaluate(batch([bar('a',-4),bar('b',.8),bar('c',40,'e',0)]),META,a,b)
        self.assertEqual(r['summary']['indeterminate'],1)
        self.assertEqual(r['summary']['unreadable_predictions'],1)
        self.assertEqual(r['summary']['reference'],1)
        self.assertEqual(r['summary']['rows'],0)

    def test_distinguish_ends_middle_and_extras(self):
        labels=observations([150,160,170])
        items=[bar('x',-4),bar('y',4)]
        def score():return evaluate(batch(items),META,labels,labels)['summary']
        s=score()
        self.assertEqual((s['both_ends'],s['full_rows'],s['missed']),(1,0,1))
        items.append(bar('z',0))
        self.assertEqual(score()['exact_rows'],1)
        items.append(bar('dup',0))
        s=score()
        self.assertEqual((s['matched'],s['full_rows'],s['exact_rows'],s['unexplained']),(3,1,0,1))

    def test_arm_ownership_diagnosed_once(self):
        labels=observations([160,162])
        r=evaluate(batch([bar('x',.4,'e')]),META,labels,labels)
        self.assertEqual(r['summary']['matched'],0)
        self.assertEqual(r['summary']['unexplained'],1)
        self.assertEqual(r['alternative']['matched'],1)
        self.assertEqual(r['alternative']['missed'],1)

    def test_tighter_gate_uses_identical_reference(self):
        a=observations([160])
        b=observations([164])
        r=evaluate(batch([bar('x',2)]),META,a,b)
        self.assertEqual(r['summary']['reference'],r['tight']['reference'])
        self.assertEqual(r['summary']['matched'],1)
        self.assertEqual(r['tight']['matched'],0)

    def test_withheld_site_counts_as_misses(self):
        labels=observations([150,160,170])
        r=evaluate({},META,labels,labels)
        self.assertEqual(r['summary']['missed'],3)
        self.assertEqual(r['summary']['missing_panels'],2)
        self.assertIsNone(r['summary']['screen_precision'])

    def test_reject_stale_and_duplicate_data(self):
        labels=observations([150,160,170])
        r=batch([])
        r['site']['source']['intensity']['sha256']='stale'
        with self.assertRaises(ValueError):evaluate(r,META,labels,labels)
        with self.assertRaises(ValueError):
            evaluate(batch([bar('dup',1),bar('dup',2)]),META,labels,labels)
        bad=observations([150,150])
        with self.assertRaises(ValueError):evaluate(batch([]),META,bad,labels)
