"""Offline tests for lab/assert-lpim.py (the S39 lab proof gate) and its run-lab.sh wiring."""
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
_spec = importlib.util.spec_from_file_location("assert_lpim", os.path.join(ROOT, "lab", "assert-lpim.py"))
assert _spec is not None and _spec.loader is not None
alp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(alp)

import test_s39_lpim as s39  # noqa: E402

SCRIPT = os.path.join(ROOT, "lab", "assert-lpim.py")
RAM_MB = str(s39.PHYS_KB // 1024)


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class AssertLpimTests(unittest.TestCase):
    def run_on(self, s39_result, seen, raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                if raw is not None:
                    f.write(raw)
                else:
                    server = {} if s39_result is None else {"S39": s39_result}
                    json.dump({"results": {"server": server, "db": {}}}, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = alp.main(p, seen)
        return rc, buf.getvalue()

    def real(self, model, maxmem=s39.DEFAULT, edition=3, setting=True):
        # The rows the shipped S39 SQL itself returns offline for that server state.
        return {"rows": s39.run(model, maxmem, edition, setting=setting)}

    def seen(self, model, maxmem=s39.DEFAULT, edition=3, setting=True):
        ed = "NULL" if edition is None else str(edition)
        return f"{model or 'NULL'}|{maxmem if setting else 'NULL'}|{RAM_MB}|{ed}"

    def test_every_branch_matches_the_real_query(self):
        cases = [("CONVENTIONAL", s39.DEFAULT, 3, True), ("CONVENTIONAL", 4096, 2, True),
                 ("LOCK_PAGES", s39.DEFAULT, 3, True), ("LOCK_PAGES", 57344, 3, True),
                 ("LARGE_PAGES", s39.DEFAULT, 3, True), ("LOCK_PAGES", s39.DEFAULT, 4, False),
                 (None, 57344, 2, True), ("NEW_MODEL", 57344, 3, True),
                 ("LOCK_PAGES", s39.DEFAULT, 8, True), (None, 57344, 5, True),
                 ("LOCK_PAGES", s39.DEFAULT, None, True)]
        for model, mx, edition, setting in cases:
            rc, out = self.run_on(self.real(model, mx, edition, setting), self.seen(model, mx, edition, setting))
            self.assertEqual(rc, 0, (model, mx, edition, setting, out))
            self.assertIn("proof:", out)
            self.assertIn("offline only", out)

    def test_lab_conventional_branch_no_row(self):
        rc, out = self.run_on({"rows": []}, f"CONVENTIONAL|{s39.DEFAULT}|15995|3")
        self.assertEqual(rc, 0, out)
        self.assertIn("no row", out)
        self.assertIn("edition 3", out)

    def test_mismatches_fail(self):
        cases = [
            (self.real("LOCK_PAGES"), self.seen("LOCK_PAGES", 57344)),
            ({"rows": []}, self.seen("LOCK_PAGES")),
            ({"rows": []}, self.seen(None)),
            (self.real("LOCK_PAGES"), self.seen("CONVENTIONAL")),
            (self.real("LOCK_PAGES"), self.seen("LOCK_PAGES", edition=8)),
            (self.real("LOCK_PAGES", setting=False), self.seen("LOCK_PAGES")),
        ]
        for result, seen in cases:
            rc, out = self.run_on(result, seen)
            self.assertEqual(rc, 1, (result, seen, out))
            self.assertTrue(out.startswith("FAIL"), out)

    def test_each_corrupted_column_is_named(self):
        good = self.real("LOCK_PAGES")["rows"][0]
        for i, col in enumerate(alp.COLS):
            row = list(good)
            row[i] = row[i] + "x"
            rc, out = self.run_on({"rows": [row]}, self.seen("LOCK_PAGES"))
            self.assertEqual(rc, 1, col)
            self.assertIn(col, out)

    def test_two_rows_fail(self):
        row = self.real("LOCK_PAGES")["rows"][0]
        rc, out = self.run_on({"rows": [row, row]}, self.seen("LOCK_PAGES"))
        self.assertEqual(rc, 1)
        self.assertIn("exactly one row", out)

    def test_check_error_fails(self):
        rc, out = self.run_on({"error": "Invalid column name 'sql_memory_model_desc'."}, self.seen("CONVENTIONAL"))
        self.assertEqual(rc, 1)
        self.assertIn("errored", out)

    def test_malformed_inputs_fail_cleanly(self):
        good = {"rows": []}
        ok = f"CONVENTIONAL|{s39.DEFAULT}|15995|3"
        cases = [
            (None, ok, None), (good, "CONVENTIONAL|1|2", None), (good, "conventional|1|2|3", None),
            (good, "CONVENTIONAL|1|2|L", None), (good, "CONVENTIONAL||2|3", None),
            (good, "CONVENTIONAL|\u00b9|2|3", None), (good, "CONVENTIONAL|12345678901|2|3", None),
            (good, "CONVENTIONAL|1|1234567890123|3", None), (good, "CONVENTIONAL |1|2|3", None),
            (good, "CONVENTIONAL|1|2|3|x", None), (good, None, None), (good, "A" * 61 + "|1|2|3", None),
            (good, "CONVENTIONAL|1|2|1234", None), (good, "CONVENTIONAL|1|2|\u00b3", None),
            ({"rows": "x"}, ok, None), ({"rows": [["a", "b", "c"]]}, ok, None),
            ({"rows": [["a", "b", "c", 4]]}, ok, None), ("x", ok, None),
            (None, ok, "not json"), (None, ok, "[]"), (None, ok, '{"results": []}'),
            (None, ok, '{"results": {"server": []}}'), (None, ok, "[" * 100000),
            (None, ok, '{"results": {"server": {"S39": {"rows": []}}}, "x": NaN}'),
            (None, ok, '{"results": {"server": {"S39": {"rows": []}}}, "x": Infinity}'),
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
                json.dump({"results": {"server": {"S39": {"rows": []}}, "db": {}}}, f)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p, f"CONVENTIONAL|{s39.DEFAULT}|15995|3"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 1)
            self.assertIn("FAIL", r.stdout)

    def test_run_lab_wires_proof_16(self):
        sh = read("lab", "run-lab.sh")
        self.assertIn('python3 "$HERE/assert-lpim.py" "$OUT/results.json" "$LPIM"', sh)
        self.assertIn("FROM sys.dm_os_sys_info;", sh)
        self.assertLess(sh.index("assert-tempdb.py"), sh.index("assert-lpim.py"))
        block = sh[sh.index("LPIM=$("):sh.index("assert-lpim.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("name = 'max server memory (MB)'", block)
        self.assertIn("SERVERPROPERTY('EngineEdition')", block)
        self.assertNotIn("@@VERSION", block)
        self.assertIn('*[!A-Z0-9_\\|]*) echo "FAIL', block)


if __name__ == "__main__":
    unittest.main()
