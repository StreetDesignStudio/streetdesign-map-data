"""Synthetic, offline camera strips. Never infer the presence of an approved asset."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np

from paint_view_support import compare,scan


def example(n=6,top=280,bottom=300):
    image=np.full((400,700,3),91,dtype=np.uint8)
    for i in range(n):
        image[top:bottom,95+80*i:123+80*i]=220
    return image


class ViewCues(unittest.TestCase):
    def test_visible_pattern(self):
        cue=scan(example())
        self.assertEqual(cue['count'],6)
        self.assertAlmostEqual(cue['pitch_px'],80,delta=1)
        self.assertTrue(280<=cue['row_px']<300)

    def test_occlusion_is_unresolved(self):
        a=example()
        a[:,215:372]=0
        for image in [a,np.zeros_like(a),example(3),example(top=235,bottom=399),
                      example(top=100,bottom=120),example(top=265,bottom=266)]:
            self.assertIsNone(scan(image))

    def test_transverse_line_alone(self):
        a=example(0)
        a[290:300,25:660]=220
        self.assertIsNone(scan(a))

    def setUp(self):
        self.folder=TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base=Path(self.folder.name)
        self.manifest=self.base/'A.json'
        key='1'*64
        ok,raw=cv2.imencode('.jpg',example())
        self.assertTrue(ok)
        data=raw.tobytes();digest=sha256(data).hexdigest()
        self.preview=self.base/(key+'.jpg')
        self.preview.write_bytes(data)
        frame=dict(id='1',sequence_id='42',locator='public',shot_date='2020-03-01',
            station_ft=95,heading_error_deg=1,preview=dict(cache_id=key,sha256=digest,pixels=[700,400]))
        self.doc=dict(junction_id='A',schema='sds.ground.v1',provider='KartaView',
            as_of='2026-10-10',cache_digests={key:digest},release_authorized=False,
            arms={'k':dict(status='historical_only',frames=[frame,dict(frame,id='2')])})
        self.rec={'A':dict(arms=[dict(id='k')],source={'intensity':{'date':'2023-05-05'}},entities=[])}

    def run_case(self):
        self.manifest.write_text(json.dumps(self.doc))
        return compare(self.rec,self.base,self.base)

    def test_sequences_grouped_and_never_authorized(self):
        a=self.run_case()
        self.assertEqual(a['summary']['sequences_with_cues'],1)
        self.assertEqual(a['arms']['k']['status'],'recheck_possible_omission')
        self.assertFalse(a['arms']['k']['verified'])
        self.assertFalse(a['release_authorized'])
        self.assertFalse(self.rec['A']['entities'])
        self.rec['A']['entities']=[dict(arm='k',family='crosswalk_bar',group='g',
                                    status='reconstructed') for i in range(4)]
        self.assertEqual(self.run_case()['arms']['k']['status'],'same_approach_pattern')
        for item in self.rec['A']['entities']:item['status']='contradicted'
        self.assertEqual(self.run_case()['arms']['k']['status'],'recheck_possible_omission')

    def test_changed_or_wrong_inputs_fail_closed(self):
        self.doc['junction_id']='B'
        with self.assertRaises(ValueError):self.run_case()
        self.doc['junction_id']='A'
        self.preview.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.run_case()

    def test_no_receipt(self):
        result=compare(self.rec,self.base,self.base)
        self.assertEqual(result['arms']['k']['status'],'no_preview')
