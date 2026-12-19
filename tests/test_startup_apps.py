"""Sign-in control tests use fake sources and never change Windows."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
import startup_apps as app


class TestStartup(unittest.TestCase):
    def setUp(self):
        self.service = app.StartupApps()
        self.records = {}
        self.source = app.SOURCES[0]
        self.entries = [("Example", ("private-command-argument", 1))]
        self.enterContext(patch.object(app,"items",side_effect=lambda src:self.entries if src==self.source else []))
        self.enterContext(patch.object(app,"packaged_tasks",return_value=[("Vendor.Product_abc","Login",1)]))
        self.enterContext(patch.object(app,"approval",side_effect=lambda src,name:self.records.get(name)))
        self.write = self.enterContext(patch.object(app,"write_approval",side_effect=self.record))

    def record(self, src, name, expected, value):
        self.assertEqual(src,self.source)
        self.assertEqual(self.records.get(name),expected)
        self.records[name]=value

    def job(self, desired=False, index=0):
        data=self.service.snapshot()
        self.assertNotIn("private-command",str(data))
        row=data["items"][index]
        return dict(id=row["id"],revision=row["revision"],enabled=desired)

    def test_disable_enable(self):
        self.assertTrue(app.enabled(None))
        self.assertFalse(self.service.change(self.job())["item"]["enabled"])
        self.assertTrue(self.service.change(self.job(True))["item"]["enabled"])
        self.assertEqual(self.records["Example"],b"\2"+bytes(11))

    def test_distinct_state_families(self):
        for code in [2,3,6,7]:
            raw=bytes([code])+bytes(11)
            self.assertEqual(app.enabled(raw),code%2==0)
            result=app.updated(raw,not app.enabled(raw))
            self.assertEqual(result[0],code^1)
            self.assertEqual(len(result),12)

    def test_refuse_unrecognized(self):
        for raw in [bytes(2),bytes(12),bytes([2,1])+bytes(10),bytes([5])+bytes(11)]:
            self.records["Example"]=raw
            with self.assertRaises(ValueError):self.service.change(self.job())
        self.write.assert_not_called()

    def test_unchanged(self):
        self.assertEqual(self.service.change(self.job(True))["state"],"UNCHANGED")
        self.write.assert_not_called()

    def test_stale(self):
        original=self.job()
        self.entries[0]=("Example",("different-command",1))
        with self.assertRaises(ValueError):self.service.change(original)
        self.entries.clear()
        with self.assertRaises(ValueError):self.service.change(original)
        self.write.assert_not_called()

    def test_verification_required(self):
        self.write.side_effect=None
        with self.assertRaises(OSError):self.service.change(self.job())

    def test_unknown_inputs_rejected(self):
        for changes in ({"enabled":1},{"id":"a"*32},{"path":"file"},{"enabled":"yes"}):
            with self.assertRaises(ValueError):self.service.change({**self.job(),**changes})
        self.write.assert_not_called()

    def test_package_managed_by_windows(self):
        with self.assertRaises(ValueError):self.service.change(self.job(True,1))
        self.write.assert_not_called()

    def test_other_user_or_app_instance(self):
        with self.assertRaises(ValueError):app.StartupApps().change(self.job())
        self.write.assert_not_called()

    def test_access_denied(self):
        self.write.side_effect=PermissionError
        with self.assertRaises(PermissionError):self.service.change(self.job())
