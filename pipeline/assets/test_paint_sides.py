"""Cross-section continuity, component identity and spatially limited corroboration."""
import unittest
from paint_sides import attach,totals
from paint_intervals import collection


def stripe(x,a,b,id,group,state='reconstructed',issues=None,spans=None):
    return dict(id=id,arm='A',group=group,family='longitudinal',status=state,issues=issues or [],
        thin=dict(status='supported',ridge_spans_ft=spans if spans is not None else [[0,b-a]]),
        geometry=dict(type='LineString',coordinates=[[6400000+x,1800000+a],[6400000+x,1800000+b]]))


def fixture_record(entities):
    t=dict(id='T',groups=['left','right'],flags=['unresolved_boundary_evidence'],
           samples=[[s,5,10] for s in range(10,31,2)],sample_groups=[['left','right']]*11,
           observed_band_ft=20,direction='unknown',direction_evidence=[])
    r=dict(arms=[dict(id='A',outbound_deg=0)],center=[6400000,1800000],entities=entities,
           flow={'A':dict(tracks=[t],control=dict(basis='unknown'))})
    attach(r,r['flow'],entities)
    p=[e['properties'] for e in collection({'R':r})['features']]
    return t,p,totals({'R':r})


class Sections(unittest.TestCase):
    def setUp(self):
        self.left=stripe(0,10,30,'L','left')

    def test_air_support_stays_local(self):
        t,p,m=fixture_record([self.left,stripe(10,10,30,'R','right',spans=[[2,10],[15,17]])])
        self.assertEqual([(v['start_ft'],v['end_ft']) for v in p if v['paired_ridge']],[(12,20)])
        self.assertEqual(m['paired_ridge_ft'],8)
        self.assertEqual(m['continuous_ft'],20)
        self.assertTrue(all(v['release_authorized'] is False and v['direction']=='unknown' for v in p))

    def test_dashes_do_not_poison_or_bridge_one_another(self):
        t,p,m=fixture_record([self.left,stripe(10,10,18,'R1','right'),stripe(10,20,30,'R2','right','unresolved',['weak_laser_support'])])
        self.assertEqual(len(p),2)
        self.assertEqual(m['paired_fit_ft'],8)
        self.assertEqual(m['paired_ridge_ft'],8)
        self.assertEqual(m['unsupported_transition_ft'],2)
        self.assertEqual(p[1]['sides']['right']['ids'],['R2'])
        self.assertEqual(m['partial_recovery'],1)

    def test_reject_contradiction(self):
        t,p,m=fixture_record([self.left,stripe(10,10,30,'R','right','contradicted')])
        self.assertFalse(p)
        self.assertEqual(m['unsupported_transition_ft'],20)

    def test_a_double_line_needs_both_components(self):
        t,p,m=fixture_record([self.left,stripe(9,10,30,'R1','right'),stripe(11,10,30,'R2','right',spans=[])])
        self.assertEqual(p[0]['sides']['right']['ids'],['R1','R2'])
        self.assertEqual(m['paired_ridge_ft'],0)
