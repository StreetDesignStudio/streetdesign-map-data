"""No ground truth claimed from synthetic contrasts or shifted controls."""
from copy import deepcopy
import json
import unittest

import cv2
import numpy as np
from paint_thin import check

ALIGN=dict(uncertain=False,suggested_dx_ft=0,suggested_dy_ft=0)


def fixture(angle=0,delta=0,width=.6,brightness=185):
    """Degrade a subpixel footprint to two-foot pixels, then upsample."""
    y,x=np.mgrid[200:-201:-1,-200:201]*.4
    a=np.deg2rad(angle)
    s=x*np.sin(a)+y*np.cos(a)
    t=x*np.cos(a)-y*np.sin(a)
    paint=(abs(s)<45)&(abs(t-delta)<width/2)
    clear=np.full(s.shape,95,dtype=np.uint8)
    clear[paint]=brightness
    raw=cv2.resize(clear,(81,81),interpolation=cv2.INTER_AREA)
    gray=cv2.resize(raw,clear.shape,interpolation=cv2.INTER_LINEAR)
    data=dict(step=.4,center=[6410000.,1840000.],valid=np.ones_like(s,bool),
              pavement=abs(t)<20,aerial=np.repeat(gray[:,:,None],3,axis=2),
              source={'aerial':{'pixel_m':.6096}})
    def stroke(q=0,lo=-42,hi=42,stroke_id='x',**kwargs):
        coordinates=[[6410000+u*np.sin(a)+q*np.cos(a),
                      1840000+u*np.cos(a)-q*np.sin(a)] for u in [lo,hi]]
        return dict(id=stroke_id,family='longitudinal',
                    geometry=dict(type='LineString',coordinates=coordinates),**kwargs)
    return data,s,t,stroke


class Thin(unittest.TestCase):
    def test_rotation_and_preshifted_controls(self):
        for degree in (0,21,48,65,97,142,247,323):
            scene,s,t,stroke=fixture(degree,width=.8)
            inputs=[stroke(),stroke(-4,stroke_id='a'),stroke(4,stroke_id='b')]
            before=deepcopy(inputs)
            out=check(scene,inputs,ALIGN)
            self.assertEqual(before,inputs)
            self.assertEqual(out['x']['status'],'supported',str((degree,out['x'])))
            self.assertFalse(out['x']['release_authorized'])
            self.assertEqual([out[k]['status'] for k in 'ab'],['indeterminate']*2)
            json.dumps(out,allow_nan=False)

    def test_aligned_independently_and_rejected_if_registration_uncertain(self):
        scene,s,t,stroke=fixture(delta=2,width=.8)
        wrong=check(scene,[stroke()],ALIGN)['x']
        self.assertEqual(wrong['status'],'indeterminate')
        shift=dict(ALIGN,suggested_dx_ft=2)
        good=check(scene,[stroke()],shift)['x']
        self.assertEqual(good['status'],'supported')
        held=check(scene,[stroke()],dict(shift,uncertain=True))['x']
        self.assertIn('registration_indeterminate',held['flags'])
        self.assertEqual(held['status'],'indeterminate')
        self.assertEqual(held['sample_shift_ft'],[0.,0.])

    def test_flat_shadow_canopy_vehicle_and_curb_edge(self):
        for kind in ('flat','dark','missing','green','roof','edge'):
            scene,s,t,stroke=fixture()
            if kind=='flat':scene['aerial'][:]=110
            if kind=='dark':scene['aerial'][:]=40
            if kind=='missing':scene['valid'][:]=False
            if kind=='green':scene['aerial'][abs(t)<4]=[70,147,74]
            if kind=='roof':scene['aerial'][abs(t)<3]=221
            if kind=='edge':scene['aerial'][t>=0]=195
            item=check(scene,[stroke()],ALIGN)['x']
            self.assertEqual(item['status'],'indeterminate',kind)
            if kind=='roof':self.assertGreater(item['broad_stations'],0)
            self.assertFalse(item['release_authorized'])

    def test_gaps_remain_excluded_and_receipt_is_serializable(self):
        scene,s,t,stroke=fixture()
        scene['aerial'][abs(s)<8]=0
        row=check(scene,[stroke()],ALIGN)['x']
        self.assertEqual(row['status'],'supported')
        self.assertEqual(len(row['ridge_spans_ft']),2)
        self.assertLess(row['matched_fraction'],1.)
        self.assertGreater(row['obscured_stations'],0)
        json.dumps(row,allow_nan=False)

    def test_short_and_unresolvable_double_stripes(self):
        scene,s,t,stroke=fixture()
        for item,flag in [(stroke(lo=0,hi=7),'too_few_native_stations'),
                          (stroke(pattern='double',spacing_ft=1.4),'paired_stripes_unresolved')]:
            row=check(scene,[item],ALIGN)['x']
            self.assertEqual(row['status'],'indeterminate')
            self.assertIn(flag,row['flags'])

    def test_only_longitudinal_and_no_duplicate_ids(self):
        scene,s,t,stroke=fixture()
        self.assertEqual(check(scene,[dict(family='arrow')]),{})
        with self.assertRaises(ValueError):check(scene,[stroke(),stroke()],ALIGN)
        with self.assertRaises(ValueError):check(scene,[stroke(hi=-42)],ALIGN)

    def test_bend_uses_local_normals(self):
        scene,s,t,stroke=fixture()
        scene['aerial'][:]=95
        q=abs(s)*.3
        scene['aerial'][abs(t-q)<.9]=135
        line=stroke()
        line['geometry']['coordinates']=[[6410000+abs(u)*.3,1840000+u] for u in (-42,0,42)]
        result=check(scene,[line],ALIGN)['x']
        self.assertEqual(result['status'],'supported')

    def test_shift_probe_does_not_modify_candidates(self):
        from paint_thin import shift_test
        scene,s,t,stroke=fixture(angle=24,width=.8)
        entities=[stroke(),stroke(stroke_id='y',q=6)]
        original=deepcopy(entities)
        row=shift_test(scene,entities,ALIGN)
        self.assertEqual(entities,original)
        self.assertEqual(row['trials'],4)
        self.assertEqual(row['supported'],1)
        self.assertFalse(row['release_authorized'])
        with self.assertRaises(ValueError):shift_test(scene,entities,ALIGN,feet=0)
