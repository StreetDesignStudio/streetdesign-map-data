"""Synthetic, offline comparisons for the LADOT crosswalk supplement."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import engineering_crossings as c
from placement import digest, encode, file_digest


def row(key, style=None):
    properties={name:None for name in c.base.FIELDS.split(',')}
    properties.update(ID=key, ObjectID=key, Primary_St='A', Cross_Stre='B', Location=90)
    if style is not None:
        properties.update(MarkingTypeDesc=style, ControlTypeDesc='Signal', CrosswalkColorCodeDesc='White')
    return dict(geometry=dict(x=10+key, y=35),attributes=properties)


def page(items):
    box=[0,0,100,100]
    ids=[r['attributes']['ID'] for r in items]
    reply=dict(features=items,geometryType='esriGeometryPoint',spatialReference=dict(wkid=2229))
    return dict(box=box,ids=ids,page=reply,sha256=digest([box,ids,reply]))


def packet(entry):
    fields=[dict(name=v,type='esriFieldTypeOID' if v=='ID' else 'other') for v in c.FIELDS.split(',')]
    return dict(metadata=dict(fields=fields,id=4,name='Crosswalks',geometryType='esriGeometryPoint'),
                source=c.LAYER, queryFields=c.FIELDS, pages=[entry], windows=[entry['box']],
                retrieved=datetime.now(timezone.utc).isoformat())


class AgencyTypes(TestCase):
    def setUp(self):
        self.raw={i:row(i) for i in [1,2,3]}
        self.owners={str(i):dict(junctions=['junction'],drawings=['f'],version=digest(r))
                     for i,r in self.raw.items()}
        self.styles={i:row(i,t) for i,t in enumerate(('Ladder','Continental','Standard'),1)}

    def test_no_style_vote_or_implicit_homogenization(self):
        self.owners['3']['junctions'].append('second')
        out,difference=c.compare(self.owners,self.raw,self.styles)
        self.assertFalse(any(difference.values()))
        self.assertEqual([out[k]['pattern'] for k in ('1','2','3')],['Ladder','Continental','Standard'])
        self.assertIn('mixed_pattern_at_junction',out['1']['flags'])
        self.assertIn('mixed_pattern_at_junction',out['2']['flags'])
        self.assertIn('junction_ambiguous',out['3']['flags'])
        self.assertNotIn('mixed_pattern_at_junction',out['3']['flags'])
        self.assertTrue(all(not x['complete'] and 'source_date_unset' in x['flags'] for x in out.values()))

    def test_identifier_alone_cannot_reconcile_drift(self):
        self.styles[1]['geometry']['x']+=1
        self.styles[2]['attributes']['Location']=180
        self.styles[3]['attributes']['MarkingTypeDesc']=None
        out,_=c.compare(self.owners,self.raw,self.styles)
        self.assertTrue(all(r['pattern'] is None for r in out.values()))
        self.assertEqual(out['1']['offset_ft'],1)
        self.assertIn('source_attributes_disagree',out['2']['flags'])
        self.assertEqual(out['2']['differences'],['Location'])
        self.assertIn('pattern_unresolved',out['3']['flags'])
        self.raw[2]['attributes']['Date_']=0
        with self.assertRaisesRegex(ValueError,'edition'):
            c.compare(self.owners,self.raw,self.styles)

    def test_truncated_or_missing_attributes_rejected(self):
        items=list(self.styles.values())
        for reason in ('ids','digest','truncated','crs','duplicate','missing'):
            e=page(deepcopy(items))
            if reason=='ids':
                e['ids'].append(10)
            elif reason=='truncated':
                e['page']['exceededTransferLimit']=True
            elif reason=='crs':
                e['page']['spatialReference']['wkid']=4326
            elif reason=='duplicate':
                e['page']['features'].append(items[0])
            elif reason=='missing':
                del e['page']['features'][0]['attributes']['MarkingTypeDesc']
            e['sha256']=digest([e['box'],e['ids'],e['page']]) if reason!='digest' else '0'*64
            with self.assertRaises(ValueError,msg=reason):
                c.read_page(e)

    def test_keep_mismatch_out_of_scope_and_account_for_missing(self):
        items=[self.styles[1],self.styles[2],row(4,'Standard')]
        data=packet(page(items))
        with TemporaryDirectory() as folder, patch.object(c.base,'windows',return_value=data['windows']):
            source=Path(folder)/'styles.json'
            source.write_bytes(encode(data))
            args=({},dict(points=self.owners),source,file_digest(source),self.raw)
            with self.assertRaisesRegex(ValueError,'only_ladot'):
                c.audit(*args)
            envelope={}
            out=c.audit(*args,envelope)
            self.assertEqual(envelope['only_ladot'],[4])
            self.assertEqual(envelope['only_navigatela'],[3])
            self.assertIn('missing_ladot_point',out['3']['flags'])
            self.assertNotIn('4',out)
            source.write_bytes(encode(data)+b' ')
            with self.assertRaisesRegex(ValueError,'snapshot'):
                c.audit(*args,envelope)
