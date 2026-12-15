"""Synthetic transects, no pilot labels or site geometry."""
import json
import unittest
from copy import deepcopy
from paint_transect import evaluate, _pair


def stroke(x,tag,**extra):
    q=(x-160)*.4
    return dict(id=tag,arm='north',family='longitudinal',group='pair',
                geometry=dict(type='LineString',coordinates=[[q-2,98],[q,100],[q+2,102]]),**extra)


def clear(*values):
    return [[x,'clear'] for x in values]


def apply(events,a,b):
    data={'s':dict(center=[0,0],arms=[dict(id='north',outbound_deg=0)],entities=events)}
    args=(data,{'1':['north']},{'1A':a},{'1A':b})
    frozen=deepcopy(args)
    result=evaluate(*args)
    assert args==frozen
    json.dumps(result,allow_nan=False)
    return result


class Transect(unittest.TestCase):
    def test_same_group_double_and_cut_visibility(self):
        e=[stroke(101,'a',status='reconstructed'),stroke(107,'b',thin={'status':'supported'})]
        x=apply(e,clear(101,107),clear(101,107))
        self.assertEqual(x['raw']['matched'],2)
        self.assertEqual(x['reconstructed']['matched'],1)
        self.assertEqual(x['thin_supported']['matched'],1)
        self.assertEqual(x['raw']['widths']['reference'],0)

    def test_cardinality_before_cost(self):
        self.assertEqual(_pair([5,9,13],[1,5,9],4),{0:0,1:1,2:2})
        x=apply([stroke(4,'a')],clear(4,5),clear(4,5))['raw']
        self.assertEqual((x['matched'],x['misses']),(1,1))

    def test_common_labels_sensitivity_and_spacing(self):
        result=apply([stroke(104,'p'),stroke(130,'q')],clear(100,130),clear(102,130))
        x=result['raw']
        self.assertEqual(x['median_error_ft'],.6)
        self.assertEqual(x['p95_error_ft'],1.14)
        self.assertEqual(x['widths']['median_error_ft'],1.2)
        tighter=result['sensitivity_2px']['raw']
        self.assertEqual(tighter['reference'],2)
        self.assertEqual(tighter['misses'],1)
        self.assertEqual(tighter['widths']['matched'],0)
        self.assertEqual(tighter['screen_precision'],.5)

    def test_partial_readings_and_unsupported_predictions(self):
        x=apply([stroke(x,str(x)) for x in [25,100,175,200]],
            clear(25,100)+[[175,'possible']],clear(25))['raw']
        self.assertEqual((x['indeterminate'],x['unmatched_by_either_reader']),(2,1))
        self.assertEqual(x['screen_precision'],.5)
        self.assertEqual(x['recall'],1.)

    def test_missing_excluded_and_empty(self):
        x=apply([stroke(30,'x')],None,[])['raw']
        self.assertEqual(x['excluded_panels'],1)
        self.assertEqual(x['predictions'],0)
        self.assertIsNone(x['screen_precision'])
        x=apply([stroke(30,'x')],[],[])['raw']
        self.assertEqual(x['screen_precision'],0.)
        self.assertIsNone(x['recall'])
        x=evaluate({},{'1':['missing']},{'1A':[]},{'1A':[]})['raw']
        self.assertEqual(x['missing_panels'],1)
        x=evaluate({},{"1":["missing"]},{"1A":clear(116,141)},{"1A":clear(116,141)})["raw"]
        self.assertEqual((x["misses"],x["recall"],x["widths"]["misses"]),(2,0.,1))

    def test_clip_without_extending_an_interrupted_group(self):
        e=[stroke(x,str(x)) for x in (-1,0,319.9,320,110,140)]
        e[-1]['geometry']['coordinates']=[[0,95],[0,99]]
        e[-2]['geometry']['coordinates']=[[0,101],[0,110]]
        x=apply(e,clear(0,320-0.1),clear(0,320-0.1))['raw']
        self.assertEqual(x['matched'],2)
        self.assertEqual(x['predictions'],2)

    def test_positive_outbound_right_rotated_and_reversed_segment(self):
        e=stroke(160,'e')
        e['geometry']['coordinates']=[[210,180],[190,200]]
        data={'s':dict(center=[100,200],arms=[dict(id='north',outbound_deg=90)],entities=[e])}
        labels={'4A':clear(185)}
        r=evaluate(data,{'4':['north']},labels,labels)
        self.assertEqual(r['raw']['median_error_ft'],0.)

    def test_never_bridge_an_intervening_mark(self):
        x=apply([stroke(x,str(x)) for x in (85,99,113)],clear(85,113),clear(85,113))
        self.assertEqual(x['raw']['widths']['intervening_prediction'],1)
        self.assertEqual(x['raw']['widths']['matched'],0)
        x=apply([],clear(85,99,113),clear(85,113))
        self.assertEqual(x['raw']['widths']['uncertain_interior'],1)
        self.assertEqual(x['raw']['widths']['reference'],0)

    def test_invalid_reader_or_order(self):
        with self.assertRaises(ValueError):apply([],[[320,'clear']],[])
        with self.assertRaises(ValueError):evaluate({},{'1':['x']},{},{})
        with self.assertRaises(ValueError):evaluate({},{'1':['x','x']},{'1A':[],'1B':[]},{'1A':[],'1B':[]})


class DeliveredSpacing(unittest.TestCase):
    def test_simultaneous_sides_required(self):
        t=dict(id='t',samples=[[98,5,10],[100,5,10],[102,5,10]])
        record=dict(center=[0,0],arms=[dict(id='a',outbound_deg=0)],entities=[],
                    flow={'a':dict(tracks=[t])})
        def score(left,right):
            reader={'1A':clear(left,right)}
            return evaluate({'j':record},{'1':['a']},reader,reader)['delivered_spacing']
        self.assertEqual(score(160,185)['matched'],1)
        self.assertEqual(score(170,195)['matched'],0)
        t['samples'].pop(1)
        self.assertEqual(score(160,185)['matched'],0)


class MultipleCuts(unittest.TestCase):
    def test_dash_gaps_and_absent_arms(self):
        from paint_transect import multi
        a={'1A':dict(bars=True,limit=False,**{'68':clear(160),'100':clear(160),'132':None}),
           '1B':dict(bars=False,limit=True,**{'68':clear(120),'100':[],'132':[]})}
        run={'key':dict(center=[0,0],arms=[dict(id='north',outbound_deg=0)],entities=[stroke(160,'id')])}
        r=multi(run,{'1':['north','west']},a,a)['overall']
        self.assertEqual(r['raw']['matched'],1)
        self.assertEqual(r['raw']['misses'],2)
        self.assertEqual(r['raw']['excluded_panels'],1)
        self.assertEqual(r['limit']['counts'],dict(tn=1,fn=1))
        self.assertEqual(r['bars']['counts'],dict(fn=1,missing=1))
