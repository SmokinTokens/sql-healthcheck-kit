"""lab/assert-fillfactor.py (lab proof 32, S58): offline tests of its pass/fail gate, that its
prediction agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed
before seed-plancache, reads the option as sa and runs the assert (grant-reader.sql untouched)."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-fillfactor.py")
SEED = os.path.join(ROOT, "lab", "seed-fillfactor.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s58_fillfactor import run as run_sql  # noqa: E402

S58 = next(c for c in SERVER_CHECKS if c["id"] == "S58")
_spec = importlib.util.spec_from_file_location("assert_fillfactor", ASSERT)
assert _spec is not None and _spec.loader is not None
AF = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AF)

SA = "FF|0|90|0;"
ROWS = [["0", "90", "0", AF.PENDING_RESTART, AF.NOTE_FULL_IN_USE]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S58": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertFillfactorTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AF.NOTE_FULL_IN_USE, AF.NOTE_BACK_TO_FULL, AF.NOTE_LOW, AF.PENDING_RESTART,
                     AF.PENDING_RECONFIGURE):
            self.assertIn(text, S58["sql"])
        self.assertEqual(S58["cols"], AF.COLS)
        self.assertEqual(AF.WIDTH, len(S58["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        for in_use in (0, 1, 50, 90, 99, 100):
            for cfg in (0, 1, 50, 90, 99, 100):
                for dyn in (0, 1):
                    self.assertEqual(run_sql(in_use, cfg, dyn), AF.predict(in_use, cfg, dyn),
                                     (in_use, cfg, dyn))

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(AF.predict(*AF.SEEDED), ROWS)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S58 and listed exactly the 1 row(s)"), out)
        self.assertIn("offline only", out)

    def test_sa_read_not_the_fixture_fails(self):
        # A restart (90 in use), a missing seed (0/0) or a dynamic option is not the planted state.
        for text in ("FF|90|90|0;", "FF|0|0|0;", "FF|0|90|1;", "FF|0|80|0;", "FF|100|90|0;"):
            rc, out = run_on({"rows": AF.predict(*AF.parse_sa(text))}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(AF.WIDTH):
            rows = [list(ROWS[0])]
            rows[0][i] = rows[0][i] + "x"
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1, i)
            named = out.split("differs from sa's read in: ", 1)
            self.assertEqual(len(named), 2, (i, out))
            self.assertEqual(named[1].strip(), AF.COLS[i], (i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "duplicate": {"rows": ROWS + ROWS},
            "low note": {"rows": [["0", "90", "0", AF.PENDING_RESTART, AF.NOTE_LOW]]},
            "reconfigure pending": {"rows": [["0", "90", "0", AF.PENDING_RECONFIGURE, AF.NOTE_FULL_IN_USE]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S58["unjudged"]["error"]},
            "sentinel row": {"rows": [["unknown", "unknown", "0", "unknown", "x"]]},
            "short row": {"rows": [ROWS[0][:4]]},
            "non-string": {"rows": [[0, "90", "0", AF.PENDING_RESTART, AF.NOTE_FULL_IN_USE]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        for text in ("", "x", "FF|0|90|0", "FF|0|90;", "FF|0|90|0|0;", "FF|101|90|0;", "FF|-1|90|0;",
                     "FF|0|90|2;", "FF|NULL|NULL|NULL;", "XX|0|90|0;", "FF|0|90|0;FF|0|90|0;",
                     "FF|\u00b9|90|0;", "FF|0|9\u0660|0;", "FF|0000|90|0;", " FF|0|90|0;", "FF|0|90|0; ",
                     "FF|0|" + "9" * 5000 + "|0;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:40])
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text[:40], out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S58": NaN}}}',
                    '{"results": {"server": {"S58": {"rows": [["0", Infinity, "0", "x", "y"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S58": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)


class SeedTests(unittest.TestCase):
    def setUp(self):
        with open(SEED, encoding="utf-8") as f:
            self.sql = f.read()

    def test_plants_ninety_and_gates(self):
        self.assertIn("LAB ONLY. Never run this on a real server.", self.sql)
        self.assertIn("EXEC sp_configure 'fill factor', 90;", self.sql)
        # The seed changes no other option: exactly one sp_configure call and one RECONFIGURE.
        self.assertEqual(self.sql.count("EXEC sp_configure"), 1)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        for code in ("50150", "50151", "50152", "50153"):
            self.assertIn(f"THROW {code}", self.sql)
        # It needs show advanced options already on in use, checked before the change.
        self.assertLess(self.sql.index("THROW 50153"), self.sql.index("'fill factor', 90"))
        self.assertIn("name = 'show advanced options' AND CAST(value_in_use AS int) = 1", self.sql)
        # The gate before seeding refuses a non-default start; the gates after check 90 configured,
        # 0 in use and the option static (no restart happened).
        self.assertLess(self.sql.index("THROW 50150"), self.sql.index("'fill factor', 90"))
        self.assertIn("CAST(value_in_use AS int) = 0", self.sql)
        self.assertIn("CAST(is_dynamic AS int) = 0", self.sql)
        self.assertEqual(AF.SEEDED, (0, 90, 0))

    def test_advanced_options_gate_refuses_a_pending_zero(self):
        # Run the seed's own 50153 gate subquery on SQLite. A configured 0 waiting for RECONFIGURE
        # (running 1) must fail the gate, or the seed's RECONFIGURE would turn advanced options off.
        import re
        import sqlite3
        m = re.search(r"IF NOT EXISTS \((SELECT 1 FROM sys\.configurations\s+WHERE name = 'show advanced "
                      r"options'.*?)\)\s+THROW 50153", self.sql, re.S)
        assert m is not None
        probe = m.group(1)
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            with closing(sqlite3.connect(":memory:")) as con:
                con.execute("ATTACH DATABASE ':memory:' AS sys")
                con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER)")
                con.execute("INSERT INTO sys.configurations VALUES ('show advanced options', ?, ?)", (cfg, in_use))
                self.assertEqual(bool(con.execute(probe).fetchall()), ok, (in_use, cfg))


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        # seed-fillfactor runs RECONFIGURE, which clears the plan cache, so it must run BEFORE seed-plancache.
        seed = sh.index('as_sa "$HERE/seed-fillfactor.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-fillfactor.sql"'), 1)
        # An earlier seed turns show advanced options on (seed-fillfactor only checks it).
        with open(os.path.join(ROOT, "lab", "seed-workers.sql"), encoding="utf-8") as f:
            self.assertIn("EXEC sp_configure 'show advanced options', 1;", f.read())
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("FILLFACTOR=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        self.assertLess(sh.index('assert-surface2.py" "$OUT'), read)
        call = 'python3 "$HERE/assert-fillfactor.py" "$OUT/results.json" "$FILLFACTOR"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-fillfactor.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.configurations WHERE name = 'fill factor (%)'", block)
        self.assertIn("'NULL|NULL|NULL'", block)
        self.assertIn('echo "FAIL: could not read fill factor as sa"; exit 1', block)
        self.assertIn("Proof 32", block)

    def test_sa_read_concats_no_catalog_text(self):
        # Msg 451 guard: the CONCAT uses only CASTs of numeric values and literals.
        read = self.sh.index("FILLFACTOR=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        select_list = line[line.index("SELECT CONCAT('FF|'"):line.index("FROM sys.configurations")]
        self.assertIn("CAST(CAST(value_in_use AS int)", select_list)
        self.assertIn("CAST(CAST(value AS int)", select_list)
        self.assertIn("CAST(CAST(is_dynamic AS int)", select_list)
        self.assertNotIn("name", select_list)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
