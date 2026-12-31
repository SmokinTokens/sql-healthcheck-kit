"""lab/assert-loginacc.py (lab proof 43, S69): offline tests of its pass/fail gate, that its prediction
agrees with the shipped SQL run on SQLite, and that lab/run-lab.sh runs the seed before seed-plancache,
reads the options as sa and runs the assert (grant-reader.sql untouched)."""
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
ASSERT = os.path.join(ROOT, "lab", "assert-loginacc.py")
SEED = os.path.join(ROOT, "lab", "seed-loginacc.sql")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from sqlhc.checks import SERVER_CHECKS  # noqa: E402
from test_s69_loginacc import run as run_sql  # noqa: E402

S69 = next(c for c in SERVER_CHECKS if c["id"] == "S69")
_spec = importlib.util.spec_from_file_location("assert_loginacc", ASSERT)
assert _spec is not None and _spec.loader is not None
AL = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(AL)

# Minimum and maximum as a current SQL Server reports them (bucket count maximum 65536).
SA = ("O|access check cache bucket count|256|256|1|0|65536;O|access check cache quota|1024|1024|1|0|2147483647;"
      "O|remote login timeout (s)|0|0|1|0|2147483647;")
TIMEOUT_ITEM = "O|remote login timeout (s)|0|0|1|0|2147483647;"
OPTS = AL.parse_sa(SA)
ROWS = AL.predict(OPTS)


def run_on(check, sa=SA, raw=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "results.json")
        with open(path, "w", encoding="utf-8") as f:
            if raw is not None:
                f.write(raw)
            else:
                json.dump({"results": {"server": {"S69": check}, "db": {}}}, f)
        r = subprocess.run([sys.executable, "-I", ASSERT, path, sa], capture_output=True, text=True)
        return r.returncode, r.stdout


class PredictionTests(unittest.TestCase):
    def test_fixture_rows(self):
        self.assertEqual([r[0] for r in ROWS], [AL.BUCKETS, AL.QUOTA, AL.TIMEOUT])
        self.assertEqual([r[1] for r in ROWS], ["256", "1024", "0"])
        self.assertEqual(ROWS[2][5], AL.NOTE_TIMEOUT_ZERO)

    def test_prediction_matches_shipped_sql(self):
        # Every combination of interesting values: the assert's rule == the shipped SQL on SQLite.
        t_vals = [10, 0, 1, -1, 2147483648]
        b_vals = [0, 256, 16384, 16385, 65536, 65537, -1]
        q_vals = [0, 1024, 2147483647, -1]
        b_max = [16384, 65536]
        mx = 2147483647
        for ti, tc, bi, bc, qi, qc, dyn, bm in itertools.product(t_vals, t_vals[:3], b_vals, b_vals[:2], q_vals,
                                                                 q_vals[:2], (0, 1), b_max):
            opts = {AL.TIMEOUT: (ti, tc, dyn, 0, mx), AL.BUCKETS: (bi, bc, dyn, 0, bm),
                    AL.QUOTA: (qi, qc, dyn, 0, mx)}
            want = AL.predict(opts)
            got = run_sql(timeout=(ti, tc), buckets=(bi, bc), quota=(qi, qc), dyn=dyn,
                          ranges={AL.BUCKETS: (0, bm)})
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), want, (ti, tc, bi, bc, qi, qc, dyn, bm))
        # Row minimum and maximum other than the usual ones: the rule follows the row.
        for lo, hi in ((1, mx), (0, 5), (300, 400)):
            opts = {AL.TIMEOUT: (0, 0, 1, lo, hi), AL.BUCKETS: (256, 256, 1, lo, hi),
                    AL.QUOTA: (1024, 1024, 1, lo, hi)}
            got = run_sql(timeout=(0, 0), buckets=(256, 256), quota=(1024, 1024),
                          ranges={n: (lo, hi) for n in AL.NAMES})
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), AL.predict(opts), (lo, hi))
        for name in AL.NAMES:
            opts = dict(OPTS)
            del opts[name]
            got = run_sql(timeout=(0, 0), buckets=(256, 256), quota=(1024, 1024), skip=(name,))
            self.assertEqual(sorted(got, key=lambda r: r[0].lower()), AL.predict(opts), name)

    def test_notes_match_sql_text(self):
        flat = S69["sql"]
        for note in (AL.NOTE_CACHE_DEFAULT, AL.NOTE_BUCKETS_SET, AL.NOTE_QUOTA_SET, AL.NOTE_TIMEOUT_ZERO,
                     AL.NOTE_TIMEOUT_PENDING, AL.NOTE_UNKNOWN, AL.PENDING_RECONFIGURE, AL.PENDING_RESTART):
            self.assertIn(note, flat, note[:40])
        self.assertEqual(AL.COLS, S69["cols"])
        self.assertEqual(AL.WIDTH, len(S69["cols"]))


class AssertGateTests(unittest.TestCase):
    def test_pass(self):
        rc, out = run_on({"rows": ROWS})
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("proof: hc_reader ran S69"))
        self.assertIn(AL.OFFLINE, out)
        rc, out = run_on({"rows": list(reversed(ROWS))})
        self.assertEqual(rc, 0, out)

    def test_row_range_not_part_of_fixture(self):
        # Another version's maximum (16384) still matches the fixture; a maximum below the seeded value
        # predicts the unknown row, so the reader's judged rows no longer match and the proof fails.
        text = SA.replace("|0|65536;", "|0|16384;")
        self.assertEqual(AL.predict(AL.parse_sa(text)), ROWS)
        rc, out = run_on({"rows": ROWS}, text)
        self.assertEqual(rc, 0, out)
        low = AL.parse_sa(SA.replace("|0|65536;", "|0|255;"))
        self.assertIn(list(AL.UNKNOWN_ROW), AL.predict(low))
        self.assertNotIn(AL.BUCKETS, [r[0] for r in AL.predict(low)])
        rc, out = run_on({"rows": ROWS}, SA.replace("|0|65536;", "|0|255;"))
        self.assertEqual(rc, 1, out)

    def test_not_the_seeded_fixture(self):
        for text in (SA.replace("|0|0|1|", "|10|10|1|"),
                     SA.replace("|256|256|1|", "|512|512|1|"),
                     SA.replace("|1024|1024|1|", "|2048|2048|1|"),
                     SA.replace("|1024|1024|1|", "|1024|1024|0|"),
                     SA.replace("|0|0|1|", "|10|0|1|"),
                     SA.replace("O|access check cache quota|1024|1024|1|0|2147483647;", "")):
            parsed = AL.parse_sa(text)
            self.assertIsNotNone(parsed, text)
            rc, out = run_on({"rows": AL.predict(parsed)}, text)
            self.assertEqual(rc, 1, text)
            self.assertIn("seeded fixture", out, text)

    def test_each_column_corrupted_alone_fails(self):
        for r in range(len(ROWS)):
            for i in range(AL.WIDTH):
                rows = [list(x) for x in ROWS]
                rows[r][i] = rows[r][i] + "x"
                rc, out = run_on({"rows": rows})
                self.assertEqual(rc, 1, (r, i))
                if i == 0:
                    self.assertIn("listed options", out, (r, i))
                    continue
                named = out.split("differs from sa's read in: ", 1)
                self.assertEqual(len(named), 2, (r, i, out))
                self.assertEqual(named[1].strip(), AL.COLS[i], (r, i, out))

    def test_failures(self):
        cases = {
            "no rows": {"rows": []},
            "only timeout": {"rows": [ROWS[2]]},
            "no quota": {"rows": [ROWS[0], ROWS[2]]},
            "duplicate": {"rows": ROWS + [ROWS[0]]},
            "pending": {"rows": [ROWS[0], ROWS[1], ROWS[2][:4] + [AL.PENDING_RECONFIGURE, ROWS[2][5]]]},
            "extra unknown": {"rows": ROWS + [list(AL.UNKNOWN_ROW)]},
            "errored": {"error": "boom"},
            "not judged": {"error": S69["unjudged"]["error"]},
            "short row": {"rows": [ROWS[0][:5], ROWS[1], ROWS[2]]},
            "non-string": {"rows": [[256] + ROWS[0][1:], ROWS[1], ROWS[2]]},
            "rows not list": {"rows": "x"},
            "row not list": {"rows": ["x"]},
        }
        for name, check in cases.items():
            rc, out = run_on(check)
            self.assertEqual(rc, 1, name)
            self.assertTrue(out.startswith("FAIL"), name)

    def test_malformed_sa_read(self):
        one = TIMEOUT_ITEM
        r = "|0|2147483647;"
        for text in ("", "x", SA[:-1], one + one, "O|remote login timeout (s)|0|0" + r,
                     "O|remote login timeout (s)|0|0|2" + r, "O|remote query timeout (s)|0|0|1" + r,
                     "X|remote login timeout (s)|0|0|1" + r, "O|access check cache quota|\u00b9024|1024|1" + r,
                     "O|access check cache quota|1024|\u0661|1" + r,
                     "O|access check cache quota|" + "9" * 5000 + "|1|1" + r,
                     "O|access check cache quota|2147483648|1|1" + r, " " + SA, SA + " ",
                     "O|remote login timeout (s)|NULL|NULL|NULL" + r, "L|23|British English|dmy|1;",
                     "O|remote login timeout (s)|0|0|1;", "O|remote login timeout (s)|0|0|1|0;",
                     "O|remote login timeout (s)|0|0|1|0|2147483647|0;",
                     "O|remote login timeout (s)|0|0|1|NULL|NULL;", "O|remote login timeout (s)|0|0|1|0|;",
                     "O|remote login timeout (s)|0|0|1|0|2147483648;",
                     "O|remote login timeout (s)|0|0|1|0|\u0661;"):
            rc, out = run_on({"rows": ROWS}, text)
            self.assertEqual(rc, 1, text[:40])
            self.assertTrue(out.startswith("FAIL: SA_READ") or "seeded fixture" in out, (text[:40], out))
        rc, out = run_on({"rows": ROWS}, one)
        self.assertEqual(rc, 1)
        self.assertIn("seeded fixture", out)

    def test_signed_or_padded_numbers_refused(self):
        # sqlcmd prints canonical nonnegative integers; '-0', '+0' or zero padding never pass as 0 or 256.
        for bad in ("-0", "-0000000000", "+0", "00", "0000000000", "-1"):
            for field in (2, 3, 5, 6):
                parts = ["O", "remote login timeout (s)", "0", "0", "1", "0", "2147483647"]
                parts[field] = bad
                text = SA.replace(TIMEOUT_ITEM, "|".join(parts) + ";")
                self.assertIsNone(AL.parse_sa(text), (bad, field))
                rc, out = run_on({"rows": ROWS}, text)
                self.assertEqual(rc, 1, (bad, field))
                self.assertTrue(out.startswith("FAIL: SA_READ"), (bad, field, out))
        self.assertIsNone(AL.parse_sa(SA.replace("|256|256|", "|0256|256|")))
        self.assertIsNotNone(AL.parse_sa(SA))

    def test_invalid_input(self):
        for raw in ("", "[]", '{"results": []}', '{"results": {"server": []}}', '{"results": {"server": {}}}',
                    '{"results": {"server": {"S69": NaN}}}',
                    '{"results": {"server": {"S69": {"rows": [["a", Infinity]]}}}}'):
            self.assertEqual(run_on(None, raw=raw)[0], 1, raw)
        good = json.dumps({"results": {"server": {"S69": {"rows": ROWS}}, "db": {}}})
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
            '{"results": {"server": {"S69": {"error": "boom"}, "S69": {"rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S69": {"rows": [], "rows": ' + rows + '}}, "db": {}}}',
            '{"results": {"server": {"S69": {"error": "x"}}, "server": {"S69": {"rows": ' + rows + '}}, "db": {}}}',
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
        self.assertIn("EXEC sp_configure 'remote login timeout', 0;", self.sql)
        self.assertIn("EXEC sp_configure 'access check cache bucket count', 256;", self.sql)
        self.assertIn("EXEC sp_configure 'access check cache quota', 1024;", self.sql)
        self.assertEqual(self.sql.count("EXEC sp_configure"), 3)
        self.assertNotIn("EXEC sp_configure 'show advanced options'", self.sql)
        self.assertEqual(self.sql.count("RECONFIGURE;"), 1)
        self.assertNotIn("WITH OVERRIDE", self.sql)
        self.assertNotIn("SHUTDOWN", self.sql.upper())
        self.assertNotIn("LOGIN ", self.sql.upper().replace("LOGIN TIMEOUT", "").replace("REMOTE LOGIN", ""))
        set_at = self.sql.index("EXEC sp_configure 'remote login timeout'")
        for code in ("50246", "50247", "50248", "50249", "50250"):
            self.assertLess(self.sql.index(f"THROW {code}"), set_at, code)
        for code in ("50251", "50252", "50253"):
            self.assertGreater(self.sql.index(f"THROW {code}"), set_at, code)
        self.assertEqual(AL.SEEDED, {AL.TIMEOUT: (0, 0, 1), AL.BUCKETS: (256, 256, 1), AL.QUOTA: (1024, 1024, 1)})
        # Microsoft's recommended 1:4 bucket count to quota ratio.
        self.assertEqual(AL.SEEDED[AL.BUCKETS][0] * 4, AL.SEEDED[AL.QUOTA][0])

    def test_throw_codes_unique_across_seeds(self):
        mine = set(re.findall(r"THROW (\d+)", self.sql))
        self.assertEqual(len(mine), 8)
        for fn in os.listdir(os.path.join(ROOT, "lab")):
            if fn.startswith("seed-") and fn.endswith(".sql") and fn != "seed-loginacc.sql":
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
        probe = self._probe("50249")
        for in_use, cfg, ok in ((1, 1, True), (1, 0, False), (0, 1, False), (0, 0, False)):
            self.assertEqual(self._hit(probe, [("show advanced options", cfg, in_use, 1)]), ok, (in_use, cfg))

    def test_no_pending_dynamic_option_gate(self):
        probe = self._probe("50250")
        self.assertTrue(self._hit(probe, [("cost threshold for parallelism", 50, 50, 1)]))
        self.assertTrue(self._hit(probe, [("min server memory (MB)", 0, 16, 1)]))
        self.assertTrue(self._hit(probe, [("max worker threads", 512, 0, 0)]))
        self.assertFalse(self._hit(probe, [("cost threshold for parallelism", 50, 5, 1)]))

    def test_fresh_container_gates(self):
        t = self._probe("50246")
        for in_use, cfg, ok in ((10, 10, True), (0, 0, False), (10, 0, False), (0, 10, False)):
            self.assertEqual(self._hit(t, [("remote login timeout (s)", cfg, in_use, 1)]), ok, (in_use, cfg))
        for code, name in (("50247", "access check cache bucket count"), ("50248", "access check cache quota")):
            p = self._probe(code)
            for in_use, cfg, ok in ((0, 0, True), (256, 256, False), (0, 256, False)):
                self.assertEqual(self._hit(p, [(name, cfg, in_use, 1)]), ok, (code, in_use, cfg))

    def test_after_gates(self):
        for code, name, val in (("50251", "remote login timeout (s)", 0),
                                ("50252", "access check cache bucket count", 256),
                                ("50253", "access check cache quota", 1024)):
            p = self._probe(code)
            self.assertTrue(self._hit(p, [(name, val, val, 1)]), code)
            self.assertFalse(self._hit(p, [(name, val, val, 0)]), code)
            self.assertFalse(self._hit(p, [(name, val, val + 1, 1)]), code)


class RunLabWiringTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "lab", "run-lab.sh"), encoding="utf-8") as f:
            self.sh = f.read()

    def test_seed_order(self):
        sh = self.sh
        seed = sh.index('as_sa "$HERE/seed-loginacc.sql"')
        # RECONFIGURE clears the plan cache: run before seed-plancache.
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-plancache.sql"'))
        self.assertLess(seed, sh.index('as_sa "$HERE/seed-triggers.sql"'))
        self.assertLess(seed, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))
        self.assertEqual(sh.count('seed-loginacc.sql"'), 1)
        # show advanced options is turned on by seed-workers, which must run first.
        self.assertLess(sh.index('as_sa "$HERE/seed-workers.sql"'), seed)

    def test_read_and_assert_wired(self):
        sh = self.sh
        read = sh.index("LOGINACC=$(echo")
        self.assertLess(sh.rindex("python3 -m sqlhc --server localhost --user hc_reader"), read)
        call = 'python3 "$HERE/assert-loginacc.py" "$OUT/results.json" "$LOGINACC"'
        self.assertLess(read, sh.index(call))
        block = sh[read:sh.index("assert-loginacc.py")]
        self.assertIn("-U sa -C -b", block)
        self.assertIn("WHERE name IN ('remote login timeout (s)', 'access check cache bucket count', "
                      "'access check cache quota')", block)
        self.assertIn("COLLATE DATABASE_DEFAULT", block)
        self.assertIn('exit 1;; esac', block)
        self.assertIn("Proof 43", block)
        self.assertEqual(sh.count("Proof 43"), 1)

    def test_grant_reader_not_touched_by_lab_files(self):
        for path in (ASSERT, SEED):
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("grant-reader", f.read())

    def test_run_lab_syntax(self):
        r = subprocess.run(["bash", "-n", os.path.join(ROOT, "lab", "run-lab.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
