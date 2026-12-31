"""lab/assert-adr.py (lab proof 46, S72): offline tests of its pass/fail gate, that its prediction agrees
with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed before seed-numaph and
seed-plancache, reads the options and the ADR database count as sa and runs the assert (grant-reader.sql
untouched)."""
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
ASSERT = os.path.join(ROOT, "lab", "assert-adr.py")
SEED = os.path.join(ROOT, "lab", "seed-adr.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s72_adr import run as run_sql  # noqa: E402

S72 = next(c for c in SERVER_CHECKS if c["id"] == "S72")
_spec = importlib.util.spec_from_file_location("assert_adr", ASSERT)
assert _spec is not None and _spec.loader is not None
AA = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AA)

SA = "O|ADR Cleaner Thread Count|2|2|1|1|32767;O|ADR Preallocation Factor|8|8|1|0|32767;A|0;"
OPTS, COUNT = AA.parse_sa(SA)
ROWS = AA.predict(OPTS, COUNT)


def run_on(check, sa=SA, raw=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "results.json")
        with open(path, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S72": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, path, sa], capture_output=True, text=True)
        return r.returncode, r.stdout


class PredictionTests(unittest.TestCase):
    def test_fixture_rows(self):
        self.assertEqual([r[0] for r in ROWS], [AA.CLEANER, AA.PREALLOC])
        self.assertEqual(ROWS[0][1:6], ["2", "2", "1", AA.PENDING_NONE, "0"])
        self.assertEqual(ROWS[0][6], AA.NOTE_CLEANER_HEAD + "2" + AA.NOTE_CLEANER_TAIL)
        self.assertEqual(ROWS[1][1:6], ["8", "8", "4", AA.PENDING_NONE, "0"])
        self.assertEqual(ROWS[1][6], AA.NOTE_PREALLOC_HEAD + "8" + AA.NOTE_PREALLOC_HIGH_MID + "8"
                         + AA.NOTE_PREALLOC_HIGH_TAIL)

    def test_prediction_matches_shipped_sql(self):
        # Every combination of interesting values: the assert's rule == the shipped SQL on SQLite.
        c_vals = [1, 2, 0, 32767, 32768]
        p_vals = [4, 0, 1, 3, 5, 8, 32768]
        for ci, cc, pi, pc, cd, pd in itertools.product(c_vals, c_vals[:3], p_vals, p_vals[:4], (0, 1), (0, 1)):
            for adr in ((), (1, 0, 1)):
                opts = {AA.CLEANER: (ci, cc, cd, 1, 32767), AA.PREALLOC: (pi, pc, pd, 0, 32767)}
                want = AA.predict(opts, sum(adr))
                got = run_sql(cleaner=(ci, cc), prealloc=(pi, pc), cleaner_dyn=cd, prealloc_dyn=pd, adr=adr)
                self.assertEqual(got, want, (ci, cc, pi, pc, cd, pd, adr))
        for dyn in (None, 2):
            opts = {AA.CLEANER: (2, 2, dyn, 1, 32767), AA.PREALLOC: (8, 8, 1, 0, 32767)}
            got = run_sql(cleaner=(2, 2), prealloc=(8, 8), cleaner_dyn=dyn)
            self.assertEqual(got, AA.predict(opts, 0), dyn)
        opts = {AA.CLEANER: (40000, 40000, 1, 1, 65535), AA.PREALLOC: (4, 4, 1, 0, 32767)}
        self.assertEqual(run_sql(cleaner=(40000, 40000), cleaner_range=(1, 65535)), AA.predict(opts, 0))
        for name in AA.NAMES:
            opts = {AA.CLEANER: (2, 2, 1, 1, 32767), AA.PREALLOC: (8, 8, 1, 0, 32767)}
            del opts[name]
            got = run_sql(cleaner=(2, 2), prealloc=(8, 8), skip=(name,))
            self.assertEqual(got, AA.predict(opts, 0), name)

    def test_notes_match_sql_text(self):
        flat = S72["sql"].replace("''", "'")
        for note in (AA.NOTE_CLEANER_DEFAULT, AA.NOTE_CLEANER_HEAD, AA.NOTE_CLEANER_TAIL, AA.NOTE_PREALLOC_DEFAULT,
                     AA.NOTE_PREALLOC_ZERO, AA.NOTE_PREALLOC_HEAD, AA.NOTE_PREALLOC_LOW_MID,
                     AA.NOTE_PREALLOC_LOW_TAIL, AA.NOTE_PREALLOC_HIGH_MID, AA.NOTE_PREALLOC_HIGH_TAIL,
                     AA.NOTE_UNKNOWN, AA.PENDING_RECONFIGURE, AA.PENDING_RESTART):
            self.assertIn(note, flat, note[:40])
        self.assertEqual(AA.COLS, S72["cols"])
        self.assertEqual(AA.WIDTH, len(S72["cols"]))


class AssertGateTests(unittest.TestCase):
    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S72"))
        self.assertIn(AA.OFFLINE, out)
        self.assertIn("ADR Cleaner Thread Count 2 configured with 2 in use", out)
        rc, out = run_on({"rows": list(reversed(ROWS))})
        self.assertEqual(rc, 0, out)
        # A different maximum on sa's row does not change the fixture.
        rc, out = run_on({"rows": ROWS}, SA.replace("|1|1|32767;", "|1|1|65535;"))
        self.assertEqual(rc, 0, out)
        # A static build keeps the default in use, pending a restart: still the fixture.
        static = "O|ADR Cleaner Thread Count|1|2|0|1|32767;O|ADR Preallocation Factor|4|8|0|0|32767;A|0;"
        o, n = AA.parse_sa(static)
        rows = AA.predict(o, n)
        self.assertEqual([r[4] for r in rows], [AA.PENDING_RESTART] * 2)
        rc, out = run_on({"rows": rows}, static)
        self.assertEqual(rc, 0, out)
        # A nonzero ADR count on sa's side must be what the reader shows too.
        rc, out = run_on({"rows": AA.predict(OPTS, 3)}, SA.replace("A|0;", "A|3;"))
        self.assertEqual(rc, 0, out)
        rc, out = run_on({"rows": ROWS}, SA.replace("A|0;", "A|3;"))
        self.assertEqual(rc, 1, out)
        self.assertIn("adr_databases", out)

    def test_not_the_seeded_fixture(self):
        for text in (SA.replace("Count|2|2|1|", "Count|1|1|1|"),
                     SA.replace("Count|2|2|1|", "Count|1|2|1|"),
                     SA.replace("Count|2|2|1|", "Count|2|2|0|"),
                     SA.replace("Factor|8|8|1|", "Factor|4|4|1|"),
                     SA.replace("Factor|8|8|1|", "Factor|4|8|1|"),
                     SA.replace("Factor|8|8|1|", "Factor|8|8|0|"),
                     SA.replace("Factor|8|8|1|", "Factor|16|16|1|"),
                     SA.replace("O|ADR Preallocation Factor|8|8|1|0|32767;", "")):
            parsed = AA.parse_sa(text)
            self.assertIsNotNone(parsed, text)
            rc, out = run_on({"rows": AA.predict(*parsed)}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AA.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                if i == 0:
                    self.assertIn("listed options", out, (r, i))
                    continue
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AA.COLS[i], (r, i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "only cleaner": {"rows": [ROWS[0]]},
            "only prealloc": {"rows": [ROWS[1]]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "cleaner reconfigure": {"rows": [ROWS[0][:4] + [AA.PENDING_RECONFIGURE] + ROWS[0][5:], ROWS[1]]},
            "extra unknown": {"rows": ROWS + [list(AA.UNKNOWN_ROW)]},
            "errored": {"error": "boom"},
            "not judged": {"error": S72["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:6], ROWS[1]]},
            "non-string": {"rows": [[0] + ROWS[0][1:], ROWS[1]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        opt = "O|ADR Cleaner Thread Count|2|2|1|1|32767;"
        for text in ("", "x", SA[:-1], opt + opt + "A|0;", opt, "A|0;" + opt,
                     "O|ADR Cleaner Thread Count|2|2|1|1;A|0;", "O|ADR Cleaner Thread Count|2|2|2|1|32767;A|0;",
                     "O|PH timeout (s)|120|120|1|1|3600;A|0;", "X|ADR Cleaner Thread Count|2|2|1|1|32767;A|0;",
                     SA.replace("A|0;", "A|-1;"), SA.replace("A|0;", "A|01;"), SA.replace("A|0;", "A|;"),
                     SA.replace("A|0;", "A|0|0;"), SA.replace("A|0;", "A|0;A|0;"), SA.replace("A|0;", "B|0;"),
                     SA.replace("|2|2|1|1|", "|\u00b92|2|1|1|"), SA.replace("|2|2|1|1|", "|02|2|1|1|"),
                     SA.replace("|2|2|1|1|", "|-0|2|1|1|"), SA.replace("|2|2|1|1|", "|+2|2|1|1|"),
                     SA.replace("|2|2|1|1|", "|" + "9" * 5000 + "|2|1|1|"),
                     SA.replace("|2|2|1|1|", "|2147483648|2|1|1|"), " " + SA, SA + " ",
                     "O|ADR Cleaner Thread Count|NULL|NULL|NULL|NULL|NULL;A|0;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:60])
            self.assertTrue(out.startswith("FAIL: SA_READ") or "seeded fixture" in out, (text[:60], out))
        for bad in ("-0", "-1", "+1", "01", "1.0", " 1", "\u0661", "2147483648"):
            self.assertIsNone(AA._int(bad), bad)
        for good, v in (("0", 0), ("1", 1), ("32767", 32767), ("2147483647", 2147483647)):
            self.assertEqual(AA._int(good), v, good)

    def test_out_of_range_on_sa_row_is_not_judged(self):
        # If the row's own maximum is below the planted value, the prediction holds the unknown row and the
        # reader's planted rows no longer match.
        text = SA.replace("|8|8|1|0|32767;", "|8|8|1|0|7;")
        parsed = AA.parse_sa(text)
        self.assertIn(AA.UNKNOWN_ROW, AA.predict(*parsed))
        rc, out = run_on({"rows": ROWS}, text)
        self.assertEqual(rc, 1, out)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S72": NaN}}}',
                    '{"results": {"server": {"S72": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S72": {"rows": ROWS}}, "db": {}}})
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
            '{"results": {"server": {"S72": {"error": "boom"}, "S72": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S72": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S72": {"error": "x"}}, "server": {"S72": {"rows": ' + rows + '}}, "db": {}}}',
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
        self.assertIn("EXEC sp_configure 'ADR Cleaner Thread Count', 2;", self.sql)
        self.assertIn("EXEC sp_configure 'ADR Preallocation Factor', 8;", self.sql)
        self.assertEqual(self.sql.count("EXEC sp_configure"), 2)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        self.assertNotIn("ACCELERATED_DATABASE_RECOVERY", self.sql)
        self.assertNotIn("CREATE DATABASE", self.sql)
        reconf = self.sql.index("RECONFIGURE;")
        for code in ("50270", "50271", "50272", "50273"):
            self.assertLess(self.sql.index(f"THROW {code}"), self.sql.index("EXEC sp_configure"), code)
        for code in ("50274", "50275"):
            self.assertGreater(self.sql.index(f"THROW {code}"), reconf, code)
        self.assertEqual(AA.SEEDED, {AA.CLEANER: 2, AA.PREALLOC: 8})

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        self.assertEqual(len(mine), 6)
        for fn in os.listdir(os.path.join(ROOT, "lab")):
            if fn.startswith("seed-") and fn.endswith(".sql") and fn != "seed-adr.sql":
                with open(os.path.join(ROOT, "lab", fn), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(mine & other, fn)

    def _probe(self, code):
        end = self.sql.index("THROW " + code)
        start = self.sql.rindex("IF NOT EXISTS (", 0, end) + len("IF NOT EXISTS (")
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
        probe = self._probe("50272")
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            self.assertEqual(self._hit(probe, [("show advanced options", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_no_pending_dynamic_option_gate(self):
        probe = self._probe("50273")
        self.assertTrue(self._hit(probe, [("cost threshold for parallelism", 50, 50, 1)]))
        self.assertTrue(self._hit(probe, [("min server memory (MB)", 0, 16, 1)]))
        self.assertTrue(self._hit(probe, [("fill factor (%)", 90, 0, 0)]))
        self.assertFalse(self._hit(probe, [("cost threshold for parallelism", 50, 5, 1)]))

    def test_fresh_container_gates(self):
        p = self._probe("50270")
        for in_use, cfg, ok in ((1, 1, True), (2, 2, False), (1, 2, False)):
            self.assertEqual(self._hit(p, [("ADR Cleaner Thread Count", cfg, in_use, 1)]), ok, (in_use, cfg))
        p = self._probe("50271")
        for in_use, cfg, ok in ((4, 4, True), (8, 8, False), (4, 8, False), (0, 0, False)):
            self.assertEqual(self._hit(p, [("ADR Preallocation Factor", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_after_gates(self):
        p = self._probe("50274")
        self.assertTrue(self._hit(p, [("ADR Cleaner Thread Count", 2, 2, 1)]))
        self.assertTrue(self._hit(p, [("ADR Cleaner Thread Count", 2, 1, 0)]))
        self.assertFalse(self._hit(p, [("ADR Cleaner Thread Count", 2, 1, 1)]))
        self.assertFalse(self._hit(p, [("ADR Cleaner Thread Count", 1, 1, 1)]))
        p = self._probe("50275")
        self.assertTrue(self._hit(p, [("ADR Preallocation Factor", 8, 8, 1)]))
        self.assertTrue(self._hit(p, [("ADR Preallocation Factor", 8, 4, 0)]))
        self.assertFalse(self._hit(p, [("ADR Preallocation Factor", 8, 4, 1)]))
        self.assertFalse(self._hit(p, [("ADR Preallocation Factor", 4, 4, 1)]))


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-adr.sql"')
        # RECONFIGURE clears the plan cache: run before seed-plancache. No RECONFIGURE may follow
        # seed-numaph (its soft-NUMA change must stay pending), so it also runs before seed-numaph.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-numaph.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-adr.sql"'), 1)
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)
        self.assertLess(sh.index('as_sa "$HERE/seed-mediarepl.sql"'), seed)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("ADRREAD=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-adr.py" "$OUT/results.json" "$ADRREAD"'
        self.assertLess(read, sh.index(call))
        self.assertLess(sh.index(call), sh.index('PASSED_ASSERTIONS+=("lab/assert-adr.py")'))
        block = sh[read:sh.index("assert-adr.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("WHERE name IN ('ADR Cleaner Thread Count', 'ADR Preallocation Factor')", block)
        self.assertIn("FROM sys.databases WHERE is_accelerated_database_recovery_on = 1", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn("CAST(CAST(minimum AS bigint)", block)
        self.assertIn("CAST(CAST(maximum AS bigint)", block)
        self.assertIn('exit 1;; esac', block)
        self.assertIn("Proof 46", sh[read:sh.index(call)])
        self.assertEqual(sh.count("Proof 46"), 1)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
