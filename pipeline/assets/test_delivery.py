"""Synthetic regression cases. No fixture earns field or publication credit."""
from copy import deepcopy
from datetime import date
import gzip
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import shapely as sh
import crosswalk_audit as cw
import delivery_history as hist
import delivery_inputs as inputs
import delivery_products as products
from delivery_steps import steps_for
import la_delivery as tracker
from la_rebuild import measure
from placement import digest, encode, file_digest, parse
import test_intersections as roads
import test_placement as tp


class PrivateRun(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.log=self.root/'history.sqlite'
        self.steps=[dict(zip(hist.COLUMNS,('Geometry','BLOCKED','Inspect','Held','Prevent publication',
                                          'Capture','Unclear','Acquire another angle'),strict=True))]
        self.when={'as_of':tp.WHEN}
        self.records={('check','A'):dict(complete=True,version='1'),
                      ('check','B'):dict(complete=False,version='1')}

    def save(self):
        return hist.checkpoint(self.log,self.when,self.steps,self.records)

    def test_same_counts_different_items_and_exact_retry(self):
        a=self.save()
        self.assertEqual(a['delta'],{'check/baseline':2})
        self.records['check','A']=dict(complete=False,version='2')
        self.records['check','B']['complete']=True
        b=self.save()
        self.assertEqual(b['delta'],{'check/passed_check':1,'check/reopened':1})
        self.assertEqual(self.save(),dict(b,repeated=True))
        del self.records['check','A']
        self.assertEqual(self.save()['delta'],{'check/absent_from_run':1})
        self.records['check','B']['version']='3'
        self.assertEqual(self.save()['delta'],{'check/version_changed':1})
        with sqlite3.connect(self.log) as db:
            self.assertEqual(db.execute('SELECT item,changed_in FROM latest_records').fetchall(),[('B',4)])
            self.assertEqual(db.execute('SELECT run FROM latest_steps').fetchone(),(4,))
            self.assertEqual(hist.recover(db)[2],self.records)

    def test_partial_write_rolls_back_and_manual_edits_fail(self):
        self.save()
        with sqlite3.connect(self.log) as db:
            db.execute("CREATE TRIGGER abort_run BEFORE INSERT ON changes "
                       "BEGIN SELECT RAISE(ABORT,'test interruption'); END")
            self.records['check','C']=dict(complete=True)
            with self.assertRaises(sqlite3.IntegrityError):
                self.save()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone(),(1,))
            db.execute('DROP TRIGGER abort_run')
            db.execute("UPDATE steps SET outcome='PASS'")
        with self.assertRaisesRegex(ValueError,'Changed delivery checkpoint'):
            self.save()

    def test_reject_backdated_empty_and_incomplete_claims(self):
        self.save()
        self.when['as_of']='2026-12-13'
        with self.assertRaisesRegex(ValueError,'Out-of-order'):
            self.save()
        del self.steps[0]['impact']
        with self.assertRaisesRegex(ValueError,'outcome step'):
            self.save()
        self.assertEqual(self.log.stat().st_mode & 0o777,0o600)

    def test_private_location_and_symlink(self):
        public=self.root/'another-site'/'public'
        public.mkdir(parents=True)
        (self.root/'alias').symlink_to(public)
        for prefix in (public,self.root/'alias',self.root/'htdocs',Path(__file__).resolve().parent):
            with self.assertRaises(ValueError):
                hist.safe_private(prefix/'history',self.root/'run')

    def test_failed_stage_has_action_output_and_impact_without_message(self):
        with self.assertRaises(RuntimeError):
            with measure(self.root,'placement_summary'):
                raise RuntimeError('private text')
        raw=(self.root/'production-events.jsonl').read_bytes()
        self.assertNotIn(b'private text',raw)
        entries=[parse(line) for line in raw.splitlines()]
        self.assertEqual([r['state'] for r in entries],['started','blocked'])
        for r in entries:
            self.assertTrue(all(r[k] for k in ('action','intermediate','impact')))

    def test_ledger_pin_missing_or_changed_and_cache_selection(self):
        root=self.root/'delivery'
        root.mkdir()
        doc=root/'reviews.jsonl'
        for raw,pin in [(b'',sha256(b'').hexdigest()),(b'{}',None),(b'{}','f'*64)]:
            doc.write_bytes(raw)
            with self.assertRaises(ValueError):
                inputs.checked_rows(doc,pin)
        self.assertEqual(inputs.checked_rows(doc,file_digest(doc)),[{}])
        with self.assertRaises(ValueError):
            inputs.checked_rows(None,file_digest(doc))
        args=tracker.arguments([str(self.root),str(self.root/'run'),'--cached'])
        spec=root/'inputs.json'
        for bad in [{'drafts':'true'},{'drafts':True},{'approve':True}]:
            spec.write_bytes(encode(bad))
            with self.assertRaises(ValueError):
                tracker.use_cache(args)
        spec.write_bytes(encode(dict(reviews_sha256=file_digest(doc),as_of=tp.WHEN)))
        tracker.use_cache(args)
        self.assertEqual((args.reviews,args.as_of),(doc,date.fromisoformat(tp.WHEN)))

    def test_held_rows_cannot_be_dropped_repeated_or_replaced(self):
        root=self.root/'private-placement'
        root.mkdir()
        source=root/'example.jsonl.gz'
        row=dict(jurisdiction='Los Angeles',row=1,reasons=['unreviewed'],observation_sha256='e'*64)
        record=encode(row)+b'\n'
        groups={'city/example':dict(held=1,reasons={'unreviewed':1})}
        pins={'example':sha256(record).hexdigest()}
        with patch.object(inputs,'REGIONAL',['example']),patch.object(inputs,'CITY_ROWS',pins):
            source.write_bytes(gzip.compress(record))
            self.assertFalse(inputs.city_records(self.root,groups)['example/1']['complete'])
            for raw in (b'',record*2,record.replace(b'unreviewed',b'accepted')):
                source.write_bytes(gzip.compress(raw))
                with self.assertRaises(ValueError):
                    inputs.city_records(self.root,groups)
            source.write_bytes(gzip.compress(record*2))
            pins['example']=sha256(record*2).hexdigest()
            with self.assertRaisesRegex(ValueError,'Invalid city hold'):
                inputs.city_records(self.root,groups)


class Endpoints(unittest.TestCase):
    def setUp(self):
        self.graph=roads.fixture()
        self.tasks=[dict(task_id=a+'/'+kind,kind=kind,leg_id=a,junction_id=arm['node'],
                         fingerprint='a',evidence_sha256='1',holds=[])
                    for a,arm in self.graph['arms'].items() for kind in inputs.paint.SUBJECTS]
        self.report={'paths':{p:dict(state='inspect_midblock',holds=[],version='v') for p in ('ab','b2')}}

    def join(self):
        return inputs.join_ends(self.tasks,self.graph,self.report)

    def test_side_arm_changes_dependency_even_if_count_is_same(self):
        first=self.join()
        self.assertTrue(first['ab']['complete'])
        self.assertFalse(first['b2']['complete'])
        lateral=next(t for t in self.tasks if t['task_id']=='a2/curb')
        lateral['evidence_sha256']='2'
        self.assertNotEqual(self.join()['ab']['version'],first['ab']['version'])
        lateral['holds']=['unseen']
        self.assertEqual(self.join()['ab']['holds'],['approach_checks'])

    def test_missing_or_double_check_and_missing_path(self):
        self.tasks[-1]=self.tasks[0]
        with self.assertRaisesRegex(ValueError,'duplicated'):
            self.join()
        self.setUp()
        del self.report['paths']['ab']
        with self.assertRaisesRegex(ValueError,'path denominator'):
            self.join()

    def test_completed_paint_cannot_pass_other_subjects(self):
        pilot={'crosswalk':{'archive':1,'curb_conflicts':1,'point_based':1}}
        summary=dict(scopes=dict(city=dict(held=1,inside=1,disputed=0)),drawing_audit=pilot,
            pilots={'Westwood first six':dict(drawing_audit=pilot)},curb_flags={},next_inspection=None,
            pins=dict(drawing_compare=None,products=None,hosted={}),tasks=dict(checked=11,checks=15),
            paint=dict(checked=11,checks=11,without_records=0),asset_comparison={},source_files=1,
            views=dict(overhead=11,street=11),paired_views=11,
            archives=1,draft_count=0,candidates=0,paths=dict(inspect=0,named=2,topology=1))
        states={r['step']:r['outcome'] for r in steps_for(summary)}
        self.assertEqual(states['Approach inspection'],'BLOCKED')
        self.assertEqual(states['Map and CAD delivery'],'NOT RUN')
        self.assertEqual(states['Public references'],'NOT RUN')

    def test_capture_state_does_not_turn_evidence_into_approval(self):
        self.assertEqual(inputs.usable_views(['repeated_image']),[])
        self.assertEqual(inputs.usable_views(['not_inspected']),[])
        self.assertEqual(inputs.usable_views(['unusable_street']),['overhead'])
        self.assertEqual(inputs.usable_views(['incomplete_overhead']),['street'])
        self.assertEqual(inputs.usable_views(['views_disagree']),['overhead','street'])


class Agency(unittest.TestCase):
    def test_id_set_crs_and_truncation(self):
        attrs={k:None for k in cw.FIELDS.split(',')}
        row=dict(attributes=dict(attrs,ID=1),geometry=dict(x=25,y=50))
        page=dict(spatialReference=dict(wkid=2229),geometryType='esriGeometryPoint',features=[row])
        box=[0,0,100,100]
        self.assertEqual(cw.read_page(page,[1],box),{1:row})
        for change in [dict(exceededTransferLimit=True),dict(features=[row,row]),dict(features=[]),
                       dict(geometryType='esriGeometryPolyline'),dict(spatialReference={'wkid':4326})]:
            with self.assertRaises(ValueError):
                cw.read_page(dict(page,**change),[1],box)
        with self.assertRaises(ValueError):
            cw.read_page(page,[2],box)

    def test_hull_matches_screen_for_multiple_points_and_shared_owners(self):
        def crossing(x):
            return sh.MultiLineString([[(x,0),(x+2,0)],[(x,2),(x+2,2)]])
        items={k:crossing(x) for k,x in enumerate([0,5,6,10,15])}
        points={n:sh.Point(x,1) for n,x in enumerate([1,6.5,10,11.5])}
        before=deepcopy(items)
        h,r=cw.support(items,points)
        self.assertEqual([cw.footprint_state(i,h,r) for i in items],[
            'one_point_in_hull','ambiguous','ambiguous','ambiguous','no_point_in_hull'])
        self.assertEqual(items,before)

    def test_unchanged_class_counts_do_not_mask_a_removal(self):
        def row(state):
            return dict(comparison=state,kind='limit_line',point_basis=False,flags=[],junctions=['A'])
        a=cw.counts(dict(records={'x':row('archive_only'),'y':row('draft_only')},draft_commit='v'),{'A'})
        self.assertEqual(a['limit_line'],dict(archive=1,point_based=0,curb_conflicts=0,same=0,
                                              draft_only=1,archive_only=1))


class ProductEvidence(unittest.TestCase):
    def setUp(self):
        job=tp.PlacementTests()
        job.setUp()
        self.addCleanup(job.doCleanups)
        f=tp.feature(asset_type='streetlight')
        self.man=job.build([f],{digest(f):job.approval(f)})
        self.root=job.root
        self.out=job.out
        self.when=date.fromisoformat(tp.WHEN)
        self.feed='street_lights'
        self.manpath=self.out/'manifest.json'
        self.locks={'socal_street_lights.geojsonl.gz':dict(sha256=file_digest(job.source)),
                    'geom1.geojson':dict(sha256=file_digest(job.boundaries))}
        self.roster={'checks':{self.feed:dict(source_records=1)}}
        self.features=tp.read(self.out/'verified.geojsonl.gz')
        self.assets=products.identities(self.features,self.when)
        self.row=dict(self.assets['asset-1'],asset_id='asset-1',layer_id=self.feed,verified=True)

    def approved(self):
        spec={'manifest':str(self.manpath.relative_to(self.root)),'sha256':file_digest(self.manpath)}
        return products.approved(self.root,self.feed,spec,self.locks,self.roster,self.when)

    def test_reconcile_inventory_and_full_history(self):
        self.assertEqual(self.approved(),self.features)
        self.roster['checks'][self.feed]['source_records']=2
        with self.assertRaisesRegex(ValueError,'Incomplete placement'):
            self.approved()
        self.roster['checks'][self.feed]['source_records']=1
        log=self.out/'history.jsonl.gz'
        log.write_bytes(gzip.compress(b''))
        self.man['outputs'][log.name]=file_digest(log)
        self.manpath.write_bytes(encode(self.man))
        with self.assertRaisesRegex(ValueError,'Inconsistent placement'):
            self.approved()

    def test_duplicate_unverified_changed_missing_and_cross_layer(self):
        def examine(*cad):
            return products.match(self.assets,dict(map=[self.row],cad=list(cad)))['asset-1']
        self.assertTrue(examine(self.row)['reports_agree'])
        self.assertFalse(examine(self.row)['complete'])
        self.assertEqual(examine()['cad'],'absent')
        for bad in [dict(geometry=None),dict(verified=False),dict(geometry=tp.point(10)),
                    dict(layer_id='another'),dict(review_sha256='0'*64),dict(asset_type='curb')]:
            self.assertFalse(examine(dict(self.row,**bad))['reports_agree'])
        with self.assertRaises(ValueError):
            examine(self.row,self.row)
        with self.assertRaises(ValueError):
            examine(dict(self.row,asset_id='wrong'))
        feature=deepcopy(self.features[0])
        feature['properties']['geometry_role']='control_site'
        self.assertEqual(products.identities([feature],self.when),{})
        with self.assertRaises(ValueError):
            products.identities(self.features,date(2027,1,2))

    def test_different_files_and_identical_assertions_never_prove_delivery(self):
        spec={'manifest':str(self.manpath.relative_to(self.root)),'sha256':file_digest(self.manpath)}
        data={'schema':'sds.placement-comparison.v1','source_commit':'a'*40,'site_commit':'b'*40,
              'as_of':tp.WHEN,'placements':{self.feed:spec}}
        doc=self.root/'receipt.json'
        for name in ('map','cad'):
            raw=self.root/name
            raw.write_bytes(('unproven '+name).encode())
            normalized=self.root/(name+'.json')
            normalized.write_bytes(encode([self.row]))
            data[name]=dict(site_commit=data['site_commit'],role=name,raw=name,raw_sha256=file_digest(raw),
                normalized=normalized.name,normalized_sha256=file_digest(normalized))
        doc.write_bytes(encode(data))
        def result():
            return products.reconcile(doc,file_digest(doc),{'sourceCommit':data['source_commit']},
                                      self.locks,self.roster,self.when)
        self.assertFalse(result()['asset-1']['complete'])
        (self.root/'cad').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'capture'):
            result()


if __name__=='__main__':
    unittest.main()
