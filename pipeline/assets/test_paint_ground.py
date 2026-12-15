"""Offline graph and camera tests. No real images or credentials."""
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import paint_ground as pg


DAY = date(2026,12,14)
EARLIEST = date(2026,1,1)
ARMS = {'in':dict(bearing=0,node='a'),'side':dict(bearing=90,node='a')}


def frame(index=30, distance=40, **kw):
    x,y,_ = pg.GEOD.fwd(0,0,0,distance)
    return dict(dict(id=str(index+100),sequenceId='55',sequenceIndex=str(index),
        visibility='public',status='active',shotDate='2021-05-04 12:30:00.000',
        lat=y,lng=x,heading=180,gpsAccuracy=8),**kw)


def graph():
    return dict(nodes={'a':dict(xy=(0,0),legs=list(ARMS),kind='junction')},arms=ARMS)


class GroundTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_date_station_and_direction(self):
        arm,item = pg.classify(frame(),(0,0),ARMS,DAY,EARLIEST)
        self.assertEqual(arm,'in')
        self.assertAlmostEqual(item['station_ft'],40*pg.FT,2)
        self.assertTrue(item['historical'])
        self.assertFalse(pg.classify(frame(shotDate='2026-01-01'),(0,0),ARMS,DAY,EARLIEST)[1]['historical'])
        for fields in ({'heading':0},{'heading':float('nan')},{'gpsAccuracy':40},{'distance':120},
                       {'visibility':'private'},{'status':'removed'},{'heading':None},{'distance':8},
                       {'shotDate':'not a date'},{'shotDate':'2026-12-15'},{'lng':.0003}):
            self.assertIsNone(pg.classify(frame(**fields),(0,0),ARMS,DAY,EARLIEST))
        duplicate={**ARMS,'ambiguous':dict(bearing=10,node='a')}
        self.assertIsNone(pg.classify(frame(),(0,0),duplicate,DAY,EARLIEST))

    def test_stationary_heading_reversal(self):
        track = {('55',i):frame(i,80-i*5) for i in range(10)}
        self.assertIsNone(pg._track(frame(5,55,heading=0),track))
        self.assertAlmostEqual(pg._track(frame(5,55,heading=180),track),180)
        self.assertIsNone(pg._track(frame(5,55,heading=180),{}))

    def test_one_drive_keeps_distinct_stations_and_empty_arms(self):
        cache=pg.Cache(self.root)
        rows = [frame(i,dist) for i,dist in enumerate([84,74,42,38,14,13,12])]
        with patch.object(pg,'_acquire',return_value={r['id']:r for r in rows}):
            output=pg.build(graph(),['a'],cache,self.root,DAY,EARLIEST)['a']
        self.assertEqual(output,json.loads((self.root/'a.json').read_bytes()))
        self.assertEqual(output['arms']['side']['status'],'no_match')
        info=output['arms']['in']
        self.assertEqual((info['status'],info['sequence_count'],len(info['frames'])),
                         ('historical_only',1,3))
        self.assertFalse(output['release_authorized'])

    def test_sequence_identity_missing_pages_and_wrong_membership(self):
        active=frame()
        page=dict(data=[active],hasMoreData=False)
        cache=pg.Cache(self.root)
        bad=[dict(page,data=[frame(sequenceId='999')]),dict(page,data=[])]
        for result in bad:
            with patch.object(cache,'read',side_effect=[page,result]),self.assertRaises(ValueError):
                pg._acquire(cache,(0,0))
        with patch.object(cache,'read',return_value=dict(page,hasMoreData=True)),self.assertRaises(ValueError):
            pg._acquire(cache,(0,0))
        badgraph=graph()
        badgraph['arms']={**ARMS,'side':dict(node='b',bearing=20)}
        with self.assertRaises(ValueError):
            pg.build(badgraph,['a'],cache,self.root,DAY,EARLIEST)

    def test_offline_tamper_or_untrusted_sources(self):
        cache=pg.Cache(self.root)
        with self.assertRaises(ValueError):
            cache.read('https://example.org/foreign.jpg',True)
        with self.assertRaises(ValueError):
            cache.read('https://cdn.kartaview.org/test.jpg?opaque',True)
        url=pg.API+'?sequenceId=55'
        with self.assertRaises(ValueError):
            cache.read(url)
        tag=sha256(url.encode()).hexdigest()
        raw=b'{"status":{"httpCode":200},"result":{"data":[],"hasMoreData":false}}'
        (self.root/(tag+'.json')).write_bytes(raw)
        (self.root/(tag+'.sha256')).write_text(sha256(raw).hexdigest())
        self.assertFalse(cache.read(url)['data'])
        (self.root/(tag+'.json')).write_bytes(raw+b' ')
        with self.assertRaises(ValueError):
            cache.read(url)


if __name__=='__main__':
    unittest.main()
