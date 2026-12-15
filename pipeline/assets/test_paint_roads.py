"""Offline synthetic municipal road masks. No image cues or named test junctions."""
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely as sh
from shapely.geometry import shape

import paint_roads as roads


LAND = sh.box(-500,-500,500,500)


def sample(*bearings):
    return dict(id='junction',center=[0.,0.],step=.4,
                arms=[dict(id=str(b),outbound_deg=b,street='Street') for b in bearings],
                intensity=np.zeros((801,801),dtype=np.float32),valid=np.ones((801,801),bool))


def edge(x,y=-350,end=350,w=.5):
    return sh.box(min(x,x+w),y,max(x,x+w),end)


def solve(scene,curbs,land=LAND,parcels=(),walks=()):
    return roads._solve(scene,dict(curb=sh.union_all(curbs),sidewalk=sh.union_all(walks),
                                   parcel=sh.union_all(parcels)),land,{})


class Surface(TestCase):
    def test_offset_reverses_with_bearing_and_agrees_with_north_up_mask(self):
        s=sample(0,180)
        r=solve(s,[edge(-15,w=-.5),edge(25)])
        n,south=r['arms']['0'],r['arms']['180']
        self.assertEqual((n['width_ft'],n['left_ft'],n['right_ft'],n['center_right_ft']),(40,15,25,5))
        self.assertEqual((south['left_ft'],south['right_ft'],south['center_right_ft']),(25,15,-5))
        self.assertEqual(r['pavement'].dtype,bool)
        self.assertEqual(r['pavement'].shape,(801,801))
        self.assertFalse(r['pavement'][400,350])
        self.assertTrue(r['pavement'][400,450])
        self.assertTrue(shape(r['geometry']).contains(sh.Point(20,0)))
        self.assertFalse(shape(r['geometry']).contains(sh.Point(-20,0)))
        json.dumps({k:v for k,v in r.items() if k!='pavement'},allow_nan=False)
        s['intensity'][:]=1
        s['valid'][:]=False
        self.assertTrue(np.array_equal(r['pavement'],solve(s,[edge(-15,w=-.5),edge(25)])['pavement']))

    def test_width_change_observed_on_one_side(self):
        vertices=[(-21,-350),(-21,100),(-16,125),(-16,350)]
        left=sh.Polygon(vertices+[(x-.5,y) for x,y in reversed(vertices)])
        r=solve(sample(0),[left,edge(16)])
        self.assertEqual(r['arms']['0']['width_changes'],
                         [dict(side='left',from_ft=100,to_ft=125,delta_ft=-5)])
        self.assertFalse(r['pavement'][65,354])
        self.assertTrue(r['pavement'][200,354])

    def test_curb_island_remains_a_hole_and_splits_the_section(self):
        ring=sh.box(-4,40,4,150).difference(sh.box(-3.5,40.5,3.5,149.5))
        r=solve(sample(0),[edge(-24,w=-.5),edge(24),ring])
        self.assertFalse(r['pavement'][175,400])
        self.assertTrue(r['pavement'][175,440])
        self.assertEqual(len(r['islands']),1)
        self.assertEqual(r['arms']['0']['width_ft'],48)
        self.assertEqual(r['arms']['0']['open_ft'],40)
        self.assertIn('divided_section',r['arms']['0']['flags'])

    def test_unresolved_landscaping_between_long_median_curbs_is_excluded(self):
        r=solve(sample(0,180),[edge(-28,w=-.5),edge(-5),edge(5,w=-.5),edge(28)])
        self.assertFalse(r['pavement'][:,400].any())
        self.assertTrue(r['pavement'][400,430])
        self.assertEqual(r['arms']['0']['width_ft'],56)
        self.assertEqual(r['arms']['180']['open_ft'],46)

    def test_return_curves_follow_actual_edges(self):
        corners=[]
        for a in [-1,1]:
            for b in [-1,1]:
                core=sh.box(*np.minimum([a*30,b*30],[a*400,b*400]),
                            *np.maximum([a*30,b*30],[a*400,b*400]))
                corners.append(core.buffer(10).difference(core.buffer(9.5)))
        r=solve(sample(0,90,180,270),corners)
        self.assertEqual(len(r['returns']),4)
        self.assertTrue(r['pavement'][345,455])
        self.assertFalse(r['pavement'][335,465])
        self.assertTrue(all(v['width_ft']==40 for v in r['arms'].values()))

    def test_abstention_with_only_one_curb_or_unclosed_stubs_or_no_coverage(self):
        scene=sample(0,180)
        for curbs in ([],[edge(-20)],[edge(-20,-180,180),edge(20,-180,180)]):
            r=solve(scene,curbs,parcels=[edge(25,w=100)] if len(curbs)==1 else [])
            self.assertFalse(r['pavement'].any())
            self.assertIsNone(r['arms']['0']['width_ft'])
        with TemporaryDirectory() as cache:
            self.assertFalse(roads.reconstruct(scene,Path(cache))['pavement'].any())

    def test_city_edge_and_private_occupancy_cannot_create_pavement(self):
        s=sample(0,180)
        curbs=[edge(-20,w=-.5),edge(20)]
        r=solve(s,curbs,land=sh.box(-400,-400,400,50),parcels=[sh.box(8,-60,20,-45)])
        self.assertIn('municipal_boundary',r['flags'])
        self.assertTrue(r['pavement'][400,400])
        self.assertFalse(r['pavement'][250,400])
        self.assertFalse(r['pavement'][535,430])
        self.assertIsNone(r['arms']['0']['width_ft'])
        self.assertEqual(r['arms']['180']['width_ft'],40)


class Acquisition(TestCase):
    def test_graph_drives_repeatable_footprints_without_candidates(self):
        nodes={'z':dict(center=[0,0],kind='junction'),'a':dict(center=[4200,0],kind='junction'),
               'hold':dict(center=[10000,0],kind='candidate')}
        self.assertEqual(roads.windows(dict(nodes=nodes)),[[-310,-310,310,310],[3890,-310,4510,310]])
        self.assertEqual(roads.windows(dict(nodes=nodes)),roads.windows(dict(nodes=dict(reversed(nodes.items())))))

    def test_rejects_wrong_crs_partial_arrays_duplicate_ids_and_corrupted_cache(self):
        feature=dict(attributes=dict(OBJECTID=3),geometry=dict(rings=[[[0,0],[0,1],[1,0],[0,0]]]))
        page=dict(features=[feature],geometryType='esriGeometryPolygon',spatialReference=dict(wkid=2229))
        data=roads._json(page)
        self.assertEqual(len(roads._read_page(data)),1)
        for bad in (dict(exceededTransferLimit=True),dict(spatialReference=dict(wkid=4326)),
                    dict(features=[feature,feature]),dict(geometryType='esriGeometryPoint')):
            with self.assertRaises(ValueError):
                roads._read_page(roads._json(dict(page,**bad)))
        with TemporaryDirectory() as folder:
            pin=sha256(data).hexdigest()
            cache=Path(folder)
            roads._write(cache/'raw'/(pin+'.json.gz'),gzip.compress(data+b' '))
            with self.assertRaisesRegex(ValueError,'Changed'):
                roads._bytes(cache,dict(sha256=pin))

    def test_cache_fetch_and_reuse_with_non_geographic_names(self):
        graph={'nodes':{'abc':dict(center=[0,0],kind='junction')}}
        def reply(url,timeout):
            from io import BytesIO
            features=[]
            if '/324/' in url:
                features=[dict(attributes=dict(OBJECTID=i),geometry=dict(rings=[list(p.exterior.coords)]))
                          for i,p in enumerate([edge(-20,w=-.5),edge(20)])]
            return BytesIO(roads._json(dict(features=features,geometryType='esriGeometryPolygon',
                                             spatialReference=dict(wkid=2229))))
        with TemporaryDirectory() as folder,patch.object(roads,'urlopen',side_effect=reply) as calls:
            cache=Path(folder)
            land=roads._json(dict(features=[dict(properties=dict(CITY_NAME='Los Angeles',FEAT_TYPE='Land'),
                                                 geometry=sh.geometry.mapping(LAND))]))
            source=cache/'source'
            source.write_bytes(land)
            with patch.object(roads,'_land_source',return_value=dict(sha256=sha256(land).hexdigest())):
                roads.cache_land(cache,source)
                first=roads.fetch(graph,cache)
                self.assertEqual(first,roads.fetch(graph,cache))
                self.assertEqual(calls.call_count,3)
                s=sample(0,180)
                r=roads.reconstruct(s,cache)
                self.assertEqual(r['arms']['0']['width_ft'],40)
                s['center']=[1000,0]
                self.assertEqual(roads.reconstruct(s,cache)['flags'],['outside_source_windows'])


class PartialRoadway(TestCase):
    def test_far_pair_requires_uninterrupted_observations(self):
        def points(seq):
            return [(dict(station_ft=s,left_ft=34,right_ft=36),{7}) for s in seq]
        self.assertEqual(roads._far_components({'A':points([115,120,125,130,135])}),{7})
        for seq in [[115,120,130,135,140],[130,135,140,145,150],[20,25,30,35,40],[115,120,125,130]]:
            self.assertFalse(roads._far_components({'A':points(seq)}))
        pts=points([115,120,125,130,135])
        pts[1][0]['right_ft']=57
        self.assertFalse(roads._far_components({'A':pts}))

    def test_open_frontage_retains_only_paired_cuts(self):
        # Two short curb segments against long, uncurbed parcel frontages.
        s=sample(0,180)
        r=solve(s,[edge(-20,50,130,w=-.5),edge(20,50,130)],
                parcels=[edge(-20.5,w=-95),edge(20.5,w=95)])
        self.assertIn('paired_cuts_only',r['flags'])
        self.assertTrue(r['pavement'][150,400])
        self.assertFalse(r['pavement'][400,400])
        self.assertFalse(r['pavement'][50,400])
        self.assertFalse(r['pavement'][150,460])
        self.assertFalse(r['returns'])
        self.assertEqual(r['arms']['0']['width_ft'],40)
        self.assertIsNone(r['arms']['180']['width_ft'])
