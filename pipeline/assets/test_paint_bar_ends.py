from copy import deepcopy
import json
import unittest

import numpy as np
from shapely.geometry import shape
from test_paint_bar_recovery import stripe_row
from paint_bar_ends import refine


def clipped(bearing=36,slope=.28,ends=(1,)):
    s,q,y,items=stripe_row(bearing,slope)
    for i,e in enumerate(items):e['id']=str(i)
    e=items[4]
    p=np.array(e['geometry']['coordinates'][0][:4])
    u=p[2:].mean(axis=0)-p[:2].mean(axis=0)
    u/=np.linalg.norm(u)
    for j in ends:p[2*j:2*j+2]+=(1-2*j)*3.2*u
    e.update(geometry=dict(type='Polygon',coordinates=[np.vstack((p,p[0])).tolist()]),
             length_ft=e['length_ft']-len(ends)*3.2)
    return s,q,y,items


class BarEnds(unittest.TestCase):
    def test_skew_rotation_and_reversed_ring(self):
        for angle,slope in [(0,0),(37,.29),(195,-.25),(330,.45)]:
            s,_,_,rows=clipped(angle,slope)
            rows[4]['geometry']['coordinates'][0].reverse()
            old=deepcopy(rows)
            trial=refine(s,rows)
            self.assertEqual(rows,old)
            self.assertEqual(set(trial),{'4'})
            new=trial['4']
            self.assertAlmostEqual(new['length_ft'],12.,delta=.8)
            self.assertIn('observed_bar_endfill',new['flags'])
            self.assertEqual(new['status'],'unresolved')
            self.assertFalse(new['release_authorized'])
            self.assertEqual(new['bar_endfill']['prior_geometry'],rows[4]['geometry'])
            self.assertTrue(shape(new['geometry']).is_valid)
            self.assertAlmostEqual(shape(new['geometry']).area,new['length_ft']*new['width_ft'],delta=.05)
            json.dumps(trial,allow_nan=False)
    def test_both_and_repeat(self):
        s,_,_,rows=clipped(ends=(0,1))
        new=refine(s,rows)['4']
        self.assertEqual(len(new['bar_endfill']['ends']),2)
        self.assertAlmostEqual(new['length_ft'],12,delta=.6)
        rows[4]=new
        self.assertFalse(refine(s,rows))
    def test_blank_short_cut_invalid_and_missing(self):
        for field in ['intensity','pavement','valid']:
            s,q,y,rows=clipped()
            s[field][(abs(q)<1.2)&(y>37.5)]=.21 if field=='intensity' else False
            self.assertNotIn('4',refine(s,rows))
    def test_bright_surface_is_not_a_bar(self):
        s,q,y,rows=clipped()
        s['intensity'][(abs(q)<3.2)&(y>37.5)]=.96
        self.assertFalse(refine(s,rows))
    def test_competing_paint_and_insufficient_context(self):
        s,q,y,rows=clipped()
        self.assertFalse(refine(s,rows[2:6]))
        prior=deepcopy(rows[4])
        prior.update(id='x',family='limit_line')
        p=np.array(prior['geometry']['coordinates'][0])
        p+=(p[2]-p[1])*.70
        prior['geometry']['coordinates'][0]=p.tolist()
        self.assertFalse(refine(s,rows+[prior]))
    def test_valid_raw_sensor_recovers_saturated_paint_only(self):
        s,q,y,rows=clipped(slope=0.)
        s['raw']=(47000.+13000.*s['intensity']).astype('uint16')
        s['intensity'][:]=1.
        self.assertIn('4',refine(s,rows))
        s['raw'][:]=55000
        self.assertFalse(refine(s,rows))
    def test_order_and_ownership(self):
        s,q,y,rows=clipped()
        self.assertEqual(refine(s,rows),refine(s,list(reversed(rows))))
        for e in rows[:4]:e['arm']='B'
        for e in rows[5:]:e['group']='other'
        self.assertNotIn('4',refine(s,rows))
    def test_do_not_jump_over_gap(self):
        s,q,y,rows=clipped(slope=0.)
        s['intensity'][(abs(q)<1.6)&(abs(y-38.3)<.65)]=.2
        self.assertNotIn('4',refine(s,rows))
