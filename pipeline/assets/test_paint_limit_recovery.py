"""Independent shifted stop traces, known gaps and ambiguous ownership."""
import json
import unittest
from shapely.geometry import shape
import numpy as np

from paint_crossings import detect
from paint_limit_recovery import recover
from test_paint_crossings import scene


def isolated(station=47, slope=.39, **options):
    data,q,s = scene(edges=False,bars=[],slope=slope,**options)
    arm = data['arms'][0]
    arm.update(control='stop',external=dict(status='matched',control_in='stop',
        control_observations=[dict(applicable=True, kind='stop', along_ft=station)]))
    data['roads'] = dict(arms={'A': dict(width_ft=51,center_right_ft=0)})
    return data,q,s


def shifted(offset=15.8):
    data,q,s = scene(limit=False)
    data['arms'][0]['control'] = 'signal_context'
    data['roads'] = dict(arms={'A':dict(width_ft=55,center_right_ft=0)})
    features = detect(data)
    data['intensity'][(abs(s-(41+offset))<.9)&(q> -21)&(q< -1)] = .96
    return data,features,q,s


class LimitRecovery(unittest.TestCase):
    def test_skewed_stop_reconstructed_as_unresolved_only(self):
        data,_,_ = isolated()
        rows = recover(data,[],{})
        self.assertEqual(len(rows),1)
        row = rows[0]
        json.dumps(row,allow_nan=False)
        self.assertEqual(row['status'],'unresolved')
        self.assertFalse(row['release_authorized'])
        self.assertIn('ambiguous_class',row['flags'])
        self.assertIn('limit_recovery',row['flags'])
        self.assertEqual(row['family'],'limit_line')
        self.assertAlmostEqual(row['length_ft'],21.46,delta=1.7)
        self.assertTrue(shape(row['geometry']).is_valid)
        self.assertFalse(recover(data,rows,{}))
        self.assertFalse(recover(data,[dict(row,arm='B',family='crosswalk_edge')],{}))

    def test_shifted_stop_after_crossing_and_distant_line(self):
        data,features,_,_ = shifted()
        rows = recover(data,features,{})
        self.assertEqual(len(rows),1)
        for gap in rows[0]['crossing_gaps_ft']:
            self.assertAlmostEqual(gap,15.8,delta=1.)
        for offset in (1.5,22.):
            data,features,_,_ = shifted(offset)
            self.assertFalse(recover(data,features,{}))

    def test_duplicate_owner_or_service_or_alley_is_rejected(self):
        data,_,_ = isolated()
        arm = data['arms'][0]
        arm['street'] = 'North Alley'
        self.assertFalse(recover(data,[],{}))
        arm['street'] = 'Road'
        arm['external']['highway'] = 'service'
        self.assertFalse(recover(data,[],{}))
        arm['external'].pop('highway')
        data['arms'].append(dict(arm,id='B'))
        data['roads']['arms']['B'] = data['roads']['arms']['A']
        self.assertFalse(recover(data,[],{}))

    def test_record_without_paint_and_paint_without_local_record(self):
        self.assertFalse(recover(isolated(limit=False)[0],[],{}))
        self.assertFalse(recover(isolated(station=75)[0],[],{}))
        data,_,_ = isolated()
        ext = data['arms'][0]['external']
        ext['inbound'] = False
        self.assertFalse(recover(data,[],{}))
        ext.pop('inbound')
        ext['control_observations'][0]['applicable'] = False
        self.assertFalse(recover(data,[],{}))

    def test_crosswalk_pair_rejected_and_mask_gap_never_bridged(self):
        data,q,s = isolated(slope=.05)
        data['intensity'][(abs(s-37)<.88)&(q> -21)&(q< -1)] = .96
        self.assertFalse(recover(data,[],{}))
        data,q,s = isolated()
        data['valid'][(abs(q+11)<.6)&(abs(s-47)<1.5)] = False
        # The visible half still has its own two-sided ridge. The fitted
        # polygon may preserve it only with explicit partial-coverage flags.
        rows = recover(data,[],{})
        self.assertEqual(len(rows),1)
        row = rows[0]
        self.assertIn('partial',row['flags'])
        self.assertEqual(row['status'],'unresolved')
        theta = np.radians(data['arms'][0]['outbound_deg'])
        points = np.asarray(row['geometry']['coordinates'][0])-data['center']
        offsets = points @ [np.cos(theta),-np.sin(theta)]
        self.assertTrue(offsets.min()>=-10.4 or offsets.max()<=-11.6)

    def test_unresolved_crossing_and_missing_control_abstain(self):
        data,features,_,_ = shifted()
        features[0]['flags'] = ['arm_assignment_needs_review']
        self.assertFalse(recover(data,features,{}))
        features[0]['flags'] = []
        data['arms'][0]['control'] = 'unknown'
        self.assertFalse(recover(data,features,{}))


if __name__ == '__main__':
    unittest.main()
