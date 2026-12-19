"""Counter edge cases, no changes to running programs or Windows settings."""
from pathlib import Path
import sys
import tempfile
import unittest
import os
import sqlite3
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portable_backend'))
from manager_views import AppHistory, sessions
from ai_history import History


class AppTests(unittest.TestCase):
    def row(self, pid=8, start=1, tick=1, ram=13, name='A.exe'):
        return dict(name=name,pid=pid,created=start,user_seconds=tick,kernel_seconds=1,ram_bytes=ram)

    def test_delta_reuse_and_reset(self):
        h=AppHistory()
        h.observe([self.row(tick=100)])
        self.assertIsNone(h.snapshot()['items'][0]['cpu'])
        h.observe([self.row(tick=102)])
        h.observe([self.row(start=2,tick=50)])
        self.assertEqual(h.snapshot()['items'][0]['cpu'],2)
        h.clear()
        self.assertEqual(h.snapshot()['items'],[])

    def test_peak_and_exit(self):
        h=AppHistory()
        h.observe([self.row(),self.row(pid=9,ram=21,name='a.EXE'),self.row(pid=0)])
        h.observe([])
        row,=h.snapshot()['items']
        self.assertEqual((row['peak'],row['running'],row['seen']),(34,0,2))
        self.assertNotIn('pid',row)
        self.assertNotIn('user',row)

    def test_unknown_and_limit(self):
        h=AppHistory(limit=1)
        h.observe([self.row(),self.row(9,None,None,None,'other')])
        self.assertTrue(h.snapshot()['truncated'])
        row,=h.snapshot()['items']
        self.assertEqual((row['peak'],row['cpu']),(None,None))

    @unittest.skipUnless(os.name=='nt','Windows')
    def test_session_fields(self):
        for v in sessions() or []:
            self.assertEqual(set(v),{'name','state','id'})
            self.assertGreater(v['id'],0)


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        x=tempfile.TemporaryDirectory()
        self.addCleanup(x.cleanup)
        self.f=Path(x.name)/'history.db'
        self.history=History(self.f, Path(x.name)/'no.db')
        self.at=1800000000000

    def sample(self,delta,requests,active=1,queued=2):
        t=self.at+delta
        self.history.observe(dict(available=True,sampled_at_ms=t,requests_total=requests,
                                  aggregate_decode_tok_s=40,active_slots=active,slots_queued=queued),t)

    def test_peaks_and_new_requests(self):
        self.sample(0,975)
        self.sample(1000,979,4,0)
        self.sample(2000,980,2,7)
        self.sample(2000,990,8,99)
        for scope in ('1h','24h','7d','14d','30d','90d'):
            bar=self.history.series(scope,self.at+2100)['bars'][-1]
            self.assertEqual((bar['lanes'],bar['queued'],bar['requests']),(4,7,5))

    def test_gap_reset_restart(self):
        self.sample(0,99)
        self.sample(6000,105)
        self.sample(7000,1)
        self.history=History(self.f, self.f.parent/'no.db')
        self.sample(8000,999)
        b=self.history.series('1h',self.at+8000)['bars'][-1]
        self.assertIsNone(b['requests'])

    def test_missing_vs_zero(self):
        self.sample(0,None,None,0)
        self.sample(1000,None,None,None)
        b=self.history.series('1h',self.at+1100)['bars'][-1]
        self.assertEqual((b['lanes'],b['queued'],b['requests']),(None,0,None))

    def test_previous_database(self):
        self.sample(0,10)
        with closing(sqlite3.connect(self.f)) as db, db:
            db.execute('DROP TABLE workload')
        bar=self.history.series('1h',self.at)['bars'][-1]
        self.assertEqual(bar['mean'],40)
        self.assertIsNone(bar['lanes'])
        self.assertIsNone(bar['queued'])
        self.assertIsNone(bar['requests'])
