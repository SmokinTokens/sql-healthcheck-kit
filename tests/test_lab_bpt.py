"""lab/assert-bpt.py (lab proof 39, S65): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed before
seed-plancache, reads the option as sa and runs the assert (grant-reader.sql untouched)."""
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSERT = os.path.join(ROOT, "lab", "assert-bpt.py")
SEED = os.path.join(ROOT, "lab", "seed-bpt.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s65_bpt import run as run_sql  # noqa: E402

S65 = next(c for c in SERVER_CHECKS if c["id"] == "S65")
_spec = importlib.util.spec_from_file_location("assert_bpt", ASSERT)
assert _spec is not None and _spec.loader is not None
AB = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AB)

SA = "BPT|3|3|1;"
ROWS = [["3", "3", "0", "medium", AB.PENDING_NONE, AB.NOTE_LOW_VALUE]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S65": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertBptTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AB.NOTE_OFF_IN_USE, AB.NOTE_LOW_VALUE, AB.NOTE_ON, AB.NOTE_UNKNOWN,
                     AB.PENDING_RESTART, AB.PENDING_RECONFIGURE):
            self.assertIn(text, S65["sql"])
        self.assertEqual(S65["cols"], AB.COLS)
        self.assertEqual(AB.WIDTH, len(S65["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        vals = (0, 1, 3, 4, 5, 6, 20, 86400, 86401, -1)
        for in_use in vals:
            for cfg in vals:
                for dyn in (0, 1):
                    self.assertEqual(run_sql(in_use, cfg, dyn), AB.predict(in_use, cfg, dyn),
                                     (in_use, cfg, dyn))

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(AB.predict(*AB.SEEDED), ROWS)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S65 and listed exactly the 1 row(s)"), out)
        self.assertIn("offline only", out)

    def test_sa_read_not_the_fixture_fails(self):
        for text in ("BPT|0|0|1;", "BPT|0|3|1;", "BPT|3|3|0;", "BPT|5|5|1;", "BPT|3|5|1;"):
            rc, out = run_on({"rows": AB.predict(*AB.parse_sa(text))}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(AB.WIDTH):
            rows = [list(ROWS[0])]
            rows[0][i] = rows[0][i] + "x"
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1, i)
            named = out.split("differs from sa's read in: ", 1)
            self.assertEqual(len(named), 2, (i, out))
            self.assertEqual(named[1].strip(), AB.COLS[i], (i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "duplicate": {"rows": ROWS + ROWS},
            "low concern": {"rows": [["3", "3", "0", "low", AB.PENDING_NONE, AB.NOTE_LOW_VALUE]]},
            "on note": {"rows": [["3", "3", "0", "medium", AB.PENDING_NONE, AB.NOTE_ON]]},
            "reconfigure pending": {"rows": [["3", "3", "0", "medium", AB.PENDING_RECONFIGURE,
                                              AB.NOTE_LOW_VALUE]]},
            "errored": {"error": "boom"},
            "not judged": {"error": S65["unjudged"]["error"]},
            "sentinel row": {"rows": [list(AB.UNKNOWN_ROW)]},
            "short row": {"rows": [ROWS[0][:5]]},
            "non-string": {"rows": [[3, "3", "0", "medium", AB.PENDING_NONE, AB.NOTE_LOW_VALUE]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        for text in ("", "x", "BPT|3|3|1", "BPT|3|3;", "BPT|3|3|1|1;", "BPT|86401|3|1;", "BPT|-1|3|1;",
                     "BPT|3|3|2;", "BPT|NULL|NULL|NULL;", "FF|3|3|1;", "BPT|3|3|1;BPT|3|3|1;",
                     "BPT|\u00b3|3|1;", "BPT|3|\u0663|1;", "BPT|000003|3|1;", " BPT|3|3|1;", "BPT|3|3|1; ",
                     "BPT|3|" + "9" * 5000 + "|1;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:40])
            self.assertTrue(out.startswith("FAIL: SA_READ"), (text[:40], out))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S65": NaN}}}',
                    '{"results": {"server": {"S65": {"rows": [["3", Infinity, "0", "m", "x", "y"]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S65": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)

    def test_duplicate_keys_refused(self):
        # json.load keeps the last repeated key; a later valid S65/rows/server must not hide an earlier one.
        rows = json.dumps(ROWS)
        for raw in (
            '{"results": {"server": {"S65": {"error": "boom"}, "S65": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S65": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S65": {"error": "x"}}, "server": {"S65": {"rows": ' + rows + '}}, "db": {}}}',
        ):
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw)
            self.assertEqual(out.strip(), "FAIL: cannot read results JSON", raw)


class SeedTests(unittest.TestCase):
    def setUp(self):
        with open(SEED, encoding="utf-8") as f:
            self.sql = f.read()

    def test_plants_three_and_gates(self):
        self.assertIn("LAB ONLY. Never run this on a real server.", self.sql)
        self.assertIn("EXEC sp_configure 'blocked process threshold', 3;", self.sql)
        # The seed changes no other option: exactly one sp_configure call and one RECONFIGURE.
        self.assertEqual(self.sql.count("EXEC sp_configure"), 1)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        for code in ("50210", "50211", "50212"):
            self.assertIn(f"THROW {code}", self.sql)
        set_at = self.sql.index("'blocked process threshold', 3")
        self.assertLess(self.sql.index("THROW 50210"), set_at)
        self.assertLess(self.sql.index("THROW 50211"), set_at)
        self.assertGreater(self.sql.index("THROW 50212"), set_at)
        self.assertEqual(AB.SEEDED, (3, 3, 1))

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        for fn in os.listdir(os.path.join(ROOT, "lab")):
            if fn.startswith("seed-") and fn.endswith(".sql") and fn != "seed-bpt.sql":
                with open(os.path.join(ROOT, "lab", fn), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(mine & other, fn)

    def test_advanced_options_gate_refuses_a_pending_zero(self):
        m = re.search(r"IF NOT EXISTS \((SELECT 1 FROM sys\.configurations\s+WHERE name = 'show advanced "
                      r"options'.*?)\)\s+THROW 50211", self.sql, re.S)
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
        # seed-bpt runs RECONFIGURE, which clears the plan cache, so it must run BEFORE seed-plancache.
        seed = sh.index('as_sa "$HERE/seed-bpt.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-bpt.sql"'), 1)
        with open(os.path.join(ROOT, "lab", "seed-workers.sql"), encoding="utf-8") as f:
            self.assertIn("EXEC sp_configure 'show advanced options', 1;", f.read())
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("BPT=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-bpt.py" "$OUT/results.json" "$BPT"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-bpt.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("FROM sys.configurations WHERE name = 'blocked process threshold (s)'", block)
        self.assertIn("'NULL|NULL|NULL'", block)
        self.assertIn('echo "FAIL: could not read blocked process threshold as sa"; exit 1', block)
        self.assertIn("Proof 39", block)
        self.assertEqual(sh.count("Proof 39"), 1)

    def test_sa_read_concats_no_catalog_text(self):
        # Msg 451 guard: the CONCAT uses only CASTs of numeric values and literals.
        read = self.sh.index("BPT=$(echo")
        line = self.sh[read:self.sh.index("\n", read)]
        select_list = line[line.index("SELECT CONCAT('BPT|'"):line.index("FROM sys.configurations")]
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
