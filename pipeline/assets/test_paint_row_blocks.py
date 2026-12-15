import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import importlib.util
import shapely as sh
from paint_row_blocks import build,write,verify
from test_paint_row_fit import fixture
from paint_row_fit import refine


def sample():
    sc,_,_,es=fixture(36,.25)
    del es[4]
    fitted=list(refine(sc,es).values())
    x,y=sc['center']
    road=sh.geometry.mapping(sh.box(x-100,y-100,x+100,y+100))
    return {'test':dict(roads=dict(geometry=road),entities=fitted)}


class RowTemplates(unittest.TestCase):
    def test_one_definition_and_no_new_stations(self):
        rows,excluded=build(sample())
        self.assertFalse(excluded)
        group,=rows.values()
        self.assertEqual([e['slot'] for e in group],[0,1,2,3,5,6,7,8])

    def test_exception_not_standardized(self):
        data=sample()
        e=data['test']['entities']
        e[0]['row_fit']['end_exceptions']=[1]
        e[1]['row_fit']['local_offset_ft']=.85
        e[2]['status']='contradicted'
        rows,excluded=build(data)
        self.assertEqual(len(next(iter(rows.values()))),5)
        self.assertEqual(sum(excluded.values()),3)
        data['test']['roads']['geometry']=None
        self.assertFalse(build(data)[0])

    @unittest.skipUnless(importlib.util.find_spec('ezdxf'),'DXF reader required')
    def test_dxf_roundtrip(self):
        rows,_=build(sample())
        with TemporaryDirectory() as tmp:
            dest=Path(tmp)/'draft.dxf'
            write(rows,dest)
            stats=verify(rows,dest)
            self.assertEqual(stats['blocks'],1)
            self.assertEqual(stats['inserts'],8)
            self.assertFalse(stats['release_authorized'])


if __name__=='__main__':unittest.main()
