"""lab/assert-polyexport.py (lab proof 47, S73): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed before seed-numaph and
seed-plancache, reads the options as sa and runs the assert (grant-reader.sql untouched)."""
import importlib.util
import itertools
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
ASSERT = os.path.join(ROOT, "lab", "assert-polyexport.py")
SEED = os.path.join(ROOT, "lab", "seed-polyexport.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s73_polyexport import run as run_sql  # noqa: E402

S73 = next(c for c in SERVER_CHECKS if c["id"] == "S73")
_spec = importlib.util.spec_from_file_location("assert_polyexport", ASSERT)
assert _spec is not None and _spec.loader is not None
AP = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AP)

# SQL Server 2022 image: hadoop connectivity may or may not have a row; both shapes are tested.
SA = "O|allow polybase export|1|1|1|0|1;O|hadoop connectivity|0|0|0|0|7;E;"
SA_NO_HADOOP = "O|allow polybase export|1|1|1|0|1;E;"
OPTS = AP.parse_sa(SA)
ROWS = AP.predict(OPTS)


def run_on(check, sa=SA, raw=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "results.json")
        with open(path, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S73": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, path, sa], capture_output=True, text=True)
        return r.returncode, r.stdout


class PredictionTests(unittest.TestCase):
    def test_fixture_rows(self):
        self.assertEqual(len(ROWS), 1)
        self.assertEqual(ROWS[0], [AP.EXPORT, "1", "1", "0", "medium", AP.PENDING_NONE, AP.NOTE_EXPORT_ON])
        self.assertEqual(AP.predict(AP.parse_sa(SA_NO_HADOOP)), ROWS)

    def test_prediction_matches_shipped_sql(self):
        # Every combination of interesting values: the assert's rule == the shipped SQL on SQLite.
        e_vals = [0, 1, 2]
        h_vals = [0, 1, 7, 8]
        for ei, ec, hi, hc, ed, hd in itertools.product(e_vals, e_vals, h_vals, h_vals[:3], (0, 1), (0, 1)):
            opts = {AP.EXPORT: (ei, ec, ed, 0, 1), AP.HADOOP: (hi, hc, hd, 0, 7)}
            want = AP.predict(opts)
            got = run_sql(export=(ei, ec), hadoop=(hi, hc), export_dyn=ed, hadoop_dyn=hd)
            self.assertEqual(got, want, (ei, ec, hi, hc, ed, hd))
        for dyn in (None, 2):
            opts = {AP.EXPORT: (1, 1, dyn, 0, 1)}
            self.assertEqual(run_sql(export=(1, 1), export_dyn=dyn, skip=(AP.HADOOP,)), AP.predict(opts), dyn)
        # Missing hadoop row: nothing for it; missing export row: unknown.
        self.assertEqual(run_sql(export=(1, 1), skip=(AP.HADOOP,)),
                         AP.predict({AP.EXPORT: (1, 1, 1, 0, 1)}))
        self.assertEqual(run_sql(hadoop=(7, 7), skip=(AP.EXPORT,)),
                         AP.predict({AP.HADOOP: (7, 7, 0, 0, 7)}))
        # A wider maximum on the hadoop row (8 on SQL Server 2019 CU11+ builds).
        self.assertEqual(run_sql(hadoop=(8, 8), hadoop_range=(0, 8)),
                         AP.predict({AP.EXPORT: (0, 0, 1, 0, 1), AP.HADOOP: (8, 8, 0, 0, 8)}))

    def test_notes_match_sql_text(self):
        flat = S73["sql"].replace("''", "'")
        for note in (AP.NOTE_EXPORT_OFF, AP.NOTE_EXPORT_ON, AP.NOTE_HADOOP_OFF, AP.NOTE_HADOOP_HEAD,
                     AP.NOTE_HADOOP_TAIL, AP.NOTE_UNKNOWN, AP.PENDING_RECONFIGURE, AP.PENDING_RESTART):
            self.assertIn(note, flat, note[:40])
        self.assertEqual(AP.COLS, S73["cols"])
        self.assertEqual(AP.WIDTH, len(S73["cols"]))


class AssertGateTests(unittest.TestCase):
    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S73"))
        self.assertIn(AP.OFFLINE, out)
        self.assertIn("allow polybase export 1 configured with 1 in use", out)
        self.assertIn("hadoop connectivity 0 configured with 0 in use, not listed", out)
        rc, out = run_on({"rows": ROWS}, SA_NO_HADOOP)
        self.assertEqual(rc, 0, out)
        self.assertIn("hadoop connectivity absent", out)
        # A static build keeps the default 0 in use, pending a restart: still the fixture.
        static = "O|allow polybase export|0|1|0|0|1;E;"
        rows = AP.predict(AP.parse_sa(static))
        self.assertEqual([r[5] for r in rows], [AP.PENDING_RESTART])
        rc, out = run_on({"rows": rows}, static)
        self.assertEqual(rc, 0, out)
        # A different hadoop maximum on sa's row does not change the fixture.
        rc, out = run_on({"rows": ROWS}, SA.replace("|0|0|0|0|7;", "|0|0|0|0|8;"))
        self.assertEqual(rc, 0, out)

    def test_not_the_seeded_fixture(self):
        for text in (SA.replace("export|1|1|1|", "export|0|0|1|"),
                     SA.replace("export|1|1|1|", "export|0|1|1|"),
                     SA.replace("export|1|1|1|", "export|1|1|0|"),
                     SA.replace("export|1|1|1|", "export|1|0|1|"),
                     SA.replace("connectivity|0|0|", "connectivity|7|7|"),
                     SA.replace("connectivity|0|0|", "connectivity|0|7|"),
                     "O|hadoop connectivity|0|0|0|0|7;E;", "E;"):
            parsed = AP.parse_sa(text)
            self.assertIsNotNone(parsed, text)
            rc, out = run_on({"rows": AP.predict(parsed)}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for i in range(AP.WIDTH):
            rows = [list(x) for x in ROWS]
            rows[0][i] = rows[0][i] + "x"
            rc, out = run_on({"rows": rows})
            self.assertEqual(rc, 1, i)
            if i == 0:
                self.assertIn("listed options", out, i)
                continue
            named = out.split("differs from sa's read in: ", 1)
            self.assertEqual(len(named), 2, (i, out))
            self.assertEqual(named[1].strip(), AP.COLS[i], (i, out))

    def test_failures(self):
        hadoop_row = [AP.HADOOP, "0", "0", "0", "low", AP.PENDING_NONE, AP.NOTE_HADOOP_OFF]
        cases = {
            "no rows": {"rows": []},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "extra hadoop": {"rows": ROWS + [hadoop_row]},
            "pending": {"rows": [ROWS[0][:5] + [AP.PENDING_RECONFIGURE] + ROWS[0][6:]]},
            "extra unknown": {"rows": ROWS + [list(AP.UNKNOWN_ROW)]},
            "errored": {"error": "boom"},
            "not judged": {"error": S73["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:6]]},
            "non-string": {"rows": [[0] + ROWS[0][1:]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        opt = "O|allow polybase export|1|1|1|0|1;"
        for text in ("", "x", SA[:-1], SA[:-2], opt, opt + opt + "E;", "E;" + opt, opt + "E;E;",
                     "O|allow polybase export|1|1|1|0;E;", "O|allow polybase export|1|1|2|0|1;E;",
                     "O|polybase enabled|1|1|0|0|1;E;", "X|allow polybase export|1|1|1|0|1;E;",
                     opt + "e;", opt + "E", opt + "E; ", " " + SA,
                     SA.replace("|1|1|1|0|1;", "|\u00b9|1|1|0|1;"), SA.replace("|1|1|1|0|1;", "|01|1|1|0|1;"),
                     SA.replace("|1|1|1|0|1;", "|-0|1|1|0|1;"), SA.replace("|1|1|1|0|1;", "|+1|1|1|0|1;"),
                     SA.replace("|1|1|1|0|1;", "|" + "9" * 5000 + "|1|1|0|1;"),
                     SA.replace("|1|1|1|0|1;", "|2147483648|1|1|0|1;"),
                     "O|allow polybase export|NULL|NULL|NULL|NULL|NULL;E;", opt[:-1] + "E;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:60])
            self.assertTrue(out.startswith("FAIL: SA_READ") or "seeded fixture" in out, (text[:60], out))
        for bad in ("-0", "-1", "+1", "01", "1.0", " 1", "\u0661", "2147483648"):
            self.assertIsNone(AP._int(bad), bad)
        for good, v in (("0", 0), ("1", 1), ("7", 7), ("2147483647", 2147483647)):
            self.assertEqual(AP._int(good), v, good)

    def test_out_of_range_on_sa_row_is_not_judged(self):
        # If the row's own maximum is below the planted value, the prediction holds the unknown row and the
        # reader's planted row no longer matches.
        text = SA.replace("export|1|1|1|0|1;", "export|1|1|1|0|0;")
        parsed = AP.parse_sa(text)
        self.assertIn(AP.UNKNOWN_ROW, AP.predict(parsed))
        rc, out = run_on({"rows": ROWS}, text)
        self.assertEqual(rc, 1, out)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S73": NaN}}}',
                    '{"results": {"server": {"S73": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S73": {"rows": ROWS}}, "db": {}}})
        for num in ("1e999", "-1e999"):
            rc, out = run_on(None, raw='{"secs": ' + num + ', ' + good[1:])
            self.assertEqual(rc, 1, num)
            self.assertEqual(out.strip().splitlines(), ["FAIL: cannot read results JSON"], num)
        self.assertEqual(run_on(None, raw='{"secs": 1.5, ' + good[1:])[0], 0)
        r = subprocess.run([sys.executable, "-I", ASSERT, "x"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)

    def test_duplicate_keys_refused(self):
        rows = json.dumps(ROWS)
        for raw in (
            '{"results": {"server": {"S73": {"error": "boom"}, "S73": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S73": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S73": {"error": "x"}}, "server": {"S73": {"rows": ' + rows + '}}, "db": {}}}',
        ):
            rc, out = run_on(None, raw=raw)
            self.assertEqual(rc, 1, raw)
            self.assertEqual(out.strip(), "FAIL: cannot read results JSON", raw)


class SeedTests(unittest.TestCase):
    def setUp(self):
        with open(SEED, encoding="utf-8") as f:
            self.sql = f.read()

    def test_plants_fixture_and_gates(self):
        self.assertIn("LAB ONLY. Never run this on a real server.", self.sql)
        self.assertIn("EXEC sp_configure 'allow polybase export', 1;", self.sql)
        self.assertEqual(self.sql.count("EXEC sp_configure"), 1)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertNotIn("EXEC sp_configure 'hadoop connectivity'", self.sql)
        self.assertNotIn("EXEC sp_configure 'polybase enabled'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        for word in ("CREATE EXTERNAL", "CREATE DATABASE", "CREATE CREDENTIAL"):
            self.assertNotIn(word, self.sql)
        reconf = self.sql.index("RECONFIGURE;")
        for code in ("50280", "50281", "50282", "50283"):
            self.assertLess(self.sql.index(f"THROW {code}"), self.sql.index("EXEC sp_configure"), code)
        for code in ("50284", "50285"):
            self.assertGreater(self.sql.index(f"THROW {code}"), reconf, code)

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        self.assertEqual(len(mine), 6)
        for fn in os.listdir(os.path.join(ROOT, "lab")):
            if fn.startswith("seed-") and fn.endswith(".sql") and fn != "seed-polyexport.sql":
                with open(os.path.join(ROOT, "lab", fn), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(mine & other, fn)

    def _probe(self, code, neg=False):
        end = self.sql.index("THROW " + code)
        key = "IF EXISTS (" if neg else "IF NOT EXISTS ("
        start = self.sql.rindex(key, 0, end) + len(key)
        close = self.sql.rindex(")", start, end)
        return self.sql[start:close]

    def _hit(self, probe, rows):
        with closing(sqlite3.connect(":memory:")) as con:
            con.execute("ATTACH DATABASE ':memory:' AS sys")
            con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                        "is_dynamic INTEGER)")
            for r in rows:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", r)
            return bool(con.execute(probe).fetchall())

    def test_advanced_options_gate_refuses_a_pending_zero(self):
        probe = self._probe("50282")
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            self.assertEqual(self._hit(probe, [("show advanced options", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_no_pending_dynamic_option_gate(self):
        probe = self._probe("50283")
        self.assertTrue(self._hit(probe, [("cost threshold for parallelism", 50, 50, 1)]))
        self.assertTrue(self._hit(probe, [("min server memory (MB)", 0, 16, 1)]))
        self.assertTrue(self._hit(probe, [("fill factor (%)", 90, 0, 0)]))
        self.assertFalse(self._hit(probe, [("cost threshold for parallelism", 50, 5, 1)]))

    def test_fresh_container_gates(self):
        p = self._probe("50280")
        for in_use, cfg, ok in ((0, 0, True), (1, 1, False), (0, 1, False), (1, 0, False)):
            self.assertEqual(self._hit(p, [("allow polybase export", cfg, in_use, 1)]), ok, (in_use, cfg))
        self.assertFalse(self._hit(p, []))
        # hadoop control (IF EXISTS ... THROW): absent or 0/0 passes; anything else throws.
        for code in ("50281", "50285"):
            p = self._probe(code, neg=True)
            self.assertFalse(self._hit(p, []), code)
            self.assertFalse(self._hit(p, [("hadoop connectivity", 0, 0, 0)]), code)
            for in_use, cfg in ((7, 7), (0, 7), (7, 0)):
                self.assertTrue(self._hit(p, [("hadoop connectivity", cfg, in_use, 0)]), (code, in_use, cfg))

    def test_after_gate(self):
        p = self._probe("50284")
        self.assertTrue(self._hit(p, [("allow polybase export", 1, 1, 1)]))
        self.assertTrue(self._hit(p, [("allow polybase export", 1, 0, 0)]))
        self.assertFalse(self._hit(p, [("allow polybase export", 1, 0, 1)]))
        self.assertFalse(self._hit(p, [("allow polybase export", 0, 0, 1)]))


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-polyexport.sql"')
        # RECONFIGURE clears the plan cache: run before seed-plancache. No RECONFIGURE may follow
        # seed-numaph (its soft-NUMA change must stay pending), so it also runs before seed-numaph.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-numaph.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-polyexport.sql"'), 1)
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)
        # seed-dbmailxps checks polybase enabled is off; this seed must not change it.
        self.assertLess(sh.index('as_sa "$HERE/seed-dbmailxps.sql"'), seed)
        self.assertLess(sh.index('as_sa "$HERE/seed-adr.sql"'), seed)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("POLYREAD=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-polyexport.py" "$OUT/results.json" "$POLYREAD"'
        self.assertLess(read, sh.index(call))
        self.assertLess(sh.index(call), sh.index('PASSED_ASSERTIONS+=("lab/assert-polyexport.py")'))
        block = sh[read:sh.index("assert-polyexport.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("WHERE name IN ('allow polybase export', 'hadoop connectivity')", block)
        self.assertIn("SELECT 'E;'", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn("CAST(CAST(minimum AS bigint)", block)
        self.assertIn("CAST(CAST(maximum AS bigint)", block)
        self.assertIn('exit 1;; esac', block)
        self.assertIn("Proof 47", sh[read:sh.index(call)])
        self.assertEqual(sh.count("Proof 47"), 1)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
