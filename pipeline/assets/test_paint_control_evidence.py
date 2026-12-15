"""Offline checks for provisional equipment-location corroboration."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import paint_control_evidence as cues


class Placement(TestCase):
    def setUp(self):
        self.arms = {a:dict(street=street,bearing=angle,node='n',version='arm')
                     for a,angle,street in [('s',180,'Main St'),('w',270,'Elm Rd'),
                                             ('n',0,'Main St'),('e',90,'Elm Rd')]}
        self.heads={'left':dict(xy=(-19,47),obs_heads=2),'right':dict(xy=(22,50),obs_heads=4)}
        self.facts={}
        for k,a in self.arms.items():
            self.facts[k]=dict(node='n',outward_deg=a['bearing'],inbound_deg=(a['bearing']+180)%360,
                head_ids=list(self.heads),shared_head_ids=[],control='signal_context',
                signal_rows=[12],sign_rows=[],version='fact',flags=[],
                nearby=[dict(row=12,kind='Signal',source_type='agency',flags=[],
                             primary='MAIN ST',cross='ELM RD')])

    def run_site(self,issues=()):
        return cues.evidence('n',dict(issues=issues),self.arms,self.facts,self.heads,(0,0))

    def test_pair_only_supports_one_incoming_arm_and_grants_no_movement(self):
        original=deepcopy(self.facts)
        result=self.run_site()
        self.assertEqual(self.facts,original)
        self.assertEqual([k for k,r in result.items() if r['provisional']],['s'])
        self.assertEqual(result['s']['status'],'far_side_support')
        self.assertEqual(result['s']['pairs'],[['left','right']])
        self.assertTrue(all(not r['complete'] for r in result.values()))
        self.assertTrue(all('control' not in r for r in result.values()))
        self.assertEqual(result['s']['placements'][0]['right_ft'],-19)
        self.assertEqual(result['s']['placements'][1]['forward_ft'],50)
        self.assertIn('shares_inventory_with_signal_context',result['s']['flags'])

    def test_corner_aggregation_and_same_side_duplicates_cannot_form_pair(self):
        self.heads['left']['obs_heads']=10
        for xy in [(-19,47),(-23,48),(1,46),(15,85),(25,150),(11,13),(39,39),(0,0)]:
            self.heads['right']['xy']=xy
            self.assertEqual(self.run_site()['s']['status'],'insufficient_geometry',xy)
        del self.heads['right']
        self.assertFalse(self.run_site()['s']['provisional'])

    def test_tied_heading_excluded_even_if_the_other_leg_has_no_signal(self):
        self.arms['w']['bearing']=184
        self.facts['w'].update(outward_deg=184,inbound_deg=4,signal_rows=[],control='unknown')
        r=self.run_site()['s']
        self.assertFalse(r['provisional'])
        self.assertEqual(r['excluded_at_node']['competing_arm'],2)

    def test_unmatched_pair_sign_topology_and_shared_control_veto(self):
        for changed,status in [
            (dict(signal_rows=[]),'no_matched_signal'),
            (dict(signal_rows=[12,22]),'conflict'),
            (dict(sign_rows=[3]),'conflict'),
            (dict(control='mixed'),'conflict'),
            (dict(shared_head_ids=['shared']),'conflict'),
            (dict(flags=['topology_unresolved']),'topology_hold'),
            (dict(nearby=[]),'conflict')]:
            saved=self.facts['s']
            self.facts['s']=dict(saved,**changed)
            row=self.run_site()['s']
            self.assertEqual(row['status'],status)
            self.assertFalse(row['provisional'])
            self.assertFalse(row['pairs'])
            self.facts['s']=saved
        self.assertEqual(self.run_site(['level'])['s']['status'],'topology_hold')
        self.arms['s']['street']='Unrelated St'
        self.assertEqual(self.run_site()['s']['status'],'conflict')

    def test_unique_assignment_remains_stable_across_input_order_and_sensitive_to_change(self):
        base=self.run_site()
        self.heads=dict(reversed(self.heads.items()))
        self.arms=dict(reversed(self.arms.items()))
        self.assertEqual(base,self.run_site())
        self.heads['left']['xy']=(-17,47)
        self.assertNotEqual(base['s']['version'],self.run_site()['s']['version'])
        self.facts['s']['outward_deg']=90
        with self.assertRaisesRegex(ValueError,'identity'):
            self.run_site()

    def test_wrong_physical_feature_or_unknown_schema_are_rejected(self):
        feature=dict(properties=dict(asset_type='traffic_signal_head',label='SIG',
                                      zoned='corner_parkway',obs_heads=1),
                     geometry=dict(type='Point',coordinates=[200,300]))
        tile={'physical_assets':dict(features=[feature],extent=4096)}
        with TemporaryDirectory() as directory,patch.object(cues,'Reader') as reader, \
                patch.object(cues,'MmapSource'),patch.object(cues.mapbox_vector_tile,'decode',return_value=tile):
            path=Path(directory)/'archive'
            path.write_bytes(b'test')
            reader.return_value.header.return_value={'max_zoom':16}
            reader.return_value.get.return_value=b'raw'
            key='16/11000/26123/0'
            self.assertEqual(cues.locations(path,[key])[key]['obs_heads'],1)
            for change in [dict(asset_type='traffic_signal_cabinet'),dict(azimuth=123),
                           dict(obs_heads=0),dict(zoned='road')]:
                saved=feature['properties']
                feature['properties']=dict(saved,**change)
                with self.assertRaises(ValueError):
                    cues.locations(path,[key])
                feature['properties']=saved
            feature['geometry']['coordinates']=[-5,300]
            with self.assertRaisesRegex(ValueError,'Buffered'):
                cues.locations(path,[key])

    def test_changed_graph_does_not_load_equipment(self):
        with TemporaryDirectory() as folder,patch.object(cues,'locations') as locations:
            path=Path(folder)
            graph=path/'graph.json'
            controls=path/'controls.json'
            graph.write_text('{}')
            controls.write_text('{"graph":"invalid"}')
            with self.assertRaisesRegex(ValueError,'graph mismatch'):
                cues.build(graph,controls,path,path)
            locations.assert_not_called()
