"""Offline tests for lab/assert-stats.py (the D12 lab proof gate)."""
import copy
import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("assert_stats", os.path.join(ROOT, "lab", "assert-stats.py"))
assert _spec is not None and _spec.loader is not None
ast_ = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ast_)

OFF = ["AUTO_UPDATE_STATISTICS OFF", "", "", "", "", ""]
UNREAD = ["statistics not readable by this login", "", "", "", "3", ""]
GOOD = {"StatsOff": {"D12": {"rows": [OFF, UNREAD]}},
        "DemoShop": {"D12": {"rows": [UNREAD[:4] + ["7", ""]]}}}


class AssertStatsTests(unittest.TestCase):
    def run_on(self, db, raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write(raw if raw is not None else json.dumps({"results": {"server": {}, "db": db}}))
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = ast_.main(p)
        return rc, buf.getvalue()

    def mutate(self, db, value):
        g = copy.deepcopy(GOOD)
        g[db]["D12"] = value
        return g

    def test_pass_reports_unreadable_counts(self):
        rc, out = self.run_on(GOOD)
        self.assertEqual(rc, 0, out)
        self.assertIn("StatsOff=3 DemoShop=7", out)

    def test_pass_when_everything_readable(self):
        rc, out = self.run_on({"StatsOff": {"D12": {"rows": [OFF]}}, "DemoShop": {"D12": {"rows": []}}})
        self.assertEqual(rc, 0, out)
        self.assertIn("StatsOff=0 DemoShop=0", out)

    def test_error_fails(self):
        rc, out = self.run_on(self.mutate("StatsOff", {"error": "permission denied"}))
        self.assertEqual(rc, 1)
        self.assertIn("D12 errored", out)

    def test_missed_defect_fails(self):
        rc, out = self.run_on(self.mutate("StatsOff", {"rows": [UNREAD]}))
        self.assertEqual(rc, 1)
        self.assertIn("StatsOff", out)

    def test_negative_control_fails(self):
        rc, out = self.run_on(self.mutate("DemoShop", {"rows": [OFF]}))
        self.assertEqual(rc, 1)
        self.assertIn("negative control", out)

    def test_missing_db_fails(self):
        g = copy.deepcopy(GOOD)
        del g["StatsOff"]
        rc, out = self.run_on(g)
        self.assertEqual(rc, 1)
        self.assertIn("StatsOff missing", out)

    def test_malformed_input_fails_cleanly(self):
        for raw in ("not json", "[]", json.dumps({"results": {"db": []}})):
            rc, out = self.run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw)
            self.assertEqual(len(out.splitlines()), 1, raw)
        for bad in ({"rows": [OFF, UNREAD[:4] + ["\u00b2", ""]]},
                    {"rows": [OFF, UNREAD[:4] + ["9" * 5000, ""]]},
                    {"rows": [OFF, UNREAD[:4] + ["", ""]]},
                    {"rows": [["bogus", "", "", "", "", ""]]},
                    {"rows": [OFF[:4]]},
                    {"rows": [[0, "", "", "", "", ""]]},
                    {"rows": [OFF, OFF]},
                    {"rows": "x"}, "x"):
            rc, out = self.run_on(self.mutate("StatsOff", bad))
            self.assertEqual(rc, 1, bad)
            self.assertTrue(out.startswith("FAIL:"), bad)
            self.assertEqual(len(out.splitlines()), 1, bad)


if __name__ == "__main__":
    unittest.main()
