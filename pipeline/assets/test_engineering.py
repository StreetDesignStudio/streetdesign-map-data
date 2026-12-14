"""Offline regression tests for interpretation, referrals and historical context."""
from copy import deepcopy
from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch

import delivery_inputs
import engineering
import engineering_prior
import marking_review
from placement import digest


def review(decisions):
    present = 'confirm' in decisions.values()
    basis = dict(version='current', owner='Fixture city', authority_basis='Owner inventory',
                 checker='Checker', observed='One stripe' if present else 'Clear approach',
                 alternative='Reflection', movement='Westbound', reason='Compared lane positions',
                 addressed={'assign_to_movement': 'Resolved by tracing the approach'},
                 finding='present' if present else 'absent_on_arm', basis='dated_views')
    return dict(reviewer='Inspector', decisions=decisions, engineering=basis)


class Decisions(unittest.TestCase):
    def setUp(self):
        self.task = dict(interpretation=dict(version='current', flags=['assign_to_movement']))
        self.row = review({'x':'confirm'})

    def test_context_finding_and_checker(self):
        self.assertEqual(engineering.judgment(self.task, self.row), 'documented')
        self.assertEqual(engineering.judgment(self.task, None), 'no_decision')
        for field, value in [('version', 'previous'), ('checker', ' INSPECTOR '),
                             ('alternative', ' one STRIPE '), ('finding', 'absent_on_arm'),
                             ('basis', 'inferred_pattern'), ('addressed', {}),
                             ('addressed', {'assign_to_movement':'Checked', 'other':'Extra'})]:
            with self.subTest(field=field), patch.dict(self.row['engineering'], {field:value}):
                self.assertNotEqual(engineering.judgment(self.task, self.row), 'documented')
        referral = review({'x':'other_leg'})
        self.assertEqual(engineering.judgment(self.task, referral), 'documented')
        referral['engineering']['finding'] = 'present'
        self.assertEqual(engineering.judgment(self.task, referral), 'finding_conflict')

    def test_placeholders_cannot_settle_an_engineering_question(self):
        for placeholder in (' Pending ', 'unsure', 'unknown', 'TBD', ''):
            for field in ('checker','owner','authority_basis','observed','alternative',
                          'reason','movement','addressed'):
                value = {'assign_to_movement':placeholder} if field == 'addressed' else placeholder
                with self.subTest(field=field, placeholder=placeholder), \
                     patch.dict(self.row['engineering'], {field:value}):
                    self.assertNotEqual(engineering.judgment(self.task, self.row), 'documented')

    def test_stale_owner_reopens_entire_referral_chain(self):
        # A refers x to B. B confirms x but refers y to C. C alone confirms y.
        # Process A first so a single forward pass cannot mask a missed dependency.
        graph = dict(arms={}, nodes={}, paths={})
        tasks, submissions = [], []
        refs = {k:dict(subject='lane_line', flags=[]) for k in ('x','y')}
        for arm, answers in [('a', {'x':'other_leg'}), ('b', {'x':'confirm','y':'other_leg'}),
                             ('c', {'y':'confirm'})]:
            node = arm.upper()
            graph['nodes'][node] = dict(kind='junction', legs=[arm], issues=[])
            graph['arms'][arm] = dict(version='arm-'+arm, node=node, paths=[])
            for kind in marking_review.SUBJECTS:
                key = arm+'/'+kind
                tasks.append(dict(task_id=key, fingerprint=digest(key), kind=kind,
                                  records=list(answers) if kind=='lane_line' else [],
                                  leg_id=arm, junction_id=node, **deepcopy(self.task)))
            row = review(answers)
            key = arm+'/lane_line'
            row.update(task_id=key, fingerprint=digest(key), inspected='2026-12-13',
                       notes='Fixture comparison', uncertain=False, geometry_checked=True,
                       omissions_checked=True)
            for view in ('overhead','street'):
                row[view] = dict(full_leg_clear=True, count=list(answers.values()).count('confirm'),
                                 details='Fixture', captures=[dict(sha256=digest([key,view]))])
            submissions.append(row)

        def assess():
            # Exercise actual ownership, evidence agreement and engineering gates.
            # Image decoding is covered separately by test_marking_review.
            with patch.object(marking_review, 'capture_ok', return_value=True):
                delivery_inputs.assess(tasks, refs, graph, submissions, [],
                                       as_of=date(2026,12,14), earliest=date(2026,1,1),
                                       evidence=Path(__file__).parent)
            return {t['leg_id']:t['holds'] for t in tasks if t['kind']=='lane_line'}

        self.assertEqual(assess(), {'a':[], 'b':[], 'c':[]})
        with patch.dict(next(t for t in tasks if t['task_id']=='c/lane_line'),
                        pending_corrections={'proposal':'revision'}):
            holds = assess()
            self.assertIn('pending_measured_correction',holds['c'])
            self.assertIn('unresolved_other_leg',holds['a'])
        with patch.dict(submissions[-1]['engineering'], version='stale'):
            holds = assess()
            self.assertIn('engineering_stale_or_missing_context', holds['c'])
            self.assertIn('unresolved_other_leg', holds['b'])
            self.assertIn('unresolved_other_leg', holds['a'])
        self.assertEqual(assess(), {'a':[], 'b':[], 'c':[]})


class Patterns(unittest.TestCase):
    def setUp(self):
        self.model = dict(approach_control='signal', left_turn_pocket=False, one_way=False,
                          aerial_observed_lanes=4, fused_lanes=4, width_residual_ft=0,
                          has_dycl_observed=True, occlusion_fraction=0)
        self.control = dict(control='signal_context')
        self.refs = {
            'd':dict(subject='centerline', attributes=dict(kind='double_yellow', pattern='double_yellow')),
            's':dict(subject='centerline', attributes=dict(kind='solid_yellow', pattern='solid_yellow')),
            'b':dict(subject='centerline', attributes=dict(kind='dashed_yellow', pattern='broken_yellow')),
        }

    def compare(self, kind, keys=()):
        task = dict(kind=kind, records=list(keys))
        return engineering.compare_prior(task, self.model, self.control, self.refs)

    def test_missing_lane_count_is_not_disagreement(self):
        for lanes in (0, 3, 4):
            self.model['aerial_observed_lanes'] = lanes
            with self.subTest(lanes=lanes):
                flags = self.compare('lane_line')
                self.assertEqual('lane_counts_differ' in flags, lanes == 3)
                self.assertEqual('no_aerial_lane_count' in flags, lanes == 0)

    def test_compare_double_yellow_only_to_double_yellow(self):
        for observed in (True, False):
            self.model['has_dycl_observed'] = observed
            for keys in ([], ['b'], ['s'], ['s','b'], ['d'], ['b','d']):
                with self.subTest(observed=observed, keys=keys):
                    flags = self.compare('centerline', keys)
                    self.assertEqual('old_detection_without_current_candidate' in flags,
                                     observed and 'd' not in keys)
                    self.assertEqual('candidate_without_old_detection' in flags,
                                     not observed and 'd' in keys)

    def test_changed_agency_point_invalidates_context_without_styles(self):
        points = {'1':dict(version=digest('before'), junctions=['A'], drawings=['stripe']),
                  '2':dict(version=digest('unrelated'), junctions=['B'], drawings=[])}
        audit = dict(points=points)
        before = engineering.site_context(['1'], audit, {})
        points['2']['version'] = digest('unrelated edit')
        self.assertEqual(before, engineering.site_context(['1'], audit, {}))
        points['1']['version'] = digest('changed attributes, same assigned drawing')
        after = engineering.site_context(['1'], audit, {})
        self.assertNotEqual(before['version'], after['version'])
        self.assertEqual(before['types'], [])
        self.assertNotEqual(before['version'], engineering.site_context([], audit, {})['version'])


class HistoricalLinks(unittest.TestCase):
    def setUp(self):
        self.node = dict(xy=[-118.44,34.05], corridor='Westwood Blvd', cross='Ohio Ave',
                         legs=['a'], kind='junction', issues=[])
        self.graph = dict(nodes={'A':self.node}, arms={
            'a':dict(node='A', street='Westwood Blvd', bearing=359, version='a1')})
        self.leg = dict(street_class='Major', approach_control='signal', curb_to_curb_ft=60,
                        one_way=False, divided_carriageway=False, expected_template='2+2',
                        aerial_observed_lanes=4, fused_lanes=4, allocated_width_ft=61,
                        has_dycl_observed=True, has_crosswalk_observed=True,
                        has_stop_bar_observed=False, bike_lane_sides=0, parking_lane_sides=2,
                        left_turn_pocket=False, occlusion_fraction=.4, aerial_effective_weight=.5,
                        prior_vs_image_agreement=.75, street_name='Westwood BL', leg_hdg_deg=1)
        self.old = dict(id='one', name='OHIO AV / WESTWOOD BL', lon=-118.44, lat=34.05,
                        lane_configurations=[self.leg], control_type='signalized',
                        source_scores={}, fused_confidence=.8)
        self.reports = {'Westwood Blvd':dict(intersections=[self.old])}

    def test_distinguish_missing_prior_and_unique_link(self):
        absent, raw = engineering_prior.bind(self.graph, {})
        self.assertEqual(raw, {})
        self.assertEqual(absent['a']['status'], 'unavailable')
        self.assertIsNone(absent['a']['model'])
        linked, raw = engineering_prior.bind(self.graph, self.reports)
        self.assertEqual(linked['a']['status'], 'matched')
        self.assertIs(linked['a']['complete'], False)
        self.assertEqual(linked['a']['model']['angle_error_deg'], 2)
        self.assertEqual(linked['a']['model']['width_residual_ft'], -1)
        self.assertEqual(raw['Westwood Blvd/one']['matches'], {'0':'a'})
        self.assertNotEqual(linked['a']['version'], absent['a']['version'])

    def test_same_heading_alone_does_not_establish_identity(self):
        for field, value in [('street_name',''), ('street_name','Ohio Ave'), ('leg_hdg_deg',179)]:
            with self.subTest(field=field, value=value), patch.dict(self.leg, {field:value}):
                linked, raw = engineering_prior.bind(self.graph, self.reports)
                self.assertEqual(linked['a']['status'], 'unresolved_arm')
                self.assertIsNone(linked['a']['model'])
                self.assertEqual(raw['Westwood Blvd/one']['matches'], {})
        for field, value in [('name','OTHER AV / WESTWOOD BL'), ('lat',34.06)]:
            with self.subTest(field=field), patch.dict(self.old, {field:value}):
                linked, _ = engineering_prior.bind(self.graph, self.reports)
                self.assertEqual(linked['a']['status'], 'no_site_match')

    def test_multiple_possible_sites_in_either_direction(self):
        reports = self.reports['Westwood Blvd']['intersections']
        reports.append(dict(self.old, id='two', lat=34.05001))
        linked, raw = engineering_prior.bind(self.graph, self.reports)
        self.assertEqual(linked['a']['status'], 'ambiguous_site')
        self.assertEqual(len(linked['a']['sites']), 2)
        self.assertTrue(all(not item['matches'] for item in raw.values()))
        reports.pop()
        self.graph['nodes']['B'] = dict(self.node, xy=[-118.44,34.05001], legs=['b'])
        self.graph['arms']['b'] = dict(self.graph['arms']['a'], node='B')
        linked, raw = engineering_prior.bind(self.graph, self.reports)
        self.assertEqual(raw['Westwood Blvd/one']['nodes'], ['A','B'])
        self.assertTrue(all(v['status']=='ambiguous_site' and v['model'] is None for v in linked.values()))

    def test_multiple_arms_cannot_share_an_old_detection(self):
        self.graph['arms']['b'] = dict(self.graph['arms']['a'], bearing=4)
        self.node['legs'].append('b')
        linked, raw = engineering_prior.bind(self.graph, self.reports)
        self.assertTrue(all(v['status']=='unresolved_arm' and v['model'] is None for v in linked.values()))
        self.assertEqual(raw['Westwood Blvd/one']['matches'], {})


class AcquisitionTests(unittest.TestCase):
    def test_weight_only_orders_searches(self):
        signal=dict(control="signal_context",inbound_deg=90)
        sign=dict(control="stop",inbound_deg=270)
        prior=dict(width_residual_ft=0,aerial_observed_lanes=2,aerial_effective_weight=.54)
        acquire=engineering.acquisition
        self.assertEqual(acquire("arrow",signal,prior)["action"],"identify_controlled_movement")
        self.assertEqual(acquire("arrow",sign,prior)["action"],"replace_obscured_view")
        self.assertEqual(acquire("lane_line",sign,None)["action"],"obtain_lane_count")
        self.assertEqual(acquire("lane_line",sign,dict(prior,aerial_effective_weight=.9))["action"],
                         "measure_in_both_views")
        self.assertEqual(acquire("centerline",sign,dict(prior,width_residual_ft=-1))["action"],
                         "remeasure_section")
        self.assertIsNone(acquire("curb",sign,prior)["lane_image_weight"])

    def test_section_before_symbols(self):
        def row(kind,weight):
            return dict(kind=kind,task_id=kind,interpretation=dict(priority="inspect",
                        acquisition=dict(lane_image_weight=weight)))
        self.assertLess(engineering.order(row("curb",None)),engineering.order(row("arrow",.2)))
        self.assertLess(engineering.order(row("arrow",.3)),engineering.order(row("arrow",.9)))


class OperatorTests(unittest.TestCase):
    def test_shared_record_cannot_escape_replacement_hold(self):
        from la_delivery import bind_corrections
        tasks=[dict(task_id=a,records=[v]) for a,v in zip('abc','xxy')]
        bind_corrections(tasks,dict(proposed=dict(task_id='a',version='v1',replacement_sha256=digest('x'))))
        self.assertEqual(tasks[0]['pending_corrections'],{'proposed':'v1'})
        self.assertEqual(tasks[1]['pending_corrections'],{'proposed':'v1'})
        self.assertNotIn('pending_corrections',tasks[2])

    def test_proposal_cannot_vanish_on_replay(self):
        from tempfile import TemporaryDirectory
        import delivery_history as history
        step=[dict.fromkeys(history.COLUMNS,'Measured change') | {'outcome':'BLOCKED'}]
        with TemporaryDirectory() as root:
            path=Path(root)/'private.sqlite'
            records={('correction','a'):dict(complete=False,version='v1'),
                     ('check','a'):dict(complete=False)}
            def save():
                return history.checkpoint(path,dict(as_of='2026-12-14'),step,records)
            self.assertEqual(save()['run'],1)
            with patch.dict(records[('correction','a')],version='v2'):
                with self.assertRaisesRegex(ValueError,'correction'):
                    save()
            self.assertTrue(save()['repeated'])
            del records[('correction','a')]
            with self.assertRaisesRegex(ValueError,'correction'):
                save()

    def test_private_tables_keep_identifiers_and_escape_formulas(self):
        import engineering_work as w
        import csv
        from io import StringIO
        content=w.table([dict(label=' =x',items=['ar:123','ar:124'],balance=-2.3)])
        self.assertEqual(list(csv.reader(StringIO(content.decode('utf-8-sig'))))[1],
                         ["' =x",'ar:123 | ar:124','-2.3'])
