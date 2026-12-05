"""Offline tests for lab/assert-ifi.py (the S36 lab proof gate) and its run-lab.sh wiring."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
_spec = importlib.util.spec_from_file_location("assert_ifi", os.path.join(ROOT, "lab", "assert-ifi.py"))
assert _spec is not None and _spec.loader is not None
aifi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(aifi)

import test_s36_ifi as s36  # noqa: E402

SCRIPT = os.path.join(ROOT, "lab", "assert-ifi.py")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class AssertIfiTests(unittest.TestCase):
    def run_on(self, s36_result, seen="1|Y", raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                if raw is not None:
                    f.write(raw)
                else:
                    server = {} if s36_result is None else {"S36": s36_result}
                    json.dump({"results": {"server": server, "db": {}}}, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = aifi.main(p, seen)
        return rc, buf.getvalue()

    def real_rows(self, services):
        # The rows the shipped S36 SQL itself returns offline for that service table.
        return {"rows": s36.run(services)}

    def test_enabled_no_rows_passes_and_says_offline_only(self):
        rc, out = self.run_on(self.real_rows([(s36.ENGINE, s36.ENGINE_PID, "Y")]), "1|Y")
        self.assertEqual(rc, 0, out)
        self.assertIn("proof:", out)
        self.assertIn("offline only", out)

    def test_enabled_but_row_listed_fails(self):
        rc, out = self.run_on(self.real_rows([(s36.ENGINE, s36.ENGINE_PID, "N")]), "1|Y")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL", out)

    def test_off_row_matches_real_query(self):
        rc, out = self.run_on(self.real_rows([(s36.ENGINE, s36.ENGINE_PID, "N")]), "1|N")
        self.assertEqual(rc, 0, out)
        self.assertIn("value N -> N", out)

    def test_null_row_matches_real_query(self):
        rc, out = self.run_on(self.real_rows([(s36.ENGINE, s36.ENGINE_PID, None)]), "1|NULL")
        self.assertEqual(rc, 0, out)
        self.assertIn("-> unknown", out)

    def test_missing_engine_row_matches_real_query(self):
        rc, out = self.run_on(self.real_rows([(s36.AGENT, 77, "N")]), "0|NULL")
        self.assertEqual(rc, 0, out)
        self.assertIn("engine row not found", out)

    def test_off_but_no_row_or_wrong_value_fails(self):
        for result, seen in (({"rows": []}, "1|N"), ({"rows": []}, "0|NULL"),
                             (self.real_rows([(s36.ENGINE, s36.ENGINE_PID, None)]), "1|N"),
                             (self.real_rows([(s36.ENGINE, s36.ENGINE_PID, "N")]), "1|NULL"),
                             (self.real_rows([(s36.ENGINE, s36.ENGINE_PID, None)]), "0|NULL"),
                             (self.real_rows([(s36.AGENT, 77, "N")]), "1|NULL")):
            rc, out = self.run_on(result, seen)
            self.assertEqual(rc, 1, (result, seen, out))
            self.assertTrue(out.startswith("FAIL"), out)

    def test_two_rows_fail(self):
        row = ["SQL Server (MSSQLSERVER)", "N", "x"]
        rc, out = self.run_on({"rows": [row, row]}, "1|N")
        self.assertEqual(rc, 1)
        self.assertIn("exactly one row", out)

    def test_check_error_fails(self):
        rc, out = self.run_on({"error": "Invalid column name 'instant_file_initialization_enabled'."})
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_malformed_inputs_fail_cleanly(self):
        good = {"rows": []}
        cases = [
            (None, "1|Y", None), (good, "2|N", None), (good, "0|Y", None), (good, "1|y", None),
            (good, "1|", None), (good, "|Y", None), (good, "1|Y|x", None), (good, "\u00b9|Y", None),
            (good, "1234|Y", None), (good, "1 |Y", None), (good, None, None),
            ({"rows": "x"}, "1|Y", None), ({"rows": [["a", "b"]]}, "1|N", None),
            ({"rows": [["a", "N", 3]]}, "1|N", None), ("x", "1|Y", None),
            (None, "1|Y", "not json"), (None, "1|Y", "[]"), (None, "1|Y", '{"results": []}'),
            (None, "1|Y", '{"results": {"server": []}}'), (None, "1|Y", "[" * 100000),
        ]
        for result, seen, raw in cases:
            rc, out = self.run_on(result, seen, raw)
            self.assertEqual(rc, 1, (result, seen, raw and raw[:20], out))
            self.assertEqual(len(out.strip().splitlines()), 1, out)
            self.assertTrue(out.startswith("FAIL:"), out)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"results": {"server": {"S36": {"rows": []}}, "db": {}}}, f)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p, "1|Y"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 1)
            self.assertIn("FAIL", r.stdout)

    def test_run_lab_wires_proof_13(self):
        sh = read("lab", "run-lab.sh")
        self.assertIn('python3 "$HERE/assert-ifi.py" "$OUT/results.json" "$IFI"', sh)
        self.assertIn("FROM sys.dm_server_services WHERE process_id = CAST(SERVERPROPERTY('ProcessID') AS int)", sh)
        self.assertLess(sh.index("assert-version.py"), sh.index("assert-ifi.py"))
        # Read as sa with -b, output stripped, and refused unless it has the expected characters.
        block = sh[sh.index("IFI=$("):sh.index("assert-ifi.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn('*[!0-9NULY\\|]*) echo "FAIL', block)


if __name__ == "__main__":
    unittest.main()
