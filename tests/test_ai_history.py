import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
from ai_history import History, DAY, MINUTE, RANGES

NOW=1797646179219


class TestHistory(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db=Path(folder.name)/'minute history.db'
        self.hermes=Path(folder.name)/'daily #1.db'
        self.h=History(self.db,self.hermes)

    def observe(self, t, rate, active=1):
        self.h.observe(dict(available=True,sampled_at_ms=t,aggregate_decode_tok_s=rate,
                            active_slots=active,model="PRIVATE_TEXT"),t)

    def latest(self,t=NOW):
        return self.h.series('1h',t)['bars'][-1]

    def test_six_windows_and_unknown(self):
        for name,(n,width) in RANGES.items():
            d=self.h.series(name,NOW)
            self.assertEqual(len(d['bars']),n)
            self.assertEqual(d['bars'][-1]['at'],NOW//width*width)
            self.assertTrue(all(x['mean'] is None and x['estimated'] is None for x in d['bars']))
        self.assertIn('error',self.h.series('365d',NOW))
        self.assertFalse(self.db.exists())

    def test_replay_and_restart(self):
        self.observe(NOW-2000,100)
        self.h=History(self.db,self.hermes)
        self.observe(NOW-2000,999)
        self.observe(NOW-3000,99)
        self.observe(NOW,200)
        b=self.latest()
        self.assertEqual((b['samples'],b['peak'],b['mean'],b['estimated']),(2,200,150,300))
        self.assertNotIn(b'PRIVATE_TEXT',self.db.read_bytes())

    def test_idle_not_a_gap(self):
        self.observe(NOW-2000,None,0)
        self.observe(NOW,None,0)
        b=self.latest()
        self.assertEqual((b['samples'],b['estimated'],b['peak'],b['mean']),(2,0,0,None))

    def test_ignore_invalid_and_old(self):
        for k in [float('nan'),float('inf'),-1,True,10**15,None]:
            self.observe(NOW,k)
        for stamp in (NOW-8100,NOW+2000):
            self.h.observe(dict(available=True,sampled_at_ms=stamp,aggregate_decode_tok_s=5),NOW)
        self.h.observe(dict(available=False,sampled_at_ms=NOW,aggregate_decode_tok_s=32),NOW)
        self.assertFalse(self.db.exists())

    def test_outage_not_integrated(self):
        self.observe(NOW-10000,500)
        self.observe(NOW,90)
        self.assertIsNone(self.latest()['estimated'])

    def test_cross_minute_split(self):
        t=NOW//MINUTE*MINUTE
        self.observe(t-1000,90)
        self.observe(t+1000,110)
        bars=self.h.series('1h',t+1000)['bars']
        self.assertEqual([x['estimated'] for x in bars[-2:]],[100,100])

    def test_active_mean_excludes_idle(self):
        self.observe(NOW-4000,80)
        self.observe(NOW-2000,0,0)
        self.observe(NOW,120)
        b=self.latest()
        self.assertEqual((b['mean'],b['active'],b['peak'],b['samples']),(100,2,120,3))

    def test_retention_across_days(self):
        for k in [90,89,0]:
            self.observe(NOW-DAY*k,10)
        cn=sqlite3.connect(self.db)
        try:
            self.assertEqual(cn.execute('SELECT count(*) FROM minutes').fetchone()[0],2)
        finally:
            cn.close()
        self.assertEqual(self.h.series('90d',NOW)['bars'][0]['peak'],10)

    def test_daily_only_output_and_no_double_count(self):
        cn=sqlite3.connect(self.hermes)
        try:
            cn.execute('CREATE TABLE counter_aggregates(period_start,metric_name,dimensions_json,value,packaged_value)')
            for typ,num in [('input',700),('output',49),('reasoning',4),('output',11)]:
                cn.execute('INSERT INTO counter_aggregates VALUES(?,?,?,?,?)',
                           ('2026-12-19','hermes.model_tokens.sum',json.dumps({'token_type':typ}),num,num))
            cn.commit()
        finally:
            cn.close()
        before=self.hermes.read_bytes()
        self.observe(NOW-2000,90)
        self.observe(NOW,90)
        d=self.h.series('7d',NOW)
        self.assertTrue(d['daily'])
        self.assertEqual(d['bars'][-1]['output'],60)
        self.assertIsNone(d['bars'][-2]['output'])
        self.assertEqual(self.latest()['estimated'],180)
        self.assertEqual(before,self.hermes.read_bytes())

    def test_corrupt_source_separate_from_idle(self):
        self.hermes.write_bytes(b'not a database')
        self.observe(NOW-1000,200)
        self.observe(NOW,200)
        self.assertTrue(self.h.series('14d',NOW)['daily_error'])
        self.assertEqual(self.latest()['estimated'],200)

    def test_bucket_changes_invalidate_cache(self):
        t=NOW//MINUTE*MINUTE
        self.assertNotEqual(self.h.series('1h',t-1)['start'],self.h.series('1h',t)['start'])
