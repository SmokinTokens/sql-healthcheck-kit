"""Offline tests for lab/assert-tempdb.py, lab/seed-tempdb.sql and their run-lab.sh wiring (S38)."""
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
_spec = importlib.util.spec_from_file_location("assert_tempdb", os.path.join(ROOT, "lab", "assert-tempdb.py"))
assert _spec is not None and _spec.loader is not None
atd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(atd)

import test_s38_tempdb_files as s38  # noqa: E402

from kit_docs import kit_docs

SCRIPT = os.path.join(ROOT, "lab", "assert-tempdb.py")
MB = 128
# A typical Linux container after the seed: one 8 MB file at 64 MB growth, plus lab_s38_pct.
SEEN = "tempdev:1024:8192:0:-1;lab_s38_pct:3072:10:1:-1"


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def shipped_rows(sa_seen):
    """Run the SHIPPED S38 SQL (SQLite harness) on the files sa saw, as the runner returns them."""
    files = []
    for fid, part in enumerate(sa_seen.split(";"), start=1):
        name, size, growth, pct, mx = part.split(":")
        files.append((fid if fid == 1 else fid + 1, 0, name, int(size), int(growth), int(pct), int(mx)))
    files.append((2, 1, "templog", 1024, 10, 1, -1))
    # The runner strips each cell (sqlcmd -W), so the trailing blank after '; ' goes.
    return [[str(c).strip() for c in r] for r in s38.run(files)]


class AssertTempdbTests(unittest.TestCase):
    def run_on(self, result, sa_seen, raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                if raw is not None:
                    f.write(raw)
                else:
                    json.dump({"results": {"server": {"S38": result}, "db": {}}}, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = atd.main(p, sa_seen)
            return rc, buf.getvalue()

    def test_prediction_matches_shipped_sql(self):
        # The assert's own rules must agree with the shipped query on every branch it models.
        layouts = [
            SEEN,
            "tempdev:3072:10:1:-1;lab_s38_pct:3072:10:1:-1",          # only percent growth
            "tempdev:1024:8192:0:-1;temp2:1024:8192:0:-1;lab_s38_pct:3072:10:1:-1",
            "tempdev:1024:8192:0:-1;temp2:1024:8192:0:-1",            # clean
            "tempdev:1024:0:0:-1;temp2:1024:8192:0:-1",               # growth 0
            "tempdev:1024:8192:0:0;temp2:1024:8192:0:0",              # max_size 0
            "tempdev:1024:100:0:-1;temp2:1025:100:0:2560",            # KB growth, KB max, 1 page
        ]
        for seen in layouts:
            want = atd.expected(atd.parse_seen(seen))
            self.assertEqual(want, shipped_rows(seen), seen)

    def test_seeded_lab_passes(self):
        rows = shipped_rows(SEEN)
        self.assertEqual([r[0] for r in rows], ["tempdev", "lab_s38_pct"])
        self.assertIn("percent growth;", rows[0][4])
        rc, out = self.run_on({"rows": rows}, SEEN)
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S38: 2 tempdb data file row(s)"), out)
        self.assertIn("offline only", out)

    def test_each_corrupted_column_fails_and_is_named(self):
        rows = shipped_rows(SEEN)
        for row in range(len(rows)):
            for col in range(atd.WIDTH):
                bad = [list(r) for r in rows]
                bad[row][col] = bad[row][col] + "x"
                rc, out = self.run_on({"rows": bad}, SEEN)
                self.assertEqual(rc, 1, (row, col))
                self.assertIn(f"row {row}", out)
                self.assertIn(f"column(s) [{col}] differ", out)

    def test_missing_extra_or_reordered_rows_fail(self):
        rows = shipped_rows(SEEN)
        for result in ({"rows": rows[:1]}, {"rows": rows + [rows[0]]}, {"rows": rows[::-1]},
                       {"rows": []}):
            rc, out = self.run_on(result, SEEN)
            self.assertEqual(rc, 1, result)
            self.assertTrue(out.startswith("FAIL:"), out)

    def test_seed_not_applied_fails(self):
        for seen in ("tempdev:1024:8192:0:-1", "tempdev:1024:8192:0:-1;lab_s38_pct:3072:8192:0:-1",
                     "tempdev:1024:8192:0:-1;lab_s38_pct:3072:10:0:-1"):
            rc, out = self.run_on({"rows": []}, seen)
            self.assertEqual(rc, 1, seen)
            self.assertIn("seed-tempdb.sql did not apply", out)

    def test_malformed_inputs_fail_cleanly(self):
        ok = json.dumps({"results": {"server": {"S38": {"rows": shipped_rows(SEEN)}}, "db": {}}})
        cases = [
            ({"rows": []}, "", None), ({"rows": []}, None, None), ({"rows": []}, "x", None),
            ({"rows": []}, "tempdev:1024:8192:2:-1;lab_s38_pct:3072:10:1:-1", None),
            ({"rows": []}, "tempdev:1024:8192:0:-2;lab_s38_pct:3072:10:1:-1", None),
            ({"rows": []}, "tempdev:\u00b9024:8192:0:-1;lab_s38_pct:3072:10:1:-1", None),
            ({"rows": []}, "tempdev:1" + "0" * 5000 + ":8192:0:-1;lab_s38_pct:3072:10:1:-1", None),
            ({"rows": []}, "temp dev:1024:8192:0:-1;lab_s38_pct:3072:10:1:-1", None),
            ({"rows": []}, "lab_s38_pct:3072:10:1:-1;lab_s38_pct:3072:10:1:-1", None),
            ({"rows": []}, SEEN + ";", None),
            ({"error": "boom"}, SEEN, None), ({}, SEEN, None), ({"rows": "x"}, SEEN, None),
            ({"rows": [["a", "b"]]}, SEEN, None), ({"rows": [["a"] * 4 + [3]]}, SEEN, None),
            ("x", SEEN, None),
            (None, SEEN, "not json"), (None, SEEN, "[]"), (None, SEEN, '{"results": []}'),
            (None, SEEN, '{"results": {"server": []}}'), (None, SEEN, "[" * 100000),
        ]
        for const in ("NaN", "Infinity", "-Infinity"):
            cases.append((None, SEEN, ok[:-1] + ', "x": ' + const + "}"))
        for result, sa, raw in cases:
            rc, out = self.run_on(result, sa, raw)
            self.assertEqual(rc, 1, (result, sa and sa[:60], raw and raw[:60], out))
            self.assertEqual(len(out.strip().splitlines()), 1, out)
            self.assertTrue(out.startswith("FAIL:"), out)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"results": {"server": {"S38": {"rows": shipped_rows(SEEN)}}, "db": {}}}, f)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p, SEEN],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = subprocess.run([sys.executable, "-I", SCRIPT, p], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 1)
            self.assertIn("FAIL", r.stdout)


class SeedAndWiringTests(unittest.TestCase):
    def test_seed_plants_percent_growth_file_only(self):
        sql = read("lab", "seed-tempdb.sql")
        self.assertTrue(sql.startswith("-- LAB ONLY. Never run this on a real server."))
        self.assertIn("ALTER DATABASE tempdb ADD FILE", sql)
        self.assertIn("SIZE = 24MB, FILEGROWTH = 10%", sql)
        self.assertIn("THROW 50050", sql)   # refuses a reused container
        self.assertIn("THROW 50052", sql)   # re-checks the planted file
        # The seed never removes, shrinks or resizes an existing tempdb file.
        upper = sql.upper()
        for word in ("REMOVE FILE", "SHRINK", "MODIFY FILE", "DROP "):
            self.assertNotIn(word, upper)

    def test_run_lab_wires_seed_and_proof_15(self):
        sh = read("lab", "run-lab.sh")
        self.assertLess(sh.index('as_sa "$HERE/seed-alerts.sql"'), sh.index('as_sa "$HERE/seed-tempdb.sql"'))
        self.assertLess(sh.index('as_sa "$HERE/seed-tempdb.sql"'), sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertIn('python3 "$HERE/assert-tempdb.py" "$OUT/results.json" "$TEMPDB"', sh)
        self.assertLess(sh.index("assert-maxdop.py"), sh.index("assert-tempdb.py"))
        block = sh[sh.index("TEMPDB=$("):sh.index("assert-tempdb.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM tempdb.sys.database_files WHERE type = 0", block)
        self.assertIn("WITHIN GROUP (ORDER BY file_id)", block)
        self.assertIn('echo "FAIL: could not read the tempdb data files as sa"', block)

    def test_readme_names_proof_15(self):
        readme = re.sub(r"\s+", " ", kit_docs())
        self.assertIn("lab proof 15", readme)
        self.assertIn("`lab/seed-tempdb.sql`", readme)


if __name__ == "__main__":
    unittest.main()
