"""lab/assert-minmem.py (lab proof 40, S66): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed before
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
ASSERT = os.path.join(ROOT, "lab", "assert-minmem.py")
SEED = os.path.join(ROOT, "lab", "seed-minmem.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s66_minmem import run as run_sql  # noqa: E402

S66 = next(c for c in SERVER_CHECKS if c["id"] == "S66")
_spec = importlib.util.spec_from_file_location("assert_minmem", ASSERT)
assert _spec is not None and _spec.loader is not None
AM = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AM)

BIG = AM.BIG
SA = "O|cursor threshold|1000|1000|1;O|max server memory (MB)|2147483647|2147483647|1;O|min server memory (MB)|512|512|1;"
ROWS = [[AM.CT, "1000", "1000", "-1", "n/a", "n/a", "low", AM.PENDING_NONE, AM.NOTE_CT_SET],
        [AM.MIN, "512", "512", "0", str(BIG), str(BIG), "low", AM.PENDING_NONE, AM.NOTE_MIN_SET]]


def run_on(check, sa_text=SA, raw=None):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "results.json")
        with open(p, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S66": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, p, sa_text], capture_output=True, text=True)
        return r.returncode, r.stdout


class AssertMinmemTests(unittest.TestCase):
    def test_notes_and_cols_match_shipped_sql(self):
        for text in (AM.NOTE_NEAR, AM.NOTE_MIN_DEFAULT, AM.NOTE_MIN_SET, AM.NOTE_CT_DEFAULT, AM.NOTE_CT_ZERO,
                     AM.NOTE_CT_SET, AM.NOTE_UNKNOWN, AM.PENDING_RESTART, AM.PENDING_RECONFIGURE):
            self.assertIn(text, S66["sql"])
        self.assertEqual(S66["cols"], AM.COLS)
        self.assertEqual(AM.WIDTH, len(S66["cols"]))

    def test_prediction_agrees_with_sql_on_sqlite(self):
        mins = ((0, 0), (16, 0), (8, 0), (0, 512), (16, 8), (8, 16), (16, 16), (512, 512), (512, 0), (16, 16), (9000, 9000), (8999, 8999),
                (0, 9500), (12000, 12000), (-1, -1), (BIG + 1, 512))
        maxes = ((BIG, BIG), (10000, 10000), (BIG, 0), (BIG, 4096), (10000, BIG), (16, 16), (15, 15), (BIG, 8))
        cts = ((-1, -1), (0, 0), (1000, 1000), (-1, 1000), (1000, -1), (-2, -2))
        for mn, mx, ct, dyn in itertools.product(mins, maxes, cts, (0, 1)):
            opts = {AM.MIN: (mn[0], mn[1], dyn), AM.MAX: (mx[0], mx[1], dyn), AM.CT: (ct[0], ct[1], dyn)}
            self.assertEqual(run_sql(mn=mn, mx=mx, ct=ct, dyn=dyn), AM.predict(opts), (mn, mx, ct, dyn))
        for skip in (AM.MIN, AM.MAX, AM.CT):
            opts = {n: v for n, v in {AM.MIN: (512, 512, 1), AM.MAX: (BIG, BIG, 1),
                                      AM.CT: (1000, 1000, 1)}.items() if n != skip}
            self.assertEqual(run_sql(mn=(512, 512), ct=(1000, 1000), skip=(skip,)), AM.predict(opts), skip)

    def test_pass_on_the_seeded_fixture(self):
        self.assertEqual(AM.predict(AM.SEEDED), ROWS)
        self.assertEqual(AM.parse_sa(SA), AM.SEEDED)
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S66 and listed exactly the 2 row(s)"), out)
        self.assertIn("offline only", out)
        # Row order in results.json does not matter (the assert sorts by option name).
        self.assertEqual(run_on({"rows": list(reversed(ROWS))})[0], 0)

    def test_sa_read_not_the_fixture_fails(self):
        for text in (SA.replace("|512|512|", "|9000|9000|"),
                     SA.replace("|1000|1000|", "|-1|-1|"),
                     SA.replace("2147483647|2147483647", "10000|10000"),
                     SA.replace("|512|512|1;", "|512|512|0;"),
                     SA.replace("|1000|1000|", "|1000|-1|")):
            opts = AM.parse_sa(text)
            self.assertIsNotNone(opts, text)
            rc, out = run_on({"rows": AM.predict(opts)}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AM.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                if i == 0:
                    self.assertIn("listed options", out, (r, i))
                    continue
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AM.COLS[i], (r, i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "only min": {"rows": [ROWS[1]]},
            "only cursor": {"rows": [ROWS[0]]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "medium min": {"rows": [ROWS[0], ROWS[1][:6] + ["medium"] + ROWS[1][7:]]},
            "near note": {"rows": [ROWS[0], ROWS[1][:8] + [AM.NOTE_NEAR]]},
            "pending": {"rows": [ROWS[0], ROWS[1][:7] + [AM.PENDING_RECONFIGURE, AM.NOTE_MIN_SET]]},
            "extra unknown": {"rows": ROWS + [list(AM.UNKNOWN_ROW)]},
            "errored": {"error": "boom"},
            "not judged": {"error": S66["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:8], ROWS[1]]},
            "non-string": {"rows": [ROWS[0], [512] + ROWS[1][1:]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        one = "O|cursor threshold|1000|1000|1;"
        for text in ("", "x", SA[:-1], one + one, "O|cursor threshold|1000|1000;",
                     "O|cursor threshold|1000|1000|2;", "O|fill factor (%)|0|0|0;", "X|cursor threshold|1|1|1;",
                     "O|cursor threshold|\u00b9000|1000|1;", "O|cursor threshold|1000|\u0661|1;",
                     "O|cursor threshold|" + "9" * 5000 + "|1|1;", "O|cursor threshold|2147483648|1|1;",
                     " " + SA, SA + " ", "O|cursor threshold|NULL|NULL|NULL;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:40])
            self.assertTrue(out.startswith("FAIL: SA_READ") or "seeded fixture" in out, (text[:40], out))
        # A read missing an option parses but is not the fixture.
        rc, out = run_on({"rows": ROWS}, one)
        self.assertEqual(rc, 1)
        self.assertIn("seeded fixture", out)

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S66": NaN}}}',
                    '{"results": {"server": {"S66": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S66": {"rows": ROWS}}, "db": {}}})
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
            '{"results": {"server": {"S66": {"error": "boom"}, "S66": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S66": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S66": {"error": "x"}}, "server": {"S66": {"rows": ' + rows + '}}, "db": {}}}',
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
        self.assertIn("EXEC sp_configure 'min server memory (MB)', 512;", self.sql)
        self.assertIn("EXEC sp_configure 'cursor threshold', 1000;", self.sql)
        # The seed changes no other option: exactly two sp_configure calls and one RECONFIGURE.
        self.assertEqual(self.sql.count("EXEC sp_configure"), 2)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertNotIn("EXEC sp_configure 'max server memory", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        set_at = self.sql.index("EXEC sp_configure 'min server memory (MB)'")
        for code in ("50220", "50221", "50222", "50223"):
            self.assertLess(self.sql.index(f"THROW {code}"), set_at, code)
        for code in ("50224", "50225", "50226"):
            self.assertGreater(self.sql.index(f"THROW {code}"), set_at, code)
        self.assertEqual(AM.SEEDED, {AM.MIN: (512, 512, 1), AM.CT: (1000, 1000, 1), AM.MAX: (BIG, BIG, 1)})

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        self.assertEqual(len(mine), 7)
        for fn in os.listdir(os.path.join(ROOT, "lab")):
            if fn.startswith("seed-") and fn.endswith(".sql") and fn != "seed-minmem.sql":
                with open(os.path.join(ROOT, "lab", fn), encoding="utf-8") as f:
                    other = set(re.findall(r"THROW (\d+)", f.read()))
                self.assertFalse(mine & other, fn)

    def _probe(self, code):
        # The IF NOT EXISTS (...) gate right before THROW <code>: the text between its '(' and the
        # last ')' before the THROW.
        end = self.sql.index("THROW " + code)
        start = self.sql.rindex("IF NOT EXISTS (", 0, end) + len("IF NOT EXISTS (")
        close = self.sql.rindex(")", start, end)
        probe = self.sql[start:close]
        self.assertTrue(probe.startswith("SELECT 1 FROM sys.configurations"), code)
        return probe

    def _hit(self, probe, rows):
        with closing(sqlite3.connect(":memory:")) as con:
            con.execute("ATTACH DATABASE ':memory:' AS sys")
            con.execute("CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, "
                        "is_dynamic INTEGER)")
            for r in rows:
                con.execute("INSERT INTO sys.configurations VALUES (?, ?, ?, ?)", r)
            return bool(con.execute(probe).fetchall())

    def test_advanced_options_gate_refuses_a_pending_zero(self):
        probe = self._probe("50223")
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            self.assertEqual(self._hit(probe, [("show advanced options", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_fresh_container_gates(self):
        mn = self._probe("50220")
        for in_use, cfg, ok in ((0, 0, True), (16, 0, True), (8, 0, True), (512, 512, False), (16, 512, False),
                                (1024, 0, False)):
            self.assertEqual(self._hit(mn, [("min server memory (MB)", cfg, in_use, 1)]), ok, (in_use, cfg))
        ct = self._probe("50221")
        for in_use, cfg, ok in ((-1, -1, True), (1000, 1000, False), (-1, 0, False)):
            self.assertEqual(self._hit(ct, [("cursor threshold", cfg, in_use, 1)]), ok, (in_use, cfg))
        mx = self._probe("50222")
        for in_use, cfg, ok in ((BIG, BIG, True), (4096, 4096, False), (BIG, 4096, False)):
            self.assertEqual(self._hit(mx, [("max server memory (MB)", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_seed_value_well_below_lab_memory(self):
        # SQL Server on Linux needs at least 2 GB; 512 MB keeps the floor far below the container.
        self.assertLessEqual(AM.SEEDED[AM.MIN][0], 1024)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        # seed-minmem runs RECONFIGURE, which clears the plan cache, so it must run BEFORE seed-plancache.
        seed = sh.index('as_sa "$HERE/seed-minmem.sql"')
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-minmem.sql"'), 1)
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("MINMEM=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-minmem.py" "$OUT/results.json" "$MINMEM"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-minmem.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("WHERE name IN ('min server memory (MB)', 'max server memory (MB)', 'cursor threshold')",
                      block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn('exit 1;; esac', block)
        self.assertIn("Proof 40", block)
        self.assertEqual(sh.count("Proof 40"), 1)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
