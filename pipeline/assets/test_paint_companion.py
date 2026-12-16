"""Graph ownership, evidence and edge checks on synthetic staggered junctions."""
import json
import unittest

import numpy as np
from shapely.affinity import translate
from shapely.geometry import shape
import paint_companion as pc
from test_paint_inbound import standalone


def paired(pad=90):
    # North arm at the west node, south arm 32 ft away at the east node.
    sc=standalone()
    xy=(-118.22,34.03)
    center=np.array(pc._project().transform(*xy))
    for key in ['pavement','intensity','valid']:
        src=sc[key][:,max(0,80-pad):]
        sc[key]=np.pad(src,((pad,pad),(max(0,pad-80),pad+80)))
    layers,land=sc['raw_road_context']
    sc['mapped_curb']=layers['curb']=translate(sc['mapped_curb'],*center)
    sc['raw_road_context']=(layers,translate(land,*center))
    base=dict(kind='junction',issues=['split'],corridor='main',cross='side')
    nodes={'R':dict(base,legs=['E','W','S']),'L':dict(base,legs=['A','B','C'],xy=xy)}
    arms={}
    for node in nodes:
        for k in nodes[node]['legs']:
            arms[k]=dict(node=node,street='side' if k in 'AS' else 'main',
                         paths=['X'] if k in 'BW' else [],
                         bearing=dict(A=0,B=90,C=270,E=90,W=270,S=180)[k])
    paths={'X':dict(ends=['B','W'],route='main',issues=['split'],ft=32.)}
    sc.update(id='R',center=center+[32,0],processed={'R'},arms=[],
              graph=dict(nodes=nodes,arms=arms,paths=paths))
    return sc


class TestCompanion(unittest.TestCase):
    def test_graph_required_and_owned_once(self):
        sc=paired()
        self.assertEqual([p['id'] for p in pc.context(sc)],['L'])
        for key,value in [('kind','candidate'),('cross','other'),('issues',[])]:
            change=paired()
            change['graph']['nodes']['L'][key]=value
            self.assertFalse(pc.context(change))
        sc['processed'].add('L')
        self.assertFalse(pc.context(sc))
        sc=paired()
        sc['graph']['paths']['X']['issues']=[]
        self.assertFalse(pc.context(sc))
        sc=paired()
        sc['graph']['arms']['S']['bearing']=0
        self.assertFalse(pc.context(sc))

    def test_local_translation_has_no_wrap_or_resampling(self):
        sc=paired()
        sc['valid'][:]=True
        sc['aerial']=np.tile(sc['intensity'][...,None],(1,1,3))
        peer=pc.context(sc)[0]
        shifted=pc.local(sc,peer)
        np.testing.assert_allclose(shifted['center'],peer['center'])
        self.assertFalse(shifted['valid'][:,:80].any())
        self.assertTrue(sc['valid'].all())
        for key in ['aerial','intensity','valid']:
            np.testing.assert_array_equal(shifted[key][:,80:],sc[key][:,:-80])

    def test_measure_original_pixels_once(self):
        sc=paired()
        es,logs=pc.refine(sc,[])
        self.assertEqual(len(es),1)
        e=es[0]
        self.assertEqual(e['arm'],'A')
        self.assertEqual(e['companion_stop']['node'],'L')
        self.assertFalse(e['release_authorized'])
        self.assertEqual(e['status'],'unresolved')
        self.assertAlmostEqual(e['length_ft'],24.,delta=.65)
        self.assertAlmostEqual(shape(e['geometry']).centroid.y-sc['center'][1],32.,delta=.25)
        self.assertEqual(pc.refine(sc,es)[0],es)
        json.dumps([es,logs],allow_nan=False)

    def test_clipped_edge_and_absence_of_physical_evidence(self):
        sc=paired(pad=15)
        es,logs=pc.refine(sc,[])
        self.assertFalse(es)
        self.assertEqual(logs[0]['outcome'],'partial_extent')
        sc=paired()
        sc['intensity'][:]=.1
        self.assertFalse(pc.refine(sc,[])[0])
        sc=paired()
        sc['companion_hints']={'A':dict(external=dict(status='matched',inbound=False))}
        self.assertFalse(pc.refine(sc,[])[0])


if __name__=='__main__':
    unittest.main()

class SupportedOpenEnd(unittest.TestCase):
    def test_open_end_requires_two_negative_controls(self):
        from unittest.mock import patch
        e=dict(independent_stop=dict(coverage=.97,contrast=.48,fit_rms_ft=.2,
               curb_gap_ft=8.,road_share=.4,longitudinal_contacts=['ref']),length_ft=25.,id='e')
        sc=dict(alignment={},aerial=True)
        evidence={'status':'supported','nonunique_response':False,'visible_fraction':.8,'matched_fraction':.8,
                  'controls':[dict(visible=8,matched=0,stations=10) for _ in range(2)]}
        with patch.object(pc.paint_transverse_evidence,'measure',return_value={'e':evidence}):
            self.assertTrue(pc._setback(sc,e))
            self.assertFalse(pc._setback({},e))
            evidence['controls'][0]['matched']=5
            self.assertFalse(pc._setback(sc,e))
            evidence['controls'][0]['matched']=0
            e['independent_stop']['curb_gap_ft']=13.
            self.assertFalse(pc._setback(sc,e))
