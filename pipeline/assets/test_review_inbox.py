import copy
from datetime import datetime,timezone
import unittest
from uuid import uuid4
from review_inbox import validate

class Intake(unittest.TestCase):
    def setUp(self):
        self.release={'files':{'checks':'edition1'},'sourceCommit':'v1'}
        self.nodes={'N':{'kind':'junction','xy':[1,2],'legs':[['N-1']]}}
        self.positions={'P':{'properties':{'asset_class':'light'},'geometry':{'coordinates':[1,2]}}}
        self.tasks={'N-1/curb':'abc'}
        self.draft={'id':str(uuid4()),'created':datetime.now(timezone.utc).isoformat(),'target':{
            'type':'corridor','id':'N','leg':'N-1','category':'curb','xy':[1,2]},
            'edition':'v1','release':self.release['files'],'note':'Check return',
            'finding':'Visible at source','evidence':{}}

    def ingest(self,d):
        return validate(d,self.release,self.nodes,self.positions,self.tasks)

    def test_pending_only(self):
        result=self.ingest(self.draft)
        self.assertEqual((result['state'],result['fingerprint']),('pending','abc'))
        self.nodes['N']['kind']='candidate'
        with self.assertRaises(ValueError):self.ingest(self.draft)
        self.draft['target']['category']='topology'
        self.assertEqual(self.ingest(self.draft)['route'],'topology')

    def test_stale_altered_and_self_approved_block(self):
        for layer,mutations in [('target',{'leg':'other','xy':[0,2],'category':'ramp','decision':'accept'}),
                ('',{'release':{},'note':' ','accepted':True,'created':'2077-01-01T00:00:00Z','evidence':{'ground':{'reference':'','date':None}}})]:
            for k,v in mutations.items():
                d=copy.deepcopy(self.draft)
                (d[layer] if layer else d)[k]=v
                with self.assertRaises((KeyError,ValueError),msg=k):self.ingest(d)

    def test_curb_join_only_to_original(self):
        self.draft['target']={'type':'curb','id':'P','category':'light','xy':[1,2]}
        self.assertEqual(self.ingest(self.draft)['source'],self.positions['P'])
        self.draft['target']['xy']=[1.1,2]
        with self.assertRaises(ValueError):self.ingest(self.draft)

    def test_uncorroborated_observation_has_no_source_assignment(self):
        self.draft['target']={'type':'observation','id':'A','layer':'map','record':'123','category':'post','xy':[1,2]}
        result=self.ingest(self.draft)
        self.assertEqual(result['route'],'identify_source_and_jurisdiction')
        self.assertNotIn('source',result)

if __name__=='__main__':unittest.main()
