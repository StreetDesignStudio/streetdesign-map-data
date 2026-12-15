"""Synthetic, offline checks of directional evidence extraction and abstention."""
import json
import unittest
from copy import deepcopy

from paint_osm import TO_FT, lane_facts, match


def junction():
    xy=[-118.3,34.05]
    x,y=TO_FT(*xy)
    arms={k:dict(street=street,bearing=b,node='J') for k,street,b in
          [('A','W Major Blvd',270),('B','W Major Blvd',90),
           ('C','Side St',0),('D','Side St',180)]}
    graph=dict(arms=arms,nodes={'J':dict(kind='junction',legs=list(arms),xy=xy)})
    ways=[dict(id=11,version=2,edit='2026',refs=[1,2,3,4,5],
               points=[[x+i,y] for i in (-90,-48,0,42,100)],
               tags={'highway':'primary','name':'West Major Boulevard',
                     'lanes':'5','lanes:forward':'3','lanes:backward':'2',
                     'turn:lanes:forward':'left||through;right','cycleway:right':'lane',
                     'parking:both':'no','lanes:bus:forward':'1'}),
          dict(id=12,version=1,edit='2024',refs=[6,3,7],
               points=[[x,y+i] for i in (-95,0,95)],
               tags={'highway':'residential','name':'Side Street','lanes':'2'})]
    points={2:dict(tags={'highway':'traffic_signals','traffic_signals:direction':'forward'},version=1),
            3:dict(tags={'highway':'traffic_signals'},version=2),
            4:dict(tags={'highway':'stop','direction':'forward'},version=2)}
    return graph,ways,points


class DirectionalMatch(unittest.TestCase):
    def test_through_way_has_two_separate_end_directions(self):
        g,w,n=junction()
        initial=deepcopy((g,w,n))
        rows=match(g,w,n)
        self.assertEqual(initial,(g,w,n))
        self.assertEqual(set(rows),set(g['arms']))
        self.assertTrue(all(x['status']=='matched' for x in rows.values()))
        west,east=rows['A'],rows['B']
        self.assertEqual([west['lanes_in'],west['lanes_out']],[3,2])
        self.assertEqual([east['lanes_in'],east['lanes_out']],[2,3])
        self.assertEqual(west['turns_in'],['left','','through;right'])
        self.assertIsNone(east['turns_in'])
        self.assertEqual(west['cycleway'],{'cycleway:right':'lane'})
        self.assertEqual(west['transit'],{'lanes:bus:forward':'1'})
        self.assertEqual(west['parking'],{'parking:both':'no'})
        self.assertIsNone(rows['C']['lanes_in'])
        self.assertIsNone(rows['C']['inbound'])
        self.assertTrue(all(r['provisional'] and not r['release_authorized'] for r in rows.values()))
        self.assertNotIn('points',json.dumps(rows))
        self.assertNotIn('coordinates',json.dumps(rows))

    def test_direct_and_junction_controls_are_separate(self):
        g,w,n=junction()
        rows=match(g,w,n)
        self.assertEqual(rows['A']['control_in'],'signal')
        self.assertIsNone(rows['B']['control_in'])
        self.assertEqual(rows['B']['junction_control'],'signal')
        self.assertIsNone(rows['C']['control_in'])
        n[4]['tags']['direction']='backward'
        self.assertEqual(match(g,w,n)['B']['control_in'],'stop')
        n[4]['tags']['stop:direction']='forward'
        self.assertIsNone(match(g,w,n)['B']['control_in'])
        n[4]['tags']={'highway':'traffic_signals','traffic_signals:direction':'both'}
        self.assertIsNone(match(g,w,n)['B']['control_in'])

    def test_colliding_sources_do_not_choose_a_winner(self):
        g,w,n=junction()
        n[1]={'tags':{'highway':'stop','direction':'forward'},'version':1}
        row=match(g,w,n)['A']
        self.assertIsNone(row['control_in'])
        self.assertIn('contradictory_controls',row['flags'])
        w[0]['tags']['oneway']='-1'
        self.assertIsNone(match(g,w,n)['A']['inbound'])

    def test_reversed_oneway_and_driver_order(self):
        tags={'oneway':'-1','lanes':'2','turn:lanes':'left|right'}
        self.assertEqual(lane_facts(tags,'backward')['turns_in'],['left','right'])
        self.assertTrue(lane_facts(tags,'backward')['inbound'])
        self.assertFalse(lane_facts(tags,'forward')['inbound'])
        self.assertIsNone(lane_facts(tags,'forward')['lanes_in'])
        self.assertEqual(lane_facts(tags,'forward')['lanes_out'],2)

    def test_partial_and_variable_directional_data(self):
        a=lane_facts({'lanes':'4','turn:lanes':'left||right'},'forward')
        self.assertIsNone(a['inbound'])
        self.assertIsNone(a['turns_in'])
        self.assertIsNone(a['lanes_in'])
        b=lane_facts({'lanes:forward':'2','turn:lanes:forward':'left||right'},'forward')
        self.assertIsNone(b['turns_in'])
        self.assertIn('turn_count_conflict',b['flags'])
        for t in ({'oneway':'reversible'},{'oneway:conditional':'yes @ (Mo-Fr)'},
                  {'lanes':'3','lanes:backward':'2','lanes:forward':'2'},
                  {'oneway':'yes','lanes:backward':'1'}):
            self.assertIsNone(lane_facts(t,'forward')['inbound'])

    def test_shared_geometry_or_parallel_segment_ambiguity(self):
        g,w,n=junction()
        other=deepcopy(w[0])
        other['id']=19
        self.assertEqual(match(g,w+[other],n)['A']['status'],'ambiguous_approach')
        g['nodes']['K']=deepcopy(g['nodes']['J'])
        self.assertEqual(match(g,w,n)['A']['status'],'shared_anchor')

    def test_grade_direction_name_and_distance_gates(self):
        for change in ({'layer':'1'},{'bridge':'yes'},{'tunnel':'yes'},
                       {'name':'East Major Boulevard'},{'access':'private'}):
            g,w,n=junction()
            w[0]['tags'].update(change)
            self.assertEqual(match(g,w,n)['A']['status'],'no_joint_anchor')
        g,w,n=junction()
        g['arms']['A']['bearing']=240
        self.assertEqual(match(g,w,n)['A']['status'],'no_matching_approach')
        g['nodes']['J']['xy'][1]+=.001
        self.assertEqual(match(g,w,n)['A']['status'],'no_joint_anchor')
        g['nodes']['J']['kind']='possible'
        self.assertEqual(match(g,w,n)['A']['status'],'topology_hold')


if __name__=='__main__':
    unittest.main()
