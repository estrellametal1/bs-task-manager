import sys as _sys
from pathlib import Path as _P

_ROOT = _P(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "portable_backend")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
"""Parser boundary fixtures and bounded read-only native identity check."""
import ctypes as c
import os
import time
import unittest
import psutil
from windows_processes import ProcessPrefix, decode, process_snapshot
from system_metrics import SystemMetrics


class ProcessTests(unittest.TestCase):
    def buffer(self):
        b=c.create_string_buffer(c.sizeof(ProcessPrefix)+32)
        p=ProcessPrefix.from_buffer(b);p.pid=123;p.threads=7;p.working=1024
        return b,p
    def test_documented_offsets_x64(self):
        self.assertEqual(ProcessPrefix.image.offset,56);self.assertEqual(ProcessPrefix.pid.offset,80);self.assertEqual(ProcessPrefix.working.offset,144)
    def test_single_record(self):
        b,p=self.buffer();r=decode(b,c.sizeof(b));self.assertEqual(r[0]["pid"],123);self.assertEqual(r[0]["threads"],7)
    def test_name_pointer_outside_rejected(self):
        b,p=self.buffer();p.image.length=10;p.image.buffer=1
        with self.assertRaises(ValueError):decode(b,c.sizeof(b))
    def test_odd_unicode_length_rejected(self):
        b,p=self.buffer();p.image.length=1;p.image.buffer=c.addressof(b)
        with self.assertRaises(ValueError):decode(b,c.sizeof(b))
    def test_invalid_next_entry_rejected(self):
        for offset in [1,16,1000000]:
            b,p=self.buffer();p.next=offset
            with self.subTest(offset=offset),self.assertRaises(ValueError):decode(b,c.sizeof(b))
    def test_truncated_buffer_rejected(self):
        b,p=self.buffer()
        with self.assertRaises(ValueError):decode(b,8)
    @unittest.skipUnless(os.name=="nt","Windows read-only native check")
    def test_native_identity_and_times(self):
        row=next(r for r in process_snapshot() if r["pid"]==os.getpid());own=psutil.Process()
        self.assertAlmostEqual(row["created"],own.create_time(),places=2)
        self.assertEqual(row["threads"],own.num_threads());self.assertGreater(row["ram_bytes"],0)
        times=own.cpu_times();self.assertLess(abs(row["user_seconds"]-times.user),.1);self.assertLess(abs(row["kernel_seconds"]-times.system),.1)
    @unittest.skipUnless(os.name=="nt","Windows sampling check")
    def test_sample_budget(self):
        s=SystemMetrics();start=time.monotonic();s.sample(start);self.assertLess(time.monotonic()-start,1)
        self.assertGreater(s.snapshot()["process_count"],1)


if __name__=="__main__":unittest.main(verbosity=2)
