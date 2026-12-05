"""Offline tests for lab/assert-version.py (the S35 lab proof gate) and its run-lab.sh wiring."""
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
_spec = importlib.util.spec_from_file_location("assert_version", os.path.join(ROOT, "lab", "assert-version.py"))
assert _spec is not None and _spec.loader is not None
aver = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aver)

import test_s35_support as s35  # noqa: E402


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class AssertVersionTests(unittest.TestCase):
    def run_on(self, s35_result, seen: "str | None" = "16.0.4135.4|20261204", raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                if raw is not None:
                    f.write(raw)
                else:
                    server = {} if s35_result is None else {"S35": s35_result}
                    json.dump({"results": {"server": server, "db": {}}}, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = aver.main(p, seen)
        return rc, buf.getvalue()

    def test_table_matches_check(self):
        self.assertEqual(aver.LIFECYCLE, s35.LIFECYCLE)

    def test_supported_no_rows_passes_and_says_offline_only(self):
        rc, out = self.run_on({"rows": []})
        self.assertEqual(rc, 0, out)
        self.assertIn("proof:", out)
        self.assertIn("offline only", out)

    def test_supported_with_row_fails(self):
        row = ["16.0.4135.4", "SQL Server 2022", "past mainstream support", "2028-01-12", "2033-01-12", "x"]
        rc, out = self.run_on({"rows": [row]})
        self.assertEqual(rc, 1)
        self.assertIn("FAIL", out)

    def test_past_mainstream_row_matches_real_query(self):
        # The expected row is the one the shipped SQL itself returns offline for that input.
        rows = s35.run("15.0.4430.1", "2026-12-04")
        rc, out = self.run_on({"rows": [list(r) for r in rows]}, seen="15.0.4430.1|20261204")
        self.assertEqual(rc, 0, out)
        self.assertIn("past mainstream support", out)

    def test_past_extended_row_matches_real_query(self):
        rows = s35.run("12.0.6024.0", "2026-12-04")
        rc, out = self.run_on({"rows": [list(r) for r in rows]}, seen="12.0.6024.0|20261204")
        self.assertEqual(rc, 0, out)
        self.assertIn("past extended support", out)

    def test_boundary_last_supported_day_is_no_row(self):
        rc, out = self.run_on({"rows": []}, seen="15.0.4430.1|20250301")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_on({"rows": []}, seen="15.0.4430.1|20250302")
        self.assertEqual(rc, 1)

    def test_wrong_state_or_missing_row_fails(self):
        row = ["15.0.4430.1", "SQL Server 2019", "past extended support", "2025-03-01", "2030-01-09", "x"]
        self.assertEqual(self.run_on({"rows": [row]}, seen="15.0.4430.1|20261204")[0], 1)
        self.assertEqual(self.run_on({"rows": []}, seen="15.0.4430.1|20261204")[0], 1)
        row[2] = "past mainstream support"
        self.assertEqual(self.run_on({"rows": [row, row]}, seen="15.0.4430.1|20261204")[0], 1)
        row[0] = "15.0.9999.1"
        self.assertEqual(self.run_on({"rows": [row]}, seen="15.0.4430.1|20261204")[0], 1)

    def test_not_judged_error_passes_only_for_unknown_major(self):
        err = {"error": "not judged: this server's SQL Server major version is not in ..."}
        rc, out = self.run_on(err, seen="18.0.100.1|20261204")
        self.assertEqual(rc, 0, out)
        self.assertIn("not judged", out)
        self.assertEqual(self.run_on(err)[0], 1)  # known major: a not-judged error is a fault
        self.assertEqual(self.run_on({"rows": []}, seen="18.0.100.1|20261204")[0], 1)

    def test_other_error_fails(self):
        rc, out = self.run_on({"error": "Msg 229 permission denied"})
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_malformed_inputs_fail_cleanly(self):
        for seen in ("", "16.0.4135.4", "16.0.4135.4|2026120", "x.0.1|20261204", "\u00b9\u2076.0.1|20261204",
                     "1" * 5000 + ".0|20261204", "16.0.4135.4|20261204|x", None,
                     "16.0|20261204", "16.0.4135|20261204", "16.0.4135.4.1|20261204",
                     "16.0.4135.4|20260000", "16.0.4135.4|20260230", "16.0.4135.4|20261300",
                     "16.0.4135.4|20261232", "16.0.4135.4|20250229"):
            rc, out = self.run_on({"rows": []}, seen=seen)
            self.assertEqual(rc, 1, seen)
            self.assertEqual(out.count("FAIL"), 1, seen)
        for raw in ("not json", "[]", '{"results": []}', '{"results": {"server": []}}',
                    '{"results": {"server": {"S35": []}}}', '{"results": {"server": {"S35": {"rows": [[1]]}}}}',
                    '{"results": {"server": {"S35": {"rows": {}}}}}', "[" * 100000):
            rc, out = self.run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw[:40])
            self.assertEqual(out.count("FAIL"), 1, raw[:40])
        self.assertEqual(self.run_on(None)[0], 1)

    def test_cli_rejects_short_version_and_impossible_date(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"results": {"server": {"S35": {"rows": []}}, "db": {}}}, f)
            script = os.path.join(ROOT, "lab", "assert-version.py")
            for seen in ("16.0|20261204", "16.0.4135|20261204", "16.0.4135.4|20260000",
                         "16.0.4135.4|20260230"):
                r = subprocess.run([sys.executable, "-I", script, p, seen], capture_output=True,
                                   text=True, timeout=30)
                self.assertEqual(r.returncode, 1, seen)
                self.assertEqual(r.stdout.count("FAIL:"), 1, seen)
                self.assertNotIn("proof:", r.stdout, seen)
                self.assertNotIn("Traceback", r.stderr, seen)
            r = subprocess.run([sys.executable, "-I", script, p, "16.0.4135.4|20240229"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_run_lab_wires_proof_12(self):
        sh = read("lab", "run-lab.sh")
        self.assertIn('python3 "$HERE/assert-version.py" "$OUT/results.json" "$VER"', sh)
        self.assertIn("SERVERPROPERTY('ProductVersion')", sh)
        self.assertIn("CONVERT(char(8), GETDATE(), 112)", sh)
        self.assertLess(sh.index("assert-alerts.py"), sh.index("assert-version.py"))


if __name__ == "__main__":
    unittest.main()
