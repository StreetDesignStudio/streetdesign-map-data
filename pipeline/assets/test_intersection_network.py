"""Offline tests with invented coordinates in survey feet, no real inspection claims."""
from datetime import datetime, timezone
from uuid import uuid4
import unittest

import shapely as sh
from shapely.geometry import mapping
import intersection_network as net
import review_inbox


class Network(unittest.TestCase):
    def setUp(self):
        self.land = sh.box(-1, -10, 600, 50)
        self.roads = {}
        self.events = []

    def road(self, oid, xy, name='Westwood', level='Surface'):
        self.roads[oid] = dict(geometry=mapping(sh.LineString(xy)),
            properties=dict(StName=name, StPostType='Blvd', Elevation=level))

    def add_node(self, uid, xy, next_xy, source, cross, candidate=False):
        meta = dict(id=uid, corridor='Westwood Blvd', cross=cross,
                    kind='candidate' if candidate else 'junction')
        self.events.append((sh.Point(xy), meta, [(sh.LineString([xy, next_xy]),
            dict(id=uid+'-1', source_id=source, street='A'))]))

    def build(self, warnings=()):
        return net.network(self.roads, self.land, self.events, dict(features=list(warnings)))

    def test_reversed_duplicate_preserves_sources_and_two_hundred_feet_of_checks(self):
        self.road(1, [(0, 0), (240, 0)])
        self.road(2, [(540, 0), (240, 0)])
        self.road(3, [(240, 0), (540, 0)])
        self.add_node('A', (0, 0), (100, 0), '1', 'Alpha')
        self.add_node('B', (540, 0), (440, 0), '2,3', 'Beta')
        _, legs, paths, lines, _ = self.build()
        net.coverage(paths, lines, self.events, self.land)
        path, = paths.values()
        self.assertEqual(path['ends'], ['A-1', 'B-1'])
        self.assertEqual(path['sources'], [1, 2, 3])
        self.assertEqual((path['ft'], path['outsideFt']), (540, 340))
        self.assertEqual(legs['A-1']['paths'], legs['B-1']['paths'])

    def test_cross_street_split_shorter_than_search_and_candidate(self):
        self.road(1, [(0, 0), (42, 0)], 'Other')
        self.add_node('A', (0, 0), (100, 0), '1', 'Other')
        self.add_node('B', (42, 0), (-58, 0), '1', 'Other', True)
        nodes, _, paths, _, _ = self.build()
        path, = paths.values()
        self.assertIsNone(path['route'])
        self.assertEqual(path['issues'], ['crossing', 'split'])
        self.assertEqual(nodes['A']['issues'], path['issues'])

    def test_no_crossing_gaps_forks_or_grade(self):
        self.road(1, [(0, 0), (50, 0)])
        self.road(2, [(50, 0), (60, 0)])
        self.road(3, [(50, 0), (60, 4)])
        self.road(4, [(60.01, 0), (90, 0)])
        self.road(5, [(90, 0), (110, 0)], level='Bridge')
        f = dict(properties=dict(source_id='1,2,3', reason='same_name_fork'),
                 geometry=dict(coordinates=[0, 0]))
        _, _, paths, _, alerts = self.build([f])
        self.assertEqual(len(paths), 5)
        self.assertEqual(len(alerts[0]['paths']), 3)
        self.assertEqual(sum('level' in p['issues'] for p in paths.values()), 1)
        self.assertTrue(all('open_end' in p['issues'] for p in paths.values()))

    def test_land_boundary_and_overlap(self):
        self.road(4, [(-50, 0), (900, 0)])
        _, _, paths, _, _ = self.build()
        path, = paths.values()
        self.assertEqual(path['ft'], 601)
        index = {'link': {}}
        zones = [(None, {'kind': 'junction'}, [(sh.LineString([(a, 0), (b, 0)]), {})])
                 for a, b in ((0, 100), (50, 150))]
        net.coverage(index, {'link': sh.LineString([(0, 0), (300, 0)])}, zones, self.land)
        self.assertEqual(index['link']['outsideFt'], 150)

    def test_browser_draft_is_pending_and_requires_matching_edition(self):
        release = {'sourceCommit': 'r', 'files': {'corridors.json': 'c'}}
        graph = dict(source='r', corridors='c',
            nodes={'N': dict(legs=['L'], kind='junction', xy=[1, 2])},
            arms={'L': dict(node='N', paths=['P'], version='v')},
            paths={'P': dict(ends=['L', None], ft=410)})
        target = dict(type='transition', category='transition', id='N', leg='L', xy=[1, 2],
                      path='P', version='v', station_ft=350, lanes=2, lines=[])
        draft = dict(target=target, id=str(uuid4()), created=datetime.now(timezone.utc).isoformat(),
                     edition='r', release=release['files'], note='Test', finding='Visible at source', evidence={})
        def ingest(net):
            return review_inbox.validate(draft, release, {}, {}, {}, net)
        self.assertEqual(ingest(graph)['state'], 'pending')
        for bad in [None, dict(graph, corridors='stale'), dict(graph, source='stale')]:
            with self.assertRaises(ValueError):
                ingest(bad)
        target['version'] = 'other'
        with self.assertRaises(ValueError):
            ingest(graph)
