"""Offline test observations only. No pilot geometry or actual credentials."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PIL import Image

import engineering_corrections as corrections
from placement import TO_FT, TO_LL, digest, file_digest


X, Y = TO_FT(-118.25, 34.05)
START, END = date(2026, 1, 1), date(2026, 12, 14)


def line(a, b):
    return dict(type='LineString', coordinates=[[X + a, Y + 2], [X + b, Y + 8]])


class Changes(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.task = dict(task_id='a/yield_line', kind='yield_line', leg_id='a', junction_id='j',
                         fingerprint=digest('task'), interpretation=dict(version=digest('basis')),
                         records=[], holds=['not_inspected'])
        self.path = dict(ends=['b', 'a'], trace=[[*TO_LL(X + 300, Y), 0], [*TO_LL(X, Y), 300]])
        self.graph = dict(arms={'a':dict(node='j', paths=['p'], oldFt=100)},
                          nodes={'j':dict(legs=['a'], kind='junction')}, paths={'p':self.path})
        self.key = '3fc752c9-d627-48cd-bf4a-9b4059036464'
        self.row = dict(proposal_id=self.key, task_id='a/yield_line', fingerprint=digest('task'),
                        interpretation_version=digest('basis'), replaces=None, movement='right slip lane',
                        reason='private field note', author='A. Surveyor', checker='B. Checker',
                        inspected='2026-11-21', checked='2026-11-22', method='field_survey',
                        uncertainty_ft=0.2, crs='EPSG:2229', geometry=line(28, 31))
        for i, role in enumerate(('street', 'overhead')):
            img = Image.new('L', (8, 8))
            img.putpixel((i, i), 128)
            path = self.root / (role + '.png')
            img.save(path)
            self.row[role] = dict(file=path.name, sha256=file_digest(path), captured='2026-11-20',
                                   licensed_for_inventory=True, license='owned', source=f'owned://{role}/img')

    def assess(self, *rows):
        return corrections.assess(rows, [self.task], self.graph, self.root, START, END)

    def reject(self, **values):
        with self.assertRaises(ValueError):
            self.assess({**self.row, **values})

    def test_new_and_replacement_do_not_resolve_checks_or_reveal_input(self):
        self.assertEqual(corrections.assess([], [], {}, None, None, END), {})
        initial = deepcopy(self.task)
        summary = self.assess(self.row)[self.key]
        self.assertEqual(initial, self.task)
        self.assertEqual(summary['status'], 'pending')
        self.assertFalse(summary['complete'])
        self.assertFalse(summary['transition_check_required'])
        self.assertIsNone(summary['replacement_sha256'])
        self.assertEqual(self.assess(self.row)[self.key], summary)
        self.reject(replaces='old_feature')
        self.task['records'].append('old_feature')
        updated = self.assess(dict(self.row, replaces='old_feature'))[self.key]
        self.assertEqual(updated['replacement_sha256'], digest('old_feature'))
        self.assertNotEqual(updated['version'], summary['version'])
        for s in ('old_feature', 'private field note', 'Surveyor', 'Checker', 'slip lane',
                  'owned://', '.png', str(X)):
            self.assertNotIn(s, json.dumps(updated))

    def test_approach_direction_overrun_and_topology(self):
        self.reject(geometry=line(180, 210))
        self.reject(geometry=line(20, 500))
        self.reject(geometry=line(-25, -20))
        long = dict(self.row, geometry=line(70, 225))
        self.assertTrue(self.assess(long)[self.key]['transition_check_required'])
        self.path['ends'].reverse()
        self.path['trace'].reverse()
        self.assertTrue(self.assess(long)[self.key]['transition_check_required'])
        self.path['ends'] = ['a', 'a']
        self.reject()

    def test_manual_classes_shape_and_dimension(self):
        self.assertEqual(set(corrections.SHAPES), set(corrections.paint.SUBJECTS))
        ring = [[X + x, Y + y] for x,y in [(22,1), (26,5), (26,1), (22,1)]]
        for kind in ('hatching', 'other_paint', 'yield_line', 'arrow'):
            self.task.update(kind=kind, task_id='a/'+kind)
            self.row.update(task_id='a/'+kind, geometry=dict(type='Polygon', coordinates=[ring]))
            self.assertFalse(self.assess(self.row)[self.key]['complete'])
        self.reject(geometry=line(20,23))
        self.reject(geometry=dict(type='Polygon', coordinates=[[p+[0] for p in ring]]))
        self.reject(geometry=dict(type='Polygon', coordinates=[ring[:-1]]))
        self.reject(geometry=dict(type='Point', coordinates=ring[0]))
        self.reject(crs='EPSG:4326')

    def test_invalid_evidence_basis_or_identity(self):
        for field, value in [('proposal_id','private note'), ('fingerprint','old'), ('task_id','b/arrow'),
                             ('interpretation_version','old'), ('checker',' a.  SURVEYOR '), ('reason',''),
                             ('movement','unknown'), ('checked','2026-12-15'), ('inspected','2026-11-18'),
                             ('uncertainty_ft',True), ('uncertainty_ft',0), ('method','inferred'),
                             ('complete',True)]:
            with self.subTest(field=field):
                self.reject(**{field:value})
        with self.assertRaises(ValueError):
            self.assess(self.row, self.row)
        for patch in [dict(licensed_for_inventory=False), dict(source='https://google.com/img'),
                      dict(file='../img.png'), dict(captured='2025-12-31'), dict(sha256='bad'),
                      dict(file='street.png', sha256=self.row['street']['sha256'])]:
            self.reject(overhead={**self.row['overhead'], **patch})

    def test_different_bytes_same_view_and_private_errors(self):
        second = self.root / 'overhead.png'
        with Image.open(self.root / 'street.png') as first:
            first.convert('RGB').save(second)
        self.assertNotEqual(self.row['street']['sha256'], file_digest(second))
        self.reject(overhead=dict(self.row['overhead'], sha256=file_digest(second)))
        with self.assertRaises(ValueError) as error:
            self.assess(dict(self.row, proposal_id='private-details'.ljust(32,'0')))
        self.assertNotIn('private', str(error.exception))
